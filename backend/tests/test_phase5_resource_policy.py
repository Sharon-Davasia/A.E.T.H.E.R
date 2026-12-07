"""Phase 5 resource policy and admission control (Work Package H)."""

from __future__ import annotations

import pytest

from aether.voice.contracts import VoiceResourcePolicy
from aether.voice.resources import (
    JOB_LLM,
    JOB_STT,
    JOB_TTS,
    AdmissionDenied,
    ResourceGovernor,
)


def test_profiles_are_explicit() -> None:
    for policy in VoiceResourcePolicy:
        governor = ResourceGovernor(policy)
        assert governor.policy is policy
        assert governor.profile_threads()["stt_threads"] >= 1


def test_admission_is_bounded() -> None:
    governor = ResourceGovernor(VoiceResourcePolicy.BALANCED)
    governor.admit("job-1", JOB_STT)
    with pytest.raises(AdmissionDenied) as excinfo:
        governor.admit("job-2", JOB_TTS)
    assert excinfo.value.failure.retriable is True
    assert governor.typed_degraded is True
    governor.release("job-1")
    assert governor.typed_degraded is False
    governor.admit("job-2", JOB_TTS)
    assert governor.active_jobs == (JOB_TTS,)


def test_llm_and_audio_do_not_overlap_under_balanced() -> None:
    governor = ResourceGovernor(VoiceResourcePolicy.BALANCED)
    governor.admit("llm-1", JOB_LLM)
    with pytest.raises(AdmissionDenied):
        governor.admit("stt-1", JOB_STT)
    governor.release("llm-1")

    governor.admit("stt-1", JOB_STT)
    with pytest.raises(AdmissionDenied):
        governor.admit("llm-2", JOB_LLM)


def test_performance_allows_concurrent_heavy_jobs() -> None:
    governor = ResourceGovernor(VoiceResourcePolicy.PERFORMANCE)
    governor.admit("stt-1", JOB_STT)
    governor.admit("tts-1", JOB_TTS)  # allowed under performance policy
    with pytest.raises(AdmissionDenied):
        governor.admit("stt-2", JOB_STT)


def test_unknown_job_class_is_rejected() -> None:
    governor = ResourceGovernor()
    with pytest.raises(ValueError):
        governor.admit("x", "mining")


def test_degrade_to_typed_is_explicit_not_quiet() -> None:
    governor = ResourceGovernor(VoiceResourcePolicy.QUIET)
    governor.admit("llm-1", JOB_LLM)
    with pytest.raises(AdmissionDenied) as excinfo:
        governor.admit("stt-1", JOB_STT)
    # The caller is told to degrade to typed interaction; nothing is dropped
    # silently and no security boundary is weakened.
    assert "typed" in excinfo.value.failure.message or "wait" in excinfo.value.failure.message
