"""Workspace evidence validation and bounded read-only repository inspection.

The extension supplies editor/workspace/diagnostics evidence; the backend
validates it, applies privacy gates and refuses resources whose identity or
authority cannot be established. Repository inspection is performed here, in
the trusted backend, by a *fixed-argument* Git invocation with a verified
executable identity, side-effect paths disabled and bounded output. It is not a
sandbox: Git can still read repository content, and the output is untrusted
data.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import IO
from urllib.parse import unquote, urlparse
from uuid import UUID

from pydantic import ValidationError

from aether.coding.contracts import WorkspaceContextEvidence, WorkspaceContextInbound
from aether.coding.git_runtime import ApprovedGitRuntime
from aether.core.resources.path_safety import (
    PathSafetyError,
    is_protected_path,
    reject_reparse_components,
)
from aether.core.resources.registry import RegisteredRoot, ResourceRegistry, ResourceRegistryError

GIT_BASENAMES = frozenset({"git", "git.exe"})
_MAX_GIT_OUTPUT = 262_144
_MAX_GIT_ENTRIES = 500
_SECRET_NAME = re.compile(
    r"(?:^|[._-])(?:env|key|secret|token|credential|password)(?:[._-]|$)", re.I
)
#: Well-known private-material names that carry no separator for the pattern
#: above to key on (SSH keys, PKCS#12 bundles, age/GPG secret keys, keystores).
_SECRET_PREFIXES = ("id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", "key-", "secring")
_SECRET_SUFFIXES = (".kdbx", ".jks", ".keystore", ".ppk", ".agekey", ".gpg")
#: Directories that only ever hold credentials or signing material.
_SECRET_DIRECTORIES = frozenset({".ssh", ".gnupg", ".aws", ".azure", ".config/gcloud"})


class EvidenceError(Exception):
    """Evidence is unsupported, ambiguous or outside authority."""

    def __init__(self, reason_code: str, message: str) -> None:
        self.reason_code = reason_code
        super().__init__(f"{reason_code}: {message}")


def validate_workspace_evidence(
    raw: object, *, registry: ResourceRegistry | None = None
) -> WorkspaceContextEvidence:
    """Validate evidence and resolve each root/editor under exact registered scope.

    Without a registry, the caller must already have supplied a registered
    active_resource_id; URI strings alone never grant authority. When a
    registry is provided, every folder URI must exactly identify a distinct
    registered root, and the active file must resolve inside exactly one root
    named in this evidence. The resource id is re-derived by the registry.
    """

    try:
        inbound = WorkspaceContextInbound.model_validate(raw)
    except ValidationError as exc:
        raise EvidenceError("evidence_invalid", "the context evidence violates its schema") from exc
    # Inbound schema intentionally has no workspace_id field. The only domain
    # WorkspaceContextEvidence object is constructed below after registry
    # resolution, so client data cannot name its own authority.
    evidence = inbound
    if registry is None:
        raise EvidenceError(
            "resource_registry_required", "workspace evidence requires the authoritative registry"
        )
    if evidence.data_class.value == "SECRET":
        raise EvidenceError("secret_evidence_denied", "SECRET evidence is never accepted")
    if not evidence.workspace_folders:
        raise EvidenceError("workspace_unknown", "no workspace folder could be established")
    folder_paths = [
        _uri_path(folder, kind="workspace folder") for folder in evidence.workspace_folders
    ]
    if len({str(path) for path in folder_paths}) != len(folder_paths):
        raise EvidenceError(
            "ambiguous_workspace", "the workspace contains duplicate root identities"
        )
    roots: list[RegisteredRoot] = []
    if registry is not None:
        for path in folder_paths:
            matching = [root for root in registry.known_roots() if root.canonical_root == path]
            if len(matching) != 1:
                raise EvidenceError(
                    "workspace_root_unregistered_or_ambiguous",
                    "each workspace folder must match exactly one registered root",
                )
            roots.append(matching[0])
    if evidence.active_editor_uri is not None:
        editor_path = _uri_path(evidence.active_editor_uri, kind="active editor")
        if registry is None:
            if evidence.active_resource_id is None:
                raise EvidenceError(
                    "ambiguous_editor_identity",
                    "an active editor URI without a registry-issued resource identity is ambiguous",
                )
        else:
            matches = [
                root
                for root in roots
                if _is_within(editor_path, root.canonical_root)
                and editor_path != root.canonical_root
            ]
            if len(matches) != 1:
                raise EvidenceError(
                    "ambiguous_editor_identity",
                    "the editor must resolve inside exactly one explicitly registered workspace root",
                )
            root = matches[0]
            relative = editor_path.relative_to(root.canonical_root).as_posix()
            try:
                resolved = registry.resolve(root.root_id, relative)
                registry.authorize_ref(resolved.ref, "fs.read_file")
            except ResourceRegistryError as exc:
                raise EvidenceError(
                    exc.reason_code, "the active editor is outside the registered read scope"
                ) from exc
            if (
                evidence.active_resource_id is not None
                and evidence.active_resource_id != resolved.ref.resource_id
            ):
                raise EvidenceError(
                    "resource_identity_mismatch",
                    "the extension resource identity differs from the registry-issued identity",
                )
            evidence = evidence.model_copy(update={"active_resource_id": resolved.ref.resource_id})
    elif evidence.active_resource_id is not None:
        raise EvidenceError(
            "active_resource_without_editor",
            "a resource identity cannot appear without its editor URI",
        )
    if evidence.buffer_sha256 is not None and evidence.source_text is not None:
        source_hash = hashlib.sha256(evidence.source_text.encode("utf-8")).hexdigest()
        # A truncated excerpt is not the whole-document hash. Only compare when
        # the extension supplied the complete buffer and marked it untruncated.
        if not evidence.source_truncated and source_hash != evidence.buffer_sha256:
            raise EvidenceError(
                "buffer_hash_mismatch", "the supplied buffer differs from its claimed hash"
            )
    for item in evidence.git_status:
        if is_protected_relative(item.path):
            raise EvidenceError("protected_repository_path", "a Git path is protected")
    try:
        return WorkspaceContextEvidence.model_validate(
            {**evidence.model_dump(mode="python"), "workspace_id": _workspace_identity(roots)}
        )
    except ValidationError as exc:
        raise EvidenceError(
            "evidence_invalid", "the derived workspace evidence is invalid"
        ) from exc


def _workspace_identity(roots: list[RegisteredRoot]) -> str:
    root_ids = sorted(str(root.root_id) for root in roots)
    digest = hashlib.sha256("\n".join(root_ids).encode("ascii")).hexdigest()
    return f"workspace:{digest[:32]}"


def _uri_path(uri: str, *, kind: str) -> Path:
    if not isinstance(uri, str) or len(uri) > 1_000:
        raise EvidenceError("unsupported_uri", f"the {kind} URI is malformed")
    parsed = urlparse(uri)
    if parsed.scheme in {"untitled", "vscode-remote"}:
        raise EvidenceError("unsupported_uri", f"the {kind} URI has no supported local identity")
    if parsed.scheme != "file" or parsed.netloc not in {"", "localhost"}:
        raise EvidenceError("unsupported_uri", f"the {kind} must be a local file URI")
    raw_path = unquote(parsed.path)
    if os.name == "nt" and re.match(r"^/[A-Za-z]:/", raw_path):
        raw_path = raw_path[1:].replace("/", "\\")
    path = Path(raw_path)
    if not path.is_absolute():
        raise EvidenceError("unsupported_uri", f"the {kind} URI is not absolute")
    try:
        reject_reparse_components(path)
        path = path.resolve(strict=True)
    except (OSError, PathSafetyError) as exc:
        raise EvidenceError(
            "resource_unavailable", f"the {kind} path cannot be resolved safely"
        ) from exc
    if is_protected_path(path):
        raise EvidenceError("protected_resource", f"the {kind} path is protected")
    return path


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def is_protected_relative(relative: str) -> bool:
    """Reject protected or secret-bearing repository-relative paths."""

    if not relative or len(relative) > 512 or "\x00" in relative:
        return True
    parts = re.split(r"[\\/]", relative)
    if any(part in {"", ".", ".."} for part in parts):
        return True
    if any(part.casefold() in {".git", ".svn", ".hg", "node_modules", ".venv"} for part in parts):
        return True
    if any(_SECRET_NAME.search(part) for part in parts):
        return True
    if any(part.casefold().startswith(".env") for part in parts):
        return True
    # Private key / keystore material named without a separator the pattern
    # above can key on. Failing closed here matters more than completeness:
    # a false positive only hides one file from review, a false negative
    # discloses a credential.
    if any(part.casefold().startswith(_SECRET_PREFIXES) for part in parts):
        return True
    if any(part.casefold().endswith(_SECRET_SUFFIXES) for part in parts):
        return True
    if any(part.casefold() in _SECRET_DIRECTORIES for part in parts):
        return True
    if Path(relative).suffix.casefold() in {".pem", ".p12", ".pfx", ".key", ".kdbx"}:
        return True
    # The rules above are Git-specific and deliberately narrower than the
    # repository's authoritative protected-path policy: they key on secret-ish
    # tokens in a name rather than on an exact protected filename. That left
    # ``credentials.json`` and ``secrets.json`` unprotected here even though
    # ``aether.core.resources.path_safety.is_protected_path`` names them
    # explicitly -- and both ``status`` and ``diff`` rely on this predicate, so
    # the same gap would have disclosed both a path and its content.
    #
    # The authoritative policy is therefore composed in rather than duplicated:
    # a path is protected if either policy says so. Composition can only widen
    # this predicate, never narrow it, so every existing Git-specific refusal
    # above still applies. The whole relative path and each of its trailing
    # sub-paths are tested, so a nested protected name is caught by the policy
    # that keys on the final component (``config/credentials.json``).
    #
    # ``parts`` is already split on both separators above, so a Windows-style
    # relative path normalizes identically here.
    return any(is_protected_path(Path(*parts[index:])) for index in range(len(parts)))


@dataclass(frozen=True, slots=True)
class GitResult:
    """Bounded, structured Git evidence. Content is untrusted source data."""

    executable_sha256: str
    return_code: int
    stdout: str
    stderr: str
    truncated: bool
    duration_ms: int


def _snapshot_git_member(parts: tuple[str, ...]) -> bool:
    if len(parts) == 1:
        return parts[0] in {"HEAD", "index", "packed-refs", "refs", "objects"}
    if parts[0] == "refs":
        return parts[1] in {"heads", "tags", "remotes"} and all(
            re.fullmatch(r"[\w.-]+", part)
            and not part.startswith(".")
            and not part.endswith(".lock")
            for part in parts[2:]
        )
    if parts[0] != "objects":
        return False
    if parts[1] == "pack":
        return len(parts) == 2 or (
            len(parts) == 3
            and re.fullmatch(r"pack-[a-f0-9]{40}\.(?:idx|pack)", parts[2]) is not None
        )
    return re.fullmatch(r"[a-f0-9]{2}", parts[1]) is not None and (
        len(parts) == 2 or (len(parts) == 3 and re.fullmatch(r"[a-f0-9]{38}", parts[2]) is not None)
    )


class RepositoryInspector:
    """Fixed-argument Git inspection bound to one registered workspace root.

    This deliberately avoids repository/user/system config, external diff and
    textconv helpers, pagers, fsmonitor, optional index writes and hooks. It
    hashes the Git executable and caps child output while reading it. It remains
    read-only evidence, not a sandbox; repository content is untrusted.
    """

    def __init__(
        self,
        *,
        registry: ResourceRegistry,
        root_id: UUID,
        executable: str | None = None,
        executable_sha256: str | None = None,
        approved_runtime: ApprovedGitRuntime | None = None,
        timeout_seconds: float = 10.0,
        max_output_bytes: int = _MAX_GIT_OUTPUT,
        max_entries: int = _MAX_GIT_ENTRIES,
    ) -> None:
        if not 0.1 <= timeout_seconds <= 30:
            raise ValueError("Git timeout is outside policy")
        if not 1 <= max_output_bytes <= _MAX_GIT_OUTPUT or not 1 <= max_entries <= _MAX_GIT_ENTRIES:
            raise ValueError("Git inspection output limits are outside policy")
        self._registry = registry
        self._root_id = root_id
        self._approved_runtime = approved_runtime
        if approved_runtime is not None and (
            executable is not None or executable_sha256 is not None
        ):
            raise ValueError("approved Git runtime cannot be overridden")
        self._executable = None if approved_runtime else self._resolve_executable(executable)
        self._expected_sha256 = executable_sha256
        self._timeout = timeout_seconds
        self._max_output = max_output_bytes
        self._max_entries = max_entries

    @staticmethod
    def _resolve_executable(explicit: str | None) -> str:
        if explicit is not None:
            path = Path(explicit)
            if not path.is_absolute() or path.name.casefold() not in GIT_BASENAMES:
                raise EvidenceError("git_executable_unverified", "the Git path is not absolute")
            if not path.is_file():
                raise EvidenceError("git_executable_unverified", "the Git path is not a file")
            return str(path.resolve())
        found = shutil.which("git")
        if found is None:
            raise EvidenceError("git_unavailable", "no verified Git executable is available")
        path = Path(found).resolve()
        if path.name.casefold() not in GIT_BASENAMES:
            raise EvidenceError(
                "git_executable_unverified", "the resolved Git executable name is invalid"
            )
        return str(path)

    def _repository(self) -> Path:
        try:
            root = self._registry.root_by_id(self._root_id)
            if "coding.inspect.repository" not in root.allowed_capabilities:
                raise EvidenceError(
                    "capability_outside_root_scope",
                    "Git inspection is not authorized for this workspace root",
                )
            resource = self._registry.resolve(root.root_id, "")
            authorized = self._registry.authorize_ref(resource.ref, "coding.inspect.repository")
        except ResourceRegistryError as exc:
            raise EvidenceError(
                exc.reason_code, "the Git root is not currently authorized"
            ) from exc
        repo = authorized.canonical_path
        if not repo.is_dir():
            raise EvidenceError(
                "repository_unavailable", "the registered Git root is not a directory"
            )
        try:
            reject_reparse_components(repo / ".git")
        except PathSafetyError as exc:
            raise EvidenceError(
                "repository_identity_unavailable", "Git metadata is unsafe"
            ) from exc
        git_metadata = repo / ".git"
        if not git_metadata.is_dir() or git_metadata.is_symlink():
            # Worktrees, submodules, gitdir files, bare repositories and
            # reparse-backed metadata are deliberately unsupported here.
            raise EvidenceError(
                "repository_layout_unsupported", "the registered root is not a plain Git worktree"
            )
        if self._approved_runtime is not None:
            return repo  # Approved Git runs only on the private copies made by inspect().
        self._preflight_repository(repo, git_metadata)
        identity, _stderr, _digest, code, _duration = self._run_raw(
            repo, ["rev-parse", "--show-toplevel", "--absolute-git-dir"]
        )
        try:
            top_text, git_dir_text = identity.decode("utf-8", errors="strict").splitlines()
            top = Path(top_text).resolve(strict=True)
            git_dir = Path(git_dir_text).resolve(strict=True)
        except (UnicodeDecodeError, ValueError, OSError) as exc:
            raise EvidenceError(
                "repository_identity_unavailable", "Git returned invalid repository identity"
            ) from exc
        if (
            code != 0
            or top != repo.resolve(strict=True)
            or git_dir != git_metadata.resolve(strict=True)
        ):
            raise EvidenceError(
                "repository_identity_mismatch", "Git resolved outside the selected repository root"
            )
        return repo

    def _preflight_repository(
        self, repo: Path, git_metadata: Path, *, worktree_copy: Path | None = None
    ) -> None:
        """Accept only plain repos whose local metadata cannot select helpers."""
        config = git_metadata / "config"
        try:
            reject_reparse_components(config)
            if config.is_symlink() or not config.is_file() or config.stat().st_size > 65_536:
                raise EvidenceError(
                    "repository_configuration_unsupported",
                    "Git config is not a bounded regular file",
                )
            with config.open("rb") as stream:
                data = stream.read(65_537)
            if len(data) > 65_536:
                raise EvidenceError(
                    "repository_configuration_unsupported", "Git config exceeds its bound"
                )
            lines = data.decode("utf-8").splitlines()
        except (OSError, UnicodeError, PathSafetyError) as exc:
            raise EvidenceError(
                "repository_configuration_unsupported", "Git config cannot be read safely"
            ) from exc
        allowed = {
            "core.filemode",
            "core.logallrefupdates",
            "user.name",
            "user.email",
        }
        # Filesystem-probed settings written by ``git init`` on platforms whose
        # filesystem has different semantics from the ones Git was built to
        # assume. Git detects these and records them; they are inert facts about
        # the local filesystem, not instructions, so a plain repository that was
        # initialised on Windows is still a plain repository.
        #
        # They are accepted only with the exact values Git itself writes for
        # such a filesystem, and only as the *safe* value. Accepting the setting
        # by name with any value would be an unrestricted allowlist: these keys
        # describe filesystem semantics, so a mismatched value would mean Git
        # acting on semantics that do not hold. Nothing here lets a repository
        # select a helper, and every other key stays fail-closed.
        filesystem_probed_safe_values = {
            "core.repositoryformatversion": "0",
            "core.bare": "false",
            "core.symlinks": "false",
            "core.ignorecase": "true",
        }
        section = ""
        for line in lines:
            stripped = line.strip()
            if not stripped or stripped.startswith(("#", ";")):
                continue
            if stripped.startswith("["):
                match = re.fullmatch(r"\[([A-Za-z0-9.-]+)\]", stripped)
                if match is None:
                    raise EvidenceError(
                        "repository_configuration_unsupported",
                        "config includes and subsections are unsupported",
                    )
                section = match.group(1).casefold()
                if section not in {"core", "user"}:
                    raise EvidenceError(
                        "repository_configuration_unsupported",
                        "unsupported local Git config section",
                    )
                continue
            match = re.fullmatch(r"([A-Za-z][A-Za-z0-9.-]*)\s*(?:=\s*(.*))?", stripped)
            if match is None:
                raise EvidenceError(
                    "repository_configuration_unsupported", "Git config syntax is unsupported"
                )
            key = f"{section}.{match.group(1).casefold()}"
            value = match.group(2) or "true"
            bounded = len(value) <= 1_024 and "\\" not in value and "\x00" not in value
            if key in allowed and bounded:
                continue
            # The only keys accepted outside ``allowed`` are the filesystem-probed
            # pair above, and only with their exact safe value. Everything else --
            # including an accepted key carrying a control character or an
            # over-long value -- stays fail-closed.
            if bounded and filesystem_probed_safe_values.get(key) == value.strip().casefold():
                continue
            raise EvidenceError(
                "repository_configuration_unsupported",
                "local Git config may not select executable helpers",
            )
        forbidden_metadata = [
            git_metadata / "config.worktree",
            git_metadata / "commondir",
            git_metadata / "objects" / "info" / "alternates",
            git_metadata / "objects" / "info" / "http-alternates",
            git_metadata / "info" / "attributes",
            repo / ".gitmodules",
        ]
        if any(path.exists() or path.is_symlink() for path in forbidden_metadata):
            raise EvidenceError(
                "repository_layout_unsupported",
                "worktrees, alternates, submodules and info attributes are unsupported",
            )
        pack_dir = git_metadata / "objects" / "pack"
        deadline = time.monotonic() + self._timeout

        try:
            visited = 0
            remaining = 128 * 1024 * 1024
            pending = [repo]
            while pending:
                current = pending.pop()
                reject_reparse_components(current)
                with os.scandir(current) as entries:
                    for entry in entries:
                        visited += 1
                        if visited > 20_000 or time.monotonic() >= deadline:
                            raise EvidenceError(
                                "repository_entry_limit",
                                "repository preflight exceeded its count or time bound",
                            )
                        candidate = Path(entry.path)
                        is_directory = self._check_repository_entry(
                            repo, git_metadata, candidate, pack_dir
                        )
                        if not is_directory and candidate == git_metadata:
                            continue
                        relative = candidate.relative_to(repo)
                        if len(relative.parts) > 24:
                            raise EvidenceError(
                                "repository_depth_limit", "repository path depth is unsupported"
                            )
                        if is_directory:
                            pending.append(candidate)
                        if worktree_copy is None or is_protected_relative(relative.as_posix()):
                            continue
                        target = worktree_copy / relative
                        if is_directory:
                            target.mkdir()
                        else:
                            remaining -= self._copy_snapshot_file(
                                candidate, target, candidate.lstat(), remaining, deadline
                            )
        except (OSError, PathSafetyError) as exc:
            raise EvidenceError(
                "repository_preflight_failed", "repository structure could not be verified"
            ) from exc

    @staticmethod
    def _check_repository_entry(
        repo: Path, metadata: Path, candidate: Path, pack_dir: Path
    ) -> bool:
        folded = candidate.name.casefold()
        if folded == ".git" and candidate.parent == repo and candidate == metadata:
            return False  # Git metadata has its own allowlisted copy and bounds.
        if folded in {".git", ".gitmodules"} or (
            candidate.parent == pack_dir and folded.endswith(".promisor")
        ):
            raise EvidenceError(
                "repository_layout_unsupported",
                "nested repositories and submodules are unsupported",
            )
        if folded == ".gitattributes":
            raise EvidenceError(
                "repository_attributes_unsupported", "repository attributes are unsupported"
            )
        if candidate.is_symlink():
            raise EvidenceError("repository_symlink_unsupported", "symbolic links are unsupported")
        try:
            reject_reparse_components(candidate)
        except PathSafetyError as exc:
            raise EvidenceError(
                "repository_reparse_unsupported",
                "reparse points in the selected checkout are unsupported",
            ) from exc
        return candidate.is_dir()

    def _verify_identity(self) -> str:
        if self._executable is None:
            raise EvidenceError(
                "git_snapshot_required", "approved Git must execute from a private snapshot"
            )
        path = Path(self._executable)
        if (
            not path.is_absolute()
            or path.name.casefold() not in GIT_BASENAMES
            or not path.is_file()
        ):
            raise EvidenceError(
                "git_executable_unverified", "the Git executable identity is invalid"
            )
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if self._expected_sha256 is not None and digest != self._expected_sha256.casefold():
            raise EvidenceError("git_executable_hash_mismatch", "the Git executable hash changed")
        return digest

    def status(self) -> GitResult:
        if self._approved_runtime is not None:
            return self.inspect()[0]
        return self._status(self._repository())

    def _status(self, repo: Path, staged: tuple[Path, str] | None = None) -> GitResult:
        raw, _stderr, digest, code, duration = self._run_raw(
            repo,
            [
                "status",
                "--porcelain=v1",
                "-z",
                "--untracked-files=normal",
                "--no-renames",
                "--ignore-submodules=all",
            ],
            staged=staged,
        )
        entries = raw.split(b"\0")
        safe_lines: list[str] = []
        index = 0
        while index < len(entries) and entries[index]:
            entry = entries[index]
            index += 1
            if len(entry) < 4:
                raise EvidenceError(
                    "git_status_malformed", "Git returned malformed status evidence"
                )
            try:
                status = entry[:2].decode("ascii")
                filename = entry[3:].decode("utf-8")
            except UnicodeError as exc:
                raise EvidenceError(
                    "git_path_encoding_unsupported", "Git path is not supported UTF-8"
                ) from exc
            source = ""
            if "R" in status or "C" in status:
                if index >= len(entries):
                    raise EvidenceError(
                        "git_status_malformed", "Git returned incomplete rename evidence"
                    )
                source = os.fsdecode(entries[index])
                index += 1
            if is_protected_relative(filename) or (source and is_protected_relative(source)):
                continue
            # Porcelain -z can contain literal controls. Review displays those
            # paths quoted so a filename cannot impersonate a separate entry.
            safe_lines.append(
                f"{status} {filename}" if filename.isprintable() else f"{status} {filename!r}"
            )
            if len(safe_lines) > self._max_entries:
                raise EvidenceError("git_entry_limit", "the repository has too many status entries")
        diagnostic = "" if code == 0 else "git_status_failed"
        return GitResult(digest, code, "\n".join(safe_lines), diagnostic, False, duration)

    def diff(self) -> GitResult:
        if self._approved_runtime is not None:
            return self.inspect()[1]
        return self._diff(self._repository())

    def _diff(self, repo: Path, staged: tuple[Path, str] | None = None) -> GitResult:
        names, _name_error, digest, code, duration = self._run_raw(
            repo,
            [
                "diff",
                "HEAD",
                "--name-only",
                "-z",
                "--no-ext-diff",
                "--no-textconv",
                "--no-color",
                "--no-renames",
                "--ignore-submodules=all",
                "--",
            ],
            staged=staged,
        )
        if code != 0:
            return GitResult(digest, code, "", "git_diff_name_list_failed", False, duration)
        paths: list[str] = []
        for raw_name in names.split(b"\0"):
            if not raw_name:
                continue
            try:
                name = raw_name.decode("utf-8", errors="strict")
            except UnicodeDecodeError as exc:
                raise EvidenceError(
                    "git_path_encoding_unsupported", "a Git path is not supported UTF-8"
                ) from exc
            if is_protected_relative(name):
                continue
            paths.append(name)
            if len(paths) > self._max_entries:
                raise EvidenceError("git_entry_limit", "the repository has too many diff entries")
        if not paths:
            return GitResult(digest, 0, "", "", False, duration)
        args = [
            "diff",
            "HEAD",
            "--no-ext-diff",
            "--no-textconv",
            "--no-color",
            "--no-renames",
            "--ignore-submodules=all",
            "--unified=3",
            "--",
        ]
        args.extend(f":(literal){name}" for name in paths)
        diff, _stderr, digest, code, duration = self._run_raw(repo, args, staged=staged)
        try:
            text = diff.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise EvidenceError(
                "git_diff_encoding_unsupported", "Git diff is not supported UTF-8"
            ) from exc
        return GitResult(
            digest,
            code,
            text,
            "" if code == 0 else "git_diff_failed",
            False,
            duration,
        )

    def inspect(self) -> tuple[GitResult, GitResult]:
        """Use one private snapshot for both read-only commands."""
        if self._approved_runtime is None:
            return self.status(), self.diff()
        repository = self._repository()
        parent = Path(tempfile.gettempdir()).resolve(strict=True)
        if parent.is_relative_to(repository):
            raise EvidenceError(
                "git_scratch_outside_scope_required", "Git scratch must be outside the checkout"
            )
        with tempfile.TemporaryDirectory(prefix="aether-git-inspection-", dir=parent) as scratch:
            staging = Path(scratch)
            worktree = staging / "worktree"
            worktree.mkdir()
            git_metadata = repository / ".git"
            self._preflight_repository(repository, git_metadata, worktree_copy=worktree)
            self._stage_git_metadata(git_metadata, staging / "git")
            digest = self._approved_runtime.stage(
                staging / "runtime", deadline=time.monotonic() + self._timeout
            )
            staged = (staging, digest)
            return self._status(worktree, staged), self._diff(worktree, staged)

    def _stage_git_metadata(self, source: Path, destination: Path) -> None:
        """Carry only data Git needs; Git never opens the checkout's live config."""
        destination.mkdir()
        (destination / "config").write_bytes(
            b"[core]\n\trepositoryformatversion = 0\n\tbare = false\n\tfsmonitor = false\n"
            b"\tfilemode = false\n\tsymlinks = false\n\tignoreCase = true\n"
        )
        (destination / "refs").mkdir()
        (destination / "objects").mkdir()
        deadline = time.monotonic() + self._timeout
        remaining = 128 * 1024 * 1024
        visited = 0
        pending = [source]
        while pending:
            directory = pending.pop()
            reject_reparse_components(directory)
            with os.scandir(directory) as entries:
                for entry in entries:
                    visited += 1
                    if visited > 20_000 or time.monotonic() >= deadline:
                        raise EvidenceError(
                            "git_metadata_budget", "Git metadata exceeded the snapshot budget"
                        )
                    path = Path(entry.path)
                    if (
                        path.parent == source / "objects" / "pack"
                        and path.suffix.casefold() == ".promisor"
                    ):
                        raise EvidenceError(
                            "repository_layout_unsupported", "promisor packs are unsupported"
                        )
                    relative = path.relative_to(source)
                    parts = relative.parts
                    if not _snapshot_git_member(parts):
                        continue
                    if len(parts) > 24:
                        raise EvidenceError(
                            "git_metadata_budget",
                            "Git reference depth exceeded the snapshot budget",
                        )
                    reject_reparse_components(path)
                    target = destination / relative
                    info = path.lstat()
                    if stat.S_ISDIR(info.st_mode):
                        target.mkdir(exist_ok=True)
                        pending.append(path)
                        continue
                    remaining -= self._copy_snapshot_file(path, target, info, remaining, deadline)
        if not (destination / "HEAD").is_file():
            raise EvidenceError("git_metadata_head_missing", "Git metadata snapshot has no HEAD")

    @staticmethod
    def _copy_snapshot_file(
        path: Path, target: Path, info: os.stat_result, remaining: int, deadline: float
    ) -> int:
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > remaining:
            raise EvidenceError(
                "git_metadata_budget", "Git metadata identity or size is unsupported"
            )

        def matches(other: os.stat_result) -> bool:
            return (
                os.path.samestat(info, other)
                and other.st_size == info.st_size
                and other.st_mtime_ns == info.st_mtime_ns
                and other.st_nlink == 1
            )

        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        with os.fdopen(os.open(path, flags), "rb") as reader, target.open("xb") as writer:
            reject_reparse_components(path)
            if not matches(path.lstat()):
                raise EvidenceError(
                    "git_snapshot_changed", "the repository changed before snapshot"
                )
            if not matches(os.fstat(reader.fileno())):
                raise EvidenceError(
                    "git_snapshot_changed", "the repository changed before snapshot"
                )
            unread = info.st_size
            while unread:
                if time.monotonic() >= deadline:
                    raise EvidenceError("git_metadata_budget", "Git metadata snapshot timed out")
                block = reader.read(min(unread, 1024 * 1024))
                if not block:
                    raise EvidenceError(
                        "git_snapshot_changed", "the repository changed during snapshot"
                    )
                writer.write(block)
                unread -= len(block)
            reject_reparse_components(path)
            if (
                reader.read(1)
                or not matches(path.lstat())
                or not matches(os.fstat(reader.fileno()))
            ):
                raise EvidenceError(
                    "git_snapshot_changed", "the repository changed during snapshot"
                )
        return info.st_size

    def _run_raw(
        self, repository: Path, subcommand: list[str], *, staged: tuple[Path, str] | None = None
    ) -> tuple[bytes, bytes, str, int, int]:
        if staged is None:
            digest = self._verify_identity()
            executable = self._executable
            cwd = repository
            scope: list[str] = []
        else:
            staging, digest = staged
            cwd = staging / "runtime"
            executable = str(cwd / "git.exe")
            scope = [f"--git-dir={staging / 'git'}", f"--work-tree={repository}"]
        assert executable is not None
        env = {
            "PATH": str(cwd) if staged else os.environ.get("PATH", ""),
            "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_SYSTEM": os.devnull,
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_ATTR_NOSYSTEM": "1",
            "GIT_NO_LAZY_FETCH": "1",
            "GIT_NO_REPLACE_OBJECTS": "1",
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_PAGER": "cat",
            "PAGER": "cat",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_ALLOW_PROTOCOL": "",
            "GIT_PROTOCOL_FROM_USER": "0",
            "GIT_CONFIG_COUNT": "0",
        }
        if staged:
            env.update(
                {"GIT_EXEC_PATH": str(cwd), "HOME": str(staging), "XDG_CONFIG_HOME": str(staging)}
            )
        command = [
            executable,
            *scope,
            "--no-pager",
            "--no-optional-locks",
            "-c",
            "core.fsmonitor=false",
            "-c",
            "core.pager=cat",
            "-c",
            "core.quotepath=false",
            "-c",
            "diff.external=",
            "-c",
            "diff.textconv=",
            "-c",
            "credential.helper=",
            "-c",
            "core.editor=",
            "-c",
            "core.hooksPath=/dev/null" if sys.platform != "win32" else "core.hooksPath=NUL",
            "-c",
            "protocol.allow=never",
            *subcommand,
        ]
        started = datetime.now(UTC)
        try:
            process = subprocess.Popen(
                command,
                cwd=str(cwd),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
                shell=False,
                start_new_session=sys.platform != "win32",
            )
        except OSError as exc:
            raise EvidenceError(
                "git_unavailable", "the verified Git executable could not start"
            ) from exc
        stdout, stderr = _communicate_bounded(process, self._max_output, self._timeout)
        duration = int((datetime.now(UTC) - started).total_seconds() * 1000)
        return (
            stdout,
            stderr,
            digest,
            process.returncode if process.returncode is not None else -1,
            duration,
        )


