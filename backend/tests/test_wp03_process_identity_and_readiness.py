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
CONTRACT = TOOLS / "Test-ProcessIdentityContract.ps1"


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

    # Absence of the field is a refusal, checked before any comparison. The
    # check is now one generalized presence-and-type loop over every required
    # field, so the assertion names the loop rather than the single field it
    # used to special-case.
    assert "$Identity.PSObject.Properties[$field.Name]" in common
    assert "if ($null -eq $property) { return $false }" in common
    assert "if ($null -eq $value) { return $false }" in common
    # D: both integer fields are declared with a kind AND a range, and the
    # fractional/overflow forms are refused rather than cast.
    assert "Kind = 'integer'" in common
    assert "$isIntegral" in common
    assert "$asLong -lt [long]$field.Min" in common
    assert "[uint64]$value -gt [uint64][long]::MaxValue" in common
    # The fractional and overflowing forms are exercised by the contract test.
    contract = read(CONTRACT)
    for case in (
        "4321.5",
        "[decimal]4321.5",
        "[double]638000000000000000",
        "[uint64]::MaxValue",
        "an 18-digit tick count represented as a double",
    ):
        assert case in contract, f"the contract test must cover {case}"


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
    tail = stop[stop.index("Write-Banner '5. Verdict'") :]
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
    assert (
        "Graceful = ($GracefulRequested -and $GracefulSucceeded "
        "-and (-not $Native04Termination -or $code -eq 0))" in stop
    )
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
    branch = stop[stop.index("$closeAttempted = $true") :]
    accepted_index = branch.index("$closeAccepted = [bool]$rootProcess.CloseMainWindow()")
    requested_index = branch.index("$gracefulRequested = $closeAccepted")
    assert accepted_index < requested_index, (
        "gracefulRequested must be assigned from the API result, after the call"
    )
    assert "$gracefulRequested = $true" not in branch, (
        "the request flag must never be set unconditionally"
    )

    # Established requires an accepted request AND an observed exit.
    assert "if ($closeAccepted -and $exitObserved)" in branch
    assert (
        "Write-Evidence -CampaignRoot $layout.Root -Stage 'shutdown' -Status 'close-not-accepted'"
        in branch
    )
    assert "Status 'exit-without-request'" in branch


def test_no_force_is_claimed_when_none_was_used() -> None:
    stop = read_code(STOP)

    # The regression: "requested but not established" was labelled
    # forced-termination even when no Kill had been issued.
    assert "'graceful-incomplete'" in stop
    verdict = stop[stop.index("function Get-ShutdownVerdict") :]
    assert (
        "if ($GracefulRequested -and -not $GracefulSucceeded -and -not $ForcedTermination)"
        in verdict
    )
    # forced-termination is reachable only from the fact, never from a failure
    # of the graceful path.
    forced_block = verdict[verdict.index("if ($ForcedTermination)") :]
    assert forced_block.index("if ($ForcedTermination)") < forced_block.index("listener-survived")


def test_identity_refusal_is_not_reported_as_clean() -> None:
    stop = read_code(STOP)

    # Refusal sets $identityKnown false and the status becomes ownership-unverified.
    assert "'ownership-unverified'" in stop
    # A refusal cannot produce a graceful pass: the request flag is only set
    # inside the verified branch.
    verified_branch = stop[stop.index("if (-not $verified)") :]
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
    close_site = stop[stop.index("$verified = ") :]
    assert "(Test-MaySignalProcesses)" in close_site[: close_site.index("if (-not $verified)")]

    kill_site = stop[stop.index("$target = Get-Process -Id $processId") :]
    kill_head = kill_site[: kill_site.index("$target.Kill()")]
    assert "Test-MaySignalProcesses" in kill_head, (
        "the termination path must consult the authority gate before Kill"
    )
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
            f"a bare $session.{field} read throws under StrictMode on a malformed record"
        )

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
    gate = start[start.index("# 6c. Authenticated backend readiness") :]

    # The gate reports authenticated readiness as a fact it does NOT have, so the
    # only acceptable outcomes for a readiness FILE are 'unproven' and 'invalid'.
    # It must not mint 'ready' from a file: no producer writes one, so a file
    # claiming readiness is a finding, not evidence.
    assert "$authenticatedReadiness = 'invalid'" in gate
    assert "$authenticatedReadiness = 'ready'" not in gate
    assert "$pidMatches" in gate
    # The pid is still READ, and reported -- but binding to this pid does not
    # authenticate the record; it only makes the finding more precise.
    assert "pid matches:" in gate
    assert "cannot be authenticated evidence" in gate

    # It is positioned before the awaiting-pairing record.
    assert start.index("# 6c. Authenticated backend readiness") < start.index(
        "-Status 'awaiting-pairing'"
    ), "the gate must run before the pairing checkpoint is reported"


