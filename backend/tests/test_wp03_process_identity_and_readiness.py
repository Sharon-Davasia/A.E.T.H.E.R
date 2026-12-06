"""Structural guards for the process-identity, shutdown-evidence and readiness
corrections (WP03 native readiness turn).

The behaviour of the PowerShell rules is modelled executably in
``test_wp03_shutdown_verdict_model.py``. These tests pin the other half: that
the scripts actually contain those rules, that the old defects are gone, and
that the gates are positioned where they claim to be. A source check cannot
prove a rule is correct, but it can prove the corrected rule is the one present.
"""

from __future__ import annotations

import re
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[2] / "tools" / "windows"
COMMON = TOOLS / "Wp03AcceptanceCommon.ps1"
START = TOOLS / "Start-IsolatedSession.ps1"
STOP = TOOLS / "Stop-IsolatedSession.ps1"
PAIRING = TOOLS / "Test-IsolatedPairing.ps1"


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def read_code(path: Path) -> str:
    """Script with line and block comments removed."""
    text = re.sub(r"<#.*?#>", "", read(path), flags=re.S)
    return re.sub(r"^\s*#.*$", "", text, flags=re.M)


# ---------------------------------------------------------------------------
# A: identity measurement
# ---------------------------------------------------------------------------

def test_identity_records_the_compared_value_from_dotnet() -> None:
    common = read_code(COMMON)

    # The compared value is recorded from the .NET process interface.
    assert "startTimeTicks" in common
    assert "$live.StartTime.ToUniversalTime().Ticks" in common
    # CIM is retained as independent evidence, not as the compared value.
    assert "creationTicks" in common
    assert "Independent corroboration only" in read(COMMON)


def test_the_comparison_is_same_source_and_exact() -> None:
    common = read_code(COMMON)

    # Recorded .NET ticks against live .NET ticks, exact equality.
    assert "[long]$recordedTicks -ne [long]$live.startTimeTicks" in common
    assert "$retrieved -ne [long]$recordedTicks" in common
    # The cross-interface comparison is gone.
    assert "$retrieved -ne [long]$Identity.creationTicks" not in common
    assert "$Identity.creationTicks -ne $live.creationTicks" not in common


def test_no_tolerance_was_introduced() -> None:
    # Code only. The prose explains at length WHY a tolerance is refused, and a
    # scan of the raw file would match that explanation instead of any rule.
    common = read_code(COMMON)

    for forbidden in ("AllowDrift", "ToleranceMs", "AllowedSkew", "-le 1000", "-lt 1000"):
        assert forbidden not in common, f"identity comparison must not use {forbidden}"
    # The comparison is exact, both against the re-read identity and the held object.
    assert "[long]$recordedTicks -ne [long]$live.startTimeTicks" in common
    assert "$retrieved -ne [long]$recordedTicks" in common


def test_an_old_record_cannot_gain_authority() -> None:
    common = read_code(COMMON)

    # Absence of the field is a refusal, checked before any comparison.
    assert "$Identity.PSObject.Properties['startTimeTicks']" in common
    assert "if ($null -eq $recordedProperty) { return $false }" in common
    assert "if ($null -eq $recordedTicks) { return $false }" in common


def test_the_session_schema_was_bumped_and_is_enforced() -> None:
    assert "'wp03-session/3'" in read(START)
    stop = read(STOP)
    # Stop refuses to treat an older record as identity evidence.
    assert "$sessionSchema -eq 'wp03-session/3'" in stop
    assert "no process will be signalled" in stop
    # Pairing reads the same version.
    assert "'wp03-session/3'" in read(PAIRING)
    assert "wp03-session/2" not in re.sub(r"^\s*#.*$", "", read(PAIRING), flags=re.M)


# ---------------------------------------------------------------------------
# B: shutdown evidence and verdict
# ---------------------------------------------------------------------------

def test_every_referenced_evidence_value_is_assigned() -> None:
    """realDbAfter was referenced and never assigned, so the verdict threw."""

    stop = read_code(STOP)

    assert "realDbAfter" in stop
    # It is initialised before any branch and assigned in each.
    assert "$realDbAfter = $null" in stop
    assert "$realDbAfter = [string]$afterMember.sha256" in stop
    # And the state is recorded so "unmeasured" is distinguishable from "empty".
    assert "realDbAfterState" in stop
    for state in ("no-baseline", "database-absent", "digest-unavailable", "measured"):
        assert state in stop, f"the {state} case must be named"


