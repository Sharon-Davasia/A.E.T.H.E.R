"""Structural guards for the WP03 Windows acceptance scripts (Checkpoint 13).

The acceptance campaign lives in ``tools/windows`` as Windows PowerShell 5.1
scripts. The development host for this repository is Linux and has no
PowerShell, so these scripts cannot be executed - or even parsed - here. That
makes it easy to ship a script that looks authoritative and silently does
something unsafe: launch a model, reuse a real user profile, delete a
directory it did not create, or inherit Phase 3 authority from the shell.

These tests pin the properties that matter without pretending to be a
PowerShell interpreter. They check three independent things:

1. **Structure** - every script declares the strict-mode/error-mode prelude,
   uses no PowerShell 7-only constructs, and does not shadow the automatic
   ``$pid`` variable (which would silently misdirect process cleanup).

2. **Refusal behaviour** - the launch stage must *fail closed* on every
   authority source this milestone forbids, and must never set any of them.

3. **The rules themselves** - the path and layout constraints the scripts
   enforce are re-stated here as a table-driven reference implementation and
   checked against the backend's own ``fixture_layout`` semantics. If the
   scripts and the backend ever disagree about what a valid fixture is, the
   campaign would launch something the backend refuses (or worse, accept a
   layout the backend would reject).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).parents[2]
TOOLS = REPO / "tools" / "windows"

COMMON = TOOLS / "Wp03AcceptanceCommon.ps1"
NATIVE04 = TOOLS / "Wp03Native04.ps1"
NATIVE04_SHUTDOWN = TOOLS / "Wp03Native04Shutdown.ps1"
PREPARE = TOOLS / "Prepare-Candidate.ps1"
LAUNCH = TOOLS / "Start-IsolatedSession.ps1"
STOP = TOOLS / "Stop-IsolatedSession.ps1"
ROOT = TOOLS / "New-CampaignRoot.ps1"
DRIVER = TOOLS / "Invoke-MetadataOnlyCampaign.ps1"
VSCODE = TOOLS / "Prepare-VSCodeCampaign.ps1"
VSCODE_PREFLIGHT = TOOLS / "Start-VSCodeCampaign.ps1"
C1_CONTRACT = TOOLS / "Test-C1PreparationContract.ps1"
NEW_ROOT = TOOLS / "New-CampaignRoot.ps1"
VERIFY = TOOLS / "Test-CandidateVerification.ps1"
PAIRING = TOOLS / "Test-IsolatedPairing.ps1"
INTEGRATION = TOOLS / "Test-PreparationIntegration.ps1"
CONTRACT_TEST = TOOLS / "Test-CampaignContract.ps1"
WRAPPER = TOOLS / "Test-BackendStartupDiagnostic.ps1"
DOC = REPO / "docs" / "engineering" / "WP03_NATIVE_METADATA_ONLY_PROCEDURE.md"

CAMPAIGN_SCRIPTS = (COMMON, PREPARE, LAUNCH, STOP, ROOT, DRIVER, PAIRING, CONTRACT_TEST, INTEGRATION)


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def ps_function_body(text: str, name: str) -> str:
    """The text of one PowerShell function, brace-matched from its declaration."""

    start = text.index(f"function {name}")
    brace = text.index("{", start)
    depth = 0
    for i in range(brace, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return text[start:i + 1]
    raise AssertionError(f"{name} has no matching closing brace")


def read_code(path: Path) -> str:
    """Script text with comments and block help removed.

    Several guards below ask "does this script ever *do* X". Prose that
    explains why X is forbidden (`not \`npm install\``) must not count as
    doing it, so comments are stripped before the scan.
    """
    text = read(path)
    text = re.sub(r"<#.*?#>", "", text, flags=re.DOTALL)
    return "\n".join(
        line for line in text.splitlines() if not line.lstrip().startswith("#")
    )


# ---------------------------------------------------------------------------
# 1. Structure
# ---------------------------------------------------------------------------

# The functions the acceptance scripts may call without defining them: the
# shared output/utility helpers in Wp03AcceptanceCommon.ps1, plus PowerShell's own
# cmdlets. Anything else is a command that resolves only if a human happens to
# have it loaded -- which on the owner's machine means the script dies at that
# line, partway through a procedure that has already changed state.
BUILTIN_CMDLETS = (
    "Add-Content", "Add-Member", "Add-Type", "Clear-Host", "Compare-Object", "ConvertFrom-Json", "ConvertTo-Json", "Copy-Item", "ForEach-Object",
    "Get-Acl", "Get-ChildItem", "Get-CimInstance", "Get-Command", "Get-Content", "Get-Date",
    "Get-EventLog", "Get-FileHash", "Get-Host", "Get-Item", "Get-ItemProperty", "Get-Job",
    "Get-Location", "Get-NetTCPConnection", "Get-Process", "Get-Random", "Get-Variable",
    "Get-WinEvent", "Invoke-WebRequest", "Join-Path", "Measure-Object", "Move-Item",
    "New-Item", "New-Object", "New-TemporaryFile", "Out-File", "Out-String", "Pop-Location",
    "Push-Location", "Read-Host", "Receive-Job", "Remove-Item", "Remove-Job", "Rename-Item",
    "Resolve-Path", "Select-Object", "Select-String", "Set-Acl", "Set-Content",
    "Set-Location", "Set-StrictMode", "Set-Variable", "Sort-Object", "Split-Path",
    "Start-Job", "Start-Process", "Start-Sleep", "Stop-Process", "Test-Connection",
    "Test-NetConnection", "Test-Path", "Wait-Job", "Wait-Process", "Where-Object",
    "Write-Debug", "Write-Error", "Write-Host", "Write-Information", "Write-Output",
    "Write-Progress", "Write-Verbose", "Write-Warning",
)


def _function_names(text: str) -> set[str]:
    return set(re.findall(r"^function\s+([A-Za-z][\w-]*)", text, re.MULTILINE))


# Deliberately every script in tools/windows, not just CAMPAIGN_SCRIPTS: the
# wrapper under test was outside that tuple, which is exactly how an undefined
# helper survived in it. A file that is native-executed belongs here whether or
# not it is part of the campaign sequence.
ALL_WINDOWS_SCRIPTS = tuple(sorted(TOOLS.glob("*.ps1")))


def _helper_sources(script: Path) -> set[Path]:
    source = read_code(script)
    libraries = set()
    for library in (COMMON, NATIVE04, NATIVE04_SHUTDOWN):
        imported = re.search(
            rf"(?mi)^[ \t]*(?:(\$\w+)\s*=\s*Join-Path |\.\s+)[^\n]*\b{re.escape(library.name)}\b",
            source,
        )
        if imported and (
            imported[1] is None
            or re.search(rf"(?mi)^[ \t]*\.\s+{re.escape(imported[1])}\b", source)
        ):
            libraries.add(library)
    # These two dot-sourced libraries also inherit functions from the caller.
    if script in (NATIVE04, NATIVE04_SHUTDOWN):
        libraries.add(COMMON)
    if script == NATIVE04_SHUTDOWN or script.name == "Test-Native04Contract.ps1":
        libraries.add(NATIVE04)
    return libraries


@pytest.mark.parametrize("script", ALL_WINDOWS_SCRIPTS, ids=lambda p: p.name)
def test_every_custom_command_resolves(script: Path) -> None:
    """No acceptance script may call a helper that does not exist.

    This is a native-execution blocker, not a style rule. ``Test-BackendStartup
    Diagnostic.ps1`` called ``Write-Note`` at four places; nothing defines it, so
    the wrapper would have failed at its first informational line under PS 5.1 --
    after the campaign root was created.
    """

    text = read(script)
    available = set(BUILTIN_CMDLETS) | _function_names(text)
    for library in _helper_sources(script):
        available |= _function_names(read_code(library))
    if script == NATIVE04_SHUTDOWN:
        available |= _function_names(ps_function_body(read_code(STOP), "Get-ShutdownVerdict"))
    # Functions extracted from another script and dot-sourced via a scriptblock
    # are legitimately called without a local definition.
    available |= set(re.findall(r"Get-FunctionText\b[\s\S]{0,80}?Name\s+'([A-Za-z][\w-]*)'", text))
    available |= {"Get-FunctionText"}

    # Comments and strings are stripped: prose naming a command is not a call.
    code = re.sub(r"<#[\s\S]*?#>", " ", text)
    code = re.sub(r"(?m)^\s*#.*$", " ", code)
    code = re.sub(r'"(?:`.|[^"`])*"', '""', code)
    code = re.sub(r"'(?:''|[^'])*'", "''", code)

    calls = set(
        re.findall(
            r"\b((?:Write|Stop|Get|New|Resolve|Format|Test|Invoke|Remove|Set|Start|Read|"
            r"Assert|Add|Clear|Select|Send|Wait|Compare|Show|ConvertTo|ConvertFrom)-[A-Za-z][\w-]*)\b",
            code,
        )
    )
    undefined = sorted(calls - available)
    assert not undefined, f"{script.name} calls undefined command(s): {undefined}"


#: Parameters of the shared helpers that the scripts call by name. A helper that
#: exists but does not accept the parameter a caller passes still fails at run
#: time -- and, under PS 5.1, only when that line is reached.
def _helper_parameters(text: str) -> dict[str, set[str]]:
    """Map each function in ``text`` to the parameter names it declares."""

    found: dict[str, set[str]] = {}
    for match in re.finditer(r"^function\s+([A-Za-z][\w-]*)\s*\{", text, re.MULTILINE):
        name = match.group(1)
        rest = text[match.end():match.end() + 1200]
        param = re.search(r"param\s*\(", rest)
        if not param:
            found[name] = set()
            continue
        depth = 0
        index = param.end() - 1
        end = None
        while index < len(rest):
            if rest[index] == "(":
                depth += 1
            elif rest[index] == ")":
                depth -= 1
                if depth == 0:
                    end = index
                    break
            index += 1
        block = rest[param.end():end] if end is not None else ""
        found[name] = set(re.findall(r"\$([A-Za-z_]\w*)", block))
    return found


@pytest.mark.parametrize("script", ALL_WINDOWS_SCRIPTS, ids=lambda p: p.name)
def test_every_helper_call_passes_declared_parameters(script: Path) -> None:
    """A named parameter the helper does not accept is a run-time failure.

    ``Test-Sustained -Seconds`` looked correct and would have thrown at the
    descendant-observation step, after the backend had already been launched.
    """

    text = read(script)
    # Comments and single-line string literals are removed FIRST. A message like
    # Write-Observed "  process -Id ... " contains hyphens that look exactly like
    # a parameter, and scanning through the quote produced four false reports.
    code = re.sub(r"<#[\s\S]*?#>", " ", text)
    code = re.sub(r"(?m)^\s*#.*$", " ", code)
    code = re.sub(r"'(?:''|[^'])*'", "''", code)
    code = re.sub(r'"(?:`.|[^"`])*"', '""', code)

    parameters = _helper_parameters(read(COMMON))
    for library in _helper_sources(script) - {COMMON}:
        parameters.update(_helper_parameters(read(library)))
    problems = []
    for match in re.finditer(
        r"(?<![\w-])((?:Test|Get|Write|New|Wait|Stop|Invoke|Assert|Format|Compare|Read)-[A-Za-z][\w-]*)"
        r"([ \t]+[^\n|;]*)",
        code,
    ):
        name, argument_text = match.group(1), match.group(2)
        if name not in parameters:
            continue
        # A command call ends at the pipeline, a subexpression boundary, or the
        # start of the next statement; the parameters are only what follows within
        # the same simple command.
        argument_text = re.split(r"[|{}()]", argument_text, maxsplit=1)[0]
        declared = parameters[name]
        for named in re.findall(r"(?:^|\s)-([A-Za-z_]\w*)(?=[\s:]|$)", argument_text):
            if named not in declared:
                problems.append(f"{name} -{named}")
    assert not problems, f"{script.name} passes undeclared parameter(s): {sorted(set(problems))}"


def test_campaign_scripts_exist() -> None:
    for script in CAMPAIGN_SCRIPTS:
        assert script.is_file(), f"missing acceptance script: {script.name}"


@pytest.mark.parametrize("script", CAMPAIGN_SCRIPTS, ids=lambda p: p.name)
def test_scripts_use_strict_mode_and_stop_on_error(script: Path) -> None:
    text = read(script)
    # The shared prelude sets both; every other script dot-sources it.
    if script is COMMON:
        assert "Set-StrictMode -Version 2.0" in text
        assert "$ErrorActionPreference = 'Stop'" in text
    else:
        assert 'Wp03AcceptanceCommon.ps1' in text, (
            f"{script.name} must dot-source the shared prelude"
        )


@pytest.mark.parametrize("script", CAMPAIGN_SCRIPTS, ids=lambda p: p.name)
def test_scripts_avoid_powershell_7_only_constructs(script: Path) -> None:
    """The campaign targets Windows PowerShell 5.1 exclusively."""
    text = read(script)
    # `&&` / `||` pipelines, ternary `? :`, null-coalescing `??`, and the
    # parallel `ForEach-Object -Parallel` all require PowerShell 7.
    forbidden = {
        r"&&\s*[A-Za-z$]": "`&&` chaining requires PowerShell 7",
        r"\?\s*@?\(": "ternary/null-coalescing requires PowerShell 7",
        r"\?\?": "null-coalescing requires PowerShell 7",
        r"-Parallel\b": "ForEach-Object -Parallel requires PowerShell 7",
        r"ConvertFrom-Json\s+-AsHashtable": "-AsHashtable requires PowerShell 7",
        r"\bGet-Error\b": "Get-Error is PowerShell 7 only",
    }
    for pattern, why in forbidden.items():
        assert not re.search(pattern, text), f"{script.name}: {why}"


@pytest.mark.parametrize("script", CAMPAIGN_SCRIPTS, ids=lambda p: p.name)
def test_scripts_do_not_shadow_automatic_pid(script: Path) -> None:
    """``$pid`` is automatic; shadowing it would corrupt cleanup loops."""
    text = read(script)
    offenders = [
        line.strip()
        for line in text.splitlines()
        if re.match(r"\s*(foreach\s*\(\s*\$pid\b|\$pid\s*=(?!=))", line)
    ]
    assert not offenders, f"{script.name} shadows the automatic $pid variable: {offenders}"


@pytest.mark.parametrize("script", CAMPAIGN_SCRIPTS, ids=lambda p: p.name)
def test_scripts_declare_cmdlet_binding_and_parameters(script: Path) -> None:
    text = read(script)
    if script is COMMON:
        # The shared library is dot-sourced, not invoked: it must NOT declare
        # a param() block, or dot-sourcing would clobber the caller's params.
        assert not re.search(r"^param\s*\(", text, re.MULTILINE)
        return
    assert "[CmdletBinding()]" in text
    assert re.search(r"^param\s*\(", text, re.MULTILINE)


# ---------------------------------------------------------------------------
# 2. Refusal behaviour of the launch stage
# ---------------------------------------------------------------------------


def _forbidden_variable_block() -> list[str]:
    text = read(LAUNCH)
    match = re.search(r"\$forbiddenVariables = @\((.*?)\n\)", text, re.DOTALL)
    assert match, "launch stage no longer declares a forbidden-variable list"
    return re.findall(r"'([A-Z0-9_]+)'", match.group(1))


def test_launch_refuses_every_authority_source() -> None:
    names = set(_forbidden_variable_block())
    required = {
        # Phase 3 / controlled activation, mutations and the runner.
        "AETHER_PHASE3_AUTHORIZATION",
        "AETHER_PHASE3_SIMULATED",
        # Git effects.
        "AETHER_GIT_EXECUTABLE",
        # Models.
        "AETHER_MODEL_ROOT",
        "AETHER_MODEL_MANIFEST",
        "AETHER_LLAMA_SERVER",
        "AETHER_CODING_ACCEPTANCE_MODEL",
        # Development review seed (also refused by the backend itself).
        "AETHER_REVIEW_DB",
        "AETHER_REVIEW_NARRATIVE",
        "AETHER_REVIEW_DEV_SEED",
    }
    missing = required - names
    assert not missing, f"launch stage does not refuse: {sorted(missing)}"


def test_launch_never_sets_authority_variables() -> None:
    """The campaign must be incapable of granting authority it must not have.

    This test previously *required* ``AETHER_ACCEPTANCE_MODE=fixture`` and
    ``AETHER_FIXTURE_DB`` in the launch environment. That expectation was part
    of the defect it was meant to catch: the backend reads the fixture mode as
    fixture activation, which sets ``mutation_enabled=True`` and enables grant
    issuance and edit execution. A guard can be perfectly consistent with the
    bug it is guarding.

    The corrected contract is the opposite: the launch sets the metadata-only
    marker plus an isolated application database, and every fixture/Phase 3
    variable is asserted *absent*.
    """
    text = read(LAUNCH)
    assignments = set(re.findall(r"'((?:AETHER|SYSTEMROOT|PATH)[A-Z0-9_]*)'\s*=", text))
    assert assignments == {
        "AETHER_METADATA_ONLY_LAUNCH",
        "AETHER_APP_DB",
        "AETHER_DEV_PYTHON",
        "AETHER_DEV_PYTHON_VERSION",
    }, f"unexpected launch environment assignment: {sorted(assignments)}"

    for forbidden in (
        "AETHER_ACCEPTANCE_MODE",
        "AETHER_FIXTURE_DB",
        "AETHER_PHASE3_AUTHORIZATION",
        "AETHER_PHASE3_SIMULATED",
        "_CONTROLLED_ENTRY",
        "AETHER_CODING_ACCEPTANCE_MODEL",
        "AETHER_MODEL_ROOT",
    ):
        assert not re.search(rf"'\s*{forbidden}'\s*=", text) and not re.search(
            rf"'{forbidden}'\s*=", text
        ), (
            f"the launch assigns {forbidden}; a metadata-only campaign must not "
            "carry fixture activation, Phase 3 authorization or model configuration"
        )


def test_launch_requires_explicit_owner_acknowledgement() -> None:
    text = read(LAUNCH)
    assert "AcknowledgeNotAuthorized" in text
    assert "Mandatory" in text
    # The switch must actually gate the launch, not merely be declared.
    gate = re.search(
        r"if\s*\(\s*-not\s+\$AcknowledgeNotAuthorized\s*\)\s*\{\s*\n\s*Stop-Campaign",
        text,
    )
    assert gate, "the acknowledgement switch does not gate the launch"


def test_launch_verifies_artifact_identity_before_starting() -> None:
    text = read(LAUNCH)
    # The digest comparison must appear before direct Electron creation.
    verify_at = text.find("artifact changed since preparation")
    start_at = text.find("$process = [Diagnostics.Process]::Start($startInfo)")
    assert verify_at != -1, "launch stage does not re-verify artifact digests"
    assert start_at != -1, "launch stage does not start the application"
    assert verify_at < start_at, "artifacts are verified after the launch has begun"


def test_launch_is_windows_guarded() -> None:
    """Refuse to run on a non-Windows host rather than half-executing."""
    text = read(LAUNCH)
    assert re.search(r"\$IsWindows|Platform|\$env:OS|Win32NT", text) or (
        "Get-ListeningPortOwners" in text
    ), "launch stage has no Windows applicability guard"


def test_prepare_requires_the_exact_candidate_and_a_clean_tree() -> None:
    text = read(PREPARE)
    assert re.search(r"\^\[0-9a-f\]\{40\}\$", text), "commit must be pinned to 40 hex chars"
    assert "status', '--porcelain'" in text
    assert "working tree is clean" in text
    # A clean tree check that does not fail the stage is not a guard.
    assert re.search(r"Stop-Campaign[^\n]*-Code 10", text)


def test_prepare_uses_npm_ci_not_npm_install() -> None:
    text = read(PREPARE)
    assert "'ci'" in text
    assert "npm', @('install'" not in text, "npm install would rewrite the lockfile"


def test_prepare_checks_the_backend_python_contract() -> None:
    """The desktop client refuses any runtime but its pinned version."""
    text = read(PREPARE)
    assert "ExpectedPythonVersion" in text
    assert "backend-client.ts requires" in text


def test_stop_treats_forced_termination_as_failure() -> None:
    text = read(STOP)
    # A graceful-quit timeout must produce a non-zero verdict.
    assert "forced-termination" in text
    assert "graceful shutdown did not complete" in text

    # The verdict is now built by Get-ShutdownVerdict, which pairs each status
    # with its exit code. Both halves are asserted: a status carrying the wrong
    # code reports a failure under a name that means something else.
    assert re.search(r"\$status\s*=\s*'forced-termination'", text), (
        "the forced-termination verdict must still be produced"
    )
    verdict = text[text.index("function Get-ShutdownVerdict"):]
    forced = verdict[verdict.index("$status = 'forced-termination'"):]
    forced = forced[:forced.index("}")]
    assert re.search(r"\$code\s*=\s*30\b", forced), (
        "forced termination must exit 30 (a failure), not 0"
    )


def test_stop_never_terminates_by_image_name() -> None:
    """Killing by name would destroy unrelated Electron windows."""
    text = read(STOP)
    # CP15: termination is object-bound (`$target.Kill()`), not pid-bound.
    # Neither form may be name-bound.
    assert ".Kill()" in text
    assert "Stop-Process -Name" not in text
    assert "taskkill" not in text.lower()
    assert "Get-Process -Name" not in text


def test_stop_proves_containment_of_the_real_database() -> None:
    """Containment must compare against a LAUNCH-time baseline.

    The earlier version of this test asserted only that the words
    "tasks.sqlite3" and "containment" appeared. The script did contain both
    while hashing the real database at shutdown time - so the "before" value
    was taken after the campaign, and the comparison could never fail.
    """

    stop = read(STOP)
    launch = read(LAUNCH)

    # The baseline is captured at launch and persisted in the launch contract.
    assert "Get-StorageFingerprint" in launch
    assert "storageBaseline" in launch
    assert "storageBaseline" in stop, "shutdown must read the launch-time baseline"

    # The sidecars are part of the footprint.
    assert "-wal" in stop or "-wal" in read(COMMON)
    assert "sidecarFingerprints" in stop or "files" in stop

    # A missing baseline is a FAIL, never a silent pass.
    assert "no launch-time storage baseline" in stop
    assert "containment is UNVERIFIED" in stop

    # A shutdown-time hash may not be used to establish the baseline.
    assert "realDbBefore = Get-Sha256" not in stop, (
        "shutdown-time hashing of the real database would make containment "
        "campaign-against-itself"
    )


def test_scripts_never_escalate_or_change_security_settings() -> None:
    """No admin rights, no elevation, no firewall/Defender/ACL changes."""
    forbidden = (
        "Start-Process -Verb RunAs",
        "runas",
        "New-LocalUser",
        "Set-ExecutionPolicy",
        "netsh advfirewall",
        "Set-MpPreference",
        "Disable-WindowsOptionalFeature",
        "Enable-WindowsOptionalFeature",
        "icacls /grant",
        "takeown",
        "secedit",
    )
    for script in CAMPAIGN_SCRIPTS:
        text = read_code(script).lower()
        for needle in forbidden:
            assert needle.lower() not in text, f"{script.name} contains '{needle}'"


def test_scripts_never_download_or_execute_project_code() -> None:
    forbidden = (
        "Invoke-WebRequest",
        "Invoke-RestMethod",
        "Start-BitsTransfer",
        "curl.exe",
        "wget ",
        "Expand-Archive",
        "npm install",
    )
    # Interpreter invocations need word boundaries: "app_storage.py -"
    # contains "py -" without actually running anything.
    forbidden_patterns = (
        r"\bpython(\.exe)?\s+-(c|m)\b",
        r"(?<![\w.])py(\.exe)?\s+-\d",
    )
    for script in CAMPAIGN_SCRIPTS:
        code = read_code(script)
        for needle in forbidden:
            assert needle not in code, f"{script.name} contains '{needle}'"
        for pattern in forbidden_patterns:
            assert not re.search(pattern, code), f"{script.name} runs project code via /{pattern}/"


def test_scripts_never_delete_recursively_outside_their_own_root() -> None:
    """``Remove-Item -Recurse`` on an operator path is unrecoverable.

    Campaign stages must not delete anything at all: cleanup of a campaign root
    is the owner's, so that no accepted evidence is destroyed by a script.
    """
    for script in CAMPAIGN_SCRIPTS:
        if script is CONTRACT_TEST:
            continue
        text = read_code(script)
        assert "Remove-Item" not in text, (
            f"{script.name} deletes content; campaign cleanup must be manual "
            "and explicit so no accepted evidence is destroyed"
        )


def test_the_contract_stage_deletes_only_its_own_scratch() -> None:
    """The one exception, bounded.

    Test-CampaignContract.ps1 creates synthetic files to exercise the storage
    contract, and must remove them. That is not a campaign-root deletion, and it
    is only allowed because every target is provably inside its own temporary
    directory -- never a campaign root, never evidence, never a user path.
    """

    code = read_code(CONTRACT_TEST)
    # Capture the whole target expression, including quoted and parenthesised
    # forms such as "$syntheticDb-wal" and (Join-Path $workspace 'extra.txt').
    targets = re.findall(r"Remove-Item -LiteralPath (.+?) -Force", code)
    assert targets, "the stage no longer cleans up; either restore it or drop this test"

    # A deletion target is acceptable only if it is rooted in something
    # disposable. Two forms are acceptable: a literal scratch root, or an
    # expression naming a variable that was itself created under the scratch
    # parent. The variable form is checked against its own assignment below, so
    # renaming a fixture root to a campaign path would fail there.
    scratch_roots = ("$scratch", "$syntheticDb", '"$syntheticDb', "(Join-Path $workspace")
    # The capture group already includes the leading $, so it is used as-is.
    #
    # Deliberately NOT included: anything assigned from New-CampaignRoot. That
    # function creates a campaign root, which is operator evidence, not scratch.
    # A previous revision of this list accepted those names and a stage then
    # deleted an entire campaign root with -Recurse; the guard passed because it
    # only asked whether the variable was "disposable-looking".
    disposable = (
        "$scratch",
        "$prepTmp",
        *re.findall(
            r"^\s*(\$[A-Za-z][A-Za-z0-9]*) = (?:Join-Path \$(?:prepTmp|workspace))",
            code,
            re.MULTILINE,
        ),
    )
    for target in targets:
        bare = target.split(" -")[0].strip()
        named = re.findall(r"\$[A-Za-z][A-Za-z0-9_]*", bare)
        assert bare.startswith(scratch_roots) or any(n in disposable for n in named), (
            f"the contract stage deletes {target!r}, which is not provably scratch-local"
        )

    # Every derived variable must be assigned inside the scratch tree, so a
    # rename that pointed one of them at a campaign path would fail here.
    derived = tuple(n for n in disposable if n not in ("$scratch", "$prepTmp"))
    for name in derived:
        if f"Remove-Item -LiteralPath {name} " in code or f"Remove-Item -LiteralPath {name}," in code:
            assignment = re.search(rf"^\s*{re.escape(name)} = (.+)$", code, re.MULTILINE)
            assert assignment, f"{name} is deleted but never assigned"
            # Assigned under a GUID-named temp scratch tree, never under a
            # campaign root: the point is that a deletion target is disposable.
            value = assignment.group(1)
            assert ("GetTempPath()" in value and "[guid]::NewGuid()" in value) or (
                "$scratch" in value or "$workspace" in value
            ), f"{name} is assigned outside a disposable scratch tree: {value!r}"

    # The scratch root is a GUID-named directory under the OS temp path, so two
    # runs cannot collide and no campaign root is ever named this way.
    assert "[System.IO.Path]::GetTempPath()" in code
    assert "[guid]::NewGuid()" in code
    # And it is removed with -Recurse only as the whole scratch directory.
    assert "Remove-Item -LiteralPath $scratch -Recurse" in code

    # A -Recurse deletion must never name a campaign root. This is stated as its
    # own check because the loop above only inspects naming, and a variable that
    # came from New-CampaignRoot looks disposable by that measure while being
    # exactly the thing that must survive.
    campaign_roots = re.findall(
        r"^\s*(\$[A-Za-z][A-Za-z0-9_]*) = New-CampaignRoot", code, re.MULTILINE
    )
    # The contract stage no longer creates campaign roots at all: every runtime
    # staging case moved to the integration harness, because none of them can be
    # reached without the gitignored VSIX. The check still runs -- a root
    # reappearing here must be checked -- but its absence is the expected state,
    # not a vacuous test.
    if campaign_roots:
        for root_name in campaign_roots:
            recursive = re.findall(
                r"Remove-Item -LiteralPath .*" + re.escape(root_name) + r".* -Recurse", code
            )
            assert not recursive, (
                f"the contract stage deletes a campaign root recursively: {recursive}"
            )


# ---------------------------------------------------------------------------
# 3. The layout rules themselves, re-stated as a reference implementation
# ---------------------------------------------------------------------------


def _is_valid_fixture_db(root_name: str, storage_name: str, project_exists: bool) -> bool:
    """Reference model of the constraint the campaign scripts enforce."""
    if "AETHER-Phase2-Fixture-" not in root_name:
        return False
    if storage_name != "storage":
        return False
    return project_exists


@pytest.mark.parametrize(
    ("root_name", "storage_name", "project_exists", "expected"),
    [
        ("AETHER-Phase2-Fixture-cp13-20261203T101500Z", "storage", True, True),
        # The marker must be in the *root*, not merely somewhere in the path.
        ("campaign", "storage", True, False),
        ("AETHER-Phase2-Fixture-cp13", "tasks", True, False),
        # A missing project directory is refused by the backend.
        ("AETHER-Phase2-Fixture-cp13", "storage", False, False),
    ],
)
def test_reference_fixture_rule_matches_backend_semantics(
    root_name: str, storage_name: str, project_exists: bool, expected: bool
) -> None:
    assert _is_valid_fixture_db(root_name, storage_name, project_exists) is expected


def test_reference_rule_agrees_with_backend_marker_and_layout() -> None:
    """Tie the reference model to the backend's own constants."""
    storage_source = (REPO / "backend" / "aether" / "channel" / "app_storage.py").read_text(
        encoding="utf-8"
    )
    marker = re.search(r'FIXTURE_MARKER = "([^"]+)"', storage_source)
    assert marker, "backend no longer declares FIXTURE_MARKER"
    # The scripts hard-code the same literal; a drift would make every
    # campaign root unusable while still *looking* correct.
    common = read(COMMON)
    assert f"$script:FixtureMarker = '{marker.group(1)}'" in common
    assert 'storage_dir.name != "storage"' in storage_source


