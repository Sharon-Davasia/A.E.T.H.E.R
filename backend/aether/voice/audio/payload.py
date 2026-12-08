"""Bounded internal audio payload contracts (Phase 5 runtime completion, WP1.3).

The public :class:`~aether.voice.contracts.SpeechChunk` is UI event metadata
only — it never carries PCM.  Real audio crosses the synthesis → playback
boundary exclusively through :class:`AudioPayload`, a bounded, strictly
validated internal contract:

* PCM payload (controlled buffer reference; never streamed from disk),
* sample rate, channel count, sample format,
* frame count,
* and, via :class:`SynthesizedChunk`, the sequence number, session identity,
  generation and request identity it belongs to.

Empty, malformed, unsupported and stale audio is rejected at construction or
at the sink — playback can never appear successful without audible output,
and speech is never marked played merely because a sink returned without an
exception: the sink must report a drained receipt for that.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Literal

from aether.voice.contracts import SpeechChunk

#: 30 s of 48 kHz stereo 16-bit PCM — far beyond any single response chunk.
MAX_PCM_BYTES = 30 * 48_000 * 2 * 2
MIN_SAMPLE_RATE_HZ = 8_000
MAX_SAMPLE_RATE_HZ = 48_000
SAMPLE_FORMAT: Literal["s16le"] = "s16le"


class AudioPayloadError(ValueError):
    """An audio payload was empty, malformed or unsupported."""


@dataclass(frozen=True, slots=True)
class AudioPayload:
    """One bounded buffer of interleaved signed 16-bit little-endian PCM."""

    pcm: bytes
    sample_rate_hz: int
    channels: int
    sample_format: Literal["s16le"]
    frame_count: int

    def __post_init__(self) -> None:
        if not isinstance(self.pcm, bytes | bytearray):
            raise AudioPayloadError("audio payload must be a bytes buffer")
        pcm = bytes(self.pcm)
        if not pcm:
            raise AudioPayloadError("audio payload is empty")
        if len(pcm) > MAX_PCM_BYTES:
            raise AudioPayloadError("audio payload exceeds its bounded size")
        if self.sample_rate_hz < MIN_SAMPLE_RATE_HZ or self.sample_rate_hz > MAX_SAMPLE_RATE_HZ:
            raise AudioPayloadError("audio sample rate is unsupported")
        if self.channels not in (1, 2):
            raise AudioPayloadError("audio channel count is unsupported")
        if self.sample_format != SAMPLE_FORMAT:
            raise AudioPayloadError("audio sample format is unsupported")
        bytes_per_frame = 2 * self.channels
        if len(pcm) % bytes_per_frame:
            raise AudioPayloadError("audio payload is malformed (partial frame)")
        expected = len(pcm) // bytes_per_frame
        if self.frame_count != expected:
            raise AudioPayloadError("audio frame count does not match the PCM payload")

    @classmethod
    def from_s16le(cls, pcm: bytes, *, sample_rate_hz: int, channels: int = 1) -> AudioPayload:
        bytes_per_frame = 2 * channels
        frames = len(pcm) // bytes_per_frame if pcm else 0
        return cls(
            pcm=bytes(pcm),
            sample_rate_hz=sample_rate_hz,
            channels=channels,
            sample_format=SAMPLE_FORMAT,
            frame_count=frames,
        )

    @property
    def duration_ms(self) -> int:
        return int(self.frame_count * 1000 / self.sample_rate_hz)


class PlaybackPhase(StrEnum):
    """Where one synthesized chunk is in the playback pipeline.

    Distinguishes queued, submitted (frames handed to the device), drained
    (the device finished playing them — the ONLY phase that may be recorded
    as played), interrupted and failed playback.
    """

    QUEUED = "QUEUED"
    SUBMITTED = "SUBMITTED"
    DRAINED = "DRAINED"
    INTERRUPTED = "INTERRUPTED"
    FAILED = "FAILED"


@dataclass(frozen=True, slots=True)
class PlaybackReceipt:
    """What the output sink actually did with one audio payload."""

    phase: PlaybackPhase
    frames_written: int
    detail: str = ""


@dataclass(frozen=True, slots=True)
class SynthesizedChunk:
    """Internal synthesis result: public UI metadata + the real PCM payload.

    Identity fields (request id, session id, generation, sequence) must agree
    between the event and the audio so stale or cross-session audio can never
    be presented or played.
    """

    event: SpeechChunk
    audio: AudioPayload

    def __post_init__(self) -> None:
        event = self.event
        if event.sequence < 0:
            raise AudioPayloadError("synthesized chunk sequence is invalid")
        if not event.session_id or not event.request_id or event.generation < 1:
            raise AudioPayloadError("synthesized chunk identity is invalid")

    # Identity views used by the playback boundary.
    @property
    def request_id(self) -> str:
        return self.event.request_id

    @property
    def session_id(self) -> str:
        return self.event.session_id

    @property
    def generation(self) -> int:
        return self.event.generation

    @property
    def sequence(self) -> int:
        return self.event.sequence


#: One synthesis request produces one bounded ordered sequence.
SynthesisOutput = tuple[SynthesizedChunk, ...]

__all__ = [
    "MAX_PCM_BYTES",
    "AudioPayload",
    "AudioPayloadError",
    "PlaybackPhase",
    "PlaybackReceipt",
    "SynthesisOutput",
    "SynthesizedChunk",
]