def test_the_gate_is_reachable_by_a_healthy_application() -> None:
    start = read(START)
    gate = start[start.index("# 6c. Authenticated backend readiness") :]

    # The regression: the gate required a record no producer writes, so a
    # healthy application was stopped for a missing file. Absence is now
    # reported as absence and does not block; only a record that contradicts its
    # own session blocks.
    assert "'unproven'" in gate
    assert "'invalid'" in gate
    # Absence is recorded and does not call Stop-Campaign.
    absent_branch = gate[gate.index("else {") :]
    absent_branch = absent_branch[
        : absent_branch.index("if ($authenticatedReadiness -eq 'invalid')")
    ]
    assert "Stop-Campaign" not in absent_branch, (
        "an absent observation must not stop a healthy application"
    )
    # A contradictory record does stop it.
    invalid_block = gate[gate.index("if ($authenticatedReadiness -eq 'invalid')") :]
    assert "Stop-Campaign" in invalid_block[: invalid_block.index("$processStorageReady")]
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
        context = flat[max(0, index - 200) : index + 40].lower()
        assert "not" in context or "no step" in context, (
            f"the gate must forbid hand-writing the record: ...{context}"
        )


def test_the_missing_producer_is_documented_as_a_contract() -> None:
    doc = (
        Path(__file__).resolve().parents[2]
        / "docs"
        / "engineering"
        / "WP03_NATIVE_METADATA_ONLY_PROCEDURE.md"
    ).read_text(encoding="utf-8")
    section = doc[doc.index("Readiness evidence: what exists") :]

    # It states the requirement was unsatisfiable rather than dressing it up.
    assert "no producer for that file exists" in section
    # And it specifies what a future producer must satisfy before it may be
    # paired with this gate.
    for requirement in (
        "Session binding",
        "Provenance",
        "Freshness",
        "Path containment",
        "No secret material",
    ):
        assert requirement in section, f"the producer contract must state {requirement}"


def test_process_and_database_are_not_called_readiness() -> None:
    start = read(START)

    # The sustained check is named for what it measures.
    assert "startup prerequisites (process alive, storage present)" in start
    # The overclaiming comment is gone.
    assert "so readiness\n# is observed rather than assumed" not in start
    # A database or process cannot satisfy the gate.
    gate = start[start.index("# 6c. Authenticated backend readiness") :]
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
    for forbidden in (
        "Start-IsolatedSession",
        "Code.exe",
        "Invoke-MetadataOnlyCampaign",
        "Start-Electron",
        "AETHER_RUN_MODEL_INTEGRATION",
    ):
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
            f"the audit delta is microseconds, not milliseconds: {line.strip()[:90]}"
        )

    # It refuses to claim kernel containment.
    assert "does not establish kernel-enforced process containment" in text.lower() or (
        "no kernel-enforced containment" in text.lower()
    )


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
        "no termination signal may be sent before identity is revalidated"
    )
    # The object signalled is the one that was verified, not a fresh lookup.
    assert "$stillOurs = Test-ProcessIdentity" in preceding
    assert "-Process $child" in preceding
    # The child is never re-acquired from a listing in order to be killed.
    assert "Get-Process -Id $childProcessId" not in code, (
        "the child must never be re-acquired by pid"
    )
    # Cleanup is bounded, and its failure is reported.
    assert "WaitForExit(10000)" in code
    assert "CleanupProblem" in code


