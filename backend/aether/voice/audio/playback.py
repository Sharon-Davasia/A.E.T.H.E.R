"""Cancellable speech playback with a bounded ring buffer (Phase 5, D2/D3).

Playback states: start, progress, stop, queue clearing, device failure,
stale-chunk rejection and shutdown.  Buffered speech is never played after
consent revocation or session replacement.  Barge-in stops pending speech
and clears stale synthesis buffers while keeping speech cancellation
strictly separate from task cancellation.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime

from aether.voice.contracts import (
    CancellationAck,
    CancellationOutcome,
    CancellationScope,
    PlaybackStatus,
    SpeechChunk,
    SpeechChunkState,
    SpeechPlaybackState,
    VoiceFailure,
    VoiceFailureCode,
)


class PlaybackError(Exception):
    def __init__(self, failure: VoiceFailure) -> None:
        super().__init__(failure.message)
        self.failure = failure


class SoundDevicePlaybackSink:
    """Production speech output through the local audio device.

    This is the *playback* counterpart of the capture adapter: chunks of
    16-bit mono PCM are written to the selected output device through the
    optional ``sounddevice`` dependency.  It is never the recording-only
    test sink.  Device failures raise so :class:`PlaybackEngine` can mark
    the state truthfully (``DEVICE_FAILED``) instead of pretending speech
    was spoken.  No output device is held open across chunks, so a
    disconnect between chunks cannot wedge the pipeline.
    """

    def __init__(self, *, enabled: bool = True, sample_rate_hz: int = 16_000) -> None:
        self._enabled = enabled
        self._sample_rate_hz = sample_rate_hz

    @staticmethod
    def _module() -> object | None:
        try:
            import importlib

            return importlib.import_module("sounddevice")
        except ImportError:
            return None

    def play(self, chunk: SpeechChunk) -> None:
        if not self._enabled:
            raise RuntimeError("speech output is disabled by configuration")
        module = self._module()
        if module is None:
            raise RuntimeError("sounddevice runtime dependency is not provisioned")
        pcm = chunk.pcm if hasattr(chunk, "pcm") else b""
        if not pcm:
            return
        stream = module.RawOutputStream(  # type: ignore[attr-defined]
            samplerate=self._sample_rate_hz,
            channels=1,
            dtype="int16",
        )
        with stream:
            stream.write(pcm)


class PlaybackEngine:
    """Bounded ring-buffer speech playback.

    ``output`` is a callable sink that consumes one chunk payload and either
    returns normally (played) or raises (device failure).  The synthetic
    sink records what would have been played for tests.
    """

    def __init__(
        self,
        *,
        max_chunks: int = 32,
        output: Callable[[SpeechChunk], None] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if max_chunks < 2:
            raise ValueError("max_chunks must be at least 2")
        self._queue: deque[SpeechChunk] = deque()
        self._max_chunks = max_chunks
        self._output = output or (lambda chunk: None)
        self._clock = clock or (lambda: datetime.now(UTC))
        self._state = SpeechPlaybackState.IDLE
        self._active: SpeechChunk | None = None
        self._generation = 0
        self._session_id: str | None = None
        self._revoked = False
        self._played: list[SpeechChunk] = []

    # -- session binding ------------------------------------------------------

    def bind_session(self, session_id: str, generation: int) -> None:
        """Session replacement invalidates every buffered chunk."""
        if self._session_id is not None and (
            session_id != self._session_id or generation != self._generation
        ):
            self._mark_all_stale()
        self._session_id = session_id
        self._generation = generation
        self._revoked = False

    def revoke(self, *, reason: str = "consent revoked") -> None:
        """Consent revocation: stop playback now and never resume buffers."""
        self._revoked = True
        self._mark_all_stale()
        self._active = None
        self._state = SpeechPlaybackState.REVOKED
        del reason

    # -- queue control ---------------------------------------------------------

    def enqueue(self, chunk: SpeechChunk) -> None:
        if self._revoked:
            raise PlaybackError(
                VoiceFailure(
                    code=VoiceFailureCode.PLAYBACK_REVOKED,
                    message="playback is revoked; buffered speech will not be played",
                    component="playback",
                )
            )
        if self._session_id is not None and (
            chunk.session_id != self._session_id or chunk.generation != self._generation
        ):
            raise PlaybackError(
                VoiceFailure(
                    code=VoiceFailureCode.STALE_EVENT,
                    message="speech chunk belongs to a replaced session or stale generation",
                    component="playback",
                )
            )
        if chunk.state is not SpeechChunkState.QUEUED:
            raise PlaybackError(
                VoiceFailure(
                    code=VoiceFailureCode.DUPLICATE_SUBMISSION,
                    message="only queued speech chunks may enter playback",
                    component="playback",
                )
            )
        if len(self._queue) >= self._max_chunks:
            raise PlaybackError(
                VoiceFailure(
                    code=VoiceFailureCode.QUEUE_FULL,
                    message="speech playback ring buffer is full",
                    component="playback",
                    retriable=True,
                )
            )
        self._queue.append(chunk)

    def play_next(self) -> SpeechChunk | None:
        """Play the next queued chunk; returns it, or ``None`` when idle."""
        if self._revoked:
            return None
        if self._state is SpeechPlaybackState.DEVICE_FAILED:
            return None
        if not self._queue:
            self._state = SpeechPlaybackState.IDLE
            self._active = None
            return None
        chunk = self._queue.popleft()
        if (self._session_id is not None and chunk.session_id != self._session_id) or (
            self._generation and chunk.generation != self._generation
        ):
            self._retire(chunk, SpeechChunkState.STALE)
            return self.play_next()
        self._state = SpeechPlaybackState.PLAYING
        self._active = chunk
        try:
            self._output(chunk)
        except Exception:
            self._state = SpeechPlaybackState.DEVICE_FAILED
            self._retire(chunk, SpeechChunkState.FAILED)
            self._active = None
            raise PlaybackError(
                VoiceFailure(
                    code=VoiceFailureCode.PLAYBACK_DEVICE_FAILURE,
                    message="the playback device failed while speaking",
                    component="playback",
                    retriable=True,
                )
            ) from None
        self._retire(chunk, SpeechChunkState.PLAYED)
        self._active = None
        return chunk

    def progress(self) -> PlaybackStatus:
        return PlaybackStatus(
            state=self._state,
            active_chunk_id=None if self._active is None else self._active.chunk_id,
            queued_chunks=len(self._queue),
            updated_at=self._clock(),
        )

    def stop(self) -> CancellationAck:
        """Stop playback and clear pending speech (barge-in / Stop control).

        This is *speech* cancellation only; it never touches task execution.
        """
        requested = self._clock()
        self._mark_all_stale()
        self._active = None
        self._state = SpeechPlaybackState.STOPPED
        return CancellationAck(
            ack_id=_new_id(),
            scope=CancellationScope.SPEECH,
            outcome=CancellationOutcome.CANCELLATION_ACKNOWLEDGED,
            requested_at=requested,
            acknowledged_at=self._clock(),
            detail="pending speech stopped and buffers cleared",
        )

    def shutdown(self) -> None:
        self._mark_all_stale()
        self._active = None
        self._state = SpeechPlaybackState.IDLE

    @property
    def played(self) -> tuple[SpeechChunk, ...]:
        return tuple(self._played)

    @property
    def queued(self) -> int:
        return len(self._queue)

    def _mark_all_stale(self) -> None:
        while self._queue:
            self._retire(self._queue.popleft(), SpeechChunkState.STALE)

    @staticmethod
    def _retire(chunk: SpeechChunk, state: SpeechChunkState) -> None:
        chunk.state = state


class RecordingOutput:
    """Synthetic playback sink recording chunks that would have played."""

    def __init__(self, *, fail_after: int | None = None) -> None:
        self.played: list[SpeechChunk] = []
        self._fail_after = fail_after

    def __call__(self, chunk: SpeechChunk) -> None:
        if self._fail_after is not None and len(self.played) >= self._fail_after:
            raise RuntimeError("scripted playback device failure")
        self.played.append(chunk)


def _new_id() -> str:
    from uuid import uuid4

    return str(uuid4())


__all__ = ["PlaybackEngine", "PlaybackError", "RecordingOutput"]
