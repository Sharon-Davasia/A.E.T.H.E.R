"""WP02-A: effectful capabilities are disabled at the authoritative boundary.

A capability whose safety prerequisites are unavailable must be refused
before any task, nonce, gesture consumption, durable confirmation, or
adapter call. These tests exercise the trusted bridge and composition
seams directly (not renderer state). Stage A stays observation-only.
"""

from __future__ import annotations

import dataclasses
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from test_phase3_cp5_interaction import NOW, _World

from aether.adapters.windows.native_activity import NativeActivitySource
from aether.channel.phase3_bridge import Phase3Bridge, Phase3Surface
from aether.core.apps.acceptance_startup import EFFECTFUL_CAPABILITIES
from aether.core.apps.composition import CompositionUnavailable, Phase3Composition
from aether.core.apps.recovery import RecoveryService
from aether.core.context.project_detection import ProjectDetector
from aether.core.contracts.app_window import LaunchMethod, application_identity_key, parse_aumid
from aether.core.planning.authorizing_gesture import (
    GestureNonceRegister,
    TrustedGestureAuthority,
)
from aether.core.resources.registry import ResourceRegistry
from tests.test_phase3_controlled_native import (
    COMMIT,
    GESTURE_KEY,
    _harness,
)

KEY = b"k" * 32
EFFECTFUL = frozenset({"app.launch", "window.activate", "uia.invoke_fixture"})
REFUSED = "effectful_prerequisites_unavailable"


def _surface(tmp_path, *, effectful: frozenset[str] | None = None):  # type: ignore[no-untyped-def]
    world = _World(tmp_path)
    nonces = GestureNonceRegister(clock=lambda: NOW)
    authority = TrustedGestureAuthority(key=KEY, nonces=nonces, clock=lambda: NOW)
    surface = Phase3Surface(
        store=world.store,
        snapshots=world.snapshots,
        executor=world.executor,
        authority=world.authority,
        app_records=lambda: [world.fixture_record],
        detector=ProjectDetector(
            registry=ResourceRegistry(windows_semantics=False), clock=lambda: NOW
        ),
        gesture_authority=authority,
        nonces=nonces,
        recovery=RecoveryService(store=world.store),
    )
    if effectful is not None:
        surface.effectful_capabilities = effectful
    return world, Phase3Bridge(surface), surface


def _initialize_storage(h, authz) -> None:  # type: ignore[no-untyped-def]
    """Create the owner-authorized acceptance store, as startup requires."""
    from datetime import UTC, datetime

    from aether.core.persistence.acceptance_storage import (
        OwnerAcceptanceAuthorization,
        open_acceptance_store,
    )

    open_acceptance_store(
        h["storage"],
        authorization=OwnerAcceptanceAuthorization(
            decision_reference=authz.decision_reference,
            storage_id=authz.storage_id,
            expires_at=authz.expires_at,
            campaign_id=authz.campaign_id,
        ),
        now=datetime.now(UTC),
    ).close()


# ----------------------------------------------------------- bridge boundary


def test_undeclared_prerequisites_present_every_effectful_capability_unavailable(
    tmp_path,
) -> None:
    """A surface that does not declare its effectful prerequisites is fail-closed."""
    _world, bridge, _surface_obj = _surface(tmp_path)
    state = bridge.get_state({})
    capabilities = state.get("capabilities", {})
    for capability in EFFECTFUL:
        assert capabilities.get(capability) is False, capability
    assert state.get("nativeAvailable") is False


def test_undeclared_prerequisites_refuse_every_effectful_preparation_without_adapter_calls(
    tmp_path,
) -> None:
    world, bridge, _ = _surface(tmp_path)
    window_id = "window:00000000-0000-4000-8000-000000000001"
    refusals = [
        bridge.prepare_launch({"appId": "app:00000000-0000-4000-8000-000000000002"}),
        bridge.prepare_activation({"windowId": window_id}),
        bridge.prepare_fixture_interaction({"windowId": window_id, "elementRef": "e"}),
        bridge.preview_operation({"taskId": str(uuid4()), "effect": "app.launch"}),
        bridge.preview_operation({"taskId": str(uuid4()), "effect": "window.activate"}),
        bridge.approve_fixture_interaction({"taskId": str(uuid4())}),
    ]
    for outcome in refusals:
        assert outcome["status"] == "unavailable", outcome
        assert outcome.get("reason") == REFUSED, outcome
    # No adapter ran and no fixture effect was executed.
    assert world.fixture.state.count == 0


