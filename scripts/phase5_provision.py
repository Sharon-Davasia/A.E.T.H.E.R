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
  place-assets        ONE bounded placement transaction for several
                      independently verified assets sharing one destination
                      (e.g. kokoro-v1.0.onnx + voices-v1.0.bin, or the two
                      llama.cpp archives); pre-populated destinations and
                      reparse points are still refused, and every copied
                      file is re-verified at its final destination.  Assets
                      arrive via --assets-file (bounded BOM-free/BOM-tolerant
                      UTF-8 JSON array - the production transport; Windows
                      PowerShell 5.1 strips embedded quotes from argv) or
                      --assets-json (test transport)
  verify-extraction   evidence-backed resume gate: re-verify the source
                      archives against their independent identities, then
                      compare the COMPLETE already-extracted file set,
                      sizes and SHA-256 hashes against the verified ZIP
                      entries (refuse missing, unexpected, drift, reparse)
  import-proof        import the runtime modules under the REVIEWED
                      interpreter flags (-P -I -B -u are enforced) -
                      replaces inline ``python -c`` strings that cannot
                      survive PowerShell 5.1 native argument transport
  emit-manifests      emit exact schema-valid voice + model manifests from
                      verified/measured identities (BOM-tolerant reader)
  validate-manifest   validate one manifest against the actual backend
                      Pydantic schemas (aether.voice.manifests /
                      aether.core.contracts.model) - MUST run under the
                      provisioned runtime interpreter that has aether and
                      pydantic installed; a bare interpreter is refused
  build-inventory     write manifests/inventory.proposed.json: every final
                      installed file (path/size/sha256) + manifest digests
  verify-proposal     re-verify EVERY byte of the proposal with no writes:
                      complete file-set equality (unexpected additional
                      files are refused), reparse refusal for files AND
                      directories, identity drift refusal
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
from pathlib import Path, PurePosixPath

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

#: Inventory files that never appear as inventory entries (self-exclusion).
_INVENTORY_NAMES = ("inventory.proposed.json", "inventory.json")


def _refuse(reason: str) -> None:
    print(f"REFUSED: {reason}", file=sys.stderr)
    raise SystemExit(EXIT_REFUSED)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _load_json(path: Path, *, label: str) -> dict | list:
    """Read JSON with a BOM-tolerant UTF-8 reader.

    Windows PowerShell 5.1 writes ``-Encoding utf8`` WITH a BOM; that is a
    valid file the orchestrator produces, so every JSON input here accepts
    BOM-prefixed and plain UTF-8 alike.
    """
    if not path.is_file():
        _refuse(f"{label} missing: {path}")
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError:
        _refuse(f"{label} is not valid JSON: {path}")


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


def _verify_asset_source(source: Path, expected_sha256: str, expected_size: int | None) -> str:
    if not source.is_file():
        _refuse(f"source file missing: {source}")
    if _is_reparse_point(source):
        _refuse(f"source file is a reparse point: {source}")
    size = source.stat().st_size
    if expected_size is not None and size != expected_size:
        _refuse(f"source size mismatch: expected {expected_size}, found {size}")
    actual = _sha256_file(source)
    expected = expected_sha256.lower()
    if not expected or len(expected) != 64 or any(c not in "0123456789abcdef" for c in expected):
        _refuse("expected identity is not a valid SHA-256 (never hash-and-trust)")
    if actual != expected:
        _refuse(f"source SHA-256 mismatch: expected {expected}, found {actual}")
    return actual


def cmd_verify_source(args: argparse.Namespace) -> None:
    path = Path(args.file)
    actual = _verify_asset_source(path, args.sha256, args.size)
    print(json.dumps({"verified": str(path), "size": path.stat().st_size, "sha256": actual}))


def cmd_check_destination(args: argparse.Namespace) -> None:
    _check_destination(Path(args.path))
    print(json.dumps({"destination_ready": args.path}))


