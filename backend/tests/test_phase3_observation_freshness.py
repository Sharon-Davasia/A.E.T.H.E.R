"""WP02-B: observation freshness and identity across slow native attribution.

Deterministic regressions over the REAL composition boundary using the
raw Windows-API fake seams (simulated evidence, never native evidence).
Each test injects a change *inside* the attribution call, which is the
window where the original incremental handler re-read generations after
attribution and could re-stamp a stale result into a fresh generation.
"""

from __future__ import annotations

import dataclasses
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from aether.adapters.windows.fake_windows import build_fake_seams, fixture_executable
from aether.core.apps.composition import Phase3Composition, build_native_platform
from aether.core.apps.fixture import FIXTURE_HWND
from aether.core.apps.launch_authority import app_version_token
from aether.core.contracts.app_window import (
    LaunchMethod,
    location_identity_digest,
    registration_app_id,
)
from aether.core.persistence.acceptance_storage import (
    OwnerAcceptanceAuthorization,
    open_acceptance_store,
)
from aether.world_state.observer import WindowEvent, WindowEventKind
from aether.world_state.privacy import ContextClassification
from tests.test_phase3_controlled_native import COMMIT, GESTURE_KEY, _harness

FIXTURE_PID = 4242
_PROVIDERS: dict[int, object] = {}
CREATION = "fake-creation-1"


class _Hooked:
    """Delegating observation provider with hooks around attribution."""

    def __init__(self, inner, *, before=None, transform=None):  # type: ignore[no-untyped-def]
        self._inner = inner
        self._before = before
        self._transform = transform

    def attribute_event(self, event):  # type: ignore[no-untyped-def]
        if self._before is not None:
            self._before(event)
        result = self._inner.attribute_event(event)
        return self._transform(result) if self._transform is not None else result

    def __getattr__(self, name: str):  # type: ignore[no-untyped-def]
        return getattr(self._inner, name)


def _native(tmp_path: Path, *, before=None, transform=None):  # type: ignore[no-untyped-def]
    """Controlled composition over raw fake seams with an opted-in observer."""
    seams = build_fake_seams()
    fixture_id = registration_app_id(
        display_name="AETHER Fixture",
        executable_identity=fixture_executable(),
        launch_method=LaunchMethod.APPROVED_EXECUTABLE,
    )
    token = app_version_token(
        seams.integrity_verifier.verify(  # type: ignore[attr-defined]
            type("R", (), {"location_digest": location_identity_digest(fixture_executable())})()
        )
    )
    authz = dataclasses.replace(
        _harness(tmp_path)["authz"],
        storage_path=str(tmp_path / "aether-phase3-acceptance-freshness"),
        authorized_app_ids=frozenset({fixture_id}),
        fixture_app_id=fixture_id,
        fixture_identity_token=token,
    )
    storage = Path(authz.storage_path)
    open_acceptance_store(
        storage,
        authorization=OwnerAcceptanceAuthorization(
            decision_reference=authz.decision_reference,
            storage_id=authz.storage_id,
            expires_at=authz.expires_at,
            campaign_id=authz.campaign_id,
        ),
        now=datetime.now(UTC),
    ).close()
    providers = build_native_platform(authz, seams=seams)
    seams.observer_api._state.windows[FIXTURE_HWND] = (FIXTURE_PID, fixture_executable())  # type: ignore[attr-defined]
    comp = Phase3Composition.native(
        authorization=authz,
        current_commit=COMMIT,
        storage_dir=storage,
        gesture_key=GESTURE_KEY,
        platform=providers,
    )
    comp.bridge.set_privacy({"optedIn": True, "mode": "metadata_only", "paused": False})
    # Hooks are armed only AFTER setup, so the initial reconciliation
    # triggered by opt-in never runs the test's injected change.
    _PROVIDERS[id(comp)] = providers
    return comp


def _arm(comp, *, before=None, transform=None):  # type: ignore[no-untyped-def]
    providers = _PROVIDERS[id(comp)]
    providers.observation_provider = _Hooked(
        providers.observation_provider, before=before, transform=transform
    )


def _foreground(comp, *, hwnd: int = FIXTURE_HWND) -> WindowEvent:  # type: ignore[no-untyped-def]
    return WindowEvent(
        kind=WindowEventKind.FOREGROUND_CHANGED,
        hwnd=hwnd,
        pid=FIXTURE_PID,
        process_creation_time=CREATION,
        app_identity=None,
        identity_method=None,
        classification=ContextClassification.UNKNOWN,
        elevated=False,
        source="windows-winevent",
        generation=comp.observer_service.generation,
    )


def _foreground_now(comp):  # type: ignore[no-untyped-def]
    return comp.world_state.foreground(now=datetime.now(UTC))


def test_positive_control_attributes_and_publishes(tmp_path: Path) -> None:
    """Unmodified path publishes, so the negative tests below are meaningful."""
    comp = _native(tmp_path)
    try:
        comp.observer_service.on_event(_foreground(comp))
        assert _foreground_now(comp) is not None, "a verified, current event must publish"
    finally:
        assert comp.shutdown() is True


def test_privacy_regrant_during_attribution_rejects_stale_result(tmp_path: Path) -> None:
    """A privacy generation advance during attribution is never restamped.

    The collected event was produced under generation N; the privacy
    namespace advances to N+1 during attribution. The result must be
    dropped, not published under N+1.
    """
    comp = _native(tmp_path)
    _arm(
        comp,
        before=lambda _e: comp.privacy.update(  # type: ignore[attr-defined]
            opted_in=True, mode="metadata_only", paused=False
        ),
    )
    try:
        comp.observer_service.on_event(_foreground(comp))
        assert _foreground_now(comp) is None, "stale-generation result must not be published"
    finally:
        assert comp.shutdown() is True