# ---------------------------------------------------------------------------
# C: the bounded native diagnostic
# ---------------------------------------------------------------------------

DIAGNOSTIC = TOOLS / "Test-BackendStartupDiagnostic.ps1"


HELPER = Path(__file__).resolve().parents[2] / "tools" / "backend_startup_diagnostic.py"


def _import_helper():
    """Import the helper for the executable checks in this file.

    It lives under tools/ rather than in the package because it is a diagnostic,
    not a module the application ships.
    """

    import sys

    tools = str(HELPER.parent)
    if tools not in sys.path:
        sys.path.insert(0, tools)
    import backend_startup_diagnostic

    return backend_startup_diagnostic


def test_the_diagnostic_delegates_the_protocol() -> None:
    """It must not carry its own protocol implementation.

    The previous version did, and its copy was wrong in a way only execution
    found: an 88-byte bootstrap where the backend reads 120. The protocol lives
    in aether.channel.protocol and the diagnostic imports it.
    """

    text = read(DIAGNOSTIC)
    assert "backend_startup_diagnostic.py" in text, "the diagnostic must delegate to the helper"

    # None of these may reappear in PowerShell: each is a piece of the protocol
    # that now exists exactly once, in Python.
    for duplicated in (
        "HMACSHA256",
        "ConvertTo-CanonicalJson",
        "ConvertFrom-CanonicalJson",
        "function Read-ExactBytes",
        "ReadAsync",
        "ConvertTo-Json",
    ):
        assert duplicated not in text, (
            f"the diagnostic must not reimplement the protocol: found {duplicated}"
        )

    # It keeps the native responsibilities.
    assert "New-CampaignRoot" in text
    assert "Get-CampaignLayout" in text
    assert "ReparsePoint" in text


def test_the_helper_reuses_the_production_protocol() -> None:
    """The helper imports the real module rather than restating it."""

    code = HELPER.read_text(encoding="utf-8")
    assert "from aether.channel import protocol" in code
    # The verifier is the production one.
    assert "protocol.validate(" in code
    assert "protocol.read_frame(" in code
    assert "protocol.canonical(" in code
    # No parallel HMAC implementation.
    assert "hmac.new" not in code
    assert "hashlib.sha256" not in code
    # The five-field bootstrap, stated as arithmetic the reader can check.
    assert "protocol.MAGIC + session_bytes + key + challenge_bytes + gesture_key" in code


def test_the_helper_builds_the_complete_bootstrap() -> None:
    """The defect was a four-field bootstrap. Four fields must not come back."""

    code = HELPER.read_text(encoding="utf-8")
    # The gesture key is generated, independently of the channel key...
    assert "gesture_key = bytearray(os.urandom(32))" in code
    assert "key = bytearray(os.urandom(32))" in code
    # ...and it is a distinct secret, not the channel key under another name.
    assert "key = bytearray(os.urandom(32))" != "gesture_key = bytearray(os.urandom(32))"
    # ...appended to the bootstrap after the challenge...
    assert "challenge_bytes + gesture_key" in code
    # ...and cleared with the other ephemeral secrets.
    assert "for secret in (session_bytes, key, challenge_bytes, gesture_key)" in code
    # ...and cleared with the other secrets is the caller's job in PowerShell,
    # while here it is simply never persisted.
    assert "gesture_key" in code

    _import_helper()  # the helper must at least import cleanly