def test_port_and_version_constants_match_repository_authority() -> None:
    common = read(COMMON)
    transport = (REPO / "backend" / "aether" / "coding" / "transport.py").read_text(
        encoding="utf-8"
    )
    port = re.search(r"DEFAULT_PORT = (\d+)", transport)
    assert port
    assert f"$script:ChannelPort = {port.group(1)}" in common

    desktop = (REPO / "apps" / "desktop" / "package.json").read_text(encoding="utf-8")
    node = re.search(r'"node":\s*"([0-9.]+)"', desktop)
    assert node
    assert f"$script:ExpectedNodeVersion = '{node.group(1)}'" in common

    electron = re.search(r'"electron":\s*"([0-9.]+)"', desktop)
    assert electron
    assert f"$script:ExpectedElectronVersion = '{electron.group(1)}'" in common

    backend_client = (REPO / "apps" / "desktop" / "electron" / "backend-client.ts").read_text(
        encoding="utf-8"
    )
    python = re.search(r"expectedPythonVersion \?\? '([0-9.]+)'", backend_client)
    assert python
    assert f"$script:ExpectedPythonVersion = '{python.group(1)}'" in common


def test_driver_stops_at_a_human_checkpoint_before_launch() -> None:
    """Preparation must be separable from launch, and must always end there.

    The driver used to print the identities and then fall into a ten-second
    countdown that launched the campaign. A countdown is not a decision: it
    turns "the owner reviewed the artifacts" into "the owner did not press
    Ctrl+C in time". This asserts the launch is unreachable from the driver.
    """

    text = read(DRIVER)
    code = read_code(DRIVER)

    prepare_at = _statement_index(text, "Prepare-Candidate.ps1")
    checkpoint_at = _statement_index(text, "Checkpoint: review the prepared artifacts")
    exit_at = _statement_index(text, "Preparation complete - nothing was launched")
    assert -1 < prepare_at < checkpoint_at < exit_at, (
        "the driver must prepare, report, and then stop"
    )

    # No path from the driver to a launch. The names may appear in prose that
    # tells the owner what to run next; they must not appear as a call.
    for forbidden in ("Start-Process", "Test-IsolatedPairing.ps1", "AwaitPairing"):
        assert forbidden not in code, (
            f"the driver must not perform {forbidden!r} itself"
        )
    assert "Start-IsolatedSession.ps1" in text, (
        "the driver must still tell the owner which stage launches"
    )
    # Every mention of the launch script must be a printed instruction, never a
    # call operator followed by the file name.
    for match in re.finditer(r"Start-IsolatedSession\.ps1", code):
        line_start = code.rfind("\n", 0, match.start()) + 1
        line = code[line_start : code.find("\n", match.start())]
        assert "&" not in line and "Write-Host" in line, (
            f"the driver invokes the launch stage instead of instructing: {line.strip()!r}"
        )


def test_driver_cannot_count_down_into_a_launch() -> None:
    """The countdown was the mechanism that made the checkpoint optional."""

    code = read_code(DRIVER)
    assert "Start-Sleep" not in code, (
        "the driver must not wait and then continue: that is a countdown to launch"
    )
    assert "launching in" not in code.lower()
    assert "ObservationSeconds" not in code, (
        "the observation window moved to the pairing stage and must not be here"
    )
    # And it must not shut the session down either: an automatic shutdown cannot
    # coexist with a human pairing step the driver cannot see.
    assert "Stop-IsolatedSession.ps1" in read(DRIVER)  # still named for the owner
    assert "& \"$PSScriptRoot\\Stop-IsolatedSession.ps1\"" not in code, (
        "the driver must not run shutdown on the owner's behalf"
    )


def test_driver_reports_the_campaign_as_unauthorized() -> None:
    text = read(DRIVER)
    assert "PREPARED / NOT AUTHORIZED" in text
    assert "does not authorize anything" in text


def test_runbook_documents_every_stage_and_exit_code() -> None:
    runbook = REPO / "docs" / "engineering" / "WP03_WINDOWS_ACCEPTANCE_RUNBOOK.md"
    assert runbook.is_file()
    text = runbook.read_text(encoding="utf-8")
    for stage in ("Prepare-Candidate", "Start-IsolatedSession", "Stop-IsolatedSession"):
        assert stage in text
    for code in ("10", "11", "12", "13", "14", "15", "20", "21", "22", "30", "31", "32", "40"):
        assert re.search(rf"\b{code}\b", text), f"runbook does not document exit code {code}"


def test_runbook_states_the_campaign_is_not_authorized() -> None:
    text = (REPO / "docs" / "engineering" / "WP03_WINDOWS_ACCEPTANCE_RUNBOOK.md").read_text(
        encoding="utf-8"
    )
    upper = text.upper()
    assert "NOT AUTHORIZED" in upper
    assert "NOT RUN" in upper


# ---------------------------------------------------------------------------
# CP14 part B: process ownership and cleanup
# ---------------------------------------------------------------------------


def test_process_identity_is_creation_bound_not_pid_bound() -> None:
    """A pid is reusable; the recorded identity must bind the instance too."""

    common = read(COMMON)
    for required in (
        "function Get-ProcessIdentity",
        "function Test-ProcessIdentity",
        "creationTicks",
        "executableSha256",
        "parentProcessId",
    ):
        assert required in common, f"process identity lacks {required}"

    # Verification must compare every field and fail closed.
    identity_fn = common.split("function Test-ProcessIdentity", 1)[1].split("\nfunction ", 1)[0]
    for field in ("creationTicks", "executablePath", "executableSha256"):
        assert field in identity_fn, f"Test-ProcessIdentity does not compare {field}"
    assert "return $false" in identity_fn


def test_shutdown_verifies_identity_before_terminating() -> None:
    stop = read(STOP)
    assert "Test-ProcessIdentity" in stop

    # No termination may precede the identity check in the survivors block.
    survivors = stop.split("$survivors = New-Object", 1)[1]
    # Exactly one guarded termination site. CP15 replaced `Stop-Process -Id`
    # with `$target.Kill()` on the verified object, because signalling by pid
    # re-resolves the number after the check.
    assert survivors.count(".Kill()") == 1, "exactly one guarded termination site"
    guarded = survivors.split(".Kill()")[0]
    assert "Test-ProcessIdentity" in guarded, (
        "termination must be preceded by an identity revalidation"
    )
    assert "-Process $target" in guarded, (
        "the object about to be killed must be the object that was verified"
    )
    assert "changed identity before termination; refused" in survivors

    # The check must be a real conditional, not an `if ($false)` stub left in
    # place of one. Mutation M1 during CP14 proved the weaker assertion above
    # still passed after the condition was disabled, so the form is asserted.
    # Anchor on the TERMINATION loop specifically: the survivors list is also
    # iterated once for reporting, and anchoring there would test the wrong one.
    terminator = survivors.split("terminating the verified campaign tree", 1)[1]
    terminator = terminator.split("Stop-Process -Id")[0]
    assert re.search(
        r"if\s*\(\s*-not\s+\(\s*Test-ProcessIdentity", terminator
    ), "termination must be guarded by `if (-not (Test-ProcessIdentity ...))`"
    assert "if ($false)" not in terminator
    assert "${false}" not in terminator


def test_shutdown_never_terminates_by_name_or_stale_pid_list() -> None:
    for script in (LAUNCH, STOP, COMMON):
        text = read(script)
        for forbidden in (
            "Get-Process -Name",
            "Stop-Process -Name",
            "taskkill",
            "Get-Process electron |",
            "Get-Process Code",
        ):
            assert forbidden not in text, f"{script} terminates by name: {forbidden}"

    stop = read(STOP)
    assert "refusing to signal it" in stop or "no termination will be attempted" in stop
    assert "could not be proven campaign-owned; left untouched" in stop
    assert "cleanup-uncertain" in stop
    assert "ownership-unverified" in stop


def test_descendants_are_reenumerated_at_shutdown() -> None:
    """A launch-time snapshot cannot see a child created later."""

    stop = read(STOP)
    assert "Get-ProcessTree -RootId" in stop, (
        "shutdown must re-enumerate the live tree, not trust the launch snapshot"
    )
    assert "Re-enumerate the tree NOW" in stop
    assert "recordedIdentities" in stop


def test_ownership_evidence_is_recorded_immediately_after_launch() -> None:
    """A later startup failure must not strand an untracked process."""

    launch = read(LAUNCH)
    # The session record write must come before the verification banner.
    launch = read_code(LAUNCH)
    session_index = launch.index("Write-Native04Record $sessionPath $sessionRecord")
    verify_index = launch.index("Write-Banner '6. Isolation verification'")
    assert session_index < verify_index, (
        "ownership evidence must be persisted before any startup verification "
        "that could abort the script"
    )
    creation_index = launch.index("Write-Native04Record $nativeEvidence['desktop-process']")
    assert creation_index < session_index
    assert "Get-Native04CreatedProcessIdentity $process" in launch


# ---------------------------------------------------------------------------
# CP14 part C: truthful launch verification
# ---------------------------------------------------------------------------


def test_missing_database_is_failure_not_skip() -> None:
    launch = read(LAUNCH)
    assert "Write-Skip 'fixture database not created yet" not in launch, (
        "a missing candidate database must not downgrade to SKIP"
    )
    assert "Write-Skip 'the backend database did not appear" not in launch
    assert "the backend database did not appear at" in launch
    assert "the launch is BLOCKED" in launch


# ---------------------------------------------------------------------------
# 6. Control flow of the campaign stages
# ---------------------------------------------------------------------------
# These tests read the scripts as PROGRAMS, not as text. Each one locates the
# statements that would commit the campaign to an action -- starting a process,
# writing a session record, or exiting -- and asserts their order. Asserting
# that a string appears somewhere would pass on a script that also relaunches
# on every invocation, which is exactly the defect these tests exist for.


def _statement_index(text: str, needle: str) -> int:
    """Offset of the first executable occurrence of `needle`.

    Comments and block help are removed first, so prose that explains why an
    action is forbidden cannot satisfy a check that the action is reached.
    """
    stripped = re.sub(r"<#.*?#>", "", text, flags=re.DOTALL)
    stripped = "\n".join(
        line for line in stripped.splitlines() if not line.lstrip().startswith("#")
    )
    position = stripped.find(needle)
    assert position >= 0, f"expected statement not found: {needle!r}"
    return position


def _any_statement(text: str, needles: tuple[str, ...]) -> int:
    """Offset of the earliest of several statements, or -1 when none appears."""
    positions = []
    for needle in needles:
        try:
            positions.append(_statement_index(text, needle))
        except AssertionError:
            continue
    return min(positions) if positions else -1


def test_startup_is_sustained_and_listener_ownership_is_verified() -> None:
    """Startup still has to hold; transport readiness lives in the pairing stage."""

    launch = read(LAUNCH)
    # CP16: Wait-Until returned on the first true sample, so "sustained" proved
    # only that readiness happened once. It must now require every sample.
    assert "Test-Sustained" in launch
    assert "$startup.Held" in launch
    assert "$startup.Samples" in launch and "$startup.Failures" in launch
    assert "startup did not remain healthy" not in launch, (
        "the replaced Wait-Until wording is back"
    )

    # Listener ownership and sustained WebSocket readiness now belong to the
    # pairing stage, because they can only be true after the owner pairs.
    pairing = read(PAIRING)
    assert "$sustained.Held" in pairing
    assert "$sustained.Samples" in pairing and "$sustained.Failures" in pairing
    assert "$ownedTree" in pairing
    assert "$foreign" in pairing and "outside the campaign" in pairing
    clean_launch = read_code(LAUNCH)
    clean_launch = re.sub(r"\$startup = Test-Sustained.*?\$startup\.Held\) \{", "", clean_launch, flags=re.DOTALL)
    assert "sustained.Held" not in clean_launch, (
        "the launch stage must not run a second sustained readiness gate"
    )


def test_workspace_hashes_are_verified_after_launch() -> None:
    launch = read(LAUNCH)
    assert "$workspaceHashes" in launch
    assert "synthetic workspace hashes are unchanged" in launch
    assert "workspace inventory drifted" in launch
    assert "Compare-WorkspaceInventory" in launch


def test_containment_is_canonical_not_string_prefix() -> None:
    common = read(COMMON)
    fn = common.split("function Test-CanonicalContainment", 1)[1].split("\nfunction ", 1)[0]
    assert "OrdinalIgnoreCase" in fn
    assert "DirectorySeparatorChar" in fn or "AltDirectorySeparatorChar" in fn
    assert "ReparsePoint" in fn, "containment must refuse reparse points"
    assert "GetFullPath" in fn

    # A bare StartsWith on the raw strings is the defect.
    for script in (LAUNCH, STOP):
        text = read(script)
        assert ".StartsWith($layout.Root" not in text, (
            f"{script} still uses a raw string prefix as containment"
        )


def test_clean_checkout_is_revalidated_immediately_before_launch() -> None:
    launch = read(LAUNCH)
    status_command = "git --no-optional-locks -c core.fsmonitor=false -C $repo status --porcelain"
    assert "no longer the reviewed candidate" in launch
    assert "checkout HEAD" in launch

    # It must happen before the process is started.
    status_index = launch.index(status_command)
    start_index = launch.index("$process = [Diagnostics.Process]::Start($startInfo)")
    assert status_index < start_index, "checkout revalidation must precede launch"


def test_artifact_identity_is_complete_and_honest() -> None:
    launch = read(LAUNCH)
    for required in (
        "wp03-artifact-identity/2",
        "backendTree",
        "desktopSources",
        "lockfiles",
        "electronPackage",
    ):
        assert required in launch, f"artifact identity omits {required}"

    # Explicit non-claims must be present: abbreviated digests and
    # "JS file hashes prove the app" are the two defects being closed.
    assert "does NOT establish" in launch or "does not establish" in launch
    assert "does not establish the identity of the running process image set" in launch
    assert "does NOT establish the identity of" in launch


def test_no_abbreviated_example_digests_are_presented_as_identity() -> None:
    """Example digests with ellipses must never appear as recorded evidence."""

    for script in (LAUNCH, STOP):
        text = read(script)
        for match in re.finditer(r"sha256[^\n]{0,40}?([0-9a-f]{6,})\s*(\.\.\.|…)", text, re.I):
            raise AssertionError(
                f"{script} presents an abbreviated digest as evidence: {match.group(0)!r}"
            )


# ---------------------------------------------------------------------------
# CP14 part G: syntax-only validation stage
# ---------------------------------------------------------------------------


def test_syntax_stage_is_present_and_executes_nothing() -> None:
    syntax = TOOLS / "Test-ScriptSyntax.ps1"
    assert syntax.is_file(), "the PowerShell 5.1 syntax-only stage is missing"
    text = syntax.read_text(encoding="utf-8")

    # It must parse, never run.
    assert "ParseFile" in text
    assert "Start-Process" not in text
    assert "Invoke-Expression" not in text
    assert "& " not in text.replace("&&", ""), "the syntax stage must not invoke a script"
    assert "AcknowledgeNotAuthorized" not in text, "the syntax stage must not be a campaign launcher"

    # It must be explicit that syntax is not acceptance.
    assert "does not mean" in text.lower() or "NOT that a campaign works" in text
    assert "5.1" in text


# ---------------------------------------------------------------------------
# CP14 part D: the VS Code campaign is staged, not launched
# ---------------------------------------------------------------------------

PREPARE_VSCODE = TOOLS / "Prepare-VSCodeCampaign.ps1"


def test_prepare_vscode_stages_without_launching_or_installing() -> None:
    """Preparation must be reviewable by the owner without starting anything.

    WP03 CP14 part D requires the campaign to be split into build-only, launch
    and cleanup stages, so that "prepared" can be inspected before anything
    executes. A preparation stage that starts Code.exe is not preparation.
    """

    assert PREPARE_VSCODE.is_file(), "the VS Code preparation stage is missing"
    text = PREPARE_VSCODE.read_text(encoding="utf-8")

    lowered = text.lower()
    for launcher in ("start-process", "invoke-expression", "& $vscodeexe",
                     "& $exe", "code.exe --", "code --"):
        assert launcher not in lowered, f"preparation stage launches a process: {launcher}"

    # Nothing may be installed into the owner's regular profile.
    for forbidden in (
        r"\.vscode\extensions",
        "code --install-extension",
        "code-insiders --install-extension",
    ):
        assert forbidden not in text, (
            f"preparation stage references the owner profile: {forbidden}"
        )

    # It must say, in the record and the output, that this is not verification.
    assert "PREPARED-NOT-AUTHORIZED-NOT-RUN" in text
    assert "notProven" in text, "the record must state what preparation does not prove"
    assert "owner regular VS Code profile" in text


def test_prepare_vscode_refuses_a_redirected_or_mismatched_binary() -> None:
    """An unreviewed or redirected executable must block preparation."""

    staging = read_code(VSCODE)
    common = read_code(COMMON)
    cli = ps_function_body(common, "Resolve-VSCodeCliEntryPoint")
    path_kind = ps_function_body(common, "Get-Wp03PathKind")
    hashed_text = ps_function_body(common, "Read-Wp03HashedText")
    assert "Resolve-VSCodeCliEntryPoint -VSCodeExePath $VSCodeExe" in staging
    assert "Get-Wp03PathKind $VSCodeExePath" in cli
    for path in ("$codeCmd", "$cliJs"):
        assert f"Read-Wp03HashedText -Path {path}" in cli
    assert "Get-Wp03PathKind $Path" in hashed_text
    assert "Get-FileHash -InputStream $stream" in hashed_text and "$reader.ReadToEnd()" in hashed_text
    assert "ReparsePoint" in path_kind and "throw" in path_kind
    assert "$exeHash -ne $RecordedVSCodeSha256" in staging
    assert "throw 'The executable does not match the reviewed hash.'" in staging
    assert "exit $exitBlocked" in staging


def test_prepare_vscode_keeps_the_campaign_out_of_the_user_profile() -> None:
    """Isolation must not depend on the owner remembering to choose wisely."""

    staging = read_code(VSCODE)
    common = read_code(COMMON)
    assert "Assert-Wp03OutsideUserProfile $CampaignRoot" in staging
    assert "Test-CampaignPathBudget -CampaignRoot $CampaignRoot" in staging
    profile = ps_function_body(common, "Assert-Wp03OutsideUserProfile")
    assert "$profile = $env:USERPROFILE" in profile
    assert "Test-Wp03PathWithin -Parent $profile -Child $Path" in profile
    assert "Test-Wp03PathWithin -Parent $Path -Child $profile" in profile
    assert "Test-Wp03PathWithin -Parent (Join-Path $env:USERPROFILE '.vscode') -Child $VSCodeExe" in staging


IDENTITY_RECORD = REPO / "docs" / "engineering" / "WP03_VSIX_ARTIFACT_IDENTITY.json"
REFERENCE_INVENTORY = REPO / "docs" / "engineering" / "WP03_VSIX_REFERENCE_INVENTORY.json"


def _approved_identity() -> dict[str, object]:
    """The accepted artifact identity, read from the repository's own record."""

    import json

    return json.loads(IDENTITY_RECORD.read_text(encoding="utf-8"))


