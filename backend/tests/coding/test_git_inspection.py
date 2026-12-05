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


# --- Windows filesystem-probed configuration ------------------------------
#
# ``git init`` on Windows records filesystem-dependent settings in the local
# configuration. They are inert facts about the filesystem, not instructions,
# so a plain repository initialised there is still a plain repository. These
# tests pin that support to the exact values Git writes and prove that nothing
# else was widened.

#: Exactly the local configuration the owner's preserved Windows repositories
#: contain, byte for byte in the form Git writes it.
_WINDOWS_LOCAL_CONFIG = """[core]
\trepositoryformatversion = 0
\tfilemode = false
\tbare = false
\tlogallrefupdates = true
\tsymlinks = false
\tignorecase = true
"""


def _write_local_config(repo: Path, text: str) -> None:
    (repo / ".git" / "config").write_text(text, encoding="utf-8")


def _seeded_repository(executable: str, repo: Path) -> None:
    repo.mkdir(exist_ok=True)
    git(executable, repo, "init", "-q")
    (repo / "src.py").write_text("answer = 41\n", encoding="utf-8")
    (repo / ".env.local").write_text("TOKEN=synthetic-secret\n", encoding="utf-8")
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
    (repo / "src.py").write_text("answer = 42\n", encoding="utf-8")


@pytest.mark.skipif(
    shutil.which("git") is None, reason="Git executable unavailable in this environment"
)
def test_status_and_diff_accept_the_observed_windows_filesystem_configuration(
    tmp_path: Path,
) -> None:
    """A repository initialised on Windows must be inspectable.

    This is the compatibility correction itself: before it, the two
    filesystem-probed keys made every ordinary Windows repository unsupported.
    """
    executable = str(Path(shutil.which("git") or "git").resolve())
    repo = tmp_path / "project"
    _seeded_repository(executable, repo)
    _write_local_config(repo, _WINDOWS_LOCAL_CONFIG)

    inspector = make_inspector(repo)
    status = inspector.status()
    diff = inspector.diff()

    assert status.return_code == 0
    assert "src.py" in status.stdout
    assert diff.return_code == 0
    assert "src.py" in diff.stdout
    # Secret filtering is unchanged by the configuration that was accepted.
    assert ".env.local" not in status.stdout
    assert ".env.local" not in diff.stdout


@pytest.mark.skipif(
    shutil.which("git") is None, reason="Git executable unavailable in this environment"
)
def test_ordinary_git_init_configuration_remains_supported(tmp_path: Path) -> None:
    repo = tmp_path / "project"
    _seeded_repository(str(Path(shutil.which("git") or "git").resolve()), repo)
    inspector = make_inspector(repo)
    assert inspector.status().return_code == 0


@pytest.mark.parametrize(
    ("key", "value"),
    [
        # The safe value is the only accepted one. These settings describe
        # filesystem semantics, so a value Git never writes for a plain
        # checkout must not be honoured, and must not be silently ignored.
        ("symlinks", "true"),
        ("symlinks", "1"),
        ("symlinks", "yes"),
        ("symlinks", "maybe"),
        ("ignorecase", "false"),
        ("ignorecase", "0"),
        ("ignorecase", "no"),
        ("ignorecase", "TRUE-ish"),
    ],
)
@pytest.mark.skipif(
    shutil.which("git") is None, reason="Git executable unavailable in this environment"
)
def test_unsupported_values_for_filesystem_probed_keys_are_refused(
    tmp_path: Path, key: str, value: str
) -> None:
    repo = tmp_path / "project"
    _seeded_repository(str(Path(shutil.which("git") or "git").resolve()), repo)
    _write_local_config(
        repo,
        _WINDOWS_LOCAL_CONFIG + f"\t{key} = {value}\n",
    )
    with pytest.raises(EvidenceError, match="repository_configuration_unsupported"):
        make_inspector(repo).status()


@pytest.mark.skipif(
    shutil.which("git") is None, reason="Git executable unavailable in this environment"
)
def test_executable_helper_configuration_is_still_refused_when_probed_keys_are_present(
    tmp_path: Path,
) -> None:
    """The accepted keys must not create a path for helper selection."""
    executable = str(Path(shutil.which("git") or "git").resolve())
    repo = tmp_path / "project"
    _seeded_repository(executable, repo)
    marker = tmp_path / "helper-ran"
    helper = tmp_path / "external-diff.sh"
    helper.write_text(f"#!/bin/sh\nprintf ran > '{marker}'\n", encoding="utf-8")
    helper.chmod(0o700)
    _write_local_config(
        repo,
        _WINDOWS_LOCAL_CONFIG
        + f'[diff]\n\texternal = {helper}\n[core]\n\tpager = {helper}\n',
    )
    with pytest.raises(EvidenceError, match="repository_configuration_unsupported"):
        make_inspector(repo).status()
    assert not marker.exists()


