#!/usr/bin/env python3
"""Mock-fixture demonstration of the Phase 5 provisioning sequence.

Executes the REAL trust core (``scripts/phase5_provision.py``) through the
complete preparation -> proposal -> approval sequence with mock asset
fixtures, and asserts every documented refusal: modified assets, wrong
sizes, hash-and-trust attempts, pre-populated destinations, reparse points,
zip-slip members, tampered manifests, dependency-identity drift, wrong
proposal digests and Qwen-identity substitution.

Run:  <python-with-aether> scripts/tests/provisioning_sequence_demo.py
Executed on Linux in the development environment (honest scope: the
Windows-only orchestration layer - SID ACL lockdown, pip/venv mechanics,
Electron placement - is NOT exercised here and is not claimed).
"""

from __future__ import annotations

import hashlib
import json
import os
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


def run(args: list[str], *, expect: int, label: str) -> str:
    completed = subprocess.run(
        [PYTHON, str(CORE), *args], capture_output=True, text=True, timeout=120
    )
    if completed.returncode != expect:
        raise AssertionError(
            f"{label}: expected exit {expect}, got {completed.returncode}\n"
            f"stdout={completed.stdout}\nstderr={completed.stderr}"
        )
    PASSED.append(label)
    return completed.stdout + completed.stderr


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def make_zip(path: Path, members: dict[str, bytes]) -> None:
    with zipfile.ZipFile(path, "w") as archive:
        for name, payload in members.items():
            archive.writestr(name, payload)