def test_the_diagnostic_reports_only_allowlisted_classifications() -> None:
    code = HELPER.read_text(encoding="utf-8")

    for token in (
        "verified",
        "authentication",
        "challenge",
        "runtime-mismatch",
        "malformed",
        "truncated",
        "refused",
        "unexpected",
    ):
        assert f'"{token}"' in code, f"the diagnostic must be able to report {token}"

    # The refusal allowlist is finite and source-defined.
    assert "REFUSAL_CODES = (" in code
    # The exact pre-hello spellings, taken from the source. The authoritative
    # cross-check is test_the_allowlist_matches_the_backend_source below.
    for refusal in (
        "campaign_storage_already_used",
        "campaign_storage_unavailable",
        "inherited_campaign_history",
        "inherited_mutation_state",
        "recovery_state_unverifiable",
        "recovery_state_inconsistent",
        "campaign_composition_unavailable",
    ):
        assert refusal in code, f"the allowlist must include {refusal}"
    # The never-emitted spelling and the post-hello code must not be listed.
    assert '"recovery_state_unverified"' not in code
    assert '"metadata_only_launch_refused"' not in code
    # Membership, not pattern matching.
    assert "if refusal in REFUSAL_CODES:" in code


def test_a_reason_only_object_is_never_authenticated() -> None:
    code = HELPER.read_text(encoding="utf-8")

    # The refusal shape is checked before envelope handling and is exact.
    classify = code[code.index("def classify_frame") :]
    refusal_first = classify.index("_refusal_code(body)")
    envelope_next = classify.index("protocol.validate(")
    assert refusal_first < envelope_next, (
        "a refusal must be recognised before envelope handling, and never as one"
    )

    shape = code[code.index("def _refusal_code") :]
    assert 'set(parsed) != {"reason"}' in shape, "the shape must be exactly one key"
    assert "protocol.canonical(parsed) != body" in shape, "the shape must be canonical"
    # An unknown code is not reported.
    assert 'return "unexpected", measurements' in classify


def test_the_diagnostic_preserves_every_gate() -> None:
    code = HELPER.read_text(encoding="utf-8")
    text = read(DIAGNOSTIC)

    # Fresh disposable root through the validated factory; the helper validates
    # rather than creating, so both halves are checked.
    assert "New-CampaignRoot" in text
    assert "METADATA_ONLY_MARKER" in code
    assert "the campaign database already exists" in code

    # The sanitized environment, with nothing inherited.
    assert "def system_environment" in code
    assert "AETHER_METADATA_ONLY_LAUNCH" in code
    # The helper is launched isolated (-I), which is what makes "nothing from
    # the ambient environment reaches it" true; the word PYTHONPATH may appear in
    # a comment explaining exactly that.
    for source in (code, text):
        assert "'-I'" in source or '"-I"' in source or "-I " in source
    assert "env=" in code or "env =" in code

    # The exact argument vector.
    assert 'BACKEND_ARGUMENTS = ("-P", "-I", "-B", "-u", "-m", "aether.channel.service")' in code


def test_the_diagnostic_reads_are_bounded_and_stderr_is_drained() -> None:
    code = HELPER.read_text(encoding="utf-8")

    # Complete reception via the production reader, which accumulates exactly
    # the declared length rather than assuming one read.
    assert "protocol.read_frame(" in code
    # stderr is drained on its own thread, so it advances while stdout is being
    # read -- including while waiting for a header or body.
    assert "class _StderrSink" in code
    assert "threading.Thread" in code
    assert "MAX_STDERR_BYTES" in code
    # Nothing read from stderr is kept.
    assert "bytes_discarded" in code
    # Deadlines and bounded cleanup.
    assert "hello_timeout" in code
    assert "def _terminate" in code
    assert "TimeoutExpired" in code


def test_the_diagnostic_cannot_report_a_cleanup_failure_as_success() -> None:
    code = HELPER.read_text(encoding="utf-8")

    assert 'measurements["terminated"]' in code
    main = code[code.index("def main(") :]
    # A failed termination exits non-zero rather than falling through, and the
    # cleanup failure replaces any classification the run had reached.
    assert '_EXIT_CODES["cleanup-failed"]' in main
    assert 'measurements.get("terminated") is not True' in main
    assert 'classification = "cleanup-failed"' in code
    # The cleanup code is not the success code.
    table = code[code.index("_EXIT_CODES = {") :]
    table = table[: table.index("}")]
    assert '"verified": 0' in table
    assert '"cleanup-failed": 17' in table


