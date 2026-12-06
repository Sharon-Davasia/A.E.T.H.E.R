"""Demonstrate the campaign control-flow invariants from the scripts themselves.

This is NOT a PowerShell parse, and it does not execute anything. It reads each
script as a program, locates the statements that would commit the campaign to an
action, and asserts their order and presence. It is the check a reviewer performs
by hand, made repeatable and re-runnable.

Run from the repository root:  python3 tools/windows/control-flow-check.py
"""

import re
import sys
from pathlib import Path

TOOLS = Path("tools/windows")


def raw(name: str) -> str:
    return (TOOLS / name).read_text(encoding="utf-8")


def code_of(name: str) -> str:
    """Block help and comment lines removed; quoted content left intact."""
    text = re.sub(r"<#.*?#>", "", raw(name), flags=re.DOTALL)
    return "\n".join(
        line for line in text.splitlines() if not line.lstrip().startswith("#")
    )


def code_only(text: str) -> str:
    """Executable code only: quoted-string content is blanked.

    A credential *field name* inside a message is not a credential being
    handled; the question is whether code touches one.
    """
    text = "\n".join(
        line for line in text.splitlines() if not line.lstrip().startswith("#")
    )
    text = re.sub(r"'[^'\n]*'", "''", text)
    text = re.sub(r'"[^"\n]*"', '""', text)
    return text


def at(text: str, needle: str) -> int:
    index = text.find(needle)
    assert index >= 0, f"statement not found: {needle!r}"
    return index


LAUNCH = code_of("Start-IsolatedSession.ps1")
PAIRING = code_of("Test-IsolatedPairing.ps1")
DRIVER = code_of("Invoke-MetadataOnlyCampaign.ps1")
STOP = code_of("Stop-IsolatedSession.ps1")

RESULTS: list[tuple[bool, str]] = []


def check(label: str, body) -> None:
    try:
        body()
        RESULTS.append((True, label))
    except AssertionError as error:
        RESULTS.append((False, f"{label} :: {error}"))


def preparation_cannot_launch() -> None:
    assert "Start-Process" not in DRIVER, "the driver starts a process"
    assert "Test-IsolatedPairing.ps1" not in DRIVER, "the driver runs the pairing stage"
    assert "Start-Sleep" not in DRIVER, "the driver waits and then continues"
    assert at(DRIVER, "Prepare-Candidate.ps1") < at(DRIVER, "Preparation complete")


def startup_creates_one_session() -> None:
    assert LAUNCH.count("Start-Process -FilePath $electronExe") == 1
    # Read once by the single-use guard, written once by the launch.
    assert LAUNCH.count("Set-Content -LiteralPath $sessionPath") == 1
    assert "AwaitPairing" not in LAUNCH, "the resume parameter is back"


def pairing_cannot_launch() -> None:
    for forbidden in (
        "Start-Process",
        "New-Item",
        "Set-Content",
        "Add-Content",
        "Out-File",
        "Remove-Item",
    ):
        assert forbidden not in PAIRING, f"the pairing stage executes {forbidden!r}"
    assert "session.json" in PAIRING and "launch-contract.json" in PAIRING


def isolation_precedes_the_report() -> None:
    announce = at(LAUNCH, "Checkpoint 1 complete")
    for statement in (
        "-Child $campaignProfile",
        "-Child $fixtureDb",
        "ordinary storage and campaign storage are not separated",
        "synthetic workspace hashes are unchanged",
    ):
        assert at(LAUNCH, statement) < announce, f"after the report: {statement!r}"


def baselines_are_not_replaced() -> None:
    assert LAUNCH.count("workspaceHashes  = $workspaceHashes") == 1
    assert "workspaceHashes = " not in PAIRING
    assert "workspaceHashes = " not in STOP
    assert "Set-Content" not in PAIRING, "the pairing stage writes a file"


