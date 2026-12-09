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
    checked = []
    for spec in args.expect_attr or []:
        if ":" not in spec:
            _refuse(f"expected-attribute spec must be module:attribute, found {spec}")
        module_name, attribute = spec.split(":", 1)
        try:
            obj: object = importlib.import_module(module_name)
        except Exception as error:  # noqa: BLE001 - any import failure must refuse
            _refuse(f"import proof failed for {module_name}: {error}")
        for part in attribute.split("."):
            if not hasattr(obj, part):
                _refuse(f"expected attribute missing from the installed module: {spec}")
            obj = getattr(obj, part)
        checked.append(spec)
    print(json.dumps({"import_proof": "ok", "modules": imported, "attributes": checked}))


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


# ---------------------------------------------------------------------------
# Controlled backend package update (PR #40 correction consumption).
#
# One narrowly scoped, offline operation chain for updating ONLY the
# installed aether package (and its attributable installation metadata/cache
# files) from the reviewed corrected source, over an APPROVED runtime root:
#
#   stage-package-update   verify reviewed source identity, the original
#                          approval binding and runtime integrity, then bind
#                          a corrected wheel to its reviewed source bytes
#                          (zero installation writes).
#   apply-package-update   owner-authorized mutation: bounded backup of the
#                          package area, controlled wheel install, complete
#                          reconciliation against the original approved
#                          inventory (refusing unrelated changes), and a
#                          separately identified revised inventory proposal.
#   verify-package-update  independent re-verification (zero writes) that
#                          prints the revised proposal digest.
#   approve-package-update digest-bound approval of the revised proposal
#                          (the original inventory artifacts stay unchanged
#                          and never approve the new package bytes).
#   recover-package-update restore the bounded backup exactly and reconcile
#                          against the ORIGINAL approved inventory.
#
# The established preparation/approval protections are never bypassed: the
# original proposal and approval artifacts are read-only here, and every
# operation refuses on baseline drift (modified baseline refusal).
# ---------------------------------------------------------------------------

_INVENTORY_NAMES = (
    "inventory.proposed.json",
    "inventory.json",
    "inventory.revised.proposed.json",
    "inventory.revised.json",
)

#: Within the AETHER package area only, these installation metadata/cache
#: files may appear beyond the wheel contents (attributable to pip/runtime
#: behaviour).  Nothing outside the package area gets any such allowance.
_PACKAGE_META_NAMES = {"INSTALLER", "REQUESTED", "direct_url.json"}

#: Post-approval artifacts accounted for EXPLICITLY (never a broad exclusion):
#: the approved env.ps1 (content-verified) and the exact development-storage
#: subtree created by the reviewed procedure (presence and size recorded
#: without ever reading private database contents).
_ACCOUNTED_ENV = "manifests/env.ps1"
_ACCOUNTED_DEV_STORAGE = "dev-storage"
_WORKSPACE = "package-update"


def _hex_digest(value: str, label: str) -> str:
    text = value.strip().lower()
    if len(text) != 64 or any(c not in "0123456789abcdef" for c in text):
        _refuse(f"{label} is not a lowercase SHA-256 digest")
    return text


def _package_prefixes(root: Path, site_packages: Path) -> tuple[str, str]:
    try:
        base = site_packages.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        _refuse("site-packages is not inside the runtime root")
    return f"{base}/aether", f"{base}/aether_os-"


def _is_package_path(rel: str, prefixes: tuple[str, str]) -> bool:
    return rel.startswith(prefixes[0] + "/") or (
        rel.startswith(prefixes[1]) and "/" in rel[len(prefixes[1]):]
    )


def _is_cache_meta(rel: str) -> bool:
    parts = rel.split("/")
    if "__pycache__" in parts or parts[-1].endswith(".pyc"):
        return True
    return parts[-1] in _PACKAGE_META_NAMES