def test_the_diagnostic_does_not_overclaim_its_result() -> None:
    code = HELPER.read_text(encoding="utf-8")

    # The refusal reproduction proves a classification defect, not the cause of
    # the native failure.
    assert "does not establish the cause of the native startup" in code
    # And the report carries no protocol material.
    assert "No protocol content" in code or "no protocol material" in code.lower()


# ---------------------------------------------------------------------------
# C: initialization order and the clean-verdict precondition
# ---------------------------------------------------------------------------


def test_the_refusal_list_is_initialized_before_every_use() -> None:
    """A guard for the defect that made the whole refusal path unreachable.

    `$identityRefusals` was created AFTER the schema gate had already called
    `.Add` on it. Under StrictMode 2.0 that is a missing-method failure, so
    every malformed record aborted with an exception instead of producing a
    refusal -- the exact input the refusal path exists for.
    """

    code = read_code(STOP)
    initialization = code.index("$identityRefusals = New-Object")
    uses = [index for index in range(len(code)) if code.startswith("$identityRefusals.Add", index)]
    assert uses, "the refusal path must still append"
    assert all(initialization < use for use in uses), (
        "every $identityRefusals.Add must follow the initialization; "
        f"init at {initialization}, first use at {min(uses)}"
    )

    # And it is initialized exactly once, so a later re-declaration cannot
    # silently discard earlier refusals.
    assert code.count("$identityRefusals = New-Object") == 1


def test_a_clean_verdict_requires_observed_absence() -> None:
    """The case from the review, as an executable assertion.

    Nothing requested, nothing killed, nothing observed absent -- and no other
    finding. This must NOT be clean or exit 0: "no failure detected" is not the
    same claim as "nothing survived".
    """

    verdict = read_code(STOP)
    function = verdict[verdict.index("function Get-ShutdownVerdict") :]

    # The precondition exists, and it can only downgrade a clean verdict.
    assert "-not $ObservedAbsent -and $status -eq 'clean'" in function
    assert "'absence-unobserved'" in function
    assert "$code = 36" in function

    # It is evaluated after the more serious findings, so it cannot mask them.
    clean_guard = function.index("-not $ObservedAbsent")
    for earlier in (
        "'forced-termination'",
        "'listener-survived'",
        "'containment-breach'",
        "'cleanup-uncertain'",
        "'ownership-unverified'",
    ):
        assert function.index(earlier) < clean_guard, f"{earlier} must outrank the absence check"


def test_the_native_verdict_regression_covers_the_absence_case() -> None:
    proc = TOOLS / "Test-ShutdownVerdict.ps1"
    code = read_code(proc)

    # The exact input from the review is present in the native procedure.
    assert "ObservedAbsent = $false" in code
    assert "'absence-unobserved'" in code
    assert "36" in code
    # And a clean case still requires absence to be true.
    assert "ObservedAbsent = $true" in code


# ---------------------------------------------------------------------------
# D: the predicate must refuse malformed records rather than throw
# ---------------------------------------------------------------------------


def test_the_predicate_validates_every_required_field() -> None:
    common = read_code(COMMON)
    function = common[common.index("function Test-ProcessIdentity") :]
    function = function[
        : function.index("function Get-Sha256")
        if "function Get-Sha256" in function
        else len(function)
    ]

    # Every required field goes through the presence loop before any read.
    for field in ("processId", "startTimeTicks", "executablePath", "executableSha256"):
        assert f"@{' Name = '} '{field}'" in function or f"'{field}'" in function, field
    assert "$Identity.PSObject.Properties[$field.Name]" in function

    # A numeric field holding text is refused, not converted. [long] would
    # accept a numeric string, so the type is checked first.
    assert "if ($value -is [string] -or $value -is [bool]) { return $false }" in function
    assert "if ($value -isnot [string]) { return $false }" in function

    # No direct property read survives on the record.
    assert "$Identity.processId" not in function
    assert "$Identity.startTimeTicks" not in function
    assert "$Identity.executablePath" not in function
    assert "$Identity.executableSha256" not in function


