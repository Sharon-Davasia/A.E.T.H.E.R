"""Stage A: observation-only acceptance profile regressions.

The profile lives in the owner authorization artifact and is
validated in the trusted startup boundary. Under it, metadata
observation works, but low-level activity monitoring can never
start and every effectful path is denied - including direct
backend requests that bypass any renderer control. Fake-platform
evidence only; nothing here is native acceptance.
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from test_phase3_controlled_native import _harness, _setup_to_activation, _start

from aether.core.apps.acceptance_startup import (
    OBSERVATION_ONLY_CAPABILITIES,
    ControlledAcceptanceAuthorization,
    StartupDenied,
)
from aether.core.apps.authorization_artifact import build_authorization


def _marker(authz: ControlledAcceptanceAuthorization) -> dict[str, object]:
    return {
        "storage_id": authz.storage_id,
        "decision_reference": authz.decision_reference,
        "campaign_id": authz.campaign_id,
        "schema_version": 3,
    }


def _validate(authz: ControlledAcceptanceAuthorization) -> None:
    from test_phase3_controlled_native import COMMIT

    authz.validate(current_commit=COMMIT, now=datetime.now(UTC), storage_marker=_marker(authz))


def test_observation_only_authorization_validates(tmp_path: Path) -> None:
    h = _harness(tmp_path)
    authz = dataclasses.replace(
        h["authz"],
        profile="observation_only",
        capability_allowlist=OBSERVATION_ONLY_CAPABILITIES,
    )
    _validate(authz)


def test_observation_profile_rejects_effectful_capability(tmp_path: Path) -> None:
    h = _harness(tmp_path)
    for capability in ("app.launch", "window.activate", "uia.invoke_fixture"):
        authz = dataclasses.replace(
            h["authz"],
            profile="observation_only",
            capability_allowlist=frozenset({"uia.inspect_snapshot", capability}),
        )
        with pytest.raises(StartupDenied):
            _validate(authz)


def test_unknown_profile_is_rejected(tmp_path: Path) -> None:
    h = _harness(tmp_path)
    authz = dataclasses.replace(h["authz"], profile="unrestricted")
    with pytest.raises(StartupDenied):
        _validate(authz)


def test_generator_observation_only_grant_is_read_only() -> None:
    from aether.core.apps.launch_authority import IntegrityEvidence

    class _Verifier:
        def verify(self, record: object) -> IntegrityEvidence:
            return IntegrityEvidence(
                location_digest=record.location_digest or "",  # type: ignore[attr-defined]
                content_sha256="c" * 64,
                signer_identity=None,
                package_identity=None,
                verified_at=datetime.now(UTC),
                file_identity="1:2:3:4",
            )

    import test_phase3_controlled_native as native_tests

    record = native_tests._record("app:notepad", "Notepad")
    artifact, _storage = build_authorization(
        decision_reference="owner decision",
        campaign_id="campaign-stage-a",
        app_display_names=["Notepad"],
        acceptance_root=Path("/tmp/aether-stage-a-test"),
        now=datetime.now(UTC),
        discovered_records=[record],
        fixture_executable="C:/fixture/AETHERFixture.exe",
        integrity_verifier=_Verifier(),
        commit="c" * 40,
        profile="observation_only",
    )
    assert artifact["profile"] == "observation_only"
    assert set(artifact["capability_allowlist"]) == set(OBSERVATION_ONLY_CAPABILITIES)
    assert not (
        {"app.launch", "window.activate", "uia.invoke_fixture"}
        & set(
            artifact["capability_allowlist"]  # type: ignore[arg-type]
        )
    )
    with pytest.raises(ValueError):
        build_authorization(
            decision_reference="owner decision",
            campaign_id="campaign-stage-a",
            app_display_names=["Notepad"],
            acceptance_root=Path("/tmp/aether-stage-a-test"),
            now=datetime.now(UTC),
            discovered_records=[record],
            fixture_executable="C:/fixture/AETHERFixture.exe",
            integrity_verifier=_Verifier(),
            commit="c" * 40,
            profile="unrestricted",
        )


def _observation_comp(tmp_path: Path):  # type: ignore[no-untyped-def]
    h = _harness(tmp_path)
    _setup_to_activation(h, None, None)
    h["authz"] = dataclasses.replace(
        h["authz"],
        profile="observation_only",
        capability_allowlist=OBSERVATION_ONLY_CAPABILITIES,
    )
    return h, _start(h)


def test_stagea_observation_works_but_hooks_and_effects_are_denied(tmp_path: Path) -> None:
    from test_phase3_controlled_native import _registered_window

    h, comp = _observation_comp(tmp_path)
    try:
        activity = h["activity"]
        # Default state: observation off, profile visible.
        summary = comp.bridge.get_lifecycle({})["activityMonitoring"]
        assert summary["authorization_profile"] == "observation_only"
        assert summary["observation"]["optedIn"] is False
        # Explicit metadata opt-in works (observation permitted).
        out = comp.bridge.set_privacy({"optedIn": True, "mode": "metadata_only", "paused": False})
        assert out["status"] == "ready", out
        state = comp.bridge.get_state({})
        assert state["status"] == "ready", state
        # EXACT capability map after opt-in (A6): only the two
        # read-only inspection capabilities are on; every effectful
        # capability stays off, and the generic native label does
        # not imply effectful work is enabled.
        assert state["capabilities"] == {
            "app.launch": False,
            "window.activate": False,
            "uia.inspect_snapshot": True,
            "uia.inspect_element": True,
            "uia.invoke_fixture": False,
        }
        assert state["nativeAvailable"] is False
        assert state["effectfulAvailable"] is False
        assert state["authorizationProfile"] == "observation_only"
        # Low-level activity monitoring can NEVER start.
        assert activity.start_calls == 0
        assert comp.ensure_activity_monitoring() is False
        assert activity.start_calls == 0
        # A VALID target identity (registered fixture window) and a
        # VALID planned operation: backend denial must still hold.
        window_id = _registered_window(h, comp, hwnd=1001, app_identity="C:/Apps/Fixture App.exe")
        # Prohibited preparations are REFUSED at the backend
        # boundary (exact refusal, no task created, no approval).
        created: list[int] = []
        store = comp.store
        assert store is not None
        original_create = store.create_task

        def counting_create(*args: object, **kwargs: object):  # type: ignore[no-untyped-def]
            created.append(1)
            return original_create(*args, **kwargs)  # type: ignore[arg-type]

        store.create_task = counting_create  # type: ignore[method-assign]
        try:
            for prepare, payload in (
                (comp.bridge.prepare_launch, {"appId": h["notepad_id"]}),
                (comp.bridge.prepare_activation, {"windowId": window_id}),
                (comp.bridge.prepare_fixture_interaction, {"windowId": window_id}),
            ):
                refused = prepare(payload)
                assert refused == {
                    "status": "unavailable",
                    "reason": "capability_not_authorized",
                }, refused
            assert created == [], "a refused preparation must not create a task"
        finally:
            store.create_task = original_create  # type: ignore[method-assign]
        # Direct executor dispatch of a valid planned fixture
        # operation against the valid window is denied, with zero
        # platform dispatch and zero monitoring starts.
        from aether.core.apps.ui_executor import UiDenied
        from aether.core.planning.planner import PlanGoal

        task_id, planned = comp.bridge._create_planned_task(
            goal=PlanGoal.INVOKE_FIXTURE_ELEMENT,
            resource_id=window_id,
            arguments={
                "resource_id": window_id,
                "snapshot_id": "11111111-1111-4111-8111-111111111111",
                "element_ref": "el:1",
            },
            summary="Stage A denial probe",
        )
        executor = comp.executor
        assert executor is not None
        with pytest.raises(UiDenied):
            executor.execute(task_id, planned.step_id, binding_id="stage-a-denied")
        # Zero effectful dispatch anywhere on the fake platform.
        assert h["adapter"].calls == 0  # type: ignore[attr-defined]
        assert h["backend"].invoked == []  # type: ignore[attr-defined]
        assert h["platform"].windows == []  # type: ignore[attr-defined]
        assert activity.start_calls == 0
    finally:
        assert comp.shutdown() is True


def test_stagea_expiry_and_lifetime_still_authoritative(tmp_path: Path) -> None:
    h = _harness(tmp_path)
    expired = dataclasses.replace(
        h["authz"],
        profile="observation_only",
        capability_allowlist=OBSERVATION_ONLY_CAPABILITIES,
        expires_at=datetime.now(UTC) - timedelta(minutes=1),
    )
    with pytest.raises(StartupDenied):
        _validate(expired)
