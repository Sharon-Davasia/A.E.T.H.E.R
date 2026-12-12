"""Conversational presentation layer (Phase 5 runtime completion, WP14).

The owner requires AETHER to address him as **"Sir"** — a respectful,
JARVIS-style conversational relationship.  The preference is:

* the default AND persisted owner preference ("Sir"),
* applied consistently across spoken responses and conversational text,
* maintained across application restarts, conversation resets and model
  changes (it lives in the owner-editable personality configuration file),
* enforced HERE — the conversational presentation layer — not solely through
  model prompting,
* used naturally within each substantive response (once per response, not
  repeated in every sentence),
* present in greetings, acknowledgements, clarification requests, warnings,
  errors, task updates and completion reports.

Exclusions — "Sir" is NEVER inserted into raw dictation, source code,
filenames, generated documents, structured data or machine-readable
receipts.  Personality never overrides security, accuracy, approval
requirements or honest reporting: this layer rewrites presentation only and
can never alter semantics, quantities, paths or outcomes.

The voice persona is composed, articulate, intelligent, respectful,
proactive within authorized boundaries and occasionally dry-witted.  AETHER
establishes its own vocal identity — it never imitates or clones any real
person's voice.
"""

from __future__ import annotations

import json
from collections import deque
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

MAX_PERSONALITY_FILE_BYTES = 8_192
DEFAULT_PREFERRED_ADDRESS = "Sir"


class ResponseKind(StrEnum):
    """What kind of conversational response is being presented."""

    GREETING = "GREETING"
    ACKNOWLEDGEMENT = "ACKNOWLEDGEMENT"
    CLARIFICATION = "CLARIFICATION"
    WARNING = "WARNING"
    ERROR = "ERROR"
    TASK_UPDATE = "TASK_UPDATE"
    COMPLETION = "COMPLETION"
    CONVERSATION = "CONVERSATION"


#: Response kinds that are substantive conversational output (WP14).
_ADDRESSABLE_KINDS = frozenset(ResponseKind)

#: Natural lead-in patterns; the address opens the response once.
_KIND_OPENERS = {
    ResponseKind.GREETING: None,  # the greeting itself leads
    ResponseKind.ERROR: None,  # "I'm afraid …, Sir." style handled below
}


#: Deterministic acknowledgment phrase families (WP4, P5-N10), keyed by
#: request shape.  Selection is pure phrase bookkeeping - NEVER model
#: inference - and no phrase claims research, file access, execution,
#: approval or completed work.  ``{address}`` is filled from the owner's
#: preferred address; some phrases carry no address for natural variety.
_ACK_FAMILIES: dict[str, tuple[str, ...]] = {
    "explain": (
        "Of course, {address}. Let me explain that for you.",
        "Certainly, {address}. Let me break that down.",
        "Of course, {address}. Let me walk you through it.",
    ),
    "compare": (
        "Right, {address}. Let me compare the two.",
        "Certainly, {address}. Let me compare those.",
        "Of course, {address}. Let me lay the differences out.",
    ),
    "causes": (
        "Understood, {address}. Let me work through the possible causes.",
        "Of course, {address}. Let me think through what could cause that.",
    ),
    "fact": (
        "Of course, {address}. Let me see what information is available.",
        "Certainly, {address}. Let me look at what I have.",
    ),
    "think": (
        "Interesting question, {address}. Give me a moment to think that through.",
        "Ah, I see what you're getting at. Let me elaborate.",
        "Good question, {address}. Let me think that through.",
    ),
}

_ACK_DELAY_SECONDS = 0.7


def _ack_family(utterance: str) -> str:
    """Deterministic request-shape classification (bounded lexical only)."""
    core = utterance.strip().lower()
    for prefix in ("aether", "hey aether", "please", "can you", "could you", "would you"):
        if core.startswith(prefix + " ") or core.startswith(prefix + ","):
            core = core[len(prefix) :].lstrip(" ,")
    if core.startswith(("compare", "contrast", "what's the difference", "what is the difference")):
        return "compare"
    if core.startswith(("why", "what causes", "how come", "what causes")):
        return "causes"
    if core.startswith(
        ("explain", "describe", "tell me", "walk me through", "talk me through", "how")
    ):
        return "explain"
    if core.startswith(("what", "where", "when", "who", "which", "whose")):
        return "fact"
    return "think"


@dataclass
class AcknowledgementPolicy:
    """Varied, deterministic acknowledgment selection (WP4, P5-N10).

    Pure bounded phrase bookkeeping: no model inference, no cloud access,
    no caching.  Phrases rotate per family so the address never becomes
    repetitive, and nothing here ever claims completed work.
    """

    preferred_address: str = DEFAULT_PREFERRED_ADDRESS

    def __post_init__(self) -> None:
        self._rotations: dict[str, deque[str]] = {
            family: deque(phrases) for family, phrases in _ACK_FAMILIES.items()
        }

    def select(self, utterance: str) -> str:
        family = _ack_family(utterance)
        rotation = self._rotations[family]
        phrase = rotation[0]
        rotation.rotate(-1)
        return phrase.replace("{address}", self.preferred_address)