def _verify_baseline(
    *,
    root: Path,
    proposed: Path,
    approved_path: Path,
    env_proposed: Path,
    expected_proposal: str,
    expected_env: str,
    updated: bool = False,
    prefixes: tuple[str, str] | None = None,
) -> tuple[dict, str, set[str]]:
    """Original approval binding + runtime integrity (accounts applied)."""
    expected_proposal = _hex_digest(expected_proposal, "expected proposal digest")
    expected_env = _hex_digest(expected_env, "expected env.proposed digest")
    if not proposed.is_file():
        _refuse(f"original proposed inventory missing: {proposed}")
    if _sha256_file(proposed) != expected_proposal:
        _refuse("modified baseline: original inventory.proposed.json digest mismatch")
    if not approved_path.is_file():
        _refuse(f"original approved inventory missing: {approved_path}")
    document, approved_digest = _load_inventory(approved_path)
    binding = document.get("approved")
    if not isinstance(binding, dict) or binding.get("proposal_digest") != expected_proposal:
        _refuse("original approval does not bind the expected proposal digest")
    if not env_proposed.is_file():
        _refuse(f"proposed environment file missing: {env_proposed}")
    if _sha256_file(env_proposed) != expected_env:
        _refuse("modified baseline: env.proposed.ps1 digest mismatch")
    skip = set(document.get("skip_dirs", []))
    # Runtime integrity: every approved entry byte-identical, reparse-refused;
    # only the explicitly accounted post-approval artifacts may exist beyond.
    for path in _iter_dirs(root, skip):
        if _is_reparse_point(path):
            _refuse(f"reparse-point directory in the installed layout: {path}")
    recorded: set[str] = set()
    for entry in document["entries"]:
        path = root / entry["path"]
        recorded.add(entry["path"])
        if updated and prefixes and _is_package_path(entry["path"], prefixes):
            # Post-update baseline check: the AETHER package area legitimately
            # differs from the original approved bytes; its state is verified
            # against the staged wheel/revised record instead.
            continue
        if not path.is_file():
            _refuse(f"inventory entry missing: {entry['path']}")
        if _is_reparse_point(path):
            _refuse(f"inventory entry is a reparse point: {entry['path']}")
        if path.stat().st_size != entry["size"] or _sha256_file(path) != entry["sha256"]:
            _refuse(f"inventory entry drift: {entry['path']}")
    for path in _iter_files(root, skip):
        rel = path.relative_to(root).as_posix()
        if path.name in _INVENTORY_NAMES or rel in recorded:
            continue
        if rel == _ACCOUNTED_ENV or rel.startswith(_ACCOUNTED_DEV_STORAGE + "/"):
            continue
        if rel.startswith(_WORKSPACE + "/"):
            continue
        _refuse(f"unexpected additional file in the installed layout: {rel}")
    _verify_inventory_binds(document)
    return document, approved_digest, skip


def _wheel_manifest(wheel: Path) -> list[dict]:
    if not wheel.is_file() or _is_reparse_point(wheel):
        _refuse(f"wheel missing or a reparse point: {wheel}")
    try:
        with zipfile.ZipFile(wheel) as archive:
            members = []
            for info in archive.infolist():
                name = info.filename
                if name.endswith("/"):
                    continue
                pure = PurePosixPath(name)
                if pure.is_absolute() or ".." in pure.parts or "\\" in name:
                    _refuse(f"unsafe wheel member path: {name}")
                top = pure.parts[0] if pure.parts else ""
                if not (top == "aether" or top.startswith("aether_os-")):
                    _refuse(f"wheel member outside the AETHER package area: {name}")
                digest = hashlib.sha256(archive.read(info)).hexdigest()
                members.append({"path": name, "size": info.file_size, "sha256": digest})
    except zipfile.BadZipFile:
        _refuse("wheel is not a valid zip archive")
    if not any(m["path"].startswith("aether/") for m in members):
        _refuse("wheel contains no aether package files")
    return sorted(members, key=lambda m: m["path"])


def _source_manifest(source: Path) -> list[dict]:
    package = source / "aether"
    if not package.is_dir():
        _refuse(f"reviewed source has no aether package directory: {source}")
    entries = []
    for path in _iter_files(package, set()):
        if _is_reparse_point(path):
            _refuse(f"reparse point in the reviewed source: {path}")
        rel = path.relative_to(source).as_posix()
        if _is_cache_meta(rel):
            # Bytecode caches are runtime artifacts, never reviewed source.
            continue
        entries.append({"path": rel, "size": path.stat().st_size, "sha256": _sha256_file(path)})
    return sorted(entries, key=lambda e: e["path"])


