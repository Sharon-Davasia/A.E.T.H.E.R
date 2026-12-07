from __future__ import annotations

import hashlib
import json
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[2] / "tools" / "windows"))
from generate_embed_runtime_manifest import OFFICIAL_SHA256, inventory


def _archive(path: Path, *, unsafe: bool = False) -> None:
    with zipfile.ZipFile(path, "w") as archive:
        entries = {
            "python.exe": b"fixture executable bytes",
            "python312.dll": b"fixture dll bytes",
            "python312._pth": b"python312.zip\n",
            "python312.zip": b"fixture standard library archive",
        }
        if unsafe:
            entries["../escape.txt"] = b"no"
        for name, data in entries.items():
            archive.writestr(name, data)


def test_synthetic_archive_generates_stable_manifest_without_trusting_it(tmp_path: Path) -> None:
    archive = tmp_path / "synthetic.zip"
    _archive(archive)
    first, archive_hash = inventory(archive, allow_synthetic=True)
    second, _ = inventory(archive, allow_synthetic=True)
    assert first == second
    assert archive_hash == hashlib.sha256(archive.read_bytes()).hexdigest()
    doc = json.loads(first)
    assert doc["entrypoint"] == "python.exe"
    assert [row["path"] for row in doc["files"]] == sorted(
        (row["path"] for row in doc["files"]), key=lambda value: value.encode("utf-8")
    )
    assert {row["role"] for row in doc["files"]} == {
        "interpreter",
        "dll",
        "startup_config",
        "library",
    }
    assert archive_hash != OFFICIAL_SHA256


def test_official_mode_rejects_nonofficial_archive(tmp_path: Path) -> None:
    archive = tmp_path / "synthetic.zip"
    _archive(archive)
    try:
        inventory(archive)
    except SystemExit as exc:
        assert "SHA-256 mismatch" in str(exc)
    else:
        raise AssertionError("synthetic bytes must never pass official mode")


def test_unsafe_zip_path_fails_closed(tmp_path: Path) -> None:
    archive = tmp_path / "unsafe.zip"
    _archive(archive, unsafe=True)
    try:
        inventory(archive, allow_synthetic=True)
    except SystemExit as exc:
        assert "unsafe" in str(exc)
    else:
        raise AssertionError("unsafe archive member accepted")
