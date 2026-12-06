"""The child environment helper must be correct, restricted and honest.

These tests are about the *harness*, not the application. They exist because a
mis-built child environment can make a test report an application refusal when
the child never started: on Windows, omitting ``SYSTEMROOT`` from a replacement
environment kills the child at ``import asyncio`` with WinError 10106, and a
denial test then sees exit 1 and could be read as "the application refused".

What these tests establish is limited on purpose. Constructing a Windows
environment from a mapping and checking its keys does **not** prove the child
starts on Windows; only a real Windows run does that. The value here is that the
variable list is closed, the provenance is validated, and a missing system root
fails loudly instead of silently producing a misleading pass.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from child_env_support import (
    WINDOWS_SYSTEM_VARIABLES,
    ChildEnvironmentError,
    restricted_child_env,
    windows_runtime_path,
    windows_system_environment,
    windows_system_environment_for,
)

BACKEND_ROOT = Path(__file__).resolve().parents[1]


def test_posix_environment_keeps_the_isolated_shape() -> None:
    """On POSIX nothing Windows-specific is added, and isolation is preserved."""

    if os.name == "nt":
        pytest.skip("POSIX shape only")
    env = restricted_child_env({"AETHER_APP_DB": "/tmp/example/app.sqlite3"})
    assert env["PATH"] == os.path.dirname(sys.executable)
    assert env["AETHER_APP_DB"] == "/tmp/example/app.sqlite3"
    for name in WINDOWS_SYSTEM_VARIABLES:
        assert name not in env


def test_the_environment_is_an_allowlist_not_an_inheritance() -> None:
    """Ambient variables must not leak in merely because they exist.

    The test sets a hostile ambient value and asserts it is absent. Inheriting
    the whole environment would defeat the isolation every caller relies on.
    """

    sentinel = "AETHER_THIS_MUST_NOT_LEAK"
    os.environ[sentinel] = "1"
    try:
        env = restricted_child_env({"AETHER_APP_DB": "/tmp/example/app.sqlite3"})
        assert sentinel not in env
        assert "PYTHONPATH" not in env
        assert "AETHER_RUN_MODEL_INTEGRATION" not in env
    finally:
        del os.environ[sentinel]


def test_windows_runtime_path_uses_windows_separators() -> None:
    """The composed PATH must resolve on Windows, not merely look plausible."""

    bs = chr(92)
    runtime = "C:" + bs + "runtime" + bs + "python"
    root = "C:" + bs + "Windows"
    path = windows_runtime_path(runtime, root)
    assert path == runtime + ";" + root + bs + "System32"
    assert "/" not in path
    assert path.endswith(bs + "System32")
    # A trailing separator on the root must not double up.
    assert windows_runtime_path(runtime, root + bs) == path


def test_windows_branch_composes_path_through_the_shared_function() -> None:
    """The Windows branch must not inline its own PATH arithmetic.

    The behavioural Windows assertion lives in
    ``test_runtime_dir_is_a_component_not_a_path_replacement`` but only runs on
    Windows. This guards the wiring on every host: if the branch stops calling
    ``windows_runtime_path``, a Windows run would silently lose ``System32``
    again and no Linux test would notice.

    This is a structural check on purpose, and it is limited to that: it does
    not simulate an interpreter, and it is not evidence of native execution.
    """

    source = (BACKEND_ROOT / "tests" / "child_env_support.py").read_text(encoding="utf-8")
    windows_branch = source.split('if os.name == "nt":', 1)[1].split("else:", 1)[0]
    assert "windows_runtime_path(" in windows_branch, (
        "the Windows branch no longer composes PATH through windows_runtime_path"
    )
    assert 'environment["PATH"] = runtime' not in windows_branch


def test_runtime_dir_is_a_component_not_a_path_replacement() -> None:
    """Passing a runtime directory must not delete System32 on Windows.

    This is the defect this test exists for: the migrated callers passed their
    interpreter directory as ``path``, which replaced the whole Windows ``PATH``
    and removed ``System32``. The owner diagnostic showed ``SYSTEMROOT`` alone
    fixes the observed import failure, so this is a consistency requirement --
    not another demonstrated native failure.
    """

    runtime = "/nonexistent/interpreter/bin"
    env = restricted_child_env({"AETHER_APP_DB": "/tmp/example/app.sqlite3"}, runtime_dir=runtime)
    if os.name == "nt":
        assert "System32" in env["PATH"]
        assert env["PATH"].startswith(runtime)
        assert ";" in env["PATH"]
    else:
        # POSIX path: the runtime directory is the whole PATH, by design.
        assert env["PATH"] == runtime
        assert ";" not in env["PATH"]


def test_explicit_path_override_is_still_available() -> None:
    """A test that genuinely needs an exact PATH can still say so, visibly."""

    custom = "/nonexistent/interpreter/bin"
    env = restricted_child_env(
        {"AETHER_APP_DB": "/tmp/example/app.sqlite3"}, path_override=custom
    )
    assert env["PATH"] == custom


def test_extra_variables_are_applied_last() -> None:
    """Deliberate caller configuration, including hostile values, survives."""

    env = restricted_child_env(
        {
            "AETHER_APP_DB": "/tmp/example/app.sqlite3",
            "PYTHONPATH": "/tmp/hostile",
            "PYTHONHOME": "/tmp/hostile",
        }
    )
    assert env["PYTHONPATH"] == "/tmp/hostile"
    assert env["PYTHONHOME"] == "/tmp/hostile"


def test_windows_environment_is_empty_or_complete() -> None:
    """On POSIX it adds nothing; the Windows branch is exercised separately."""

    if os.name == "nt":
        system = windows_system_environment()
        assert set(WINDOWS_SYSTEM_VARIABLES) <= set(system)
        assert "System32" in system["PATH"]
    else:
        assert windows_system_environment() == {}


def test_missing_system_root_is_detected_not_fabricated() -> None:
    """A replacement environment without a system root must fail loudly.

    This is the regression for the real defect: python/cpython#118234 means the
    child cannot start without one, so inventing ``C:\\Windows`` would hide the
    problem and let a test report a bootstrap death as an application refusal.
    """

    with pytest.raises(ChildEnvironmentError, match="neither SYSTEMROOT nor WINDIR"):
        windows_system_environment_for({})


def test_root_without_system32_is_refused(tmp_path: Path) -> None:
    """A well-shaped directory that is not a Windows root is still refused."""

    bare = tmp_path / "NotWindows"
    bare.mkdir()
    with pytest.raises(ChildEnvironmentError, match="has no System32 directory"):
        windows_system_environment_for({"SYSTEMROOT": str(bare)})


def test_relative_system_root_is_refused() -> None:
    """A relative root cannot describe an installation, so it is rejected."""

    with pytest.raises(ChildEnvironmentError, match="is not absolute"):
        windows_system_environment_for({"SYSTEMROOT": "Windows"})


def test_implausible_system_root_is_refused(tmp_path: Path) -> None:
    """An absolute path that does not exist is rejected, not passed through.

    The path must be absolute *on the host running the test*. A hardcoded POSIX
    path such as ``/definitely/not/a/real/directory`` is root-relative without a
    drive on Windows, so it would be refused earlier with "is not absolute" and
    this test could never exercise the directory check there. Deriving the path
    from ``tmp_path`` keeps it absolute on every platform without creating it.
    """

    missing = tmp_path / "no-such-system-root"
    assert missing.is_absolute()
    assert not missing.exists()
    with pytest.raises(ChildEnvironmentError, match="is not a directory"):
        windows_system_environment_for({"SYSTEMROOT": str(missing)})


def _synthetic_system_root(base: Path) -> Path:
    """A directory of the right *shape*: absolute, existing, with System32.

    This is a structural stand-in. It satisfies the helper's checks and nothing
    more -- it does not authenticate an operating-system installation, which is
    why those checks are described as structural rather than verifying.
    """

    root = base / "Windows"
    (root / "System32").mkdir(parents=True)
    return root


def test_windows_variable_construction_from_a_real_root(tmp_path: Path) -> None:
    """Given a well-shaped root, the Windows mapping is complete and closed.

    The *shape* can be asserted on any platform. This does not claim the child
    would start on Windows -- it checks keys and structure, not execution.
    """

    root = _synthetic_system_root(tmp_path)
    system = windows_system_environment_for(
        {"SYSTEMROOT": str(root), "WINDIR": str(root)}
    )
    assert system["SYSTEMROOT"] == str(root)
    assert system["WINDIR"] == str(root)
    assert str(root / "System32") in system["PATH"]
    assert set(system) == {"SYSTEMROOT", "WINDIR", "PATH"}
    # Nothing else is inherited, even though the ambient mapping may hold more.
    assert "PYTHONPATH" not in system
    assert "AETHER_APP_DB" not in system


def test_windir_is_accepted_when_systemroot_is_absent(tmp_path: Path) -> None:
    """Windows sets both; a replacement environment may supply either spelling."""

    root = _synthetic_system_root(tmp_path)
    system = windows_system_environment_for({"WINDIR": str(root)})
    assert system["SYSTEMROOT"] == str(root)


#: Sites that build a replacement environment by hand but supply the Windows
#: system root at that same site.  Keyed by (path relative to the repository
#: root, exact source line) so an entry cannot silently cover a *different*
#: construction added to the same module later -- which is the weakness of a
#: file-wide exemption.  Each entry is re-validated on every run: the system-root
#: supply must still be present within ``ROOT_SUPPLY_WINDOW`` lines below the
#: site, or the exemption lapses and the site is reported as an offender.
JUSTIFIED_EXPLICIT_ENVIRONMENTS: dict[tuple[str, str], str] = {
    (
        "backend/tests/test_phase3_controlled_channel.py",
        '    env: dict[str, str] = {"PATH": os.environ.get("PATH", "")}',
    ): (
        "builds its own allowlist immediately below, guarded by an os.name == 'nt' "
        "branch that copies SYSTEMROOT/WINDIR plus a fixed set of location "
        "variables; this predates the helper and the test passes on Windows"
    ),
}

#: How far below a site the system-root supply may appear.
ROOT_SUPPLY_WINDOW = 40


def find_unguarded_environment_sites(roots: list[Path]) -> list[str]:
    """Paths and line numbers that build a child environment unsafely.

    Judged per line, not per file.  A file-wide "does it mention the helper
    anywhere" test is defeated by the helper appearing once in a module that
    also hand-builds an environment elsewhere -- which is exactly how the
    original omission survived in a module that already called the helper.

    ``roots`` are scanned recursively for ``test_*.py``.  The scan is a pure
    function of the files so the mutation test can drive it with a synthetic
    module.
    """

    self_path = Path(__file__).resolve()
    repository_root = BACKEND_ROOT.parent
    offenders: list[str] = []

    for root in roots:
        for path in sorted(root.rglob("test_*.py")):
            if path.resolve() == self_path:
                # This module contains the literals it looks for; its own
                # construction is exercised behaviourally by the tests above.
                continue
            lines = path.read_text(encoding="utf-8").splitlines()
            try:
                relative = str(path.resolve().relative_to(repository_root))
            except ValueError:
                # A synthetic module outside the repository (mutation test).
                relative = path.name

            for number, line in enumerate(lines, 1):
                hand_built = '"PATH": os.path.dirname' in line or '"PATH": os.environ' in line
                if not hand_built or "path=os.path.dirname" in line:
                    continue
                if _site_supplies_root(lines, number, relative, line):
                    continue
                offenders.append(f"{relative}:{number}")
    return offenders


def _site_supplies_root(
    lines: list[str], number: int, relative: str, line: str
) -> bool:
    """Does *this* site establish the Windows system root?

    Two ways to qualify, both checked at the site rather than for the module:

    * an explicit, justified entry whose system-root supply is still present in
      the following window; or
    * the site itself is followed closely by a root supply, recognised
      structurally.
    """

    window = "\n".join(lines[number - 1 : number - 1 + ROOT_SUPPLY_WINDOW])
    supplies_nearby = '"SYSTEMROOT"' in window or "'SYSTEMROOT'" in window

    justification = JUSTIFIED_EXPLICIT_ENVIRONMENTS.get((relative, line))
    if justification is not None:
        # The exemption is only valid while the construction still supplies a
        # root.  Delete that block and the site becomes an offender again.
        return supplies_nearby

    return supplies_nearby and 'os.name == "nt"' in window


def test_every_replacement_environment_site_is_covered() -> None:
    """The concrete call sites must not rebuild an environment by hand.

    This is a content assertion over the suite rather than a behavioural one,
    because the failure mode is *omission*: a new test that hand-builds
    ``{"PATH": ...}`` on Windows reintroduces exactly this defect, and no
    in-process assertion would notice until a Windows run.

    Both suites are scanned.  The desktop channel tests are the reason: they
    launched a real ``aether.channel.service`` child with a hand-built
    ``{"PATH": os.environ.get("PATH")}`` environment for months, and because
    that literal was spelled with ``os.environ.get`` rather than
    ``os.path.dirname`` it slipped past the original version of this check --
    which scanned only ``backend/tests``.  A guard that exempts a directory the
    defect actually lived in is not a guard.
    """

    offenders = find_unguarded_environment_sites(
        [BACKEND_ROOT / "tests", BACKEND_ROOT.parent / "apps" / "desktop" / "tests"]
    )
    assert not offenders, (
        "these modules build a child environment without the shared helper, so "
        f"they omit SYSTEMROOT on Windows: {offenders}"
    )


def test_a_module_with_one_unsafe_site_is_still_reported(tmp_path: Path) -> None:
    """A valid construction must not excuse an invalid one in the same module.

    This is the mutation check for the exemption mechanism.  It exists because a
    file-wide exemption would pass this module and miss the second site -- the
    exact failure the per-line judging was introduced to prevent.
    """

    module = tmp_path / "test_mixed_module.py"
    module.write_text(
        "\n".join(
            [
                "import os",
                "from child_env_support import restricted_child_env",
                "",
                "",
                "def good(interpreter: str) -> dict[str, str]:",
                "    return restricted_child_env({}, runtime_dir=interpreter)",
                "",
                "",
                "def bad() -> dict[str, str]:",
                '    return {"PATH": os.environ.get("PATH", "")}',
                "",
            ]
        ),
        encoding="utf-8",
    )

    offenders = find_unguarded_environment_sites([tmp_path])

    assert len(offenders) == 1, (
        "the valid construction must not excuse the invalid one; "
        f"reported: {offenders}"
    )
    assert offenders[0].endswith(":10"), (
        f"the invalid site is the one that must be named; reported: {offenders}"
    )


def test_an_exemption_lapses_when_the_system_root_supply_is_removed(tmp_path: Path) -> None:
    """A justified entry must not survive deletion of what justified it."""

    relative = "backend/tests/test_phase3_controlled_channel.py"
    line = '    env: dict[str, str] = {"PATH": os.environ.get("PATH", "")}'
    assert (relative, line) in JUSTIFIED_EXPLICIT_ENVIRONMENTS, (
        "the exemption this test exercises is gone; update or remove this test"
    )

    without_root = tmp_path / "test_no_root.py"
    without_root.write_text(
        "\n".join([line, '    env["AETHER_X"] = "1"', ""]), encoding="utf-8"
    )
    # Rename so the scan sees the exempted relative path.
    target = tmp_path / "backend" / "tests"
    target.mkdir(parents=True)
    (target / "test_phase3_controlled_channel.py").write_text(
        without_root.read_text(encoding="utf-8"), encoding="utf-8"
    )

    offenders = find_unguarded_environment_sites([target.parent.parent])

    assert offenders, (
        "the site builds an environment with no SYSTEMROOT supply, so its "
        "exemption must not apply"
    )


def test_the_metadata_only_env_keeps_its_isolation(tmp_path: Path) -> None:
    """The campaign environment stays explicit, and still carries its canaries."""

    import test_phase2_metadata_only_launch as module

    # A platform-appropriate synthetic path: the helper stores str(database), so
    # asserting against a hardcoded POSIX literal would compare a Windows path
    # with a POSIX string and fail for a reason unrelated to isolation.
    database = tmp_path / "storage" / "app.sqlite3"
    env = module._campaign_env(database)
    assert env["AETHER_METADATA_ONLY_LAUNCH"] == "1"
    assert env["AETHER_APP_DB"] == str(database)
    assert env["LANG"] == "C.UTF-8"
    assert env["LC_ALL"] == "C.UTF-8"
    if os.name == "nt":
        # Restricting to the interpreter directory alone would drop System32.
        assert env["PATH"].startswith(os.path.dirname(module.PYTHON))
        assert "System32" in env["PATH"]
        assert "SYSTEMROOT" in env
        assert env["WINDIR"] == env["SYSTEMROOT"]
    else:
        assert env["PATH"] == os.path.dirname(module.PYTHON)
        assert "SYSTEMROOT" not in env
    # No ambient state may have entered.
    assert "AETHER_RUN_MODEL_INTEGRATION" not in env
    assert "PYTHONPATH" not in env