def _extract_zip_checked(source: Path, dest: Path) -> list[str]:
    with zipfile.ZipFile(source) as archive:
        members = archive.infolist()
        for member in members:
            member_path = Path(member.filename)
            if member_path.is_absolute() or ".." in member_path.parts:
                _refuse(f"archive member escapes the destination: {member.filename}")
            if len(member_path.parts) > 8:
                _refuse(f"archive member path is unbounded: {member.filename}")
        placed: list[str] = []
        for member in members:
            if member.is_dir():
                continue
            target = dest / member.filename
            if target.exists():
                # A second archive may repeat a file only with IDENTICAL
                # bytes; any other collision is an integrity failure.
                with archive.open(member) as src_handle:
                    payload = src_handle.read()
                if target.read_bytes() != payload:
                    _refuse(f"archive members collide with different content: {member.filename}")
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(member) as src_handle, target.open("wb") as out_handle:
                shutil.copyfileobj(src_handle, out_handle)
            placed.append(member.filename)
    return placed


def _place_transaction(assets: list[dict], dest: Path, kind: str) -> dict:
    """One bounded placement transaction; rollback on any failure."""
    for asset in assets:
        _verify_asset_source(Path(asset["source"]), asset["sha256"], asset.get("size"))
    _check_destination(dest)
    created_dest = not dest.exists()
    placed: list[str] = []
    try:
        dest.mkdir(parents=True)
        for asset in assets:
            source = Path(asset["source"])
            if kind == "zip":
                placed.extend(_extract_zip_checked(source, dest))
            else:
                target = dest / source.name
                if target.exists():
                    _refuse(f"placement assets collide on one filename: {source.name}")
                shutil.copyfile(source, target)
                placed.append(source.name)
                # Re-verify the FINAL destination bytes against the
                # independent identity (never trust the copy path).
                actual = _sha256_file(target)
                if actual != asset["sha256"].lower():
                    raise RuntimeError(
                        f"destination re-verification failed for {source.name}"
                    )
    except SystemExit:
        raise
    except Exception as error:  # noqa: BLE001 - any failure must roll back + refuse
        # Rollback exactly what this transaction created (exact paths only).
        for name in placed:
            (dest / name).unlink(missing_ok=True)
        if created_dest:
            shutil.rmtree(dest, ignore_errors=False)
        _refuse(f"placement transaction failed and was rolled back: {error}")
    if not placed:
        _refuse("placement produced no files")
    return {"placed": str(dest), "files": sorted(placed)}


def cmd_place_asset(args: argparse.Namespace) -> None:
    assets = [{"source": args.source, "sha256": args.sha256, "size": args.size}]
    result = _place_transaction(assets, Path(args.dest), args.kind)
    print(json.dumps(result))


#: Bounds for the assets-plan input (either transport).
_ASSETS_MAX_BYTES = 65536
_ASSETS_MAX_ITEMS = 32


def _validate_assets_list(data: object, label: str) -> list[dict]:
    """Validate an assets plan: a bounded JSON array of asset identities."""
    if not isinstance(data, list) or not data:
        _refuse(f"{label} must be a non-empty JSON array of assets")
    if len(data) > _ASSETS_MAX_ITEMS:
        _refuse(f"{label} has more than {_ASSETS_MAX_ITEMS} assets")
    allowed_keys = {"source", "sha256", "size"}
    for asset in data:
        if not isinstance(asset, dict):
            _refuse(f"{label}: each asset must be an object")
        if "source" not in asset or "sha256" not in asset:
            _refuse(f"{label}: each asset needs source and sha256")
        if set(asset) - allowed_keys:
            _refuse(f"{label}: unexpected asset keys {sorted(set(asset) - allowed_keys)}")
        if not isinstance(asset["source"], str) or not asset["source"]:
            _refuse(f"{label}: asset source must be a non-empty string")
        if not isinstance(asset["sha256"], str):
            _refuse(f"{label}: asset sha256 must be a string")
        size = asset.get("size")
        if size is not None and (not isinstance(size, int) or size < 0):
            _refuse(f"{label}: asset size must be a non-negative integer")
    return data


