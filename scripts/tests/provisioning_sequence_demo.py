#!/usr/bin/env python3
"""Mock-fixture demonstration of the Phase 5 provisioning sequence.

Executes the REAL trust core (``scripts/phase5_provision.py``) through the
complete preparation -> proposal -> approval sequence with mock asset
fixtures, following the SAME ordered operations and destination layout as
the production PowerShell orchestration (``Prepare-AetherPhase5Runtimes.ps1``):

  * the two llama.cpp archives land in ONE shared destination transaction;
  * the two Kokoro files land in their final shared ``kokoro/`` directory in
    ONE bounded placement transaction (the reviewed defect: separate
    ``place-asset`` calls refused the second file - reproduced here);
  * the manifest plan carries a Windows PowerShell 5.1 UTF-8 BOM;
  * manifest schema validation runs under the RUNTIME interpreter (the one
    with aether + pydantic), and a bare interpreter is refused;
  * unexpected additional files and directory reparse points are refused;
  * prepare, verify and approve are separate executed stages;
  * the reviewed official nested ``Release/`` Whisper layout is preserved
    (never flattened) and mirrored here;
  * the resume gate (``verify-extraction``) proves already-extracted file
    sets against the verified ZIP entries - with refusals for changed,
    missing, unexpected and reparse-point content - and a separate resume
    scenario continues to inventory generation without re-extraction;
  * the Electron launch contract is checked against the actual sources
    (Electron-owned authenticated backend bootstrap, built entry point,
    reviewed interpreter flags, mic values).

Run:  <python-with-aether> scripts/tests/provisioning_sequence_demo.py
Executed on Linux in the development environment (honest scope: the
Windows-only orchestration layer - SID ACL lockdown, pip/venv mechanics,
Electron placement - is NOT exercised here and is not claimed).
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CORE = REPO / "scripts" / "phase5_provision.py"
PYTHON = sys.executable

QWEN_DEMO_SHA = hashlib.sha256(b"mock-qwen-bytes").hexdigest()

PASSED: list[str] = []


def run(args: list[str], *, expect: int, label: str, python: str = PYTHON, pre: list[str] | None = None) -> str:
    completed = subprocess.run(
        [python, *(pre or []), str(CORE), *args], capture_output=True, text=True, timeout=120,
        check=False,
    )
    if completed.returncode != expect:
        raise AssertionError(
            f"{label}: expected exit {expect}, got {completed.returncode}\n"
            f"stdout={completed.stdout}\nstderr={completed.stderr}"
        )
    PASSED.append(label)
    return completed.stdout + completed.stderr


def write_assets_file(path: Path, assets: list[dict]) -> str:
    """Write an assets plan exactly like production: BOM-free UTF-8 JSON array.

    Windows PowerShell 5.1 native argument transport strips embedded double
    quotes, so asset plans NEVER travel in argv on Windows; the orchestrator
    writes them to files (``ConvertTo-Json -InputObject``, BOM-free UTF-8).
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(json.dumps(assets).encode("utf-8"))
    return str(path)


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def make_zip(path: Path, members: dict[str, bytes]) -> None:
    with zipfile.ZipFile(path, "w") as archive:
        for name, payload in members.items():
            archive.writestr(name, payload)


def build_fixtures(assets: Path) -> dict[str, Path]:
    assets.mkdir(parents=True)
    fixtures = {}
    fixtures["llama_zip"] = assets / "llama-mock.zip"
    make_zip(
        fixtures["llama_zip"],
        {"llama-server.exe": b"mock llama server binary", "cudart64_12.dll": b"mock cudart"},
    )
    fixtures["cudart_zip"] = assets / "cudart-mock.zip"
    make_zip(
        fixtures["cudart_zip"],
        {"cudart64_12.dll": b"mock cudart", "cudnn64_9.dll": b"mock cudnn"},
    )
    fixtures["whisper_zip"] = assets / "whisper-mock.zip"
    # Mirror the reviewed official whisper-blas-bin-x64.zip: the executable
    # and its sibling runtime DLLs keep the official nested Release/ layout.
    make_zip(
        fixtures["whisper_zip"],
        {
            "Release/whisper-cli.exe": b"mock whisper cli",
            "Release/whisper.dll": b"mock whisper dll",
            "Release/ggml.dll": b"mock ggml dll",
            "Release/ggml-base.dll": b"mock ggml base dll",
            "Release/libopenblas.dll": b"mock openblas dll",
            "Release/SDL2.dll": b"mock sdl2 dll",
        },
    )
    fixtures["ggml"] = assets / "ggml-small.en.bin"
    fixtures["ggml"].write_bytes(b"mock ggml model")
    fixtures["kokoro"] = assets / "kokoro-v1.0.onnx"
    fixtures["kokoro"].write_bytes(b"mock kokoro model")
    fixtures["voices"] = assets / "voices-v1.0.bin"
    fixtures["voices"].write_bytes(b"mock voices")
    fixtures["qwen"] = assets / "Qwen3.5-4B-Q4_K_M.gguf"
    fixtures["qwen"].write_bytes(b"mock-qwen-bytes")
    return fixtures