def _git_identity(checkout: Path) -> str:
    """Exact reviewed source identity: the checkout must BE the reviewed
    commit with a clean working tree (no unreviewed source drift)."""
    import subprocess

    if not checkout.is_dir():
        _refuse(f"source checkout missing: {checkout}")
    head = subprocess.run(
        ["git", "-C", str(checkout), "rev-parse", "HEAD"],
        capture_output=True, text=True, check=False,
    )
    if head.returncode != 0:
        _refuse("source checkout is not a git repository (cannot verify reviewed commit)")
    status = subprocess.run(
        ["git", "-C", str(checkout), "status", "--porcelain"],
        capture_output=True, text=True, check=False,
    )
    if status.returncode != 0 or status.stdout.strip():
        _refuse("source checkout working tree is not clean (unreviewed source drift)")
    return head.stdout.strip()


def cmd_stage_package_update(args: argparse.Namespace) -> None:
    root = Path(args.root)
    site_packages = Path(args.site_packages)
    _package_prefixes(root, site_packages)  # bounds check
    workspace = root / _WORKSPACE
    if (workspace / "staged-record.json").is_file():
        _refuse("staged package update already recorded (immutable stage)")
    document, approved_digest, skip = _verify_baseline(
        root=root,
        proposed=Path(args.proposed_inventory),
        approved_path=Path(args.approved_inventory),
        env_proposed=Path(args.env_proposed),
        expected_proposal=args.expected_proposal_digest,
        expected_env=args.expected_env_digest,
    )
    # Existing installed package identity is covered byte-for-byte by the
    # runtime-integrity pass above (the package files are inventory entries):
    # any manual untracked modification of installed Python source refuses.
    commit = _git_identity(Path(args.checkout))
    expected_commit = args.expected_source_commit.strip().lower()
    if len(expected_commit) != 40 or any(c not in "0123456789abcdef" for c in expected_commit):
        _refuse("expected source commit is not a git SHA-1 commit identity")
    if commit.lower() != expected_commit:
        _refuse(
            f"reviewed source commit mismatch: expected {expected_commit}, found {commit.lower()}"
        )
    source = Path(args.source)
    source_files = _source_manifest(source)
    wheel = Path(args.wheel)
    members = _wheel_manifest(wheel)
    wheel_aether = sorted(
        (m for m in members if m["path"].startswith("aether/")), key=lambda m: m["path"]
    )
    if wheel_aether != source_files:
        _refuse("wheel package contents do not match the reviewed source bytes")
    record = {
        "schema": "aether.phase5.package-update-staged/1",
        "created_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "root": str(root),
        "source": {
            "checkout": str(Path(args.checkout).resolve()),
            "backend": str(source.resolve()),
            "commit": commit.lower(),
            "clean": True,
            "files": source_files,
        },
        "wheel": {
            "name": wheel.name,
            "size": wheel.stat().st_size,
            "sha256": _sha256_file(wheel),
            "members": members,
        },
        "baseline": {
            "proposal_digest": args.expected_proposal_digest.strip().lower(),
            "approved_inventory_sha256": approved_digest,
            "env_proposed_sha256": args.expected_env_digest.strip().lower(),
        },
    }
    workspace.mkdir(parents=True, exist_ok=True)
    out = workspace / "staged-record.json"
    out.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "staged": str(out),
        "staged_record_sha256": _sha256_file(out),
        "wheel_sha256": record["wheel"]["sha256"],
        "source_commit": record["source"]["commit"],
        "approved_entries": len(document["entries"]),
        "skip_dirs": sorted(skip),
    }))


def _load_staged_record(root: Path, expected_staged_digest: str) -> dict:
    record_path = root / _WORKSPACE / "staged-record.json"
    if not record_path.is_file():
        _refuse(f"staged package update record missing: {record_path}")
    expected = _hex_digest(expected_staged_digest, "expected staged record digest")
    if _sha256_file(record_path) != expected:
        _refuse("staged record digest mismatch (wrong staged identity)")
    try:
        record = json.loads(record_path.read_bytes())
    except json.JSONDecodeError:
        _refuse("staged record is not valid JSON")
    if record.get("schema") != "aether.phase5.package-update-staged/1":
        _refuse("staged record schema mismatch")
    return record