def test_profile_still_restricts_a_surface_that_declares_prerequisites(tmp_path) -> None:
    """Declared prerequisites never widen the owner profile."""
    world, bridge, surface = _surface(tmp_path, effectful=EFFECTFUL)
    surface.authorized_capabilities = lambda: frozenset({"uia.inspect_snapshot"})
    window_id = "window:00000000-0000-4000-8000-000000000001"
    outcome = bridge.prepare_fixture_interaction({"windowId": window_id, "elementRef": "e"})
    assert outcome["status"] == "unavailable"
    assert outcome.get("reason") == "capability_not_authorized", outcome
    assert world.fixture.state.count == 0


# ------------------------------------------------------ composition boundary


def test_production_activity_source_never_reports_effectful_support() -> None:
    from aether.adapters.windows.native_activity import ActivationContext

    activation = ActivationContext(
        issuer="owner",
        session_id="session-controlled-acceptance",
        activation_epoch="epoch-1",
        activation_scope="acceptance",
    )
    source = NativeActivitySource(
        activation=activation,
        emit_to=lambda _signal: None,
        api=MagicMock(),
        _test_only=False,
    )
    assert source.supports_effectful_operations() is False


def test_controlled_composition_refuses_effectful_request_without_prerequisite(
    tmp_path,
) -> None:
    """An effectful allowlist cannot start on a source that cannot verify coverage."""
    from aether.adapters.windows.native_activity import ActivationContext

    h = _harness(tmp_path)
    activation = ActivationContext(
        issuer="owner",
        session_id=h["authz"].session_id,
        activation_epoch=h["authz"].activation_epoch,
        activation_scope="acceptance",
    )
    _initialize_storage(h, h["authz"])
    h["providers"].activity_factory = lambda emit_to: NativeActivitySource(
        activation=activation, emit_to=emit_to, api=MagicMock(), _test_only=False
    )
    with pytest.raises(CompositionUnavailable) as caught:
        Phase3Composition.native(
            authorization=h["authz"],
            current_commit=COMMIT,
            storage_dir=h["storage"],
            gesture_key=GESTURE_KEY,
            platform=h["providers"],
        )
    assert str(caught.value) == REFUSED


def test_effectful_gate_is_derived_from_the_authorization_not_the_renderer() -> None:
    """The shared constant is the single source for what counts as effectful."""
    assert EFFECTFUL_CAPABILITIES == EFFECTFUL
    observation_only = frozenset({"uia.inspect_snapshot", "uia.inspect_element"})
    assert not (observation_only & EFFECTFUL_CAPABILITIES)


def test_observation_only_authorization_composes_with_no_effectful_capabilities(
    tmp_path,
) -> None:
    """Stage A stays observation-only: no prerequisite is needed or granted."""
    h = _harness(tmp_path)
    authz = dataclasses.replace(
        h["authz"],
        capability_allowlist=frozenset({"uia.inspect_snapshot", "uia.inspect_element"}),
    )
    _initialize_storage(h, authz)
    comp = Phase3Composition.native(
        authorization=authz,
        current_commit=COMMIT,
        storage_dir=h["storage"],
        gesture_key=GESTURE_KEY,
        platform=h["providers"],
    )
    try:
        assert comp.surface.effectful_capabilities == frozenset()
        state = comp.bridge.get_state({})
        for capability in EFFECTFUL:
            assert state.get("capabilities", {}).get(capability) is False
    finally:
        assert comp.shutdown() is True


# ----------------------------------------------------------- AUMID grammar


@pytest.mark.parametrize(
    "value",
    [
        "",
        " Microsoft.WindowsCalculator_8wekyb3d8bbwe!App",
        "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App ",
        "Microsoft.Windows Calculator!App",
        "Microsoft.WindowsCalculator_8wekyb3d8bbwe",
        "!App",
        "Family!",
        "Family!App!Extra",
        "Fam\\ily!App",
        "Fam/ily!App",
        "Family!Ap\x00p",
        "F" * 300 + "!" + "A" * 300,
    ],
)
def test_aumid_grammar_refuses_padded_path_and_malformed_values(value: str) -> None:
    assert parse_aumid(value) is None
    assert application_identity_key(LaunchMethod.APPS_FOLDER_ACTIVATION, value) is None


def test_aumid_grammar_accepts_exact_value_and_casefolds_only_the_identity_key() -> None:
    exact = "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"
    assert parse_aumid(exact) == ("Microsoft.WindowsCalculator_8wekyb3d8bbwe", "App")
    key = application_identity_key(LaunchMethod.APPS_FOLDER_ACTIVATION, exact)
    assert key == (LaunchMethod.APPS_FOLDER_ACTIVATION.value, exact.casefold())
