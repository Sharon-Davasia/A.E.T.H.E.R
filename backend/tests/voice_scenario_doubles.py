"""Synthetic scenario doubles — TEST BOUNDARY ONLY.

Work Package WP2: the simulated navigation/coding implementations that
append to lists and construct proposed responses are kept strictly inside
the testing boundary.  Production composition never imports this module;
``aether.channel.voice_bridge`` derives real results from the trusted
navigation/verifier and the authenticated VS Code review workflow, or
answers honest UNAVAILABLE.

These doubles remain useful for deterministic unit tests of the canonical
scenario harness and the intent boundary.
"""

from __future__ import annotations

from uuid import uuid4

from aether.voice.contracts import VoiceIntentKind
from aether.voice.routing import RouteResult, RouteStatus


class RegisteredRootsNavigation:
    """Synthetic navigation over a fixed dict of registered names.

    Test double: ``open_registered_folder`` appends to ``opened`` and
    reports COMPLETED.  It simulates, and must never be treated as, the
    real navigation capability.
    """

    def __init__(self, registered: dict[str, str], *, allow_open: bool = True) -> None:
        self._registered = dict(registered)
        self._allow_open = allow_open
        self.opened: list[str] = []

    def open_registered_folder(self, query: str) -> RouteResult:
        if not self._allow_open:
            return RouteResult(
                intent_id=str(uuid4()),
                kind=VoiceIntentKind.OPEN_REGISTERED_FOLDER,
                status=RouteStatus.UNAVAILABLE,
                detail="folder navigation capability is restricted in this configuration",
            )
        normalized = query.strip().lower()
        matches = [
            (name, path)
            for name, path in self._registered.items()
            if name.lower() == normalized or name.lower().endswith(normalized)
        ]
        if not matches:
            return RouteResult(
                intent_id=str(uuid4()),
                kind=VoiceIntentKind.OPEN_REGISTERED_FOLDER,
                status=RouteStatus.UNAVAILABLE,
                detail=f"no registered root matches '{query[:64]}'",
            )
        if len(matches) > 1:
            names = ", ".join(name for name, _ in matches[:4])
            return RouteResult(
                intent_id=str(uuid4()),
                kind=VoiceIntentKind.OPEN_REGISTERED_FOLDER,
                status=RouteStatus.CLARIFICATION_REQUIRED,
                detail=f"ambiguous request; candidates: {names}",
            )
        name, path = matches[0]
        self.opened.append(path)
        return RouteResult(
            intent_id=str(uuid4()),
            kind=VoiceIntentKind.OPEN_REGISTERED_FOLDER,
            status=RouteStatus.COMPLETED,
            detail=f"opened registered folder '{name}' at {path}",
            evidence=(f"registered:{name}",),
        )


class ScopedCodingContext:
    """Synthetic coding-context workflow: constructs a *proposed* response.

    Test double: it never performs an inspection and its PROPOSED result is
    not evidence.  Production routes real inspection requests through the
    authenticated VS Code companion, explicit consent and reviewed context.
    """

    def __init__(
        self,
        projects: dict[str, str],
        *,
        authorized: bool = True,
        source_disclosure_consent: bool = False,
    ) -> None:
        self._projects = dict(projects)
        self._authorized = authorized
        self._source_disclosure_consent = source_disclosure_consent

    def request_code_inspection(self, subject: str) -> RouteResult:
        if not self._authorized:
            return RouteResult(
                intent_id=str(uuid4()),
                kind=VoiceIntentKind.CODE_INSPECTION,
                status=RouteStatus.UNAVAILABLE,
                detail="code inspection capability is restricted in this configuration",
            )
        normalized = subject.strip().lower()
        matches = [
            name
            for name in self._projects
            if name.lower() == normalized or normalized in name.lower()
        ]
        if not matches:
            return RouteResult(
                intent_id=str(uuid4()),
                kind=VoiceIntentKind.CODE_INSPECTION,
                status=RouteStatus.CLARIFICATION_REQUIRED,
                detail=f"no known project matches '{subject[:64]}'; please name it explicitly",
            )
        if len(matches) > 1:
            names = ", ".join(matches[:4])
            return RouteResult(
                intent_id=str(uuid4()),
                kind=VoiceIntentKind.CODE_INSPECTION,
                status=RouteStatus.CLARIFICATION_REQUIRED,
                detail=f"ambiguous project reference; candidates: {names}",
            )
        project = matches[0]
        disclosure = (
            "source excerpt included (disclosure consent on)"
            if self._source_disclosure_consent
            else "metadata summary only (source disclosure consent absent)"
        )
        return RouteResult(
            intent_id=str(uuid4()),
            kind=VoiceIntentKind.CODE_INSPECTION,
            status=RouteStatus.PROPOSED,
            detail=(
                f"inspection plan prepared for project '{project}' through the "
                f"trusted review workflow; {disclosure}"
            ),
            requires_trusted_approval=True,
            evidence=(f"project:{project}",),
        )


__all__ = ["RegisteredRootsNavigation", "ScopedCodingContext"]