def _communicate_bounded(
    process: subprocess.Popen[bytes], max_bytes: int, timeout: float
) -> tuple[bytes, bytes]:
    """Drain both pipes concurrently, stop on overflow/deadline, retain bounded bytes."""
    import threading
    import time

    if process.stdout is None or process.stderr is None:
        raise EvidenceError("git_pipe_unavailable", "Git output pipes could not be established")
    chunks: dict[str, bytearray] = {"stdout": bytearray(), "stderr": bytearray()}
    overflow = threading.Event()
    aggregate_lock = threading.Lock()
    aggregate_size = 0

    def drain(name: str, pipe: IO[bytes]) -> None:
        nonlocal aggregate_size
        while True:
            piece = pipe.read(8192)
            if not piece:
                break
            target = chunks[name]
            with aggregate_lock:
                remaining = max_bytes + 1 - aggregate_size
                accepted = piece[: max(0, remaining)]
                aggregate_size += len(piece)
                if accepted:
                    target.extend(accepted)
                if aggregate_size > max_bytes:
                    overflow.set()

    readers = [
        threading.Thread(target=drain, args=("stdout", process.stdout), daemon=True),
        threading.Thread(target=drain, args=("stderr", process.stderr), daemon=True),
    ]
    for reader in readers:
        reader.start()
    deadline = time.monotonic() + timeout
    timed_out = False
    while process.poll() is None:
        if overflow.is_set():
            _terminate_tree(process)
            break
        if time.monotonic() >= deadline:
            timed_out = True
            _terminate_tree(process)
            break
        time.sleep(0.01)
    with contextlib.suppress(subprocess.TimeoutExpired):
        process.wait(timeout=5)
    for reader in readers:
        reader.join(timeout=5)
    if timed_out:
        raise EvidenceError("git_timeout", "the Git inspection exceeded its deadline")
    if overflow.is_set():
        raise EvidenceError("git_output_too_large", "the Git output exceeded the bound")
    if any(reader.is_alive() for reader in readers):
        _terminate_tree(process)
        raise EvidenceError("git_output_drain_timeout", "Git output pipes did not close safely")
    return bytes(chunks["stdout"]), bytes(chunks["stderr"])


def _terminate_tree(process: subprocess.Popen[bytes]) -> None:
    """Terminate the isolated Git process group/tree and verify parent exit."""

    if sys.platform == "win32":
        if process.poll() is not None:
            return
        try:
            process.kill()  # Popen uses the held child handle on Windows.
            process.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise EvidenceError(
                "git_process_termination_unverified", "the owned Git process did not exit"
            ) from exc
        return
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    except PermissionError as exc:
        raise EvidenceError(
            "git_process_termination_denied", "the owned Git process group could not be signalled"
        ) from exc
    with contextlib.suppress(subprocess.TimeoutExpired):
        process.wait(timeout=0.5)
    # The group can outlive its leader if a child inherited either pipe. Send
    # a final group kill even when Popen.poll() already reports leader exit.
    with contextlib.suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)
    with contextlib.suppress(subprocess.TimeoutExpired):
        process.wait(timeout=3)
    if process.poll() is None:
        raise EvidenceError(
            "git_process_termination_unverified", "the owned Git process did not exit"
        )


__all__ = [
    "GIT_BASENAMES",
    "EvidenceError",
    "GitResult",
    "RepositoryInspector",
    "is_protected_relative",
    "validate_workspace_evidence",
]
