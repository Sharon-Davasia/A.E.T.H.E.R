"""AppContainer smoke-test readiness guards (WP03 CP13, part E).

The runner is UNAVAILABLE and no native campaign is authorized. What must not
happen is that the *readiness work* quietly turns into an implicit activation:
a configured runtime pin, an available provider, or a document claiming native
results that do not exist.

These tests assert:

1. the provider is still unavailable in this build;
2. the embeddable runtime pin is still unconfigured;
3. the readiness document covers every required smoke-test dimension;
4. the document does not claim a run happened;
5. the reviewed native properties (host deletion rights, owner/DACL/effective
   readback) are still implemented.
"""

from __future__ import annotations

import inspect
import re
from pathlib import Path

import pytest

from aether.coding import windows_appcontainer
from aether.coding.windows_appcontainer import TrustedRuntimeManifest

REPO = Path(__file__).parents[2]
DOC = REPO / "docs" / "engineering" / "WP03_APPCONTAINER_SMOKE_PREP.md"


def _doc() -> str:
    assert DOC.is_file(), f"missing smoke-test readiness document: {DOC}"
    return DOC.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# 1. Still unavailable
# ---------------------------------------------------------------------------


def test_native_launch_remains_unavailable() -> None:
    from aether.coding.windows_appcontainer import NativeCandidateError

    assert issubclass(NativeCandidateError, RuntimeError)
    # The manifest loader must refuse to trust anything without a reviewed pin.
    signature = inspect.signature(TrustedRuntimeManifest.load)
    assert "expected_sha256" in signature.parameters or any(
        "pin" in name or "digest" in name for name in signature.parameters
    ), "TrustedRuntimeManifest.load no longer requires a reviewed pin"


def test_runtime_pin_is_not_configured_in_the_repository() -> None:
    """No committed value may pin the embeddable runtime."""

    expected = "4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3"
    for path in (REPO / "tools" / "windows").glob("*.py"):
        if path.name == "generate_embed_runtime_manifest.py":
            # The generator may document the *expected* digest for review, but
            # must never write it into a trusted configuration.
            continue
        text = path.read_text(encoding="utf-8")
        assert expected not in text, f"{path.name} commits the runtime digest as a pin"

    # No configuration file may carry it either.
    for candidate in REPO.rglob("*.json"):
        if any(part in {".git", "node_modules", ".venv", "dist"} for part in candidate.parts):
            continue
        if candidate.stat().st_size > 512 * 1024:
            continue
        assert expected not in candidate.read_text(encoding="utf-8", errors="ignore"), (
            f"{candidate} pins the embeddable runtime digest"
        )


def test_no_procedure_launches_the_embeddable_runtime() -> None:
    """The embeddable archive is never downloaded or started by a script.

    Other processes are legitimate: the acceptance harness starts Electron, and
    the native harness starts synthetic payloads. What must not appear is a
    procedure that fetches and runs the *candidate runtime archive*.
    """

    downloaders = ("Invoke-WebRequest", "Invoke-RestMethod", "curl ", "wget ", "urlopen")
    for path in (REPO / "tools" / "windows").glob("*"):
        if path.suffix not in {".py", ".ps1"}:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for forbidden in downloaders:
            assert forbidden not in text, f"{path.name} downloads content via {forbidden}"
        # Nothing may point a launcher at the embeddable archive.
        assert "python-3.12.10-embed" not in text or "expected" in text.lower(), (
            f"{path.name} references the runtime archive as something to run"
        )


# ---------------------------------------------------------------------------
# 2. Readiness coverage
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "hook",
    [
        "TokenIsAppContainer",
        "TokenAppContainerSid",
        "internetClient",
        "IsProcessInJob",
        "TerminateJobObject",
        "output file",
        "canary-user-documents",
        "canary-app-database",
        "canary-outside-workspace",
        "canary-another-profile",
        "canary-system-like",
        "127.0.0.1:47652",
        "inherits the AppContainer token",
        "Wall-clock timeout",
        "Temporary ACL grants removed",
        "DeleteAppContainerProfile",
        "CLEANUP_UNCERTAIN",
        "single-owner",
        "python-3.12.10-embed-amd64.zip",
        "4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3",
    ],
)
def test_readiness_document_covers_each_check(hook: str) -> None:
    """Each smoke-test check must appear as a concrete assertion, not a heading.

    Section titles alone would let a dimension be emptied of its checks while
    the document still "covers" it, so every hook is a specific observable.
    """

    assert hook in _doc(), f"readiness document no longer states the check {hook!r}"


