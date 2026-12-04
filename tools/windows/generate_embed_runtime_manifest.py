#!/usr/bin/env python3
"""Deterministically inventory an offline CPython 3.12.10 AMD64 embed ZIP.

This tool never extracts or executes the archive. Official mode accepts only the
expected Python.org archive SHA-256. ``--allow-synthetic-fixture`` exists for
unit tests and must never be used to generate a trusted runtime pin.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import stat
import sys
import unicodedata
import zipfile
from pathlib import Path, PurePosixPath
from typing import NoReturn

OFFICIAL_URL = "https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip"
OFFICIAL_SHA256 = "4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3"
MAX_ARCHIVE_BYTES = 64 * 1024 * 1024
MAX_EXPANDED_BYTES = 2 * 1024 * 1024 * 1024
MAX_FILES = 50_000


def fail(message: str) -> NoReturn:
    raise SystemExit(message)


def inventory(archive: Path, *, allow_synthetic: bool = False) -> tuple[bytes, str]:
    raw_archive = archive.read_bytes()
    if len(raw_archive) > MAX_ARCHIVE_BYTES:
        fail("archive exceeds size policy")
    digest = hashlib.sha256(raw_archive).hexdigest()
    if not allow_synthetic and digest != OFFICIAL_SHA256:
        fail("official CPython archive SHA-256 mismatch")
    try:
        zipped = zipfile.ZipFile(archive)
    except (OSError, zipfile.BadZipFile) as exc:
        fail(f"archive is not a valid ZIP: {exc}")
    rows: list[dict[str, object]] = []
    seen: set[str] = set()
    total = 0
    with zipped:
        infos = zipped.infolist()
        if not infos or len(infos) > MAX_FILES:
            fail("archive entry count outside policy")
        for info in infos:
            path = info.filename
            pure = PurePosixPath(path)
            if (
                not path
                or "\\" in path
                or pure.is_absolute()
                or any(part in {"", ".", ".."} for part in pure.parts)
                or unicodedata.normalize("NFC", path) != path
                or "\x00" in path
            ):
                fail("unsafe or non-canonical archive path")
            key = path.casefold()
            if key in seen:
                fail("duplicate or case-colliding archive path")
            seen.add(key)
            mode = (info.external_attr >> 16) & 0xFFFF
            file_type = stat.S_IFMT(mode)
            if file_type not in (0, stat.S_IFREG, stat.S_IFDIR):
                fail("non-regular archive entry")
            if info.is_dir():
                if info.file_size != 0:
                    fail("directory entry has unexpected content")
                continue
            if file_type == stat.S_IFDIR:
                fail("directory entry has a file name")
            if info.file_size < 0 or info.file_size > MAX_EXPANDED_BYTES:
                fail("archive member exceeds size policy")
            total += info.file_size
            if total > MAX_EXPANDED_BYTES:
                fail("expanded archive exceeds size policy")
            try:
                data = zipped.read(info)
            except (OSError, RuntimeError, zipfile.BadZipFile) as exc:
                fail(f"archive member failed CRC/decompression validation: {exc}")
            if len(data) != info.file_size:
                fail("archive member size mismatch")
            if path == "python.exe":
                role = "interpreter"
            elif path.casefold().endswith(".dll"):
                role = "dll"
            elif path == "python312._pth":
                role = "startup_config"
            else:
                role = "library"
            rows.append({"path": path, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data), "role": role})
    rows.sort(key=lambda item: str(item["path"]).encode("utf-8"))
    required = {"interpreter", "dll", "library", "startup_config"}
    if not required <= {str(row["role"]) for row in rows}:
        fail("archive lacks required interpreter, DLL, library, or startup config roles")
    if not any(row["path"] == "python.exe" and row["role"] == "interpreter" for row in rows):
        fail("expected python.exe entrypoint not found")
    document = {
        "schema": "aether.candidate-runtime.v1",
        "candidate_id": "wp03-appcontainer-fixed-synthetic-v1",
        "entrypoint": "python.exe",
        "files": rows,
    }
    encoded = (json.dumps(document, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    return encoded, digest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--allow-synthetic-fixture", action="store_true", help="test-only; output is never a trusted pin")
    args = parser.parse_args()
    payload, archive_digest = inventory(args.archive, allow_synthetic=args.allow_synthetic_fixture)
    if args.manifest.exists():
        fail("refusing to overwrite an existing manifest")
    args.manifest.write_bytes(payload)
    print(json.dumps({
        "archive_sha256": archive_digest,
        "manifest_sha256": hashlib.sha256(payload).hexdigest(),
        "manifest_path": str(args.manifest),
        "official_archive_verified": archive_digest == OFFICIAL_SHA256,
        "warning": "synthetic fixture mode is not trusted-runtime evidence" if args.allow_synthetic_fixture else None,
    }, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
