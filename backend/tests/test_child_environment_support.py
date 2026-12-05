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


def test_explicit_overrides_win_over_the_helper_defaults() -> None:
    """A caller that pins PATH deliberately must not be overridden."""

    custom = "/nonexistent/interpreter/bin"
    env = restricted_child_env({"AETHER_APP_DB": "/tmp/example/app.sqlite3"}, path=custom)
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


def test_implausible_system_root_is_refused() -> None:
    """A path that is not a directory is rejected rather than passed through."""

    with pytest.raises(ChildEnvironmentError, match="is not a directory"):
        windows_system_environment_for(
            {"SYSTEMROOT": "/definitely/not/a/real/directory"}
        )


def test_windows_variable_construction_from_a_real_root() -> None:
    """Given a real directory, the Windows mapping is complete and closed.

    ``sys.prefix`` supplies a genuine directory, so provenance validation
    passes and the *shape* can be asserted on any platform. This does not claim the
    child would start on Windows -- it checks keys, not execution.
    """

    root = Path(sys.prefix)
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


def test_windir_is_accepted_when_systemroot_is_absent() -> None:
    """Windows sets both; a replacement environment may supply either spelling."""

    root = Path(sys.prefix)
    system = windows_system_environment_for({"WINDIR": str(root)})
    assert system["SYSTEMROOT"] == str(root)


def test_every_replacement_environment_site_is_covered() -> None:
    """The concrete call sites must not rebuild an environment by hand.

    This is a content assertion over the suite rather than a behavioural one,
    because the failure mode is *omission*: a new test that hand-builds
    ``{"PATH": ...}`` on Windows reintroduces exactly this defect, and no
    in-process assertion would notice until a Windows run. The check is narrow:
    it looks for the hand-built base literal, not for the helper's name.
    """

    # Judged per line, not per file. A file-wide "does it mention the helper
    # anywhere" test is defeated by the helper appearing once in a module that
    # also hand-builds an environment elsewhere -- which is exactly how the
    # original omission survived in a module that already called the helper.
    offenders: list[str] = []
    for path in sorted((BACKEND_ROOT / "tests").rglob("test_*.py")):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if '"PATH": os.path.dirname' in line and "path=os.path.dirname" not in line:
                offenders.append(f"{path.relative_to(BACKEND_ROOT)}:{number}")
    assert not offenders, (
        "these modules build a child environment without the shared helper, so "
        f"they omit SYSTEMROOT on Windows: {offenders}"
    )


def test_the_metadata_only_env_keeps_its_isolation() -> None:
    """The campaign environment stays explicit, and still carries its canaries."""

    import test_phase2_metadata_only_launch as module

    env = module._campaign_env(Path("/tmp/example/storage/app.sqlite3"))
    assert env["AETHER_METADATA_ONLY_LAUNCH"] == "1"
    assert env["AETHER_APP_DB"] == "/tmp/example/storage/app.sqlite3"
    assert env["LANG"] == "C.UTF-8"
    assert env["LC_ALL"] == "C.UTF-8"
    assert env["PATH"] == os.path.dirname(module.PYTHON)
    # No ambient state may have entered.
    assert "AETHER_RUN_MODEL_INTEGRATION" not in env
    assert "PYTHONPATH" not in env