def test_readiness_document_states_unavailable_and_not_run() -> None:
    text = _doc().upper()
    assert "UNAVAILABLE" in text
    assert "NO NATIVE CAMPAIGN IS AUTHORIZED" in text or "NOT AUTHORIZED" in text
    # Each provenance claim is asserted separately: a single `or` would let one
    # survive while another was quietly rewritten as a positive statement.
    assert "NOT DOWNLOADED" in text, "the document no longer states the runtime was not downloaded"
    assert "NOT EXECUTED" in text, "the document no longer states the runtime was not executed"
    assert "NOT CONFIGURED" in text or "NOT BEEN DOWNLOADED" in text


def test_readiness_document_does_not_claim_native_success() -> None:
    text = _doc()
    forbidden = re.compile(r"(?:passed|succeeded|verified) on windows", re.IGNORECASE)
    match = forbidden.search(text)
    if match:
        context = text[max(0, match.start() - 140):match.end() + 40].lower()
        assert "not " in context or "no " in context, (
            "the readiness document claims a native Windows success"
        )


def test_readiness_document_separates_dev_and_embedded_interpreter() -> None:
    text = _doc().lower()
    assert "dev interpreter" in text or "dev interpreter" in text.replace("-", " ")
    assert "embed" in text
    assert "not the same interpreter" in text


# ---------------------------------------------------------------------------
# 3. Reviewed native properties still implemented
# ---------------------------------------------------------------------------


def test_host_deletion_rights_are_still_granted() -> None:
    """Host cleanup must keep deletion rights at every scratch-root grant.

    A worker that can write but not delete strands its own scratch root, and a
    host that cannot delete strands the run. Both are checked structurally: the
    constant pair is asserted, then each `secure_private_directory` /
    readback call site that must require host deletion.
    """

    source = inspect.getsource(windows_appcontainer)
    assert windows_appcontainer.DELETE == 0x00010000
    assert windows_appcontainer.FILE_DELETE_CHILD == 0x00000040

    # Every place that grants the scratch DACL must include both bits.
    grants = [
        line
        for line in source.splitlines()
        if "| DELETE | FILE_DELETE_CHILD" in line
    ]
    assert len(grants) >= 3, (
        "a scratch-root ACL grant dropped DELETE or FILE_DELETE_CHILD; "
        f"found {len(grants)} granting lines"
    )

    # Every readback that verifies host deletion must actually require it.
    readbacks = [
        line for line in source.splitlines() if "require_host_delete=" in line
    ]
    assert readbacks, "no require_host_delete readback call sites"
    for line in readbacks:
        assert "require_host_delete=True" in line, (
            f"readback weakened to not require host deletion: {line.strip()}"
        )


def test_acl_readback_covers_owner_dacl_and_effective_rights() -> None:
    source = inspect.getsource(windows_appcontainer)
    assert "_verify_acl_readback" in source
    assert "OWNER_SECURITY_INFORMATION" in source
    assert "DACL_SECURITY_INFORMATION" in source
    # Effective-rights verification must exist, not just an ACL copy.
    assert "effective" in source.lower()


def test_profile_freesid_is_used() -> None:
    source = inspect.getsource(windows_appcontainer)
    assert "FreeSid" in source


def test_job_limits_remain_distinct() -> None:
    source = inspect.getsource(windows_appcontainer)
    assert "JOB_OBJECT_LIMIT_PROCESS_TIME" in source or "ProcessTimeLimit" in source
    # A wall-clock-only job limit would not bound CPU.
    assert "PerJobUserTimeLimit" in source or "PerProcessUserTimeLimit" in source


def test_negative_access_probes_no_real_user_or_system_data() -> None:
    """WP03 CP14: negative tests must use synthetic canaries, not real paths.

    An earlier revision told the operator to attempt access to
    %USERPROFILE%, %APPDATA%\\aether\\tasks.sqlite3 and %SystemRoot%\\System32\\config.
    Even a "denied" result means the worker opened against the owner's real
    data, and on a host whose ACLs happen to allow it, the campaign would
    succeed in reading it. The test must not depend on the host's ACLs.
    """

    text = _doc()

    # The negative-access section must name only campaign-created canaries.
    section = text.split("### 2.5", 1)[1].split("### 2.6", 1)[0]
    for forbidden in ("| `%USERPROFILE%`", "| `%APPDATA%", "| `%SystemRoot%"):
        assert forbidden not in section, (
            f"the negative-access table still probes a real path: {forbidden}"
        )
    for canary in (
        "canary-user-documents",
        "canary-app-database",
        "canary-outside-workspace",
        "canary-another-profile",
        "canary-system-like",
    ):
        assert canary in section, f"missing synthetic canary: {canary}"

    # A canary that was not created must block, not silently pass.
    assert "BLOCKED" in section

    # The runner stays unavailable and the pin unset.
    lowered = text.lower()
    assert "unavailable" in lowered
    assert "not configured" in lowered or "not pinned" in lowered or "unset" in lowered