def _verify_wheel_against_record(wheel: Path, record: dict) -> list[dict]:
    if wheel.name != record["wheel"]["name"]:
        _refuse("wheel identity mismatch: wrong wheel file for the staged record")
    if wheel.stat().st_size != record["wheel"]["size"] or _sha256_file(wheel) != record["wheel"]["sha256"]:
        _refuse("wheel identity mismatch: staged wheel bytes changed")
    members = _wheel_manifest(wheel)
    if members != record["wheel"]["members"]:
        _refuse("wheel identity mismatch: wheel member manifest drifted")
    return members


def _restore_package_area(
    site_packages: Path, members: list[dict], source_zip: Path | None, backup_dir: Path | None
) -> None:
    """Replace the package area contents with exactly `members` (taken from
    the wheel or copied back from the bounded backup)."""
    for existing in sorted(site_packages.iterdir()):
        name = existing.name
        if name == "aether" or name.startswith("aether_os-"):
            if _is_reparse_point(existing):
                _refuse(f"reparse point in the package area: {existing}")
            if existing.is_dir():
                shutil.rmtree(existing)
            else:
                existing.unlink()
    if source_zip is not None:
        with zipfile.ZipFile(source_zip) as archive:
            for member in members:
                target = site_packages / member["path"]
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(member["path"]) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                if _sha256_file(target) != member["sha256"]:
                    _refuse(f"package file drift during install: {member['path']}")
    elif backup_dir is not None:
        for member in members:
            src = backup_dir / member["path"]
            if not src.is_file() or _sha256_file(src) != member["sha256"]:
                _refuse(f"backup member missing or drifted: {member['path']}")
            target = site_packages / member["path"]
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, target)
    else:
        _refuse("package restore needs a source archive or a backup")


def _verify_package_area(
    site_packages: Path, expected: list[dict], allow_cache_meta: bool
) -> list[dict]:
    """The package area must contain exactly `expected` (plus attributable
    installation metadata/cache files when allowed).  Returns the full
    observed manifest (expected + extras)."""
    expected_map = {m["path"]: m for m in expected}
    observed: list[dict] = []
    candidates: list[Path] = []
    for child in sorted(site_packages.iterdir()):
        if child.name == "aether" or child.name.startswith("aether_os-"):
            if _is_reparse_point(child):
                _refuse(f"reparse point in the package area: {child}")
            if child.is_dir():
                candidates.extend(_iter_files(child, set()))
            else:
                candidates.append(child)
    for path in candidates:
        rel_full = path.relative_to(site_packages).as_posix()
        if _is_reparse_point(path):
            _refuse(f"reparse point in the package area: {rel_full}")
        entry = {"path": rel_full, "size": path.stat().st_size, "sha256": _sha256_file(path)}
        observed.append(entry)
        if rel_full in expected_map:
            want = expected_map.pop(rel_full)
            if entry["size"] != want["size"] or entry["sha256"] != want["sha256"]:
                _refuse(f"package file drift: {rel_full}")
        elif not (allow_cache_meta and _is_cache_meta(rel_full)):
            _refuse(f"unexpected file in the package area: {rel_full}")
    if expected_map:
        _refuse(f"package file missing after update: {min(expected_map)}")
    return sorted(observed, key=lambda e: e["path"])


