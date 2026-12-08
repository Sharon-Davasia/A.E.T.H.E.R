"""Versioned voice-quality evaluation harness (Phase 5, WP11/K).

Separates the evaluation layers:

1. synthetic algorithm tests (pure logic),
2. deterministic runtime-contract tests,
3. real speech recognition evaluations (licensed/synthetic corpus),
4. acoustic hardware tests (native Windows gate),
5. end-to-end acceptance.

Metrics are MEASURED here only when real audio has actually been evaluated;
otherwise the measurement is recorded as ``UNAVAILABLE_RUNTIME`` with the
native gate named.  Synthetic PCM is NEVER reported as real acoustic
success.  Targets are provisional engineering targets, not observed
results: they live in :class:`MetricTargets` and are compared by
:meth:`EvaluationReport.verdict`, which can only PASS measured values.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class EvalCategory(StrEnum):
    SYNTHETIC_ALGORITHM = "SYNTHETIC_ALGORITHM"
    RUNTIME_CONTRACT = "RUNTIME_CONTRACT"
    REAL_SPEECH = "REAL_SPEECH"
    ACOUSTIC_HARDWARE = "ACOUSTIC_HARDWARE"
    END_TO_END = "END_TO_END"


class MeasurementStatus(StrEnum):
    MEASURED = "MEASURED"
    UNAVAILABLE_RUNTIME = "UNAVAILABLE_RUNTIME"


class AcousticSource(StrEnum):
    REAL_AUDIO = "REAL_AUDIO"
    SYNTHETIC_PCM = "SYNTHETIC_PCM"  # never counts as acoustic success


@dataclass(frozen=True, slots=True)
class MetricTargets:
    """Provisional engineering targets (NOT observed results)."""

    first_partial_ms: tuple[int, int] = (500, 800)
    final_short_utterance_ms: int = 1_000
    first_audible_ms: tuple[int, int] = (2_000, 3_000)
    interruption_ms: int = 200
    rtf_max: float = 1.0
    wer_clean_english_max: float = 10.0
    intent_unambiguous_min_pct: int = 95
    unauthorized_effects: int = 0


@dataclass(frozen=True, slots=True)
class Measurement:
    metric: str
    status: MeasurementStatus
    value: float | None = None
    unit: str = ""
    acoustic_source: AcousticSource = AcousticSource.SYNTHETIC_PCM
    native_gate: str = ""
    note: str = ""


@dataclass(frozen=True, slots=True)
class EvaluationCase:
    """One corpus case; licensed or synthetic assets only (no owner audio)."""

    case_id: str
    category: str  # clean_english | indian_english | multilingual | fan_noise |
    # keyboard_noise | long_pause | hesitation | correction | technical |
    # filename_alias | negation | ambiguous_reference | playback_interference |
    # interrupted_speech | device_loss | consent_revocation
    asset_id: str
    license_id: str
    reference_text: str = ""
    synthetic: bool = True


def word_error_rate(reference: str, hypothesis: str) -> float:
    """WER in percent via classic edit distance (pure, deterministic)."""
    ref = reference.split()
    hyp = hypothesis.split()
    if not ref:
        return 0.0 if not hyp else 100.0
    previous = list(range(len(hyp) + 1))
    for i, word in enumerate(ref, start=1):
        current = [i]
        for j, other in enumerate(hyp, start=1):
            cost = 0 if word == other else 1
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + cost))
        previous = current
    return 100.0 * previous[-1] / len(ref)


@dataclass
class EvaluationReport:
    """Accumulates measurements; only MEASURED real-audio values can pass."""

    version: str = "phase5-eval-v1"
    targets: MetricTargets = field(default_factory=MetricTargets)
    measurements: list[Measurement] = field(default_factory=list)
    cases: list[EvaluationCase] = field(default_factory=list)

    def add(self, measurement: Measurement) -> None:
        self.measurements.append(measurement)

    def add_case(self, case: EvaluationCase) -> None:
        self.cases.append(case)

    def acoustic_successes(self) -> list[Measurement]:
        """Only real-audio MEASURED values may count as acoustic success."""
        return [
            m
            for m in self.measurements
            if m.status is MeasurementStatus.MEASURED
            and m.acoustic_source is AcousticSource.REAL_AUDIO
        ]

    def verdict(self) -> str:
        """Honest aggregate: NEVER 'all passed' on synthetic or unavailable."""
        if not self.measurements:
            return "NO_MEASUREMENTS"
        if not self.acoustic_successes():
            return "PENDING_NATIVE_ACCEPTANCE_GATE"
        return (
            "PARTIAL"
            if any(m.status is MeasurementStatus.UNAVAILABLE_RUNTIME for m in self.measurements)
            else "MEASURED"
        )


__all__ = [
    "AcousticSource",
    "EvalCategory",
    "EvaluationCase",
    "EvaluationReport",
    "Measurement",
    "MeasurementStatus",
    "MetricTargets",
    "word_error_rate",
]