def _load_assets_input(args: argparse.Namespace) -> list[dict]:
    """Load + validate an assets plan via --assets-file or --assets-json."""
    label = "--assets-file" if args.assets_file else "--assets-json"
    if args.assets_file:
        # File-based transport (the production one): PowerShell 5.1 native
        # argument passing strips embedded double quotes, so JSON NEVER
        # travels in argv on Windows.  The file is a bounded, BOM-tolerant
        # UTF-8 JSON array; the path itself must be a plain file (no reparse
        # points) before any byte is trusted.
        path = Path(args.assets_file)
        if _is_reparse_point(path):
            _refuse(f"assets file is a reparse point: {path}")
        if not path.is_file():
            _refuse(f"assets file missing: {path}")
        size = path.stat().st_size
        if size > _ASSETS_MAX_BYTES:
            _refuse(f"assets file exceeds {_ASSETS_MAX_BYTES} bytes: {size}")
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except json.JSONDecodeError:
            _refuse("assets file is not valid JSON")
    elif args.assets_json:
        if len(args.assets_json) > _ASSETS_MAX_BYTES:
            _refuse(f"--assets-json exceeds {_ASSETS_MAX_BYTES} characters")
        try:
            data = json.loads(args.assets_json)
        except json.JSONDecodeError:
            _refuse("--assets-json is not a valid JSON list of assets")
    else:
        _refuse("an assets plan is required (--assets-file or --assets-json)")
    return _validate_assets_list(data, label)


def cmd_place_assets(args: argparse.Namespace) -> None:
    assets = _load_assets_input(args)
    result = _place_transaction(assets, Path(args.dest), args.kind)
    print(json.dumps(result))


def _zip_member_rel(filename: str) -> str:
    """Normalized relative member path, refusing escaping/unbounded names."""
    normalized = filename.replace("\\", "/")
    member_path = PurePosixPath(normalized)
    if member_path.is_absolute() or ".." in member_path.parts:
        _refuse(f"archive member escapes the destination: {filename}")
    if len(member_path.parts) > 8:
        _refuse(f"archive member path is unbounded: {filename}")
    return normalized.rstrip("/")


def _sha256_stream(reader: object) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    for chunk in iter(lambda: reader.read(1024 * 1024), b""):  # type: ignore[union-attr]
        digest.update(chunk)
        size += len(chunk)
    return digest.hexdigest(), size


def cmd_verify_extraction(args: argparse.Namespace) -> None:
    """Evidence-backed resume gate: already-extracted content vs verified ZIPs.

    Re-verifies each source archive against its independent expected
    identity, then compares the COMPLETE installed file set, sizes and
    SHA-256 hashes against the decompressed ZIP entries: missing files,
    unexpected files, drift and reparse points (files AND directories) are
    all refused.  Nothing is written.
    """
    assets = _load_assets_input(args)
    dest = Path(args.dest)
    if _is_reparse_point(dest):
        _refuse(f"extraction destination is a reparse point: {dest}")
    if not dest.is_dir():
        _refuse(f"extraction destination missing: {dest}")
    expected: dict[str, tuple[int, str]] = {}
    for asset in assets:
        source = Path(asset["source"])
        _verify_asset_source(source, asset["sha256"], asset.get("size"))
        with zipfile.ZipFile(source) as archive:
            for member in archive.infolist():
                if member.is_dir():
                    continue
                rel = _zip_member_rel(member.filename)
                if not rel:
                    continue
                with archive.open(member) as reader:
                    digest, size = _sha256_stream(reader)
                identity = (size, digest)
                if rel in expected and expected[rel] != identity:
                    _refuse(f"archive members collide with different content: {member.filename}")
                expected[rel] = identity
    if not expected:
        _refuse("archives contain no files")
    for path in _iter_dirs(dest, set()):
        if _is_reparse_point(path):
            _refuse(f"reparse-point directory in the extracted layout: {path}")
    actual: dict[str, tuple[int, str]] = {}
    for path in _iter_files(dest, set()):
        if _is_reparse_point(path):
            _refuse(f"reparse point in the extracted layout: {path}")
        rel = path.relative_to(dest).as_posix()
        actual[rel] = (path.stat().st_size, _sha256_file(path))
    missing = sorted(set(expected) - set(actual))
    extra = sorted(set(actual) - set(expected))
    if missing:
        _refuse(f"missing extracted files: {missing}")
    if extra:
        _refuse(f"unexpected extracted files: {extra}")
    for rel in sorted(expected):
        if expected[rel] != actual[rel]:
            _refuse(f"extracted file size or SHA-256 drift: {rel}")
    print(json.dumps({"extraction_verified": str(dest), "files": len(expected)}))


