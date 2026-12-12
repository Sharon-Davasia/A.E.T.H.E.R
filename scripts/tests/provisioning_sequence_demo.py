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


def _update_fixtures(tmp: Path) -> dict:
    """Mock reviewed baseline + corrected source + wheel for the controlled
    backend package update scenario (no real package bytes required)."""
    original_bridge = (
        "class VoiceBridge:\n"
        "    def config_get(self, payload):\n"
        "        return {\"status\": \"ready\", \"config\": {\"followUpWindowSeconds\": 6.0}}\n"
    )
    corrected_bridge = (
        "class VoiceBridge:\n"
        "    @staticmethod\n"
        "    def _follow_up_wire_value(value):\n"
        "        numeric = float(value)\n"
        "        return int(numeric) if numeric.is_integer() else numeric\n"
        "\n"
        "    def config_get(self, payload):\n"
        "        return {\"status\": \"ready\", \"config\": {\"followUpWindowSeconds\": 6}}\n"
    )
    package = {
        "aether/__init__.py": b"# mock aether package\n",
        "aether/channel/__init__.py": b"",
        "aether/channel/voice_bridge.py": original_bridge.encode(),
        "aether/channel/protocol.py": b"# protocol framing (unchanged by the update)\n",
        "aether/common.py": b"# shared helpers (unchanged by the update)\n",
        "aether/core/__init__.py": b"",
        "aether/core/config.py": b"# config (unchanged by the update)\n",
        "aether/voice/__init__.py": b"",
        "aether/voice/production.py": b"# mock production module\n",
        "aether/voice/tts.py": b"# tts glue (unchanged by the update)\n",
    }
    corrected = dict(package)
    corrected["aether/channel/voice_bridge.py"] = corrected_bridge.encode()
    dist_info = {
        "aether_os-0.1.dist-info/METADATA": b"Metadata-Version: 2.1\nName: aether-os\nVersion: 0.1\n",
        "aether_os-0.1.dist-info/RECORD": b"aether/__init__.py,,\n",
        "aether_os-0.1.dist-info/INSTALLER": b"mock-installer\n",
    }
    # The corrected wheel's installation metadata differs byte-for-byte from
    # the approved one (real updates change RECORD/METADATA/INSTALLER), so
    # continuation states exercise two coherent top-level groups.
    updated_dist_info = {
        "aether_os-0.1.dist-info/METADATA": b"Metadata-Version: 2.1\nName: aether-os\nVersion: 0.1.1\n",
        "aether_os-0.1.dist-info/RECORD": b"aether/channel/voice_bridge.py,sha256=corrected,\n",
        "aether_os-0.1.dist-info/INSTALLER": b"mock-installer-updated\n",
    }
    return {"package": package, "corrected": corrected, "dist_info": dist_info,
            "updated_dist_info": updated_dist_info}


def _write_tree(base: Path, files: dict[str, bytes]) -> None:
    for rel, data in files.items():
        target = base / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