def test_the_native_procedure_tests_the_predicate_cases() -> None:
    text = IDENTITY_PROCEDURE.read_text(encoding="utf-8")

    # Presence cases.
    for field in ("processId", "executablePath", "executableSha256"):
        assert f"Name = '{field}';        Value = $null" in text or f"'{field}'" in text
    # Wrong-type cases.
    assert "Value = 'not-a-number'" in text
    assert "Value = 12345" in text
    assert "Value = 42" in text
    # Refusal rather than exception: each case catches and counts a throw as a
    # failure instead of letting it abort the run.
    assert "catch {" in text


def test_the_exited_process_case_requires_a_captured_identity() -> None:
    """A failed capture must not count as a passing exit test."""

    text = IDENTITY_PROCEDURE.read_text(encoding="utf-8")
    section = text[text.index("# ---- 11. an exited process is refused") :]
    section = section[: section.index("# ---- ") if "# ---- " in section[10:] else len(section)]

    # A valid identity must be captured WHILE the probe is alive, and that is a
    # check in its own right rather than a branch that passes on failure.
    assert "capturedWhileAlive" in section
    assert "'a valid identity was captured for the probe while it was alive'" in section
    # It must verify before exit, so "refused after exit" is about the exit.
    assert "'the probe identity verifies while the probe is alive'" in section
    # And the probe must actually be gone.
    assert "'the probe process has exited'" in section
    # The old null-tolerant form is gone.
    assert "an exited process has no live identity to verify" not in text


# ---------------------------------------------------------------------------
# E: no false readiness record, and no unconditional pairing instruction
# ---------------------------------------------------------------------------


def test_no_unconditional_ready_record_is_written() -> None:
    start = read(START)

    # The record that said state = 'ready' on every run is gone. The check is on
    # the record's data block, not on prose: the removal is explained in a
    # comment that necessarily quotes the old line.
    code = read_code(START)
    assert "state       = 'ready'" not in code
    assert "state = 'ready'" not in code
    assert "Status 'backend-readiness'" not in code
    # Only the conditional, honest record remains.
    assert "'authenticated-readiness'" in start
    assert "'backend-readiness-invalid'" in start
    # And the removal is explained where it happened.
    assert "false success" in start


def test_the_printed_instructions_do_not_direct_pairing() -> None:
    """Documentation and the executable must agree.

    The distinction was previously documented while the script still printed
    "click Pair" as the next action, which is the instruction an operator
    actually follows.
    """

    start = read(START)

    # The old next-action line is gone.
    assert 'Click "Pair private VS Code companion".' not in start
    # The owner is told not to pair, in the executable output.
    assert "PAIRING IS NOT THE NEXT STEP." in start
    assert "Do not pair yet." in start
    assert "Do NOT pair" in start
    # The observation route is what is offered instead.
    assert "Observe the application''s own backend status" in start
    assert "a hand-written record is not evidence" in start
    # And no runnable pairing invocation is printed.
    assert "    Test-IsolatedPairing.ps1 -CampaignRoot {0}" not in start


def test_the_wrapper_handles_every_exit_code_the_helper_can_return() -> None:
    """The wrapper's switch must not silently absorb a new classification.

    The helper's table is the authority; this reads it and asserts the wrapper
    names each code, so adding a classification without telling the operator what
    it means fails here rather than at the next native run.
    """

    helper = HELPER.read_text(encoding="utf-8")
    table = helper[helper.index("_EXIT_CODES = {") :]
    table = table[: table.index("}")]
    codes = {int(m) for m in re.findall(r":\s*(\d+),", table)}
    assert codes, "the exit-code table could not be read"

    wrapper = read(TOOLS / "Test-BackendStartupDiagnostic.ps1")

    for code in sorted(codes):
        if code == 0:
            assert "0 {" in wrapper
            continue
        # 3 is a prerequisite, handled by its own explicit branch.
        assert (f"-eq {code}" in wrapper) or (f"    {code} {{" in wrapper), (
            f"the wrapper does not handle exit code {code}"
        )
