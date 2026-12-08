"""Audio pipeline adapters for the AETHER OS voice module (Phase 5)."""

from __future__ import annotations

from aether.voice.audio.frames import (
    AudioFrame,
    AudioSegment,
    MalformedAudioError,
    make_frame,
    pcm_rms,
    synth_silence,
    synth_tone,
)

__all__ = [
    "AudioFrame",
    "AudioSegment",
    "MalformedAudioError",
    "make_frame",
    "pcm_rms",
    "synth_silence",
    "synth_tone",
]