@pytest.mark.skipif(
    shutil.which("git") is None, reason="Git executable unavailable in this environment"
)
def test_attributes_alternates_and_nested_repositories_still_fail_closed_with_probed_keys(
    tmp_path: Path,
) -> None:
    executable = str(Path(shutil.which("git") or "git").resolve())
    repo = tmp_path / "project"
    _seeded_repository(executable, repo)
    _write_local_config(repo, _WINDOWS_LOCAL_CONFIG)

    (repo / ".gitattributes").write_text("*.txt filter=untrusted\n", encoding="utf-8")
    with pytest.raises(EvidenceError, match="repository_attributes_unsupported"):
        make_inspector(repo).status()
    (repo / ".gitattributes").unlink()

    alternates = repo / ".git" / "objects" / "info" / "alternates"
    alternates.parent.mkdir(parents=True, exist_ok=True)
    alternates.write_text(str(tmp_path / "outside-objects") + "\n", encoding="utf-8")
    with pytest.raises(EvidenceError, match="repository_layout_unsupported"):
        make_inspector(repo).status()
    alternates.unlink()

    nested = repo / "vendor" / "nested"
    nested.mkdir(parents=True)
    git(executable, nested, "init", "-q")
    with pytest.raises(EvidenceError, match="repository_layout_unsupported"):
        make_inspector(repo).status()


@pytest.mark.skipif(
    shutil.which("git") is None, reason="Git executable unavailable in this environment"
)
def test_secret_filtering_hides_differently_capitalized_protected_names(
    tmp_path: Path,
) -> None:
    """Case-insensitive matching for protected names, matching Git metadata names.

    A repository that declares ``core.ignorecase = true`` may be inspected on a
    filesystem where ``.ENV.local`` and ``.env.local`` are the same file. Secret
    filtering must not depend on the capitalization a checkout happens to use.
    """
    executable = str(Path(shutil.which("git") or "git").resolve())
    repo = tmp_path / "project"
    _seeded_repository(executable, repo)
    for name in ("MiXeD.Env", "PRIVATE.Key", "API_Token.txt", "Credentials.json"):
        (repo / name).write_text("synthetic-secret\n", encoding="utf-8")
    git(executable, repo, "add", "-A")
    git(
        executable,
        repo,
        "-c",
        "user.name=Fixture",
        "-c",
        "user.email=fixture@example.invalid",
        "commit",
        "-qm",
        "mixed-case secrets",
    )
    (repo / "MiXeD.Env").write_text("rotated\n", encoding="utf-8")
    _write_local_config(repo, _WINDOWS_LOCAL_CONFIG)

    inspector = make_inspector(repo)
    status_text = inspector.status().stdout.casefold()
    diff_text = inspector.diff().stdout.casefold()
    for name in ("mixed.env", "private.key", "api_token.txt", "credentials.json"):
        assert name not in status_text, f"{name} leaked into status"
        assert name not in diff_text, f"{name} leaked into diff"


@pytest.mark.skipif(
    shutil.which("git") is None, reason="Git executable unavailable in this environment"
)
def test_git_metadata_names_are_matched_case_insensitively(tmp_path: Path) -> None:
    """Differently-cased Git metadata is the same file on a case-insensitive host.

    Refusals must therefore not be evadable by capitalization. This holds on
    every host because the comparison is folded, not because the local
    filesystem happens to be insensitive.
    """
    executable = str(Path(shutil.which("git") or "git").resolve())
    repo = tmp_path / "project"
    _seeded_repository(executable, repo)
    _write_local_config(repo, _WINDOWS_LOCAL_CONFIG)
    (repo / ".GITMODULES").write_text(
        '[submodule "vendor"]\n\tpath = vendor\n\turl = https://example.invalid/x\n',
        encoding="utf-8",
    )
    with pytest.raises(EvidenceError, match="repository_layout_unsupported"):
        make_inspector(repo).status()


@pytest.mark.skipif(
    shutil.which("git") is None, reason="Git executable unavailable in this environment"
)
def test_actual_symbolic_links_remain_refused_with_probed_keys(tmp_path: Path) -> None:
    executable = str(Path(shutil.which("git") or "git").resolve())
    repo = tmp_path / "project"
    _seeded_repository(executable, repo)
    _write_local_config(repo, _WINDOWS_LOCAL_CONFIG)
    outside = tmp_path / "outside.txt"
    outside.write_text("outside\n", encoding="utf-8")
    link = repo / "link.txt"
    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("this host cannot create symbolic links")
    with pytest.raises(EvidenceError, match="repository_symlink_unsupported"):
        make_inspector(repo).status()