def _reconcile(
    root: Path,
    skip: set[str],
    approved: dict,
    prefixes: tuple[str, str],
    package_expected: list[dict],
) -> dict:
    """Complete post-update installed inventory vs the original approved
    inventory.  Refuses any unrelated change; accounts explicitly for
    env.ps1 and the development-storage subtree (never reading database
    contents).  Package-area byte verification happens in
    ``_verify_package_area``; this pass classifies every other byte."""
    approved_map = {e["path"]: e for e in approved["entries"]}
    package_paths = {m["path"] for m in package_expected}
    changed = {"added": [], "removed": [], "updated": []}
    for path in _iter_dirs(root, skip):
        if _is_reparse_point(path):
            _refuse(f"reparse-point directory in the installed layout: {path}")
    current: list[dict] = []
    accounted_env: dict | None = None
    accounted_dev: list[dict] = []
    for path in _iter_files(root, skip):
        rel = path.relative_to(root).as_posix()
        if path.name in _INVENTORY_NAMES:
            continue
        if _is_reparse_point(path):
            _refuse(f"reparse point in the installed layout: {rel}")
        if rel == _ACCOUNTED_ENV:
            accounted_env = {"path": rel, "sha256": _sha256_file(path)}
            current.append(
                {"path": rel, "size": path.stat().st_size, "sha256": accounted_env["sha256"]}
            )
            continue
        if rel.startswith(_ACCOUNTED_DEV_STORAGE + "/"):
            # Explicit development-storage accounting: presence and size are
            # recorded; private database contents are never read.
            accounted_dev.append({"path": rel, "size": path.stat().st_size})
            continue
        entry = {"path": rel, "size": path.stat().st_size, "sha256": _sha256_file(path)}
        current.append(entry)
        approved_entry = approved_map.get(rel)
        if approved_entry is not None:
            if _is_package_path(rel, prefixes):
                if entry["size"] != approved_entry["size"] or entry["sha256"] != approved_entry["sha256"]:
                    changed["updated"].append(rel)
            elif entry["size"] != approved_entry["size"] or entry["sha256"] != approved_entry["sha256"]:
                _refuse(f"unrelated-file drift since approval: {rel}")
        else:
            if _is_package_path(rel, prefixes):
                if rel in package_paths:
                    changed["added"].append(rel)
                elif not _is_cache_meta(rel):
                    _refuse(f"unexpected file in the package area: {rel}")
            elif rel.startswith(_WORKSPACE + "/"):
                # The update's own workspace; bound precisely by the
                # package_update record (staged record, wheel, backup).
                continue
            else:
                _refuse(f"unrelated-file drift since approval: {rel}")
    current_paths = {e["path"] for e in current}
    for rel in sorted(approved_map):
        if rel in current_paths:
            continue
        if _is_package_path(rel, prefixes):
            if rel not in package_paths:
                changed["removed"].append(rel)
        elif rel.startswith((_WORKSPACE + "/", _ACCOUNTED_DEV_STORAGE + "/")):
            continue
        else:
            _refuse(f"approved file missing after update: {rel}")
    if accounted_env is None:
        _refuse("accounted artifact missing: manifests/env.ps1")
    return {
        "entries": sorted(current, key=lambda e: e["path"]),
        "accounted_env": accounted_env,
        "accounted_dev": sorted(accounted_dev, key=lambda e: e["path"]),
        "changed": {k: sorted(v) for k, v in changed.items()},
    }


def _revised_document(
    *,
    root: Path,
    approved: dict,
    approved_digest: str,
    expected_proposal: str,
    expected_env: str,
    record: dict,
    record_digest: str,
    backup_manifest_digest: str,
    reconciliation: dict,
    package_observed: list[dict],
) -> dict:
    workspace_entries = [
        e for e in reconciliation["entries"] if e["path"].startswith(_WORKSPACE + "/")
    ]
    entries = [
        e for e in reconciliation["entries"] if not e["path"].startswith(_WORKSPACE + "/")
    ] + workspace_entries
    return {
        "schema": "aether.phase5.inventory-revised/1",
        "created_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "root": str(root),
        "skip_dirs": sorted(set(approved.get("skip_dirs", []))),
        "identities": dict(approved.get("identities", {})),
        "manifests": dict(approved.get("manifests", {})),
        "baseline": {
            "proposal_digest": expected_proposal,
            "approved_inventory_sha256": approved_digest,
            "env_proposed_sha256": expected_env,
        },
        "package_update": {
            "source_commit": record["source"]["commit"],
            "source_files": record["source"]["files"],
            "wheel": record["wheel"],
            "staged_record_sha256": record_digest,
            "backup_manifest_sha256": backup_manifest_digest,
            "package_observed": package_observed,
            "changed": reconciliation["changed"],
        },
        "entries": entries,
        "accounted": {
            "env_ps1": reconciliation["accounted_env"],
            "dev_storage": reconciliation["accounted_dev"],
        },
    }


def _load_revised(path: Path) -> tuple[dict, str]:
    if not path.is_file():
        _refuse(f"revised inventory missing: {path}")
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    try:
        document = json.loads(raw)
    except json.JSONDecodeError:
        _refuse("revised inventory is not valid JSON")
    if document.get("schema") != "aether.phase5.inventory-revised/1":
        _refuse("revised inventory schema is not aether.phase5.inventory-revised/1")
    return document, digest


