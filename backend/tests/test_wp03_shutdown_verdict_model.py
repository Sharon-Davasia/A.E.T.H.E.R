"""Executable models of the WP03 shutdown verdict and identity rules.

The acceptance scripts are Windows PowerShell 5.1 and cannot be executed on the
development host, so these tests do something different from the structural
guards in ``test_wp03_windows_acceptance_scripts.py``: they *construct* the
verdict from inputs and assert on the result, rather than checking that a
variable name appears in a source file.

That distinction matters here. The defects being pinned were not typos that a
string search would catch; they were rules that produced the wrong answer:
``graceful = not gracefulFailed`` reported a successful graceful shutdown when no
shutdown had been requested at all. A test that only greps for the variable name
would have passed before and after.

Each model restates the rule the script implements, so a change to the rule has
to be made in two places. That is deliberate friction, not duplication: the
alternative is a test that agrees with whatever the script currently says.
"""

from __future__ import annotations

from dataclasses import dataclass

# ---------------------------------------------------------------------------
# B: identity measurement contract
# ---------------------------------------------------------------------------

# The owner's four measured samples. The reported rows were
# (recorded, live, difference) and the differences are +8, +8, +1 and +3 ticks --
# 0.8, 0.8, 0.1 and 0.3 microseconds, not milliseconds. They are load-bearing:
# two are a single tick, which is why "add a tolerance" is not a fix. A tolerance
# wide enough to admit +1 admits a recycled pid that started a tick away.
MEASURED_DELTAS = (8, 8, 1, 3)
_BASE = 232639321752924665
MEASURED_PAIRS = tuple((_BASE, _BASE + d) for d in MEASURED_DELTAS)


def identity_matches(
    *,
    recorded_ticks: int | None,
    live_ticks: int | None,
    recorded_path: str | None,
    live_path: str | None,
    recorded_sha: str | None,
    live_sha: str | None,
    pid_matches: bool = True,
    has_new_field: bool = True,
) -> bool:
    """The comparison in Test-ProcessIdentity, as a pure function.

    Order follows the script: pid, schema, recorded value present, live value
    present, same-source ticks, executable path, digest.
    """

    if not pid_matches:
        return False
    # A record that predates the field has no comparable creation time and must
    # not acquire authority by falling back to the CIM value.
    if not has_new_field:
        return False
    if recorded_ticks is None or live_ticks is None:
        return False
    if recorded_ticks != live_ticks:
        return False
    if recorded_path != live_path:
        return False
    if not recorded_sha or not live_sha:
        return False
    return recorded_sha == live_sha


def test_same_source_ticks_compare_exactly() -> None:
    """The corrected contract: .NET recorded against .NET live, exact."""

    for _cim, dotnet in MEASURED_PAIRS:
        assert identity_matches(
            recorded_ticks=dotnet,
            live_ticks=dotnet,
            recorded_path="C:/campaign/electron.exe",
            live_path="C:/campaign/electron.exe",
            recorded_sha="a" * 64,
            live_sha="a" * 64,
        ), "a process must verify against its own .NET start time"


def test_cross_interface_ticks_do_not_compare() -> None:
    """The defect: CIM ticks against .NET ticks refused every process."""

    for cim, dotnet in MEASURED_PAIRS:
        assert cim != dotnet, "the samples must show a real difference"
        assert not identity_matches(
            recorded_ticks=cim,
            live_ticks=dotnet,
            recorded_path="C:/campaign/electron.exe",
            live_path="C:/campaign/electron.exe",
            recorded_sha="a" * 64,
            live_sha="a" * 64,
        ), "CIM ticks must not be compared against .NET ticks"


def test_no_tolerance_is_applied() -> None:
    """A near-miss must fail. Tolerance would admit a recycled pid."""

    base = 232639321752924665
    assert not identity_matches(
        recorded_ticks=base,
        live_ticks=base + 1,
        recorded_path="p",
        live_path="p",
        recorded_sha="a" * 64,
        live_sha="a" * 64,
    ), "one tick of difference must be a refusal, not a rounding case"


