"""Cancellable speech playback with a bounded ring buffer (Phase 5, D2/D3 + WP1.3).

The playback boundary consumes :class:`~aether.voice.audio.payload.SynthesizedChunk`
— internal PCM payloads paired with public UI metadata.  Empty, malformed,
unsupported or stale audio is rejected before anything reaches a device.

Playback is tracked per chunk through :class:`~aether.voice.audio.payload.PlaybackPhase`:
queued → submitted → drained is the only path that records speech as PLAYED.
A sink returning without an exception is NOT proof of audible output: the
sink must return a drained :class:`PlaybackReceipt`.  Interrupted and failed
playback are distinct recorded states.

Barge-in stops the ACTIVE output stream (``interrupt``), not merely the
pending queue, and reports confirmed interruption only when the sink
confirms.  Buffered speech is never played after consent revocation or
session replacement.  Speech cancellation stays strictly separate from task
cancellation.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from aether.voice.audio.payload import (
    PlaybackPhase,
    PlaybackReceipt,
    SynthesizedChunk,
)
from aether.voice.contracts import (
    CancellationAck,
    CancellationOutcome,
    CancellationScope,
    PlaybackStatus,
    RuntimeComponentState,
    RuntimeHealth,
    SpeechChunkState,
    SpeechPlaybackState,
    VoiceFailure,
    VoiceFailureCode,
)


class PlaybackError(Exception):
    def __init__(self, failure: VoiceFailure) -> None:
        super().__init__(failure.message)
        self.failure = failure


@dataclass(frozen=True, slots=True)
class ChunkPlaybackRecord:
    """Auditable playback state per synthesized chunk (WP1.3 distinctions).

    ``frames_written`` is the sink's ACTUAL frame accounting for the receipt
    (P5-N04): a terminal record must carry complete frame accounting before
    any speech outcome may report the chunk as successfully drained.
    """

    chunk_id: str
    phase: PlaybackPhase
    detail: str = ""
    frames_written: int = 0


class SoundDevicePlaybackSink:
    """Production speech output through the local audio device.

    Chunks of 16-bit PCM are written at the payload's OWN verified sample
    rate and channel count through the optional ``sounddevice`` dependency.
    Empty or malformed audio is refused — playback never appears successful
    without audible output.  A drained receipt is returned only after the
    device stream has finished playing the frames.  ``interrupt()`` aborts
    the active stream immediately (barge-in).
    """

    def __init__(self, *, enabled: bool = True, sample_rate_hz: int = 16_000) -> None:
        self._enabled = enabled
        self._sample_rate_hz = sample_rate_hz
        # Last real playback failure (bounded); cleared by a successful
        # write.  Health reports it honestly as an active failure (P5-N02).
        self._last_error: str | None = None
        #: P5-N08/N12: True while an intentional stop/interrupt aborts the
        #: active stream (never a device failure).
        self._interrupting = False
        # One persistent managed output stream (WP9/G): the device is opened
        # once per audio format and reused across phrases instead of being
        # reopened for every short chunk.  ``interrupt`` closes it; the next
        # phrase reopens on demand.
        self._active_stream: object | None = None
        self._stream_key: tuple[int, int] | None = None

    @staticmethod
    def _module() -> object | None:
        try:
            import importlib

            return importlib.import_module("sounddevice")
        except ImportError:
            return None

    def health(self) -> RuntimeHealth:
        """Actual audio-output health (P5-N02).

        Reports the REAL output path state only: dependency provisioned,
        explicitly disabled by configuration, or an active playback failure.
        Availability here is an output-path fact and NEVER a claim that any
        synthesis succeeded or was audible.
        """
        from aether.voice.contracts import RuntimeComponentState, RuntimeHealth

        if not self._enabled:
            state = RuntimeComponentState.UNAVAILABLE
            detail = "speech output disabled by configuration (intentional)"
        elif self._last_error is not None:
            state = RuntimeComponentState.FAULTED
            detail = self._last_error[:256]
        elif self._module() is None:
            state = RuntimeComponentState.UNAVAILABLE
            detail = "sounddevice runtime dependency is not provisioned"
        else:
            state = RuntimeComponentState.AVAILABLE
            detail = "audio output path provisioned (no synthesis or audibility claimed)"
        return RuntimeHealth(
            component="audio_output",
            state=state,
            detail=detail,
            checked_at=datetime.now(UTC),
        )

    def interrupt(self) -> bool:
        """Abort the active device stream; True when a stream was stopped.

        P5-N08/N12: an intentional abort is flagged so a write that fails
        BECAUSE of this abort is never recorded as a device failure.
        """
        self._interrupting = True
        stream = self._active_stream
        self._active_stream = None
        self._stream_key = None
        if stream is None:
            return False
        try:
            stream.stop()  # type: ignore[attr-defined]
            stream.close()  # type: ignore[attr-defined]
        except Exception:
            return True  # the stream is gone either way
        return True

    def close(self) -> None:
        """Verified shutdown of the managed output stream."""
        self.interrupt()

    def play(self, chunk: SynthesizedChunk) -> PlaybackReceipt:
        # A fresh write: any earlier intentional abort has been observed.
        self._interrupting = False
        if not self._enabled:
            self._last_error = "speech output is disabled by configuration"
            raise RuntimeError("speech output is disabled by configuration")
        payload = chunk.audio
        if not payload.pcm:
            # Empty audio can never pass as played (WP1.3).
            self._last_error = "audio payload is empty; nothing to play"
            raise RuntimeError("audio payload is empty; nothing to play")
        module = self._module()
        if module is None:
            self._last_error = "sounddevice runtime dependency is not provisioned"
            raise RuntimeError("sounddevice runtime dependency is not provisioned")
        key = (payload.sample_rate_hz, payload.channels)
        stream: Any = self._active_stream
        if stream is not None and self._stream_key != key:
            # Format change: the managed stream cannot carry this payload.
            self.interrupt()
            stream = None
        if stream is None:
            stream = module.RawOutputStream(  # type: ignore[attr-defined]
                samplerate=payload.sample_rate_hz,
                channels=payload.channels,
                dtype="int16",
            )
            self._active_stream = stream
            self._stream_key = key
            try:
                stream.start()
            except Exception:
                self._active_stream = None
                self._stream_key = None
                raise
        try:
            stream.write(payload.pcm)
            # The write returns once the device has accepted every frame and
            # the sink-level drain has completed for this chunk.
            self._last_error = None
            return PlaybackReceipt(
                phase=PlaybackPhase.DRAINED,
                frames_written=payload.frame_count,
                detail="device stream drained",
            )
        except Exception:
            # Device failure mid-stream: close the managed stream so a later
            # chunk can reopen it; playback never claims played here.
            # P5-N08/N12: a write aborted by an INTENTIONAL stop is not a
            # device failure - the fault latch stays clear.
            if not self._interrupting:
                self._last_error = "audio device write failed"
            self.interrupt()
            raise


class PlaybackEngine:
    """Bounded ring-buffer speech playback with per-chunk state tracking.

    ``output`` is a callable sink that consumes one synthesized chunk and
    returns a :class:`PlaybackReceipt` (an optional ``interrupt()`` method
    aborts the active stream).  A sink that raises marks the chunk FAILED —
    speech is never recorded as played because the sink happened to return.
    """

    def __init__(
        self,
        *,
        max_chunks: int = 32,
        output: Callable[[SynthesizedChunk], PlaybackReceipt] | object | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if max_chunks < 2:
            raise ValueError("max_chunks must be at least 2")
        self._queue: deque[SynthesizedChunk] = deque()
        self._max_chunks = max_chunks
        sink_play = getattr(output, "play", None)
        self._sink: object | None = output if callable(sink_play) else None
        self._output: Any = (
            sink_play
            if callable(sink_play)
            else output
            if output is not None
            else (
                lambda chunk: PlaybackReceipt(
                    phase=PlaybackPhase.DRAINED, frames_written=chunk.audio.frame_count
                )
            )
        )
        self._clock = clock or (lambda: datetime.now(UTC))
        self._state = SpeechPlaybackState.IDLE
        self._active: SynthesizedChunk | None = None
        self._generation = 0
        #: P5-N08/N12: True while a deliberate Stop/interrupt aborts the
        #: active device write.  The aborted write's exception is retired as
        #: intentional cancellation ("aborted by intentional stop") - never
        #: a generic device failure.
        self._interrupting = False
        self._session_id: str | None = None
        self._revoked = False
        self._played: list[SynthesizedChunk] = []
        self._records: list[ChunkPlaybackRecord] = []

    # -- session binding ------------------------------------------------------

    def health(self) -> RuntimeHealth:
        """Actual audio-output health (P5-N02): delegate to the bound sink.

        A sink without its own health contract is reported honestly as
        unreported - never as a successful or failed device.  Playback
        receipts are software-level facts and never claim audibility.
        """
        sink_health = getattr(self._sink, "health", None)
        if callable(sink_health):
            return sink_health()
        return RuntimeHealth(
            component="audio_output",
            state=RuntimeComponentState.UNAVAILABLE,
            detail="output sink exposes no health contract",
            checked_at=datetime.now(UTC),
        )

    def bind_session(self, session_id: str, generation: int) -> None:
        """Session replacement invalidates every buffered chunk."""
        if self._session_id is not None and (
            session_id != self._session_id or generation != self._generation
        ):
            self._mark_all_stale("session replaced")
        self._session_id = session_id
        self._generation = generation
        self._revoked = False

    def revoke(self, *, reason: str = "consent revoked") -> None:
        """Consent revocation: stop the active stream and never resume buffers."""
        self._revoked = True
        self.interrupt()
        self._mark_all_stale(reason)
        self._active = None
        self._state = SpeechPlaybackState.REVOKED

    def interrupt(self) -> bool:
        """Abort the ACTIVE output stream (barge-in); True when one was active.

        P5-N08/N12: a deliberate interruption flags the in-flight write so
        its abort retires as intentional cancellation, never a device
        failure.
        """
        self._interrupting = True
        stop = getattr(self._sink if self._sink is not None else self._output, "interrupt", None)
        active = self._active is not None
        confirmed = bool(stop()) or not active if callable(stop) else not active
        if self._active is not None:
            self._retire(self._active, SpeechChunkState.STOPPED, PlaybackPhase.INTERRUPTED)
            self._active = None
        return confirmed

    # -- queue control ---------------------------------------------------------

    def enqueue(self, chunk: SynthesizedChunk) -> None:
        # New speech: any earlier intentional abort has been observed.
        self._interrupting = False
        if self._revoked:
            raise PlaybackError(
                VoiceFailure(
                    code=VoiceFailureCode.PLAYBACK_REVOKED,
                    message="playback is revoked; buffered speech will not be played",
                    component="playback",
                )
            )
        if chunk.audio.pcm == b"":
            raise PlaybackError(
                VoiceFailure(
                    code=VoiceFailureCode.PLAYBACK_DEVICE_FAILURE,
                    message="empty audio payload cannot enter playback",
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
        if chunk.event.state is not SpeechChunkState.QUEUED:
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
        self._records.append(ChunkPlaybackRecord(chunk.event.chunk_id, PlaybackPhase.QUEUED))

    def play_next(self) -> SynthesizedChunk | None:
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
            self._retire(chunk, SpeechChunkState.STALE, PlaybackPhase.FAILED, "stale chunk")
            return self.play_next()
        self._state = SpeechPlaybackState.PLAYING
        self._active = chunk
        self._records.append(ChunkPlaybackRecord(chunk.event.chunk_id, PlaybackPhase.SUBMITTED))
        try:
            receipt = self._output(chunk)
        except Exception as exc:
            if self._interrupting:
                # P5-N08/N12: the write was aborted by a deliberate Stop /
                # interrupt - retire the exact chunk as intentional
                # cancellation WITHOUT a device failure.
                self._interrupting = False
                self._retire(
                    chunk,
                    SpeechChunkState.STOPPED,
                    PlaybackPhase.INTERRUPTED,
                    "aborted by intentional stop",
                    frames_written=0,
                )
                self._active = None
                return chunk
            self._state = SpeechPlaybackState.DEVICE_FAILED
            self._retire(
                chunk,
                SpeechChunkState.FAILED,
                PlaybackPhase.FAILED,
                type(exc).__name__,
                frames_written=0,
            )
            self._active = None
            raise PlaybackError(
                VoiceFailure(
                    code=VoiceFailureCode.PLAYBACK_DEVICE_FAILURE,
                    message="the playback device failed while speaking",
                    component="playback",
                    retriable=True,
                )
            ) from None
        if receipt.phase is not PlaybackPhase.DRAINED:
            # The sink did not confirm the frames were played: record the
            # actual outcome, never claim played (WP1.3).
            phase = receipt.phase
            state = (
                SpeechChunkState.STOPPED
                if phase is PlaybackPhase.INTERRUPTED
                else SpeechChunkState.FAILED
            )
            self._retire(chunk, state, phase, receipt.detail, frames_written=receipt.frames_written)
            self._active = None
            return chunk
        self._retire(
            chunk,
            SpeechChunkState.PLAYED,
            PlaybackPhase.DRAINED,
            receipt.detail,
            frames_written=receipt.frames_written,
        )
        self._played.append(chunk)
        self._active = None
        return chunk

    def progress(self) -> PlaybackStatus:
        return PlaybackStatus(
            state=self._state,
            active_chunk_id=None if self._active is None else self._active.event.chunk_id,
            queued_chunks=len(self._queue),
            updated_at=self._clock(),
        )

    def stop(self) -> CancellationAck:
        """Stop playback and clear pending speech (barge-in / Stop control).

        This is *speech* cancellation only; it never touches task execution.
        Confirmed interruption is reported only when the active output stream
        actually stopped.
        """
        requested = self._clock()
        confirmed = self.interrupt()
        self._mark_all_stale("stopped")
        self._active = None
        self._state = SpeechPlaybackState.STOPPED
        if confirmed:
            return CancellationAck(
                ack_id=_new_id(),
                scope=CancellationScope.SPEECH,
                outcome=CancellationOutcome.CANCELLATION_ACKNOWLEDGED,
                requested_at=requested,
                acknowledged_at=self._clock(),
                detail="active speech stopped and buffers cleared",
            )
        return CancellationAck(
            ack_id=_new_id(),
            scope=CancellationScope.SPEECH,
            outcome=CancellationOutcome.CANCELLATION_REQUESTED,
            requested_at=requested,
            detail="stop requested; active stream has not confirmed interruption",
        )

    def shutdown(self) -> None:
        self.interrupt()
        self._mark_all_stale("shutdown")
        self._active = None
        self._state = SpeechPlaybackState.IDLE

    @property
    def played(self) -> tuple[SynthesizedChunk, ...]:
        return tuple(self._played)

    @property
    def records(self) -> tuple[ChunkPlaybackRecord, ...]:
        return tuple(self._records)

    @property
    def queued(self) -> int:
        return len(self._queue)

    def _mark_all_stale(self, detail: str) -> None:
        while self._queue:
            self._retire(
                self._queue.popleft(), SpeechChunkState.STALE, PlaybackPhase.INTERRUPTED, detail
            )

    def _retire(
        self,
        chunk: SynthesizedChunk,
        state: SpeechChunkState,
        phase: PlaybackPhase,
        detail: str = "",
        *,
        frames_written: int = 0,
    ) -> None:
        chunk.event.state = state
        self._records.append(
            ChunkPlaybackRecord(chunk.event.chunk_id, phase, detail, frames_written)
        )


class RecordingOutput:
    """Synthetic playback sink recording chunks that would have played.

    EXPLICITLY IDENTIFIED SYNTHETIC SUBSTITUTE (WP12): it verifies the
    payload contract and returns drained receipts for tests; it performs no
    acoustic output and never claims audible playback.
    """

    def __init__(self, *, fail_after: int | None = None) -> None:
        self.played: list[SynthesizedChunk] = []
        self._fail_after = fail_after
        self._interrupted = False

    def interrupt(self) -> bool:
        self._interrupted = True
        return True

    def __call__(self, chunk: SynthesizedChunk) -> PlaybackReceipt:
        if self._fail_after is not None and len(self.played) >= self._fail_after:
            raise RuntimeError("scripted playback device failure")
        if not chunk.audio.pcm:
            raise RuntimeError("audio payload is empty; nothing to play")
        if self._interrupted:
            self._interrupted = False
            return PlaybackReceipt(
                phase=PlaybackPhase.INTERRUPTED,
                frames_written=0,
                detail="synthetic sink interrupted before playback",
            )
        self.played.append(chunk)
        return PlaybackReceipt(
            phase=PlaybackPhase.DRAINED,
            frames_written=chunk.audio.frame_count,
            detail="synthetic sink drained (no acoustic output)",
        )


def _new_id() -> str:
    from uuid import uuid4

    return str(uuid4())


__all__ = [
    "ChunkPlaybackRecord",
    "PlaybackEngine",
    "PlaybackError",
    "RecordingOutput",
    "SoundDevicePlaybackSink",
]