def _verify_revised_state(root: Path, skip: set[str], revised: dict) -> None:
    """Independent verification: the revised proposal must describe the LIVE
    installed state exactly (hashable entries byte-identical, accounted
    artifacts present, nothing else)."""
    entry_map = {e["path"]: e for e in revised["entries"]}
    observed: set[str] = set()
    accounted_env = revised.get("accounted", {}).get("env_ps1") or {}
    for path in _iter_files(root, skip):
        rel = path.relative_to(root).as_posix()
        if path.name in _INVENTORY_NAMES:
            continue
        if _is_reparse_point(path):
            _refuse(f"reparse point in the installed layout: {rel}")
        if rel == _ACCOUNTED_ENV:
            if accounted_env.get("sha256") != _sha256_file(path):
                _refuse("accounted env.ps1 drift since the revised proposal")
            observed.add(rel)
            continue
        if rel.startswith(_ACCOUNTED_DEV_STORAGE + "/"):
            # The explicitly named development-storage subtree is live
            # storage: presence is re-observed (its enumeration at approval
            # time is recorded evidence), and private database contents are
            # never read.
            observed.add(rel)
            continue
        want = entry_map.get(rel)
        if want is None:
            _refuse(f"unexpected additional file since the revised proposal: {rel}")
        if _is_reparse_point(path):
            _refuse(f"inventory entry is a reparse point: {rel}")
        if path.stat().st_size != want["size"] or _sha256_file(path) != want["sha256"]:
            _refuse(f"revised inventory entry drift: {rel}")
        observed.add(rel)
    for rel in entry_map:
        if rel not in observed:
            _refuse(f"revised inventory entry missing: {rel}")


def cmd_apply_package_update(args: argparse.Namespace) -> None:
    root = Path(args.root)
    site_packages = Path(args.site_packages)
    prefixes = _package_prefixes(root, site_packages)
    record = _load_staged_record(root, args.expected_staged_digest)
    record_digest = _sha256_file(root / _WORKSPACE / "staged-record.json")
    approved, approved_digest, skip = _verify_baseline(
        root=root,
        proposed=Path(args.proposed_inventory),
        approved_path=Path(args.approved_inventory),
        env_proposed=Path(args.env_proposed),
        expected_proposal=args.expected_proposal_digest,
        expected_env=args.expected_env_digest,
    )
    if record["baseline"] != {
        "proposal_digest": args.expected_proposal_digest.strip().lower(),
        "approved_inventory_sha256": approved_digest,
        "env_proposed_sha256": args.expected_env_digest.strip().lower(),
    }:
        _refuse("staged record baseline does not match the current approved baseline")
    wheel = Path(args.wheel)
    members = _verify_wheel_against_record(wheel, record)

    # Bounded backup of exactly the package area (immutable once written).
    backup_dir = root / _WORKSPACE / "backup"
    if backup_dir.exists():
        _refuse("bounded package backup already exists (recovery evidence is immutable)")
    backup_files: list[dict] = []
    backup_dir.mkdir(parents=True)
    for child in sorted(site_packages.iterdir()):
        name = child.name
        if name == "aether" or name.startswith("aether_os-"):
            if _is_reparse_point(child):
                _refuse(f"reparse point in the package area: {child}")
            if child.is_dir():
                for path in _iter_files(child, set()):
                    rel = path.relative_to(site_packages).as_posix()
                    target = backup_dir / rel
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(path, target)
                    backup_files.append(
                        {"path": rel, "size": path.stat().st_size, "sha256": _sha256_file(target)}
                    )
            else:
                backup_files.append(
                    {"path": name, "size": child.stat().st_size, "sha256": _sha256_file(child)}
                )
                shutil.copyfile(child, backup_dir / name)
    backup_manifest = {
        "schema": "aether.phase5.package-update-backup/1",
        "created_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "site_packages": str(site_packages.resolve()),
        "files": sorted(backup_files, key=lambda e: e["path"]),
    }
    backup_manifest_path = backup_dir / "backup-manifest.json"
    backup_manifest_path.write_text(
        json.dumps(backup_manifest, indent=2) + "\n", encoding="utf-8"
    )
    backup_manifest_digest = _sha256_file(backup_manifest_path)

    # Controlled install: exactly the wheel contents replace the package area.
    _restore_package_area(site_packages, members, wheel, None)
    package_observed = _verify_package_area(site_packages, members, allow_cache_meta=True)

    reconciliation = _reconcile(root, skip, approved, prefixes, members)
    document = _revised_document(
        root=root,
        approved=approved,
        approved_digest=approved_digest,
        expected_proposal=args.expected_proposal_digest.strip().lower(),
        expected_env=args.expected_env_digest.strip().lower(),
        record=record,
        record_digest=record_digest,
        backup_manifest_digest=backup_manifest_digest,
        reconciliation=reconciliation,
        package_observed=package_observed,
    )
    out = Path(args.out_revised)
    if out.exists():
        _refuse(f"revised inventory output already exists (immutable proposal): {out}")
    out.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "applied": True,
        "backup_manifest_sha256": backup_manifest_digest,
        "revised_proposal": str(out),
        "revised_proposal_digest": _sha256_file(out),
        "changed": reconciliation["changed"],
    }))


