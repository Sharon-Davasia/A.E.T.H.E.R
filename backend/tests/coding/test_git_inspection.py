from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from aether.coding.workspace import (
    EvidenceError,
    RepositoryInspector,
    _communicate_bounded,
    is_protected_relative,
)
from aether.core.resources.path_safety import VolumeInfo, VolumeKind, is_protected_path
from aether.core.resources.registry import ResourceRegistry


class FixedVolume:
    def inspect(self, path: Path) -> VolumeInfo:
        return VolumeInfo("git-fixture-volume", VolumeKind.FIXED)


def git(executable: str, cwd: Path, *args: str) -> None:
    result = subprocess.run([executable, *args], cwd=cwd, capture_output=True, timeout=20)
    assert result.returncode == 0, result.stderr.decode(errors="replace")


def _raw_git(executable: str, cwd: Path, *args: str) -> str:
    """Return raw Git output as text, for fixtures that assert against reality."""
    result = subprocess.run([executable, *args], cwd=cwd, capture_output=True, timeout=20)
    assert result.returncode == 0, result.stderr.decode(errors="replace")
    return result.stdout.decode("utf-8", errors="replace")


def _status_paths(executable: str, cwd: Path) -> set[str]:
    """Parse NUL-delimited ``git status --porcelain=v1 -z`` into exact paths.

    Parsed rather than substring-matched: with substring matching a single entry
    can satisfy several intended-path assertions at once, which is how a fixture
    with aliased paths still appears to cover every case. The format is
    ``XY <path>\0`` and, because the fixtures never rename, no extra record
    follows.
    """
    raw = subprocess.run(
        [executable, "status", "--porcelain=v1", "-z", "--no-renames"],
        cwd=cwd,
        capture_output=True,
        timeout=20,
    )
    assert raw.returncode == 0, raw.stderr.decode(errors="replace")
    paths: set[str] = set()
    for record in raw.stdout.split(b"\0"):
        if not record:
            continue
        assert len(record) >= 4, f"malformed status record: {record!r}"
        paths.add(os.fsdecode(record[3:]))
    return paths


def _diff_name_paths(executable: str, cwd: Path) -> set[str]:
    """Parse NUL-delimited ``git diff HEAD --name-only -z`` into exact paths."""
    raw = subprocess.run(
        [executable, "diff", "HEAD", "--name-only", "-z", "--no-renames"],
        cwd=cwd,
        capture_output=True,
        timeout=20,
    )
    assert raw.returncode == 0, raw.stderr.decode(errors="replace")
    return {os.fsdecode(record) for record in raw.stdout.split(b"\0") if record}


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
    git(executable, repo, "init", "-q")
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
        _WINDOWS_LOCAL_CONFIG + f"[diff]\n\texternal = {helper}\n[core]\n\tpager = {helper}\n",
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
def test_secret_filtering_hides_protected_filenames_and_canaries(
    tmp_path: Path,
) -> None:
    """Secret filtering must hide protected names whatever their capitalization.

    Two defects in the earlier version of this test are corrected here.

    **Case aliasing.** ``Credentials.json`` and ``credentials.json`` were created
    in the same directory, as were ``Secrets.json`` and ``secrets.json``. On a
    case-insensitive filesystem -- which is the default on Windows, and which
    this test must not require anyone to change -- each pair is one physical
    file, so the second write silently overwrote the first canary. The variants
    now live in distinct directories and the test asserts that every intended
    path stays distinct after casefolding, so the fixture cannot quietly collapse
    on one platform while appearing complete on another.

    **Vacuous non-vacuity checks.** The raw Git assertions used casefolded
    substring membership, so a single entry could satisfy several intended path
    assertions at once. Git output is now parsed into exact relative path sets.
    """
    executable = str(Path(shutil.which("git") or "git").resolve())
    repo = tmp_path / "project"
    _seeded_repository(executable, repo)

    # A distinct byte canary per file, so a leak is attributable to one path
    # rather than merely "some secret-looking text appeared".
    protected: dict[str, str] = {
        "Credentials.json": "canary-credentials-upper",
        "lower/credentials.json": "canary-credentials-lower",
        "Secrets.json": "canary-secrets-upper",
        "lower/secrets.json": "canary-secrets-lower",
        "MiXeD.Env": "canary-mixed-env",
        "PRIVATE.Key": "canary-private-key",
        "API_Token.txt": "canary-api-token",
        "config/credentials.json": "canary-nested-credentials",
        "config/deep/secrets.json": "canary-deep-secrets",
        "credentials/nested/deeper.txt": "canary-protected-parent",
    }
    legit = "src.py"
    legit_canary = "canary-legitimate-source"

    # 1. The fixture must not collapse on a case-insensitive filesystem. Assert it
    #    rather than trust the layout: a future edit that reintroduces a colliding
    #    pair fails here instead of silently weakening the test on Windows.
    folded_paths = [name.casefold() for name in protected]
    assert len(set(folded_paths)) == len(folded_paths), (
        "fixture defect: two protected paths alias after casefolding, so on a "
        "case-insensitive filesystem one write would overwrite another"
    )

    for name, canary in protected.items():
        target = repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(f"value = '{canary}'\n".encode())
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
        "mixed-case protected fixtures",
    )

    # 2. Modify every protected file *and* the legitimate file.
    for name, canary in protected.items():
        (repo / name).write_bytes(f"value = '{canary}-rotated'\n".encode())
    (repo / legit).write_bytes(f"value = '{legit_canary}'\n".encode())
    _write_local_config(repo, _WINDOWS_LOCAL_CONFIG)

    # 3. Prove the raw working tree really contains every intended change, by
    #    exact path -- not by substring, which would let one entry satisfy
    #    several assertions.
    raw_status_paths = _status_paths(executable, repo)
    raw_diff_paths = _diff_name_paths(executable, repo)
    for name in protected:
        assert name in raw_status_paths, f"fixture defect: {name} not changed in raw status"
        assert name in raw_diff_paths, f"fixture defect: {name} not changed in raw diff"
    assert legit in raw_status_paths and legit in raw_diff_paths

    # 4. The unfiltered diff must really carry every protected canary, so the
    #    exclusion assertions below are not vacuously satisfied by content that
    #    was never present in the first place.
    raw_patch = _raw_git(executable, repo, "diff", "HEAD", "--no-color", "--unified=0")
    for name, canary in protected.items():
        assert canary in raw_patch, f"fixture defect: {name} original canary absent"
        assert f"{canary}-rotated" in raw_patch, f"fixture defect: {name} rotated canary absent"
    assert legit_canary in raw_patch, "fixture defect: legitimate canary absent from raw diff"

    inspector = make_inspector(repo)
    status = inspector.status()
    diff = inspector.diff()

    # 5. Successful Git return codes.
    assert status.return_code == 0
    assert diff.return_code == 0

    # 6/7. No protected filename or canary survives filtering.
    status_text = status.stdout.casefold()
    diff_text = diff.stdout.casefold()
    for name in protected:
        assert name.casefold() not in status_text, f"{name} leaked into status"
        assert name.casefold() not in diff_text, f"{name} leaked into diff"
    for name, canary in protected.items():
        for probe in (canary, f"{canary}-rotated"):
            assert probe.casefold() not in status_text, f"{name} canary leaked into status"
            assert probe.casefold() not in diff_text, f"{name} canary leaked into diff"

    # 8/9. The legitimate change is still visible: filtering must not hide
    #      ordinary source files along with the protected ones.
    #
    #      ``diff()`` filters paths first and then requests patch content only
    #      for the paths that survived, so a legitimate canary appearing in the
    #      diff is expected -- and is precisely why the protected-file canary
    #      assertions above are meaningful rather than vacuous.
    assert legit in status_text, "legitimate source file was filtered out of status"
    assert legit in diff_text, "legitimate source file was filtered out of diff"
    assert legit_canary.casefold() in diff_text, (
        "diff content for an allowed path should be present; if it is not, the "
        "protected-canary assertions are not proving anything"
    )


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