def cmd_import_proof(args: argparse.Namespace) -> None:
    """Import the runtime modules under the REVIEWED interpreter flags.

    Executed as ``<runtime-venv-python> -P -I -B -u phase5_provision.py
    import-proof --module ...``; this subcommand refuses to run unless those
    exact isolation flags are active, so the proof can never silently degrade
    into a plain interpreter check.  No code strings travel through argv.
    """
    import importlib

    problems = []
    if not sys.flags.isolated:
        problems.append("-I (isolated mode)")
    if not getattr(sys.flags, "safe_path", 0):
        problems.append("-P (safe path)")
    if not sys.dont_write_bytecode:
        problems.append("-B (no bytecode writes)")
    if not getattr(sys.stdout, "write_through", False):
        problems.append("-u (unbuffered output)")
    if problems:
        _refuse(
            "import-proof must run under the reviewed interpreter flags "
            "-P -I -B -u; missing " + ", ".join(problems)
        )
    modules = args.module or []
    if not modules:
        _refuse("import-proof requires at least one --module")
    imported = []
    for name in modules:
        try:
            importlib.import_module(name)
        except Exception as error:  # noqa: BLE001 - any import failure must refuse
            _refuse(f"import proof failed for {name}: {error}")
        imported.append(name)
    print(json.dumps({"import_proof": "ok", "modules": imported}))


def cmd_emit_manifests(args: argparse.Namespace) -> None:
    plan = _load_json(Path(args.plan), label="manifest plan")
    if not isinstance(plan, dict) or "manifests" not in plan:
        _refuse("manifest plan has no manifests list")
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
    try:
        if args.kind == "voice":
            from aether.voice.manifests import load_voice_asset_manifest

            loaded = load_voice_asset_manifest(path)
            print(json.dumps({"valid": str(path), "component": loaded.component}))
            return
        from aether.core.contracts.model import ModelManifest
    except ImportError:
        _refuse(
            "schema validation requires the provisioned runtime interpreter "
            "(aether and pydantic must be installed; run this with the "
            "runtime venv interpreter, never a bare one)"
        )
    data = _load_json(path, label="manifest")
    loaded = ModelManifest.model_validate(data)
    print(json.dumps({"valid": str(path), "model_id": loaded.model_id}))


def _iter_files(root: Path, skip_dirs: set[str]) -> list[Path]:
    files: list[Path] = []
    for current, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in skip_dirs)
        for name in sorted(filenames):
            files.append(Path(current) / name)
    return files


def _iter_dirs(root: Path, skip_dirs: set[str]) -> list[Path]:
    dirs: list[Path] = []
    for current, dirnames, _filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in skip_dirs)
        for name in dirnames:
            dirs.append(Path(current) / name)
    return dirs