def build_fixtures(root: Path) -> dict[str, Path]:
    assets = root / "reviewed-downloads"
    assets.mkdir(parents=True)
    fixtures = {}
    fixtures["llama_zip"] = assets / "llama-mock.zip"
    make_zip(
        fixtures["llama_zip"],
        {"llama-server.exe": b"mock llama server binary", "cudart64_12.dll": b"mock cudart"},
    )
    fixtures["whisper_zip"] = assets / "whisper-mock.zip"
    make_zip(
        fixtures["whisper_zip"],
        {"whisper-cli.exe": b"mock whisper cli", "libblas.dll": b"mock blas"},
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


def manifest_plan(root: Path) -> Path:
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

    runtime_exe = root / "runtime" / "llama.cpp" / "llama-server.exe"
    whisper_exe = root / "runtime" / "whisper.cpp" / "whisper-cli.exe"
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
                "size": None,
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
    model["files"][0].pop("size")
    plan = {
        "manifests": [
            {"name": "whisper-runtime.json", "document": voice("stt.whisper_cpp.runtime", "b5907", sha(whisper_exe), "whisper-cli.exe", "MIT", "runtime", "mock", "mock")},
            {"name": "whisper-model.json", "document": voice("stt.whisper_cpp.model", "demo", sha(root / "runtime" / "whisper-models" / "ggml-small.en.bin"), "ggml-small.en.bin", "MIT", "weights", "mock", "mock")},
            {"name": "kokoro-runtime.json", "document": voice("tts.kokoro.runtime", "0.6.1", sha(root / "runtime" / "py312" / "site-packages" / "kokoro_onnx" / "__init__.py"), "site-packages/kokoro_onnx/__init__.py", "MIT", "runtime", "mock", "mock")},
            {"name": "kokoro-model.json", "document": voice("tts.kokoro.model", "model-files-v1.1", sha(root / "runtime" / "kokoro" / "kokoro-v1.0.onnx"), "kokoro-v1.0.onnx", "Apache-2.0", "model", "mock", "mock")},
            {"name": "kokoro-voice.json", "document": voice("tts.kokoro.voice_package", "model-files-v1.1", sha(root / "runtime" / "kokoro" / "voices-v1.0.bin"), "voices-v1.0.bin", "Apache-2.0", "voice_package", "mock", "mock")},
            {"name": "model.manifest.json", "document": model},
        ]
    }
    plan_path = root / "manifest-plan.json"
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    return plan_path


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="p5-seq-demo-") as tmp:
        root = Path(tmp)
        fx = build_fixtures(root)
        runtime = root / "runtime"
        runtime.mkdir()

        # ---------------- preparation sequence (happy path) ----------------
        run(["verify-source", "--file", str(fx["ggml"]), "--sha256", sha(fx["ggml"]), "--size", str(fx["ggml"].stat().st_size)],
            expect=0, label="prepare: verify-source accepts reviewed bytes")
        run(["place-asset", "--source", str(fx["llama_zip"]), "--sha256", sha(fx["llama_zip"]), "--dest", str(runtime / "llama.cpp"), "--kind", "zip"],
            expect=0, label="prepare: llama archive extracted into fresh bounded directory")
        run(["place-asset", "--source", str(fx["whisper_zip"]), "--sha256", sha(fx["whisper_zip"]), "--dest", str(runtime / "whisper.cpp"), "--kind", "zip"],
            expect=0, label="prepare: whisper archive extracted into fresh bounded directory")
        (runtime / "whisper-models").mkdir()
        (runtime / "whisper-models" / "ggml-small.en.bin").write_bytes(fx["ggml"].read_bytes())
        (runtime / "kokoro").mkdir()
        (runtime / "kokoro" / "kokoro-v1.0.onnx").write_bytes(fx["kokoro"].read_bytes())
        (runtime / "kokoro" / "voices-v1.0.bin").write_bytes(fx["voices"].read_bytes())
        (runtime / "models" / "qwen35-4b-q4_k_m").mkdir(parents=True)
        qwen_dest = runtime / "models" / "qwen35-4b-q4_k_m" / "Qwen3.5-4B-Q4_K_M.gguf"
        qwen_dest.write_bytes(fx["qwen"].read_bytes())
        run(["verify-source", "--file", str(qwen_dest), "--sha256", QWEN_DEMO_SHA, "--size", str(qwen_dest.stat().st_size)],
            expect=0, label="prepare: Qwen copy re-verified at the destination")
        (runtime / "py312" / "site-packages" / "kokoro_onnx").mkdir(parents=True)
        (runtime / "py312" / "site-packages" / "kokoro_onnx" / "__init__.py").write_bytes(b"mock kokoro_onnx package")

        plan = manifest_plan(root)
        run(["emit-manifests", "--plan", str(plan), "--out-dir", str(runtime / "manifests")],
            expect=0, label="prepare: manifests emitted from verified identities")
        for name, kind in [
            ("whisper-runtime.json", "voice"), ("whisper-model.json", "voice"),
            ("kokoro-runtime.json", "voice"), ("kokoro-model.json", "voice"),
            ("kokoro-voice.json", "voice"), ("model.manifest.json", "model"),
        ]:
            run(["validate-manifest", "--file", str(runtime / "manifests" / name), "--kind", kind],
                expect=0, label=f"prepare: {name} validated against the backend Pydantic schema")
        inventory = runtime / "manifests" / "inventory.proposed.json"
        run(["build-inventory", "--root", str(runtime), "--out", str(inventory),
             "--manifest", str(runtime / "manifests" / "model.manifest.json"),
             "--python-version", "3.12.10", "--qwen-sha256", QWEN_DEMO_SHA, "--qwen-size", str(qwen_dest.stat().st_size)],
            expect=0, label="prepare: immutable inventory proposal written")
        digest = sha(inventory)
        run(["verify-proposal", "--inventory", str(inventory), "--root", str(runtime)],
            expect=0, label="verify: independent proposal verification re-checks every byte")

        # ---------------- approval (digest-bound) ----------------
        run(["approve", "--inventory", str(inventory), "--root", str(runtime),
             "--proposal-digest", "0" * 64, "--out", str(runtime / "manifests" / "inventory.json")],
            expect=2, label="refusal: approval with a WRONG proposal digest is refused")
        run(["approve", "--inventory", str(inventory), "--root", str(runtime),
             "--proposal-digest", digest, "--out", str(runtime / "manifests" / "inventory.json")],
            expect=0, label="approve: exact reviewed proposal digest bound into inventory.json")

        # ---------------- refusal matrix ----------------
        run(["verify-source", "--file", str(fx["ggml"]), "--sha256", "a" * 64],
            expect=2, label="refusal: modified asset bytes (SHA-256 mismatch)")
        run(["verify-source", "--file", str(fx["ggml"]), "--sha256", sha(fx["ggml"]), "--size", "1"],
            expect=2, label="refusal: wrong expected size")
        run(["verify-source", "--file", str(fx["ggml"]), "--sha256", sha(fx["ggml"]).upper()[:63]],
            expect=2, label="refusal: malformed expected identity (no hash-and-trust)")

        pre = root / "pre-populated"
        pre.mkdir()
        (pre / "leftover.dll").write_bytes(b"stale")
        run(["place-asset", "--source", str(fx["whisper_zip"]), "--sha256", sha(fx["whisper_zip"]), "--dest", str(pre), "--kind", "zip"],
            expect=2, label="refusal: pre-populated destination")
        link = root / "reparse-dest"
        link.symlink_to(pre)
        run(["place-asset", "--source", str(fx["whisper_zip"]), "--sha256", sha(fx["whisper_zip"]), "--dest", str(link), "--kind", "zip"],
            expect=2, label="refusal: reparse-point destination")
        slip = root / "slip.zip"
        make_zip(slip, {"../escape.exe": b"evil"})
        run(["place-asset", "--source", str(slip), "--sha256", sha(slip), "--dest", str(root / "slip-dest"), "--kind", "zip"],
            expect=2, label="refusal: zip-slip archive member")

        wheel = root / "cffi-2.1.1-cp312-cp312-win_amd64.whl"
        wheel.write_bytes(b"mock wheel bytes")
        run(["verify-source", "--file", str(wheel), "--sha256", "f53e442b08449d42821fa4a4fba000095af9f62742a500f978a9f557ec44339a"],
            expect=2, label="refusal: dependency identity drift (wheel hash vs lock pin)")

        # manifest tampering after proposal
        tamper = runtime / "manifests" / "kokoro-model.json"
        original = tamper.read_text(encoding="utf-8")
        tamper.write_text(original.replace("Apache-2.0", "MIT"), encoding="utf-8")
        run(["verify-proposal", "--inventory", str(inventory), "--root", str(runtime)],
            expect=2, label="refusal: tampered manifest after proposal")
        tamper.write_text(original, encoding="utf-8")

        # installed-byte drift after proposal
        drift = runtime / "whisper.cpp" / "whisper-cli.exe"
        saved = drift.read_bytes()
        drift.write_bytes(saved + b"!")
        run(["verify-proposal", "--inventory", str(inventory), "--root", str(runtime)],
            expect=2, label="refusal: modified installed byte after proposal (approval path too)")
        run(["approve", "--inventory", str(inventory), "--root", str(runtime),
             "--proposal-digest", digest, "--out", str(root / "never.json")],
            expect=2, label="refusal: approval re-verification catches post-proposal drift")
        drift.write_bytes(saved)

        # Qwen identity substitution in the proposal
        bad_inv = root / "bad-inventory.json"
        document = json.loads(inventory.read_text(encoding="utf-8"))
        document["identities"]["qwen_expected_sha256"] = "b" * 64
        for entry in document["entries"]:
            if entry["path"].endswith("Qwen3.5-4B-Q4_K_M.gguf"):
                entry["sha256"] = "b" * 64
        bad_inv.write_text(json.dumps(document), encoding="utf-8")
        run(["verify-proposal", "--inventory", str(bad_inv), "--root", str(runtime)],
            expect=2, label="refusal: Qwen identity substitution is not the established one")

        # reparse point inside the installed layout
        rogue = runtime / "rogue.dll"
        rogue.symlink_to(runtime / "llama.cpp" / "llama-server.exe")
        run(["build-inventory", "--root", str(runtime), "--out", str(root / "never2.json"),
             "--python-version", "3.12.10", "--qwen-sha256", QWEN_DEMO_SHA, "--qwen-size", "15"],
            expect=2, label="refusal: reparse point inside the installed layout")
        rogue.unlink()

        print(f"\nSEQUENCE DEMONSTRATION COMPLETE: {len(PASSED)} checks passed")
        for item in PASSED:
            print(f"  PASS  {item}")


if __name__ == "__main__":
    main()