def test_each_identity_field_is_load_bearing() -> None:
    """Every field refuses independently. None is decorative."""

    ok = dict(
        recorded_ticks=1,
        live_ticks=1,
        recorded_path="p",
        live_path="p",
        recorded_sha="a" * 64,
        live_sha="a" * 64,
    )
    assert identity_matches(**ok)

    cases = {
        "pid mismatch": {**ok, "pid_matches": False},
        "creation-time mismatch": {**ok, "live_ticks": 2},
        "executable-path mismatch": {**ok, "live_path": "other.exe"},
        "digest mismatch": {**ok, "live_sha": "b" * 64},
        "exited process (no live ticks)": {**ok, "live_ticks": None},
        "missing recorded ticks": {**ok, "recorded_ticks": None},
        "missing recorded digest": {**ok, "recorded_sha": None},
        "missing live digest": {**ok, "live_sha": None},
        "record without the field (old schema)": {**ok, "has_new_field": False},
    }
    for label, kwargs in cases.items():
        assert not identity_matches(**kwargs), f"{label} must refuse"


def test_old_record_cannot_acquire_authority() -> None:
    """A /2 record stores CIM ticks and nothing comparable.

    The refusal must come from the field's absence, not from the numbers
    happening to disagree. So this case feeds values that WOULD verify and
    requires the schema check alone to refuse them: if the script ever fell back
    to treating the CIM value as the compared value, this test is the one that
    fails.
    """

    _cim, dotnet = MEASURED_PAIRS[0]
    agrees = dict(
        recorded_ticks=dotnet,
        live_ticks=dotnet,
        recorded_path="p",
        live_path="p",
        recorded_sha="a" * 64,
        live_sha="a" * 64,
    )
    assert identity_matches(**agrees), "precondition: these values do verify"
    assert not identity_matches(**agrees, has_new_field=False), (
        "a record lacking startTimeTicks must be refused even when its numbers "
        "would otherwise match"
    )


# ---------------------------------------------------------------------------
# B: shutdown verdict construction
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ShutdownFacts:
    graceful_requested: bool = False
    graceful_succeeded: bool = False
    forced_termination: bool = False
    identity_refused: bool = False
    observed_absent: bool = True
    unverified: int = 0
    containment_ok: bool = True
    owners_after: int = 0


def build_verdict(facts: ShutdownFacts) -> tuple[str, int, bool]:
    """(status, exit_code, graceful), in the script's precedence order.

    SUPPLEMENTARY. This restates Get-ShutdownVerdict so the rules can be
    exercised cheaply, but a restatement cannot prove the PowerShell. If the two
    disagree, the PowerShell is authoritative and this model is stale -- hence
    Test-ShutdownVerdict.ps1, which calls the real function. Keep the two in
    step: the "requested but not established, no force" case is
    ``graceful-incomplete`` in both.
    """

    status, code = "clean", 0
    # A request that did not complete, with no force used, is incomplete -- not
    # forced. Labelling it forced-termination claimed force that never happened.
    if facts.graceful_requested and not facts.graceful_succeeded and not facts.forced_termination:
        status, code = "graceful-incomplete", 30
    if facts.forced_termination:
        status, code = "forced-termination", 30
    if facts.owners_after > 0:
        status, code = "listener-survived", 31
    if not facts.containment_ok:
        status, code = "containment-breach", 32
    if facts.unverified > 0:
        status, code = "cleanup-uncertain", 34
    if facts.identity_refused and status == "clean":
        status, code = "ownership-unverified", 35
    if not facts.observed_absent and status == "clean":
        # "No failure detected" is not "nothing survived". Without an observed
        # absence the honest verdict is that cleanup is unproven.
        status, code = "absence-unobserved", 36

    graceful = facts.graceful_requested and facts.graceful_succeeded
    return status, code, graceful


def test_identity_refusal_is_not_a_graceful_shutdown() -> None:
    """The native failure, stated as an executable case.

    Four identity refusals, no close requested, no process alive. The old rule
    ``graceful = not gracefulFailed`` returned True here, recording a graceful
    shutdown that never happened.
    """

    facts = ShutdownFacts(
        graceful_requested=False,
        graceful_succeeded=False,
        identity_refused=True,
        observed_absent=True,
    )
    status, code, graceful = build_verdict(facts)

    assert graceful is False, "no close was requested, so graceful cannot be true"
    assert status == "ownership-unverified"
    assert code == 35


