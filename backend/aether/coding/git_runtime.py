"""Independently approved Windows Git installation for coding inspection."""

from __future__ import annotations

import hashlib
import os
import re
import stat
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from aether.core.resources.path_safety import (
    PathSafetyError,
    VolumeKind,
    inspect_volume,
    reject_reparse_components,
)

_MAX_RUNTIME_BYTES = 256 * 1024 * 1024


class GitRuntimeError(ValueError):
    def __init__(self, reason_code: str) -> None:
        self.reason_code = reason_code
        super().__init__(reason_code)


class RuntimeFile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    name: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._+-]{0,120}\.(?:dll|exe)$")
    size_bytes: int = Field(ge=1, le=_MAX_RUNTIME_BYTES)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class RuntimeManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    schema_version: Literal["aether-coding-git-runtime/1"]
    directory: str = Field(min_length=1, max_length=1024)
    files: tuple[RuntimeFile, ...] = Field(min_length=1, max_length=128)


@dataclass(frozen=True, slots=True)
class ApprovedGitRuntime:
    """Minimal Git executable and DLL directory in owner-controlled storage."""

    directory: Path
    files: tuple[RuntimeFile, ...]
    manifest_sha256: str

    @classmethod
    def load(cls, path: Path, expected_sha256: str, *, repository: Path) -> ApprovedGitRuntime:
        if not path.is_absolute() or not re.fullmatch(r"[a-f0-9]{64}", expected_sha256):
            raise GitRuntimeError("git_approved_identity_invalid")
        try:
            reject_reparse_components(path)
            if (
                path.resolve(strict=True) != path
                or inspect_volume(path).kind is not VolumeKind.FIXED
                or not path.is_file()
                or path.is_relative_to(repository)
            ):
                raise GitRuntimeError("git_manifest_path_refused")
            with path.open("rb") as stream:
                data = stream.read(65_537)
            if len(data) > 65_536 or hashlib.sha256(data).hexdigest() != expected_sha256:
                raise GitRuntimeError("git_manifest_hash_mismatch")
            manifest = RuntimeManifest.model_validate_json(data)
            directory = Path(manifest.directory)
            if not directory.is_absolute() or directory.anchor.startswith("\\\\"):
                raise GitRuntimeError("git_runtime_path_refused")
            reject_reparse_components(directory)
            if (
                directory != directory.resolve(strict=True)
                or inspect_volume(directory).kind is not VolumeKind.FIXED
                or not directory.is_dir()
                or directory.is_relative_to(repository)
                or repository.is_relative_to(directory)
            ):
                raise GitRuntimeError("git_runtime_path_refused")
        except (OSError, PathSafetyError, ValidationError) as exc:
            raise GitRuntimeError("git_approved_identity_invalid") from exc
        names = {entry.name.casefold() for entry in manifest.files}
        if (
            len(names) != len(manifest.files)
            or {name for name in names if name.endswith(".exe")} != {"git.exe"}
            or sum(entry.size_bytes for entry in manifest.files) > _MAX_RUNTIME_BYTES
        ):
            raise GitRuntimeError("git_runtime_inventory_invalid")
        return cls(directory, manifest.files, expected_sha256)

    def stage(self, destination: Path, *, deadline: float) -> str:
        """Copy and verify the complete approved inventory before any execution."""
        expected = {entry.name.casefold(): entry for entry in self.files}
        try:
            reject_reparse_components(self.directory)
            destination.mkdir()
            with os.scandir(self.directory) as entries:
                for found in entries:
                    record = expected.pop(found.name.casefold(), None)
                    if record is None or not found.is_file(follow_symlinks=False):
                        raise GitRuntimeError("git_runtime_inventory_changed")
                    path = Path(found.path)
                    reject_reparse_components(path)
                    digest = hashlib.sha256()
                    output_path = destination / record.name.casefold()
                    with path.open("rb") as stream, output_path.open("xb") as output:
                        before = os.fstat(stream.fileno())
                        if (
                            not stat.S_ISREG(before.st_mode)
                            or before.st_nlink != 1
                            or before.st_size != record.size_bytes
                        ):
                            raise GitRuntimeError("git_runtime_inventory_changed")
                        remaining = record.size_bytes
                        while remaining:
                            if time.monotonic() >= deadline:
                                raise GitRuntimeError("git_runtime_verification_timeout")
                            block = stream.read(min(remaining, 1024 * 1024))
                            if not block:
                                raise GitRuntimeError("git_runtime_inventory_changed")
                            remaining -= len(block)
                            digest.update(block)
                            output.write(block)
                        reject_reparse_components(path)
                        after = path.lstat()
                        if (
                            stream.read(1)
                            or not os.path.samestat(before, after)
                            or before.st_size != after.st_size
                            or before.st_mtime_ns != after.st_mtime_ns
                            or after.st_nlink != 1
                            or digest.hexdigest() != record.sha256
                        ):
                            raise GitRuntimeError("git_runtime_hash_mismatch")
                    # Platform compatibility (item B): the staged runtime
                    # must be executable.  POSIX mode bits do not change the
                    # verified content hashes.
                    if os.name != "nt":
                        os.chmod(output_path, 0o700)
        except (OSError, PathSafetyError) as exc:
            raise GitRuntimeError("git_runtime_unavailable") from exc
        if expected:
            raise GitRuntimeError("git_runtime_inventory_changed")
        return next(entry.sha256 for entry in self.files if entry.name.casefold() == "git.exe")
