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

    # The verdict is a callable function so a native test can exercise it, and
    # `graceful` comes from that same function so the record and the status
    # cannot disagree.
    assert "function Get-ShutdownVerdict" in stop
    assert "$gracefulVerdict = [bool]$verdict.Graceful" in stop
    assert "Graceful  = ($GracefulRequested -and $GracefulSucceeded)" in stop
    # The old rule is gone, and so is the flag that only existed to be negated.
    assert "graceful        = (-not $gracefulFailed)" not in stop
    assert "$gracefulFailed = " not in stop, "the write-only flag must be removed, not kept"

    # The close chain is kept as separate facts, not one boolean.
    for field in ("closeAttempted", "closeAccepted", "exitObserved"):
        assert field in stop, f"the close chain must record {field}"


def test_a_refused_close_is_not_a_request() -> None:
    stop = read_code(STOP)

    # The regression: $gracefulRequested used to be set BEFORE the call, so a
    # request the API refused still counted as requested.
    branch = stop[stop.index("$closeAttempted = $true"):]
    accepted_index = branch.index("$closeAccepted = [bool]$rootProcess.CloseMainWindow()")
    requested_index = branch.index("$gracefulRequested = $closeAccepted")
    assert accepted_index < requested_index, (
        "gracefulRequested must be assigned from the API result, after the call")
    assert "$gracefulRequested = $true" not in branch, (
        "the request flag must never be set unconditionally")

    # Established requires an accepted request AND an observed exit.
    assert "if ($closeAccepted -and $exitObserved)" in branch
    assert "Write-Evidence -CampaignRoot $layout.Root -Stage 'shutdown' -Status 'close-not-accepted'" in branch
    assert "Status 'exit-without-request'" in branch


def test_no_force_is_claimed_when_none_was_used() -> None:
    stop = read_code(STOP)

    # The regression: "requested but not established" was labelled
    # forced-termination even when no Kill had been issued.
    assert "'graceful-incomplete'" in stop
    verdict = stop[stop.index("function Get-ShutdownVerdict"):]
    assert "if ($GracefulRequested -and -not $GracefulSucceeded -and -not $ForcedTermination)" in verdict
    # forced-termination is reachable only from the fact, never from a failure
    # of the graceful path.
    forced_block = verdict[verdict.index("if ($ForcedTermination)"):]
    assert forced_block.index("if ($ForcedTermination)") < forced_block.index("listener-survived")


def test_identity_refusal_is_not_reported_as_clean() -> None:
    stop = read_code(STOP)

    # Refusal sets $identityKnown false and the status becomes ownership-unverified.
    assert "'ownership-unverified'" in stop
    # A refusal cannot produce a graceful pass: the request flag is only set
    # inside the verified branch.
    verified_branch = stop[stop.index("if (-not $verified)"):]
    request_index = verified_branch.index("$gracefulRequested = $closeAccepted")
    refusal_index = verified_branch.index("$identityRefusals.Add(")
    assert refusal_index < request_index, "the refusal path must precede the request"


def test_an_unsupported_schema_refuses_every_signalling_path() -> None:
    stop = read_code(STOP)

    # One predicate is the authority gate, and every site that can send a signal
    # consults it -- not $identityKnown, which is a boolean set earlier and could
    # be bypassed by a branch added later.
    assert "function Test-MaySignalProcesses" in stop
    assert "if (-not $schemaSupported) { return $false }" in stop

    # The two signalling sites: WM_CLOSE and Kill.
    close_site = stop[stop.index("$verified = "):]
    assert "(Test-MaySignalProcesses)" in close_site[:close_site.index("if (-not $verified)")]

    kill_site = stop[stop.index("$target = Get-Process -Id $processId"):]
    kill_head = kill_site[:kill_site.index("$target.Kill()")]
    assert "Test-MaySignalProcesses" in kill_head, (
        "the termination path must consult the authority gate before Kill")
    # And the gate precedes the identity check as well as the signal.
    assert kill_head.index("Test-MaySignalProcesses") < kill_head.index("Test-ProcessIdentity")

    # An unsupported schema is recorded as a refusal, so the verdict says so.
    assert "is not wp03-session/3" in stop