def test_strict_mode_reaches_the_verdict_from_both_paths() -> None:
    stop = read_code(STOP)

    # The verdict is outside every conditional branch.
    tail = stop[stop.index("Write-Banner '5. Verdict'"):]
    assert "realDbAfter" in tail
    assert "exit $exitCode" in tail
    # And the fingerprint call is guarded, so a throw cannot skip the verdict.
    assert "Get-StorageFingerprint -Path $realDb" in stop
    assert "fingerprint-failed" in stop


def test_graceful_requires_a_request_and_a_completion() -> None:
    stop = read_code(STOP)

    assert "$gracefulVerdict = ($gracefulRequested -and $gracefulSucceeded)" in stop
    # The old rule is gone.
    assert "graceful        = (-not $gracefulFailed)" not in stop
    # The four facts are kept apart in the record.
    for field in ("gracefulRequested", "gracefulSucceeded", "forcedTermination", "observedAbsent"):
        assert f"{field}" in stop


def test_identity_refusal_is_not_reported_as_clean() -> None:
    stop = read_code(STOP)

    # Refusal sets $identityKnown false and the status becomes ownership-unverified.
    assert "'ownership-unverified'" in stop
    # A refusal cannot produce a graceful pass: the request flag is only set
    # inside the verified branch.
    verified_branch = stop[stop.index("if (-not $verified)"):]
    request_index = verified_branch.index("$gracefulRequested = $true")
    refusal_index = verified_branch.index("$identityRefusals.Add(")
    assert refusal_index < request_index, "the refusal path must precede the request"


# ---------------------------------------------------------------------------
# D: startup acceptance cannot advance without authenticated readiness
# ---------------------------------------------------------------------------

def test_the_pairing_checkpoint_requires_authenticated_readiness() -> None:
    start = read(START)

    # The gate exists and names what it requires.
    assert "Authenticated backend readiness" in start
    assert "backend-readiness-unproven" in start
    # It stops the campaign rather than continuing to pairing.
    gate = start[start.index("# 6c. Authenticated backend readiness"):]
    assert "-Code 25" in gate
    # It requires exactly the terminal state the client sets only after hello.
    assert "$state -ceq 'ready'" in gate
    # And it is positioned before the awaiting-pairing record.
    assert start.index("# 6c. Authenticated backend readiness") < start.index(
        "-Status 'awaiting-pairing'"
    ), "the gate must run before the pairing checkpoint is reported"


def test_process_and_database_are_not_called_readiness() -> None:
    start = read(START)

    # The sustained check is named for what it measures.
    assert "startup prerequisites (process alive, storage present)" in start
    # The overclaiming comment is gone.
    assert "so readiness\n# is observed rather than assumed" not in start
    # A database or process cannot satisfy the gate.
    gate = start[start.index("# 6c. Authenticated backend readiness"):]
    assert "Test-Path -LiteralPath $fixtureDb" not in gate
    assert "Get-Process -Id $process.Id" not in gate


# ---------------------------------------------------------------------------
# The native regression procedure itself
# ---------------------------------------------------------------------------

IDENTITY_PROCEDURE = TOOLS / "Test-ProcessIdentityContract.ps1"


def test_the_native_identity_procedure_exists_and_is_safe() -> None:
    assert IDENTITY_PROCEDURE.is_file(), "the native identity procedure must ship"
    code = read_code(IDENTITY_PROCEDURE)

    # It is PowerShell 5.1 and fails closed.
    assert "$ErrorActionPreference = 'Stop'" in code
    assert "Set-StrictMode" in code
    for bad in ("??", "-Parallel", "?-"):
        assert bad not in code

    # It creates exactly one kind of process, and it is harmless.
    assert "Start-Sleep -Seconds 120" in code
    # It never touches AETHER, Electron, VS Code, a model or a runner. Naming
    # them in prose to say it will not start them is expected, so this looks for
    # launch invocations rather than for the words.
    for forbidden in ("Start-IsolatedSession", "Code.exe", "Invoke-MetadataOnlyCampaign",
                      "Start-Electron", "AETHER_RUN_MODEL_INTEGRATION"):
        assert forbidden not in code, f"the procedure must not invoke {forbidden}"
    # The only executable it starts is PowerShell itself.
    assert code.count("Start-Process -FilePath") == 2, (
        "exactly two processes are created: the owned child and the exit probe"
    )
    assert "Start-Process -FilePath $psExe" in code

    # It signals only the object it created, and re-resolves it first.
    assert "Start-Process" in code
    assert "-PassThru" in code
    assert "$stillThere.Kill()" in code
    # No kill by name, and no recursive delete of anything.
    assert "taskkill" not in code.lower()
    assert "Remove-Item -Recurse" not in code