def test_privacy_revocation_during_attribution_rejects_result(tmp_path: Path) -> None:
    """Revocation mid-attribution denies publication outright."""
    comp = _native(tmp_path)
    _arm(
        comp,
        before=lambda _e: comp.privacy.update(  # type: ignore[attr-defined]
            opted_in=False, mode="metadata_only", paused=False
        ),
    )
    try:
        comp.observer_service.on_event(_foreground(comp))
        assert _foreground_now(comp) is None, "revoked observation must publish nothing"
    finally:
        assert comp.shutdown() is True


def test_reconciliation_during_attribution_rejects_event(tmp_path: Path) -> None:
    """Observer reconciliation advances only the OBSERVER namespace.

    WorldState's own generation is not touched by reconciliation, so this
    test isolates the composition-level generation recheck.
    """
    comp = _native(tmp_path)

    def reconcile(_e):  # type: ignore[no-untyped-def]
        comp.observer_service.pause_collection()  # type: ignore[attr-defined]
        comp.observer_service.resume_collection()  # type: ignore[attr-defined]

    _arm(comp, before=reconcile)
    try:
        comp.observer_service.on_event(_foreground(comp))
        assert _foreground_now(comp) is None
    finally:
        assert comp.shutdown() is True


def test_process_replacement_during_attribution_is_unknown(tmp_path: Path) -> None:
    comp = _native(tmp_path)
    _arm(comp, transform=lambda r: replace(r, process_creation_time="fake-creation-2"))
    try:
        comp.observer_service.on_event(_foreground(comp))
        assert _foreground_now(comp) is None, "replaced process instance must stay unknown"
    finally:
        assert comp.shutdown() is True


def test_stale_window_identity_during_attribution_is_unknown(tmp_path: Path) -> None:
    comp = _native(tmp_path)
    _arm(comp, transform=lambda r: replace(r, hwnd=FIXTURE_HWND + 1))
    try:
        comp.observer_service.on_event(_foreground(comp))
        assert _foreground_now(comp) is None, "attribution for another HWND must not publish"
    finally:
        assert comp.shutdown() is True


def test_snapshot_rejected_when_privacy_changes_during_attribution(tmp_path: Path) -> None:
    comp = _native(tmp_path)
    _arm(
        comp,
        before=lambda _e: comp.privacy.update(  # type: ignore[attr-defined]
            opted_in=True, mode="metadata_only", paused=False
        ),
    )
    try:
        applied = comp.observer_service.snapshot_handler([_foreground(comp)])  # type: ignore[attr-defined]
        assert applied is False, "a snapshot that changed generation mid-attribution is refused"
        assert _foreground_now(comp) is None
    finally:
        assert comp.shutdown() is True


def test_native_attribution_rechecks_window_and_process_after_verification() -> None:
    """Window->PID and PID creation time are re-verified after the slow check."""
    from aether.adapters.windows.native_observer import NativeObservationProvider

    seams = build_fake_seams()
    api = seams.observer_api
    state = api._state  # type: ignore[attr-defined]
    state.windows[FIXTURE_HWND] = (FIXTURE_PID, fixture_executable())

    from aether.core.contracts.app_window import ApplicationRecord, DiscoverySource

    now = datetime.now(UTC)
    record = ApplicationRecord(
        app_id=registration_app_id(
            display_name="AETHER Fixture",
            executable_identity=fixture_executable(),
            launch_method=LaunchMethod.APPROVED_EXECUTABLE,
        ),
        display_name="AETHER Fixture",
        launch_method=LaunchMethod.APPROVED_EXECUTABLE,
        executable_identity=fixture_executable(),
        location_digest=location_identity_digest(fixture_executable()),
        discovery_source=DiscoverySource.USER_REGISTERED_PORTABLE,
        discovered_at=now,
        fresh_until=now,
    )
    provider = NativeObservationProvider(
        api=api, records=[record], integrity_verifier=seams.integrity_verifier
    )
    event = WindowEvent(
        kind=WindowEventKind.FOREGROUND_CHANGED,
        hwnd=FIXTURE_HWND,
        pid=FIXTURE_PID,
        process_creation_time=CREATION,
        elevated=False,
        source="windows-winevent",
    )
    assert provider.attribute_event(event).app_identity is not None

    # The HWND is recycled to another PID during attribution.
    original_window_pid = api.get_window_process_id

    def recycled_window(hwnd):  # type: ignore[no-untyped-def]
        return 9999 if hwnd == FIXTURE_HWND else original_window_pid(hwnd)

    api.get_window_process_id = recycled_window  # type: ignore[method-assign]
    try:
        recycled = provider.attribute_event(event)
        assert recycled.app_identity is None
        assert recycled.classification is ContextClassification.UNKNOWN
    finally:
        api.get_window_process_id = original_window_pid  # type: ignore[method-assign]

    # The PID's creation time changes after its verification.
    original_creation = api.get_process_creation_time

    def replaced_after_check(pid):  # type: ignore[no-untyped-def]
        value = original_creation(pid)
        if value == CREATION:
            api.get_process_creation_time = lambda p: "fake-creation-2"  # type: ignore[method-assign]
        return value

    api.get_process_creation_time = replaced_after_check  # type: ignore[method-assign]
    try:
        replaced = provider.attribute_event(event)
        assert replaced.app_identity is None
        assert replaced.classification is ContextClassification.UNKNOWN
    finally:
        api.get_process_creation_time = original_creation  # type: ignore[method-assign]