def test_a_malformed_record_is_refused_not_thrown() -> None:
    stop = read_code(STOP)

    # StrictMode 2.0 raises on a missing property. Every field the script
    # depends on is read through a presence check, so a half-written record
    # produces a refusal with a verdict rather than an uncontrolled exception
    # with a stack trace.
    assert "function Get-SessionField" in stop
    for field in ("electronPid", "electronIdentity", "processTree", "processIdentities", "schema"):
        assert f"-Name '{field}'" in stop, f"the procedure must read {field} through the guard"

    # No bare $session.<field> access survives outside comments.
    for field in ("electronPid", "electronIdentity", "schema", "processTree"):
        assert f"$session.{field}" not in stop, (
            f"a bare $session.{field} read throws under StrictMode on a malformed record")

    # A record with no pid is refused explicitly.
    assert "the session record has no electronPid" in stop
    assert "sessionRecordUsable" in stop


def test_the_verdict_is_callable_for_native_exercise() -> None:
    # A verdict computed inline can only be tested by running a real shutdown.
    # It is a function, and a native test exists to call it.
    stop = read_code(STOP)
    assert "function Get-ShutdownVerdict" in stop
    proc = TOOLS / "Test-ShutdownVerdict.ps1"
    assert proc.is_file(), "a native verdict regression must ship"
    code = read_code(proc)
    # It calls the real function rather than restating the rules.
    assert "Get-ShutdownVerdict" in code
    assert "function Get-FunctionText" in code
    assert "Test-MaySignalProcesses" in code
    for bad in ("??", "-Parallel"):
        assert bad not in code


# ---------------------------------------------------------------------------
# D: startup acceptance cannot advance without authenticated readiness
# ---------------------------------------------------------------------------

def test_the_pairing_checkpoint_requires_authenticated_readiness() -> None:
    start = read(START)

    # The gate exists and names the two separate claims.
    assert "Authenticated backend readiness" in start
    assert "process/storage readiness" in start.lower()
    gate = start[start.index("# 6c. Authenticated backend readiness"):]

    # It requires exactly the terminal state the client sets only after hello,
    # and the record must be bound to THIS process: a stale 'ready' from another
    # launch is not this launch's readiness.
    assert "$state -ceq 'ready'" in gate
    assert "$pidMatches" in gate
    assert "pid bound" in gate

    # It is positioned before the awaiting-pairing record.
    assert start.index("# 6c. Authenticated backend readiness") < start.index(
        "-Status 'awaiting-pairing'"
    ), "the gate must run before the pairing checkpoint is reported"


def test_the_gate_is_reachable_by_a_healthy_application() -> None:
    start = read(START)
    gate = start[start.index("# 6c. Authenticated backend readiness"):]

    # The regression: the gate required a record no producer writes, so a
    # healthy application was stopped for a missing file. Absence is now
    # reported as absence and does not block; only a record that contradicts its
    # own session blocks.
    assert "'unproven'" in gate
    assert "'invalid'" in gate
    # Absence is recorded and does not call Stop-Campaign.
    absent_branch = gate[gate.index("else {"):]
    absent_branch = absent_branch[:absent_branch.index("if ($authenticatedReadiness -eq 'invalid')")]
    assert "Stop-Campaign" not in absent_branch, (
        "an absent observation must not stop a healthy application")
    # A contradictory record does stop it.
    invalid_block = gate[gate.index("if ($authenticatedReadiness -eq 'invalid')"):]
    assert "Stop-Campaign" in invalid_block[:invalid_block.index("$processStorageReady")]
    assert "-Code 25" in invalid_block
    # The process/storage claim is still required, and is required separately.
    assert "processStorageReady" in gate
    assert "-Code 26" in gate

    # Nothing writes a readiness record, and the procedure does not instruct the
    # operator to fabricate one.
    # Nothing writes a record: no file writer appears in the readiness block.
    assert "Set-Content" not in gate
    assert "Out-File" not in gate
    assert "ConvertTo-Json" not in gate
    # The one mention of writing by hand is the sentence forbidding it.
    # The sentence that mentions it forbids it; whitespace is normalized because
    # the comment wraps.
    flat = " ".join(gate.split())
    if "by hand" in flat.lower():
        index = flat.lower().index("by hand")
        context = flat[max(0, index - 200):index + 40].lower()
        assert "not" in context or "no step" in context, (
            f"the gate must forbid hand-writing the record: ...{context}")


