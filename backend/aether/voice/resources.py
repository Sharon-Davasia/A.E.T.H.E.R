"""Voice resource policy and admission control (Phase 5, Work Package H).

Quiet / Balanced / Performance profiles consistent with the Master
Specification.  Lazy loading, bounded worker concurrency and
resource-aware admission keep heavyweight audio and LLM workloads from
running simultaneously.  Under resource pressure the pipeline degrades
safely to typed interaction — security boundaries are never weakened as a
performance optimisation.
"""

from __future__ import annotations

from aether.voice.contracts import (
    VoiceFailure,
    VoiceFailureCode,
    VoiceResourcePolicy,
)

# Heavy job classes tracked for mutual exclusion.
JOB_STT = "stt"
JOB_TTS = "tts"
JOB_LLM = "llm"

_PROFILES: dict[VoiceResourcePolicy, dict[str, int]] = {
    VoiceResourcePolicy.QUIET: {
        "max_concurrent_heavy_jobs": 1,
        "stt_threads": 2,
        "tts_threads": 1,
    },
    VoiceResourcePolicy.BALANCED: {
        "max_concurrent_heavy_jobs": 1,
        "stt_threads": 4,
        "tts_threads": 2,
    },
    VoiceResourcePolicy.PERFORMANCE: {
        "max_concurrent_heavy_jobs": 2,
        "stt_threads": 8,
        "tts_threads": 4,
    },
}


class AdmissionDenied(Exception):
    """Raised when a heavy job cannot be admitted right now."""

    def __init__(self, failure: VoiceFailure) -> None:
        super().__init__(failure.message)
        self.failure = failure


class ResourceGovernor:
    """Admission control for heavy voice/LLM jobs.

    Invariants:

    * at most ``max_concurrent_heavy_jobs`` heavy jobs run at once;
    * the LLM slot and heavyweight audio slots never run simultaneously on
      Quiet/Balanced (the target laptop holds one primary LLM in GPU memory
      and audio workloads default to CPU);
    * when over pressure the caller is told to degrade to typed input
      instead of silently queueing unbounded work.
    """

    def __init__(
        self,
        policy: VoiceResourcePolicy = VoiceResourcePolicy.BALANCED,
        *,
        max_concurrent_heavy_jobs: int | None = None,
    ) -> None:
        self._policy = policy
        profile = _PROFILES[policy]
        self._max_jobs = max_concurrent_heavy_jobs or int(profile["max_concurrent_heavy_jobs"])
        self._active: dict[str, str] = {}
        self._typed_degraded = False

    @property
    def policy(self) -> VoiceResourcePolicy:
        return self._policy

    @property
    def active_jobs(self) -> tuple[str, ...]:
        return tuple(self._active.values())

    @property
    def typed_degraded(self) -> bool:
        """True while the pipeline is degraded to typed interaction."""
        return self._typed_degraded

    def admit(self, job_id: str, job_class: str) -> None:
        if job_class not in {JOB_STT, JOB_TTS, JOB_LLM}:
            raise ValueError(f"unknown heavy job class: {job_class}")
        if len(self._active) >= self._max_jobs:
            self._typed_degraded = True
            raise AdmissionDenied(
                VoiceFailure(
                    code=VoiceFailureCode.QUEUE_FULL,
                    message=(
                        "resource policy is at its heavy-job limit; degrade to typed interaction"
                    ),
                    component="voice.resources",
                    retriable=True,
                )
            )
        if (
            job_class != JOB_LLM
            and any(cls == JOB_LLM for cls in self._active.values())
            and self._policy is not VoiceResourcePolicy.PERFORMANCE
        ):
            self._typed_degraded = True
            raise AdmissionDenied(
                VoiceFailure(
                    code=VoiceFailureCode.QUEUE_FULL,
                    message=(
                        "the local LLM is active; audio workloads wait under "
                        f"{self._policy.value} policy"
                    ),
                    component="voice.resources",
                    retriable=True,
                )
            )
        if (
            job_class == JOB_LLM
            and self._policy is not VoiceResourcePolicy.PERFORMANCE
            and any(cls in {JOB_STT, JOB_TTS} for cls in self._active.values())
        ):
            self._typed_degraded = True
            raise AdmissionDenied(
                VoiceFailure(
                    code=VoiceFailureCode.QUEUE_FULL,
                    message=(
                        "heavy audio work is active; the LLM request waits "
                        f"under {self._policy.value} policy"
                    ),
                    component="voice.resources",
                    retriable=True,
                )
            )
        self._active[job_id] = job_class

    def release(self, job_id: str) -> None:
        self._active.pop(job_id, None)
        if not self._active:
            self._typed_degraded = False

    def profile_threads(self) -> dict[str, int]:
        return dict(_PROFILES[self._policy])


__all__ = [
    "JOB_LLM",
    "JOB_STT",
    "JOB_TTS",
    "AdmissionDenied",
    "ResourceGovernor",
]
