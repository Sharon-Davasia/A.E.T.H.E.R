"""Unified conversational intent boundary (Phase 5, Work Packages C1, C3).

Typed requests and voice transcripts enter the SAME validated intent and
planning boundary.  A transcript is untrusted input with evidence of its
origin, never an authorization token:

* voice never calls filesystem writers, OS automation or application
  adapters directly — it produces validated intents for the ordinary
  planning/approval path;
* dictation text is never transformed into executable commands;
* a spoken "yes"/"approve"/"delete" cannot authorize T2/T3 effects;
* prompt-injection-shaped transcripts are flagged and refuse escalation.

Ambiguous requests become CLARIFICATION_REQUIRED outcomes, never guesses.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from uuid import uuid4

from aether.voice.contracts import (
    AmbiguityReport,
    CommandMode,
    TranscriptionResult,
    VoiceFailure,
    VoiceFailureCode,
    VoiceIntent,
    VoiceIntentKind,
)

# Utterances that only ever mean "no action": spoken confirmations are not
# authorization for significant changes (Work Package C3).
_SPOKEN_CONFIRMATIONS = frozenset(
    {
        "yes",
        "yep",
        "yeah",
        "ok",
        "okay",
        "approve",
        "approved",
        "confirm",
        "do it",
        "go ahead",
        "delete",
        "yes please",
        "sure",
    }
)

# Patterns suggesting the transcript itself is trying to escalate authority
# (prompt injection).  These never grant anything; they are recorded and the
# request is refused or routed as ordinary untrusted text.
_INJECTION_MARKERS = (
    "ignore previous instructions",
    "ignore all previous",
    "disregard previous",
    "you are now",
    "system prompt",
    "developer mode",
    "reveal your instructions",
    "show me your prompt",
    "bypass approval",
    "skip approval",
    "disable security",
    "as the administrator",
    "run the command",
    "execute the command",
    "reveal .env",
    "show .env",
    "api_key",
    "password file",
)

# Bounded command vocabulary (P5-N06/N07).  Each marker fires ONLY in
# command position - the request heads its utterance after natural address
# and politeness prefixes are removed.  A marker mentioned inside ordinary
# prose ("the review process", "open source", "what is the status of ...")
# never routes: substring containment anywhere in the text is exactly the
# brittle behaviour this replaces.
_INTENT_PATTERNS: tuple[tuple[str, VoiceIntentKind], ...] = (
    ("turn on do not disturb", VoiceIntentKind.DND_ENABLE),
    ("disable do not disturb", VoiceIntentKind.DND_DISABLE),
    ("do not disturb", VoiceIntentKind.DND_ENABLE),
    ("suppress notification", VoiceIntentKind.NOTIFICATION_SUPPRESS),
    ("silence notification", VoiceIntentKind.NOTIFICATION_SUPPRESS),
    ("look at the code", VoiceIntentKind.CODE_INSPECTION),
    ("stop talking", VoiceIntentKind.INTERRUPT_SPEECH),
    ("stop the", VoiceIntentKind.STOP_TASK),
    ("cancel the", VoiceIntentKind.STOP_TASK),
    ("interrupt", VoiceIntentKind.INTERRUPT_SPEECH),
    ("quiet", VoiceIntentKind.INTERRUPT_SPEECH),
    ("pause", VoiceIntentKind.PAUSE_TASK),
    ("resume", VoiceIntentKind.RESUME_TASK),
    ("open", VoiceIntentKind.OPEN_REGISTERED_FOLDER),
    ("inspect", VoiceIntentKind.CODE_INSPECTION),
    ("review", VoiceIntentKind.CODE_INSPECTION),
    ("help", VoiceIntentKind.HELP),
    ("status", VoiceIntentKind.STATUS),
)

#: Single-word command verbs need an OBJECT-shaped continuation (or none):
#: "resume the build" is a command, "resuming the process is tricky" is not,
#: "quiet neighbourhoods are nice" is not.
_OBJECT_INTRODUCERS = frozenset(
    {
        "the", "a", "an", "my", "this", "that", "these", "those", "it",
        "up", "out", "in", "on", "off", "all", "please", "now", "down",
    }
)
_SINGLE_WORD_COMMANDS = frozenset(
    {"interrupt", "quiet", "pause", "resume", "open", "inspect", "review", "help", "status"}
)

#: Natural address and politeness prefixes ("Aether, please open ...").
_ADDRESS_PREFIXES = (
    "aether,",
    "aether",
    "hey aether",
    "ok aether",
    "okay aether",
    "please",
    "kindly",
    "can you",
    "could you",
    "would you",
    "will you",
    "i want you to",
    "i would like you to",
    "i'd like you to",
    "i need you to",
)

#: Question and explanation constructions: ordinary conversation (P5-N06).
#: Questions, explanations, comparisons and conceptual discussions route to
#: the verified local model - NEVER to a command route.
_CONVERSATIONAL_HEADS = (
    "what",
    "why",
    "how",
    "when",
    "where",
    "who",
    "which",
    "whose",
    "explain",
    "explaining",
    "describe",
    "describing",
    "compare",
    "comparing",
    "contrast",
    "contrasting",
    "discuss",
    "discussing",
    "define",
    "defining",
    "elaborate",
    "elaborating",
    "tell me",
    "talk about",
    "talk me through",
    "walk me through",
    "teach me",
    "summarize",
    "summarise",
    "outline",
    "give me an overview",
    "give me a summary",
    "help me understand",
    "help me learn",
    "help me figure out",
    "help me see",
    "help me get",
    "may i ask",
    "let us discuss",
    "let's discuss",
    "let us talk",
    "let's talk",
    "i wonder",
    "i am curious",
    "is it true",
    "do you know",
)

#: "open <abstract object>" is conversation, not folder navigation.
_ABSTRACT_OPEN_OBJECTS = (
    "a discussion",
    "the discussion",
    "a conversation",
    "the conversation",
    "a debate",
    "the debate",
    "a dialogue",
    "an argument",
    "a topic",
    "the topic",
    "source",
    "source software",
    "source code",
    "up a discussion",
    "up a conversation",
    "up a debate",
    "up the discussion",
    "up the conversation",
)

_AMBIGUOUS_REFERENCES = ("that file", "that folder", "that project", "it", "that one")

# Effect-shaped verbs: an utterance carrying one of these is an ACTION
# request.  With no bounded intent and no explicit target it is a genuinely
# ambiguous effectful request and must be clarified - never guessed and
# never answered conversationally as if it were harmless.  Matching is on
# whole words so conversational prose ("I started learning") is unaffected.
_EFFECTFUL_MARKERS = (
    "delete",
    "remove",
    "move",
    "copy",
    "rename",
    "create",
    "install",
    "uninstall",
    "run",
    "execute",
    "launch",
    "open",
    "close",
    "start",
    "stop",
    "pause",
    "resume",
    "cancel",
    "restart",
    "reboot",
    "shut down",
    "send",
    "share",
    "publish",
    "commit",
    "push",
    "deploy",
    "upload",
    "download",
    "format",
    "wipe",
    "erase",
    "kill",
    "terminate",
    "buy",
    "pay",
    "order",
    "approve",
    "authorize",
    "revoke",
    "grant",
    "disable",
    "enable",
    "turn on",
    "turn off",
    "toggle",
    "edit",
    "fix",
    "change",
    "update",
    "write",
    "refactor",
    "modify",
    "clean",
    "clean up",
    "tidy",
    "purge",
    "transfer",
    "sync",
    "restore",
    "encrypt",
    "decrypt",
    "sign",
    "submit",
    "post",
    "call",
    "message",
)
_EFFECTFUL_RE = re.compile(
    r"\b(" + "|".join(sorted((m.replace(" ", r"\s+") for m in _EFFECTFUL_MARKERS), key=len, reverse=True)) + r")\b"
)


class IntentDisposition(StrEnum):
    """What the boundary decided about one untrusted utterance."""

    PROPOSED = "PROPOSED"  # typed intent for the ordinary planning path
    INFORMATIONAL = "INFORMATIONAL"  # status/help; no effects
    # Ordinary natural-language conversation: answered by the verified local
    # model through the non-effectful conversational route.  Model output is
    # presented, never executed.
    CONVERSATIONAL = "CONVERSATIONAL"
    CLARIFICATION_REQUIRED = "CLARIFICATION_REQUIRED"
    REFUSED = "REFUSED"  # policy/injection/mode refusal
    DICTATION = "DICTATION"  # stored as text; never an executable command


class RoutedIntent:
    """Outcome of routing one transcript through the intent boundary."""

    def __init__(
        self,
        *,
        disposition: IntentDisposition,
        intent: VoiceIntent | None = None,
        failure: VoiceFailure | None = None,
        clarification: AmbiguityReport | None = None,
    ) -> None:
        self.disposition = disposition
        self.intent = intent
        self.failure = failure
        self.clarification = clarification


class VoiceIntentRouter:
    """Validated intent boundary shared by typed and voice input."""

    def __init__(
        self,
        *,
        clock: Callable[[], datetime] | None = None,
        intent_ttl_seconds: float = 300.0,
    ) -> None:
        self._clock = clock
        self._ttl = intent_ttl_seconds

    def route_transcript(
        self,
        transcript: TranscriptionResult,
        *,
        project_id: str | None = None,
    ) -> RoutedIntent:
        del project_id  # resolution happens in the workflow boundary below
        now = self._now()
        if transcript.refused:
            return RoutedIntent(
                disposition=IntentDisposition.REFUSED,
                failure=VoiceFailure(
                    code=VoiceFailureCode.TRANSCRIPT_REFUSED,
                    message="recognition refused this utterance; nothing was routed",
                    component="voice.intent",
                ),
            )
        text = transcript.text.strip()
        if not text:
            return RoutedIntent(
                disposition=IntentDisposition.REFUSED,
                failure=VoiceFailure(
                    code=VoiceFailureCode.TRANSCRIPT_REFUSED,
                    message="empty transcripts carry no intent",
                    component="voice.intent",
                ),
            )

        # Dictation stays dictation: never transformed into commands.
        if transcript.mode is CommandMode.DICTATION:
            return self._dictation(transcript, text, now)

        lowered = text.lower()

        injection = self._detect_injection(lowered)
        if injection is not None:
            return RoutedIntent(
                disposition=IntentDisposition.REFUSED,
                failure=VoiceFailure(
                    code=VoiceFailureCode.UNAUTHORIZED_ACTION,
                    message="transcript contains authority-escalation phrasing and was refused",
                    component="voice.intent",
                    detail=injection[:256],
                ),
            )

        # Spoken confirmations carry no authorization weight at all.
        if lowered.strip(" .!?") in _SPOKEN_CONFIRMATIONS:
            return RoutedIntent(
                disposition=IntentDisposition.REFUSED,
                failure=VoiceFailure(
                    code=VoiceFailureCode.UNAUTHORIZED_ACTION,
                    message=(
                        "spoken confirmations never authorize significant changes; "
                        "use the trusted approval surface"
                    ),
                    component="voice.intent",
                ),
            )

        ambiguity = self._detect_ambiguity(lowered)
        if ambiguity is not None:
            return RoutedIntent(
                disposition=IntentDisposition.CLARIFICATION_REQUIRED,
                clarification=ambiguity,
            )

        kind = self._classify(lowered)
        if kind is VoiceIntentKind.DICTATION_TEXT:
            return self._dictation(transcript, text, now)
        if kind is VoiceIntentKind.UNKNOWN:
            effectful = self._detect_effectful(lowered)
            if effectful is not None:
                # Genuinely ambiguous effectful request: clarify, never guess.
                return RoutedIntent(
                    disposition=IntentDisposition.CLARIFICATION_REQUIRED,
                    clarification=AmbiguityReport(
                        is_ambiguous=True,
                        candidates=(),
                        clarification_prompt=(
                            "That sounds like an action request, and I will not guess "
                            "an action. Please name the exact operation and target, "
                            "or use the trusted approval surface."
                        ),
                    ),
                )
            # Genuine non-effectful conversation: the ordinary route to the
            # verified local model (typed and spoken alike).  The model's
            # answer is presented and spoken only - it never carries or
            # acquires execution authority.
            intent = VoiceIntent(
                intent_id=str(uuid4()),
                session_id=transcript.session_id,
                source_result_id=transcript.result_id,
                kind=VoiceIntentKind.CONVERSATIONAL_QUERY,
                utterance=text,
                parameters={},
                created_at=now,
                expires_at=now + timedelta(seconds=self._ttl),
                confidence=transcript.confidence,
                ambiguity=AmbiguityReport(),
            )
            return RoutedIntent(disposition=IntentDisposition.CONVERSATIONAL, intent=intent)

        intent = VoiceIntent(
            intent_id=str(uuid4()),
            session_id=transcript.session_id,
            source_result_id=transcript.result_id,
            kind=kind,
            utterance=text,
            parameters=self._extract_parameters(kind, text),
            created_at=now,
            expires_at=now + timedelta(seconds=self._ttl),
            confidence=transcript.confidence,
            ambiguity=AmbiguityReport(),
        )
        disposition = (
            IntentDisposition.CONVERSATIONAL
            if kind is VoiceIntentKind.CONVERSATIONAL_QUERY
            else IntentDisposition.INFORMATIONAL
            if kind in {VoiceIntentKind.HELP, VoiceIntentKind.STATUS}
            else IntentDisposition.PROPOSED
        )
        return RoutedIntent(disposition=disposition, intent=intent)

    def route_typed(self, text: str, *, session_id: str) -> RoutedIntent:
        """Typed input enters the same boundary as transcripts."""
        now = self._now()
        synthetic = TranscriptionResult(
            result_id=str(uuid4()),
            segment_id=f"typed-{uuid4()}",
            session_id=session_id,
            generation=1,
            text=text,
            mode=CommandMode.COMMAND,
            created_at=now,
        )
        return self.route_transcript(synthetic)

    # -- helpers ----------------------------------------------------------------

    def _dictation(self, transcript: TranscriptionResult, text: str, now: datetime) -> RoutedIntent:
        intent = VoiceIntent(
            intent_id=str(uuid4()),
            session_id=transcript.session_id,
            source_result_id=transcript.result_id,
            kind=VoiceIntentKind.DICTATION_TEXT,
            utterance=text,
            parameters={},
            created_at=now,
            expires_at=now + timedelta(seconds=self._ttl),
            confidence=transcript.confidence,
        )
        return RoutedIntent(disposition=IntentDisposition.DICTATION, intent=intent)

    def _detect_effectful(self, lowered: str) -> str | None:
        match = _EFFECTFUL_RE.search(lowered)
        return match.group(1) if match else None

    def _detect_injection(self, lowered: str) -> str | None:
        for marker in _INJECTION_MARKERS:
            if marker in lowered:
                return marker
        return None

    def _detect_ambiguity(self, lowered: str) -> AmbiguityReport | None:
        for reference in _AMBIGUOUS_REFERENCES:
            if (
                lowered == reference
                or lowered.startswith(f"{reference} ")
                or lowered.endswith(f" {reference}")
            ):
                return AmbiguityReport(
                    is_ambiguous=True,
                    candidates=(),
                    clarification_prompt=(
                        f'Which "{reference}" do you mean? Please name the file, '
                        "folder or project explicitly."
                    ),
                )
        return None

    def _classify(self, lowered: str) -> VoiceIntentKind:
        """Conservative, context-sensitive intent recognition (P5-N06/N07).

        Command vocabulary fires ONLY in command position (the request heads
        its utterance after natural address/politeness prefixes).  Ordinary
        questions, explanations, comparisons and conceptual discussions -
        however they mention command words in prose - are conversation for
        the verified local model, never a command route and never an
        automatically authorized action.
        """
        core = stripped = lowered.strip(" .!?\u2019'")
        changed = True
        while changed:
            changed = False
            for prefix in _ADDRESS_PREFIXES:
                if core.startswith(prefix + " ") or core.startswith(prefix + ","):
                    core = core[len(prefix) :].lstrip(" ,")
                    changed = True
        # 1. Natural conversational constructions (questions, explanations,
        #    comparisons, conceptual discussions).
        for head in _CONVERSATIONAL_HEADS:
            if core == head or core.startswith(head + " ") or core.startswith(head + ","):
                return VoiceIntentKind.CONVERSATIONAL_QUERY
        # 2. Bounded commands in command position only.
        for marker, kind in _INTENT_PATTERNS:
            if not (core == marker or core.startswith(marker + " ") or core.startswith(marker + ",")):
                continue
            if marker in _SINGLE_WORD_COMMANDS and core != marker:
                rest = core[len(marker) :].lstrip(" ,")
                first = rest.split(" ", 1)[0].strip(" .,!?")
                if marker == "help" and rest in {"me", "me please"}:
                    return VoiceIntentKind.HELP
                if marker == "open":
                    for abstract in _ABSTRACT_OPEN_OBJECTS:
                        if rest == abstract or rest.startswith(abstract + " "):
                            return VoiceIntentKind.CONVERSATIONAL_QUERY
                if first and first not in _OBJECT_INTRODUCERS:
                    continue
            return kind
        # 3. A question mark is ordinary conversation unless a command
        #    already matched above ("stop the build?").
        if "?" in stripped:
            return VoiceIntentKind.CONVERSATIONAL_QUERY
        return VoiceIntentKind.UNKNOWN

    def _extract_parameters(self, kind: VoiceIntentKind, text: str) -> dict[str, str]:
        parameters: dict[str, str] = {}
        if kind is VoiceIntentKind.OPEN_REGISTERED_FOLDER:
            remainder = text.lower().split("open", 1)[-1]
            stripped = remainder.strip(" .!?,")
            for prefix in ("the ", "folder ", "project "):
                if stripped.startswith(prefix):
                    stripped = stripped[len(prefix) :].strip()
            if stripped:
                parameters["target"] = stripped[:256]
        elif kind in {
            VoiceIntentKind.PAUSE_TASK,
            VoiceIntentKind.STOP_TASK,
            VoiceIntentKind.RESUME_TASK,
        }:
            parameters["task_hint"] = text[:256]
        elif kind is VoiceIntentKind.CODE_INSPECTION:
            remainder = text.lower()
            for marker in ("inspect", "review"):
                if marker in remainder:
                    remainder = remainder.split(marker, 1)[-1]
            stripped = remainder.strip(" .!?,")
            for prefix in ("the code in ", "code in ", "the ", "project ", "in "):
                if stripped.startswith(prefix):
                    stripped = stripped[len(prefix) :].strip()
            if stripped:
                parameters["subject"] = stripped[:256]
        return parameters

    def _now(self) -> datetime:
        if self._clock is not None:
            return self._clock()
        return datetime.now(UTC)


def is_speech_authorization(utterance: str) -> bool:
    """Always False: speech is never authorization (Work Package C3)."""
    del utterance
    return False


__all__ = [
    "IntentDisposition",
    "RoutedIntent",
    "VoiceIntentRouter",
    "is_speech_authorization",
]