def test_the_missing_producer_is_documented_as_a_contract() -> None:
    doc = (Path(__file__).resolve().parents[2] / "docs" / "engineering"
           / "WP03_NATIVE_METADATA_ONLY_PROCEDURE.md").read_text(encoding="utf-8")
    section = doc[doc.index("Readiness evidence: what exists"):]

    # It states the requirement was unsatisfiable rather than dressing it up.
    assert "no producer for that file exists" in section
    # And it specifies what a future producer must satisfy before it may be
    # paired with this gate.
    for requirement in ("Session binding", "Provenance", "Freshness",
                        "Path containment", "No secret material"):
        assert requirement in section, f"the producer contract must state {requirement}"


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

    # It calls the REAL helpers. The old version reimplemented Get-ProcessIdentity
    # and never invoked Test-ProcessIdentity at all, so it could not have
    # detected a defect in either.
    assert "Wp03AcceptanceCommon.ps1" in code
    assert "Get-ProcessIdentity" in code
    assert "Test-ProcessIdentity" in code
    for required in ("Get-ProcessIdentity", "Test-ProcessIdentity", "Get-Sha256"):
        assert f"'{required}'" in code, f"the procedure must require {required} to be present"

    # It creates a harmless owned child and signals only that object.
    assert "Start-Sleep" in code
    assert "-PassThru" in code
    for forbidden in ("Start-IsolatedSession", "Code.exe", "Invoke-MetadataOnlyCampaign",
                      "Start-Electron", "AETHER_RUN_MODEL_INTEGRATION"):
        assert forbidden not in code, f"the procedure must not invoke {forbidden}"
    # No kill by PID reacquired from a listing, and no recursive delete.
    assert "taskkill" not in code.lower()
    assert "Remove-Item -Recurse" not in code
    # Cleanup failure is a failure, not a footnote.
    assert "exit 3" in code


def test_the_native_procedure_tests_the_actual_predicate() -> None:
    text = IDENTITY_PROCEDURE.read_text(encoding="utf-8")

    # Every case the owner required is present, and each one is a refusal test
    # against the production predicate rather than a comparison of two arbitrary
    # unequal values.
    for case in (
        "missing startTimeTicks",
        "one tick",
        "incorrect pid",
        "incorrect executable path",
        "incorrect digest",
        "exited process",
    ):
        assert case.lower() in text.lower(), f"the procedure must cover: {case}"

    # A JSON round trip matching the persisted representation, so the recorded
    # shape is the shape Test-ProcessIdentity actually receives at shutdown.
    assert "Copy-RecordLikePersisted" in text
    assert "ConvertTo-Json" in text and "ConvertFrom-Json" in text

    # The delta is an observation, not a pass condition. Requiring a naturally
    # nonzero delta would make the result depend on the host's timer resolution.
    assert "observation" in text.lower()
    # And the units are corrected: ticks of 100 ns, so microseconds. The check is
    # on the delta's unit, not on the word: the procedure legitimately uses
    # -Milliseconds for its sleeps.
    assert "microsecond" in text.lower()
    delta_lines = [line for line in text.splitlines() if "0.8" in line or "delta" in line.lower()]
    for line in delta_lines:
        assert "millisecond" not in line.lower(), (
            f"the audit delta is microseconds, not milliseconds: {line.strip()[:90]}")

    # It refuses to claim kernel containment.
    assert "does not establish kernel-enforced process containment" in text.lower() or (
        "no kernel-enforced containment" in text.lower())


