"""AETHER OS voice pipeline (Phase 5: local voice and ambient desktop UX).

Cohesive offline audio pipeline: microphone consent -> wake word or
push-to-talk -> VAD -> local STT -> validated intent boundary -> local TTS.
The voice lifecycle is deliberately separate from task execution: a voice
session completing never implies a computer action succeeded.
"""

from __future__ import annotations

from aether.voice.contracts import VOICE_CONTRACT_VERSION, VoiceConfig, VoiceFailure
from aether.voice.lifecycle import (
    IllegalVoiceTransition,
    VoiceLifecycle,
    VoiceLifecycleState,
)
from aether.voice.permissions import (
    MicrophonePermissionController,
    MicrophonePermissionError,
)
from aether.voice.service import VoiceService, VoiceServiceError

__all__ = [
    "VOICE_CONTRACT_VERSION",
    "IllegalVoiceTransition",
    "MicrophonePermissionController",
    "MicrophonePermissionError",
    "VoiceConfig",
    "VoiceFailure",
    "VoiceLifecycle",
    "VoiceLifecycleState",
    "VoiceService",
    "VoiceServiceError",
]