def _verify_update_state(args: argparse.Namespace, *, require_revised: bool) -> tuple[dict, str, set[str], dict, dict]:
    root = Path(args.root)
    site_packages = Path(args.site_packages)
    prefixes = _package_prefixes(root, site_packages)
    record = _load_staged_record(root, args.expected_staged_digest)
    approved, approved_digest, skip = _verify_baseline(
        root=root,
        proposed=Path(args.proposed_inventory),
        approved_path=Path(args.approved_inventory),
        env_proposed=Path(args.env_proposed),
        expected_proposal=args.expected_proposal_digest,
        expected_env=args.expected_env_digest,
        updated=True,
        prefixes=prefixes,
    )
    wheel = Path(args.wheel)
    members = _verify_wheel_against_record(wheel, record)
    package_observed = _verify_package_area(site_packages, members, allow_cache_meta=True)
    reconciliation = _reconcile(root, skip, approved, prefixes, members)
    if require_revised:
        revised_path = Path(args.revised_inventory)
        revised, revised_digest = _load_revised(revised_path)
        _verify_revised_state(root, skip, revised)
    else:
        revised, revised_digest = {}, ""
    return approved, approved_digest, skip, reconciliation, {"revised": revised, "digest": revised_digest, "members": members, "package_observed": package_observed, "record": record, "record_digest": _sha256_file(root / _WORKSPACE / "staged-record.json")}


def cmd_verify_package_update(args: argparse.Namespace) -> None:
    _approved, _approved_digest, _skip, _reconciliation, extra = _verify_update_state(
        args, require_revised=True
    )
    print(json.dumps({
        "update_verified": args.revised_inventory,
        "revised_proposal_digest": extra["digest"],
        "package_files": len(extra["package_observed"]),
    }))


def cmd_approve_package_update(args: argparse.Namespace) -> None:
    _approved, approved_digest, _skip, reconciliation, extra = _verify_update_state(
        args, require_revised=True
    )
    expected = _hex_digest(args.proposal_digest, "reviewed revised proposal digest")
    if extra["digest"] != expected:
        _refuse(
            f"revised proposal digest mismatch: reviewed {expected}, found {extra['digest']}"
        )
    out = Path(args.out)
    if out.exists():
        _refuse(f"approved revised inventory already exists: {out}")
    revised = dict(extra["revised"])
    revised["approved"] = {
        "approved_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "proposal_digest": expected,
        "original_approved_inventory_sha256": approved_digest,
        "source_commit": extra["record"]["source"]["commit"],
        "wheel_sha256": extra["record"]["wheel"]["sha256"],
    }
    out.write_text(json.dumps(revised, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "approved_revised": str(out),
        "proposal_digest": expected,
        "source_commit": extra["record"]["source"]["commit"],
        "changed": reconciliation["changed"],
    }))