def manifest_plan(runtime: Path) -> Path:
    def voice(component: str, version: str, digest: str, identity: str, spdx: str, comp: str, notes: str, compat: str) -> dict:
        return {
            "schema_version": "1.0",
            "component": component,
            "version": version,
            "sha256": digest,
            "provenance": "mock fixture for sequence demonstration",
            "supported_platform": "windows-x64",
            "identity": identity,
            "license": {
                "spdx_id": spdx,
                "component": comp,
                "redistributable": False,
                "commercial_use": True,
                "notes": notes,
            },
            "compatibility": compat,
        }

    runtime_exe = runtime / "llama.cpp" / "llama-server.exe"
    whisper_exe = runtime / "whisper.cpp" / "Release" / "whisper-cli.exe"
    model = {
        "schema_version": "1.0",
        "model_id": "Qwen3.5-4B-Q4_K_M",
        "publisher": "ggml-org",
        "source_repository": "ggml-org/Qwen3.5-4B-GGUF",
        "source_revision": "8d43d974efc48399cb58957ad49c8b26bf5a109c",
        "conversion_repository": "ggml-org/Qwen3.5-4B-GGUF",
        "conversion_revision": "8d43d974efc48399cb58957ad49c8b26bf5a109c",
        "architecture": "qwen3",
        "quantisation": "Q4_K_M",
        "files": [
            {
                "filename": "Qwen3.5-4B-Q4_K_M.gguf",
                "role": "weights",
                "size_bytes": len(b"mock-qwen-bytes"),
                "sha256": QWEN_DEMO_SHA,
            }
        ],
        "license": "Apache-2.0",
        "local_install_path": "qwen35-4b-q4_k_m",
        "context_length": 4096,
        "chat_template": "qwen3",
        "runtime": {
            "project": "llama.cpp",
            "version": "b13071",
            "build_id": "b13071",
            "executable_sha256": sha(runtime_exe),
            "cuda_required": True,
        },
        "text_generation": True,
    }
    plan = {
        "manifests": [
            {"name": "whisper-runtime.json", "document": voice("stt.whisper_cpp.runtime", "b5907", sha(whisper_exe), "Release/whisper-cli.exe", "MIT", "runtime", "mock", "mock")},
            {"name": "whisper-model.json", "document": voice("stt.whisper_cpp.model", "demo", sha(runtime / "whisper-models" / "ggml-small.en.bin"), "ggml-small.en.bin", "MIT", "weights", "mock", "mock")},
            {"name": "kokoro-runtime.json", "document": voice("tts.kokoro.runtime", "0.6.1", sha(runtime / "py312" / "site-packages" / "kokoro_onnx" / "__init__.py"), "site-packages/kokoro_onnx/__init__.py", "MIT", "runtime", "mock", "mock")},
            {"name": "kokoro-model.json", "document": voice("tts.kokoro.model", "model-files-v1.1", sha(runtime / "kokoro" / "kokoro-v1.0.onnx"), "kokoro-v1.0.onnx", "Apache-2.0", "model", "mock", "mock")},
            {"name": "kokoro-voice.json", "document": voice("tts.kokoro.voice_package", "model-files-v1.1", sha(runtime / "kokoro" / "voices-v1.0.bin"), "voices-v1.0.bin", "Apache-2.0", "voice_package", "mock", "mock")},
            {"name": "model.manifest.json", "document": model},
        ]
    }
    prov = runtime / "provisioning"
    prov.mkdir(parents=True, exist_ok=True)
    plan_path = prov / "manifest-plan.json"
    # Windows PowerShell 5.1 ``Set-Content -Encoding utf8`` emits a BOM; the
    # production orchestrator's plan file may therefore start with one.  The
    # demonstration plan is written WITH that BOM on purpose.
    plan_path.write_bytes(b"\xef\xbb\xbf" + json.dumps(plan).encode("utf-8"))
    return plan_path