def test_the_procedure_cleanup_cannot_kill_an_unrelated_process() -> None:
    code = read_code(IDENTITY_PROCEDURE)

    # The regression: a finally block reacquired the child by PID and called Kill
    # without verifying identity, so a recycled pid could be terminated. Cleanup
    # may still live in a finally; what matters is that any termination signal is
    # preceded by identity revalidation through the real helper, on the ORIGINAL
    # Process object rather than one re-resolved from the number.
    kill_index = code.index("$child.Kill()")
    preceding = code[:kill_index]
    assert "Test-ProcessIdentity" in preceding, (
        "no termination signal may be sent before identity is revalidated")
    # The object signalled is the one that was verified, not a fresh lookup.
    assert "$stillOurs = Test-ProcessIdentity" in preceding
    assert "-Process $child" in preceding
    # The child is never re-acquired from a listing in order to be killed.
    assert "Get-Process -Id $childProcessId" not in code, (
        "the child must never be re-acquired by pid")
    # Cleanup is bounded, and its failure is reported.
    assert "WaitForExit(10000)" in code
    assert "CleanupProblem" in code


# ---------------------------------------------------------------------------
# C: the bounded native diagnostic
# ---------------------------------------------------------------------------

DIAGNOSTIC = TOOLS / "Test-BackendStartupDiagnostic.ps1"


def test_the_diagnostic_reports_only_allowlisted_classifications() -> None:
    assert DIAGNOSTIC.is_file(), "the bounded diagnostic must ship"
    text = read(DIAGNOSTIC)

    # Every classification is a fixed token. These are the categories that
    # distinguish a genuine fault from an authentication failure.
    for token in ("verified", "authentication", "challenge", "runtime-mismatch",
                  "malformed", "truncated", "refused", "unexpected"):
        assert f"'{token}'" in text, f"the diagnostic must be able to report {token}"

    # The refusal allowlist is finite and source-defined; an unknown reason is
    # not reported at all.
    assert "$script:RefusalAllowlist" in text
    for code in ("campaign_storage_already_used", "campaign_storage_unavailable",
                 "inherited_campaign_history", "inherited_mutation_state",
                 "recovery_state_inconsistent", "campaign_composition_unavailable"):
        assert code in text, f"the allowlist must include {code}"
    assert "-ccontains $reason" in text, (
        "a refusal is recognised only by exact membership in the allowlist")

    # Raw protocol data is never emitted. stderr is drained, not read out.
    assert "StandardError.BaseStream.ReadAsync" in text
    for leak in ("Write-Host $text", "Write-Host $body", "Write-Note $text"):
        assert leak not in text, f"the diagnostic must not print raw frame data: {leak}"


def test_the_diagnostic_actually_verifies_authentication() -> None:
    text = read(DIAGNOSTIC)

    # The regression: it claimed it "does not hold the key", which was false --
    # it generates the bootstrap -- and accepted a frame on `kind` alone.
    assert "does not hold the key, so it" not in text
    flat = " ".join(text.split()).lower()
    assert "holds the session key" in flat or "holds the session" in flat, (
        "the diagnostic must state that it holds the key, which is why it can verify")
    assert "holds" in text and "HOLDS" in text, (
        "the correction is stated in capitals so it is not skimmed")

    # It verifies the MAC over the canonical unsigned envelope.
    assert "HMACSHA256" in text
    assert "Get-HmacHex" in text
    assert "Test-ConstantTimeEqual" in text
    # Canonical JSON is re-encoded and compared, as both production verifiers do.
    assert "ConvertFrom-CanonicalJson" in text
    assert "ConvertTo-CanonicalJson" in text
    # The challenge is compared, and so is the runtime.
    assert "$script:ChallengeHex" in text
    assert "$script:ExpectedPythonVersion" in text
    # The hello is the fixed-id first message, not any message of that kind.
    assert "00000000-0000-4000-8000-000000000000" in text
    assert "$envelope.seq -ne 0" in text or "seq -isnot [int] -or $envelope.seq -ne 0" in text