def cmd_build_inventory(args: argparse.Namespace) -> None:
    root = Path(args.root)
    if not root.is_dir():
        _refuse(f"runtime root missing: {root}")
    out = Path(args.out)
    skip = set(args.skip_dir or [])
    for path in _iter_dirs(root, skip):
        if _is_reparse_point(path):
            _refuse(f"reparse-point directory inside the installed layout: {path}")
    entries = []
    for path in _iter_files(root, skip):
        if path.name in _INVENTORY_NAMES:
            continue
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
        "skip_dirs": sorted(skip),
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


def _verify_entries(inventory: dict, root: Path, skip_dirs: set[str]) -> None:
    for path in _iter_dirs(root, skip_dirs):
        if _is_reparse_point(path):
            _refuse(f"reparse-point directory in the installed layout: {path}")
    recorded = set()
    for entry in inventory["entries"]:
        path = root / entry["path"]
        recorded.add(entry["path"])
        if not path.is_file():
            _refuse(f"inventory entry missing: {entry['path']}")
        if _is_reparse_point(path):
            _refuse(f"inventory entry is a reparse point: {entry['path']}")
        if path.stat().st_size != entry["size"]:
            _refuse(f"inventory entry size drift: {entry['path']}")
        actual = _sha256_file(path)
        if actual != entry["sha256"]:
            _refuse(f"inventory entry SHA-256 drift: {entry['path']}")
    # Exact installed set: ANY additional file not recorded in the proposal
    # is refused (download caches are excluded explicitly by skip-dirs).
    for path in _iter_files(root, skip_dirs):
        rel = path.relative_to(root).as_posix()
        if path.name in _INVENTORY_NAMES:
            continue
        if rel not in recorded:
            _refuse(f"unexpected additional file in the installed layout: {rel}")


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


def _verify_inventory_binds(inventory: dict) -> None:
    for name, expected in inventory["manifests"].items():
        manifest_path = Path(inventory["root"]) / "manifests" / name
        if not manifest_path.is_file():
            _refuse(f"manifest missing during proposal verification: {name}")
        actual = _sha256_file(manifest_path)
        if actual != expected:
            _refuse(f"manifest drift since proposal: {name}")
    qwen = inventory["entries"]
    matched = [e for e in qwen if e["path"].endswith("Qwen3.5-4B-Q4_K_M.gguf")]
    if len(matched) != 1:
        _refuse("proposal does not bind exactly one Qwen model file")
    if matched[0]["sha256"] != inventory["identities"]["qwen_expected_sha256"]:
        _refuse("Qwen identity in the proposal is not the independently established one")


def cmd_verify_proposal(args: argparse.Namespace) -> None:
    document, digest = _load_inventory(Path(args.inventory))
    root = Path(args.root)
    skip = set(document.get("skip_dirs", []))
    _verify_entries(document, root, skip)
    _verify_inventory_binds(document)
    print(json.dumps({"proposal_verified": args.inventory, "proposal_digest": digest, "files": len(document["entries"])}))


def cmd_approve(args: argparse.Namespace) -> None:
    document, digest = _load_inventory(Path(args.inventory))
    expected = args.proposal_digest.lower()
    if digest != expected:
        _refuse(f"proposal digest mismatch: reviewed {expected}, found {digest}")
    root = Path(args.root)
    skip = set(document.get("skip_dirs", []))
    _verify_entries(document, root, skip)
    _verify_inventory_binds(document)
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

    p = sub.add_parser("place-assets")
    p.add_argument("--assets-file", default=None)
    p.add_argument("--assets-json", default=None)
    p.add_argument("--dest", required=True)
    p.add_argument("--kind", choices=["zip", "file"], required=True)
    p.set_defaults(func=cmd_place_assets)

    p = sub.add_parser("verify-extraction")
    p.add_argument("--assets-file", default=None)
    p.add_argument("--assets-json", default=None)
    p.add_argument("--dest", required=True)
    p.set_defaults(func=cmd_verify_extraction)

    p = sub.add_parser("import-proof")
    p.add_argument("--module", action="append")
    p.set_defaults(func=cmd_import_proof)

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