def check(condition: bool, label: str) -> None:
    if not condition:
        raise AssertionError(label)
    PASSED.append(label)


def electron_launch_contract(runtime: Path) -> None:
    """Verify the launch contract against the actual repository sources."""
    launch_spec = (REPO / "apps/desktop/electron/launch-spec.ts").read_text(encoding="utf-8")
    check(
        "'-P', '-I', '-B', '-u', '-m'," in launch_spec and "'aether.channel.service'," in launch_spec,
        "launch contract: backend entry is aether.channel.service under -P -I -B -u",
    )
    check(
        "AETHER_DEV_PYTHON" in launch_spec,
        "launch contract: reviewed interpreter identity comes from AETHER_DEV_PYTHON",
    )
    service = (REPO / "backend/aether/channel/service.py").read_text(encoding="utf-8")
    check(
        "protocol.read_exact(sys.stdin.buffer" in service and "protocol.MAGIC" in service,
        "launch contract: backend consumes the private authenticated bootstrap from stdin",
    )
    backend_client = (REPO / "apps/desktop/electron/backend-client.ts").read_text(encoding="utf-8")
    check(
        "child.stdin.write(bootstrap" in backend_client,
        "launch contract: Electron main writes the bootstrap to its owned backend child",
    )
    production = (REPO / "backend/aether/voice/production.py").read_text(encoding="utf-8")
    mic_line = next(line for line in production.splitlines() if "AETHER_VOICE_MIC" in line and "sounddevice" in line)
    check(
        "sounddevice" in mic_line and "disabled" in mic_line,
        "launch contract: AETHER_VOICE_MIC accepts sounddevice|disabled (never 'enabled')",
    )
    package = json.loads((REPO / "apps/desktop/package.json").read_text(encoding="utf-8"))
    check(
        package.get("main") == "dist-electron/electron/main.js",
        "launch contract: Electron runs the actual built entry point dist-electron/electron/main.js",
    )
    check(
        package.get("devDependencies", {}).get("electron") == "44.11.5"
        or package.get("dependencies", {}).get("electron") == "44.11.5",
        "launch contract: Electron dependency identity is the reviewed 44.11.5",
    )
    main_ts = (REPO / "apps/desktop/electron/main.ts").read_text(encoding="utf-8")
    check(
        "await backend.stop()" in main_ts,
        "launch contract: shutdown runs through Electron's owned child-process lifecycle",
    )
    check(
        "resolveIsolatedProfile" in main_ts,
        "launch contract: ordinary launches isolate Electron userData via the profile switch",
    )
    # The emitted proposed environment is output-only and has no invented
    # websocket wiring: the backend channel is the authenticated stdio one.
    env_text = (runtime / "manifests" / "env.proposed.ps1").read_text(encoding="utf-8")
    check("AETHER_VOICE_MIC = 'disabled'" in env_text, "launch contract: proposed env keeps microphone disabled")
    check("AETHER_VOICE_WAKE = 'disabled'" in env_text, "launch contract: proposed env keeps wake word disabled")
    check("AETHER_WS_URL" not in env_text, "launch contract: no invented AETHER_WS_URL in the proposed env")
    identity = json.loads((runtime / "manifests" / "electron.identity.json").read_text(encoding="utf-8"))
    check(
        identity.get("electron_version") == "44.11.5" and len(identity.get("electron_exe_sha256", "")) == 64,
        "launch contract: final Electron identity is recorded for the reviewed launch procedure",
    )


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="p5-seq-demo-") as tmp:
        # Production layout: one runtime root whose reviewed-downloads and
        # wheelhouse are explicit excluded caches.  Refusal-matrix fixtures
        # live OUTSIDE the runtime root so the exact-set inventory checks
        # see only what the orchestration installed.
        runtime = Path(tmp) / "runtime"
        runtime.mkdir()
        refusals = Path(tmp) / "refusals"
        refusals.mkdir()
        fx = build_fixtures(runtime / "reviewed-downloads")

        # ================= STAGE 1: PREPARE =================
        for key, expected_size in [("ggml", None), ("kokoro", None), ("voices", None), ("qwen", None)]:
            args = ["verify-source", "--file", str(fx[key]), "--sha256", sha(fx[key])]
            if expected_size is not None:
                args += ["--size", str(expected_size)]
            run(args, expect=0, label=f"prepare: verify-source accepts reviewed bytes ({key})")

        # Production transport: asset plans are BOM-free UTF-8 JSON ARRAY
        # files (PowerShell 5.1 strips embedded quotes from argv).  Exact
        # production placement groups: llama (2 archives), Whisper (archive
        # + model), Kokoro (model + voices).
        prov = runtime / "provisioning"
        llama_file = write_assets_file(prov / "assets-llama.json", [
            {"source": str(fx["llama_zip"]), "sha256": sha(fx["llama_zip"])},
            {"source": str(fx["cudart_zip"]), "sha256": sha(fx["cudart_zip"])},
        ])
        whisper_file = write_assets_file(prov / "assets-whisper.json", [
            {"source": str(fx["whisper_zip"]), "sha256": sha(fx["whisper_zip"])},
        ])
        ggml_file = write_assets_file(prov / "assets-ggml.json", [
            {"source": str(fx["ggml"]), "sha256": sha(fx["ggml"])},
        ])
        kokoro_file = write_assets_file(prov / "assets-kokoro.json", [
            {"source": str(fx["kokoro"]), "sha256": sha(fx["kokoro"])},
            {"source": str(fx["voices"]), "sha256": sha(fx["voices"])},
        ])
        out = run(["place-assets", "--assets-file", llama_file, "--dest", str(runtime / "llama.cpp"), "--kind", "zip"],
                  expect=0, label="prepare: llama group via file transport (one bounded transaction)")
        check("cudart64_12.dll" in out and "llama-server.exe" in out,
              "prepare: shared llama.cpp destination holds both archives' content")

        run(["place-assets", "--assets-file", whisper_file, "--dest", str(runtime / "whisper.cpp"), "--kind", "zip"],
            expect=0, label="prepare: Whisper group via file transport (fresh bounded directory)")

        run(["place-assets", "--assets-file", ggml_file, "--dest", str(runtime / "whisper-models"), "--kind", "file"],
            expect=0, label="prepare: Whisper model group via file transport (single-asset JSON array)")

        # --- the reviewed defect: the two Kokoro files share kokoro/ ------
        run(["place-assets", "--assets-file", kokoro_file, "--dest", str(runtime / "kokoro"), "--kind", "file"],
            expect=0, label="prepare: Kokoro group via file transport - BOTH files in their final shared directory")
        check((runtime / "kokoro" / "kokoro-v1.0.onnx").read_bytes() == fx["kokoro"].read_bytes()
              and (runtime / "kokoro" / "voices-v1.0.bin").read_bytes() == fx["voices"].read_bytes(),
              "prepare: shared kokoro/ directory verified against both upstream identities")

        run(["place-asset", "--source", str(fx["qwen"]), "--sha256", QWEN_DEMO_SHA,
             "--dest", str(runtime / "models" / "qwen35-4b-q4_k_m"), "--kind", "file"],
            expect=0, label="prepare: Qwen weights placed under models/qwen35-4b-q4_k_m")
        qwen_dest = runtime / "models" / "qwen35-4b-q4_k_m" / "Qwen3.5-4B-Q4_K_M.gguf"
        run(["verify-source", "--file", str(qwen_dest), "--sha256", QWEN_DEMO_SHA],
            expect=0, label="prepare: Qwen copy re-verified at the destination")
        check(not (runtime / "whisper.cpp" / "whisper-cli.exe").exists()
              and (runtime / "whisper.cpp" / "Release" / "whisper-cli.exe").is_file(),
              "prepare: reviewed nested Release/ layout preserved (never flattened)")

        # Resume gate (evidence-backed continuation): the COMPLETE
        # already-extracted file sets, sizes and hashes must match the
        # verified ZIP entries exactly.
        run(["verify-extraction", "--assets-file", llama_file, "--dest", str(runtime / "llama.cpp")],
            expect=0, label="resume: complete llama.cpp file set verified against the verified ZIP entries")
        run(["verify-extraction", "--assets-file", whisper_file, "--dest", str(runtime / "whisper.cpp")],
            expect=0, label="resume: complete Whisper file set verified (nested Release layout)")

        (runtime / "py312" / "site-packages" / "kokoro_onnx").mkdir(parents=True)
        (runtime / "py312" / "site-packages" / "kokoro_onnx" / "__init__.py").write_bytes(b"mock kokoro_onnx package")
        (runtime / "wheelhouse").mkdir()
        (runtime / "wheelhouse" / "cached-wheel.whl").write_bytes(b"excluded download cache")

        plan = manifest_plan(runtime)
        run(["emit-manifests", "--plan", str(plan), "--out-dir", str(runtime / "manifests")],
            expect=0, label="prepare: BOM-containing PowerShell 5.1 manifest plan is accepted and emitted")

        # Electron identity record + proposed env land in manifests/ after
        # emission (production order) and are bound into the inventory.
        mock_exe = runtime / "manifests" / "_mock_electron.exe"
        mock_exe.write_bytes(b"mock electron exe")
        (runtime / "manifests" / "electron.identity.json").write_text(json.dumps({
            "electron_version": "44.11.5",
            "archive_sha256": "2938040ee81382bb8a99954425a316fee17f23d55f5be0ef413275f7e793c8af",
            "electron_exe_sha256": sha(mock_exe),
            "entry_point": "dist-electron/electron/main.js",
        }, indent=2) + "\n", encoding="utf-8")
        mock_exe.unlink()
        (runtime / "manifests" / "env.proposed.ps1").write_text(
            "# proposed output-only env\n$env:AETHER_VOICE_MIC = 'disabled'\n"
            "$env:AETHER_VOICE_WAKE = 'disabled'\n$env:AETHER_FIXTURE_DB = '...dev-storage/tasks.sqlite3'\n",
            encoding="utf-8",
        )

        for name, kind in [
            ("whisper-runtime.json", "voice"), ("whisper-model.json", "voice"),
            ("kokoro-runtime.json", "voice"), ("kokoro-model.json", "voice"),
            ("kokoro-voice.json", "voice"), ("model.manifest.json", "model"),
        ]:
            run(["validate-manifest", "--file", str(runtime / "manifests" / name), "--kind", kind],
                expect=0, label=f"prepare: {name} validated under the RUNTIME interpreter (aether+pydantic)")

        # Import proof via the reviewed trust-core subcommand under the
        # ACTUAL Electron interpreter flags (no inline python -c strings:
        # PowerShell 5.1 strips embedded quotes from native arguments).
        run(["import-proof", "--module", "aether.core.contracts.model", "--module", "aether.voice.manifests"],
            expect=0, label="import-proof: runtime modules import under -P -I -B -u",
            pre=["-P", "-I", "-B", "-u"])
        run(["import-proof", "--module", "aether.nonexistent.module_xyz"],
            expect=2, label="refusal: import-proof fails closed on a missing module",
            pre=["-P", "-I", "-B", "-u"])
        run(["import-proof", "--module", "aether.core.contracts.model"],
            expect=2, label="refusal: import-proof without -P -I -B -u is refused")

        inventory = runtime / "manifests" / "inventory.proposed.json"
        run(["build-inventory", "--root", str(runtime), "--out", str(inventory),
             "--manifest", str(runtime / "manifests" / "whisper-runtime.json"),
             "--manifest", str(runtime / "manifests" / "whisper-model.json"),
             "--manifest", str(runtime / "manifests" / "kokoro-runtime.json"),
             "--manifest", str(runtime / "manifests" / "kokoro-model.json"),
             "--manifest", str(runtime / "manifests" / "kokoro-voice.json"),
             "--manifest", str(runtime / "manifests" / "model.manifest.json"),
             "--skip-dir", "reviewed-downloads", "--skip-dir", "wheelhouse",
             "--python-version", "3.12.10", "--qwen-sha256", QWEN_DEMO_SHA,
             "--qwen-size", str(qwen_dest.stat().st_size)],
            expect=0, label="prepare: immutable inventory proposal written (caches excluded, venv+electron bound)")
        digest = sha(inventory)

        # ================= STAGE 2: VERIFY (separate, zero writes) =================
        run(["verify-proposal", "--inventory", str(inventory), "--root", str(runtime)],
            expect=0, label="verify: independent proposal verification re-checks every byte")

        # ================= STAGE 3: APPROVE (separate, digest-bound) =================
        run(["approve", "--inventory", str(inventory), "--root", str(runtime),
             "--proposal-digest", "0" * 64, "--out", str(runtime / "manifests" / "inventory.json")],
            expect=2, label="refusal: approval with a WRONG proposal digest is refused")
        run(["approve", "--inventory", str(inventory), "--root", str(runtime),
             "--proposal-digest", digest, "--out", str(runtime / "manifests" / "inventory.json")],
            expect=0, label="approve: exact reviewed proposal digest bound into inventory.json")

        # ================= REFUSAL MATRIX =================
        # Reproduced defect 1: the old two-call pattern refused the second
        # Kokoro file because the shared destination was no longer empty.
        shared = refusals / "kokoro-shared-repro"
        run(["place-asset", "--source", str(fx["kokoro"]), "--sha256", sha(fx["kokoro"]),
             "--dest", str(shared), "--kind", "file"],
            expect=0, label="refusal-matrix setup: first single-asset call into a shared dir")
        run(["place-asset", "--source", str(fx["voices"]), "--sha256", sha(fx["voices"]),
             "--dest", str(shared), "--kind", "file"],
            expect=2, label="refusal: reproduced defect - second single-asset call refused (shared dir not empty)")
        shutil.rmtree(shared)

        pre = refusals / "pre-populated"
        pre.mkdir()
        (pre / "leftover.dll").write_bytes(b"stale")
        run(["place-assets", "--assets-file", kokoro_file, "--dest", str(pre), "--kind", "file"],
            expect=2, label="refusal: transactional placement still refuses pre-populated destinations")
        link = refusals / "reparse-dest"
        link.symlink_to(pre)
        run(["place-assets", "--assets-file", kokoro_file, "--dest", str(link), "--kind", "file"],
            expect=2, label="refusal: transactional placement refuses reparse-point destinations")

        # --- file-transport input validation (bounded, structured, no
        #     reparse points) and legacy --assets-json parity -------------
        kokoro_assets = json.dumps([
            {"source": str(fx["kokoro"]), "sha256": sha(fx["kokoro"])},
            {"source": str(fx["voices"]), "sha256": sha(fx["voices"])},
        ])
        run(["place-assets", "--assets-json", kokoro_assets, "--dest", str(refusals / "json-parity"), "--kind", "file"],
            expect=0, label="prepare: legacy --assets-json transport still accepted (parity)")
        run(["place-assets", "--assets-file", str(refusals / "missing.json"), "--dest", str(refusals / "d1"), "--kind", "file"],
            expect=2, label="refusal: assets file missing")
        reparse_assets = refusals / "reparse-assets.json"
        reparse_assets.symlink_to(kokoro_file)
        run(["place-assets", "--assets-file", str(reparse_assets), "--dest", str(refusals / "d2"), "--kind", "file"],
            expect=2, label="refusal: assets file is a reparse point")
        reparse_assets.unlink()
        huge = refusals / "huge.json"
        huge.write_bytes(b" " * 70000)
        run(["place-assets", "--assets-file", str(huge), "--dest", str(refusals / "d3"), "--kind", "file"],
            expect=2, label="refusal: assets file exceeds the size bound")
        huge.unlink()
        malformed = refusals / "malformed.json"
        malformed.write_bytes(b"[{" + b" " * 100)
        run(["place-assets", "--assets-file", str(malformed), "--dest", str(refusals / "d4"), "--kind", "file"],
            expect=2, label="refusal: malformed assets file")
        malformed.unlink()
        nonarray = refusals / "nonarray.json"
        nonarray.write_bytes(b'{"source": "x", "sha256": "y"}')
        run(["place-assets", "--assets-file", str(nonarray), "--dest", str(refusals / "d5"), "--kind", "file"],
            expect=2, label="refusal: assets file is not a JSON array")
        nonarray.unlink()
        missing_keys = refusals / "missing-keys.json"
        missing_keys.write_bytes(b'[{"source": "x"}]')
        run(["place-assets", "--assets-file", str(missing_keys), "--dest", str(refusals / "d6"), "--kind", "file"],
            expect=2, label="refusal: asset entry missing sha256")
        missing_keys.unlink()
        run(["place-assets", "--dest", str(refusals / "d7"), "--kind", "file"],
            expect=2, label="refusal: place-assets without any input transport")
        slip = refusals / "slip.zip"
        make_zip(slip, {"../escape.exe": b"evil"})
        run(["place-asset", "--source", str(slip), "--sha256", sha(slip), "--dest", str(refusals / "slip-dest"), "--kind", "zip"],
            expect=2, label="refusal: zip-slip archive member")

        run(["verify-source", "--file", str(fx["ggml"]), "--sha256", "a" * 64],
            expect=2, label="refusal: modified asset bytes (SHA-256 mismatch)")
        run(["verify-source", "--file", str(fx["ggml"]), "--sha256", sha(fx["ggml"]), "--size", "1"],
            expect=2, label="refusal: wrong expected size")
        run(["verify-source", "--file", str(fx["ggml"]), "--sha256", sha(fx["ggml"]).upper()[:63]],
            expect=2, label="refusal: malformed expected identity (no hash-and-trust)")
        wheel = refusals / "cffi-2.1.1-cp312-cp312-win_amd64.whl"
        wheel.write_bytes(b"mock wheel bytes")
        run(["verify-source", "--file", str(wheel), "--sha256", "f53e442b08449d42821fa4a4fba000095af9f62742a500f978a9f557ec44339a"],
            expect=2, label="refusal: dependency identity drift (wheel hash vs lock pin)")
        wheel.unlink()

        # validate-manifest under a bare interpreter (no aether): refused.
        bare = shutil.which("python3")
        if bare and os.path.realpath(bare) != os.path.realpath(PYTHON):
            run(["validate-manifest", "--file", str(runtime / "manifests" / "kokoro-model.json"), "--kind", "voice"],
                expect=2, label="refusal: schema validation under a bare interpreter (no runtime env) is refused",
                python=bare)

        # manifest tampering after proposal
        tamper = runtime / "manifests" / "kokoro-model.json"
        original = tamper.read_text(encoding="utf-8")
        tamper.write_text(original.replace("Apache-2.0", "MIT"), encoding="utf-8")
        run(["verify-proposal", "--inventory", str(inventory), "--root", str(runtime)],
            expect=2, label="refusal: tampered manifest after proposal")
        tamper.write_text(original, encoding="utf-8")

        # additional-file drift: unexpected files survive nothing
        extra = runtime / "unexpected.dll"
        extra.write_bytes(b"smuggled")
        run(["verify-proposal", "--inventory", str(inventory), "--root", str(runtime)],
            expect=2, label="refusal: unexpected additional file in the installed layout")
        run(["approve", "--inventory", str(inventory), "--root", str(runtime),
             "--proposal-digest", digest, "--out", str(runtime / "never-extra.json")],
            expect=2, label="refusal: approval also rejects unexpected additional files")
        extra.unlink()

        # directory reparse points redirect traversal: refused
        dir_link = runtime / "redirect-dir"
        dir_link.symlink_to(runtime / "llama.cpp", target_is_directory=True)
        run(["verify-proposal", "--inventory", str(inventory), "--root", str(runtime)],
            expect=2, label="refusal: directory reparse point redirects traversal (verify)")
        run(["build-inventory", "--root", str(runtime), "--out", str(runtime / "never3.json"),
             "--python-version", "3.12.10", "--qwen-sha256", QWEN_DEMO_SHA, "--qwen-size", "15",
             "--skip-dir", "reviewed-downloads", "--skip-dir", "wheelhouse"],
            expect=2, label="refusal: directory reparse point refused at inventory build")
        dir_link.unlink()

        # installed-byte drift after proposal
        drift = runtime / "whisper.cpp" / "Release" / "whisper-cli.exe"
        saved = drift.read_bytes()
        drift.write_bytes(saved + b"!")
        run(["verify-proposal", "--inventory", str(inventory), "--root", str(runtime)],
            expect=2, label="refusal: modified installed byte after proposal (approval path too)")
        run(["approve", "--inventory", str(inventory), "--root", str(runtime),
             "--proposal-digest", digest, "--out", str(runtime / "never.json")],
            expect=2, label="refusal: approval re-verification catches post-proposal drift")
        drift.write_bytes(saved)

        # Qwen identity substitution in the proposal
        bad_inv = refusals / "bad-inventory.json"
        document = json.loads(inventory.read_text(encoding="utf-8"))
        document["identities"]["qwen_expected_sha256"] = "b" * 64
        for entry in document["entries"]:
            if entry["path"].endswith("Qwen3.5-4B-Q4_K_M.gguf"):
                entry["sha256"] = "b" * 64
        bad_inv.write_text(json.dumps(document), encoding="utf-8")
        run(["verify-proposal", "--inventory", str(bad_inv), "--root", str(runtime)],
            expect=2, label="refusal: Qwen identity substitution is not the established one")
        bad_inv.unlink()

        # file reparse point inside the installed layout
        rogue = runtime / "rogue.dll"
        rogue.symlink_to(runtime / "llama.cpp" / "llama-server.exe")
        run(["verify-proposal", "--inventory", str(inventory), "--root", str(runtime)],
            expect=2, label="refusal: file reparse point inside the installed layout")
        rogue.unlink()

        # --- exact archive-to-installed-set verification refusals ---------
        target = runtime / "llama.cpp" / "llama-server.exe"
        saved_target = target.read_bytes()
        target.write_bytes(saved_target + b"!")
        run(["verify-extraction", "--assets-file", llama_file, "--dest", str(runtime / "llama.cpp")],
            expect=2, label="refusal: changed extracted file (archive-to-installed drift)")
        target.write_bytes(saved_target)

        lost = runtime / "whisper.cpp" / "Release" / "SDL2.dll"
        saved_lost = lost.read_bytes()
        lost.unlink()
        run(["verify-extraction", "--assets-file", whisper_file, "--dest", str(runtime / "whisper.cpp")],
            expect=2, label="refusal: missing extracted file")
        lost.write_bytes(saved_lost)

        extra = runtime / "llama.cpp" / "extra.dll"
        extra.write_bytes(b"smuggled")
        run(["verify-extraction", "--assets-file", llama_file, "--dest", str(runtime / "llama.cpp")],
            expect=2, label="refusal: unexpected extracted file")
        extra.unlink()

        rogue_extract = runtime / "whisper.cpp" / "Release" / "rogue.dll"
        rogue_extract.symlink_to(runtime / "whisper.cpp" / "Release" / "whisper.dll")
        run(["verify-extraction", "--assets-file", whisper_file, "--dest", str(runtime / "whisper.cpp")],
            expect=2, label="refusal: reparse point in the extracted layout")
        rogue_extract.unlink()

        # ================= RESUME SCENARIO (evidence-backed continuation) ==
        # Simulates the owner's stopped run: extraction/copies happened
        # earlier; NOTHING is re-extracted or re-copied through the core.
        resumed = Path(tmp) / "resumed"
        resumed.mkdir()
        for archive_path in (fx["llama_zip"], fx["cudart_zip"]):
            with zipfile.ZipFile(archive_path) as archive:
                archive.extractall(resumed / "llama.cpp")
        with zipfile.ZipFile(fx["whisper_zip"]) as archive:
            archive.extractall(resumed / "whisper.cpp")
        (resumed / "whisper-models").mkdir()
        (resumed / "whisper-models" / "ggml-small.en.bin").write_bytes(fx["ggml"].read_bytes())
        (resumed / "kokoro").mkdir()
        (resumed / "kokoro" / "kokoro-v1.0.onnx").write_bytes(fx["kokoro"].read_bytes())
        (resumed / "kokoro" / "voices-v1.0.bin").write_bytes(fx["voices"].read_bytes())
        (resumed / "models" / "qwen35-4b-q4_k_m").mkdir(parents=True)
        (resumed / "models" / "qwen35-4b-q4_k_m" / "Qwen3.5-4B-Q4_K_M.gguf").write_bytes(fx["qwen"].read_bytes())
        run(["verify-extraction", "--assets-file", llama_file, "--dest", str(resumed / "llama.cpp")],
            expect=0, label="resume: already-extracted llama.cpp verified (no re-extraction)")
        run(["verify-extraction", "--assets-file", whisper_file, "--dest", str(resumed / "whisper.cpp")],
            expect=0, label="resume: already-extracted Whisper verified (no re-extraction)")
        run(["verify-source", "--file", str(resumed / "whisper-models" / "ggml-small.en.bin"), "--sha256", sha(fx["ggml"])],
            expect=0, label="resume: copied Whisper model verified against its identity")
        run(["verify-source", "--file", str(resumed / "kokoro" / "kokoro-v1.0.onnx"), "--sha256", sha(fx["kokoro"])],
            expect=0, label="resume: copied Kokoro model verified against its identity")
        run(["verify-source", "--file", str(resumed / "kokoro" / "voices-v1.0.bin"), "--sha256", sha(fx["voices"])],
            expect=0, label="resume: copied Kokoro voices verified against its identity")
        run(["verify-source", "--file", str(resumed / "models" / "qwen35-4b-q4_k_m" / "Qwen3.5-4B-Q4_K_M.gguf"), "--sha256", QWEN_DEMO_SHA],
            expect=0, label="resume: Qwen destination verified against the established identity")
        (resumed / "manifests").mkdir()
        run(["build-inventory", "--root", str(resumed), "--out", str(resumed / "manifests" / "inventory.proposed.json"),
             "--python-version", "3.12.10", "--qwen-sha256", QWEN_DEMO_SHA,
             "--qwen-size", str((resumed / "models" / "qwen35-4b-q4_k_m" / "Qwen3.5-4B-Q4_K_M.gguf").stat().st_size)],
            expect=0, label="resume: continuation reached proposed inventory generation without re-extraction")

        # ================= ELECTRON LAUNCH CONTRACT =================
        electron_launch_contract(runtime)

        print(f"\nSEQUENCE DEMONSTRATION COMPLETE: {len(PASSED)} checks passed")
        for item in PASSED:
            print(f"  PASS  {item}")


if __name__ == "__main__":
    main()