def test_a_reason_only_object_is_never_authenticated() -> None:
    text = read(DIAGNOSTIC)

    # The exact refusal shape is one key, `reason`, before any envelope handling.
    assert "$names.Count -eq 1 -and $names[0] -ceq 'reason'" in text
    classifier = text[text.index("function Get-HelloClassification"):]
    refusal_check = classifier.index("return 'refused'")
    # The first envelope parse is after the refusal branch.
    envelope_check = classifier.index("$envelope = ConvertFrom-CanonicalJson")
    assert refusal_check < envelope_check, (
        "a refusal must be recognised before envelope handling, and never as one")

    # An unknown reason does not become a reported reason: the branch that
    # handles a non-allowlisted value contains no `return 'refused'`.
    after_accept = classifier[classifier.index("return 'refused'") + len("return 'refused'"):]
    unknown = after_accept[:after_accept.index("return 'unexpected'")]
    assert "return 'refused'" not in unknown, (
        "a non-allowlisted reason must not be reported as a refusal")


def test_the_diagnostic_preserves_every_gate() -> None:
    text = read(DIAGNOSTIC)

    # Fresh, disposable, metadata-only root through the validated factory, never
    # the failed campaign and never a hand-built path.
    assert "New-CampaignRoot" in text
    assert "Get-CampaignLayout" in text
    # A reparse point on the storage path is refused.
    assert "ReparsePoint" in text

    # The sanitized environment is reproduced exactly, and nothing else is
    # inherited: the environment is cleared and then populated.
    assert "EnvironmentVariables.Clear()" in text
    for name in ("SYSTEMROOT", "WINDIR"):
        assert name in text
    assert "System32" in text
    # No ambient inheritance and no PYTHONPATH. The prose says so twice; strip
    # those sentences and then require the name to be absent from the code.
    code_only = re.sub(r"(?s)#.*?PYTHONPATH.*?\n", "", text)
    assert "EnvironmentVariables['PYTHONPATH']" not in text
    assert "$env:PYTHONPATH" not in text
    assert "PYTHONPATH" not in code_only.replace("no PYTHONPATH", "").replace(
        "nor PYTHONPATH", ""), "PYTHONPATH must not be set or read"

    # Production invocation, exact argument vector, backend working directory.
    assert "'-P -I -B -u -m aether.channel.service'" in text
    assert "$startInfo.WorkingDirectory = $backendRoot" in text
    # Fresh ephemeral bootstrap, generated in-process, never persisted.
    assert "RandomNumberGenerator" in text
    assert "[Array]::Clear($keyBytes" in text


def test_the_diagnostic_reads_are_bounded() -> None:
    text = read(DIAGNOSTIC)

    # The regression: one ReadAsync was assumed to return four header bytes.
    assert "function Read-ExactBytes" in text
    assert "while ($offset -lt $Count)" in text
    # Every read is under a shared deadline, and the body is bounded.
    assert "$Deadline" in text
    assert "$script:MaxFrameBytes" in text
    # stderr is drained CONTINUOUSLY. A single ReadAsync is not a drain: it
    # consumes one buffer and a noisy child then blocks on a full pipe.
    assert "function Invoke-StderrPump" in text
    assert text.count("Invoke-StderrPump -Task") >= 2, (
        "the pump must run at more than one point, or the pipe can fill mid-read")
    # The bytes are counted, never kept.
    assert "stderrBytesDiscarded" in text
    assert "[Array]::Clear($Buffer, 0, $Buffer.Length)" in text


def test_the_diagnostic_cannot_report_a_cleanup_failure_as_success() -> None:
    text = read(DIAGNOSTIC)

    # The regression: a termination failure was swallowed and success returned.
    assert "$measurements['terminated']" in text
    assert "if (-not $terminated)" in text
    assert "the backend could not be terminated within the bound" in text
    # And that path exits non-zero rather than falling through to success.
    failure = text[text.index("if (-not [bool]$measurements['terminated'])"):]
    assert "Stop-Campaign" in failure
    assert failure.index("Stop-Campaign") < failure.index("exit 0")


def test_the_diagnostic_does_not_overclaim_its_result() -> None:
    text = read(DIAGNOSTIC)

    # The refusal reproduction proves a classification defect, not the cause of
    # the native Windows failure.
    assert "does not establish the cause of the native startup failure" in text
    # It states what it must not do.
    assert "does not launch a model" in text or "not of the application" in text