def test_the_native_procedure_measures_the_corrected_contract() -> None:
    text = IDENTITY_PROCEDURE.read_text(encoding="utf-8")

    # It records BOTH values from the two interfaces...
    assert "startTimeTicks" in text
    assert "creationTicks" in text
    assert "$live.StartTime.ToUniversalTime().Ticks" in text
    assert "([datetime]$row.CreationDate).ToUniversalTime().Ticks" in text
    # ...asserts the same-source comparison is exact...
    assert "the recorded .NET start time equals the live .NET start time exactly" in text
    # ...and asserts the two interfaces DISAGREE, which is the finding.
    assert "CIM and .NET disagree for the same instant" in text
    # It refuses to claim kernel containment.
    assert "does not establish kernel-enforced process containment" in text
    assert "does not prove" in text.lower()
    # The old record case is covered.
    assert "a record without startTimeTicks has no comparable value" in text


# ---------------------------------------------------------------------------
# C: the bounded native diagnostic
# ---------------------------------------------------------------------------

DIAGNOSTIC = TOOLS / "Test-BackendStartupDiagnostic.ps1"


def test_the_diagnostic_reports_only_allowlisted_classifications() -> None:
    assert DIAGNOSTIC.is_file(), "the bounded diagnostic must ship"
    text = DIAGNOSTIC.read_text(encoding="utf-8")

    # Every classification is a fixed token, not a formatted message.
    for token in (
        "bounded-refusal-pre-hello",
        "framing-fault-length-out-of-bounds",
        "framing-fault-not-json",
        "authenticated-shaped-hello-present-unverified",
        "no-frame-within-timeout",
        "truncated-frame",
    ):
        assert token in text, f"the diagnostic must be able to report {token}"

    # A reason is only reported when it is an allowlisted token shape.
    assert "$candidateReason -match '^[a-z][a-z0-9_.-]{0,63}$'" in text
    assert "reason-token-not-allowlisted" in text

    # Raw protocol data is never emitted. stderr is counted, not read out.
    assert "stderrBytes" in text
    assert "StandardError.BaseStream.ReadAsync" in text
    assert "Write-Host $text" not in text
    assert "ConvertTo-Json" in text


def test_the_diagnostic_preserves_every_gate() -> None:
    text = DIAGNOSTIC.read_text(encoding="utf-8")

    # Fresh, disposable, metadata-only root; never the failed campaign.
    assert "AETHER-Phase2-MetadataOnly-DIAG-" in text
    assert "never the failed campaign" in text.lower() or "Never the failed campaign" in text
    # Refuses to run with authority-bearing variables present.
    for name in ("AETHER_ACCEPTANCE_MODE", "AETHER_FIXTURE_DB", "_CONTROLLED_ENTRY"):
        assert name in text
    # Fresh ephemeral bootstrap, generated in-process, never persisted.
    assert "RandomNumberGenerator" in text
    assert "was never written anywhere" in text
    # Production invocation is the real binary, not a mock.
    assert "'-P -I -B -u -m aether.channel.service'" in text


def test_the_diagnostic_does_not_claim_what_it_cannot_know() -> None:
    text = DIAGNOSTIC.read_text(encoding="utf-8")

    # It cannot verify a MAC without the key, and it says so.
    assert "unverified" in text
    assert "does not hold the key" in text
    # It states the things it must not do. The wording is the script's own, and
    # is checked as written so the two cannot drift apart.
    for forbidden in ("does not launch a model", "activate Phase 3", "pair"):
        assert forbidden in text, f"the diagnostic must forbid: {forbidden}"
    # Bounded child cleanup, by object.
    assert "$process.Kill()" in text
    assert "WaitForExit(10000)" in text