def test_protected_predicate_denies_credentials_and_secrets_without_git() -> None:
    """Direct predicate coverage, independent of Git availability and state.

    The disclosure this guards against is a property of the predicate: both
    ``status`` and ``diff`` route through it. Asserting it here means the
    protection is covered even on a host without Git, and even when no file
    happens to be modified, so this test carries no ``skipif``.
    """
    # The defect: singular-token matching missed the plural filenames the
    # authoritative policy names explicitly. Both spellings, every casing.
    for name in (
        "credentials.json",
        "Credentials.json",
        "CREDENTIALS.JSON",
        "secrets.json",
        "Secrets.json",
        "SECRETS.JSON",
    ):
        assert is_protected_relative(name), f"{name} is not protected"
        assert is_protected_path(Path(name)), f"{name} not protected by authoritative policy"

    # Nested protected names, where the final component is the protected one.
    for name in (
        "config/credentials.json",
        "config/deep/secrets.json",
        "lower/credentials.json",
        "lower/secrets.json",
    ):
        assert is_protected_relative(name), f"{name} is not protected"

    # The Git predicate normalizes Windows separators before composing the
    # authoritative policy, so a backslash-separated relative path is protected
    # even though ``Path`` on this host would not split on a backslash.
    assert is_protected_relative("nested\\Credentials.json")
    assert is_protected_relative("config\\deep\\secrets.json")
    assert is_protected_relative("config\\deep\\ordinary.py") is False

    # A protected *parent directory* must protect its children even when the
    # basename is innocuous. These are the cases that distinguish testing the
    # whole path from testing only its final component.
    for name in (
        "credentials/token.txt",
        "credentials/nested/deeper.txt",
        ".aws/profile",
        ".ssh/known_hosts_backup",
        ".gnupg/whatever.txt",
    ):
        assert is_protected_path(Path(name)), f"{name} not protected by whole-path policy"
        assert is_protected_relative(name), f"{name} not protected by the Git predicate"
        assert not is_protected_path(Path(Path(name).name)), (
            f"{name} protects only by its parent, so it is a real whole-path case"
        )

    # Existing Git-specific restrictions must survive composition.
    for name in (
        ".env.local",
        "MiXeD.Env",
        "API_Token.txt",
        "config/private.key",
        "id_rsa",
        "../outside.py",
        "src/.git/config",
    ):
        assert is_protected_relative(name), f"regressed: {name} no longer protected"

    # ``.gitmodules`` is refused by the repository preflight as an unsupported
    # layout, not by this predicate; that path is covered by the fail-closed
    # tests above. Asserting it here would be asserting the wrong mechanism.

    # Ordinary paths stay visible.
    for name in ("src.py", "src/ordinary.py", "tests/test_app.py", "README.md"):
        assert not is_protected_relative(name), f"{name} incorrectly protected"
