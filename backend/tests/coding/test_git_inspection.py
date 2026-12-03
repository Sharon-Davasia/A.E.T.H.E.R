from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from aether.coding.workspace import EvidenceError, RepositoryInspector, _communicate_bounded
from aether.core.resources.path_safety import VolumeInfo, VolumeKind
from aether.core.resources.registry import ResourceRegistry


class FixedVolume:
    def inspect(self, path: Path) -> VolumeInfo:
        return VolumeInfo("git-fixture-volume", VolumeKind.FIXED)


def git(executable: str, cwd: Path, *args: str) -> None:
    result = subprocess.run([executable, *args], cwd=cwd, capture_output=True, timeout=20)
    assert result.returncode == 0, result.stderr.decode(errors="replace")


def make_inspector(repo: Path) -> RepositoryInspector:
    executable = str(Path(shutil.which("git") or "git").resolve())
    registry = ResourceRegistry(volume_inspector=FixedVolume(), windows_semantics=False)
    root = registry.register_root(
        "git-fixture", repo, allowed_capabilities=frozenset({"coding.inspect.repository"})
    )
    return RepositoryInspector(registry=registry, root_id=root.root_id, executable=executable)


@pytest.mark.skipif(
    shutil.which("git") is None, reason="Git executable unavailable in this environment"
)
def test_git_status_diff_are_root_bound_and_secret_filtered(tmp_path: Path) -> None:
    executable = str(Path(shutil.which("git") or "git").resolve())
    repo = tmp_path / "project"
    repo.mkdir()
    git(executable, repo, "init", "-q")
    source = repo / "src.py"
    secret = repo / ".env.local"
    source.write_text("answer = 41\n", encoding="utf-8")
    secret.write_text("TOKEN=synthetic-secret\n", encoding="utf-8")
    git(executable, repo, "add", "src.py", ".env.local")
    git(
        executable,
        repo,
        "-c",
        "user.name=Fixture",
        "-c",
        "user.email=fixture@example.invalid",
        "commit",
        "-qm",
        "baseline",
    )
    source.write_text("answer = 42\n", encoding="utf-8")
    secret.write_text("TOKEN=updated-secret\n", encoding="utf-8")
    (repo / "untracked.py").write_text("value = True\n", encoding="utf-8")
    inspector = make_inspector(repo)
    status = inspector.status()
    diff = inspector.diff()
    assert status.return_code == 0
    assert "src.py" in status.stdout and "untracked.py" in status.stdout
    assert ".env.local" not in status.stdout
    assert diff.return_code == 0
    assert "answer = 42" in diff.stdout
    assert "updated-secret" not in diff.stdout
    assert ".env.local" not in diff.stdout
    assert len(status.executable_sha256) == 64


def test_git_inspector_requires_per_root_coding_capability(tmp_path: Path) -> None:
    repo = tmp_path / "project"
    repo.mkdir()
    registry = ResourceRegistry(volume_inspector=FixedVolume(), windows_semantics=False)
    root = registry.register_root(
        "read-only", repo, allowed_capabilities=frozenset({"fs.read_file"})
    )
    inspector = RepositoryInspector(
        registry=registry, root_id=root.root_id, executable=shutil.which("git")
    )
    with pytest.raises(EvidenceError, match="capability_outside_root_scope"):
        inspector.status()


def test_git_executable_hash_pin_is_rechecked(tmp_path: Path) -> None:
    executable = shutil.which("git")
    if executable is None:
        pytest.skip("Git executable unavailable in this environment")
    repo = tmp_path / "project"
    repo.mkdir()
    registry = ResourceRegistry(volume_inspector=FixedVolume(), windows_semantics=False)
    root = registry.register_root(
        "git-fixture", repo, allowed_capabilities=frozenset({"coding.inspect.repository"})
    )
    inspector = RepositoryInspector(
        registry=registry,
        root_id=root.root_id,
        executable=executable,
        executable_sha256="0" * 64,
    )
    with pytest.raises(EvidenceError, match="git_executable_hash_mismatch"):
        inspector.status()


@pytest.mark.skipif(shutil.which("git") is None, reason="Git executable unavailable")
def test_repository_config_attributes_alternates_and_submodules_fail_closed(tmp_path: Path) -> None:
    executable = str(Path(shutil.which("git") or "git").resolve())
    repo = tmp_path / "project"
    repo.mkdir()
    git(executable, repo, "init", "-q")
    helper_marker = tmp_path / "helper-ran"
    helper = tmp_path / "external-diff.sh"
    helper.write_text(f"#!/bin/sh\nprintf ran > '{helper_marker}'\\n", encoding="utf-8")
    helper.chmod(0o700)
    git(executable, repo, "config", "diff.external", str(helper))
    inspector = make_inspector(repo)
    with pytest.raises(EvidenceError, match="repository_configuration_unsupported"):
        inspector.status()
    assert not helper_marker.exists()

    git(executable, repo, "config", "--unset", "diff.external")
    (repo / ".gitattributes").write_text("*.txt filter=untrusted\n", encoding="utf-8")
    with pytest.raises(EvidenceError, match="repository_attributes_unsupported"):
        inspector.status()
    (repo / ".gitattributes").unlink()

    alternates = repo / ".git" / "objects" / "info" / "alternates"
    alternates.parent.mkdir(parents=True, exist_ok=True)
    alternates.write_text(str(tmp_path / "outside-objects") + "\n", encoding="utf-8")
    with pytest.raises(EvidenceError, match="repository_layout_unsupported"):
        inspector.status()
    alternates.unlink()

    nested = repo / "vendor" / "nested"
    nested.mkdir(parents=True)
    (nested / ".git").write_text("gitdir: ../../.git/modules/nested\n", encoding="utf-8")
    with pytest.raises(EvidenceError, match="repository_layout_unsupported"):
        inspector.status()


@pytest.mark.skipif(
    sys.platform == "win32", reason="POSIX process groups provide the cleanup assertion"
)
def test_git_bounded_worker_stops_overflow_timeout_and_descendant_pipes() -> None:
    overflowing = subprocess.Popen(
        [sys.executable, "-c", "import sys; sys.stdout.write('x' * 1000000); sys.stdout.flush()"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    with pytest.raises(EvidenceError, match="git_output_too_large"):
        _communicate_bounded(overflowing, 4096, 5)
    assert overflowing.poll() is not None

    sleeping = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    with pytest.raises(EvidenceError, match="git_timeout"):
        _communicate_bounded(sleeping, 4096, 0.1)
    assert sleeping.poll() is not None

    child_script = (
        "import subprocess,sys,time; "
        "subprocess.Popen([sys.executable,'-c','import time;time.sleep(30)']); "
        "print('parent-started',flush=True); time.sleep(30)"
    )
    parent = subprocess.Popen(
        [sys.executable, "-c", child_script],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    with pytest.raises(EvidenceError, match="git_timeout"):
        _communicate_bounded(parent, 4096, 0.2)
    assert parent.poll() is not None
