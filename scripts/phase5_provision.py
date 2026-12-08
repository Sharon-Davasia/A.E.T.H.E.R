#!/usr/bin/env python3
"""Phase 5 Part B provisioning trust core (executable sequence controller).

This module is the trust-critical half of ``Prepare-AetherPhase5Runtimes.ps1``
and is deliberately executable on any platform so the complete
preparation -> proposal -> approval sequence can be DEMONSTRATED with mock
fixtures (``scripts/tests/provisioning_sequence_demo.py``) and so every
refusal path is real code, not prose.  The PowerShell orchestrator adds the
Windows-only mechanics (SID ACL lockdown, venv/pip, Electron placement) on
top of these operations; it never re-implements a trust decision.

Subcommands (all exit 2 with ``REFUSED: <reason>`` on any refusal):

  verify-source       verify a source file against an INDEPENDENT expected
                      SHA-256 and size (never trust-by-arbitrary-hash)
  check-destination   refuse pre-populated destinations and reparse points
  place-asset         verify-then-extract (zip) or verify-then-copy (file)
                      into a fresh bounded destination
  emit-manifests      emit exact schema-valid voice + model manifests from
                      verified/measured identities
  validate-manifest   validate one manifest against the actual backend
                      Pydantic schemas (aether.voice.manifests /
                      aether.core.contracts.model)
  build-inventory     write manifests/inventory.proposed.json: every final
                      installed file (path/size/sha256) + manifest digests
  verify-proposal     re-verify EVERY byte of the proposal with no writes
  approve             digest-bound approval -> manifests/inventory.json
                      (refuses a wrong proposal digest or any drift)

No network access, no shell execution, no environment trust: every identity
is an explicit argument or an embedded independently-reviewed constant.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import stat
import sys
import zipfile
from datetime import UTC, datetime
from pathlib import Path

EXIT_OK = 0
EXIT_REFUSED = 2

#: Independently established Qwen identity (owner Windows verification,
#: 2026-12-08, against the published LFS SHA-256 of
#: ggml-org/Qwen3.5-4B-GGUF artifact repository revision
#: 8d43d974efc48399cb58957ad49c8b26bf5a109c).  The artifact repository
#: revision is NOT the original upstream model or conversion provenance; no
#: upstream commit is claimed anywhere in this provisioning.
QWEN_EXPECTED_SHA256 = "217002fa8008ef4fc6d548353a3aebef055a96e6ff8e0e2c0953ef8254a89c14"
QWEN_EXPECTED_SIZE = 3032091584


def _refuse(reason: str) -> None:
    print(f"REFUSED: {reason}", file=sys.stderr)
    raise SystemExit(EXIT_REFUSED)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _is_reparse_point(path: Path) -> bool:
    """True for symlinks, junctions and any other reparse point."""
    try:
        info = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(info.st_mode):
        return True
    attributes = getattr(info, "st_file_attributes", 0)
    return bool(attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def _check_destination(path: Path) -> None:
    if _is_reparse_point(path):
        _refuse(f"destination is a reparse point: {path}")
    if path.exists():
        if not path.is_dir():
            _refuse(f"destination is not a directory: {path}")
        if any(path.iterdir()):
            _refuse(f"destination is not empty (pre-populated runtime refused): {path}")


def cmd_verify_source(args: argparse.Namespace) -> None:
    path = Path(args.file)
    if not path.is_file():
        _refuse(f"source file missing: {path}")
    if _is_reparse_point(path):
        _refuse(f"source file is a reparse point: {path}")
    size = path.stat().st_size
    if args.size is not None and size != args.size:
        _refuse(f"source size mismatch: expected {args.size}, found {size}")
    actual = _sha256_file(path)
    expected = args.sha256.lower()
    if not expected or len(expected) != 64 or any(c not in "0123456789abcdef" for c in expected):
        _refuse("expected identity is not a valid SHA-256 (never hash-and-trust)")
    if actual != expected:
        _refuse(f"source SHA-256 mismatch: expected {expected}, found {actual}")
    print(json.dumps({"verified": str(path), "size": size, "sha256": actual}))


def cmd_check_destination(args: argparse.Namespace) -> None:
    _check_destination(Path(args.path))
    print(json.dumps({"destination_ready": args.path}))


def cmd_place_asset(args: argparse.Namespace) -> None:
    source = Path(args.source)
    if not source.is_file():
        _refuse(f"source file missing: {source}")
    if _is_reparse_point(source):
        _refuse(f"source file is a reparse point: {source}")
    size = source.stat().st_size
    if args.size is not None and size != args.size:
        _refuse(f"source size mismatch: expected {args.size}, found {size}")
    actual = _sha256_file(source)
    if actual != args.sha256.lower():
        _refuse(f"source SHA-256 mismatch: expected {args.sha256}, found {actual}")
    dest = Path(args.dest)
    _check_destination(dest)
    dest.mkdir(parents=True)
    if args.kind == "zip":
        with zipfile.ZipFile(source) as archive:
            for member in archive.infolist():
                member_path = Path(member.filename)
                if member_path.is_absolute() or ".." in member_path.parts:
                    _refuse(f"archive member escapes the destination: {member.filename}")
                if len(member_path.parts) > 8:
                    _refuse(f"archive member path is unbounded: {member.filename}")
            archive.extractall(dest)
    else:
        shutil.copyfile(source, dest / source.name)
    placed = sorted(
        str(p.relative_to(dest)) for p in dest.rglob("*") if p.is_file()
    )
    if not placed:
        _refuse("extraction produced no files")
    print(json.dumps({"placed": str(dest), "files": placed}))


def cmd_emit_manifests(args: argparse.Namespace) -> None:
    plan_path = Path(args.plan)
    if not plan_path.is_file():
        _refuse(f"manifest plan missing: {plan_path}")
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    out_dir = Path(args.out_dir)
    _check_destination(out_dir)
    out_dir.mkdir(parents=True)
    for entry in plan["manifests"]:
        text = json.dumps(entry["document"], indent=2, sort_keys=True)
        target = out_dir / entry["name"]
        target.write_text(text + "\n", encoding="utf-8")
        print(json.dumps({"emitted": str(target), "sha256": _sha256_file(target)}))


def cmd_validate_manifest(args: argparse.Namespace) -> None:
    path = Path(args.file)
    if not path.is_file():
        _refuse(f"manifest missing: {path}")
    if args.kind == "voice":
        from aether.voice.manifests import load_voice_asset_manifest

        loaded = load_voice_asset_manifest(path)
        print(json.dumps({"valid": str(path), "component": loaded.component}))
    else:
        import json as _json

        from aether.core.contracts.model import ModelManifest

        data = _json.loads(path.read_text(encoding="utf-8"))
        loaded = ModelManifest.model_validate(data)
        print(json.dumps({"valid": str(path), "model_id": loaded.model_id}))


def _iter_files(root: Path, skip_dirs: set[str]) -> list[Path]:
    files: list[Path] = []
    for current, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in skip_dirs)
        for name in sorted(filenames):
            files.append(Path(current) / name)
    return files


def cmd_build_inventory(args: argparse.Namespace) -> None:
    root = Path(args.root)
    if not root.is_dir():
        _refuse(f"runtime root missing: {root}")
    out = Path(args.out)
    skip = set(args.skip_dir or [])
    entries = []
    for path in _iter_files(root, skip):
        if _is_reparse_point(path):
            _refuse(f"reparse point inside the installed layout: {path}")
        entries.append(
            {
                "path": path.relative_to(root).as_posix(),
                "size": path.stat().st_size,
                "sha256": _sha256_file(path),
            }
        )
    manifests = {}
    for name in args.manifest or []:
        manifest_path = Path(name)
        if not manifest_path.is_file():
            _refuse(f"manifest missing: {manifest_path}")
        manifests[manifest_path.name] = _sha256_file(manifest_path)
    document = {
        "schema": "aether.phase5.inventory/1",
        "created_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "root": str(root),
        "identities": {
            "python": args.python_version,
            "qwen_expected_sha256": args.qwen_sha256,
            "qwen_expected_size": args.qwen_size,
        },
        "manifests": manifests,
        "entries": entries,
    }
    if out.exists():
        _refuse(f"inventory output already exists (immutable proposal): {out}")
    out.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"proposed": str(out), "files": len(entries)}))


def _verify_entries(inventory: dict, root: Path) -> None:
    for entry in inventory["entries"]:
        path = root / entry["path"]
        if not path.is_file():
            _refuse(f"inventory entry missing: {entry['path']}")
        if _is_reparse_point(path):
            _refuse(f"inventory entry is a reparse point: {entry['path']}")
        if path.stat().st_size != entry["size"]:
            _refuse(f"inventory entry size drift: {entry['path']}")
        actual = _sha256_file(path)
        if actual != entry["sha256"]:
            _refuse(f"inventory entry SHA-256 drift: {entry['path']}")


def _load_inventory(path: Path) -> tuple[dict, str]:
    if not path.is_file():
        _refuse(f"inventory missing: {path}")
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    try:
        document = json.loads(raw)
    except json.JSONDecodeError:
        _refuse("inventory is not valid JSON")
    if document.get("schema") != "aether.phase5.inventory/1":
        _refuse("inventory schema is not aether.phase5.inventory/1")
    return document, digest


def cmd_verify_proposal(args: argparse.Namespace) -> None:
    document, digest = _load_inventory(Path(args.inventory))
    root = Path(args.root)
    _verify_entries(document, root)
    for name, expected in document["manifests"].items():
        manifest_path = root / "manifests" / name
        if not manifest_path.is_file():
            _refuse(f"manifest missing during proposal verification: {name}")
        actual = _sha256_file(manifest_path)
        if actual != expected:
            _refuse(f"manifest drift since proposal: {name}")
    qwen = document["entries"]
    matched = [e for e in qwen if e["path"].endswith("Qwen3.5-4B-Q4_K_M.gguf")]
    if len(matched) != 1:
        _refuse("proposal does not bind exactly one Qwen model file")
    if matched[0]["sha256"] != document["identities"]["qwen_expected_sha256"]:
        _refuse("Qwen identity in the proposal is not the independently established one")
    print(json.dumps({"proposal_verified": args.inventory, "proposal_digest": digest, "files": len(document["entries"])}))


def cmd_approve(args: argparse.Namespace) -> None:
    document, digest = _load_inventory(Path(args.inventory))
    expected = args.proposal_digest.lower()
    if digest != expected:
        _refuse(f"proposal digest mismatch: reviewed {expected}, found {digest}")
    root = Path(args.root)
    _verify_entries(document, root)
    out = Path(args.out)
    if out.exists():
        _refuse(f"approved inventory already exists: {out}")
    approved = dict(document)
    approved["approved"] = {
        "approved_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "proposal_digest": digest,
    }
    out.write_text(json.dumps(approved, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"approved": str(out), "proposal_digest": digest}))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="phase5_provision")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("verify-source")
    p.add_argument("--file", required=True)
    p.add_argument("--sha256", required=True)
    p.add_argument("--size", type=int, default=None)
    p.set_defaults(func=cmd_verify_source)

    p = sub.add_parser("check-destination")
    p.add_argument("--path", required=True)
    p.set_defaults(func=cmd_check_destination)

    p = sub.add_parser("place-asset")
    p.add_argument("--source", required=True)
    p.add_argument("--sha256", required=True)
    p.add_argument("--size", type=int, default=None)
    p.add_argument("--dest", required=True)
    p.add_argument("--kind", choices=["zip", "file"], required=True)
    p.set_defaults(func=cmd_place_asset)

    p = sub.add_parser("emit-manifests")
    p.add_argument("--plan", required=True)
    p.add_argument("--out-dir", required=True)
    p.set_defaults(func=cmd_emit_manifests)

    p = sub.add_parser("validate-manifest")
    p.add_argument("--file", required=True)
    p.add_argument("--kind", choices=["voice", "model"], required=True)
    p.set_defaults(func=cmd_validate_manifest)

    p = sub.add_parser("build-inventory")
    p.add_argument("--root", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--manifest", action="append")
    p.add_argument("--skip-dir", action="append")
    p.add_argument("--python-version", required=True)
    p.add_argument("--qwen-sha256", default=QWEN_EXPECTED_SHA256)
    p.add_argument("--qwen-size", type=int, default=QWEN_EXPECTED_SIZE)
    p.set_defaults(func=cmd_build_inventory)

    p = sub.add_parser("verify-proposal")
    p.add_argument("--inventory", required=True)
    p.add_argument("--root", required=True)
    p.set_defaults(func=cmd_verify_proposal)

    p = sub.add_parser("approve")
    p.add_argument("--inventory", required=True)
    p.add_argument("--root", required=True)
    p.add_argument("--proposal-digest", required=True)
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_approve)

    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