def cmd_recover_package_update(args: argparse.Namespace) -> None:
    root = Path(args.root)
    site_packages = Path(args.site_packages)
    prefixes = _package_prefixes(root, site_packages)
    backup_dir = root / _WORKSPACE / "backup"
    backup_manifest_path = backup_dir / "backup-manifest.json"
    if not backup_manifest_path.is_file():
        _refuse("bounded package backup is missing (nothing to recover)")
    try:
        backup_manifest = json.loads(backup_manifest_path.read_bytes())
    except json.JSONDecodeError:
        _refuse("backup manifest is not valid JSON")
    if backup_manifest.get("schema") != "aether.phase5.package-update-backup/1":
        _refuse("backup manifest schema mismatch")
    backup_files = backup_manifest.get("files")
    if not isinstance(backup_files, list) or not backup_files:
        _refuse("backup manifest has no files")
    approved, _approved_digest, skip = _verify_baseline(
        root=root,
        proposed=Path(args.proposed_inventory),
        approved_path=Path(args.approved_inventory),
        env_proposed=Path(args.env_proposed),
        expected_proposal=args.expected_proposal_digest,
        expected_env=args.expected_env_digest,
        updated=True,
        prefixes=prefixes,
    )
    _restore_package_area(site_packages, backup_files, None, backup_dir)
    _verify_package_area(site_packages, backup_files, allow_cache_meta=True)
    reconciliation = _reconcile(root, skip, approved, prefixes, backup_files)
    print(json.dumps({
        "recovered": True,
        "restored_files": len(backup_files),
        "changed_vs_approved": reconciliation["changed"],
    }))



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
    p.add_argument("--expect-attr", action="append")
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

    p = sub.add_parser("stage-package-update")
    p.add_argument("--root", required=True)
    p.add_argument("--site-packages", required=True)
    p.add_argument("--checkout", required=True)
    p.add_argument("--source", required=True)
    p.add_argument("--wheel", required=True)
    p.add_argument("--proposed-inventory", required=True)
    p.add_argument("--approved-inventory", required=True)
    p.add_argument("--env-proposed", required=True)
    p.add_argument("--expected-proposal-digest", required=True)
    p.add_argument("--expected-env-digest", required=True)
    p.add_argument("--expected-source-commit", required=True)
    p.set_defaults(func=cmd_stage_package_update)

    p = sub.add_parser("apply-package-update")
    p.add_argument("--root", required=True)
    p.add_argument("--site-packages", required=True)
    p.add_argument("--wheel", required=True)
    p.add_argument("--proposed-inventory", required=True)
    p.add_argument("--approved-inventory", required=True)
    p.add_argument("--env-proposed", required=True)
    p.add_argument("--expected-proposal-digest", required=True)
    p.add_argument("--expected-env-digest", required=True)
    p.add_argument("--expected-staged-digest", required=True)
    p.add_argument("--out-revised", required=True)
    p.set_defaults(func=cmd_apply_package_update)

    p = sub.add_parser("verify-package-update")
    p.add_argument("--root", required=True)
    p.add_argument("--site-packages", required=True)
    p.add_argument("--wheel", required=True)
    p.add_argument("--proposed-inventory", required=True)
    p.add_argument("--approved-inventory", required=True)
    p.add_argument("--env-proposed", required=True)
    p.add_argument("--expected-proposal-digest", required=True)
    p.add_argument("--expected-env-digest", required=True)
    p.add_argument("--expected-staged-digest", required=True)
    p.add_argument("--revised-inventory", required=True)
    p.set_defaults(func=cmd_verify_package_update)

    p = sub.add_parser("approve-package-update")
    p.add_argument("--root", required=True)
    p.add_argument("--site-packages", required=True)
    p.add_argument("--wheel", required=True)
    p.add_argument("--proposed-inventory", required=True)
    p.add_argument("--approved-inventory", required=True)
    p.add_argument("--env-proposed", required=True)
    p.add_argument("--expected-proposal-digest", required=True)
    p.add_argument("--expected-env-digest", required=True)
    p.add_argument("--expected-staged-digest", required=True)
    p.add_argument("--revised-inventory", required=True)
    p.add_argument("--proposal-digest", required=True)
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_approve_package_update)

    p = sub.add_parser("recover-package-update")
    p.add_argument("--root", required=True)
    p.add_argument("--site-packages", required=True)
    p.add_argument("--proposed-inventory", required=True)
    p.add_argument("--approved-inventory", required=True)
    p.add_argument("--env-proposed", required=True)
    p.add_argument("--expected-proposal-digest", required=True)
    p.add_argument("--expected-env-digest", required=True)
    p.set_defaults(func=cmd_recover_package_update)

    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
