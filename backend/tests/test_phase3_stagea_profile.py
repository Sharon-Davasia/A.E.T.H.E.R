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
        # Low-level activity monitoring can NEVER start.
        assert activity.start_calls == 0
        assert comp.ensure_activity_monitoring() is False
        assert activity.start_calls == 0
        # Direct backend effectful requests are denied even though
        # they bypass every renderer control: executor denial first.
        window_id = comp.fixture_window_id or "window:fixture"
        executor = comp.executor
        assert executor is not None
        from uuid import uuid4

        from aether.core.apps.ui_executor import UiDenied

        with pytest.raises(UiDenied):
            executor.execute(uuid4(), uuid4(), binding_id="denied")
        # Launch and activation are not granted by the profile.
        launch = comp.bridge.prepare_launch({"appId": h["notepad_id"]})
        assert launch.get("status") != "ready" or launch.get("outcome") != "SUCCEEDED"
        activation = comp.bridge.prepare_activation({"windowId": window_id})
        assert activation.get("status") != "ready" or activation.get("outcome") != "SUCCEEDED"
        # Nothing effectful happened on the fake platform.
        assert h["adapter"].calls == 0  # type: ignore[attr-defined]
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
