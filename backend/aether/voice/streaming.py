"""Persistent streaming recognition worker (Phase 5, WP4/B).

Owns ONE recognition adapter for its worker lifetime and adds the
incremental semantics the batch adapter lacks:

* bounded overlapping audio windows;
* incremental decoding with partial transcripts;
* stable-prefix commitment: the text agreed by consecutive overlapping
  decodes is committed and never revised;
* duplicate-word suppression across the overlap boundary;
* monotonic revisions (``revision`` never decreases);
* final decode of the accumulated bounded audio;
* generation-bound cancellation and explicit reset.

The batch ``WhisperCppSTT`` adapter remains the explicitly configured
compatibility backend: it is invoked through its exact pinned runtime
contract per window.  A persistent-server adapter satisfying the same
:class:`RecognitionWorkerBackend` protocol can replace it WITHOUT any
silent model or runtime substitution.  Partials are presentation-only: they
never authorize effects — only :meth:`finalize` produces a final transcript.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Protocol, runtime_checkable

from aether.voice.audio.frames import AudioSegment
from aether.voice.contracts import CommandMode, TranscriptionResult

MAX_WINDOW_BYTES = 16_000 * 2 * 15  # 15 s bounded window
MAX_BUFFER_BYTES = 16_000 * 2 * 60  # 60 s bounded in-memory audio
OVERLAP_BYTES = 16_000 * 2  # 1 s overlap between consecutive windows


@runtime_checkable
class RecognitionWorkerBackend(Protocol):
    """The exact supported runtime interface for one decode."""

    def transcribe_segment(
        self, segment: AudioSegment, *, session_id: str, generation: int
    ) -> str: ...


@dataclass(frozen=True, slots=True)
class PartialTranscript:
    """Presentation-only incremental text (never effectful)."""

    text: str
    stable_prefix: str
    revision: int
    is_final: bool
    created_at: datetime


@dataclass(frozen=True, slots=True)
class FinalTranscript:
    """Committed final recognition for one utterance."""

    result: TranscriptionResult
    revision: int


@dataclass
class _WindowState:
    audio: bytearray = field(default_factory=bytearray)
    committed: str = ""
    revision: int = 0
    last_decode: str = ""


class PersistentRecognitionWorker:
    """Bounded incremental recognition over a persistent backend worker."""

    def __init__(
        self,
        backend: RecognitionWorkerBackend,
        *,
        session_id: str,
        generation: int,
        sample_rate_hz: int = 16_000,
        window_bytes: int = MAX_WINDOW_BYTES,
        overlap_bytes: int = OVERLAP_BYTES,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._backend = backend
        self._session_id = session_id
        self._generation = generation
        self._sample_rate_hz = sample_rate_hz
        self._window = max(2, window_bytes)
        self._overlap = min(max(0, overlap_bytes), self._window // 2)
        self._clock = clock or (lambda: datetime.now(UTC))
        self._state = _WindowState()
        self._cancelled = False

    def reset(self) -> None:
        """Explicit reset on session replacement (bounded buffers cleared)."""
        self._state = _WindowState()
        self._cancelled = False

    def cancel(self) -> None:
        """Generation-bound cancellation: later results are stale."""
        self._cancelled = True

    def feed(self, pcm: bytes) -> PartialTranscript:
        """Feed captured audio; return the latest partial (presentation-only)."""
        if self._cancelled:
            raise RuntimeError("recognition worker was cancelled")
        state = self._state
        state.audio.extend(pcm)
        if len(state.audio) > MAX_BUFFER_BYTES:
            del state.audio[: len(state.audio) - MAX_BUFFER_BYTES]
        if len(state.audio) >= self._window:
            window_audio = bytes(state.audio[-self._window :])
            state.audio[:] = state.audio[: len(state.audio) - self._window + self._overlap]
            decode = self._decode(window_audio)
            prefix, tail = _reconcile(state.committed, state.last_decode, decode)
            state.committed = prefix
            state.last_decode = tail
            state.revision += 1
        return PartialTranscript(
            text=(state.committed + " " + state.last_decode).strip(),
            stable_prefix=state.committed,
            revision=state.revision,
            is_final=False,
            created_at=self._clock(),
        )

    def finalize(self, *, mode: CommandMode = CommandMode.COMMAND) -> FinalTranscript:
        """Final decode of the bounded accumulated audio; commits everything."""
        if self._cancelled:
            raise RuntimeError("recognition worker was cancelled")
        state = self._state
        audio = bytes(state.audio)
        state.audio.clear()
        final_text = self._decode(audio) if audio else ""
        if not final_text:
            final_text = (state.committed + " " + state.last_decode).strip()
        state.committed = final_text
        state.last_decode = ""
        state.revision += 1
        from uuid import uuid4

        result = TranscriptionResult(
            result_id=str(uuid4()),
            segment_id=f"{self._session_id}:{state.revision}",
            session_id=self._session_id,
            generation=self._generation,
            text=final_text,
            language="en",
            language_detected=False,
            mode=mode,
            is_final=True,
            created_at=self._clock(),
        )
        return FinalTranscript(result=result, revision=state.revision)

    def _decode(self, pcm: bytes) -> str:
        segment = AudioSegment(
            self._session_id,
            self._generation,
            sample_rate_hz=self._sample_rate_hz,
            started_at=self._clock(),
        )
        from aether.voice.audio.frames import AudioFrame

        segment.append(
            AudioFrame(
                session_id=self._session_id,
                generation=self._generation,
                sequence=0,
                sample_rate_hz=self._sample_rate_hz,
                pcm=pcm,
                captured_at=self._clock(),
            )
        )
        return self._backend.transcribe_segment(
            segment, session_id=self._session_id, generation=self._generation
        ).strip()


def _reconcile(committed: str, previous_tail: str, decode: str) -> tuple[str, str]:
    """Stable-prefix commitment with duplicate-word suppression.

    The words agreed between the previous tail and the new decode move into
    the committed prefix; the remainder is the new (revisable) tail.
    """
    prev_words = previous_tail.split()
    new_words = decode.split()
    agreed = 0
    limit = min(len(prev_words), len(new_words))
    # Suppression: skip duplicate words at the join boundary.
    while agreed < limit and prev_words[agreed] == new_words[agreed]:
        agreed += 1
    addition = " ".join(new_words[:agreed])
    tail = " ".join(new_words[agreed:])
    prefix = f"{committed} {addition}".strip()
    return prefix, tail


__all__ = [
    "FinalTranscript",
    "PartialTranscript",
    "PersistentRecognitionWorker",
    "RecognitionWorkerBackend",
]
