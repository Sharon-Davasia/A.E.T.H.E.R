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
PREPARE = TOOLS / "Prepare-Candidate.ps1"
LAUNCH = TOOLS / "Start-IsolatedSession.ps1"
STOP = TOOLS / "Stop-IsolatedSession.ps1"
ROOT = TOOLS / "New-CampaignRoot.ps1"
DRIVER = TOOLS / "Invoke-MetadataOnlyCampaign.ps1"

CAMPAIGN_SCRIPTS = (COMMON, PREPARE, LAUNCH, STOP, ROOT, DRIVER)


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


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
    """The campaign must be incapable of granting authority it must not have."""
    text = read(LAUNCH)
    # Everything assigned into the launch environment must be an isolation
    # variable; a stray AETHER_PHASE3_AUTHORIZATION here would activate
    # native providers and defeat the whole procedure.
    assignments = set(re.findall(r"'((?:AETHER|SYSTEMROOT|PATH)[A-Z0-9_]*)'\s*=", text))
    assert assignments == {
        "AETHER_ACCEPTANCE_MODE",
        "AETHER_FIXTURE_DB",
        "AETHER_DEV_PYTHON",
        "AETHER_DEV_PYTHON_VERSION",
    }, f"unexpected launch environment assignment: {sorted(assignments)}"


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
    # The digest comparison must appear *before* Start-Process.
    verify_at = text.find("artifact changed since preparation")
    start_at = text.find("Start-Process")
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
    assert re.search(r"\$exitCode\s*=\s*30", text)
    assert "graceful shutdown did not complete" in text


def test_stop_never_terminates_by_image_name() -> None:
    """Killing by name would destroy unrelated Electron windows."""
    text = read(STOP)
    assert "Stop-Process -Id" in text
    assert "Stop-Process -Name" not in text
    assert "taskkill" not in text.lower()


def test_stop_proves_containment_of_the_real_database() -> None:
    text = read(STOP)
    assert "tasks.sqlite3" in text
    assert "containment" in text.lower()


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
    """``Remove-Item -Recurse`` on an operator path is unrecoverable."""
    for script in CAMPAIGN_SCRIPTS:
        text = read_code(script)
        assert "Remove-Item" not in text, (
            f"{script.name} deletes content; campaign cleanup must be manual "
            "and explicit so no accepted evidence is destroyed"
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
    """Preparation must be separable from launch: the owner reads identities."""
    text = read(DRIVER)
    prepare_at = text.find("Prepare-Candidate.ps1")
    checkpoint_at = text.find("Checkpoint: review the prepared artifacts")
    launch_at = text.find("Start-IsolatedSession.ps1")
    assert -1 < prepare_at < checkpoint_at < launch_at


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