def test_operator_already_closed_is_reported_as_absence_not_as_graceful() -> None:
    """Observed absence is its own fact and does not masquerade as a graceful
    shutdown performed by this script."""

    facts = ShutdownFacts(graceful_requested=False, observed_absent=True)
    status, code, graceful = build_verdict(facts)

    assert graceful is False, "absence is not a graceful shutdown"
    assert status == "clean"
    assert code == 0


def test_requested_and_completed_is_the_only_graceful_path() -> None:
    status, code, graceful = build_verdict(
        ShutdownFacts(graceful_requested=True, graceful_succeeded=True),
    )
    assert graceful is True
    assert status == "clean"
    assert code == 0


def test_requested_but_not_completed_is_a_failure_that_is_not_forced() -> None:
    """The correction: no force was used, so no force may be claimed.

    An accepted close that timed out and ended with no Kill is an incomplete
    graceful shutdown. Recording it as forced-termination asserted a termination
    method that never ran.
    """

    status, code, graceful = build_verdict(
        ShutdownFacts(graceful_requested=True, graceful_succeeded=False),
    )
    assert graceful is False
    assert status == "graceful-incomplete", status
    assert code == 30


def test_forced_termination_is_reported_even_without_a_graceful_request() -> None:
    status, code, graceful = build_verdict(
        ShutdownFacts(graceful_requested=False, forced_termination=True),
    )
    assert graceful is False
    assert status == "forced-termination"
    assert code == 30


def test_containment_breach_outranks_a_clean_shutdown() -> None:
    status, code, _ = build_verdict(
        ShutdownFacts(graceful_requested=True, graceful_succeeded=True, containment_ok=False),
    )
    assert status == "containment-breach"
    assert code == 32


def test_identity_refusal_does_not_mask_a_containment_breach() -> None:
    """Identity refusal only claims 'ownership-unverified' when nothing worse
    happened. A breach must not be downgraded."""

    status, code, _ = build_verdict(
        ShutdownFacts(identity_refused=True, containment_ok=False),
    )
    assert status == "containment-breach"
    assert code == 32


def test_the_model_and_the_script_agree_on_every_status_token() -> None:
    """The model is only useful while it matches the script.

    A restatement that drifts is worse than no restatement: it keeps passing.
    Every status this model can return must be a token the PowerShell function
    can also return, and vice versa for the two that changed.
    """

    import re
    from pathlib import Path as _Path

    model_path = _Path(__file__).read_text(encoding="utf-8")
    script = (
        _Path(__file__).resolve().parents[2] / "tools" / "windows" / "Stop-IsolatedSession.ps1"
    ).read_text(encoding="utf-8")
    function = script[script.index("function Get-ShutdownVerdict") :]
    function = function[: function.index("\n$verdict = Get-ShutdownVerdict")]

    ps_tokens = set(re.findall(r"\$status = '([a-z-]+)'", function))
    py_tokens = set(re.findall(r'status, code = "([a-z-]+)"', model_path))

    assert py_tokens == ps_tokens, (
        f"the Python model and the PowerShell disagree: model {sorted(py_tokens)}, "
        f"script {sorted(ps_tokens)}"
    )
    # The corrected label is in both.
    assert "graceful-incomplete" in ps_tokens
    assert "graceful-incomplete" in py_tokens


def test_a_clean_verdict_requires_observed_absence() -> None:
    """The exact case from the review.

    Nothing requested, nothing killed, nothing observed absent, no other
    finding. This must not be clean and must not exit 0.
    """

    status, code, graceful = build_verdict(
        ShutdownFacts(
            graceful_requested=False,
            graceful_succeeded=False,
            forced_termination=False,
            observed_absent=False,
            owners_after=0,
            containment_ok=True,
            unverified=0,
            identity_refused=False,
        )
    )
    assert graceful is False
    assert status != "clean", status
    assert code != 0, code
    assert status == "absence-unobserved"
    assert code == 36


def test_observed_absence_with_no_other_finding_is_still_clean() -> None:
    """The gate must not be unsatisfiable."""

    status, code, graceful = build_verdict(ShutdownFacts(observed_absent=True))
    assert status == "clean"
    assert code == 0
    assert graceful is False