@dataclass(frozen=True, slots=True)
class PersonalityConfig:
    """Owner-managed personality settings (persisted, bounded)."""

    preferred_address: str = DEFAULT_PREFERRED_ADDRESS
    address_enabled: bool = True
    #: Bounded owner pronunciation vocabulary (P5-N09): word-to-spoken-form
    #: substitutions applied to the SPEECH rendering only.  Displayed text,
    #: code, documents and structured receipts are never touched and the
    #: meaning of the answer never changes.
    pronunciation: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.preferred_address or len(self.preferred_address) > 32:
            raise ValueError("preferred address must be 1-32 characters")
        if len(self.pronunciation) > 32:
            raise ValueError("pronunciation vocabulary exceeds 32 entries")
        for word, spoken in self.pronunciation.items():
            if not isinstance(word, str) or not 1 <= len(word.strip()) <= 32:
                raise ValueError("pronunciation words must be 1-32 characters")
            if not isinstance(spoken, str) or not 1 <= len(spoken) <= 64:
                raise ValueError("pronunciation forms must be 1-64 characters")
            if any(ord(ch) < 32 for ch in spoken):
                raise ValueError("pronunciation forms must be printable")


class PresentationLayer:
    """Applies the personal address and persona at presentation time.

    This layer is presentation-only: ``conversational``/``spoken`` may add
    the address; ``dictation``/``structured``/``document`` return the input
    UNCHANGED.  No method may alter the meaning of the text it presents.
    """

    def __init__(self, config: PersonalityConfig | None = None) -> None:
        self._config = config or PersonalityConfig()

    @property
    def config(self) -> PersonalityConfig:
        return self._config

    def conversational(self, text: str, *, kind: ResponseKind = ResponseKind.CONVERSATION) -> str:
        """Present one substantive conversational response with the address.

        The address appears naturally once per response — never repeated in
        every sentence.  A response that already contains the address is
        returned unchanged.
        """
        stripped = text.strip()
        if not stripped:
            return text
        if not self._config.address_enabled or kind not in _ADDRESSABLE_KINDS:
            return text
        address = self._config.preferred_address
        if _contains_address(stripped, address):
            return text
        return _insert_address(stripped, address)

    def spoken(self, text: str, *, kind: ResponseKind = ResponseKind.CONVERSATION) -> str:
        """Spoken form is the SAME conversational form (WP14 consistency)."""
        return self.conversational(text, kind=kind)

    def pronunciation(self) -> dict[str, str]:
        """The bounded owner pronunciation vocabulary (speech-only, P5-N09)."""
        return dict(self._config.pronunciation)

    @staticmethod
    def dictation(text: str) -> str:
        """Raw dictation is presented verbatim — never personalised."""
        return text

    @staticmethod
    def structured(text: str) -> str:
        """Structured data / machine-readable receipts: verbatim."""
        return text

    @staticmethod
    def document(text: str) -> str:
        """Generated documents and source artifacts: verbatim."""
        return text


def _contains_address(text: str, address: str) -> bool:
    lowered = text.lower()
    return f" {address.lower()}" in lowered or lowered.startswith(address.lower() + ",")


def _insert_address(text: str, address: str) -> str:
    """Insert the address once, naturally, at the response opening."""
    lowered = text.lower()
    # Greetings keep their own shape: "Good morning, Sir."
    for greeting in ("good morning", "good afternoon", "good evening", "hello"):
        if lowered.startswith(greeting):
            rest = text[len(greeting) :].lstrip(" .,!")
            opener = f"{greeting[:1].upper()}{greeting[1:]}"
            if rest:
                return f"{opener}, {address}. {rest}"
            return f"{opener}, {address}."
    # Short acknowledgements and completion reports: "Certainly, Sir.",
    # "Completed, Sir. All verification checks have passed."
    for opener in ("certainly", "of course", "absolutely", "yes", "completed", "done"):
        if lowered.startswith(opener):
            rest = text[len(opener) :].lstrip(" .,")
            if rest:
                return f"{text[: len(opener)]}, {address}. {rest}"
            return f"{text[: len(opener)]}, {address}."
    # Default: the address leads the sentence.  Lowercase the first letter
    # only when that is grammatically safe (never the pronoun "I" or an
    # all-caps/acronym opening).
    first_word = text.split(" ", 1)[0]
    is_pronoun_i = first_word == "I" or first_word.startswith(("I'", "I\u2019"))
    if text[:1].isupper() and not text.isupper() and not is_pronoun_i and len(first_word) > 1:
        head = text[0].lower() + text[1:]
    else:
        head = text
    return f"{address}, {head}"


def load_personality(path: Path) -> PersonalityConfig:
    """Load the owner-managed personality file (bounded, validated)."""
    try:
        data = path.read_bytes()
    except OSError:
        return PersonalityConfig()
    if len(data) > MAX_PERSONALITY_FILE_BYTES:
        raise ValueError("personality configuration exceeds its size limit")
    try:
        raw = json.loads(data.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("personality configuration is invalid") from exc
    if not isinstance(raw, dict):
        raise ValueError("personality configuration is invalid")
    address = raw.get("preferred_address", DEFAULT_PREFERRED_ADDRESS)
    enabled = raw.get("address_enabled", True)
    if not isinstance(address, str) or not isinstance(enabled, bool):
        raise ValueError("personality configuration is invalid")
    return PersonalityConfig(preferred_address=address, address_enabled=enabled)


def save_personality(path: Path, config: PersonalityConfig) -> None:
    """Persist the personality configuration (owner-writable, bounded)."""
    payload = json.dumps(
        {"preferred_address": config.preferred_address, "address_enabled": config.address_enabled},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    if len(payload) > MAX_PERSONALITY_FILE_BYTES:
        raise ValueError("personality configuration exceeds its size limit")
    path.write_bytes(payload)


__all__ = [
    "DEFAULT_PREFERRED_ADDRESS",
    "PersonalityConfig",
    "PresentationLayer",
    "ResponseKind",
    "load_personality",
    "save_personality",
]