def _make_wheel(path: Path, files: dict[str, bytes]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        for rel, data in sorted(files.items()):
            archive.writestr(rel, data)


def package_update_scenario(tmp: Path) -> None:
    """Controlled backend package update over an APPROVED mock runtime root:
    stage -> apply -> verify -> approve -> recover, with the focused refusal
    matrix (modified baseline, unrelated-file drift, wrong wheel identity,
    approval mismatch, recovery behaviour)."""
    fx = _update_fixtures(tmp)
    root = Path(tmp) / "update-runtime"
    site = root / "py312" / "site-packages"
    _write_tree(site, fx["package"])
    _write_tree(site, fx["dist_info"])
    (root / "models" / "qwen35-4b-q4_k_m").mkdir(parents=True)
    (root / "models" / "qwen35-4b-q4_k_m" / "Qwen3.5-4B-Q4_K_M.gguf").write_bytes(b"mock-qwen-update")
    (root / "manifests").mkdir()
    for mock_name, mock_body in (
        ("whisper-runtime.json", '{"component": "stt"}'),
        ("whisper-model.json", '{"component": "stt-model"}'),
        ("kokoro-runtime.json", '{"component": "tts"}'),
        ("kokoro-model.json", '{"component": "tts-model"}'),
        ("kokoro-voice.json", '{"component": "voice"}'),
        ("model.manifest.json", '{"model_id": "mock"}'),
    ):
        (root / "manifests" / mock_name).write_text(mock_body + "\n", encoding="utf-8")
    env_proposed = root / "manifests" / "env.proposed.ps1"
    env_proposed.write_text("# proposed env\n$env:AETHER_VOICE_MIC = 'disabled'\n", encoding="utf-8")
    (root / "wheelhouse").mkdir()

    proposed = root / "manifests" / "inventory.proposed.json"
    run(["build-inventory", "--root", str(root), "--out", str(proposed),
         "--manifest", str(root / "manifests" / "whisper-runtime.json"),
         "--manifest", str(root / "manifests" / "whisper-model.json"),
         "--manifest", str(root / "manifests" / "kokoro-runtime.json"),
         "--manifest", str(root / "manifests" / "kokoro-model.json"),
         "--manifest", str(root / "manifests" / "kokoro-voice.json"),
         "--manifest", str(root / "manifests" / "model.manifest.json"),
         "--skip-dir", "reviewed-downloads", "--skip-dir", "wheelhouse",
         "--python-version", "3.12.10", "--qwen-sha256", hashlib.sha256(b"mock-qwen-update").hexdigest(),
         "--qwen-size", str((root / "models" / "qwen35-4b-q4_k_m" / "Qwen3.5-4B-Q4_K_M.gguf").stat().st_size)],
        expect=0, label="package-update: approved baseline inventory proposed")
    approved_inv = root / "manifests" / "inventory.json"
    run(["verify-proposal", "--inventory", str(proposed), "--root", str(root)],
        expect=0, label="package-update: baseline proposal verified")
    base_digest = sha(proposed)
    run(["approve", "--inventory", str(proposed), "--root", str(root),
         "--proposal-digest", base_digest, "--out", str(approved_inv)],
        expect=0, label="package-update: baseline approved (digest-bound)")
    proposal_digest = sha(proposed)
    approved_file_digest = sha(approved_inv)
    env_digest = sha(env_proposed)

    # Post-approval artifacts accounted by the update procedure: the adopted
    # env.ps1 and the development storage (presence/size only, never read).
    # env.ps1 is built EXACTLY as the original approve writes it: the
    # env.proposed.ps1 lines followed by the six approved manifest pins.
    approved_doc = json.loads((root / "manifests" / "inventory.json").read_text(encoding="utf-8"))
    pin_map = (
        ("whisper-runtime.json", "AETHER_VOICE_STT_RUNTIME_MANIFEST_SHA256"),
        ("whisper-model.json", "AETHER_VOICE_STT_MODEL_MANIFEST_SHA256"),
        ("kokoro-runtime.json", "AETHER_VOICE_KOKORO_RUNTIME_MANIFEST_SHA256"),
        ("kokoro-model.json", "AETHER_VOICE_KOKORO_MODEL_MANIFEST_SHA256"),
        ("kokoro-voice.json", "AETHER_VOICE_KOKORO_VOICE_MANIFEST_SHA256"),
        ("model.manifest.json", "AETHER_CODING_MODEL_MANIFEST_SHA256"),
    )
    env_lines = (root / "manifests" / "env.proposed.ps1").read_text(encoding="ascii").splitlines()
    for pin_key, pin_name in pin_map:
        env_lines.append(f"$env:{pin_name} = '{approved_doc['manifests'][pin_key]}'")
    (root / "manifests" / "env.ps1").write_text("\n".join(env_lines) + "\n", encoding="ascii")
    (root / "dev-storage").mkdir()
    (root / "dev-storage" / "tasks.sqlite3").write_bytes(b"private-db-bytes")
    (root / "dev-storage" / "tasks.sqlite3-wal").write_bytes(b"private-wal")

    # Reviewed corrected source as its own clean git checkout.
    checkout = Path(tmp) / "update-source"
    backend_src = checkout / "backend"
    _write_tree(backend_src, fx["corrected"])
    subprocess.run(["git", "-C", str(checkout), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(checkout), "config", "user.email", "demo@example.invalid"], check=True)
    subprocess.run(["git", "-C", str(checkout), "config", "user.name", "Demo"], check=True)
    subprocess.run(["git", "-C", str(checkout), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(checkout), "commit", "-q", "-m", "corrected source"], check=True)
    commit = subprocess.run(["git", "-C", str(checkout), "rev-parse", "HEAD"],
                            capture_output=True, text=True, check=True).stdout.strip()

    wheel_files = dict(fx["corrected"])
    wheel_files.update(fx["updated_dist_info"])
    wheel = root / "package-update" / "wheel" / "aether_os-0.1-py3-none-any.whl"
    _make_wheel(wheel, wheel_files)

    def stage_args(wheel_path: Path = wheel, commit_sha: str = commit) -> list[str]:
        return ["stage-package-update", "--root", str(root), "--site-packages", str(site),
                "--checkout", str(checkout), "--source", str(backend_src),
                "--wheel", str(wheel_path), "--proposed-inventory", str(proposed),
                "--approved-inventory", str(approved_inv), "--env-proposed", str(env_proposed),
                "--expected-proposal-digest", proposal_digest, "--expected-env-digest", env_digest,
                "--expected-source-commit", commit_sha]

    def update_args(command: str, staged: str) -> list[str]:
        return [command, "--root", str(root), "--site-packages", str(site), "--wheel", str(wheel),
                "--proposed-inventory", str(proposed), "--approved-inventory", str(approved_inv),
                "--env-proposed", str(env_proposed), "--expected-proposal-digest", proposal_digest,
                "--expected-env-digest", env_digest, "--expected-staged-digest", staged]

    revised = root / "manifests" / "inventory.revised.proposed.json"

    # ---- preflight: baseline + source identity BEFORE any wheel build -----
    run(["preflight-package-update", "--root", str(root), "--site-packages", str(site),
         "--checkout", str(checkout), "--source", str(backend_src),
         "--proposed-inventory", str(proposed), "--approved-inventory", str(approved_inv),
         "--env-proposed", str(env_proposed), "--expected-proposal-digest", proposal_digest,
         "--expected-env-digest", env_digest, "--expected-source-commit", commit],
        expect=0,
        label="package-update: preflight verifies baseline integrity and reviewed source identity before the wheel build (zero writes)")

    # ---- focused refusal matrix on the pristine approved baseline ---------

    # ---- P0-2: the approved document must equal the verified proposal ----
    installed_bridge = site / "aether" / "channel" / "voice_bridge.py"
    saved_approved = approved_inv.read_bytes()
    saved_installed_pristine = installed_bridge.read_bytes()
    forged = json.loads(saved_approved)
    forged["approved"] = dict(forged["approved"], approved_utc="1999-01-01T00:00:00+00:00")
    forged["skip_dirs"] = sorted(set(forged["skip_dirs"]) | {"py312"})
    forged["entries"] = [
        dict(e, sha256=hashlib.sha256(b"forged bytes\n").hexdigest(), size=len(b"forged bytes\n"))
        if e["path"] == "py312/site-packages/aether/channel/voice_bridge.py" else e
        for e in forged["entries"]
    ]
    approved_inv.write_text(json.dumps(forged, indent=2) + "\n", encoding="utf-8")
    installed_bridge.write_bytes(b"forged bytes\n")
    out = run(stage_args(), expect=2,
              label="refusal: forged approved inventory (modified approved entries and metadata) does not bind the baseline")
    check("does not equal the hash-verified original proposal" in out,
          "refusal: the forged-approved refusal names the proposal-equivalence violation")
    approved_inv.write_bytes(saved_approved)
    installed_bridge.write_bytes(saved_installed_pristine)
    extra_meta = json.loads(saved_approved)
    extra_meta["approved"] = dict(extra_meta["approved"], note="unvalidated extra metadata")
    approved_inv.write_text(json.dumps(extra_meta, indent=2) + "\n", encoding="utf-8")
    out = run(stage_args(), expect=2,
              label="refusal: extra approval metadata field is refused (exact approval metadata set)")
    check("exactly approved_utc and proposal_digest" in out,
          "refusal: the metadata refusal names the exact expected metadata set")
    approved_inv.write_bytes(saved_approved)

    # ---- P0-3: adopted environment configuration is fully validated ------
    saved_env_ps1 = (root / "manifests" / "env.ps1").read_bytes()

    def env_refusal(new_lines: list[str], label: str, message: str) -> None:
        (root / "manifests" / "env.ps1").write_text("\n".join(new_lines) + "\n", encoding="ascii")
        out = run(stage_args(), expect=2, label=label)
        check(message in out, label + " (named refusal)")
        check(installed_bridge.read_bytes() == saved_installed_pristine,
              label + " (live package byte-identical)")

    correct_env = saved_env_ps1.decode("ascii").splitlines()
    env_refusal([l if not l.startswith("$env:AETHER_VOICE_MIC") else "$env:AETHER_VOICE_MIC = 'enabled'"
                 for l in correct_env],
                "refusal: modified adopted configuration (env.ps1 value drift) is refused before package mutation",
                "modified value in adopted env.ps1")
    env_refusal([l for l in correct_env if not l.startswith("$env:AETHER_VOICE_MIC")],
                "refusal: removed assignment in adopted env.ps1 is refused",
                "removed assignment in adopted env.ps1")
    env_refusal(correct_env + ["$env:AETHER_VOICE_MIC = 'disabled'"],
                "refusal: duplicate assignment in adopted env.ps1 is refused",
                "duplicate assignment in adopted env.ps1")
    env_refusal([l if "AETHER_CODING_MODEL_MANIFEST_SHA256" not in l
                 else "$env:AETHER_CODING_MODEL_MANIFEST_SHA256 = '" + "0" * 64 + "'"
                 for l in correct_env],
                "refusal: altered manifest pin in adopted env.ps1 is refused",
                "altered manifest pin in adopted env.ps1")
    env_refusal(correct_env + ["$env:AETHER_UNRELATED = 'smuggled'"],
                "refusal: unrelated configuration addition in adopted env.ps1 is refused",
                "unrelated configuration addition in adopted env.ps1")
    (root / "manifests" / "env.ps1").write_bytes(saved_env_ps1)
    run(["recover-package-update", "--root", str(root), "--site-packages", str(site),
         "--proposed-inventory", str(proposed), "--approved-inventory", str(approved_inv),
         "--env-proposed", str(env_proposed), "--expected-proposal-digest", proposal_digest,
         "--expected-env-digest", env_digest],
        expect=2, label="refusal: recovery without a bounded backup is refused")

    saved_env = env_proposed.read_bytes()
    env_proposed.write_bytes(saved_env + b"# tampered\n")
    run(stage_args(), expect=2, label="refusal: modified baseline (env.proposed.ps1 drift) refuses staging")
    env_proposed.write_bytes(saved_env)

    saved_proposal = proposed.read_bytes()
    proposed.write_bytes(saved_proposal + b" ")
    run(stage_args(), expect=2, label="refusal: modified baseline (inventory.proposed.json drift) refuses staging")
    proposed.write_bytes(saved_proposal)

    saved_installed = installed_bridge.read_bytes()
    installed_bridge.write_bytes(saved_installed + b"# manual edit\n")
    run(stage_args(), expect=2, label="refusal: manual untracked modification of installed Python source")
    installed_bridge.write_bytes(saved_installed)

    rogue = root / "unrelated.dll"
    rogue.write_bytes(b"smuggled")
    run(stage_args(), expect=2, label="refusal: unrelated additional file before the update")
    rogue.unlink()

    run(stage_args(commit_sha="a" * 40), expect=2,
        label="refusal: reviewed source commit mismatch")

    stray = checkout / "backend" / "untracked.txt"
    stray.write_bytes(b"unreviewed")
    run(stage_args(), expect=2, label="refusal: unclean source checkout (unreviewed source drift)")
    stray.unlink()

    wrong_wheel = Path(tmp) / "wrong.whl"
    bad_files = dict(wheel_files)
    bad_files["aether/channel/voice_bridge.py"] = b"not the reviewed bytes\n"
    _make_wheel(wrong_wheel, bad_files)
    run(stage_args(wheel_path=wrong_wheel), expect=2,
        label="refusal: wheel package contents not matching the reviewed source bytes")
    rogue_wheel = Path(tmp) / "rogue.whl"
    rogue_files = dict(wheel_files)
    rogue_files["rogue.txt"] = b"out of area"
    _make_wheel(rogue_wheel, rogue_files)
    run(stage_args(wheel_path=rogue_wheel), expect=2,
        label="refusal: wheel member outside the AETHER package area")
    rogue_wheel.unlink()

    # ---- stage (owner-authorized staging, zero installation writes) -------
    out = run(stage_args(), expect=0,
              label="package-update: staged wheel bound to the reviewed source bytes and original approval")
    staged_record = json.loads(out)
    staged_digest = staged_record["staged_record_sha256"]
    check(staged_record["source_commit"] == commit,
          "package-update: staged record binds the reviewed source commit")

    run(stage_args(), expect=2, label="refusal: staging is immutable once recorded")

    # ---- apply refusal matrix --------------------------------------------
    run(update_args("apply-package-update", "0" * 64) + ["--out-revised", str(revised)],
        expect=2, label="refusal: apply with a wrong staged-record digest (approval mismatch)")
    saved_wheel = wheel.read_bytes()
    wheel.write_bytes(saved_wheel + b"tampered")
    run(update_args("apply-package-update", staged_digest) + ["--out-revised", str(revised)],
        expect=2, label="refusal: wrong wheel identity (wheel bytes drifted from the staged record)")
    wheel.write_bytes(saved_wheel)

    # ---- output-artifact freshness before mutation ------------------------
    dummy_revised = root / "manifests" / "inventory.revised.proposed.json"
    dummy_revised.write_text('{"schema": "aether.phase5.inventory-revised/1"}\n', encoding="utf-8")
    out = run(update_args("apply-package-update", staged_digest) + ["--out-revised", str(dummy_revised)],
              expect=2, label="refusal: apply with a pre-existing revised proposal is refused before package mutation")
    check("already exists" in out and installed_bridge.read_bytes() == saved_installed,
          "refusal: pre-existing revised proposal leaves the live package byte-identical")
    dummy_revised.unlink()

    # ---- apply (the single owner-authorized mutation) ---------------------
    out = run(update_args("apply-package-update", staged_digest) + ["--out-revised", str(revised)],
              expect=0, label="package-update: bounded backup, controlled install, complete reconciliation")
    applied = json.loads(out)
    backup_manifest = root / "package-update" / "backup" / "backup-manifest.json"
    check(backup_manifest.is_file(),
          "package-update: bounded backup manifest recorded")
    check((root / "package-update" / "backup" / "aether" / "channel" / "voice_bridge.py").read_bytes()
          == saved_installed,
          "package-update: backup holds the exact pre-update package bytes")
    check(b"_follow_up_wire_value" in installed_bridge.read_bytes(),
          "package-update: corrected module installed in the package area")
    check(revised.is_file() and applied["changed"]["updated"] == [
        "py312/site-packages/aether/channel/voice_bridge.py",
        "py312/site-packages/aether_os-0.1.dist-info/INSTALLER",
        "py312/site-packages/aether_os-0.1.dist-info/METADATA",
        "py312/site-packages/aether_os-0.1.dist-info/RECORD",
    ], "package-update: revised inventory binds the exact package delta")
    revised_doc = json.loads(revised.read_text(encoding="utf-8"))
    check(revised_doc["schema"] == "aether.phase5.inventory-revised/1",
          "package-update: revised inventory is separately identified")
    check(revised_doc["package_update"]["source_commit"] == commit
          and revised_doc["package_update"]["wheel"]["sha256"] == sha(wheel),
          "package-update: revised inventory binds the new package, wheel and source commit")
    check(revised_doc["baseline"]["proposal_digest"] == proposal_digest
          and revised_doc["accounted"]["env_ps1"]["sha256"] == sha(root / "manifests" / "env.ps1"),
          "package-update: revised inventory binds the original approval and accounts env.ps1")
    dev_seen = {e["path"] for e in revised_doc["accounted"]["dev_storage"]}
    check(dev_seen == {"dev-storage/tasks.sqlite3", "dev-storage/tasks.sqlite3-wal"},
          "package-update: development storage accounted by presence/size without reading contents")

    # ---- independent verification (zero writes) --------------------------
    out = run(update_args("verify-package-update", staged_digest)
              + ["--revised-inventory", str(revised)],
              expect=0, label="package-update: independent verification of the revised proposal")
    revised_digest = json.loads(out)["revised_proposal_digest"]

    # ---- post-update drift refusals --------------------------------------
    saved_qwen = (root / "models" / "qwen35-4b-q4_k_m" / "Qwen3.5-4B-Q4_K_M.gguf").read_bytes()
    (root / "models" / "qwen35-4b-q4_k_m" / "Qwen3.5-4B-Q4_K_M.gguf").write_bytes(saved_qwen + b"!")
    run(update_args("verify-package-update", staged_digest) + ["--revised-inventory", str(revised)],
        expect=2, label="refusal: unrelated-file drift after the update (non-package byte)")
    (root / "models" / "qwen35-4b-q4_k_m" / "Qwen3.5-4B-Q4_K_M.gguf").write_bytes(saved_qwen)

    rogue2 = root / "rogue2.dll"
    rogue2.write_bytes(b"smuggled")
    run(update_args("verify-package-update", staged_digest) + ["--revised-inventory", str(revised)],
        expect=2, label="refusal: unrelated additional file after the update")
    rogue2.unlink()

    saved_updated = installed_bridge.read_bytes()
    installed_bridge.write_bytes(b"class VoiceBridge: pass\n")
    run(update_args("verify-package-update", staged_digest) + ["--revised-inventory", str(revised)],
        expect=2, label="refusal: package-area drift after the update")
    installed_bridge.write_bytes(saved_updated)

    # ---- digest-bound approval of the revised proposal -------------------
    revised_approved = root / "manifests" / "inventory.revised.json"
    run(update_args("approve-package-update", staged_digest)
        + ["--revised-inventory", str(revised), "--proposal-digest", "b" * 64,
           "--out", str(revised_approved)],
        expect=2, label="refusal: revised approval with a WRONG digest is refused")
    run(update_args("approve-package-update", staged_digest)
        + ["--revised-inventory", str(revised), "--proposal-digest", revised_digest,
           "--out", str(revised_approved)],
        expect=2,
        label="refusal: revised approval without a completed corrected-module proof record is refused")
    proof_record = root / "package-update" / "import-proof-record.json"
    out = run(["import-proof", "--module", "aether.channel.voice_bridge",
               "--expect-attr", "aether.channel.voice_bridge:VoiceBridge._follow_up_wire_value",
               "--approval", str(approved_inv), "--record", str(proof_record)],
              expect=2,
              label="refusal: import proof refuses the original approval as binding material",
              pre=["-P", "-I", "-B", "-u"])
    check("does not authorize the updated package bytes" in out,
          "refusal: the original-approval refusal names the authorization boundary")
    run(["import-proof", "--module", "aether.channel.voice_bridge",
         "--expect-attr", "aether.channel.voice_bridge:VoiceBridge._follow_up_wire_value",
         "--approval", str(revised), "--record", str(proof_record)],
        expect=0,
        label="import-proof: corrected-module proof bound to the revised approval (record written)",
        pre=["-P", "-I", "-B", "-u"])
    saved_proof = proof_record.read_bytes()
    stale = json.loads(saved_proof)
    stale["approval_sha256"] = "0" * 64
    proof_record.write_text(json.dumps(stale, indent=2) + "\n", encoding="utf-8")
    run(update_args("approve-package-update", staged_digest)
        + ["--revised-inventory", str(revised), "--proposal-digest", revised_digest,
           "--out", str(revised_approved), "--proof-record", str(proof_record)],
        expect=2, label="refusal: proof record not bound to this revised proposal is refused")
    proof_record.write_bytes(saved_proof)
    out = run(update_args("approve-package-update", staged_digest)
              + ["--revised-inventory", str(revised), "--proposal-digest", revised_digest,
                 "--out", str(revised_approved), "--proof-record", str(proof_record)],
              expect=0, label="package-update: digest-bound revised approval written (proof completed first)")
    approved_revised = json.loads((root / "manifests" / "inventory.revised.json").read_text(encoding="utf-8"))
    check(sha(root / "manifests" / "inventory.revised.json") == json.loads(out).get("approved_revised_sha256")
          and approved_revised["approved"]["proposal_digest"] == revised_digest
          and approved_revised["approved"]["source_commit"] == commit
          and approved_revised["approved"]["original_approved_inventory_sha256"] == sha(approved_inv),
          "package-update: revised approval binds package, source commit and the original approval")
    run(update_args("approve-package-update", staged_digest)
        + ["--revised-inventory", str(revised), "--proposal-digest", revised_digest,
           "--out", str(revised_approved), "--proof-record", str(proof_record)],
        expect=2, label="refusal: revised approval is immutable once written")
    check(sha(proposed) == proposal_digest and sha(approved_inv) == approved_file_digest
          and sha(env_proposed) == env_digest,
          "package-update: original proposal and approval artifacts preserved unchanged")

    # ---- recovery refusal matrix (live package byte-identical each time) --
    def recover_args() -> list[str]:
        return ["recover-package-update", "--root", str(root), "--site-packages", str(site),
                "--proposed-inventory", str(proposed), "--approved-inventory", str(approved_inv),
                "--env-proposed", str(env_proposed), "--expected-proposal-digest", proposal_digest,
                "--expected-env-digest", env_digest]

    backup_root = root / "package-update" / "backup"
    saved_backup_bridge = (backup_root / "aether" / "channel" / "voice_bridge.py").read_bytes()
    saved_manifest = backup_manifest.read_bytes()

    gone = backup_root / "aether" / "channel" / "voice_bridge.py"
    gone_bytes = gone.read_bytes()
    gone.unlink()
    run(recover_args(), expect=2,
        label="refusal: missing backup member is refused before any live package deletion")
    check(installed_bridge.read_bytes() == saved_updated,
          "refusal: missing backup member leaves the live package byte-identical")
    gone.write_bytes(gone_bytes)

    gone.write_bytes(saved_backup_bridge + b"drifted")
    run(recover_args(), expect=2,
        label="refusal: modified backup member is refused before any live package deletion")
    check(installed_bridge.read_bytes() == saved_updated,
          "refusal: modified backup member leaves the live package byte-identical")
    gone.write_bytes(saved_backup_bridge)

    manifest_doc = json.loads(saved_manifest)
    manifest_doc["files"][0]["sha256"] = "0" * 64
    backup_manifest.write_text(json.dumps(manifest_doc, indent=2) + "\n", encoding="utf-8")
    run(recover_args(), expect=2,
        label="refusal: modified backup manifest is refused before any live package deletion")
    check(installed_bridge.read_bytes() == saved_updated,
          "refusal: modified backup manifest leaves the live package byte-identical")
    backup_manifest.write_bytes(saved_manifest)

    rogue_backup = backup_root / "rogue.txt"
    rogue_backup.write_bytes(b"smuggled")
    run(recover_args(), expect=2,
        label="refusal: unexpected backup member is refused before any live package deletion")
    check(installed_bridge.read_bytes() == saved_updated,
          "refusal: unexpected backup member leaves the live package byte-identical")
    rogue_backup.unlink()

    # ---- ordinary rollback: realistic package (unchanged modules plus one
    #      corrected module), complete staging, NO interruption ------------
    out = run(recover_args(), expect=0,
              label="package-update: ordinary rollback restores the exact original package (unchanged modules plus one corrected module)")
    check(installed_bridge.read_bytes() == saved_installed
          and (site / "aether" / "common.py").read_bytes() == fx["package"]["aether/common.py"]
          and (site / "aether" / "core" / "config.py").read_bytes() == fx["package"]["aether/core/config.py"]
          and (site / "aether_os-0.1.dist-info" / "METADATA").read_bytes()
          == fx["dist_info"]["aether_os-0.1.dist-info/METADATA"],
          "package-update: exact original restoration after an ordinary rollback")
    # re-arm the post-update state for the continuation matrix below
    _write_tree(site, fx["corrected"])
    _write_tree(site, fx["updated_dist_info"])

    # ---- interrupted replacement: verification refuses, recovery resumes --
    staging = root / "package-update" / "recovery-staging"
    replaced = root / "package-update" / "recovery-replaced-interrupted"
    (replaced).mkdir(parents=True)
    shutil.move(str(site / "aether"), str(replaced / "aether"))
    shutil.copytree(backup_root / "aether", staging / "aether")
    shutil.copytree(backup_root / "aether_os-0.1.dist-info", staging / "aether_os-0.1.dist-info")
    run(update_args("verify-package-update", staged_digest) + ["--revised-inventory", str(revised)],
        expect=2, label="refusal: interrupted replacement is not accepted by verification")
    out = run(recover_args(), expect=0,
              label="package-update: recovery resumes an interrupted replacement and completes exact restoration")
    recovered = json.loads(out)
    check(recovered["changed_vs_approved"] == {"added": [], "removed": [], "updated": []}
          and installed_bridge.read_bytes() == saved_installed,
          "package-update: recovered state matches the original approved baseline byte-for-byte")

    # ---- interruption AFTER a completed top-level swap (review P0) -------
    # State: `aether` already swapped in (live original; its old bytes are
    # preserved in that run's replaced-evidence dir); the metadata top is
    # NOT yet swapped (live updated, its staged original still waiting).
    sim_replaced = root / "package-update" / "recovery-replaced-b"
    _write_tree(sim_replaced, {k: v for k, v in fx["corrected"].items() if k.startswith("aether/")})
    _write_tree(site, fx["updated_dist_info"])
    staging = root / "package-update" / "recovery-staging"
    _write_tree(staging, fx["dist_info"])
    run(update_args("verify-package-update", staged_digest) + ["--revised-inventory", str(revised)],
        expect=2, label="refusal: mixed replacement state is not accepted by verification")
    out = run(recover_args(), expect=0,
              label="package-update: recovery resumes an interruption after a completed swap and completes exact restoration")
    check(out and installed_bridge.read_bytes() == saved_installed
          and (site / "aether_os-0.1.dist-info" / "METADATA").read_bytes()
          == fx["dist_info"]["aether_os-0.1.dist-info/METADATA"],
          "package-update: exact original restoration after the completed-swap interruption")

    # ---- interruption AFTER the final move, before completion recording --
    (root / "package-update" / "recovery-staging").mkdir()
    run(recover_args(), expect=0,
        label="package-update: recovery completes after the final move before completion recording")
    check(installed_bridge.read_bytes() == saved_installed,
          "package-update: exact original restoration after the final-move interruption")

    # ---- ambiguous mixed directory is refused (live unchanged) -----------
    staging = root / "package-update" / "recovery-staging"
    _write_tree(staging, fx["dist_info"])
    _write_tree(staging, {"aether/channel/voice_bridge.py": fx["package"]["aether/channel/voice_bridge.py"]})
    _write_tree(site, {"aether/channel/voice_bridge.py": fx["corrected"]["aether/channel/voice_bridge.py"]})
    _write_tree(site, fx["updated_dist_info"])
    run(recover_args(), expect=2,
        label="refusal: ambiguous mixed replacement state within a top-level directory is refused")
    check((site / "aether" / "channel" / "voice_bridge.py").read_bytes()
          == fx["corrected"]["aether/channel/voice_bridge.py"]
          and (site / "aether_os-0.1.dist-info" / "METADATA").read_bytes()
          == fx["updated_dist_info"]["aether_os-0.1.dist-info/METADATA"],
          "refusal: ambiguous mixed state leaves the live package byte-identical")
    shutil.rmtree(staging)

    # ---- missing continuation member is refused (live unchanged) ---------
    staging = root / "package-update" / "recovery-staging"
    shutil.rmtree(site / "aether")
    _write_tree(staging, fx["dist_info"])
    run(recover_args(), expect=2,
        label="refusal: missing replacement member in continuation is refused")
    check(not (site / "aether").exists()
          and (site / "aether_os-0.1.dist-info" / "METADATA").read_bytes()
          == fx["updated_dist_info"]["aether_os-0.1.dist-info/METADATA"],
          "refusal: missing continuation member leaves the live package byte-identical")
    shutil.rmtree(staging)
    _write_tree(site, fx["package"])
    _write_tree(site, fx["dist_info"])

    # ---- unexpected staged member is refused (live byte-identical) -------
    staging = root / "package-update" / "recovery-staging"
    shutil.copytree(backup_root / "aether", staging / "aether")
    shutil.copytree(backup_root / "aether_os-0.1.dist-info", staging / "aether_os-0.1.dist-info")
    (staging / "rogue.txt").write_bytes(b"smuggled")
    run(recover_args(), expect=2,
        label="refusal: unexpected staged replacement member is refused before any live package deletion")
    check(installed_bridge.read_bytes() == saved_installed,
          "refusal: unexpected staged member leaves the live package byte-identical")
    shutil.rmtree(staging)

    # ---- drifted replacement staging is refused (live byte-identical) -----
    shutil.copytree(backup_root / "aether", staging / "aether")
    (staging / "aether" / "channel" / "voice_bridge.py").write_bytes(b"drifted staging")
    run(recover_args(), expect=2,
        label="refusal: recovery with a drifted replacement staging area is refused")
    check(installed_bridge.read_bytes() == saved_installed,
          "refusal: drifted staging leaves the live package byte-identical")
    shutil.rmtree(staging)

    out = run(recover_args(), expect=0,
              label="package-update: recovery is repeatable (backup evidence preserved)")
    check(backup_manifest.is_file() and sha(backup_manifest) == applied["backup_manifest_sha256"],
          "package-update: backup evidence preserved through recovery")
    check(len(list((root / "package-update").glob("recovery-record-*.json"))) >= 4,
          "package-update: previous recovery evidence is preserved (per-run recovery records)")
    check((root / "package-update" / "recovery-replaced-b").is_dir()
          and (root / "package-update" / "recovery-replaced-interrupted").is_dir(),
          "package-update: replaced-package evidence is preserved (per-run evidence directories)")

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
        run(["import-proof", "--module", "aether.channel.voice_bridge",
             "--expect-attr", "aether.channel.voice_bridge:VoiceBridge._follow_up_wire_value"],
            expect=0, label="import-proof: corrected module attribute verified under -P -I -B -u",
            pre=["-P", "-I", "-B", "-u"])
        run(["import-proof", "--module", "aether.channel.voice_bridge",
             "--expect-attr", "aether.channel.voice_bridge:VoiceBridge.no_such_attr"],
            expect=2, label="refusal: expected module attribute missing (uncorrected module)",
            pre=["-P", "-I", "-B", "-u"])
        run(["import-proof", "--module", "aether.channel.voice_bridge",
             "--expect-attr", "malformed-spec"],
            expect=2, label="refusal: malformed expected-attribute spec")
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

        # ================= CONTROLLED BACKEND PACKAGE UPDATE =============
        package_update_scenario(Path(tmp))
        package_update_changed_set_scenario(Path(tmp))

        print(f"\nSEQUENCE DEMONSTRATION COMPLETE: {len(PASSED)} checks passed")
        for item in PASSED:
            print(f"  PASS  {item}")


# ================= CHANGED-FILE-SET SUCCESSOR SCENARIO (P5-N18) ==============
CS_BASE_BRIDGE = (
    "class VoiceBridge:\n"
    "    def config_get(self, payload):\n"
    "        return {\"status\": \"ready\"}\n"
)
CS_MOD_BRIDGE = (
    "class VoiceBridge:\n"
    "    @staticmethod\n"
    "    def _follow_up_wire_value(value):\n"
    "        numeric = float(value)\n"
    "        return int(numeric) if numeric.is_integer() else numeric\n"
    "\n"
    "    def config_get(self, payload):\n"
    "        return {\"status\": \"ready\"}\n"
)
CS_SUCCESSOR_BRIDGE = (
    "class VoiceBridge:\n"
    "    @staticmethod\n"
    "    def _follow_up_wire_value(value):\n"
    "        numeric = float(value)\n"
    "        return int(numeric) if numeric.is_integer() else numeric\n"
    "\n"
    "    def config_get(self, payload):\n"
    "        return {\"status\": \"ready\", \"generation\": 2}\n"
)


def cs_sets() -> dict:
    """A genuinely changed package file set: one unchanged module, one
    modified module, one legitimately added module, one removed module and
    package metadata - a same-file-set update is deliberately insufficient."""
    base = {
        "aether/__init__.py": b"# mock aether package\n",
        "aether/channel/__init__.py": b"",
        "aether/channel/voice_bridge.py": CS_BASE_BRIDGE.encode(),
        "aether/common.py": b"# shared helpers (unchanged by the update)\n",
        "aether/voice/__init__.py": b"",
        "aether/voice/production.py": b"# mock production module (removed by the update)\n",
        "aether/voice/tts.py": b"# tts glue (unchanged by the update)\n",
    }
    update = dict(base)
    update["aether/channel/voice_bridge.py"] = CS_MOD_BRIDGE.encode()
    update["aether/voice/capture_boundary.py"] = (
        b"# synthetic capture boundary (legitimately added)\n"
    )
    del update["aether/voice/production.py"]
    successor = dict(update)
    successor["aether/channel/voice_bridge.py"] = CS_SUCCESSOR_BRIDGE.encode()
    successor["aether/voice/boundary_v2.py"] = b"# second generation boundary (added)\n"
    dist_0 = {
        "aether_os-0.1.dist-info/METADATA": b"Metadata-Version: 2.1\nName: aether-os\nVersion: 0.1\n",
        "aether_os-0.1.dist-info/RECORD": b"aether/__init__.py,,\n",
        "aether_os-0.1.dist-info/INSTALLER": b"mock-installer\n",
    }
    dist_1 = {
        "aether_os-0.1.dist-info/METADATA": b"Metadata-Version: 2.1\nName: aether-os\nVersion: 0.1.1\n",
        "aether_os-0.1.dist-info/RECORD": b"aether/channel/voice_bridge.py,sha256=changed-set,\n",
        "aether_os-0.1.dist-info/INSTALLER": b"mock-installer-updated\n",
    }
    dist_2 = {
        "aether_os-0.1.dist-info/METADATA": b"Metadata-Version: 2.1\nName: aether-os\nVersion: 0.1.2\n",
        "aether_os-0.1.dist-info/RECORD": b"aether/voice/boundary_v2.py,sha256=fresh,\n",
        "aether_os-0.1.dist-info/INSTALLER": b"mock-installer-fresh\n",
    }
    return {"base": base, "update": update, "successor": successor,
            "dist_0": dist_0, "dist_1": dist_1, "dist_2": dist_2}


def cs_checkout(name: str, files: dict[str, bytes], tmp: Path) -> tuple[Path, Path, str]:
    checkout = Path(tmp) / name
    backend_src = checkout / "backend"
    _write_tree(backend_src, files)
    for cmd in (["init", "-q"], ["config", "user.email", "demo@example.invalid"],
                ["config", "user.name", "Demo"], ["add", "-A"],
                ["commit", "-q", "-m", name]):
        subprocess.run(["git", "-C", str(checkout), *cmd], check=True)
    commit = subprocess.run(["git", "-C", str(checkout), "rev-parse", "HEAD"],
                            capture_output=True, text=True, check=True).stdout.strip()
    return checkout, backend_src, commit


def package_update_changed_set_scenario(tmp: Path) -> dict:
    """P5-N18: a complete successor transaction whose wheel changes the
    package FILE SET (unchanged + modified + added + removed + metadata),
    exercised against the existing package layout AND a differently nested
    synthetic site-packages layout, with exact added/removed/updated
    classification, a failure-closed negative matrix, a failed application
    with verified recovery, and a fresh successor transaction from the
    restored approved baseline (the failed transaction is never reused)."""
    results: dict[str, dict] = {}
    for nested in (False, True):
        label = "nested-layout" if nested else "existing-layout"
        results[label] = cs_sequence(Path(tmp) / label, nested=nested, label=label)
    return results


def cs_sequence(base_tmp: Path, *, nested: bool, label: str) -> dict:
    sets = cs_sets()
    base_tmp.mkdir(parents=True, exist_ok=True)
    root = Path(base_tmp) / "update-runtime"
    site = (root / "py312" / "Lib" / "site-packages") if nested else (root / "py312" / "site-packages")
    site_rel = site.relative_to(root).as_posix() + "/"
    _write_tree(site, sets["base"])
    _write_tree(site, sets["dist_0"])
    (root / "models" / "qwen35-4b-q4_k_m").mkdir(parents=True)
    qwen = root / "models" / "qwen35-4b-q4_k_m" / "Qwen3.5-4B-Q4_K_M.gguf"
    qwen.write_bytes(b"mock-qwen-changed-set")
    (root / "manifests").mkdir()
    for mock_name, mock_body in (
        ("whisper-runtime.json", '{"component": "stt"}'),
        ("whisper-model.json", '{"component": "stt-model"}'),
        ("kokoro-runtime.json", '{"component": "tts"}'),
        ("kokoro-model.json", '{"component": "tts-model"}'),
        ("kokoro-voice.json", '{"component": "voice"}'),
        ("model.manifest.json", '{"model_id": "mock"}'),
    ):
        (root / "manifests" / mock_name).write_text(mock_body + "\n", encoding="utf-8")
    env_proposed = root / "manifests" / "env.proposed.ps1"
    env_proposed.write_text("# proposed env\n$env:AETHER_VOICE_MIC = 'disabled'\n", encoding="utf-8")
    (root / "wheelhouse").mkdir()

    proposed = root / "manifests" / "inventory.proposed.json"
    manifest_args: list[str] = []
    for mock_name in ("whisper-runtime.json", "whisper-model.json", "kokoro-runtime.json",
                      "kokoro-model.json", "kokoro-voice.json", "model.manifest.json"):
        manifest_args += ["--manifest", str(root / "manifests" / mock_name)]
    run(["build-inventory", "--root", str(root), "--out", str(proposed), *manifest_args,
         "--skip-dir", "reviewed-downloads", "--skip-dir", "wheelhouse",
         "--python-version", "3.12.10", "--qwen-sha256",
         hashlib.sha256(b"mock-qwen-changed-set").hexdigest(),
         "--qwen-size", str(qwen.stat().st_size)],
        expect=0, label=f"changed-set/{label}: baseline inventory proposed")
    approved_inv = root / "manifests" / "inventory.json"
    run(["verify-proposal", "--inventory", str(proposed), "--root", str(root)],
        expect=0, label=f"changed-set/{label}: baseline proposal verified")
    proposal_digest = sha(proposed)
    run(["approve", "--inventory", str(proposed), "--root", str(root),
         "--proposal-digest", proposal_digest, "--out", str(approved_inv)],
        expect=0, label=f"changed-set/{label}: baseline approved (digest-bound)")
    approved_file_digest = sha(approved_inv)
    env_digest = sha(env_proposed)
    approved_doc = json.loads(approved_inv.read_text(encoding="utf-8"))
    pin_map = (
        ("whisper-runtime.json", "AETHER_VOICE_STT_RUNTIME_MANIFEST_SHA256"),
        ("whisper-model.json", "AETHER_VOICE_STT_MODEL_MANIFEST_SHA256"),
        ("kokoro-runtime.json", "AETHER_VOICE_KOKORO_RUNTIME_MANIFEST_SHA256"),
        ("kokoro-model.json", "AETHER_VOICE_KOKORO_MODEL_MANIFEST_SHA256"),
        ("kokoro-voice.json", "AETHER_VOICE_KOKORO_VOICE_MANIFEST_SHA256"),
        ("model.manifest.json", "AETHER_CODING_MODEL_MANIFEST_SHA256"),
    )
    env_lines = env_proposed.read_text(encoding="ascii").splitlines()
    for pin_key, pin_name in pin_map:
        env_lines.append(f"$env:{pin_name} = '{approved_doc['manifests'][pin_key]}'")
    (root / "manifests" / "env.ps1").write_text("\n".join(env_lines) + "\n", encoding="ascii")
    (root / "dev-storage").mkdir()
    (root / "dev-storage" / "tasks.sqlite3").write_bytes(b"private-db-bytes")
    (root / "dev-storage" / "tasks.sqlite3-wal").write_bytes(b"private-wal")

    checkout, backend_src, commit = cs_checkout(f"cs-{label}", sets["update"], base_tmp)
    wheel_files = dict(sets["update"])
    wheel_files.update(sets["dist_1"])
    wheel = root / "package-update" / "wheel" / "aether_os-0.1-py3-none-any.whl"
    _make_wheel(wheel, wheel_files)
    checkout2, backend_src2, commit2 = cs_checkout(f"cs-{label}-fresh", sets["successor"], base_tmp)
    wheel2_files = dict(sets["successor"])
    wheel2_files.update(sets["dist_2"])
    wheel2 = root / "package-update" / "wheel" / "aether_os-0.2-py3-none-any.whl"
    _make_wheel(wheel2, wheel2_files)

    def common() -> list[str]:
        return ["--root", str(root), "--site-packages", str(site),
                "--proposed-inventory", str(proposed), "--approved-inventory", str(approved_inv),
                "--env-proposed", str(env_proposed),
                "--expected-proposal-digest", proposal_digest,
                "--expected-env-digest", env_digest]

    def stage_args(txn: str, wheel_path: Path, checkout_dir: Path, src_dir: Path,
                   commit_sha: str) -> list[str]:
        return ["stage-package-update", *common(), "--checkout", str(checkout_dir),
                "--source", str(src_dir), "--wheel", str(wheel_path),
                "--expected-source-commit", commit_sha,
                "--transaction", txn, "--expected-approved-digest", approved_file_digest]

    def update_args(command: str, staged: str, txn: str, wheel_path: Path) -> list[str]:
        return [command, *common(), "--wheel", str(wheel_path),
                "--expected-staged-digest", staged,
                "--transaction", txn, "--expected-approved-digest", approved_file_digest]

    def recover_args(txn: str) -> list[str]:
        return ["recover-package-update", *common(),
                "--transaction", txn, "--expected-approved-digest", approved_file_digest]

    txn = f"p5n18-changed-{label}"
    txn_failed = f"p5n18-failed-{label}"
    txn_fresh = f"p5n18-fresh-{label}"
    ws = root / "package-update" / "transactions"

    # ---- baseline preflight (the wrapper runs this internally inside
    #      StagePackageUpdate; exercised here as part of the full sequence) --
    run(["preflight-package-update", *common(), "--checkout", str(checkout),
         "--source", str(backend_src), "--expected-source-commit", commit],
        expect=0, label=f"changed-set/{label}: baseline preflight before staging")

    # ---- the full successor transaction over the CHANGED file set ---------
    out = run(stage_args(txn, wheel, checkout, backend_src, commit), expect=0,
              label=f"changed-set/{label}: changed-file-set wheel staged")
    staged_digest = json.loads(out)["staged_record_sha256"]
    revised = ws / txn / "inventory.revised.proposed.json"
    out = run(update_args("apply-package-update", staged_digest, txn, wheel)
              + ["--out-revised", str(revised)], expect=0,
              label=f"changed-set/{label}: application with a genuinely changed package file set")
    applied = json.loads(out)
    changed = applied["changed"]
    expected_changed = {
        "added": [site_rel + "aether/voice/capture_boundary.py"],
        "removed": [site_rel + "aether/voice/production.py"],
        "updated": sorted([
            site_rel + "aether/channel/voice_bridge.py",
            site_rel + "aether_os-0.1.dist-info/INSTALLER",
            site_rel + "aether_os-0.1.dist-info/METADATA",
            site_rel + "aether_os-0.1.dist-info/RECORD",
        ]),
    }
    check(changed == expected_changed,
          f"changed-set/{label}: exact changed classification {changed!r}")
    out = run(update_args("verify-package-update", staged_digest, txn, wheel)
              + ["--revised-inventory", str(revised)], expect=0,
              label=f"changed-set/{label}: verification accepts the changed file set")
    revised_digest = json.loads(out)["revised_proposal_digest"]

    # ---- negative regressions: still fail closed --------------------------
    rogue = site / "aether" / "voice" / "rogue_extra.py"
    rogue.write_bytes(b"# non-wheel module (must fail closed)\n")
    out = run(update_args("verify-package-update", staged_digest, txn, wheel)
              + ["--revised-inventory", str(revised)], expect=2,
              label=f"changed-set/{label}: unexpected non-wheel module refused")
    check("unexpected file in the package area" in out,
          f"changed-set/{label}: unexpected-module refusal names the violation")
    rogue.unlink()

    common_py = site / "aether" / "common.py"
    saved_common = common_py.read_bytes()
    common_py.unlink()
    out = run(update_args("verify-package-update", staged_digest, txn, wheel)
              + ["--revised-inventory", str(revised)], expect=2,
              label=f"changed-set/{label}: missing member refused")
    check("package file missing" in out,
          f"changed-set/{label}: missing-member refusal names the violation")
    common_py.write_bytes(saved_common)

    saved_bridge = (site / "aether" / "channel" / "voice_bridge.py").read_bytes()
    (site / "aether" / "channel" / "voice_bridge.py").write_bytes(saved_bridge + b"drifted")
    out = run(update_args("verify-package-update", staged_digest, txn, wheel)
              + ["--revised-inventory", str(revised)], expect=2,
              label=f"changed-set/{label}: modified member refused")
    check("package file drift" in out,
          f"changed-set/{label}: modified-member refusal names the violation")
    (site / "aether" / "channel" / "voice_bridge.py").write_bytes(saved_bridge)

    whisper = root / "manifests" / "whisper-runtime.json"
    saved_whisper = whisper.read_bytes()
    whisper.write_bytes(saved_whisper + b"drift")
    out = run(update_args("verify-package-update", staged_digest, txn, wheel)
              + ["--revised-inventory", str(revised)], expect=2,
              label=f"changed-set/{label}: unrelated runtime drift refused")
    check("drift" in out,
          f"changed-set/{label}: unrelated-drift refusal names the violation")
    whisper.write_bytes(saved_whisper)

    link = site / "aether" / "voice" / "evil_link.py"
    link.symlink_to("capture_boundary.py")
    out = run(update_args("verify-package-update", staged_digest, txn, wheel)
              + ["--revised-inventory", str(revised)], expect=2,
              label=f"changed-set/{label}: reparse point refused")
    check("reparse point" in out,
          f"changed-set/{label}: reparse-point refusal names the violation")
    link.unlink()

    bad_wheel = Path(base_tmp) / "path-violation.whl"
    bad_files = dict(wheel_files)
    bad_files["../evil.py"] = b"# path violation\n"
    _make_wheel(bad_wheel, bad_files)
    run(stage_args(f"p5n18-path-{label}", bad_wheel, checkout, backend_src, commit), expect=2,
        label=f"changed-set/{label}: unsafe wheel member path refused")

    out = run(update_args("verify-package-update", staged_digest, txn, wheel)
              + ["--revised-inventory", str(revised)], expect=0,
              label=f"changed-set/{label}: state restored after negative matrix (verification green)")

    # ---- digest-bound approval with the corrected-module proof ------------
    proof_record = ws / txn / "import-proof-record.json"
    run(["import-proof", "--module", "aether.channel.voice_bridge",
         "--expect-attr", "aether.channel.voice_bridge:VoiceBridge._follow_up_wire_value",
         "--approval", str(revised), "--record", str(proof_record)],
        expect=0, label=f"changed-set/{label}: corrected-module import proof (post-apply)",
        pre=["-P", "-I", "-B", "-u"])
    revised_approved = ws / txn / "inventory.revised.json"
    out = run(update_args("approve-package-update", staged_digest, txn, wheel)
              + ["--revised-inventory", str(revised), "--proposal-digest", revised_digest,
                 "--out", str(revised_approved), "--proof-record", str(proof_record)],
        expect=0, label=f"changed-set/{label}: digest-bound revised approval written")
    check(json.loads(out).get("approved_revised_sha256") == sha(revised_approved),
          f"changed-set/{label}: revised approval digest bound")

    # ---- recovery and exact baseline verification -------------------------
    out = run(recover_args(txn), expect=0,
              label=f"changed-set/{label}: recovery after the approved update")
    recovered = json.loads(out)
    check(recovered["changed_vs_approved"] == {"added": [], "removed": [], "updated": []},
          f"changed-set/{label}: recovered state matches the approved baseline exactly")
    check((site / "aether" / "voice" / "production.py").read_bytes()
          == sets["base"]["aether/voice/production.py"]
          and not (site / "aether" / "voice" / "capture_boundary.py").exists()
          and (site / "aether" / "channel" / "voice_bridge.py").read_bytes()
          == sets["base"]["aether/channel/voice_bridge.py"],
          f"changed-set/{label}: exact baseline package bytes restored")
    run(["preflight-package-update", *common(), "--checkout", str(checkout),
         "--source", str(backend_src), "--expected-source-commit", commit],
        expect=0, label=f"changed-set/{label}: exact baseline verification after recovery")

    # ---- FAILED application -> verified recovery -> FRESH successor -------
    out = run(stage_args(txn_failed, wheel, checkout, backend_src, commit), expect=0,
              label=f"changed-set/{label}: failed-transaction staging (own namespace)")
    staged_failed = json.loads(out)["staged_record_sha256"]
    failed_ws = ws / txn_failed
    revised_failed = failed_ws / "inventory.revised.proposed.json"
    run(update_args("apply-package-update", staged_failed, txn_failed, wheel)
        + ["--out-revised", str(revised_failed)], expect=0,
        label=f"changed-set/{label}: failed-transaction application completed before interruption")
    # interruption: the updated tree is displaced mid-procedure (crash)
    replaced = failed_ws / "recovery-replaced-interrupted"
    replaced.mkdir(parents=True)
    shutil.move(str(site / "aether"), str(replaced / "aether"))
    backup_root = failed_ws / "backup"
    staging = failed_ws / "recovery-staging"
    shutil.copytree(backup_root / "aether", staging / "aether")
    shutil.copytree(backup_root / "aether_os-0.1.dist-info", staging / "aether_os-0.1.dist-info")
    out = run(update_args("verify-package-update", staged_failed, txn_failed, wheel)
              + ["--revised-inventory", str(revised_failed)], expect=2,
              label=f"changed-set/{label}: interrupted replacement refused by verification")
    out = run(recover_args(txn_failed), expect=0,
              label=f"changed-set/{label}: recovery resumes the failed application and restores exactly")
    recovered_failed = json.loads(out)
    check(recovered_failed["changed_vs_approved"] == {"added": [], "removed": [], "updated": []}
          and (site / "aether" / "voice" / "production.py").exists(),
          f"changed-set/{label}: failed application recovered to the approved baseline")

    # fresh successor transaction from the restored baseline - a different
    # transaction id and a different wheel; the failed transaction is never
    # reused or overwritten.
    out = run(stage_args(txn_fresh, wheel2, checkout2, backend_src2, commit2), expect=0,
              label=f"changed-set/{label}: fresh successor transaction staged from the restored baseline")
    staged_fresh = json.loads(out)["staged_record_sha256"]
    revised_fresh = ws / txn_fresh / "inventory.revised.proposed.json"
    out = run(update_args("apply-package-update", staged_fresh, txn_fresh, wheel2)
              + ["--out-revised", str(revised_fresh)], expect=0,
              label=f"changed-set/{label}: fresh successor application")
    changed_fresh = json.loads(out)["changed"]
    expected_fresh = {
        "added": sorted([site_rel + "aether/voice/boundary_v2.py",
                         site_rel + "aether/voice/capture_boundary.py"]),
        "removed": [site_rel + "aether/voice/production.py"],
        "updated": sorted([
            site_rel + "aether/channel/voice_bridge.py",
            site_rel + "aether_os-0.1.dist-info/INSTALLER",
            site_rel + "aether_os-0.1.dist-info/METADATA",
            site_rel + "aether_os-0.1.dist-info/RECORD",
        ]),
    }
    check(changed_fresh == expected_fresh,
          f"changed-set/{label}: fresh successor exact changed classification {changed_fresh!r}")
    out = run(update_args("verify-package-update", staged_fresh, txn_fresh, wheel2)
              + ["--revised-inventory", str(revised_fresh)], expect=0,
              label=f"changed-set/{label}: fresh successor verification")
    fresh_digest = json.loads(out)["revised_proposal_digest"]
    proof_fresh = ws / txn_fresh / "import-proof-record.json"
    run(["import-proof", "--module", "aether.channel.voice_bridge",
         "--expect-attr", "aether.channel.voice_bridge:VoiceBridge._follow_up_wire_value",
         "--approval", str(revised_fresh), "--record", str(proof_fresh)],
        expect=0, label=f"changed-set/{label}: fresh successor import proof",
        pre=["-P", "-I", "-B", "-u"])
    run(update_args("approve-package-update", staged_fresh, txn_fresh, wheel2)
        + ["--revised-inventory", str(revised_fresh), "--proposal-digest", fresh_digest,
           "--out", str(ws / txn_fresh / "inventory.revised.json"),
           "--proof-record", str(proof_fresh)],
        expect=0, label=f"changed-set/{label}: fresh successor digest-bound approval")
    check((failed_ws / "backup" / "backup-manifest.json").is_file()
          and revised_failed.is_file()
          and any(failed_ws.glob("recovery-record-*.json")),
          f"changed-set/{label}: failed transaction evidence preserved (not reused or overwritten)")

    return {"changed": changed, "expected_changed": expected_changed,
            "changed_fresh": changed_fresh, "expected_fresh": expected_fresh,
            "failed_transaction_evidence": True}


if __name__ == "__main__":
    main()