def test_the_identity_record_is_accepted_and_self_consistent() -> None:
    """The record must describe one artifact, and the inventory must agree.

    A digest in a document is unverifiable on its own. This checks the parts that
    can be checked without the binary artifact: that the record and the reference
    inventory describe the same 30 entries under the same digest, and that the
    inventory digest genuinely is the digest of those entries.
    """

    import hashlib
    import json

    record = _approved_identity()
    assert record["status"] == "ACCEPTED", (
        "the identity is only usable by the acceptance stage once it is accepted"
    )
    artifact = record["artifact"]
    assert artifact["entryCount"] == 30

    inventory = json.loads(REFERENCE_INVENTORY.read_text(encoding="utf-8"))
    assert len(inventory["entries"]) == artifact["entryCount"]
    assert inventory["inventorySha256"] == artifact["inventorySha256"], (
        "the reference inventory and the identity record disagree"
    )

    # Reproduce the digest the canonicalizer computes: sha256 over the compact
    # JSON of the entry list, matching `JSON.stringify` (no spaces after the
    # separators). A digest that does not reproduce is not evidence.
    digest = hashlib.sha256(
        json.dumps(inventory["entries"], separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    assert digest == artifact["inventorySha256"], (
        "the recorded inventory digest is not the digest of the recorded entries"
    )

    paths = [entry["path"] for entry in inventory["entries"]]
    assert paths == sorted(paths), "the reference inventory must be in canonical order"
    assert len(set(paths)) == len(paths), "duplicate entry paths in the reference inventory"
    for entry in inventory["entries"]:
        assert len(entry["sha256"]) == 64, f"abbreviated digest for {entry['path']}"


def test_the_historical_identity_is_retained_as_superseded_evidence() -> None:
    """A superseded identity is evidence, not something to overwrite."""

    record = _approved_identity()
    superseded = record["superseded"]
    assert superseded["canonicalSha256"] != record["artifact"]["canonicalSha256"], (
        "a superseded identity that equals the accepted one is not superseded"
    )
    assert len(superseded["canonicalSha256"]) == 64
    assert len(superseded["inventorySha256"]) == 64
    assert "not reproducible" in superseded["disposition"].lower()


def test_the_acceptance_stages_pin_the_approved_identity() -> None:
    """Both stages must use the *approved* digest, not a value that merely exists.

    The previous version of this test searched the prepare script for whichever
    digest happened to be in STATUS, so it passed while the script pinned a digest
    the toolchain could not produce. This reads the approved value from the
    recorded identity and requires both stages to carry it.
    """

    approved = _approved_identity()["artifact"]["canonicalSha256"]
    approved_inventory = _approved_identity()["artifact"]["inventorySha256"]

    prepare = read_code(VSCODE)
    preflight = read_code(VSCODE_PREFLIGHT)
    common = read_code(COMMON)
    launch = read_code(LAUNCH)

    assert approved in common and approved_inventory in common
    assert "Test-ArtifactIdentity -ArchivePath $VsixPath" in prepare
    assert "Test-ArtifactIdentity -ArchivePath $paths.StagedVsix" in preflight
    for stage in (prepare, preflight):
        assert "-ExpectedCanonicalSha256 $script:ApprovedCanonicalSha256" in stage
        assert "-ExpectedInventorySha256 $script:ApprovedInventorySha256" in stage
        assert "-ExpectedEntryCount $script:ApprovedEntryCount" in stage
    assert approved in launch, "the launch stage must pin the approved canonical digest"
    assert approved_inventory in launch, "the launch stage must pin the approved inventory"

    superseded = _approved_identity()["superseded"]["canonicalSha256"]
    assert superseded not in prepare, (
        "the superseded historical digest must not remain an acceptance pin"
    )
    assert superseded not in launch
    assert superseded not in common and superseded not in preflight

    assert re.search(
        r"if\s*\(\s*\$installedHash\s+-ne\s+\$vsixHash\s*\)", prepare
    ), "the copied artifact must be re-hashed and compared to its source"


def test_a_mismatched_artifact_blocks_preparation() -> None:
    """A non-approved artifact must not become eligible for launch.

    Recording `isCanonical = false` and continuing left the campaign preparable,
    and nothing downstream re-read that field. The mismatch has to stop the stage.
    """

    staging = read_code(VSCODE)
    assert re.search(r"if \(\$vsixHash -ne \$script:ApprovedCanonicalSha256\) \{ throw ", staging)
    assert staging.index("$vsixHash -ne $script:ApprovedCanonicalSha256") < staging.index("'CreateNew'")


def test_the_launch_stage_rechecks_the_approved_identity_independently() -> None:
    """The prepared record proves immutability, not approval.

    A record prepared by an older script, or edited by hand, verifies against
    itself. The launch boundary must therefore re-assert the approved identity
    rather than trusting the record it just validated.
    """

    text = (TOOLS / "Start-IsolatedSession.ps1").read_text(encoding="utf-8")
    assert "approvedCanonical" in text, "the launch stage must name the approved digest"
    assert "refusing to launch" in text, (
        "a launch against a non-approved artifact must refuse, not warn"
    )
    assert re.search(
        r"\$canonicalNow\s+-ne\s+\$approvedCanonical", text
    ), "the launch stage must compare the prepared canonical digest to the approved one"


def test_the_launch_stage_does_not_require_a_listener_before_pairing() -> None:
    """The campaign must not demand the consequence of a step it has not reached.

    Production starts `CodingTransport` lazily inside `create_pairing_code()`, which
    is reached only when the owner clicks "Pair private VS Code companion". A
    readiness gate that requires a listener on 47652 before any interaction can
    never pass. That gate now lives in Test-IsolatedPairing.ps1, which runs after
    the owner has acted and cannot run before it.
    """

    launch = read(LAUNCH)
    pairing = read(PAIRING)

    # The launch stage stops at the owner-pairing boundary and says so.
    assert "awaiting-pairing" in launch, "the stopped state must be named in evidence"
    assert "Test-ChannelEndpoint" not in read_code(LAUNCH), (
        "the launch stage must not probe the channel endpoint: nothing listens yet"
    )
    assert "no listener on channel port" not in read_code(LAUNCH)

    # The pairing stage is where the listener requirement belongs.
    assert "no listener on channel port" in pairing
    assert "Test-ChannelEndpoint" in pairing


def test_the_launch_stage_has_no_resume_path() -> None:
    """A resume mode that launches is a second launch, not a resume.

    Start-IsolatedSession.ps1 reached its port precheck, its Start-Process call
    and its session.json write BEFORE it examined -AwaitPairing. The documented
    "second invocation" therefore either refused at the port check or started a
    second isolated instance and overwrote the first session's records.
    """

    text = read(LAUNCH)

    assert "-AwaitPairing" not in text and "$AwaitPairing" not in text, (
        "the resume parameter must be removed, not merely unreachable"
    )
    assert "PairingTimeoutSeconds" not in text

    # Exactly one launch, one session record. A second Start-Process or a second
    # session.json write would mean two live sessions can exist.
    code = read_code(LAUNCH)
    assert code.count("$process = [Diagnostics.Process]::Start($startInfo)") == 1, (
        "the launch stage must start exactly one Electron process"
    )
    assert code.count("'session.json'") == 2, (
        "the launch stage reads the session record once (single-use guard) "
        "and writes it once"
    )
    assert code.count("Write-Native04Record $sessionPath $sessionRecord") == 1, (
        "the launch stage must write the session record exactly once"
    )
    assert "'CreateNew'" in ps_function_body(read_code(NATIVE04), "Write-Native04Record")

    # And it must not tell the operator to run itself again.
    assert "Start-IsolatedSession.ps1 -CampaignRoot" not in code, (
        "the launch stage must not instruct a second invocation of itself"
    )


def test_startup_readiness_is_not_the_same_as_channel_readiness() -> None:
    """Database creation must never be treated as authenticated readiness.

    The startup window checks process and storage only. The listener and
    WebSocket upgrade checks belong to the pairing stage's observation window.
    Collapsing them is what made the original gate unsatisfiable.
    """

    launch = read(LAUNCH)
    startup = launch[launch.index("$startup = Test-Sustained") : launch.index("if (-not $startup.Held)")]
    assert "Get-ListeningPortOwners" not in startup, (
        "startup readiness must not require a listener"
    )
    assert "Test-ChannelEndpoint" not in startup, (
        "startup readiness must not require a channel endpoint"
    )
    assert "-LiteralPath $fixtureDb" in startup, "startup readiness must check storage"

    pairing = read(PAIRING)
    sustained = pairing[pairing.index("$sustained = Test-Sustained") : pairing.index("if (-not $sustained.Held)")]
    assert "Get-ListeningPortOwners" in sustained
    assert "Test-ChannelEndpoint" in sustained


def test_no_campaign_stage_pairs_on_the_owner_behalf() -> None:
    """Automating pairing would fabricate the authorization the campaign observes.

    Checked in code only: both scripts name `create_pairing_code()` in prose to
    explain why the listener cannot exist yet, and quoted strings are messages
    rather than actions.
    """

    for path in (LAUNCH, PAIRING, DRIVER):
        code = read_code(path)
        code = re.sub(r"'[^'\n]*'", "''", code)
        code = re.sub(r'"[^"\n]*"', '""', code)
        for forbidden in (
            "create_pairing_code",
            "codingCreatePairing",
            "desktop:vscode-pairing",
        ):
            assert forbidden not in code, (
                f"{path.name} must not perform pairing itself (found {forbidden!r})"
            )
        assert "PairingCode" not in code, (
            f"{path.name} must not request or handle a pairing code"
        )

    # Each stage states the boundary where it applies.
    assert "no pairing code is requested" in read(LAUNCH) or (
        "does not do it for you" in read(LAUNCH)
    )
    assert "holds no pairing key and requests no code" in read(PAIRING)


def test_the_campaign_stops_at_a_real_owner_decision() -> None:
    """A checkpoint that cannot refuse is not a checkpoint.

    The driver printed the artifact identities and continued into the launch, so
    an operator who was not watching saw the same run as one who was.
    """

    text = read(DRIVER)
    code = read_code(DRIVER)

    assert "owner-decision.json" in code, "the owner decision must be recorded"
    assert "'preparation-only'" in code
    # The launch value can no longer be produced, so a reader cannot find a
    # record claiming this driver launched something.
    assert "'prepared-and-launched'" not in code.replace(
        "'prepared-and-launched' can no longer be produced by this script", ""
    ), "the driver must not be able to record a launch it cannot perform"

    # And the driver must re-assert the accepted identity itself rather than
    # relying on a downstream stage to be the only guard.
    assert "WP03_VSIX_ARTIFACT_IDENTITY.json" in text
    assert "acceptedCanonical" in text
    assert "full 40-hex" in text, "the driver must refuse an abbreviated candidate"


def test_preparation_enforces_the_accepted_identity() -> None:
    """Describing an artifact and checking it against its own description is circular."""

    text = (TOOLS / "Prepare-Candidate.ps1").read_text(encoding="utf-8")

    assert "WP03_VSIX_ARTIFACT_IDENTITY.json" in text, (
        "preparation must read the accepted identity record"
    )
    assert "acceptedCanonical" in text
    assert "acceptedInventory" in text
    assert "entry content mismatch" in text, (
        "inventory entries must be recomputed from the archive, not trusted"
    )
    assert "the archive contains an entry the inventory does not describe" in text, (
        "an undescribed archive entry must fail"
    )
    assert "recomput" in text, "the inventory digest must be recomputed from its entries"


def test_pairing_verification_cannot_launch_a_second_instance() -> None:
    """Checkpoint 3 must be an observer. This is the defect it exists to fix.

    A stage that can start a process is a stage that can produce a second
    isolated session under the first one's campaign root, overwrite session.json
    and replace the launch baselines. None of those may be reachable.
    """

    code = read_code(PAIRING)

    for forbidden in (
        "Start-Process",
        "New-Item",
        "Set-Content",
        "Add-Content",
        "Out-File",
        "Remove-Item",
        "New-Object System.IO.FileStream",
    ):
        assert forbidden not in code, (
            f"the pairing stage must not {forbidden!r}: it observes, it does not build"
        )

    # It reads the existing records rather than writing them.
    assert "session.json" in code and "launch-contract.json" in code
    assert "Read-JsonFile" in code

    # A missing session is refused, never created.
    assert "This stage resumes an" in code
    assert "it never starts one" in read(PAIRING)


def test_pairing_verification_requires_the_existing_session_identity() -> None:
    """Unverifiable is not verified. The stage must fail closed."""

    code = read_code(PAIRING)

    # The recorded process must be revalidated, not merely found by pid.
    assert "Test-ProcessIdentity" in code
    assert "$session.electronIdentity" in code

    # All four refusal conditions are present and distinct.
    for message in (
        "no longer exists",
        "does not match the recorded identity",
        "the session record is for candidate",
        "is not this campaign's",
    ):
        assert message in code, f"missing refusal: {message!r}"

    # A foreign listener is a separate finding from "nothing answered".
    assert "outside " in code and "the campaign tree" in code
    assert "Code 48" in code and "Code 47" in code


def test_pairing_verification_never_rebaselines_the_evidence() -> None:
    """Recomputing a baseline and writing it back is how drift is laundered.

    Both baselines are captured before launch and persisted in the launch
    contract. Every later checkpoint compares against them; none may replace
    them, or the campaign ends up grading itself.
    """

    contract_writer = read_code(LAUNCH)
    assert "workspaceHashes  = $workspaceHashes" in contract_writer, (
        "the launch contract must persist the workspace hashes for later checkpoints"
    )

    pairing = read_code(PAIRING)
    # Both baselines are compared...
    assert "$contract.storageBaseline" in pairing
    assert "$contract.workspaceHashes" in pairing
    # ...and the stage writes no file at all, so it cannot refresh either.
    assert "Set-Content" not in pairing


def test_the_launch_stage_verifies_isolation_before_reporting_awaiting_pairing() -> None:
    """The owner was told "isolated" before profile and storage were examined.

    Profile containment, storage separation and workspace integrity describe the
    LAUNCH, not the transport, so they belong to checkpoint 1 -- and they must
    all be evaluated before the stage announces it is awaiting pairing.
    """

    code = read_code(LAUNCH)

    announce_at = _statement_index(read(LAUNCH), "Write-Native04Record $nativeEvidence['desktop-verified']")
    for check in (
        "Test-CanonicalContainment -Parent $layout.Root -Child $campaignProfile",
        "Test-CanonicalContainment -Parent $layout.Root -Child $fixtureDb",
        "ordinary storage and campaign storage are not separated",
        "synthetic workspace hashes are unchanged",
        "Assert-Native04NoListener",
        "Authenticated backend is not the pinned child",
    ):
        position = _statement_index(read(LAUNCH), check)
        assert position < announce_at, (
            f"isolation check runs after the awaiting-pairing report: {check!r}"
        )

    # And the startup-stage workspace comparison exists in executable code.
    assert "synthetic workspace hashes are unchanged" in code


def test_shutdown_verifies_the_original_workspace_baseline() -> None:
    """Shutdown compares against launch-time hashes, not a fresh snapshot."""

    code = read_code(STOP)
    assert "workspaceHashes" in code
    # Compared through the one shared helper, both directions, so an added file
    # is a finding rather than an invisible extra.
    assert "Compare-WorkspaceInventory" in code
    assert "the synthetic workspace changed during the campaign" in code
    assert "files, none added" in code
    assert "Format-StorageDifferences" in code, (
        "differences are objects; display sites must render them through the helper"
    )
    # A shutdown that hashed the workspace and stored it would be a new baseline.
    assert "workspaceHashes = " not in code


def test_no_stage_records_a_pairing_credential() -> None:
    """Credentials stay transient. This is checked across every stage.

    The owner types the code into the isolated VS Code. No stage may read it,
    accept it as a parameter, print it, or write it to evidence.
    """

    for path in (LAUNCH, PAIRING, DRIVER, PREPARE, STOP):
        text = read(path)
        # No parameter named for a code or key.
        assert "-PairingCode" not in text, f"{path.name} accepts a pairing code"
        assert "[string]$Code" not in text
        assert "[string]$Key" not in text
        # No evidence field for one.
        for field in ("pairingCode", "pairing_code", "sessionKey", "pairingKey"):
            code = read_code(path)
            code = re.sub(r"'[^'\n]*'", "''", code)
            code = re.sub(r'"[^"\n]*"', '""', code)
            assert field not in code, f"{path.name} references a credential field {field!r}"

    # The launch stage tells the owner explicitly not to record it. This line was
    # dropped when the launch stage stopped instructing pairing, and with it the
    # only place the procedure said what to do with the code -- a credential
    # mishandled in a terminal, a chat or a log is disclosed.
    launch = read(LAUNCH)
    assert "Do NOT copy it into a terminal" in launch
    assert "it is a session credential" in launch


def test_every_documented_command_carries_the_full_candidate() -> None:
    """A procedure that prints an abbreviated SHA teaches the operator to use one.

    The owner copies these lines. `-CandidateCommit $($CandidateCommit.Substring(0,12))`
    is an instruction to run the stage with a prefix, and a prefix match accepts
    a different commit.
    """

    for path in (LAUNCH, PAIRING, DRIVER):
        text = read(path)
        assert "Substring(0,12)" not in text, (
            f"{path.name} prints an abbreviated candidate in a command"
        )

    # The stages that take a candidate require the full form.
    for path in (PAIRING, DRIVER):
        text = read(path)
        assert "[0-9a-fA-F]{40}" in text, (
            f"{path.name} does not reject an abbreviated -CandidateCommit"
        )

    # No printed command may narrow the candidate to a prefix. The launch stage
    # stops printing a runnable pairing command at all now -- pairing is a
    # separately authorized step -- so the check is that the placeholder it does
    # print keeps the full commit as the candidate, and that no format argument
    # abbreviates it.
    launch = read(LAUNCH)
    assert not re.search(r"CandidateCommit\s*\$\{?\s*\w+\.Substring", launch)
    assert "-CandidateCommit <candidate>" in launch
    assert "Do not run it from this output" in launch
    # Every printed pairing command elsewhere keeps the full SHA as a token.
    for path in (PAIRING, DRIVER):
        printed = read(path)
        for match in re.finditer(r"-CandidateCommit\s+(\S+)", printed):
            assert "Substring" not in match.group(1), (
                f"{path.name} prints an abbreviated candidate: {match.group(1)}"
            )


def test_the_owner_procedure_states_the_required_native_exchange() -> None:
    """A narrower Electron-only campaign may omit it; the gate may not.

    The procedure must say plainly that the extension-integration gate needs a
    real isolated VS Code exchange, and must give the installation, connection,
    observation, disconnection and cleanup steps precisely enough to follow.
    """

    runbook = read(RUNBOOK)
    procedure = read(NATIVE_PROCEDURE)

    for text, name in ((runbook, "runbook"), (procedure, "procedure")):
        flat = " ".join(text.split())
        assert "launches Electron, not VS Code" in flat, (
            f"the {name} must not imply the driver exercises an extension host"
        )

    flat = " ".join(procedure.split())
    # The five steps of the exchange are each present.
    for step in (
        "--extensions-dir",
        "--user-data-dir",
        "--install-extension",
        "Install into the isolated profile",
        "disconnect",
        "Shutdown and verified cleanup",
    ):
        assert step.lower() in flat.lower(), (
            f"the procedure does not describe {step!r}"
        )
    # And the gate requirement is stated, not left to the reader.
    assert "extension-integration gate" in flat
    assert "NOT" in procedure.upper()


# ---------------------------------------------------------------------------
# 7. Initialization, the storage contract, and single-use launch
# ---------------------------------------------------------------------------


def test_every_stage_initializes_repo_and_layout_before_use() -> None:
    """An undefined $repo is not a style problem, it is a wrong path.

    `Join-Path $repo 'apps\...'` with $repo = $null resolves relative to the
    process working directory. Under strict mode it fails later; without strict
    mode it silently hashes the wrong file. Both stages must bind these
    themselves rather than inherit them from a dot-sourced caller, because
    Wp03AcceptanceCommon defines functions only.
    """

    for path in (LAUNCH, PAIRING):
        text = read(path)
        assert re.search(r"^\$repo = Get-RepoRoot -ScriptRoot \$PSScriptRoot$", text, re.MULTILINE), (
            f"{path.name} never initializes $repo"
        )
        assert re.search(r"^\$layout = Get-CampaignLayout -CampaignRoot \$CampaignRoot$", text, re.MULTILINE), (
            f"{path.name} never initializes $layout"
        )

    # The common module must not be providing them: it defines functions only.
    common = read(COMMON)
    assert "$repo = " not in common and "$layout = " not in common

    # And in the pairing stage, initialization must precede the first evidence
    # write, or the write itself uses an unbound path. Compared in code only: the
    # .DESCRIPTION prose names Write-Evidence before the call appears.
    pairing = read_code(PAIRING)
    assert pairing.index("$repo = Get-RepoRoot") < pairing.index("Write-Evidence")


def test_the_candidate_is_validated_before_any_evidence_is_written() -> None:
    """A malformed candidate must fail before the campaign records anything."""

    for path in (LAUNCH, PAIRING):
        text = read(path)
        sha_check = text.index("[0-9a-fA-F]{40}")
        assert sha_check < text.index("Write-Evidence"), (
            f"{path.name} writes evidence before validating the candidate"
        )


def test_no_script_reads_a_storage_property_that_does_not_exist() -> None:
    """The whole storage check was vacuous because of this.

    Get-StorageFingerprint returns { path, files[] }. Three consumers read
    applicationDatabase, databaseSha256 and sidecarFingerprints. In PowerShell
    those reads return $null, and `$null -ne $null` is false, so every storage
    comparison passed without examining a file.
    """

    for path in (LAUNCH, PAIRING, STOP):
        code = read_code(path)
        for phantom in ("applicationDatabase", "databaseSha256", "sidecarFingerprints"):
            assert phantom not in code, (
                f"{path.name} reads {phantom!r}, which Get-StorageFingerprint never returns"
            )

    # And the schema is documented where it is produced.
    common = read(COMMON)
    fingerprint = common[common.index("function Get-StorageFingerprint") :]
    fingerprint = fingerprint[: fingerprint.index("\nfunction ", 1)]
    assert "path  = $Path" in fingerprint
    assert "files = $files.ToArray()" in fingerprint
    # One consistent representation, outer record AND nested members. An
    # OrderedDictionary here is what made the live shape check fail with
    # "the fingerprint has no 'path' property".
    executable = "\n".join(
        line for line in fingerprint.splitlines() if not line.lstrip().startswith("#")
    )
    assert "[ordered]@{" not in executable, (
        "Get-StorageFingerprint must not emit OrderedDictionary records"
    )
    assert executable.count("[pscustomobject]@{") >= 3, (
        "the outer record and both nested member forms must be PSCustomObject"
    )


def test_all_three_stages_use_the_one_shared_comparison() -> None:
    """One schema, one comparator. Divergent copies are how this drifted."""

    common = read(COMMON)
    assert "function Test-StorageFingerprintShape" in common
    assert "function Compare-StorageFingerprint" in common
    assert "function Compare-WorkspaceInventory" in common

    # The comparator must cover presence, path, bytes and digest.
    compare = common[common.index("function Compare-StorageFingerprint") :]
    compare = compare[: compare.index("\nfunction ", 1)]
    for field in ("present", "path", "bytes", "sha256"):
        assert field in compare, f"the comparator ignores {field!r}"

    # It validates both sides before comparing, so a malformed baseline is
    # reported rather than compared field-by-field into a vacuous match.
    assert compare.index("Test-StorageFingerprintShape -Fingerprint $Expected") < compare.index("$actualByPath")

    # Every difference carries a Kind and a Path, so a caller can assert WHAT
    # changed with respect to WHICH file. Without this, "returned false" is
    # satisfied by an invalid baseline or any unrelated failure.
    for kind in ("missing", "presence", "bytes", "sha256", "unexpected"):
        assert re.search(rf"Kind\s*=\s*'{kind}'", compare), f"no {kind} classification"
    assert re.search(r"Path\s*=\s*\$path", compare) or re.search(r"Path\s*=\s*\[string\]", compare)
    assert "Path = [string]$member.path" in compare, "the unexpected branch must record its path"
    assert "Invalid     = 'expected'" in compare and "Invalid     = 'actual'" in compare

    for path in (LAUNCH, PAIRING, STOP):
        assert "Compare-StorageFingerprint" in read_code(path), (
            f"{path.name} does not use the shared storage comparison"
        )


def test_the_shape_check_refuses_every_malformed_baseline() -> None:
    """Fail closed on missing, truncated, duplicated and incomplete records."""

    common = read(COMMON)
    shape = common[common.index("function Test-StorageFingerprintShape") :]
    shape = shape[: shape.index("\nfunction ", 1)]

    assert "$files.Count -ne 5" in shape, "a truncated record must be refused"
    assert "-not $seen.Add(" in shape, "a duplicate member must be refused"
    assert "Test-StorageRecordType" in shape, "an unsupported representation must be refused"
    assert "Get-StorageSuffixes" in shape, "the members must be checked against the expected paths"
    assert "no '$field' property" in shape, "a member missing a field must be refused"
    assert "is not 64 hex characters" in shape, "a malformed digest must be refused"
    assert "not '$ExpectedPath'" in shape, "a record for another path must be refused"
    # An absent member carrying a digest is an inconsistent record.
    assert "an absent member carries a sha256" in shape

    # The count guard must stay ahead of the duplicate guard: a six-member
    # record is refused for its count, and a five-member one for the duplicate.
    assert shape.index("$files.Count -ne 5") < shape.index("-not $seen.Add(")


def test_the_workspace_comparison_detects_added_files() -> None:
    """A hash-only check cannot see a file that was added.

    Everything recorded still verifies, so the campaign would report an
    unchanged workspace that now contains something else.
    """

    common = read(COMMON)
    inventory = common[common.index("function Compare-WorkspaceInventory") :]
    inventory = inventory[: inventory.index("\nfunction ", 1)]

    assert "Added" in inventory and "Removed" in inventory and "Changed" in inventory
    # Both directions: recorded files checked, then current files checked.
    assert inventory.index("foreach ($entry in $recorded)") < inventory.index("foreach ($path in $current.Keys)")
    assert "$recordedPaths.ContainsKey" in inventory
    assert "contains no files" in inventory
    # Both representations are normalised first: the in-memory OrderedDictionary
    # at launch and the deserialized PSCustomObject from the contract.
    assert "Get-WorkspaceEntries" in inventory or "Get-WorkspaceEntries" in common
    entries = common[common.index("function Get-WorkspaceEntries") :]
    entries = entries[: entries.index("\nfunction ", 1)]
    assert "[System.Collections.IDictionary]" in entries
    assert "'System.Management.Automation.PSCustomObject'" in entries


def test_a_launched_campaign_root_cannot_be_relaunched() -> None:
    """A campaign is single-use. Relaunching destroys the first attempt's evidence.

    The refusal must come before baselines are captured, before launch evidence
    is written and before any process starts -- all three would overwrite what
    the first attempt recorded.
    """

    text = read(LAUNCH)
    guard = text.index("has already been launched")
    assert guard < text.index("Get-StorageFingerprint -Path $ordinaryAppDb"), (
        "the single-use guard must precede baseline capture"
    )
    assert guard < text.index("$process = [Diagnostics.Process]::Start($startInfo)"), (
        "the single-use guard must precede the launch"
    )
    assert guard < text.index("Write-Native04Record $contractPath $contract"), (
        "the single-use guard must precede writing the launch contract"
    )
    assert "-Code 27" in text
    assert "Use a fresh campaign root" in text


def test_the_owner_stage_verifies_contracts_without_launching() -> None:
    """Static checks cannot establish parsing or a runtime data contract."""

    stage = read(CONTRACT_TEST)

    # Real parser, not a Python approximation of one.
    assert "Parser]::ParseFile" in stage
    assert "[$PSVersionTable.PSVersion.Major -ne 5]" in stage or "$PSVersionTable.PSVersion.Major -ne 5" in stage

    # It exercises the actual functions.
    for function in (
        "Get-StorageFingerprint",
        "Test-StorageFingerprintShape",
        "Compare-StorageFingerprint",
        "Compare-WorkspaceInventory",
    ):
        assert function in stage, f"the owner stage does not exercise {function}"

    # The six storage situations and the added/removed/changed cases.
    for situation in (
        "database creation is detected",
        "database mutation is detected",
        "database deletion is detected",
        "sidecar creation is detected",
        "sidecar deletion is detected",
        "unchanged storage compares equal",
    ):
        assert situation in stage, f"the owner stage does not test {situation!r}"
    assert "an ADDED file is detected by path" in stage
    assert "a REMOVED file is detected by path" in stage
    assert "a CHANGED file is detected by path" in stage

    # The representation matrix and the two duplicate cases.
    for label in ("live/live", "live/JSON", "JSON/live", "JSON/JSON"):
        assert label in stage, f"the owner stage does not exercise {label}"
    assert "a SIX-member record is refused by the count guard" in stage
    assert "a FIVE-member record with a repeated path is refused as a duplicate" in stage

    # Mutation tests must assert the classification and path, not merely that
    # the comparison returned false.
    assert "function Test-DifferenceReported" in stage
    assert "if ($Comparison.Invalid) { return $false }" in stage

    # It must never start an application or touch a real profile. Judged with
    # quoted content removed: the stage legitimately contains 'Start-Process' as
    # the literal it searches the driver text for, and a check that tripped over
    # the guard would be asking the guard to stop existing.
    code = read_code(CONTRACT_TEST)
    code = re.sub(r"'[^'\n]*'", "''", code)
    bare = re.sub(r'"[^"\n]*"', '""', code)
    assert "Start-Process" not in bare, "the owner stage starts a process"
    assert "electron.exe" not in code.lower(), "the owner stage resolves Electron"
    assert "Code.exe" not in bare, "the owner stage starts VS Code"
    assert "Remove-Item -LiteralPath $scratch" in code, "the stage must clean up its scratch dir"


# ---------------------------------------------------------------------------
# 8. The measured Windows runtime defects
# ---------------------------------------------------------------------------
# These pin defects observed on Windows PowerShell 5.1.26100.9818 at candidate
# 20c5334, where the contract stage reported 35 passed / 9 failed. They are
# structural: the runtime behaviour they describe was measured by the owner, not
# by this repository, and nothing here claims Windows success from Linux.


def test_the_storage_fingerprint_emits_one_consistent_type() -> None:
    """Live/live and JSON/live returned false because the types disagreed.

    Measured: a live OrderedDictionary exposes Count, Keys, Values, IsReadOnly,
    IsFixedSize, SyncRoot, IsSynchronized through PSObject.Properties -- not
    'path' and 'files'. A deserialized PSCustomObject exposes path and files.
    The live shape check therefore reported "the fingerprint has no 'path'
    property", and JSON/JSON passed while live/live failed.
    """

    common = read(COMMON)
    fingerprint = common[common.index("function Get-StorageFingerprint") :]
    fingerprint = fingerprint[: fingerprint.index("\nfunction ", 1)]
    executable = "\n".join(
        line for line in fingerprint.splitlines() if not line.lstrip().startswith("#")
    )

    assert "[ordered]@{" not in executable, "the producer must not emit OrderedDictionary"
    # Outer record plus both nested member forms.
    assert executable.count("[pscustomobject]@{") >= 3
    assert "return [pscustomobject]@{" in executable


def test_an_unsupported_representation_is_refused_not_silently_accepted() -> None:
    """A bare OrderedDictionary must fail with an explanation, not pass."""

    common = read(COMMON)
    guard = common[common.index("function Test-StorageRecordType") :]
    guard = guard[: guard.index("\nfunction ", 1)]

    assert "System.Collections.Specialized.OrderedDictionary" in guard
    assert "PSObject.Properties surface is the" in guard
    assert "unsupported representation" in guard
    # And the validator calls it for the outer record and for every member.
    shape = common[common.index("function Test-StorageFingerprintShape") :]
    shape = shape[: shape.index("\nfunction ", 1)]
    assert shape.count("Test-StorageRecordType") >= 2


def test_the_members_must_be_the_expected_database_and_sidecars() -> None:
    """Five unique paths are not a fingerprint of anything.

    The fixed-five requirement stays; what is added is that the five are this
    database's path plus its four sidecars, in order. Five unrelated paths with
    valid hashes must be refused.
    """

    common = read(COMMON)
    assert "function Get-StorageSuffixes" in common
    suffixes = common[common.index("function Get-StorageSuffixes") :]
    suffixes = suffixes[: suffixes.index("\nfunction ", 1)]
    for suffix in ("journal", "wal", "shm", "wal-journal"):
        assert suffix in suffixes

    shape = common[common.index("function Test-StorageFingerprintShape") :]
    shape = shape[: shape.index("\nfunction ", 1)]
    assert "Get-StorageSuffixes" in shape
    assert "must be the database and its four sidecars in a fixed order" in shape
    # Still exactly five.
    assert "$files.Count -ne 5" in shape


def test_differences_carry_a_kind_and_a_path() -> None:
    """A false comparison is not evidence of a specific change.

    The database-creation and sidecar-deletion regressions passed while the
    comparison was entirely broken, because they asserted only that the result
    was false. An invalid baseline satisfies that.
    """

    common = read(COMMON)
    compare = common[common.index("function Compare-StorageFingerprint") :]
    compare = compare[: compare.index("\nfunction ", 1)]

    for kind in ("missing", "presence", "bytes", "sha256", "unexpected"):
        assert re.search(rf"Kind\s*=\s*'{kind}'", compare), f"no {kind} classification"
    assert "Path = [string]$member.path" in compare
    # Invalid baselines are marked, so a caller cannot mistake them for a change.
    assert "Invalid     = 'expected'" in compare
    assert "Invalid     = 'actual'" in compare
    assert "Differences = @()" in compare


def test_the_workspace_comparator_accepts_both_baseline_types() -> None:
    """The launch baseline is an OrderedDictionary; the contract's is JSON.

    Measured: an OrderedDictionary baseline returned false, reporting the
    dictionary's infrastructure properties as removed files. The fixture
    converted to PSCustomObject first, which masked the real launch defect.
    """

    common = read(COMMON)
    entries = common[common.index("function Get-WorkspaceEntries") :]
    entries = entries[: entries.index("\nfunction ", 1)]

    assert "[System.Collections.IDictionary]" in entries, (
        "the OrderedDictionary form must be recognised by type, not by property surface"
    )
    assert "'System.Management.Automation.PSCustomObject'" in entries
    assert "unsupported representation" in entries

    inventory = common[common.index("function Compare-WorkspaceInventory") :]
    inventory = inventory[: inventory.index("\nfunction ", 1)]
    assert "Get-WorkspaceEntries" in inventory, (
        "the comparator must normalise before comparing"
    )


def test_the_contract_stage_exercises_the_production_representation() -> None:
    """The fixture must build an OrderedDictionary, not convert away from one."""

    stage = read(CONTRACT_TEST)

    assert "$orderedBaseline = [ordered]@{}" in stage, (
        "the fixture must construct the launch-stage representation"
    )
    assert "ConvertFrom-Json" in stage, "the deserialized representation must be exercised"
    # The old fixture converted to PSCustomObject before testing; that is the
    # masking this test exists to prevent.
    assert "an unchanged workspace compares equal (OrderedDictionary baseline)" in stage
    assert "an unchanged workspace compares equal (PSCustomObject baseline)" in stage


def test_the_contract_stage_separates_six_and_five_member_duplicates() -> None:
    """The measured split: six members trips the count guard, five trips duplicate."""

    stage = read(CONTRACT_TEST)

    assert "a SIX-member record is refused by the count guard" in stage
    assert "6 members; exactly 5 are required" in stage
    assert "a FIVE-member record with a repeated path is refused as a duplicate" in stage
    assert "the path twice" in stage

    # The count requirement and the validator's ordering are unchanged: the
    # fixture was wrong, not the validator.
    common = read(COMMON)
    shape = common[common.index("function Test-StorageFingerprintShape") :]
    shape = shape[: shape.index("\nfunction ", 1)]
    assert shape.index("$files.Count -ne 5") < shape.index("-not $seen.Add("), (
        "validator ordering must not be changed to satisfy a fixture"
    )


def test_the_quoting_check_reads_the_ast_not_the_text() -> None:
    """The old check matched a comment and failed a script the parser accepts."""

    stage = read(CONTRACT_TEST)

    assert "Get-ExecutableStringValues" in stage
    assert "TokenKind]::StringLiteral" in stage or "TokenKind]::StringExpandable" in stage
    assert "ParseFile" in stage
    # The comment-scanning form is gone.
    assert '$launchText -notmatch \'``"\'' not in stage


def test_no_display_site_joins_difference_objects() -> None:
    """Differences are objects now; joining them prints the type name."""

    for path in (LAUNCH, STOP, PAIRING):
        code = read_code(path)
        assert "Format-StorageDifferences" in code, (
            f"{path.name} must render differences through the helper"
        )
        assert "$storageComparison.Differences) { Write-" not in code, (
            f"{path.name} still interpolates raw difference objects"
        )

    # The pairing stage must also report the Error field, because an invalid
    # baseline carries no differences at all and the reason would be lost.
    pairing = read_code(PAIRING)
    assert "$storageComparison.Error" in pairing, (
        "an invalid baseline must report why it is invalid"
    )


# ---------------------------------------------------------------------------
# 8. The measured Windows preparation defects
# ---------------------------------------------------------------------------
# Measured at candidate d527ed0: PreparationExitCode 14, the canonical archive
# correct and all 30 entry hashes matching, but the inventory digest recomputed
# as 2d8ec5f0... where the accepted value is 6c291e1a...


def test_the_inventory_digest_is_not_recomputed_in_powershell() -> None:
    """Two implementations of JSON.stringify is one too many.

    The preparation stage sorted with Sort-Object (culture-sensitive, so
    case-insensitive) and serialised with ConvertTo-Json. The canonicalizer
    sorts ordinal by byte and serialises with JSON.stringify. Those are not
    interchangeable, and the measured digest proves it: the archive was correct
    and the check was wrong.
    """

    common = read_code(COMMON)
    prepare = read_code(PREPARE)

    # No second serialisation of the entry list anywhere that computes a digest.
    assert "inventorySha256" in common, "the shared helper must exist"
    digest = common[common.index("function Get-InventoryDigest") :]
    nxt = digest.find("\nfunction ", 1)
    if nxt != -1:
        digest = digest[:nxt]
    assert "ConvertTo-Json" in digest, "the payload is passed as input, not as a digest"
    # It must delegate, not compute: the digest comes back from node.
    assert "'--input-type=module'" in digest or '"-e"' in digest or "-e" in digest
    assert "inventorySha256" in digest, "the canonicalizer's own primitive must be used"

    # And the preparation stage must not sort-then-serialise to a digest.
    assert "Sort-Object -Property path" not in prepare, (
        "Sort-Object is culture-sensitive; the canonicalizer compares ordinal"
    )
    assert "Get-InventoryDigest" in prepare or "Test-ArtifactIdentity" in prepare


def test_the_artifact_verification_delegates_to_the_canonicalizer() -> None:
    """--verify re-canonicalises, so a digest of a non-canonical archive fails."""

    common = read_code(COMMON)
    helper = common[common.index("function Test-ArtifactIdentity") :]
    helper = helper[: helper.index("\nfunction ", 1)]

    assert "'--verify'" in helper, "the archive must be re-canonicalised"
    assert "'--expect'" in helper and "'--inventory'" in helper
    assert "ExpectedCanonicalSha256" in helper and "ExpectedInventorySha256" in helper

    # The expected identity is a parameter, never read from the record.
    assert "ExpectedInventorySha256" in helper.split("$checks = New-Object", 1)[0], (
        "the expected digest must be a parameter, not read from the record"
    )
    assert "$recordedDigest -eq $ExpectedInventorySha256" in helper, (
        "the record is compared to the caller's expectation, not trusted"
    )
    assert "$recordedDigest = [string]$inventoryRecord.inventorySha256" in helper


def test_the_helper_keeps_the_checks_a_map_would_lose() -> None:
    """The canonicalizer's Map comparison absorbs a duplicated row."""

    common = read_code(COMMON)
    helper = common[common.index("function Test-ArtifactIdentity") :]
    helper = helper[: helper.index("\nfunction ", 1)]

    # Duplicate, schema, count and recorded-digest guards, each explicit.
    assert "records no path twice" in helper
    assert "more than once" in helper
    assert "every entry carries path, bytes and sha256" in helper
    assert "has the expected entry count" in helper
    assert "ExpectedEntryCount" in helper

    # Ordering: duplicates and schema are decided before node is invoked, so a
    # malformed record is explained without a subprocess.
    assert helper.index("records no path twice") < helper.index("'--verify'")
    assert helper.index("has the expected entry count") < helper.index("'--verify'")


def test_the_inventory_file_hash_is_not_the_content_digest() -> None:
    """Two identities that look alike and are not.

    Prepare-Candidate records the SHA-256 of each artifact FILE. For
    'extension/vsix/inventory' that is the hash of the inventory JSON as
    written. ApprovedInventorySha256 is the digest of JSON.stringify(entries) --
    the archive's semantic content list. Comparing one against the other fails
    every genuine preparation, and rewriting the recorded field to match would
    destroy the artifact-file-hash semantics.
    """

    import hashlib
    import json

    reference = REPO / "docs" / "engineering" / "WP03_VSIX_REFERENCE_INVENTORY.json"
    raw = reference.read_bytes()
    file_hash = hashlib.sha256(raw).hexdigest()
    content_digest = hashlib.sha256(
        json.dumps(json.loads(raw)["entries"], separators=(",", ":")).encode()
    ).hexdigest()

    # The premise of the defect: these really are different.
    assert file_hash != content_digest, "the two identities must differ for this test to mean anything"
    assert content_digest == "6c291e1ab084c119a4bab30aab2efca20f51694354346009beefde8c673863d6"

    staging = read_code(VSCODE)
    # The file hash is compared against the record, not the content digest.
    assert "preparedInventoryFileHash" in staging
    assert "preparedInventory -ne $script:ApprovedInventorySha256" not in staging, (
        "the inventory file hash must not be compared to the content digest"
    )
    # And the content digest is verified separately, via the shared helper.
    assert "Test-ArtifactIdentity" in staging
    assert "ApprovedInventorySha256" in staging, (
        "the content digest must still be verified, just as the right identity"
    )
    assert "WP03_VSIX_REFERENCE_INVENTORY" in staging, (
        "the reference inventory must be verified too"
    )


def test_staging_requires_the_exact_candidate() -> None:
    """40 hex characters is a format check, not an identity check."""

    staging = read_code(VSCODE)
    common = read_code(COMMON)
    assert "liveCandidate" in staging, "the checkout's HEAD must be consulted"
    assert "$prepared.candidateCommit -ne $liveCandidate" in staging
    assert "Read-Wp03PreparedArtifactRecord -Path $preparedRecordPath" in staging
    assert "Read-Wp03PreparedArtifactRecord -Path $paths.Artifacts" in read_code(VSCODE_PREFLIGHT)

    # All seven artifact hashes are recomputed, not just the archive.
    paths = common[common.index("$script:Wp03ArtifactPaths = [ordered]@{"):]
    paths = paths[:paths.index("}")]
    for key in ("desktop/renderer/index.html", "desktop/main/main.js",
                "desktop/main/backend-client.js", "extension/dist/src/extension.js",
                "extension/vsix/raw", "extension/vsix/canonical",
                "extension/vsix/inventory"):
        assert f"'{key}'" in paths, f"the artifact {key} must be recomputed"
    checks = staging[staging.index("foreach ($key in $script:Wp03ArtifactPaths.Keys)"):]
    assert "Join-Path $repo $script:Wp03ArtifactPaths[$key]" in checks
    assert "(Get-Sha256 -Path $full) -ne $recorded" in checks


def test_staging_refuses_before_writing_anything() -> None:
    """A refusal that has already created directories has changed the campaign."""

    staging = read_code(VSCODE)
    first_write = staging.index("::Open($paths.Preparation, 'CreateNew'")
    for refusal in (
        "Assert-Wp03OutsideUserProfile $CampaignRoot",
        "Test-CampaignPathBudget -CampaignRoot $CampaignRoot",
        "Get-VSCodeWorkspaceState -Path $paths.Workspace",
        "Resolve-VSCodeCliEntryPoint -VSCodeExePath $VSCodeExe",
        "Read-Wp03PreparedArtifactRecord -Path $preparedRecordPath",
        "Test-ArtifactIdentity -ArchivePath $VsixPath",
        "Get-OrdinaryVSCodeStateFingerprint",
        "ConvertTo-ValidatedOrdinaryState",
        "overwrite existing campaign settings.json",
        "$stageDirectories = @($layout.VSCodeData, $layout.VSCodeExt, $layout.VSCodeSharedData, $paths.User)",
        "no evidence directory",
    ):
        assert staging.index(refusal) < first_write, refusal
    before, after = staging[:first_write], staging[first_write:]
    for mutation in ("::CreateDirectory(", "::Copy(", ".Write("):
        assert mutation not in before and mutation in after
    assert "::Copy($VsixPath, $paths.StagedVsix, $false)" in after
    assert "'CreateNew', 'Write', 'None'" in after


def test_c1_path_budget_checks_generated_and_existing_paths() -> None:
    common = read_code(COMMON)
    kind = ps_function_body(common, "Get-Wp03PathKind")
    assert "subst.exe" in kind and "Substituted drive refused" in kind
    assert kind.index("GetAttributes($actual)") < kind.index("$parent = $actual")
    budget = ps_function_body(common, "Test-CampaignPathBudget")
    assert "$budgetLayout.PSObject.Properties.Value" in budget and "$paths.PSObject.Properties.Value" in budget
    assert "Test-Wp03PathWithin -Parent $CampaignRoot -Child $path" in budget
    assert "$item.FullName.Length -gt $MaxGeneratedPathLength" in budget
    descend = budget.index("$pending.Push(@{ Path = $item.FullName; Depth = $depth })")
    assert budget.index("ReparsePoint") < descend
    assert budget.index("$depth -gt $MaxDepth") < descend
    assert budget.index("$entryCount = $unseenGenerated.Count") < budget.index("while ($children.MoveNext())")
    assert budget.index("$unseenGenerated.Remove($item.FullName)") < budget.rindex("$entryCount -gt $MaxEntries") < descend
    assert budget.rindex("$stopwatch.Elapsed.TotalSeconds -ge $MaxSeconds") > budget.index("$children.Dispose()")


def test_c1_fingerprints_ordinary_state_with_aggregate_budgets() -> None:
    common = read_code(COMMON)
    fingerprint = ps_function_body(common, "Get-OrdinaryVSCodeStateFingerprint")
    for count in ("$fileCount = 0", "$dirCount = 0", "$totalBytes = 0", "::StartNew()"):
        assert fingerprint.index(count) < fingerprint.index("foreach ($target in $Targets)")
    assert "kind = 'directory'; length = $null; sha256 = $null" in fingerprint
    assert fingerprint.index("byte-count budget exceeded") < fingerprint.index("Get-FileHash -InputStream")
    validator = ps_function_body(common, "ConvertTo-ValidatedOrdinaryState")
    assert "$location.members -isnot [array]" in validator
    assert "$members.ContainsKey($member.relativePath)" in validator
    assert "Test-Wp03ByteCount $member.length" in validator
    assert "Missing inventory directory" in validator


def test_c1_preflight_rejects_self_consistent_but_unapproved_archive() -> None:
    preflight = read_code(VSCODE_PREFLIGHT)
    pin = preflight.index("$stagedSha -ne $script:ApprovedCanonicalSha256")
    assert preflight.index("$stagedSha = Get-Sha256 -Path $paths.StagedVsix") < pin
    assert pin < preflight.index("Test-ArtifactIdentity -ArchivePath $paths.StagedVsix")
    assert "if (-not $verification.Ok) { throw" in preflight
    assert "-ExpectedInventoryFileSha256 $identity.inventoryFileSha256" in preflight
    assert "-ExpectedInventorySha256 $script:ApprovedInventorySha256" in preflight


def test_c1_strict_evidence_validators_read_the_same_bytes_they_hash() -> None:
    common = read_code(COMMON)
    verify = ps_function_body(common, "Test-ArtifactIdentity")
    assert "Read-Wp03GeneratedInventory -Path $InventoryPath -ExpectedSha256 $ExpectedInventoryFileSha256" in verify
    for reader in ("Read-Wp03GeneratedInventory", "Read-Wp03PreparedArtifactRecord"):
        code = ps_function_body(common, reader)
        assert "Read-Wp03JsonEvidence -Path $Path" in code and "-ExpectedSha256 $ExpectedSha256" in code
        assert "Assert-Wp03ObjectFields" in code
    json_reader = re.search(r"(?ms)^function Read-Wp03JsonEvidence \{.*?^\}", common)[0]
    assert "-ExpectedSha256 $ExpectedSha256" in json_reader
    assert json_reader.index("contains a duplicate JSON property") < json_reader.index("ConvertFrom-Json -InputObject")
    text_reader = ps_function_body(common, "Read-Wp03HashedText")
    assert text_reader.index("Get-FileHash -InputStream $stream") < text_reader.index("$reader.ReadToEnd()")


def test_c1_preflight_is_read_only_and_cannot_authorize_operational_modes() -> None:
    preflight = read_code(VSCODE_PREFLIGHT)
    for parameter, measurement in (
        ("ExpectedVSCodeSha256", "VSCodeExeSha256"),
        ("ExpectedCodeCmdSha256", "CodeCmdSha256"),
        ("ExpectedCliJsSha256", "CliJsSha256"),
    ):
        assert f"{parameter} = '{measurement}'" in preflight
    assert "-not (Test-Wp03HexDigest $PSBoundParameters[$parameter])" in preflight
    assert "$cli[$reviewedPins[$parameter]] -ne $PSBoundParameters[$parameter]" in preflight
    assert "$record.nonOperationalTestFixture -and -not $PreflightOnly" in preflight
    operational_at = preflight.index("$mutex = Enter-Native04Operation")
    before_operations = preflight[:operational_at]
    assert re.search(r"(?s)if \(\$PreflightOnly\) \{.*?\breturn\s+\}\s*$", before_operations)
    for effect in ("Start-Process", "[System.Diagnostics.Process]", "--install-extension", "CreateNew", "Write-Evidence",
                   "Write-Native04Record", "Invoke-Native04Install", "Start-Native04Gui"):
        assert effect not in before_operations
    assert preflight.index("$InstallExtension -and -not $AuthorizeInstall") < operational_at
    assert preflight.index("$LaunchGui -and -not $AuthorizeGuiLaunch") < operational_at
    assert preflight.index("$record.nonOperationalTestFixture -and -not $PreflightOnly") < operational_at


def test_c1_requires_the_original_independently_pinned_launch_contract() -> None:
    preflight = read_code(VSCODE_PREFLIGHT)
    assert "(Get-Wp03PathKind $paths.LaunchContract) -ne 'absent'" in preflight
    assert "-not (Test-Wp03HexDigest $ExpectedLaunchContractSha256)" in preflight
    assert "-CandidateCommit $ExpectedCandidateCommit -ExpectedSha256 $ExpectedLaunchContractSha256" in preflight
    assert "-LaunchContractVerified:$checkLaunchContract" in preflight
    assert not re.search(r"\$ExpectedLaunchContractSha256\s*=", preflight)
    validator = ps_function_body(read_code(COMMON), "Assert-VSCodeLaunchContract")
    assert "Read-Wp03JsonEvidence -Path $paths.LaunchContract" in validator
    assert "-ExpectedSha256 $ExpectedSha256" in validator
    for binding in ("'wp03-launch-contract/1'", "$contract.candidateCommit -ne $CandidateCommit", "$contract.campaign.Equals($script:CampaignSchema)",
                    "$contract.fixtureDb", "$contract.workspace", "$contract.workspaceHashes", "$property.Value -ne $file.sha256"):
        assert binding in validator
    assert "@($hashes.PSObject.Properties).Count -ne $Workspace.files.Length" in validator


def test_no_script_references_an_undefined_variable() -> None:
    """$preparedInventory was referenced after being renamed away.

    Under StrictMode Latest that throws at the point of use -- which was during
    preparation-record construction, after the VSIX had already been copied. A
    textual-presence assertion would not have caught it; a definition/use
    comparison does.
    """

    staging = read_code(VSCODE)

    assert "$preparedInventoryFileHash" in staging
    # The bare name must not survive the rename.
    assert not re.search(r"\$preparedInventory(?!FileHash|ContentSha)", staging), (
        "a variable was renamed but an old reference remains"
    )
    # Both identities appear in the record, named unambiguously.
    assert "inventoryFileSha256" in staging
    assert "inventoryContentSha256" in staging
    assert "inventorySha256 = $preparedInventory" not in staging


def test_the_staging_record_names_both_inventory_identities() -> None:
    """One field called inventorySha256 could hold either identity."""

    staging = read_code(VSCODE)
    record = staging[staging.index("preparedRecord = [ordered]@{") :]
    record = record[: record.index("}", record.index("}"))]

    assert "inventoryFileSha256" in record
    assert "inventoryContentSha256" in record
    assert "$script:ApprovedInventorySha256" in record, (
        "the content digest must be the approved identity"
    )
    assert "$preparedInventoryFileHash" in record, (
        "the file hash must come from the record, not from the approved digest"
    )


def test_staging_requires_all_three_lockfiles() -> None:
    """An empty lockfiles map was previously tolerated."""

    staging = read_code(VSCODE)
    common = read_code(COMMON)
    paths = next(line for line in common.splitlines() if line.startswith("$script:Wp03LockfilePaths ="))
    for path in (r"apps\desktop\package-lock.json", r"apps\vscode-extension\package-lock.json", r"backend\uv.lock"):
        assert f"'{path}'" in paths
    validator = ps_function_body(common, "Read-Wp03PreparedArtifactRecord")
    assert "Assert-Wp03ObjectFields $record.lockfiles 'Prepared lockfile identities' $script:Wp03LockfilePaths" in validator
    checks = staging[staging.index("foreach ($name in $script:Wp03LockfilePaths)"):]
    assert "Join-Path $repo $name" in checks and "(Get-Sha256 -Path $full) -ne $recorded" in checks


def test_the_workspace_enumeration_is_fail_closed() -> None:
    """SilentlyContinue turns an unreadable directory into 'nothing found'."""

    checks = ps_function_body(read_code(COMMON), "Get-VSCodeWorkspaceState")
    assert "-Recurse" not in checks and "SilentlyContinue" not in checks
    assert ".EnumerateFileSystemInfos().GetEnumerator()" in checks and "catch" not in checks
    assert "ReparsePoint" in checks and "Hidden" in checks
    descend = checks.index("$pending.Push(@{ Path = $item.FullName; Depth = $depth })")
    assert checks.index("ReparsePoint") < descend
    assert checks.index("$depth -gt $MaxDepth") < descend
    assert checks.index("while ($children.MoveNext())") < checks.index("++$entryCount -gt $MaxEntries") < descend
    assert checks.index("$length = $stream.Length") < checks.index("$length -gt ($MaxBytes - $totalBytes)")
    assert checks.index("$totalBytes += $length") < checks.index("Get-FileHash -InputStream $stream")
    assert checks.rindex("$stopwatch.Elapsed.TotalSeconds -ge $MaxSeconds") > checks.index("$children.Dispose()")


def test_staging_refuses_a_prior_staging_record() -> None:
    """Staging is single-use; overwriting preparation.json would lose a record."""

    staging = read_code(VSCODE)
    assert "already been staged" in staging
    assert staging.index("already been staged") < staging.index("::Open($paths.Preparation, 'CreateNew'")


def test_the_driver_emits_its_own_root_contract() -> None:
    """The driver captured the root internally and only printed it as prose."""

    driver = read_code(DRIVER)
    assert driver.count('Write-Output "WP03-CAMPAIGN-ROOT=') == 1, (
        "exactly one tagged line, emitted once"
    )
    # It is emitted after the preparation stage, not from an early branch, so a
    # failed run cannot publish a root that looks prepared.
    assert driver.index('Write-Output "WP03-CAMPAIGN-ROOT=') > driver.index("Prepare-Candidate.ps1"), (
        "the root must be published only after preparation has run"
    )

    integration = read_code(INTEGRATION)
    assert "owner-decision.json" in integration
    assert "wp03-owner-decision/1" in integration
    assert "preparation-only" in integration
    assert "the driver staged no extensions" in integration


def test_the_integration_harness_builds_genuine_baselines() -> None:
    """Negative cases must start from records preparation actually produced."""

    integration = read_code(INTEGRATION)
    assert "New-GenuineRoot" in integration
    assert "Prepare-Candidate.ps1" in integration
    assert "VerifyExistingArtifacts" in integration

    # Each negative case mutates exactly one field, after a real preparation.
    assert "Invoke-StagingExpecting" in integration
    assert "different candidate" in integration
    assert "not the accepted identity" in integration
    assert "lockfile identities" in integration
    assert "already been launched" in integration
    assert "not permitted" in integration

    # And a failed prerequisite terminates rather than cascading.
    assert "Stop-IfFailed" in integration
    assert "Terminating so later stages are not measured" in integration


def test_the_contract_stage_keeps_no_fabricated_records() -> None:
    """Placeholder records no longer reach their intended refusal boundary."""

    contract = read_code(CONTRACT_TEST)
    assert "New-PreparedRoot" not in contract, (
        "manufactured records belong in the artifact-dependent harness"
    )
    assert "'a' * 40" not in contract
    assert ("'1' * 64") not in contract
    # The artifact-independent classification checks remain. The staging
    # refusals themselves -- missing evidence, already staged, artifacts.json is
    # a directory -- do NOT remain here, because from a clean checkout they are
    # all unreachable: production validates the executable, the VSIX and its
    # inventory before it looks at the root, and the VSIX is gitignored. They
    # moved to the integration harness, which has the artifacts.
    # The message may still appear as a *quoted literal* inside the ordering
    # check that proves it is unreachable. What must not appear is an invocation
    # of the staging script, which is what would actually exercise it.
    assert "& (Join-Path $scriptRoot 'Prepare-VSCodeCampaign.ps1')" not in contract, (
        "every staging refusal needs the VSIX to reach; they belong in the harness"
    )
    # Get-CampaignLayout is the artifact-free layout helper and is exercised
    # directly. The staging script is what must not be invoked: from a clean
    # checkout it exits at the artifact checks, so a case written against it
    # here could only ever assert an unrelated refusal.
    # Reading the script for static analysis is fine; EXECUTING it is not.
    assert "& (Join-Path $scriptRoot 'Prepare-VSCodeCampaign.ps1')" not in contract, (
        "staging is invoked from the contract stage; every such call is unreachable "
        "without the gitignored VSIX and belongs in Test-PreparationIntegration.ps1"
    )
    # And no fixture may be manufactured here to reach one.
    assert "no evidence directory" not in contract
    assert "already been staged" not in contract
    assert "is a directory, not a file" not in contract
    # What is left must be honestly described as artifact-independent.
    assert "metadata-only campaign marker" in contract
    assert "layout is incomplete" in contract
    assert "validates artifacts before it looks at the root" in contract


def test_the_integration_requires_a_reviewed_executable_digest() -> None:
    """Staging against an unverified binary measures the wrong contract."""

    integration = read_code(INTEGRATION)
    assert "AETHER_TEST_VSCODE_SHA256" in integration
    assert "AETHER_TEST_CODE_CMD_SHA256" in integration and "AETHER_TEST_CLI_JS_SHA256" in integration
    assert "RecordedVSCodeSha256" in integration
    checks = integration.index("Stop-IfFailed 'reviewed executable and CLI identities'")
    assert checks < integration.index("'New-CampaignRoot.ps1'")
    # It seeds a permitted workspace before staging, rather than assuming success.
    assert "pre-existing" in integration


def test_the_integration_test_names_the_real_staging_record() -> None:
    """The integration test asserts the record staging actually writes.

    A test that checks for a filename production never produces would fail on a
    correct run, which is the same class of defect as accepting a wrong one.
    """

    staging = read_code(VSCODE)
    integration = read_code(INTEGRATION)

    paths = ps_function_body(read_code(COMMON), "Get-VSCodeCampaignPaths")
    assert "Preparation = Join-Path $Layout.Root 'preparation.json'" in paths
    assert "::Open($paths.Preparation, 'CreateNew'" in staging
    assert "'preparation.json'" in integration, (
        "the integration test must assert the record that staging writes"
    )
    assert "'vscode-preparation.json'" not in integration, (
        "that filename does not exist"
    )
    preflight = ps_function_body(integration, "Invoke-C1PreflightCheck")
    assert "PreparationRecordPath = $preflightPath" in preflight
    assert "ExpectedPreparationRecordSha256 = Get-Sha256 -Path $preflightPath" in preflight
    assert "PreflightOnly = $true" in preflight and "'Start-VSCodeCampaign.ps1') @parameters" in preflight
    invoke = preflight.index("'Start-VSCodeCampaign.ps1') @parameters")
    assert preflight.index("$before = Get-StagingState -Layout $Layout") < invoke
    assert invoke < preflight.index("$after = Get-StagingState -Layout $Layout")
    assert "$after -ceq $before" in preflight
    snapshot = ps_function_body(integration, "Get-StagingState")
    for item in ("$rootItem", "$item"):
        assert snapshot.index(f"{item}.Refresh()") < snapshot.index(f"{item}.LastWriteTimeUtc")
    for layout in ("$layout", "$absentLayout"):
        assert f"Invoke-C1PreflightCheck -Layout {layout} -Name 'real preflight consumes" in integration


def test_c1_synthetic_fixture_cannot_substitute_for_real_artifacts() -> None:
    staging = read_code(VSCODE)
    assert "nonOperationalTestFixture = $nonOperational" in staging
    assert "$nonOperational = $PSBoundParameters.ContainsKey('OrdinaryStateTargets')" in staging
    fixture = read_code(C1_CONTRACT)
    assert "$otherCandidate = ConvertFrom-Json $prepJson" in fixture
    assert ".Clone()" not in fixture
    assert "nonOperationalTestFixture = $true" in fixture
    assert "'Prepared artifact record not found'" in fixture
    assert "'duplicate JSON property: schema'" in fixture
    assert "NO NATIVE READINESS CLAIM" in fixture


def test_c1_preparation_schema_versions_the_required_fixture_marker() -> None:
    staging = read_code(VSCODE)
    preflight = read_code(VSCODE_PREFLIGHT)
    fixture = read_code(C1_CONTRACT)
    integration = read_code(INTEGRATION)
    assert "schema = 'wp03-vscode-prep/2'" in staging and "schema = 'wp03-vscode-prep/2'" in fixture
    schema_gate = preflight.index("$schema.Value.Equals('wp03-vscode-prep/2')")
    assert preflight.index("Read-Wp03JsonEvidence -Path $paths.Preparation") < schema_gate
    assert schema_gate < preflight.index("$record.nonOperationalTestFixture -isnot [bool]")
    assert "'wp03-vscode-prep/1'" not in preflight
    assert "Value = 'wp03-vscode-prep/1'; Reason = 'Unsupported preparation record schema'" in fixture
    assert "$prep.schema -ceq 'wp03-vscode-prep/2'" in integration
    assert "$prep.nonOperationalTestFixture -is [bool] -and -not $prep.nonOperationalTestFixture" in integration


def test_the_integration_test_reports_not_run_without_artifacts() -> None:
    """A positive path claimed without artifacts would be a fabricated result."""

    integration = read_code(INTEGRATION)
    assert "NOT RUN" in integration
    assert "exit 3" in integration, "an unexercised boundary must not exit 0"

    # It runs the real stages, in order, and requires their real records.
    assert "Prepare-Candidate.ps1" in integration
    assert "Prepare-VSCodeCampaign.ps1" in integration
    assert "Invoke-MetadataOnlyCampaign.ps1" in integration
    assert "'artifacts.json'" in integration
    assert "VerifyExistingArtifacts" in integration

    # It does not build or install anything.
    for forbidden in ("npm ci", "npm run build", "package:vsix", "artifact:canonicalize"):
        assert forbidden not in integration, f"the integration test must not {forbidden}"


def test_the_contract_stage_does_not_fabricate_a_positive_path() -> None:
    """Placeholder records test a shape, not the producer-consumer boundary."""

    contract = read_code(CONTRACT_TEST)
    assert "Test-PreparationIntegration" in contract, (
        "the contract stage must point at the real integration test"
    )
    # And it must say plainly that it does not run preparation itself.
    assert "NOT RUN" in contract or "does not run Prepare-Candidate" in contract


def test_the_driver_launch_check_reads_the_ast() -> None:
    """The driver's help text names the launch stage; a source scan fails on it."""

    contract = read_code(CONTRACT_TEST)
    assert "CommandAst" in contract, "executable invocations must be inspected"
    assert "ParseFile" in contract
    # The prose-scanning form is gone.
    assert "$driverText -notmatch 'Start-IsolatedSession'" not in contract


def test_refusal_captures_include_the_information_stream() -> None:
    """Write-Fail uses Write-Host, which is the information stream, not stdout."""

    contract = read_code(CONTRACT_TEST)
    assert "2>&1" not in contract, (
        "2>&1 does not capture Write-Host; use *>&1"
    )
    assert "*>&1" in contract


def test_the_approved_identity_constants_match_the_record() -> None:
    """A constant that can drift from the record is worse than no constant.

    Test-ArtifactIdentity takes the expected identity as an argument so a record
    cannot vouch for itself. That only works if the constants equal the accepted
    values, so they are pinned to the record here.
    """

    import json

    common = read(COMMON)
    record = json.loads(
        read(REPO / "docs" / "engineering" / "WP03_VSIX_ARTIFACT_IDENTITY.json")
    )
    artifact = record["artifact"]

    canonical = re.search(r"ApprovedCanonicalSha256 = '([0-9a-f]{64})'", common)
    inventory = re.search(r"ApprovedInventorySha256 = '([0-9a-f]{64})'", common)
    count = re.search(r"ApprovedEntryCount = (\d+)", common)

    assert canonical, "the approved canonical digest constant must exist"
    assert inventory, "the approved inventory digest constant must exist"
    assert count, "the approved entry count constant must exist"
    assert canonical.group(1) == artifact["canonicalSha256"]
    assert inventory.group(1) == artifact["inventorySha256"]
    assert int(count.group(1)) == artifact["entryCount"]


def test_preparation_verifies_against_both_inventories() -> None:
    """The generated inventory alone leaves the reference unexercised."""

    prepare = read_code(PREPARE)
    assert prepare.count("Test-ArtifactIdentity") >= 2, (
        "preparation must verify the generated and the reference inventory"
    )
    assert "WP03_VSIX_REFERENCE_INVENTORY" in prepare
    assert "reference verification failed" in prepare or "reference:" in prepare


def test_preparation_does_not_trust_a_recorded_digest() -> None:
    """A digest field can be stale, edited, or copied from another build."""

    common = read_code(COMMON)
    helper = common[common.index("function Test-ArtifactIdentity") :]
    helper = helper[: helper.index("\nfunction ", 1)]

    # The recorded-digest check runs first, and the archive comparison runs
    # after it -- so a record that passes is still verified against bytes.
    recorded_at = helper.index("$recordedDigest -eq $ExpectedInventorySha256")
    verify_at = helper.index("'--verify'")
    assert recorded_at < verify_at, (
        "the record check must not replace the archive comparison"
    )
    assert "'--expect'" in helper and "'--inventory'" in helper
    # The measured digests are taken from the canonicalizer's own output, not
    # copied from the record.
    assert "$result.CanonicalSha = $Matches[1]" in helper
    assert "$result.InventorySha = $Matches[1]" in helper


def test_the_verification_result_reports_success_explicitly() -> None:
    """param([string]$Failure) coerces $null to '', and $null -eq '' is false.

    So deriving Ok from a null comparison reported failure on every success, and
    a passing verification could never be observed as passing.
    """

    common = read_code(COMMON)
    helper = common[common.index("function Test-ArtifactIdentity") :]
    helper = helper[: helper.index("\nfunction ", 1)]

    assert "param([bool]$Succeeded" in helper, "success must be an explicit flag"
    assert "$result.Ok = ($null -eq $Failure)" not in helper, (
        "Ok must not be derived from a string-typed parameter"
    )
    assert "$result.Ok = $true" in helper and "$result.Ok = $false" in helper
    assert "$result.Failure = $null" in helper, "a success must report no failure"

    # And no bare `if` used as a subexpression: three of these were passed to
    # addCheck, where they are not valid PowerShell expressions.
    assert not re.search(r"\(\s*\n\s*if \(", helper), (
        "a bare if statement is not a valid subexpression argument"
    )


def test_the_schema_check_is_a_required_fields_check() -> None:
    """Extra properties are tolerated; the three fields are required."""

    common = read_code(COMMON)
    helper = common[common.index("function Test-ArtifactIdentity") :]
    helper = helper[: helper.index("\nfunction ", 1)]

    assert "every entry carries path, bytes and sha256" in helper
    assert "exactly path/bytes/sha256" not in helper, (
        "the check does not reject extra properties and must not claim to"
    )


def test_the_root_stage_reports_on_the_success_stream() -> None:
    """Write-Host is the host stream; a pipeline cannot capture it."""

    root = read_code(NEW_ROOT)
    assert "WP03-CAMPAIGN-ROOT=" in root, "a deliberate machine-readable contract"
    assert "Write-Output \"WP03-CAMPAIGN-ROOT=" in root

    driver = read_code(DRIVER)
    assert "WP03-CAMPAIGN-ROOT=" in driver
    assert "$rootLines.Count -ne 1" in driver, "absent or ambiguous must be fatal"
    assert "exit 41" in driver
    # The old heuristic -- any string that looks like a drive path -- is gone.
    assert "^-match '^[A-Za-z]:" not in driver


def test_vscode_preparation_adopts_and_never_creates_a_root() -> None:
    """New-CampaignRoot refuses an existing root and stamps a fresh timestamp."""

    text = read_code(VSCODE)
    assert "New-CampaignRoot -Parent" not in text, (
        "the stage must adopt the prepared root, not create a second one"
    )
    assert "Get-CampaignLayout -CampaignRoot $CampaignRoot" in text

    # It must consume the record preparation actually writes, not an invented
    # one. Prepare-Candidate.ps1:501 writes evidence\artifacts.json.
    paths = ps_function_body(read_code(COMMON), "Get-VSCodeCampaignPaths")
    assert "Artifacts = Join-Path $Layout.Evidence 'artifacts.json'" in paths
    assert "$preparedRecordPath = $paths.Artifacts" in text
    assert "identity.json" not in text, (
        "staging must not expect a record preparation never writes"
    )
    assert "Read-Wp03PreparedArtifactRecord -Path $preparedRecordPath" in text
    reader = ps_function_body(read_code(COMMON), "Read-Wp03PreparedArtifactRecord")
    assert "$record.schema.Equals('wp03-artifacts/1')" in reader

    # And it must refuse a record whose digests are not the accepted identity,
    # rather than merely parsing whatever JSON it finds.
    assert "ApprovedCanonicalSha256" in text or "approved" in text.lower()
    assert "not the accepted identity" in text

    # It must refuse a root that has already launched, using both real records.
    assert "@($paths.Session, $paths.LaunchContract)" in text
    assert "already been launched" in text

    # It must not write a .py fixture: the launcher refuses those.
    assert "'app.py'" not in text


def test_preparation_leaves_the_workspace_to_the_launcher() -> None:
    """Two writers of one baseline is one writer too many."""

    text = read_code(VSCODE)
    assert "$workspaceState = Get-VSCodeWorkspaceState -Path $paths.Workspace" in text
    assert "workspace = $workspaceState" in text
    check = ps_function_body(read_code(COMMON), "Get-VSCodeWorkspaceState")
    assert "not permitted" in check
    assert "state = if ($kind -eq 'absent') { 'absent' }" in check
    apply = text[text.index("::Open($paths.Preparation, 'CreateNew'"):]
    assert "$paths.Workspace" not in apply and "$paths.LaunchContract" not in apply


def test_preparation_refuses_a_launched_root_by_its_real_records() -> None:
    """The launch stage writes session.json and launch-contract.json."""

    text = read_code(VSCODE)
    launch = read_code(LAUNCH)
    paths = ps_function_body(read_code(COMMON), "Get-VSCodeCampaignPaths")

    # The names staging refuses must be the names the launch stage creates.
    for field, record in (("Session", "session.json"), ("LaunchContract", "launch-contract.json")):
        assert f"{field} = Join-Path $Layout.Evidence '{record}'" in paths
        assert f"$paths.{field}" in text
        assert f"'{record}'" in launch, f"the launch stage must create {record}"

    assert "'launch.json'" not in text, "staging must not invent a launch record"


def test_an_existing_artifact_path_does_not_repackage() -> None:
    """-SkipBuild still packages; verification of existing artifacts must not."""

    prepare = read_code(PREPARE)
    assert "VerifyExistingArtifacts" in prepare
    # The packaging commands are inside the branch that verification skips.
    pkg = prepare.index("package:vsix")
    first_guard = prepare.index("if ($VerifyExistingArtifacts)")
    assert first_guard < pkg, "packaging must be guarded by the verify-only path"

    # And the claim about npm ci must not be made when nothing was installed.
    assert "dependencies      not installed" in prepare


def test_the_campaigns_are_described_distinctly() -> None:
    """The metadata-only driver launches Electron; it does not start VS Code."""

    text = RUNBOOK.read_text(encoding="utf-8")

    flat = " ".join(text.split())
    assert "launches Electron, not VS Code" in flat, (
        "the runbook must not imply native extension integration"
    )
    assert "RecordedVSCodeSha256" in flat, (
        "the executable identity parameter must be named where it is distinguished"
    )
    assert "not an AppContainer runtime trust pin" in flat, (
        "the executable identity must be distinguished from the runtime trust pin"
    )
    assert "UNAVAILABLE" in flat, "the native runner state must be stated"


def test_syntax_stage_covers_every_campaign_script() -> None:
    """A script the syntax stage skips is a script that has never been parsed.

    The stage globs `*.ps1` beside itself, so coverage is implicit. This asserts
    the implicit property explicitly: every campaign script lives in that
    directory, and the set is non-trivial.
    """

    text = (TOOLS / "Test-ScriptSyntax.ps1").read_text(encoding="utf-8")
    assert re.search(r"-Filter\s+'\*\.ps1'", text), "the stage must glob every .ps1"
    assert "Get-ChildItem -LiteralPath $Path" in text

    scripts = {p.name for p in TOOLS.glob("*.ps1")}
    for required in (
        "Wp03AcceptanceCommon.ps1",
        "Start-IsolatedSession.ps1",
        "Stop-IsolatedSession.ps1",
        "Test-ScriptSyntax.ps1",
        "Prepare-VSCodeCampaign.ps1",
    ):
        assert required in scripts, (
            f"{required} must live beside the syntax stage so it is parsed; "
            f"found: {sorted(scripts)}"
        )


# ---------------------------------------------------------------------------
# CP15 part B: no identity, no signal
# ---------------------------------------------------------------------------


def test_legacy_session_without_identity_cannot_close_a_window() -> None:
    """`-not $identityKnown -or (...)` let an unprovable session be signalled.

    The else-branch above it populated `$rootProcess` *for reporting only*, so
    the bypass meant the script decided not to act and then acted anyway.
    CloseMainWindow posts WM_CLOSE, which terminates the application: it is a
    signal and needs the same proof as Kill().
    """

    text = STOP.read_text(encoding="utf-8")

    assert "-not $identityKnown" not in text, (
        "an identity-absent session must not be able to reach CloseMainWindow()"
    )
    # Verification is now one expression ANDing three independent facts: the
    # signalling gate, a known identity, and the identity test itself. The
    # operand order changed; what must not change is that every operand is
    # required, so an absent or mismatched identity cannot be a pass.
    assert re.search(
        r"\$verified\s*=\s*\(Test-MaySignalProcesses\)\s*-and\s*\$identityKnown\s*-and\s*\(",
        text,
    ), (
        "verification must require a known identity and gate on may-signal, "
        "not treat absence as a pass"
    )
    verified_block = text[text.index("$verified = "):]
    verified_block = verified_block[:verified_block.index("\n    }")]
    assert " -or " not in verified_block, "the verification must not be an OR"
    assert not re.search(r"\$verified\s*=\s*\$true", text)


def test_every_signal_revalidates_the_actual_process_object() -> None:
    """A pid check is not a check on the object the signal reaches."""

    text = STOP.read_text(encoding="utf-8")

    # Graceful path: the object is passed to the verifier.
    assert "-Process $rootProcess" in text, (
        "the graceful path must verify the exact process object it will signal"
    )

    # Forced path: resolve once, verify that object, kill that object.
    terminate = text[text.index("terminating the verified campaign tree"):]
    assert re.search(r"\$target\s*=\s*Get-Process\s+-Id\s+\$processId", terminate), (
        "the forced path must resolve the process object before verifying it"
    )
    assert "-Process $target" in terminate, (
        "the forced path must verify the object it is about to kill"
    )
    assert "$target.Kill()" in terminate, (
        "termination must target the verified object, not a re-looked-up pid"
    )
    assert "Stop-Process -Id" not in text, (
        "signalling by pid re-resolves the number after verification"
    )


def test_identity_verification_rejects_a_recycled_pid_object() -> None:
    """Test-ProcessIdentity must compare the held object's creation time."""

    text = COMMON.read_text(encoding="utf-8")
    body = text[text.index("function Test-ProcessIdentity"):]
    body = body[: body.index("\n<#")]

    assert "$Process.StartTime" in body, (
        "the held object's creation time must be compared to the recorded one"
    )
    assert "HasExited" in body, "an exited object must not verify"
    assert re.search(r"\[int\]\$Process\.Id\s+-ne\s+\$ProcessId", body), (
        "the object must be the pid it is claimed to be"
    )


def test_missing_identity_is_refused_rather_than_assumed_absent() -> None:
    """A malformed record must not read as 'nothing to verify'."""

    text = STOP.read_text(encoding="utf-8")
    assert "session record has no process identity" in text, (
        "the legacy-record case must still be reported"
    )
    assert "'session record predates process-identity capture'" in text
    # Presence is tested on the property object, not on a value that could be
    # falsy yet present. That gate now lives in Get-SessionField, which every
    # field read goes through, so it is asserted where it is defined and then
    # that the identity read actually uses it.
    assert re.search(r"\$property\s*=\s*\$Session\.PSObject\.Properties\[\$Name\]", text), (
        "field presence must be tested on the property object"
    )
    assert re.search(r"if \(\$null -eq \$property\) \{ return \$null \}", text)
    assert re.search(
        r"\$sessionIdentity\s*=\s*Get-SessionField\s+-Session\s+\$session\s+-Name\s+'electronIdentity'",
        text,
    ), "identity must be read through the property-aware accessor"
    assert re.search(r"\$identityKnown\s*=\s*\$null\s+-ne\s+\$sessionIdentity", text), (
        "identity presence must be tested on the property, not on a truthy value"
    )
    assert re.search(r"\$identityKnown\s*=\s*\$false", text)


def test_stop_documents_its_native_handle_race_limitations() -> None:
    """The script must not imply kernel-enforced ownership it does not have."""

    text = STOP.read_text(encoding="utf-8")
    # Comments are wrapped, so compare against the de-wrapped prose.
    prose = " ".join(line.lstrip("# ") for line in text.splitlines())
    assert "KILL_ON_JOB_CLOSE" in prose
    assert "not implemented" in prose, (
        "a Job Object is the real fix; claiming it exists would overstate this"
    )
    assert re.search(r"recycled pi?d", prose, re.IGNORECASE), (
        "the pid-reuse window must be stated"
    )
    assert "does NOT prove" in prose


# ---------------------------------------------------------------------------
# CP15 D: the runbook must describe the launch that actually exists
# ---------------------------------------------------------------------------

RUNBOOK = REPO / "docs" / "engineering" / "WP03_WINDOWS_ACCEPTANCE_RUNBOOK.md"
NATIVE_PROCEDURE = REPO / "docs" / "engineering" / "WP03_NATIVE_METADATA_ONLY_PROCEDURE.md"


def test_runbook_documents_the_metadata_only_contract() -> None:
    """A runbook naming the fixture namespace describes a launch that would be refused."""

    text = RUNBOOK.read_text(encoding="utf-8")
    assert "AETHER-Phase2-MetadataOnly-" in text, (
        "the runbook must name the metadata-only campaign namespace"
    )
    assert "AETHER_METADATA_ONLY_LAUNCH" in text
    assert "AETHER_APP_DB" in text

    # It must state that the campaign is NOT a fixture launch, and why.
    assert "fixture storage carries mutation authority" in text.lower()
    for forbidden in (
        "AETHER_ACCEPTANCE_MODE",
        "AETHER_FIXTURE_DB",
        "AETHER_PHASE3_AUTHORIZATION",
    ):
        assert forbidden in text, f"the runbook must list {forbidden} as forbidden"


def test_runbook_exit_codes_match_the_scripts() -> None:
    """Every exit code a script can return must appear in the runbook table."""

    text = RUNBOOK.read_text(encoding="utf-8")
    table = text[text.index("| Code | Meaning |"):]
    # 36 is the newest verdict. It was added to the script and this test was not
    # told, so it went undocumented -- an operator reading the table would have
    # had no way to interpret the code the script had just printed.
    for code in ("22", "23", "24", "25", "26", "30", "33", "34", "35", "36"):
        assert re.search(rf"\|\s*{code}\s*\|", table), (
            f"exit code {code} is not documented in the runbook"
        )

    # And every documented code must be reachable in a script, so the table
    # cannot accumulate codes that nothing returns.
    scripts = "\n".join(p.read_text(encoding="utf-8") for p in TOOLS.glob("*.ps1"))
    # The verdict function assigns $code rather than $exitCode, so that form is
    # included; without it every verdict code would look unreachable.
    for code in (23, 24, 25, 26, 34, 35, 36):
        assert re.search(
            rf"\$?exitCode\s*=\s*{code}\b|\bexit\s+{code}\b|"
            rf"\bCode\s+{code}\b|\$code\s*=\s*{code}\b",
            scripts,
        ), (
            f"exit code {code} is documented but no script returns it"
        )


# ---------------------------------------------------------------------------
# CP16 B: the source contract must follow the authority
# ---------------------------------------------------------------------------

LAUNCH_SPEC_TS = REPO / "apps" / "desktop" / "electron" / "launch-spec.ts"


def test_source_contract_inspects_the_real_resolver() -> None:
    """The checker must read launch-spec.ts, not the file it used to live in.

    CP15 moved the launch flags and the fixture condition into launch-spec.ts.
    The checker kept grepping main.ts, where they no longer appear - so it
    would have failed a correct checkout, or passed one whose resolver was
    broken with the old text still sitting in main.ts.
    """

    common = COMMON.read_text(encoding="utf-8")
    contract = common[common.index("function Assert-SourceContract"):]
    contract = contract[: contract.index("\nfunction ", 1)]

    assert "launch-spec.ts" in contract, "the contract must inspect the real resolver"
    assert "launchSpecText" in contract
    assert "AETHER_METADATA_ONLY_LAUNCH" in contract, (
        "the contract must assert the metadata-only branch still exists"
    )
    # It must require main.ts to DELEGATE, not to contain the flags.
    assert "launch-spec'" in contract and "-notmatch" in contract
    assert "delegating to launch-spec.ts" in contract
    assert "delegating to launch-spec.ts" in contract


def test_source_contract_targets_exist_at_the_asserted_paths() -> None:
    """A checker whose target path is wrong asserts nothing about anything."""

    assert LAUNCH_SPEC_TS.is_file()
    text = LAUNCH_SPEC_TS.read_text(encoding="utf-8")
    # Every literal the checker searches for is really there.
    assert "'-P', '-I', '-B', '-u', '-m'" in text
    assert "AETHER_ACCEPTANCE_MODE === 'fixture'" in text
    assert "AETHER_METADATA_ONLY_LAUNCH" in text
    assert "AETHER-Phase2-MetadataOnly-" in text

    main = (REPO / "apps" / "desktop" / "electron" / "main.ts").read_text(encoding="utf-8")
    assert "from './launch-spec'" in main


def test_prepare_candidate_does_not_require_a_root_lockfile() -> None:
    """The repository root has no package.json, so it cannot have a lockfile."""

    prepare = PREPARE.read_text(encoding="utf-8")

    assert (REPO / "package-lock.json").exists() is False, (
        "this test assumes the repository root has no lockfile; update it if that changed"
    )
    # The root must not be demanded.
    assert not re.search(r"Path\s*=\s*'package-lock\.json'" , prepare), (
        "Prepare-Candidate still requires a root package-lock.json that cannot exist"
    )
    # The real lockfiles must be.
    for real in (
        "apps\\desktop\\package-lock.json",
        "apps\\vscode-extension\\package-lock.json",
        "backend\\uv.lock",
    ):
        assert real in prepare, f"Prepare-Candidate does not validate {real}"


def test_prepare_candidate_lock_targets_all_exist() -> None:
    """Every lockfile path the script hashes must exist in this checkout."""

    for path in (
        REPO / "apps" / "desktop" / "package-lock.json",
        REPO / "apps" / "vscode-extension" / "package-lock.json",
        REPO / "backend" / "uv.lock",
    ):
        assert path.is_file(), f"{path} is referenced by Prepare-Candidate but missing"


# ---------------------------------------------------------------------------
# CP16 A: owner-side Windows evidence is recorded, and scoped
# ---------------------------------------------------------------------------

SYNTAX_EVIDENCE = REPO / "docs" / "engineering" / "WP03_WINDOWS_SYNTAX_EVIDENCE.md"


def test_owner_windows_syntax_evidence_is_recorded_verbatim() -> None:
    """The owner's result must be recorded accurately, not paraphrased away."""

    text = SYNTAX_EVIDENCE.read_text(encoding="utf-8")
    # Both owner-observed passes, verbatim. A transcribed digest with one
    # character changed is worse than a missing one: it looks checkable.
    for value in (
        # CP14
        "4e9cc78a1f709eda3558e6bc0753ce563555c001",
        "2026-12-04T14:35:16.7994343Z",
        "5ED6038A203DA58C4BCC9D28EF8DBDCE29F90C85AE9D3BF3488394550C88226D",
        "D:\\AETHER-WP03-Syntax-9ff46fb2a82443ce8d37b22a2b8143fe\\syntax-report.json",
        # CP15
        "b3dd790c50a73ae052b545aeec9049131cf41779",
        "2026-12-04T15:08:55.1443334Z",
        "E9D61D96B0035E6A658C4A6C3D1452F6F5F735DAA1B928A1AFFBC8778BAEB7FF",
        "D:\\AETHER-WP03-Syntax-92bf815d311c4f80865ce09a8867d67e\\syntax-report.json",
        # CP16
        "a0916da88a75acd5e1f2d9221fe2b55fc2d7cb64",
        "2026-12-04T16:47:45.0429327Z",
        "EF8636676A1A1E0A75C57592B474C2DDFFB2F63D210B762D53DB7F09730A146A",
        "D:\\AETHER-WP03-Syntax-77e226621b1145739d59a57b7b564fb2\\syntax-report.json",
        # CP17, and the dependency preparation that followed it
        "b992c83cbf13afb7320085f8caaad34e704093c4",
        "2026-12-05T02:00:42.7658374Z",
        "2026-12-05T02:00:59.6852572Z",
        "0.13.8",
        # Shared host facts
        "5.1.26100.9818",
    ):
        assert value in text, f"the owner's evidence omits {value}"

    assert "CampaignExecuted: false" in text.replace("`", "")
    assert "Campaign executed" in text

    # Each result is labelled with the checkpoint it belongs to.
    for checkpoint in ("Checkpoint 14", "Checkpoint 15", "Checkpoint 16", "Checkpoint 17"):
        assert checkpoint in text, f"the evidence omits the {checkpoint} result"

    # The CP16 worktree preparation is recorded as preparation only.
    assert "no dependencies were installed" in text
    assert "preparation result only" in text

    # CP17's dependency preparation is recorded too, and scoped as narrowly:
    # it establishes the environment exists, not that anything passed.
    assert "45 packages" in text or "**45**" in text
    assert "Locked dependency preparation" in text or "locked dependency preparation" in text
    assert "Tests executed" in text and "Application launched" in text
    assert "**false**" in text


def test_the_owner_result_is_scoped_to_its_candidate() -> None:
    """A parse result belongs to the bytes parsed, not to the repository."""

    text = SYNTAX_EVIDENCE.read_text(encoding="utf-8")

    # The coverage table must scope each pass to its candidate, and the current
    # candidate must be named as uncovered. A pass for CP15 recorded as covering
    # "the scripts" would be the same overclaim in the other direction.
    assert "NOT PARSED ON\nWINDOWS" in text or "NOT PARSED ON WINDOWS" in text, (
        "the current candidate's syntax status must be stated explicitly"
    )
    assert "`4e9cc78`" in text and "`b3dd790`" in text and "`a0916da`" in text
    assert "`b992c83`" in text
    # CP17 has ten scripts, not nine: a stale nine-script report cannot cover it.
    assert "**10**" in text
    # The unpublished correction must not inherit CP17's parse result.
    assert "`2127842`" in text
    assert "NOT PARSED ON WINDOWS" in text

    # CP15 has now been parsed: the document must not still say it has not.
    assert "CP15 has not been parsed" not in text
    assert "not yet**" not in text

    # And it must not present the result as a campaign result.
    assert "syntax result and nothing more" in text
    assert "does not establish" in text.lower()


def test_no_document_claims_windows_scripts_were_never_parsed() -> None:
    """The blanket 'never parsed anywhere' claim is now false."""

    stale = [
        "have never been parsed by a PowerShell engine",
        "no automated\ngate has ever parsed these files",
    ]
    for path in (REPO / "docs" / "engineering").glob("*.md"):
        text = path.read_text(encoding="utf-8")
        for phrase in stale:
            assert phrase not in text, (
                f"{path.name} still claims the scripts were never parsed anywhere"
            )


def test_syntax_evidence_states_the_sandbox_cannot_produce_a_result() -> None:
    """The distinction must be explicit, not implied."""

    text = SYNTAX_EVIDENCE.read_text(encoding="utf-8")
    assert "Arena sandbox" in text
    assert "no PowerShell" in text
    assert "CPython 3.11.2" in text
    assert "3.12.10" in text


def test_the_campaign_workspace_contract_matches_the_backend() -> None:
    """Three paths designate the workspace; they must designate the same one.

    The backend accepts exactly `<root>/project/synthetic-workspace`. The
    launcher created `<root>/project/workspace`, which no backend check would
    accept - a mismatch that fails only at launch time, on the owner's host,
    where it is most expensive. This compares the PowerShell constant against
    the Python constant so the two cannot drift apart silently.
    """

    from aether.channel.app_storage import (
        METADATA_ONLY_WORKSPACE_NAME,
        METADATA_ONLY_WORKSPACE_RELATIVE,
    )

    common = read(COMMON)
    assert (
        f"$script:CampaignWorkspaceName = '{METADATA_ONLY_WORKSPACE_NAME}'" in common
    ), "the launcher's workspace name must equal the backend's"
    relative = "\\".join(METADATA_ONLY_WORKSPACE_RELATIVE)
    assert (
        f"$script:CampaignWorkspaceRelative = '{relative}'" in common
    ), "the launcher's workspace path must equal the backend's"

    assert "Join-Path $layout.Project $script:CampaignWorkspaceName" in read_code(LAUNCH)
    paths = ps_function_body(common, "Get-VSCodeCampaignPaths")
    assert "Workspace = Join-Path $Layout.Project $script:CampaignWorkspaceName" in paths
    for stage in (VSCODE, VSCODE_PREFLIGHT):
        assert "Get-VSCodeWorkspaceState -Path $paths.Workspace" in read_code(stage)


def test_the_campaign_workspace_is_checked_not_merely_created() -> None:
    """Creating the right directory is not the same as proving it is the right one."""

    launch = read_code(LAUNCH)
    assert "ReparsePoint" in launch and "Resolve-Path -LiteralPath $workspace" in launch
    common = read_code(COMMON)
    workspace = ps_function_body(common, "Get-VSCodeWorkspaceState")
    assert workspace.index("Get-Wp03PathKind $Path") < workspace.index(".EnumerateFileSystemInfos()")
    assert "Get-Wp03PathKind $CampaignRoot" in ps_function_body(common, "Test-CampaignPathBudget")


def test_preparation_and_verification_are_separate_stages() -> None:
    """Prepare-Candidate builds. It does not install backend deps or run tests.

    The runbook used to describe preparation as establishing that "unit tests
    succeed", which preparation never did. This pins the split: a script that
    quietly grew a pytest invocation would make the runbook's stage 1 claim
    true by accident and its stage 3 evidence misleading.
    """

    prepare = read(PREPARE)
    for command in ("pytest", "uv sync", "uv run", "npm test", "npm run test"):
        assert command not in prepare, (
            f"Prepare-Candidate.ps1 must not run {command!r}: it is stage 1, and "
            "stage 3 has its own script and evidence"
        )
    # It does what it claims.
    assert "npm ci" in prepare
    assert "artifact:verify" in prepare

    verify = read(VERIFY)
    assert "uv sync" in verify and "--locked" in verify
    assert "pytest" in verify


def test_verification_never_substitutes_the_pinned_interpreter() -> None:
    """A silent fallback would make every later claim wrong and invisible."""

    text = read(VERIFY)
    # The exact version is a parameter with the pinned default, and the script
    # compares the interpreter's real version against it string-for-string.
    assert "$PythonVersion = '3.12.10'" in text
    assert "reportedVersion -ne $PythonVersion" in text
    # It must stop rather than pick something else.
    assert "substituting" in text and "auto-downloading" in text
    assert "'python', 'find'" in text


def test_verification_uses_a_detached_worktree() -> None:
    """Verification in the owner's tree would test uncommitted edits."""

    text = read(VERIFY)
    assert "'--detach'" in text
    assert "'worktree', 'add'" in text
    assert "worktree is dirty" in text
    # And the package under test must come from that worktree.
    assert "outside the candidate worktree" in text


def test_verification_preserves_rather_than_deletes_its_evidence() -> None:
    """Recursive deletion of the preparation root destroys what it produced."""

    text = read(VERIFY)
    assert "Worktree kept for inspection" in text
    assert "Remove-Item -Recurse" not in text

    runbook = read(RUNBOOK)
    assert "Keep the preparation root" in runbook
    # The old instruction to delete the build-only root is gone.
    assert "Remove-Item -LiteralPath $root -Recurse -Force" not in runbook


def test_the_runbook_separates_the_four_stages() -> None:
    """Four stages, four commands, four kinds of evidence."""

    runbook = read(RUNBOOK)
    for stage in (
        "Source and artifact preparation",
        "Candidate-local locked dependencies",
        "Pinned test verification",
        "Native application acceptance",
    ):
        assert stage in runbook, f"the runbook must name the {stage!r} stage"

    # The corrected claim: preparation does not establish that tests pass.
    # Markup is stripped because the emphasis is formatting, not content.
    plain = runbook.replace("*", "")
    assert "does not install the" in plain
    assert "does not run `pytest`" in plain
    # And the old overstatement must not survive in any form.
    assert "dependency install, typecheck, unit tests and packaging succeed" not in runbook


def test_the_failing_sample_records_its_actual_reason() -> None:
    """A generic "failed at sample N" hides the one thing worth knowing.

    PowerShell binds parameters by value, so the previous
    `& $Condition $detail` could never carry a reason back out of the
    condition: `$detail` was `$null` in the caller no matter what the sample
    set. The condition now writes into a shared hashtable.
    """

    common = read(COMMON)
    function = common[common.index("function Test-Sustained"):]
    function = function[: function.index("\nfunction ", 1)]

    # A shared, reference-typed carrier - not a by-value parameter.
    assert "$state = @{ Detail = $null }" in function
    assert "& $Condition $state" in function
    # Checked against executable lines only: the comment explaining the old
    # bug necessarily quotes the old form, and a test that tripped over its own
    # documentation would push the explanation out of the file.
    executable = "\n".join(
        line for line in function.splitlines() if not line.strip().startswith("#")
    )
    assert "& $Condition $detail" not in executable, (
        "the by-value parameter form cannot propagate the reason"
    )
    # And the first failure still prefers the sample's own detail.
    assert "if ($detail) { $detail }" in function

    # Both sustained windows must write to the carrier rather than to a lost
    # parameter: startup in the launch stage, transport in the pairing stage.
    for path, marker in ((LAUNCH, "$startup.Held"), (PAIRING, "$sustained.Held")):
        text = read(path)
        window = text[text.index("Test-Sustained") :]
        window = window[: window.index(marker)]
        assert "$state.Detail" in window, (
            f"{path.name} does not record why its sampling window failed"
        )
        assert not re.search(r"^\s*\$detail = ", window, re.MULTILINE), (
            f"{path.name} still assigns a by-value parameter"
        )


def test_the_endpoint_probe_validates_the_accept_value() -> None:
    """A 101 alone is a status code, not evidence the WebSocket layer answered."""

    common = read(COMMON)
    probe = common[common.index("function Test-ChannelEndpoint"):]
    probe = probe[: probe.index("\nfunction ", 1)]

    # RFC 6455 §4.2.2 accept derivation.
    assert "258EAFA5-E914-47DA-95CA-C5AB0DC85B11" in probe
    assert "ToBase64String" in probe
    assert "$observed -ne $expected" in probe, "the accept VALUE must be compared"

    # Fragmented headers: read until the header block terminates.
    assert "response headers never terminated" in probe
    assert "chunk" in probe.lower()
    # The probe bound must be explicit rather than unbounded.
    assert "$limit = 8192" in probe


def test_the_endpoint_probe_stays_unauthenticated_transport_evidence() -> None:
    """HTTP 101 must never be reported as authenticated readiness."""

    for text in (read(COMMON), read(PAIRING)):
        lowered = text.lower()
        # The prohibition is stated where it could be violated.
        assert "not authenticated readiness" in lowered or (
            "must not claim" in lowered
        ), "the probe must state that it is not authenticated readiness"

    probe = read(COMMON)
    probe = probe[probe.index("function Test-ChannelEndpoint"):]
    probe = probe[: probe.index("\nfunction ", 1)]
    for forbidden in ("pairingCode", "pairing_key", "sessionKey", "authorized = $true"):
        assert forbidden not in probe, (
            f"the endpoint probe must not fabricate authentication ({forbidden})"
        )

    # The pairing stage records the scope of what it observed, in the evidence
    # itself, so a reader of the record cannot mistake it for authentication.
    pairing = read(PAIRING)
    assert "authenticated  = $false" in pairing


def test_verification_can_adopt_an_existing_isolated_worktree() -> None:
    """The owner prepares the tree by hand; verification must not discard it."""

    text = VERIFY
    body = read(text)
    assert "[switch]$AdoptExisting" in body
    # Adoption is verified, not trusted.
    assert "--git-common-dir" in body, "an adopted tree must be proven to be a worktree"
    assert "is a different checkout" in body
    assert "'--abbrev-ref', 'HEAD'" in body, "an adopted tree must be proven detached"
    assert "not detached at the candidate" in body
    # Without the switch, an existing path is still refused rather than reused.
    assert "pass -AdoptExisting to verify that tree" in body
    # Creation still uses --detach.
    assert "'--detach'" in body


def test_verification_hard_pins_the_interpreter_and_forbids_downloads() -> None:
    """An interpreter that appears mid-procedure is not a pinned interpreter."""

    body = read(VERIFY)
    assert "UV_PYTHON_DOWNLOADS" in body
    assert "$env:UV_PYTHON_DOWNLOADS = 'never'" in body
    assert "--no-python-downloads" in body
    assert "downloads are " in body or "disabled by design" in body

    # Exact version AND architecture, read from the interpreter itself.
    assert "expected AMD64" in body
    assert "64-bit build" in body
    assert "platform.machine()" in body
    assert "calcsize" in body


def test_verification_restores_inherited_environment_values() -> None:
    """A procedure that edits the caller's environment must put it back."""

    body = read(VERIFY)
    # Each variable it sets is captured first and restored in a finally block.
    for variable in ("UV_PYTHON_DOWNLOADS", "UV_PROJECT_ENVIRONMENT", "UV_PYTHON"):
        assert f"$env:{variable}" in body
    assert "$previousDownloads" in body
    assert "Remove-Item Env:\\UV_PYTHON_DOWNLOADS" in body


def test_verification_does_not_assume_pip_in_a_uv_environment() -> None:
    """`uv sync` does not install pip, so `python -m pip freeze` cannot work."""

    body = read(VERIFY)
    assert "'pip', 'freeze'" in body, "provenance must come from uv pip freeze"
    assert "importlib.metadata" in body, "a stdlib fallback must exist"
    assert "'-m', 'pip', 'freeze'" not in body, (
        "a uv-created environment has no pip module to run"
    )


INVENTORY = REPO / "docs" / "engineering" / "WP03_WINDOWS_TEST_INVENTORY.md"


def test_inventory_classifies_real_execution_paths_not_api_names() -> None:
    """The inventory must describe what runs, including OS tools by name.

    An earlier revision claimed the suite spawned no native subprocess other
    than Python children. That was produced by grepping for Windows API names,
    which cannot see `cmd /c mklink` or `icacls.exe`. These assertions pin the
    auditing method as well as the conclusion.
    """

    text = INVENTORY.read_text(encoding="utf-8")

    # The two operations the reviewer found, named as real subprocesses.
    assert "make_junction" in text
    assert "mklink" in text
    assert "icacls" in text
    assert "fs_support.py" in text

    # And the truthful category for them, distinguished from native app effects.
    assert "Real Windows ACL and junction operations on disposable fixtures" in text
    assert "Category 5" in text and "zero" in text.lower()

    # The retraction is recorded rather than silently overwritten.
    assert "subprocess" in text
    assert "1691" in text and "1703" in text


def test_inventory_counts_reconcile_with_the_suite() -> None:
    """The stated totals must be internally consistent, not merely plausible."""

    import re

    text = INVENTORY.read_text(encoding="utf-8")

    suite = re.search(r"\*\*Suite size at the current candidate: (\d+) tests across (\d+) modules\.\*\*", text)
    assert suite, "the inventory no longer states an exact suite size"
    total = int(suite.group(1))

    summed = re.search(r"\*\*(\d+) passed \+ (\d+) skipped = (\d+)\*\*", text)
    assert summed, "the inventory no longer reconciles passed + skipped"
    passed, skipped, reconciled = (int(g) for g in summed.groups())
    assert passed + skipped == reconciled == total, (
        f"{passed} + {skipped} != {reconciled} != {total}"
    )


def test_inventory_keeps_the_optional_gates_stated_as_off() -> None:
    """A green suite must not be readable as authorizing optional effects."""

    text = INVENTORY.read_text(encoding="utf-8")
    assert "AETHER_RUN_MODEL_INTEGRATION" in text
    assert "remain **unset**" in text or "remain unset" in text
    assert "UNAVAILABLE" in text
    assert "trusted runtime pin remains unset" in text


# ---------------------------------------------------------------------------
# 12. The preparation harness must be able to pass
# ---------------------------------------------------------------------------


def test_the_harness_workspace_baseline_is_captured_after_the_fixture() -> None:
    """The baseline was captured before the fixture it was compared against.

    A correct staging run was therefore compared against "absent" and always
    reported a workspace change: the positive path could not pass, and the
    success branch was never actually exercised.
    """

    harness = read_code(INTEGRATION)

    create = harness.index("WriteAllText")
    capture = harness.index("$workspaceBefore = Get-WorkspaceFingerprint")
    stage = harness.index("'Prepare-VSCodeCampaign.ps1'", capture)

    assert create < capture < stage, (
        "the fixture must exist before its baseline is captured, and the baseline "
        "must be captured immediately before staging"
    )
    # The old shape captured $null for an absent workspace. That variable must
    # be gone: the baseline is now always a real fingerprint string.
    assert "$workspaceBefore = $null" not in harness, (
        "a null baseline compares against nothing; capture a fingerprint instead"
    )


def test_the_harness_compares_the_baseline_it_captured() -> None:
    """Both workspace cases are exercised, and the comparison is exact."""

    harness = read_code(INTEGRATION)

    # Present case: fingerprint before and after, compared for equality.
    assert harness.count("Get-WorkspaceFingerprint") >= 2
    assert "$workspaceBefore -eq $workspaceAfter" in harness
    # Absent case, as a real staging run rather than an assumption.
    assert "'3c. Staging with no workspace present'" in harness
    assert "the record says the workspace was absent" in harness
    # Absence and emptiness are different answers.
    assert "'ABSENT'" in harness and "'EMPTY'" in harness
    # Ordinal ordering: Sort-Object is culture-aware even with -CaseSensitive.
    assert "StringComparer]::Ordinal" in harness


def test_fixture_content_is_never_overwritten() -> None:
    """Creating the fixture must refuse an existing file, not replace it."""

    harness = read_code(INTEGRATION)
    assert "was absent before the fixture" in harness
    assert "this test refuses to overwrite existing content" in harness
    # And no fixture directory is created with -Force.
    for line in harness.splitlines():
        if "New-Item -ItemType Directory" in line:
            assert " -Force" not in line, f"fixture creation overwrites: {line.strip()}"


def test_the_staging_helper_binds_the_producer_representation() -> None:
    """Get-CampaignLayout returns PSCustomObject; IDictionary does not convert.

    The parameter was declared as System.Collections.IDictionary, so the call
    failed at parameter binding and no negative case ever ran.
    """

    harness = read_code(INTEGRATION)

    assert "function Invoke-StagingExpecting" in harness
    signature = harness[harness.index("function Invoke-StagingExpecting") :]
    signature = signature[: signature.index("if ($Mutate)")]

    assert "[System.Collections.IDictionary]$Layout" not in signature, (
        "PSCustomObject does not convert to IDictionary, so the call cannot bind"
    )
    assert "[psobject]$Layout" in signature, (
        "the parameter must be typed to what Get-CampaignLayout actually returns"
    )
    # And the producer really does return PSCustomObject.
    common = read_code(COMMON)
    layout = common[common.index("function Get-CampaignLayout") :]
    assert "return [pscustomobject]@{" in layout[: layout.index("\nfunction ", 1)]


def test_every_negative_case_asserts_nothing_was_written() -> None:
    """A refusal that has already staged something is not a refusal."""

    harness = read_code(INTEGRATION)
    helper = harness[harness.index("function Invoke-StagingExpecting") :]
    # read_code removes comments, so slice on the next real statement instead.
    helper = helper[: helper.index("$candidateLayout = New-GenuineRoot")]

    # A before/after state comparison, not an assertion that the paths are free:
    # several cases deliberately place an object at the staged destination and
    # the requirement is that the refusal preserved it, not that it is absent.
    assert "Get-StagingState" in helper
    assert "$stateAfter -ceq $stateBefore" in helper
    assert "the refusal wrote nothing" in helper
    assert "the refused fixture is preserved" in helper
    # The snapshot is taken after the mutation and before staging.
    assert helper.index("& $Mutate $Layout") < helper.index("$stateBefore = Get-StagingState")
    assert helper.index("$stateBefore = Get-StagingState") < helper.index("'Prepare-VSCodeCampaign.ps1'")


def test_the_integration_has_the_artifacts_the_contract_stage_cannot() -> None:
    """Every staging refusal needs the gitignored VSIX to reach its boundary."""

    contract = read_code(CONTRACT_TEST)
    harness = read_code(INTEGRATION)

    # The contract stage cannot execute staging at all.
    assert "& (Join-Path $scriptRoot 'Prepare-VSCodeCampaign.ps1')" not in contract
    # The artifact-dependent refusals live in the harness, each named exactly.
    for reason in (
        "no evidence directory",
        "already been staged",
        "already been launched",
        "a file occupies a path this stage must use as a directory",
        "already holds a staged archive",
        "not permitted",
        "reparse point",
        "different candidate",
        "not the accepted identity",
        "lockfile identities",
    ):
        assert reason in harness, f"the harness does not exercise '{reason}'"


def test_the_missing_evidence_fixture_is_built_not_deleted() -> None:
    """The fixture must have the marker and layout, and no evidence from the start."""

    harness = read_code(INTEGRATION)

    # Built with the campaign marker, without evidence, in one pass.
    assert "AETHER-Phase2-MetadataOnly-noevidence-" in harness
    assert "the no-evidence fixture has the marker and layout but no evidence" in harness
    # No campaign script deletes, and neither does this harness.
    assert "Remove-Item" not in harness, (
        "campaign evidence is never deleted; a fixture is built in the state it tests"
    )


def test_both_launch_records_are_exercised() -> None:
    """Testing only session.json leaves the other branch unexercised."""

    harness = read_code(INTEGRATION)
    assert "foreach ($launchRecord in @('session.json', 'launch-contract.json'))" in harness
    assert "the refused $launchRecord is preserved byte for byte" in harness


def test_the_staging_record_is_validated_not_merely_found() -> None:
    """Existence is not evidence. Every field a consumer reads is checked."""

    harness = read_code(INTEGRATION)

    for field in (
        "$prep.schema",
        "$prep.status",
        "$prep.root",
        "$prep.preparedRecord.inventoryFileSha256",
        "$prep.preparedRecord.inventoryContentSha256",
        "$prep.preparedRecord.entryCount",
        "$prep.preparedRecord.candidateCommit",
        "$prep.preparedRecord.canonicalSha256",
        "$prep.vscode.reviewedSha256",
        "$prep.vscode.hashWasVerified",
        "$prep.workspace.state",
        "$prep.workspace.untouched",
        "$prep.vsix.sha256",
    ):
        assert field in harness, f"the harness does not read {field}"

    # The two identities are compared against each other as well, so one
    # substituted for the other cannot pass.
    assert "$recordedFileHash -ne $recordedContentHash" in harness


def test_positive_staging_must_succeed_before_the_rest_runs() -> None:
    """A later assertion measured against a failed premise proves nothing."""

    harness = read_code(INTEGRATION)
    stage_check = harness.index("Write-Check 'staging exits 0'")
    stop = harness.index("Stop-IfFailed 'positive staging with a permitted workspace'")
    driver = harness.index("Invoke-MetadataOnlyCampaign.ps1') `")

    assert stage_check < stop < driver, (
        "the harness must fail fast before the driver and negative sections"
    )


def test_source_artifacts_are_verified_unchanged() -> None:
    """The harness stages a copy and must not modify what it read."""

    harness = read_code(INTEGRATION)
    before = harness.index("$sourceHashesBefore = [ordered]@{}")
    notrun = harness.index("Write-NotRun")
    assert notrun < before, (
        "the baseline must be captured after the presence gate, or an absent "
        "artifact throws instead of reporting NOT RUN"
    )
    assert "the source artifact '$name' is unchanged" in harness


def test_the_harness_parent_is_outside_the_user_profile() -> None:
    """The OS temp directory is usually inside %USERPROFILE%, which staging refuses."""

    harness = read_code(INTEGRATION)
    assert "the campaign parent is outside the user profile" in harness
    # It must be a precondition, not a failure discovered inside staging.
    assert harness.index("the campaign parent is outside the user profile") < harness.index(
        "'Prepare-Candidate.ps1') `"
    )


def test_the_contract_stage_does_not_discard_unresolved_invocations() -> None:
    """GetCommandName() is $null for dynamic invocation; that is not 'safe'."""

    contract = read_code(CONTRACT_TEST)

    assert "GetCommandName()" in contract
    assert "every driver command invocation has a resolvable name" in contract, (
        "an unresolved command name must be reported, not filtered away"
    )
    # The old shape discarded them.
    assert "ForEach-Object { $_.GetCommandName() } | Where-Object { $_ })" not in contract
    # And the launch check refuses to pass when a name is unresolved.
    driver_check = contract[contract.index("the driver invokes no launch or pairing stage") :]
    assert "$unresolved.Count -eq 0" in driver_check[:400]


# ---------------------------------------------------------------------------
# 13. The contract stage must assert the real refusal contract
# ---------------------------------------------------------------------------


def test_the_modified_entry_assertion_matches_the_real_verification_order() -> None:
    """The canonicalizer retains the FIRST failure, and digest precedes entry.

    The assertion demanded that the refusal name the changed entry. The
    inventory digest comparison runs first and fires, so that message cannot be
    produced: the assertion failed on Windows for being wrong about the
    contract, not for finding a defect.
    """

    contract = read_code(CONTRACT_TEST)

    # The expected message is the digest mismatch, built from both digests.
    assert "$observedDigestMismatch" in contract
    assert "inventory digest mismatch: recorded" in contract
    # And it carries the canonicalizer's prefix. Failure is the whole trimmed
    # line: the canonicalizer writes "VERIFY FAILED: <reason>" to stderr,
    # Invoke-Checked folds stderr in and throws with that text, the catch copies
    # the exception message into $nodeText, and the extraction picks the
    # VERIFY FAILED line. Asserting the bare reason would fail on Windows.
    assert "$verifyFailedPrefix = 'VERIFY FAILED: '" in contract
    assert "$observedDigestMismatch = $verifyFailedPrefix + 'inventory digest mismatch: recorded '" in contract
    # Asserted by exact equality, not by a loose match.
    assert "([string]$mutatedResult.Failure) -eq $observedDigestMismatch" in contract
    # Both sides of the mismatch are pinned, not left free.
    assert "the mutated digest is not the approved digest" in contract
    assert "the refusal reports the archive digest, which is the approved one" in contract
    # And a bare "any failure" assertion is gone.
    assert "-match [regex]::Escape($mutatedPath)" in contract, (
        "the path match must only appear on the entry-specific fixture"
    )


def test_the_digest_cannot_be_substituted_for_the_entry_check() -> None:
    """The self-consistent fixture can never reach the per-entry comparison.

    Its recorded digest is a replay of its own rows, so the digest comparison
    must fail first. Entry-specific coverage therefore needs a record whose
    recorded digest is the ARCHIVE's, which is the only arrangement where the
    digest agrees and the entry loop is reached.
    """

    contract = read_code(CONTRACT_TEST)

    # A fixture whose recorded digest is the approved one while its rows differ.
    assert "entry.inventory.json" in contract
    assert "$entryExpected = $verifyFailedPrefix + 'entry content changed: ' + $mutatedPath" in contract
    assert "inventorySha256 = $approvedInventory" in contract
    # It is gated on the archive, and reports rather than silently skipping.
    assert "the per-entry refusal did not run: no archive to agree with" in contract
    # The entry refusal must not be a digest or count refusal in disguise.
    assert "([string]$entryResult.Failure) -notmatch 'digest mismatch'" in contract
    assert "([string]$entryResult.Failure) -notmatch 'count mismatch'" in contract


def test_a_skipped_boundary_is_reported_not_absorbed() -> None:
    """A skip must not leave the verdict reading as complete acceptance."""

    contract = read_code(CONTRACT_TEST)

    assert "$script:skips = @()" in contract
    assert "$script:skips += $perEntrySkip" in contract
    assert "skipped $($script:skips.Count) (NOT exercised)" in contract


def test_the_recognition_rule_accepts_only_the_reviewed_form() -> None:
    """B: the recogniser is structural, exact, and never evaluates."""
    contract = read_code(CONTRACT_TEST)

    assert "function Test-ApprovedScriptInvocation" in contract
    # The name is an expandable-string node. A double-quoted string that expands
    # is ExpandableStringExpressionAst; one that does not is a different node and
    # is refused by the type test rather than by inspecting text.
    assert "ExpandableStringExpressionAst" in contract
    assert "StringConstantExpressionAst" not in contract.split("function Test-ApprovedScriptInvocation")[1][:2500]
    assert "StringConstantType]::DoubleQuoted" in contract
    # The operator is the parser's own record of & or ., not a re-read of text.
    assert "$CommandAst.InvocationOperator" in contract
    assert "TokenKind]::Ampersand" in contract and "TokenKind]::Dot" in contract
    # Nested expressions are documented as always a variable or a subexpression,
    # so exactly one variable is required and a subexpression fails the type test.
    assert "$nameAst.NestedExpressions" in contract
    assert "VariableExpressionAst" in contract
    assert "$nested.Count -ne 1" in contract
    # The operator is not a command element: an argument-free dot-source has one
    # element, the command name. A minimum of two refused the driver's own
    # dot-source and the argument-free positive case.
    assert "$elements.Count -lt 1" in contract
    assert "$elements.Count -lt 2" not in contract
    # Exactly $PSScriptRoot, by name and by extent.
    assert "$variable.VariablePath.UserPath -cne 'PSScriptRoot'" in contract
    assert "$variable.Extent.Text -cne '$PSScriptRoot'" in contract
    # Each approved target is bound to one operator, in an explicit reviewed set.
    assert "$script:ApprovedScriptInvocations" in contract
    for suffix in ("Wp03AcceptanceCommon.ps1", "New-CampaignRoot.ps1", "Prepare-Candidate.ps1"):
        assert f"'{suffix}'" in contract
    # The whole remainder must be a separator plus an approved leaf, and the
    # operator must then be the one bound to that leaf.
    assert "$remainder -ceq ($separator + $suffix)" in contract
    assert "return ($operator -eq $script:ApprovedScriptInvocations[$suffix])" in contract
    # The launch, pairing and shutdown stages are not approved leaves.
    for staged in ("Start-IsolatedSession.ps1", "Test-IsolatedPairing.ps1", "Stop-IsolatedSession.ps1"):
        approved_row = f"'{staged}'"
        assert approved_row not in contract.split("$script:ApprovedScriptInvocations")[1][:400]
    # Never evaluated.
    assert "Invoke-Expression" not in contract
    assert "& $nameAst" not in contract


def test_the_recognition_self_test_covers_both_directions() -> None:
    """A rule that accepts everything and a rule that refuses everything both pass."""

    contract = read_code(CONTRACT_TEST)

    assert "$recognitionCases = @(" in contract
    assert "$recognitionPositives -eq 4" in contract
    assert "$recognitionNegatives -eq 21" in contract
    # The refusals include every launch, pairing and shutdown stage.
    for stage in ("Start-IsolatedSession.ps1", "Test-IsolatedPairing.ps1", "Stop-IsolatedSession.ps1"):
        assert f"'& \"$PSScriptRoot\\{stage}\"" in contract
    # And the shapes that look approved but are not.
    for shape in ("$env:TEMP", "$PSHOME", "$script:PSScriptRoot", "$Name", "${PSScriptRoot}"):
        assert shape in contract, f"the rule is not tested against {shape}"


def test_unresolved_invocations_still_fail_closed() -> None:
    """The narrow exemption must not become a general one."""

    contract = read_code(CONTRACT_TEST)

    # Anything not recognised is still accumulated as a violation.
    assert "$unresolved += $commandAst.Extent.Text.Trim()" in contract
    assert "every driver command invocation has a resolvable name" in contract
    assert "$unresolved.Count -eq 0" in contract
    # The approved set is checked, and the count is pinned.
    assert "the driver invokes only approved sibling stages" in contract
    assert "$invokedScripts.Count -eq 3" in contract
    # Launch stages are still refused on both paths: literal and structural.
    assert "Start-IsolatedSession|Test-IsolatedPairing|Stop-IsolatedSession" in contract


def test_an_argument_free_invocation_has_one_command_element() -> None:
    """B: the operator is not an element, so one element is a complete name.

    ``. "$PSScriptRoot\\Wp03AcceptanceCommon.ps1"`` is the driver's own
    dot-source and carries no arguments. ``CommandElements`` holds the command
    name only; the operator lives in ``InvocationOperator``. A minimum of two
    therefore refused a correct invocation, and refused the argument-free
    forward-slash positive case for the same reason.

    The minimum cannot be relaxed into "zero is fine" either: a command with no
    elements has no name to recognise, so the floor stays at one.
    """

    contract = read_code(CONTRACT_TEST)

    assert "$elements.Count -lt 1" in contract
    assert "$elements.Count -lt 2" not in contract
    # A floor of one still indexes element zero, which the rule depends on.
    assert "$nameAst = $elements[0]" in contract
    # Both positive cases that carry no arguments are present and expected to
    # be accepted, so the floor is exercised in the direction that was broken.
    assert r"""@{ Text = '. "$PSScriptRoot\Wp03AcceptanceCommon.ps1"';""" in contract
    assert r"""@{ Text = '& "$PSScriptRoot/Prepare-Candidate.ps1"';""" in contract


def test_each_approved_target_is_bound_to_one_operator() -> None:
    """C: the two operators are not interchangeable spellings.

    Dot-sourcing runs a script in the caller's scope, which is what makes the
    helper's functions available to the driver; the call operator runs a stage
    in its own scope. Swapping them would change what the driver means, so the
    binding is exact per target rather than "either operator for any approved
    leaf".
    """

    contract = read_code(CONTRACT_TEST)

    assert "$script:ApprovedScriptInvocations = [ordered]@{" in contract
    # The mapping, stated as the three exact bindings.
    assert "'Wp03AcceptanceCommon.ps1' = [System.Management.Automation.Language.TokenKind]::Dot" in contract
    assert "'New-CampaignRoot.ps1'     = [System.Management.Automation.Language.TokenKind]::Ampersand" in contract
    assert "'Prepare-Candidate.ps1'    = [System.Management.Automation.Language.TokenKind]::Ampersand" in contract
    # The matched target's binding decides, and the comparison is on the enum.
    assert "return ($operator -eq $script:ApprovedScriptInvocations[$suffix])" in contract
    # Negative parsed-AST cases cover the swaps, in both directions.
    assert r"""@{ Text = '& "$PSScriptRoot\Wp03AcceptanceCommon.ps1"';                          Expect = $false }""" in contract
    assert r"""@{ Text = '. "$PSScriptRoot\New-CampaignRoot.ps1"';                              Expect = $false }""" in contract
    assert r"""@{ Text = '. "$PSScriptRoot\Prepare-Candidate.ps1"';                              Expect = $false }""" in contract


def test_the_expected_failure_carries_the_canonicalizer_prefix() -> None:
    """A: Failure is the whole VERIFY FAILED line, not the bare reason.

    Traced end to end: the canonicalizer writes ``VERIFY FAILED: <reason>`` to
    stderr; ``Invoke-Checked`` folds native stderr into its output and throws
    with that text; the catch in ``Test-ArtifactIdentity`` assigns the exception
    message to ``$nodeText``; the extraction selects the line matching
    ``VERIFY FAILED`` and trims it. ``Failure`` is therefore the prefixed line,
    and both expected strings must include the prefix or they can never match.
    """

    contract = read_code(CONTRACT_TEST)

    assert "$verifyFailedPrefix = 'VERIFY FAILED: '" in contract
    assert "$observedDigestMismatch = $verifyFailedPrefix + 'inventory digest mismatch: recorded '" in contract
    assert "$entryExpected = $verifyFailedPrefix + 'entry content changed: ' + $mutatedPath" in contract
    # Exact equality survives, and so do both digest identities.
    assert "([string]$mutatedResult.Failure) -eq $observedDigestMismatch" in contract
    assert "([string]$entryResult.Failure) -eq $entryExpected" in contract
    assert "$mutatedDigest" in contract and "$approvedInventory" in contract
    # The prefix is used to build the expectation, not stripped from the actual.
    assert "$verifyFailedPrefix + 'inventory digest mismatch" in contract


# ---------------------------------------------------------------------------
# Native process observation in the diagnostic wrapper
# ---------------------------------------------------------------------------


def test_the_wrapper_bounds_its_own_execution() -> None:
    """A helper timeout does not bound the wrapper.

    `Start-Process -Wait` returns when the launched process exits -- and a helper
    stuck in pipe teardown, or a descendant holding a pipe handle, can keep that
    from happening. Without its own deadline the wrapper has no bound at all.
    """

    text = read(WRAPPER)
    # Comments are stripped: the explanation of WHY -Wait is unbounded necessarily
    # contains "-Wait", and a prose match is not a call.
    assert "-Wait" not in read_code(WRAPPER), (
        "an unbounded -Wait has no deadline of its own"
    )
    # The bound is now enforced by a polling loop rather than one blocking wait,
    # because a blocking wait cannot observe during execution. What must survive
    # is that a bound EXISTS and that it is checked.
    assert re.search(r"\$wrapperBoundSeconds\s*=\s*\[int\]\(", text), (
        "the wrapper bound must be derived from the configured timeouts"
    )
    assert "executionDeadline = $executionStarted.AddSeconds($wrapperBoundSeconds)" in text, (
        "the polling loop must be bounded by the same deadline"
    )
    assert "while ((Get-Date) -lt $executionDeadline)" in text
    # The bound must be checked, not computed and ignored.
    assert re.search(r"if\s*\(\s*-not\s*\$helperReturned\s*\)", text)


def test_the_wrapper_records_a_pre_launch_baseline() -> None:
    """A process already running must not be attributed to this run."""

    text = read(WRAPPER)
    baseline = text.index("$baselineIdentities")
    launch = text.index("Start-Process -FilePath $PythonExe")
    assert baseline < launch, "the baseline must be taken before anything is launched"
    assert "Get-ObservationSnapshot" in text
    # Keyed by pid, VALUED with creation ticks, so a reused pid is not excluded.
    assert "$baselineIdentities[[int]$row.ProcessId] = [pscustomobject]@{" in text
    assert "creationTicks   = $created" in text
    # A baseline that cannot be taken is a prerequisite failure, not an empty
    # baseline that would excuse every process.
    assert "the pre-launch process baseline could not be taken" in text


def test_the_wrapper_distinguishes_helper_from_descendant() -> None:
    """The helper's identity is captured; descendants are never assumed."""

    text = read(WRAPPER)
    # The helper's identity is captured at launch and preserved as evidence.
    assert re.search(r"\$helperIdentity\s*=\s*Get-ProcessIdentity\s+-ProcessId", text)
    assert "helper-identity" in text
    # A descendant is identified by LINEAGE, not by name and not by a campaign
    # root substring -- which the backend's argv does not contain.
    assert "Get-ProcessAncestry" in text
    assert "fromHelper" in text
    assert "matchesModule" in text
    assert "-like ('*' + $layout.Root" not in text, (
        "the campaign root must not be a necessary condition for identification"
    )
    assert "python.exe" not in read_code(WRAPPER).lower(), (
        "descendants must not be recognised by image name"
    )


def test_the_wrapper_never_terminates_an_unverified_descendant() -> None:
    """Observation is not authority.

    A process that merely shares a name or a path must not be signalled, and
    re-measuring one immediately before signalling would only prove it is itself.
    """

    text = read_code(WRAPPER)
    # No termination of anything in the observation section. The only process
    # this wrapper may stop is the helper it started, and it does not.
    assert "Stop-Process" not in text
    assert ".Kill(" not in text
    assert ".CloseMainWindow(" not in text
    # Uncertainty is reported as such, not resolved by killing.
    assert "descendant-unverified" in read(WRAPPER)
    assert "nothing was terminated" in read(WRAPPER)


def test_unverified_descendant_cleanup_outranks_a_clean_frame() -> None:
    """A successful hello says nothing about whether a process survived."""

    text = read(WRAPPER)
    # The verdict fires when EITHER the helper or a descendant is unverified --
    # the helper is checked against its launch identity, not assumed gone because
    # a wait returned.
    tail = text[text.index("if (-not $descendantAbsent -or -not $helperAbsent)"):]
    assert "exit 18" in tail, "unverified cleanup must not exit 0"
    assert "cleanup unverified" in tail.lower()
    # And it advises preservation rather than reuse.
    assert "Do not reuse this campaign root" in tail


def test_the_wrapper_establishes_absence_over_a_sustained_window() -> None:
    """One sample is not absence: a process may simply be exiting."""

    text = read(WRAPPER)
    assert "Test-Sustained" in text
    assert re.search(r"\$absenceWindowSeconds\s*=\s*\d+", text)
    # Sustained, not a single poll.
    assert "-DurationSeconds $absenceWindowSeconds" in text


def test_the_native_procedure_states_the_launcher_limit() -> None:
    doc = DOC.read_text(encoding="utf-8")
    assert "launcher" in doc.lower()
    # The three claims that must never be made.
    assert "No kernel containment is claimed" in doc
    assert "does not, by itself, establish that the backend is\ngone" in doc or (
        "does not, by itself, establish that the backend is gone" in doc.replace("\n", " ")
    )


def test_the_wrapper_verifies_the_helper_is_absent() -> None:
    """Returning from a wait is not the same as the process being gone."""

    text = read(WRAPPER)
    assert "Test-ProcessIdentity -Identity $helperIdentity" in text, (
        "the helper must be checked against the identity captured at launch"
    )
    assert "$helperAbsent" in text
    # And its absence gates the verdict alongside the descendants.
    gate = text[text.index("if (-not $descendantAbsent -or -not $helperAbsent)"):]
    assert "exit 18" in gate


# ---------------------------------------------------------------------------
# Descendant observation semantics
# ---------------------------------------------------------------------------

OBSERVATION_TEST = TOOLS / "Test-DescendantObservation.ps1"


def test_a_native_observation_regression_exists() -> None:
    """The observation predicate must be executable, not only inspectable.

    A structural check cannot tell that a PSCustomObject is truthy, or that a
    campaign-root substring never appears in the backend's argv. Those were the
    defects; only running the PowerShell finds them.
    """

    assert OBSERVATION_TEST.is_file(), "the native observation regression is missing"
    text = read(OBSERVATION_TEST)
    # It exercises the REAL functions, extracted from the wrapper.
    for name in ("Get-ObservationSnapshot", "Get-ProcessAncestry",
                 "Get-ObservedLineage", "Get-DescendantObservation"):
        assert f"'{name}'" in text, f"the regression must call {name}"
    # It drives deterministic synthetic tables as well as a live topology.
    assert "New-Snapshot" in text and "New-Row" in text
    # Nothing is terminated by name, and nothing is killed at all.
    code = read_code(OBSERVATION_TEST)
    assert "Stop-Process" not in code
    assert ".Kill(" not in code, "the regression must require no Kill calls"


def test_the_observation_never_uses_the_campaign_root_as_a_filter() -> None:
    """The backend's argv does not contain the campaign root.

    `python.exe -P -I -B -u -m aether.channel.service` -- the database arrives
    through the environment. Filtering on a root substring could not match the
    process the filter existed for.
    """

    observation = ps_function_body(read(WRAPPER), "Get-DescendantObservation")
    # The check is for the OPERATOR, not the word: prose legitimately says
    # "would be like".
    assert "-like" not in observation
    assert "Root" not in observation
    # Lineage is the primary signal.
    assert "Get-ProcessAncestry" in observation
    assert "fromHelper" in observation
    # And the runtime/module signals are present as corroboration.
    assert "matchesRuntime" in observation
    assert "matchesModule" in observation


def test_the_backend_arguments_are_unchanged_for_the_diagnostic() -> None:
    """The production launch contract must not gain a database path to fit a filter."""

    helper = (REPO / "tools" / "backend_startup_diagnostic.py").read_text(encoding="utf-8")
    assert 'BACKEND_ARGUMENTS = ("-P", "-I", "-B", "-u", "-m", "aether.channel.service")' in helper
    # The database is passed through the environment, not argv.
    assert "AETHER_APP_DB" in helper
    assert "aether.channel.service" in helper


def test_the_sustained_result_is_interpreted_through_held() -> None:
    """A PSCustomObject is truthy whatever it contains."""

    text = read(WRAPPER)
    assert re.search(r"\$sustained\s*=\s*Test-Sustained", text), (
        "the wrapper must capture the sustained result"
    )
    at = text.index("$descendantAbsent = (")
    verdict = text[at:text.index("$lineageResolved)", at) + 1]
    assert "$sustained.Held" in verdict, (
        "the verdict must be derived from the Held property, not the object"
    )
    assert "$descendantState -eq 'ConfirmedAbsent'" in verdict
    # Sample counts and failure detail are preserved.
    assert "$sustained.Samples" in text
    assert "$sustained.Failures" in text
    assert "FirstFailure" in text
    # The bare-object form must not appear.
    assert not re.search(r"if\s*\(\s*\$sustained\s*\)", text)


def test_unavailable_observation_is_never_absence() -> None:
    observation = ps_function_body(read(WRAPPER), "Get-DescendantObservation")

    # The five states exist.
    for state in ("ConfirmedAbsent", "ContinuedPresence", "IdentityMismatch",
                  "Unavailable", "Incomplete"):
        assert state in observation, f"the {state} state must be representable"

    # An unavailable snapshot returns Unavailable, before any absence claim.
    at = observation.index("if (-not $Snapshot.Available) {")
    close = observation.index("return [pscustomobject]@{", at)
    branch = observation[at:observation.index("}", observation.index("}", close) + 1) + 1]
    assert "Unavailable" in branch
    assert "ConfirmedAbsent" not in branch

    # And the caller requires ConfirmedAbsent, not merely "not present".
    assert "descendantState -eq 'ConfirmedAbsent'" in read(WRAPPER)


def test_a_failed_identity_comparison_is_not_absence() -> None:
    """catch { $stillMatches = $false } then derived absence was the defect."""

    text = read(WRAPPER)
    start = text.index("$helperState = 'Unavailable'")
    helper_block = text[start:text.index("$helperAbsent = ($helperState", start) + 80]

    # The catch produces Unavailable, not a mismatch and not an absence. Scope the
    # slice to the catch's own braces: the assertion after it legitimately mentions
    # 'ConfirmedAbsent'.
    catch_start = helper_block.index("catch {")
    depth = 0
    catch_end = catch_start
    for i in range(catch_start, len(helper_block)):
        if helper_block[i] == "{":
            depth += 1
        elif helper_block[i] == "}":
            depth -= 1
            if depth == 0:
                catch_end = i + 1
                break
    catch_block = helper_block[catch_start:catch_end]
    assert "Unavailable" in catch_block
    assert "ConfirmedAbsent" not in catch_block
    assert "IdentityMismatch" not in catch_block

    assert "$helperAbsent = ($helperState -eq 'ConfirmedAbsent')" in helper_block
    for state in ("ConfirmedAbsent", "ContinuedPresence", "IdentityMismatch", "Unavailable"):
        assert state in helper_block, f"{state} must be reachable for the helper"


def test_the_baseline_is_creation_bound_not_pid_only() -> None:
    text = read(WRAPPER)
    baseline = text[text.index("$baselineIdentities = @{}"):]
    baseline = baseline[:baseline.index("Write-Observed (\"pre-launch")]
    assert "creationTicks" in baseline, "a pid-only baseline cannot detect pid reuse"
    assert "CreationDate" in baseline


# ---------------------------------------------------------------------------
# Observation during execution
# ---------------------------------------------------------------------------

def test_the_wrapper_observes_during_execution_not_after_it() -> None:
    """One blocking wait cannot see an intermediate launcher that has exited.

    `WaitForExit(milliseconds)` returns only after the helper is gone. On a
    Windows virtual environment `python.exe` is frequently a launcher that starts
    the real interpreter as its child, so by then the table no longer connects
    the backend to the helper. Observing during execution is the only way to keep
    the relationship.
    """

    text = read(WRAPPER)
    code = read_code(WRAPPER)

    # The single blocking wait is gone; a bounded polling loop replaces it.
    assert "WaitForExit($wrapperBoundSeconds" not in code, (
        "a single blocking wait cannot observe during execution"
    )
    assert "while ((Get-Date) -lt $executionDeadline)" in code
    # The loop samples the table while the helper is still running.
    loop_start = code.index("while ((Get-Date) -lt $executionDeadline)")
    loop = code[loop_start:code.index("if (-not $helperReturned)", loop_start)]
    assert "Get-ObservationSnapshot" in loop
    assert "Get-ObservedLineage" in loop
    # The overall bound is preserved.
    assert "wrapperBoundSeconds" in code
    assert "executionDeadline = $executionStarted.AddSeconds($wrapperBoundSeconds)" in code


def test_the_execution_bound_is_preserved_and_expiry_is_still_a_failure() -> None:
    body = read_code(WRAPPER)
    at = body.index("$executionDeadline = $executionStarted.AddSeconds($wrapperBoundSeconds)")
    tail = body[at:]
    # An expired bound still reports a failure to return, and still does not kill.
    assert "if (-not $helperReturned)" in tail
    assert "wrapper-timeout" in tail
    assert "the diagnostic wrapper did not return within" in tail
    for forbidden in ("Stop-Process", ".Kill(", ".CloseMainWindow("):
        assert forbidden not in body, f"the wrapper must never signal: {forbidden}"


def test_lineage_is_retained_when_an_intermediate_process_exits() -> None:
    """A grandchild outliving its launcher must stay attributable.

    The retained record is about EACH process, not about who started it. The
    earlier implementation compared the current child's creation ticks against the
    recorded PARENT's creation ticks -- two different processes, whose creation
    times differ -- so the retained path could essentially never match. It passed
    review because it looked like an identity check.
    """

    body = ps_function_body(read(WRAPPER), "Get-DescendantObservation")
    # The signature accepts a retained lineage.
    assert "[hashtable]$ObservedLineage" in body

    at = body.index("Lineage, retained")
    retained = body[at:body.index("if ($inBaseline)", at)]

    # (a) A retained process is compared against ITS OWN record.
    assert "$ObservedLineage.ContainsKey($rowId)" in retained
    assert "[long]$rowTicks -eq [long]$recordedSelfTicks" in retained, (
        "a retained descendant must be compared against its own recorded identity"
    )
    # The reason is recorded, so attribution cannot be satisfied by the fallback.
    assert "$entry.reason = 'retained-self'" in retained

    # (b) A NEW child of a retained parent validates the PARENT's live identity.
    assert "$ObservedLineage.ContainsKey($parentId)" in retained
    assert "[long]$liveParentTicks -eq [long]$recordedParentTicks" in retained, (
        "a new child must be attributed only after the parent's live identity is validated"
    )
    assert "$entry.reason = 'retained-parent'" in retained

    # The old, wrong comparison must be gone.
    assert "[long]$rowTicks -eq [long]$parentTicks" not in body, (
        "comparing the child's ticks against the parent's is comparing two processes"
    )

    # The lineage helper merges rather than replacing, and records nothing it
    # cannot later identify.
    lineage = ps_function_body(read(WRAPPER), "Get-ObservedLineage")
    assert "$Known[$rowId] = $ticks" in lineage
    assert ".Remove(" not in lineage
    # Its fixed-point step validates the parent against the same snapshot.
    assert "[long]$ticksOf[$parentId] -eq [long]$Known[$parentId]" in lineage
    assert "[long]$ticks -eq [long]$Known[$parentId]" not in lineage, (
        "the child's ticks are not the parent's ticks"
    )


def test_a_reused_pid_does_not_match_the_old_recorded_child() -> None:
    """Same pid, different creation time: not the process that was recorded."""

    body = ps_function_body(read(WRAPPER), "Get-DescendantObservation")
    at = body.index("Lineage, retained")
    retained = body[at:body.index("if ($inBaseline)", at)]
    # The retained-self branch falls THROUGH on a mismatch rather than continuing.
    selfBranch = retained[:retained.index("Lineage, retained") if False else retained.index("(b)")]
    assert "the pid has been reused" in selfBranch
    # It does not `continue`, so the row is still classified by the later checks.
    assert selfBranch.count("continue") == 1, (
        "only the matching case may continue; a reused pid must fall through"
    )


def test_incomplete_lineage_never_becomes_absence() -> None:
    """A descendant whose ancestry cannot be traced is uncertainty, not absence."""

    body = ps_function_body(read(WRAPPER), "Get-DescendantObservation")
    # States that are not absence outrank the absence return.
    absent = body.rindex("State      = 'ConfirmedAbsent'")
    for state in ("ContinuedPresence", "IdentityMismatch", "Incomplete", "Unavailable"):
        assert body.rindex(f"State      = '{state}'") < absent, (
            f"{state} must be decided before absence"
        )


def test_an_ambiguous_backend_candidate_is_not_an_assertion() -> None:
    """Runtime path plus module arguments are shared with another campaign."""

    body = ps_function_body(read(WRAPPER), "Get-DescendantObservation")
    ambiguous_branch = body[body.index("if ($ambiguous.Count -gt 0)"):]
    ambiguous_branch = ambiguous_branch[:ambiguous_branch.index("}\n    }")]
    assert "NOT attributable" in ambiguous_branch
    # It is reported as presence, which is the conservative direction: it refuses
    # to call the run clean, while never asserting it is ours.
    assert "ContinuedPresence" in ambiguous_branch


def test_no_signal_authority_is_derived_from_observation() -> None:
    """Observation is evidence. Authority only comes from a prior validated record."""

    body = ps_function_body(read(WRAPPER), "Get-DescendantObservation")
    for forbidden in ("Stop-Process", ".Kill(", ".CloseMainWindow("):
        assert forbidden not in body, f"the predicate must not signal: {forbidden}"

    # The post-run verdict branch records and refuses; it does not terminate.
    text = read(WRAPPER)
    at = text.index("descendant cleanup is UNVERIFIED")
    branch = text[at:]
    end = branch.index("\n}\n", branch.index("Write-Evidence"))
    for forbidden in ("Stop-Process", ".Kill(", ".CloseMainWindow("):
        assert forbidden not in branch[:end]


def test_unrelated_command_lines_are_not_written_to_evidence() -> None:
    """A candidate list goes to evidence; another process's argv does not belong."""

    body = ps_function_body(read(WRAPPER), "Get-DescendantObservation")
    entry = body[body.index("$entry = [pscustomobject]@{"):]
    entry = entry[:entry.index("}")]
    assert "commandLine" not in entry, (
        "the recorded entry must not carry a command line"
    )
    # The command line is used locally for matching only, and the source says so.
    assert "$commandLine is used HERE and nowhere else" in body


# ---------------------------------------------------------------------------
# The native fixture must match the predicate's input contract
# ---------------------------------------------------------------------------

def test_the_fixture_uses_a_real_creation_bound_baseline() -> None:
    """A baseline of `$true` values cannot exercise the branch it claims to.

    `Get-DescendantObservation` reads `$recorded.creationTicks`. A fixture that
    puts a boolean in the hashtable never reaches that read.
    """

    text = read(OBSERVATION_TEST)
    boolean_baselines = re.findall(
        r"\$\w*[Bb]aseline\s*=\s*@\{[^}]*=\s*\$true", text)
    assert not boolean_baselines, f"a boolean baseline cannot be read: {boolean_baselines}"
    # The fixture names the field the predicate actually reads.
    assert "creationTicks = $T1" in text
    # And it builds the live baseline from the real table.
    assert "creationTicks  = $createdTicks" in text


def test_the_fixtures_cover_the_cases_that_have_different_answers() -> None:
    """Each case is separate because each has a different correct answer."""

    text = read(OBSERVATION_TEST)
    for case in (
        "a retained child outlives its parent and stays attributable",
        "a reused child pid is not attributed from the old record",
        "a new child of a live retained parent is attributable",
        "a reused parent pid does not produce a proven lineage",
        "an absent parent does not produce an invented lineage",
        "missing creation metadata is not reported as absence",
        "a fully-baselined unrelated table reports confirmed absence",
        "a reused baseline pid prevents confirmed absence",
        "an unavailable enumeration is refused, not read as absence",
        "the owned topology is absent from the pre-launch baseline view",
    ):
        assert case in text, f"missing fixture: {case}"


def test_the_fixtures_use_different_timestamps_for_parent_and_child() -> None:
    """The defect being pinned is a comparison between two processes.

    An implementation that compares a child's creation ticks against its parent's
    can only be caught by a fixture where those differ -- which is exactly why the
    values are distinct constants rather than whatever a live pair happens to have.
    """

    text = read(OBSERVATION_TEST)
    assert "$T1 = 638000000000000000" in text
    assert "$T2 = 638000000000000001" in text
    assert "$T3 = 638000000000000002" in text
    # Different timestamps are actually used across a parent/child pair.
    assert "New-Row -Id 500 -Parent 400 -CreationTicks $T2" in text
    assert "New-Row -Id 400 -Parent 1 -CreationTicks $T1" in text


def test_lineage_attribution_asserts_the_reason_not_merely_a_pid() -> None:
    """The runtime/module fallback also yields a candidate. The reason separates them."""

    text = read(OBSERVATION_TEST)
    # Reasons are asserted explicitly.
    assert "'retained-self'" in text
    assert "'retained-parent'" in text
    # And the fallback is proven NOT to satisfy a lineage assertion.
    assert "the runtime/module fallback yields no lineage reason" in text
    assert "$fallbackReasons -contains 'live-ancestry'" in text

    # A pid appearing is never sufficient on its own.
    for at_least_one_pid_only in re.findall(r"Write-Check\s+'([^']+)'\s*\(\(\$\w+ -contains", text):
        raise AssertionError(
            f"'{at_least_one_pid_only}' asserts only that a pid is present; "
            "assert the reason"
        )


def test_the_live_topology_is_verified_and_naturally_exiting() -> None:
    """No Kill calls: the fixtures must end on their own."""

    text = read(OBSERVATION_TEST)
    code = read_code(OBSERVATION_TEST)

    # The intermediate starts the grandchild and returns without waiting for it.
    # The topology is held open by a handshake, not by a sleep.
    assert "release.marker" in text
    assert "the release marker was published" in text
    assert "the intermediate exited on its own after release" in text
    # The intermediate waits for the release marker, with its own deadline.
    assert "if (Test-Path -LiteralPath $releaseLiteral) { break }" in text
    # Its pid must match the process object returned at launch.
    assert "the reported intermediate pid is the launched process object" in text
    assert "[int]$intermediate.Id" in code
    # The relationship is verified from the process table while it is held.
    assert "the grandchild reports the intermediate as its parent" in text
    assert "[int]$gcRow.ParentProcessId -eq [int]$imRow.ProcessId" in text
    # Both original identities are preserved before release.
    assert "$gcIdentity = Get-ProcessIdentity -ProcessId $grandchildPid" in code
    assert "$imIdentity = Get-ProcessIdentity -ProcessId $intermediatePid" in code
    # Post-release survival is decided by the captured record, not by the pid.
    assert "Test-ProcessIdentity -Identity $gcIdentity -ProcessId $grandchildPid" in code
    # A path with spaces survives: every interpolated path is single-quoted.
    assert "function Format-Quoted" in text
    assert "$gcPidLiteral = Format-Quoted $grandchildPidFile" in text
    # The evidence path is uniquely created.
    assert "[guid]::NewGuid().ToString('N')" in text


def test_native_cleanup_requires_natural_exit_and_never_kills() -> None:
    """A cleanup that kills its own fixtures cannot be reviewed, and a discarded
    wait result cannot be trusted."""

    text = read(OBSERVATION_TEST)
    code = read_code(OBSERVATION_TEST)

    # No kill path of any kind.
    for forbidden in (".Kill(", "Stop-Process", ".CloseMainWindow("):
        assert forbidden not in code, f"the regression must not signal: {forbidden}"

    # Wait results are captured, never discarded.
    assert "[void]$process.WaitForExit" not in code
    assert "$imExited = $intermediate.WaitForExit(30000)" in code
    assert "it was NOT killed" in text

    # An exit that was not observed fails the regression.
    assert "the intermediate exited on its own after release" in text
    assert "the grandchild exited on its own within its bound" in text
    assert "no owned process remains running" in text

    # A surviving process is reported, and evidence is never destroyed.
    assert "left running deliberately: killing it would destroy the evidence" in text
    # Evidence is preserved unconditionally now: not "only on failure".
    assert "evidence directory NOT removed: the run failed" not in text
    assert "EVIDENCE PRESERVED: " in text
    assert "Remove-Item -LiteralPath $evidenceDir" not in code

    # `ownedIdentities` was initialized and never populated; it is gone.
    assert "ownedIdentities" not in code


# ---------------------------------------------------------------------------
# Observation during execution
# ---------------------------------------------------------------------------

def test_the_wrapper_observes_during_execution_not_after_it() -> None:
    """One blocking wait cannot see an intermediate launcher that has exited.

    `WaitForExit(milliseconds)` returns only after the helper is gone. On a
    Windows virtual environment `python.exe` is frequently a launcher that starts
    the real interpreter as its child, so by then the table no longer connects
    the backend to the helper. Observing during execution is the only way to keep
    the relationship.
    """

    text = read(WRAPPER)
    code = read_code(WRAPPER)

    # The single blocking wait is gone; a bounded polling loop replaces it.
    assert "WaitForExit($wrapperBoundSeconds" not in code, (
        "a single blocking wait cannot observe during execution"
    )
    assert "while ((Get-Date) -lt $executionDeadline)" in code
    # The loop samples the table while the helper is still running.
    loop_start = code.index("while ((Get-Date) -lt $executionDeadline)")
    loop = code[loop_start:code.index("if (-not $helperReturned)", loop_start)]
    assert "Get-ObservationSnapshot" in loop
    assert "Get-ObservedLineage" in loop
    # The overall bound is preserved.
    assert "wrapperBoundSeconds" in code
    assert "executionDeadline = $executionStarted.AddSeconds($wrapperBoundSeconds)" in code


def test_the_execution_bound_is_preserved_and_expiry_is_still_a_failure() -> None:
    body = read_code(WRAPPER)
    at = body.index("$executionDeadline = $executionStarted.AddSeconds($wrapperBoundSeconds)")
    tail = body[at:]
    # An expired bound still reports a failure to return, and still does not kill.
    assert "if (-not $helperReturned)" in tail
    assert "wrapper-timeout" in tail
    assert "the diagnostic wrapper did not return within" in tail
    for forbidden in ("Stop-Process", ".Kill(", ".CloseMainWindow("):
        assert forbidden not in body, f"the wrapper must never signal: {forbidden}"


def test_lineage_is_retained_when_an_intermediate_process_exits() -> None:
    """A grandchild outliving its launcher must stay attributable.

    The retained record is about EACH process, not about who started it. The
    earlier implementation compared the current child's creation ticks against the
    recorded PARENT's creation ticks -- two different processes, whose creation
    times differ -- so the retained path could essentially never match. It passed
    review because it looked like an identity check.
    """

    body = ps_function_body(read(WRAPPER), "Get-DescendantObservation")
    # The signature accepts a retained lineage.
    assert "[hashtable]$ObservedLineage" in body

    at = body.index("Lineage, retained")
    retained = body[at:body.index("if ($inBaseline)", at)]

    # (a) A retained process is compared against ITS OWN record.
    assert "$ObservedLineage.ContainsKey($rowId)" in retained
    assert "[long]$rowTicks -eq [long]$recordedSelfTicks" in retained, (
        "a retained descendant must be compared against its own recorded identity"
    )
    # The reason is recorded, so attribution cannot be satisfied by the fallback.
    assert "$entry.reason = 'retained-self'" in retained

    # (b) A NEW child of a retained parent validates the PARENT's live identity.
    assert "$ObservedLineage.ContainsKey($parentId)" in retained
    assert "[long]$liveParentTicks -eq [long]$recordedParentTicks" in retained, (
        "a new child must be attributed only after the parent's live identity is validated"
    )
    assert "$entry.reason = 'retained-parent'" in retained

    # The old, wrong comparison must be gone.
    assert "[long]$rowTicks -eq [long]$parentTicks" not in body, (
        "comparing the child's ticks against the parent's is comparing two processes"
    )

    # The lineage helper merges rather than replacing, and records nothing it
    # cannot later identify.
    lineage = ps_function_body(read(WRAPPER), "Get-ObservedLineage")
    assert "$Known[$rowId] = $ticks" in lineage
    assert ".Remove(" not in lineage
    # Its fixed-point step validates the parent against the same snapshot.
    assert "[long]$ticksOf[$parentId] -eq [long]$Known[$parentId]" in lineage
    assert "[long]$ticks -eq [long]$Known[$parentId]" not in lineage, (
        "the child's ticks are not the parent's ticks"
    )


def test_a_reused_pid_does_not_match_the_old_recorded_child() -> None:
    """Same pid, different creation time: not the process that was recorded."""

    body = ps_function_body(read(WRAPPER), "Get-DescendantObservation")
    at = body.index("Lineage, retained")
    retained = body[at:body.index("if ($inBaseline)", at)]
    # The retained-self branch falls THROUGH on a mismatch rather than continuing.
    selfBranch = retained[:retained.index("Lineage, retained") if False else retained.index("(b)")]
    assert "the pid has been reused" in selfBranch
    # It does not `continue`, so the row is still classified by the later checks.
    assert selfBranch.count("continue") == 1, (
        "only the matching case may continue; a reused pid must fall through"
    )


def test_incomplete_lineage_never_becomes_absence() -> None:
    """A descendant whose ancestry cannot be traced is uncertainty, not absence."""

    body = ps_function_body(read(WRAPPER), "Get-DescendantObservation")
    # States that are not absence outrank the absence return.
    absent = body.rindex("State      = 'ConfirmedAbsent'")
    for state in ("ContinuedPresence", "IdentityMismatch", "Incomplete", "Unavailable"):
        assert body.rindex(f"State      = '{state}'") < absent, (
            f"{state} must be decided before absence"
        )


def test_an_ambiguous_backend_candidate_is_not_an_assertion() -> None:
    """Runtime path plus module arguments are shared with another campaign."""

    body = ps_function_body(read(WRAPPER), "Get-DescendantObservation")
    ambiguous_branch = body[body.index("if ($ambiguous.Count -gt 0)"):]
    ambiguous_branch = ambiguous_branch[:ambiguous_branch.index("}\n    }")]
    assert "NOT attributable" in ambiguous_branch
    # It is reported as presence, which is the conservative direction: it refuses
    # to call the run clean, while never asserting it is ours.
    assert "ContinuedPresence" in ambiguous_branch


def test_no_signal_authority_is_derived_from_observation() -> None:
    """Observation is evidence. Authority only comes from a prior validated record."""

    body = ps_function_body(read(WRAPPER), "Get-DescendantObservation")
    for forbidden in ("Stop-Process", ".Kill(", ".CloseMainWindow("):
        assert forbidden not in body, f"the predicate must not signal: {forbidden}"

    # The post-run verdict branch records and refuses; it does not terminate.
    text = read(WRAPPER)
    at = text.index("descendant cleanup is UNVERIFIED")
    branch = text[at:]
    end = branch.index("\n}\n", branch.index("Write-Evidence"))
    for forbidden in ("Stop-Process", ".Kill(", ".CloseMainWindow("):
        assert forbidden not in branch[:end]


def test_unrelated_command_lines_are_not_written_to_evidence() -> None:
    """A candidate list goes to evidence; another process's argv does not belong."""

    body = ps_function_body(read(WRAPPER), "Get-DescendantObservation")
    entry = body[body.index("$entry = [pscustomobject]@{"):]
    entry = entry[:entry.index("}")]
    assert "commandLine" not in entry, (
        "the recorded entry must not carry a command line"
    )
    # The command line is used locally for matching only, and the source says so.
    assert "$commandLine is used HERE and nowhere else" in body


# ---------------------------------------------------------------------------
# The native fixture must match the predicate's input contract
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Execution coverage must reach the verdict
# ---------------------------------------------------------------------------

def test_execution_coverage_conditions_the_final_verdict() -> None:
    """A failed execution observation must not vanish from the assessment.

    `executionUnavailableSamples` was counted but never read, so a run whose live
    observation never once enumerated the process table still reported a verified
    descendant cleanup as long as the post-run window happened to be empty.
    """

    text = read(WRAPPER)
    at = text.index("$descendantAbsent = (")
    verdict = text[at:text.index("$lineageResolved)", at) + len("$lineageResolved)")]

    # All three coverage conditions are required, not just the post-run state.
    assert "$executionEstablished -and" in verdict
    assert "$executionComplete -and" in verdict
    assert "$lineageResolved)" in verdict

    # And each is defined from real counters, not constants.
    assert "$executionEstablished = ($executionSamples -gt 0 -and" in text
    assert "($executionSamples - $executionUnavailableSamples) -gt 0" in text
    assert "$executionComplete = ($executionUnavailableSamples -eq 0)" in text
    assert "$lineageResolved = ($null -eq $script:unresolvedLineage)" in text


def test_zero_usable_live_samples_remain_unverified() -> None:
    """A helper that exits between two polls leaves no live observation at all."""

    text = read(WRAPPER)
    # The established condition requires at least one usable sample.
    established = text[text.index("$executionEstablished = ("):]
    established = established[:established.index("\n$executionComplete")]
    assert "$executionSamples -gt 0" in established
    # Unavailable samples are subtracted, not ignored.
    assert "$executionSamples - $executionUnavailableSamples" in established
    # And the reason is reported rather than left implicit.
    assert "no usable live sample: descendant absence is UNVERIFIED" in text


def test_unresolved_lineage_blocks_a_clean_verdict() -> None:
    """A descendant observed but not re-identifiable is not a clean sample."""

    text = read(WRAPPER)
    assert "$script:unresolvedLineage = $null" in text, (
        "the state must be initialized before the loop"
    )
    # It is set only for a process that really is a descendant.
    body = ps_function_body(read(WRAPPER), "Get-ObservedLineage")
    at = body.index("$null -eq $ticks")
    branch = body[at:body.index("continue", at) + 200]
    assert "Get-ProcessAncestry" in branch, (
        "only a genuine descendant counts as unresolved lineage"
    )
    assert "$script:unresolvedLineage = $unresolved" in branch
    # And it appears in the evidence either way.
    assert text.count("lineageResolved          = $lineageResolved") == 2


def test_the_wrapper_makes_no_containment_claim() -> None:
    """Snapshot observation is not kernel containment, and does not say so."""

    text = read(WRAPPER)
    for claim in ("kernel containment", "kernel-enforced", "guarantees no process"):
        for line in text.splitlines():
            if claim in line.lower():
                assert "not" in line.lower() or "no " in line.lower(), (
                    f"a containment claim appears unqualified: {line.strip()}"
                )


# ---------------------------------------------------------------------------
# Identity before optional classification
# ---------------------------------------------------------------------------

def test_retained_identity_is_evaluated_before_the_command_line_gate() -> None:
    """An observed descendant stays attributable without a readable command line.

    The predicate skipped rows whose CommandLine was unreadable *before* checking
    retained identity, so a process matching a recorded pid and creation time was
    discarded on the strength of metadata that has nothing to do with its identity.
    """

    body = ps_function_body(read(WRAPPER), "Get-DescendantObservation")

    retained_at = body.index("Lineage, retained")
    # The SKIP gate -- the branch that abandons a row -- must come after the
    # retained check. `-not IsNullOrWhiteSpace(...)` is a positive guard for the
    # optional match and is not the same thing, so match the skip form only.
    gates = [i for i, line in enumerate(body.splitlines())
             if "if ([string]::IsNullOrWhiteSpace($commandLine))" in line]
    assert gates, "the fallback still needs a command-line guard"
    retained_line = body[:retained_at].count("\n")
    for g in gates:
        assert g > retained_line, (
            "a command-line skip gate precedes the retained-identity check"
        )
    # And the guard says what it is for.
    assert "cannot be classified" in body


def test_the_observation_limitation_is_stated_when_no_lineage_was_captured() -> None:
    """Successful sampling is not comprehensive descendant coverage."""

    text = read(WRAPPER)
    assert "$lineageCaptured = ($observedLineage.Count -gt 0)" in text
    # Reported explicitly rather than inferred from a clean verdict.
    assert "LIMITATION: no backend lineage was captured during execution" in text
    assert "lineageCaptured          = $lineageCaptured" in text
    assert text.count("observationLimitation") == 2
    # It is a stated limitation, not a silent upgrade.
    assert "not that no descendant existed" in text


def test_the_limitation_fixture_covers_an_unreadable_command_line() -> None:
    text = read(OBSERVATION_TEST)
    assert "a retained descendant with an unreadable command line is still attributable" in text
    assert "CommandLine     = $null" in text
    assert "an unrecorded process with an unreadable command line is incomplete" in text


# ---------------------------------------------------------------------------
# The live handshake
# ---------------------------------------------------------------------------

def test_the_live_topology_is_synchronized_not_slept() -> None:
    """Increasing a sleep is not a synchronization fix."""

    text = read(OBSERVATION_TEST)
    # A release marker, with a deadline on the intermediate's side.
    assert "$releaseFile = Join-Path $evidenceDir 'release.marker'" in text
    assert "if (Test-Path -LiteralPath $releaseLiteral) { break }" in text
    assert "$deadline = (Get-Date).AddSeconds(30)" in text
    # The release is published on every path, including failure, so the
    # intermediate always gets its chance to exit naturally.
    assert "Set-Content -LiteralPath $releaseFile -Value 'release'" in text
    assert "release is still published so the intermediate exits on its own" in text
    # And the handshake order is the documented one.
    # The ORDER is the point, so it is asserted on the executable sequence, not on
    # prose -- the header comment lists the same steps and would satisfy a text
    # search regardless of what the code does.
    code = read_code(OBSERVATION_TEST)
    order = ["Set-Content -LiteralPath $releaseFile",
             "$imExited = $intermediate.WaitForExit",
             "Test-ProcessIdentity -Identity $gcIdentity -ProcessId $grandchildPid",
             "retained-self"]
    positions = []
    cursor = 0
    for step in order:
        at = code.index(step, cursor)
        positions.append(at)
        cursor = at
    assert positions == sorted(positions), "the handshake steps must run in order"
    # Release happens before the intermediate is waited for, and identity is
    # captured before release -- the two halves of the handshake.
    capture_at = code.index("$gcIdentity = Get-ProcessIdentity -ProcessId $grandchildPid")
    release_at = code.index("Set-Content -LiteralPath $releaseFile")
    assert capture_at < release_at, "identities must be captured before release"


def test_the_live_baseline_is_pre_launch_not_rebuilt() -> None:
    """Rebaselining from the snapshot under evaluation proves nothing."""

    text = read(OBSERVATION_TEST)
    assert "$preLaunchBaseline = @{}" in text
    # Taken before the intermediate is started.
    baseline_at = text.index("$preLaunchBaseline = @{}")
    launch_at = text.index("$intermediate = Start-Process")
    assert baseline_at < launch_at, "the baseline must be taken before launch"
    # The old rebaselining variable is gone.
    assert "baselineNow" not in text
    # And the same baseline is reused for the later observation.
    assert text.count("$preLaunchBaseline") >= 3


def test_every_result_variable_is_initialized_before_its_loop() -> None:
    """An unavailable enumeration for the whole window must not throw."""

    text = read(OBSERVATION_TEST)
    init = text.index("$nowResult = [pscustomobject]@{")
    loop = text.index("$nowDeadline = (Get-Date).AddSeconds(10)")
    assert init < loop, "nowResult must be initialized before the loop"
    assert "no observation completed within the window" in text
    # An unmeasurable window is an explicit failed check.
    assert "the absence window was measurable" in text
    assert "every enumeration in the window was unavailable" in text


def test_the_live_claim_is_scoped_not_a_containment_claim() -> None:
    text = read(OBSERVATION_TEST)
    assert "this is not a containment claim" in text
    assert "the owned topology is absent from the pre-launch baseline view" in text


def test_grandchild_exit_is_observed_from_a_verified_handle() -> None:
    """Test-ProcessIdentity is a fail-closed identity predicate, not an absence one.

    It returns false for an exited process, a recycled pid, a malformed record and
    an observation it cannot make. Negating it therefore reports "not provably
    ours", not "gone", and a `catch { $true }` around it turns a failed observation
    into a successful cleanup.
    """

    text = read(OBSERVATION_TEST)
    code = read_code(OBSERVATION_TEST)

    # No negation of the identity predicate is used as proof of absence.
    assert "-not (Test-ProcessIdentity" not in code
    assert "catch { $gcGone = $true }" not in code
    assert "catch { $gcRemains = $false }" not in code

    # A real handle is obtained and verified against the captured identity.
    assert "$gcProcess = Get-Process -Id $grandchildPid -ErrorAction SilentlyContinue" in code
    assert "Test-ProcessIdentity -Identity $gcIdentity" in code
    assert "-ProcessId $grandchildPid -Process $gcProcess" in code
    assert "the grandchild handle was verified against the original identity" in text

    # Exit is observed from that handle, and a timeout is not an exit.
    assert "[bool]$gcProcess.WaitForExit(60000)" in code
    assert "the grandchild exited on its own within its bound" in text
    # An unavailable observation fails rather than passing as cleanup.
    assert "the grandchild exit could be observed" in text
    assert "no verified handle was available, so the exit was never observed" in text
    assert "the grandchild exit was observed" in text

    # The no-handle path must SET the unverified flag, not clear it. Asserting the
    # message alone cannot tell the two apart.
    # Site 1 (the live check): no handle means an explicit FAILED check, never a
    # passing one, because the exit was never observed.
    marker = code.index("no verified handle was available")
    no_handle = code[max(0, marker - 300):marker + 120]
    assert "Write-Check 'the grandchild exit could be observed' $false" in no_handle

    # Site 2 (the finally block): no handle, or a failed wait, must set the
    # unverified flag so the run cannot report success.
    # read_code() strips comments, so the explanatory comment lives only in
    # `text`. Locate the branch in the raw source, then assert on the code span.
    finally_raw = text[text.index("finally {"):]
    at = finally_raw.index("No verified handle was ever obtained")
    # Search from the comment backwards; ``at`` is already past the `else {`.
    brace = finally_raw.rindex("else {", 0, at)
    depth, end = 0, brace
    for k in range(brace, len(finally_raw)):
        if finally_raw[k] == "{":
            depth += 1
        elif finally_raw[k] == "}":
            depth -= 1
            if depth == 0:
                end = k + 1
                break
    no_handle_finally = finally_raw[brace:end]
    assert "$gcUnverified = $true" in no_handle_finally, (
        "an absent handle must be recorded as unverified, not as a clean exit"
    )
    assert "$gcUnverified = $false" not in no_handle_finally

    # And a failed wait must also set it, never treat the failure as an exit.
    # Read the raw block: read_code() strips the comments that delimit it.
    wait_at = finally_raw.index("$gcExit = [bool]$gcProcess.WaitForExit(60000)")
    handler = finally_raw[wait_at:wait_at + 500]
    catch_at = handler.index("catch {")
    depth, end = 0, catch_at
    for k in range(catch_at, len(handler)):
        if handler[k] == "{":
            depth += 1
        elif handler[k] == "}":
            depth -= 1
            if depth == 0:
                end = k + 1
                break
    handler = handler[catch_at:end]
    assert "$gcUnverified = $true" in handler, (
        "a failed wait is an observation failure, not an exit"
    )
    assert "$gcExit = $true" not in handler


def test_evidence_is_preserved_unconditionally() -> None:
    """A regression proving an observation happened must not erase its own record."""

    text = read(OBSERVATION_TEST)
    code = read_code(OBSERVATION_TEST)
    assert "Remove-Item -LiteralPath $evidenceDir" not in code
    assert "EVIDENCE PRESERVED: " in text
    # The location is printed in the final report as well.
    assert "Write-Host ('  evidence: ' + $evidenceDir)" in text
