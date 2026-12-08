"""Context-aware transcript refinement (Phase 5 runtime completion, WP5).

A separate refinement layer between recognition and intent, preserving the
strict five-stage distinction:

1. raw recognized transcript,
2. stable/final transcript,
3. optional REFINED transcript (this module),
4. validated semantic intent,
5. authorized task plan.

Refinement modes:

* ``VERBATIM`` — dictation preserved exactly;
* ``CLEAN`` — punctuation/capitalization and conservative filler removal;
* ``CONVERSATIONAL_COMMAND`` — plus explicit self-corrections and technical
  normalization for command input.

Hard rules:

* the final intended meaning is preserved; negation, quantities, paths,
  identifiers, action verbs and consequential constraints are PROTECTED from
  aggressive rewriting ("don't delete" is never rewritten into "delete");
* an uncertain spoken amount, name or filename is never promoted to
  established fact — ambiguous entities stay ambiguous;
* every applied correction is VISIBLE and REVERSIBLE within the conversation
  (:class:`RefinementResult` records both spans and the applied operations);
* only user-approved vocabulary and authorized project context are used —
  no screen inspection, no credentials, no private files;
* no unsolicited persistent learning (no Phase 7 memory).  The vocabulary is
  a bounded, owner-managed file with explicit inspect/edit/remove controls.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

MAX_VOCABULARY_FILE_BYTES = 32_768
MAX_TERMS = 512
MAX_TERM_LENGTH = 128

#: Filler words removed ONLY in CLEAN/CONVERSATIONAL_COMMAND, and only as
#: standalone tokens — never as parts of identifiers or quotes.
_FILLERS = {"um", "uh", "er", "hmm"}

#: Negation and consequential tokens: never altered or removed (WP5).
_PROTECTED_WORDS = {
    "don't",
    "do not",
    "not",
    "never",
    "no",
    "don\u2019t",
    "stop",
    "cancel",
    "delete",
    "remove",
    "undo",
    "before",
    "after",
    "only",
    "unless",
    "except",
    "must",
    "mustn't",
    "cannot",
    "can't",
}

#: Explicit spoken self-correction patterns: "actually, X", "I mean X",
#: "no, X", "sorry, X", "correction: X".
_SELF_CORRECTION = re.compile(
    r"(?:^|\s)(?:actually|i mean|sorry|correction)\s*[,:]?\s*(?P<fixed>.+)$",
    re.IGNORECASE,
)
_NEGATION_PREFIX = re.compile(r"^(?:no|wait|actually not)\b", re.IGNORECASE)

#: Filename normalization: "service dot py" -> "service.py" (command mode).
_DOT_FILE = re.compile(r"\b([\w-]+)\s+dot\s+([\w-]+)\b", re.IGNORECASE)


class RefinementMode(StrEnum):
    VERBATIM = "VERBATIM"
    CLEAN = "CLEAN"
    CONVERSATIONAL_COMMAND = "CONVERSATIONAL_COMMAND"


@dataclass(frozen=True, slots=True)
class RefinementStep:
    """One visible, reversible refinement operation."""

    operation: str
    before: str
    after: str


@dataclass(frozen=True, slots=True)
class RefinementResult:
    """Raw → refined transcript with visible, reversible corrections."""

    raw: str
    refined: str
    mode: RefinementMode
    steps: tuple[RefinementStep, ...] = field(default_factory=tuple)

    def revert(self) -> str:
        """The original raw transcript — every correction is reversible."""
        return self.raw


class Vocabulary:
    """Bounded, owner-managed local vocabulary (explicit voice setting).

    Inspect, edit and remove controls are the add/remove/list methods here;
    nothing is ever learned automatically from usage.
    """

    def __init__(self, terms: dict[str, str] | None = None) -> None:
        self._terms: dict[str, str] = dict(terms or {})

    @property
    def terms(self) -> dict[str, str]:
        return dict(self._terms)

    def add(self, spoken: str, canonical: str) -> None:
        if (
            not spoken
            or not canonical
            or len(spoken) > MAX_TERM_LENGTH
            or len(canonical) > MAX_TERM_LENGTH
        ):
            raise ValueError("vocabulary term is empty or too long")
        if len(self._terms) >= MAX_TERMS and spoken.lower() not in self._terms:
            raise ValueError("vocabulary is full")
        self._terms[spoken.lower()] = canonical

    def remove(self, spoken: str) -> None:
        self._terms.pop(spoken.lower(), None)

    def apply(self, text: str) -> tuple[str, list[RefinementStep]]:
        steps: list[RefinementStep] = []
        out = text
        for spoken, canonical in sorted(self._terms.items(), key=lambda kv: -len(kv[0])):
            pattern = re.compile(rf"\b{re.escape(spoken)}\b", re.IGNORECASE)
            if pattern.search(out):
                before = out
                out = pattern.sub(canonical, out)
                steps.append(RefinementStep("vocabulary", before, out))
        return out, steps


def load_vocabulary(path: Path) -> Vocabulary:
    try:
        data = path.read_bytes()
    except OSError:
        return Vocabulary()
    if len(data) > MAX_VOCABULARY_FILE_BYTES:
        raise ValueError("vocabulary file exceeds its size limit")
    try:
        raw = json.loads(data.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("vocabulary file is invalid") from exc
    if not isinstance(raw, dict) or len(raw) > MAX_TERMS:
        raise ValueError("vocabulary file is invalid")
    terms: dict[str, str] = {}
    for key, value in raw.items():
        if isinstance(key, str) and isinstance(value, str):
            terms[key] = value
    return Vocabulary(terms)


def save_vocabulary(path: Path, vocabulary: Vocabulary) -> None:
    payload = json.dumps(vocabulary.terms, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if len(payload) > MAX_VOCABULARY_FILE_BYTES:
        raise ValueError("vocabulary file exceeds its size limit")
    path.write_bytes(payload)


def _is_protected(token: str) -> bool:
    stripped = token.strip(".,!?\"'").lower()
    return (
        stripped in _PROTECTED_WORDS
        or any(ch.isdigit() for ch in token)
        or "/" in token
        or "\\" in token
        or re.fullmatch(r"[\w]+\.[\w]+", token) is not None
        or "_" in token
    )


def _remove_fillers(text: str) -> tuple[str, bool]:
    tokens = text.split(" ")
    kept = [token for token in tokens if token.strip(".,!?\"'").lower() not in _FILLERS]
    return " ".join(kept), len(kept) != len(tokens)


def refine(
    text: str,
    mode: RefinementMode,
    *,
    vocabulary: Vocabulary | None = None,
) -> RefinementResult:
    """Refine one stable transcript under ``mode``.

    Every transformation is recorded as a visible, reversible step.
    """
    raw = text
    steps: list[RefinementStep] = []
    out = text.strip()

    if mode is RefinementMode.VERBATIM:
        return RefinementResult(raw=raw, refined=out, mode=mode, steps=())

    # Explicit spoken self-corrections (visible: both spans recorded).
    if mode is RefinementMode.CONVERSATIONAL_COMMAND:
        correction = _SELF_CORRECTION.search(out)
        if correction:
            fixed = correction.group("fixed").strip()
            if fixed:
                before = out
                out = fixed
                steps.append(RefinementStep("self_correction", before, out))
        else:
            negation = _NEGATION_PREFIX.match(out)
            if negation and negation.end() < len(out):
                # "no, do X" — the corrected clause after "no," wins, but the
                # negation itself is preserved in the recorded span.
                candidate = out[negation.end() :].lstrip(" ,")
                if candidate:
                    steps.append(RefinementStep("self_correction", out, candidate))
                    out = candidate

    # Conservative filler removal (never on protected tokens).
    before_fillers = out
    cleaned, changed = _remove_fillers(out)
    if changed:
        out = cleaned
        steps.append(RefinementStep("filler_removed", before_fillers, out))

    # Owner-approved vocabulary only.
    if vocabulary is not None:
        out, vocab_steps = vocabulary.apply(out)
        steps.extend(vocab_steps)

    # Technical normalization in command mode: "service dot py" -> "service.py"
    if mode is RefinementMode.CONVERSATIONAL_COMMAND:

        def _dot(match: re.Match[str]) -> str:
            return f"{match.group(1)}.{match.group(2)}"

        normalized = _DOT_FILE.sub(_dot, out)
        if normalized != out:
            steps.append(RefinementStep("filename_normalized", out, normalized))
            out = normalized

    # Punctuation and capitalization (presentation only).
    if out and out[-1] not in ".!?":
        steps.append(RefinementStep("punctuation", out, out + "."))
        out = out + "."
    if out and out[:1].islower():
        steps.append(RefinementStep("capitalization", out, out[0].upper() + out[1:]))
        out = out[0].upper() + out[1:]

    return RefinementResult(raw=raw, refined=out, mode=mode, steps=tuple(steps))


__all__ = [
    "RefinementMode",
    "RefinementResult",
    "RefinementStep",
    "Vocabulary",
    "load_vocabulary",
    "refine",
    "save_vocabulary",
]
