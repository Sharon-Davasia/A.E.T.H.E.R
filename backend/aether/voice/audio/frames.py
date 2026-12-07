"""Audio frame primitives and deterministic synthetic audio (Phase 5).

Raw PCM is held in memory only for the lifetime of a session; raw audio
persistence is disabled by default (Work Package E).  Synthetic helpers let
automated tests exercise the pipeline deterministically without any real
microphone (Work Package I: "deterministic audio lifecycle behaviour with
synthetic adapters and suitable synthetic audio").
"""

from __future__ import annotations

import hashlib
import math
import struct
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import uuid4

from aether.voice.contracts import AudioSegmentMeta, VoiceFailure, VoiceFailureCode

MAX_SEGMENT_PCM_BYTES = 16_000_000
MAX_FRAME_PCM_BYTES = 192_000


class MalformedAudioError(Exception):
    """Raised for audio that violates frame or segment bounds."""

    def __init__(self, failure: VoiceFailure) -> None:
        super().__init__(failure.message)
        self.failure = failure


@dataclass(frozen=True, slots=True)
class AudioFrame:
    """One bounded capture frame of 16-bit mono PCM."""

    session_id: str
    generation: int
    sequence: int
    sample_rate_hz: int
    pcm: bytes
    captured_at: datetime

    @property
    def duration_ms(self) -> int:
        return int(len(self.pcm) * 1000 / (2 * self.sample_rate_hz)) if self.sample_rate_hz else 0


def make_frame(
    session_id: str,
    generation: int,
    sequence: int,
    sample_rate_hz: int,
    pcm: bytes,
    captured_at: datetime | None = None,
) -> AudioFrame:
    """Validate and construct a frame; reject malformed audio loudly."""
    if not pcm:
        raise MalformedAudioError(
            VoiceFailure(
                code=VoiceFailureCode.MALFORMED_AUDIO,
                message="audio frame carries no PCM payload",
                component="voice.audio",
            )
        )
    if len(pcm) > MAX_FRAME_PCM_BYTES:
        raise MalformedAudioError(
            VoiceFailure(
                code=VoiceFailureCode.MALFORMED_AUDIO,
                message="audio frame exceeds the maximum frame size",
                component="voice.audio",
            )
        )
    if len(pcm) % 2 != 0:
        raise MalformedAudioError(
            VoiceFailure(
                code=VoiceFailureCode.MALFORMED_AUDIO,
                message="16-bit PCM frames must have an even byte length",
                component="voice.audio",
            )
        )
    if not 8_000 <= sample_rate_hz <= 48_000:
        raise MalformedAudioError(
            VoiceFailure(
                code=VoiceFailureCode.MALFORMED_AUDIO,
                message="audio frame sample rate is outside supported bounds",
                component="voice.audio",
            )
        )
    return AudioFrame(
        session_id=session_id,
        generation=generation,
        sequence=sequence,
        sample_rate_hz=sample_rate_hz,
        pcm=pcm,
        captured_at=captured_at or datetime.now(UTC),
    )