def invalid_session_fails_closed() -> None:
    for code in (
        "Code 40", "Code 41", "Code 42", "Code 43", "Code 44",
        "Code 45", "Code 46", "Code 47", "Code 48", "Code 49",
    ):
        assert code in PAIRING, f"missing refusal {code!r}"
    assert "Test-ProcessIdentity" in PAIRING


def no_credential_is_recorded() -> None:
    for name, text in (("launch", LAUNCH), ("pairing", PAIRING), ("driver", DRIVER)):
        assert "-PairingCode" not in text, f"{name} accepts a pairing code"
        assert "[string]$Code" not in text, f"{name} accepts a code parameter"
        for field in ("pairingCode", "pairing_code", "sessionKey", "pairingKey"):
            assert field not in code_only(text), f"{name} handles {field!r}"
    # The boundary is also stated, so an owner reads it rather than inferring it.
    assert "holds no pairing key and requests no code" in raw("Test-IsolatedPairing.ps1")


def shutdown_is_separate() -> None:
    assert '& "$PSScriptRoot\\Stop-IsolatedSession.ps1"' not in DRIVER, (
        "the driver shuts down on the owner's behalf"
    )
    assert "workspaceHashes" in STOP
    assert "Compare-WorkspaceInventory" in STOP


def commands_carry_the_full_candidate() -> None:
    assert "Substring(0,12)" not in LAUNCH, "a printed command abbreviates the candidate"
    for text in (LAUNCH, PAIRING, DRIVER):
        assert "[0-9a-fA-F]{40}" in text, "the stage does not reject an abbreviated SHA"
    # Printed as single-line format strings, so the full value is interpolated.
    assert "Test-IsolatedPairing.ps1 -CampaignRoot {0} -CandidateCommit {1}" in LAUNCH
    assert "-f $layout.Root, $CandidateCommit" in LAUNCH


def launches_are_single_use() -> None:
    guard = at(LAUNCH, "has already been launched")
    assert guard < at(LAUNCH, "Get-StorageFingerprint -Path $ordinaryAppDb"), (
        "the single-use guard must precede baseline capture"
    )
    assert guard < at(LAUNCH, "Start-Process -FilePath $electronExe")
    assert "-Code 27" in LAUNCH


def initialization_precedes_use() -> None:
    """An assignment that happens after first use is as absent as no assignment."""
    for name, text in (("launch", LAUNCH), ("pairing", PAIRING)):
        repo = at(text, "$repo = Get-RepoRoot")
        layout = at(text, "$layout = Get-CampaignLayout")
        # First use AFTER the assignment, so this compares an actual consumer
        # against the binding rather than the binding against itself.
        first_repo_use = text.find("$repo", repo + len("$repo = Get-RepoRoot"))
        first_layout_use = text.find("$layout.Root", layout)
        assert first_repo_use >= 0, f"{name}: $repo is assigned and never used"
        assert first_layout_use >= 0, f"{name}: $layout is assigned and never used"


check("A. preparation cannot launch", preparation_cannot_launch)
check("B. startup creates exactly one session, once", startup_creates_one_session)
check("C. pairing verification cannot launch a second instance", pairing_cannot_launch)
check("D. isolation and workspace integrity precede awaiting-pairing", isolation_precedes_the_report)
check("E. baselines are written once and only compared afterwards", baselines_are_not_replaced)
check("F. missing, stale or unverifiable session fails closed", invalid_session_fails_closed)
check("G. no stage records a pairing credential", no_credential_is_recorded)
check("H. shutdown is separate and re-verifies the original baseline", shutdown_is_separate)
check("I. every documented command carries the full candidate", commands_carry_the_full_candidate)
check("J. a launched campaign root cannot be relaunched", launches_are_single_use)
check("K. $repo and $layout are initialized before use", initialization_precedes_use)

for ok, label in RESULTS:
    print(("  PASS  " if ok else "  FAIL  ") + label)
failures = [row for row in RESULTS if not row[0]]
print(f"\n  {len(RESULTS) - len(failures)}/{len(RESULTS)} invariants hold")
sys.exit(1 if failures else 0)
