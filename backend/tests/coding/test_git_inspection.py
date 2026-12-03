from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from aether.coding.workspace import EvidenceError, RepositoryInspector
from aether.core.resources.path_safety import VolumeInfo, VolumeKind
from aether.core.resources.registry import ResourceRegistry


class FixedVolume:
    def inspect(self, path: Path) -> VolumeInfo:
        return VolumeInfo("git-fixture-volume", VolumeKind.FIXED)


def git(executable: str, cwd: Path, *args: str) -> None:
    result = subprocess.run([executable, *args], cwd=cwd, capture_output=True, timeout=20)
    assert result.returncode == 0, result.stderr.decode(errors="replace")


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
    registry = ResourceRegistry(
        volume_inspector=FixedVolume(),
        windows_semantics=False,
    )
    root = registry.register_root(
        "git-fixture", repo, allowed_capabilities=frozenset({"coding.inspect.repository"})
    )
    inspector = RepositoryInspector(registry=registry, root_id=root.root_id, executable=executable)
    status = inspector.status()
    diff = inspector.diff()
    assert status.return_code == 0
    assert "src.py" in status.stdout and "untracked.py" in status.stdout
    assert ".env.local" not in status.stdout
    assert diff.return_code == 0
    assert "answer = 42" in diff.stdout
    assert "updated-secret" not in diff.stdout
    assert "\.env.local" not in diff.stdout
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