class AudioSegment:
    """An in-memory utterance segment with validated metadata."""

    def __init__(
        self,
        session_id: str,
        generation: int,
        *,
        sample_rate_hz: int,
        started_at: datetime,
    ) -> None:
        self._session_id = session_id
        self._generation = generation
        self._sample_rate_hz = sample_rate_hz
        self._started_at = started_at
        self._ended_at: datetime | None = None
        self._meta: AudioSegmentMeta | None = None
        self._frames: list[AudioFrame] = []
        self._pcm = bytearray()
        self._frame_count = 0

    @property
    def closed(self) -> bool:
        return self._ended_at is not None

    @property
    def meta(self) -> AudioSegmentMeta | None:
        """Segment metadata once closed; ``None`` while still recording."""
        return self._meta

    @property
    def pcm(self) -> bytes:
        return bytes(self._pcm)

    @property
    def frame_count(self) -> int:
        return self._frame_count

    @property
    def duration_ms(self) -> int:
        return int(len(self._pcm) * 1000 / (2 * self._sample_rate_hz))

    def append(self, frame: AudioFrame) -> None:
        if self.closed:
            raise MalformedAudioError(
                VoiceFailure(
                    code=VoiceFailureCode.MALFORMED_AUDIO,
                    message="cannot append to a closed audio segment",
                    component="voice.audio",
                )
            )
        if frame.session_id != self._session_id:
            raise MalformedAudioError(
                VoiceFailure(
                    code=VoiceFailureCode.STALE_EVENT,
                    message="frame belongs to a different listening session",
                    component="voice.audio",
                )
            )
        if frame.generation != self._generation:
            raise MalformedAudioError(
                VoiceFailure(
                    code=VoiceFailureCode.STALE_EVENT,
                    message="frame generation is stale",
                    component="voice.audio",
                )
            )
        if len(self._pcm) + len(frame.pcm) > MAX_SEGMENT_PCM_BYTES:
            raise MalformedAudioError(
                VoiceFailure(
                    code=VoiceFailureCode.BOUND_EXCEEDED,
                    message="audio segment exceeds its maximum size",
                    component="voice.audio",
                )
            )
        self._frames.append(frame)
        self._pcm.extend(frame.pcm)
        self._frame_count += 1

    def close(self, ended_at: datetime) -> AudioSegmentMeta:
        if self.closed:
            raise MalformedAudioError(
                VoiceFailure(
                    code=VoiceFailureCode.DUPLICATE_SUBMISSION,
                    message="audio segment was already closed",
                    component="voice.audio",
                )
            )
        if self._frame_count < 1 or not self._pcm:
            raise MalformedAudioError(
                VoiceFailure(
                    code=VoiceFailureCode.UTTERANCE_TOO_SHORT,
                    message="audio segment contains no frames",
                    component="voice.audio",
                )
            )
        self._ended_at = ended_at
        self._meta = AudioSegmentMeta(
            segment_id=str(uuid4()),
            session_id=self._session_id,
            generation=self._generation,
            started_at=self._started_at,
            ended_at=ended_at,
            sample_rate_hz=self._sample_rate_hz,
            channels=1,
            frame_count=self._frame_count,
            pcm_bytes=len(self._pcm),
            pcm_sha256=hashlib.sha256(bytes(self._pcm)).hexdigest(),
        )
        return self._meta


# ---------------------------------------------------------------------------
# Deterministic synthetic audio for tests
# ---------------------------------------------------------------------------


def synth_silence(duration_ms: int, sample_rate_hz: int = 16_000) -> bytes:
    samples = int(sample_rate_hz * duration_ms / 1000)
    return b"\x00\x00" * samples


def synth_tone(
    duration_ms: int,
    sample_rate_hz: int = 16_000,
    *,
    frequency_hz: float = 440.0,
    amplitude: float = 0.4,
) -> bytes:
    """Deterministic sine tone, 16-bit little-endian mono."""
    samples = int(sample_rate_hz * duration_ms / 1000)
    peak = int(32_767 * max(0.0, min(1.0, amplitude)))
    values = [
        int(peak * math.sin(2.0 * math.pi * frequency_hz * index / sample_rate_hz))
        for index in range(samples)
    ]
    return struct.pack(f"<{samples}h", *values)


def frame_chunks(pcm: bytes, sample_rate_hz: int, frame_ms: int) -> list[bytes]:
    """Split PCM into fixed-duration frame payloads."""
    bytes_per_frame = 2 * int(sample_rate_hz * frame_ms / 1000)
    if bytes_per_frame <= 0:
        raise ValueError("frame_ms must produce at least one sample")
    return [
        pcm[offset : offset + bytes_per_frame] for offset in range(0, len(pcm), bytes_per_frame)
    ]


def pcm_rms(pcm: bytes) -> float:
    """Root-mean-square amplitude of 16-bit mono PCM in [0.0, 1.0]."""
    if len(pcm) < 2:
        return 0.0
    count = len(pcm) // 2
    values = struct.unpack(f"<{count}h", pcm[: count * 2])
    square_sum = sum((sample / 32_768.0) ** 2 for sample in values)
    return math.sqrt(square_sum / count)
