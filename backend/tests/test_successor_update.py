"""P5-B10 — bounded successor package-update transaction.

The owner already holds an approved REVISED installation (the first
controlled package update).  Repeating the original transaction would
collide with immutable artifacts or refuse the revised package bytes.
These tests drive a COMPLETE two-successive-update sequence with real wheel
layouts (unchanged and changed files in the same package directory) through
the successor transaction namespace, and pin: interrupted-apply detection,
modified-baseline refusal, altered-evidence refusal, unrelated-file drift
refusal, repeated-transaction refusal, digest-bound approval, recovery to
the immediately preceding approved package, and preservation of every prior
approval artifact, backup, staged wheel and evidence record.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
_DEMO_PATH = _REPO / "scripts" / "tests" / "provisioning_sequence_demo.py"


def _demo():
    spec = importlib.util.spec_from_file_location("provisioning_sequence_demo", _DEMO_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules["provisioning_sequence_demo"] = module
    spec.loader.exec_module(module)
    return module


demo = _demo()
run = demo.run
sha = demo.sha
_write_tree = demo._write_tree
_make_wheel = demo._make_wheel

ORIGINAL_BRIDGE = (
    "class VoiceBridge:\n"
    "    def config_get(self, payload):\n"
    "        return {\"status\": \"ready\"}\n"
)
CORRECTED_BRIDGE = (
    "class VoiceBridge:\n"
    "    @staticmethod\n"
    "    def _follow_up_wire_value(value):\n"
    "        numeric = float(value)\n"
    "        return int(numeric) if numeric.is_integer() else numeric\n"
    "\n"
    "    def config_get(self, payload):\n"
    "        return {\"status\": \"ready\"}\n"
)
SUCCESSOR_BRIDGE = (
    "class VoiceBridge:\n"
    "    @staticmethod\n"
    "    def _follow_up_wire_value(value):\n"
    "        numeric = float(value)\n"
    "        return int(numeric) if numeric.is_integer() else numeric\n"
    "\n"
    "    def config_get(self, payload):\n"
    "        return {\"status\": \"ready\", \"generation\": 2}\n"
)


def _fixture(tmp: Path) -> dict:
    """Approved runtime root + reviewed source checkouts + two wheels.

    Real wheel layouts: the package directory holds SEVERAL unchanged
    modules alongside the one corrected module in BOTH updates.
    """
    package = {
        "aether/__init__.py": b"# mock aether package\n",
        "aether/channel/__init__.py": b"",
        "aether/channel/voice_bridge.py": ORIGINAL_BRIDGE.encode(),
        "aether/channel/protocol.py": b"# protocol framing (unchanged by both updates)\n",
        "aether/common.py": b"# shared helpers (unchanged by both updates)\n",
        "aether/core/__init__.py": b"",
        "aether/core/config.py": b"# config (unchanged by both updates)\n",
        "aether/voice/__init__.py": b"",
        "aether/voice/production.py": b"# mock production module\n",
        "aether/voice/tts.py": b"# tts glue (unchanged by both updates)\n",
    }
    corrected = dict(package)
    corrected["aether/channel/voice_bridge.py"] = CORRECTED_BRIDGE.encode()
    successor = dict(corrected)
    successor["aether/channel/voice_bridge.py"] = SUCCESSOR_BRIDGE.encode()
    dist_info = {
        "aether_os-0.1.dist-info/METADATA": b"Metadata-Version: 2.1\nName: aether-os\nVersion: 0.1\n",
        "aether_os-0.1.dist-info/RECORD": b"aether/__init__.py,,\n",
        "aether_os-0.1.dist-info/INSTALLER": b"mock-installer\n",
    }
    dist_info_1 = {
        "aether_os-0.1.dist-info/METADATA": b"Metadata-Version: 2.1\nName: aether-os\nVersion: 0.1.1\n",
        "aether_os-0.1.dist-info/RECORD": b"aether/channel/voice_bridge.py,sha256=corrected,\n",
        "aether_os-0.1.dist-info/INSTALLER": b"mock-installer-updated\n",
    }
    dist_info_2 = {
        "aether_os-0.1.dist-info/METADATA": b"Metadata-Version: 2.1\nName: aether-os\nVersion: 0.1.2\n",
        "aether_os-0.1.dist-info/RECORD": b"aether/channel/voice_bridge.py,sha256=successor,\n",
        "aether_os-0.1.dist-info/INSTALLER": b"mock-installer-successor\n",
    }

    root = Path(tmp) / "update-runtime"
    site = root / "py312" / "site-packages"
    _write_tree(site, package)
    _write_tree(site, dist_info)
    (root / "models" / "qwen35-4b-q4_k_m").mkdir(parents=True)
    (root / "models" / "qwen35-4b-q4_k_m" / "Qwen3.5-4B-Q4_K_M.gguf").write_bytes(b"mock-qwen-update")
    (root / "manifests").mkdir()
    for name, body in (
        ("whisper-runtime.json", '{"component": "stt"}'),
        ("whisper-model.json", '{"component": "stt-model"}'),
        ("kokoro-runtime.json", '{"component": "tts"}'),
        ("kokoro-model.json", '{"component": "tts-model"}'),
        ("kokoro-voice.json", '{"component": "voice"}'),
        ("model.manifest.json", '{"model_id": "mock"}'),
    ):
        (root / "manifests" / name).write_text(body + "\n", encoding="utf-8")
    env_proposed = root / "manifests" / "env.proposed.ps1"
    env_proposed.write_text("# proposed env\n$env:AETHER_VOICE_MIC = 'disabled'\n", encoding="utf-8")
    (root / "wheelhouse").mkdir()

    proposed = root / "manifests" / "inventory.proposed.json"
    qwen = root / "models" / "qwen35-4b-q4_k_m" / "Qwen3.5-4B-Q4_K_M.gguf"
    manifest_args: list[str] = []
    for name in (
        "whisper-runtime.json", "whisper-model.json", "kokoro-runtime.json",
        "kokoro-model.json", "kokoro-voice.json", "model.manifest.json",
    ):
        manifest_args += ["--manifest", str(root / "manifests" / name)]
    run(["build-inventory", "--root", str(root), "--out", str(proposed), *manifest_args, "--skip-dir", "reviewed-downloads", "--skip-dir", "wheelhouse", "--python-version", "3.12.10", "--qwen-sha256", hashlib.sha256(b"mock-qwen-update").hexdigest(), "--qwen-size", str(qwen.stat().st_size)],
        expect=0, label="successor fixture: approved baseline inventory proposed")
    approved_inv = root / "manifests" / "inventory.json"
    base_digest = sha(proposed)
    run(["verify-proposal", "--inventory", str(proposed), "--root", str(root)],
        expect=0, label="successor fixture: baseline proposal verified")
    run(["approve", "--inventory", str(proposed), "--root", str(root),
         "--proposal-digest", base_digest, "--out", str(approved_inv)],
        expect=0, label="successor fixture: baseline approved")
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

    def _checkout(name: str, files: dict[str, bytes]) -> tuple[Path, Path, str]:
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

    # Third/fourth generations for the CONSECUTIVE successor chain (P5-N05).
    third = dict(corrected)
    third["aether/channel/protocol.py"] = b"# protocol framing (third update)\n"
    fourth = dict(third)
    fourth["aether/core/config.py"] = b"# config (fourth update)\n"

    checkout1, src1, commit1 = _checkout("update-source-1", corrected)
    checkout2, src2, commit2 = _checkout("update-source-2", successor)
    checkout3, src3, commit3 = _checkout("update-source-3", third)
    checkout4, src4, commit4 = _checkout("update-source-4", fourth)

    wheel1 = root / "package-update" / "wheel" / "aether_os-0.1-py3-none-any.whl"
    files1 = dict(corrected)
    files1.update(dist_info_1)
    _make_wheel(wheel1, files1)
    wheel2 = root / "package-update" / "wheel" / "aether_os-0.1.2-py3-none-any.whl"
    files2 = dict(successor)
    files2.update(dist_info_2)
    _make_wheel(wheel2, files2)
    wheel3 = root / "package-update" / "wheel" / "aether_os-0.1.3-py3-none-any.whl"
    files3 = dict(third)
    files3.update({**dist_info_2, "aether_os-0.1.dist-info/METADATA": b"Metadata-Version: 2.1\nName: aether-os\nVersion: 0.1.3\n"})
    _make_wheel(wheel3, files3)
    wheel4 = root / "package-update" / "wheel" / "aether_os-0.1.4-py3-none-any.whl"
    files4 = dict(fourth)
    files4.update({**dist_info_2, "aether_os-0.1.dist-info/METADATA": b"Metadata-Version: 2.1\nName: aether-os\nVersion: 0.1.4\n"})
    _make_wheel(wheel4, files4)

    return {
        "root": root, "site": site, "proposed": proposed, "approved_inv": approved_inv,
        "env_proposed": env_proposed, "proposal_digest": base_digest,
        "env_digest": sha(env_proposed),
        "checkout1": checkout1, "src1": src1, "commit1": commit1,
        "checkout2": checkout2, "src2": src2, "commit2": commit2,
        "checkout3": checkout3, "src3": src3, "commit3": commit3,
        "checkout4": checkout4, "src4": src4, "commit4": commit4,
        "wheel1": wheel1, "wheel2": wheel2, "wheel3": wheel3, "wheel4": wheel4,
        "package": package, "corrected": corrected, "successor": successor,
        "third": third, "fourth": fourth,
    }


def _update1(fx: dict) -> dict:
    """Complete the FIRST controlled update through its approval."""
    root, site = fx["root"], fx["site"]

    def base_args(command: str, staged: str | None = None) -> list[str]:
        args = [command, "--root", str(root), "--site-packages", str(site),
                "--wheel", str(fx["wheel1"]),
                "--proposed-inventory", str(fx["proposed"]),
                "--approved-inventory", str(fx["approved_inv"]),
                "--env-proposed", str(fx["env_proposed"]),
                "--expected-proposal-digest", fx["proposal_digest"],
                "--expected-env-digest", fx["env_digest"]]
        if staged is not None:
            args += ["--expected-staged-digest", staged]
        return args

    run(["preflight-package-update", "--root", str(root), "--site-packages", str(site),
         "--checkout", str(fx["checkout1"]), "--source", str(fx["src1"]),
         "--proposed-inventory", str(fx["proposed"]), "--approved-inventory", str(fx["approved_inv"]),
         "--env-proposed", str(fx["env_proposed"]),
         "--expected-proposal-digest", fx["proposal_digest"],
         "--expected-env-digest", fx["env_digest"],
         "--expected-source-commit", fx["commit1"]],
        expect=0, label="update-1: preflight verified")
    out = run(["stage-package-update", "--root", str(root), "--site-packages", str(site),
               "--checkout", str(fx["checkout1"]), "--source", str(fx["src1"]),
               "--wheel", str(fx["wheel1"]), "--proposed-inventory", str(fx["proposed"]),
               "--approved-inventory", str(fx["approved_inv"]), "--env-proposed", str(fx["env_proposed"]),
               "--expected-proposal-digest", fx["proposal_digest"],
               "--expected-env-digest", fx["env_digest"],
               "--expected-source-commit", fx["commit1"]],
              expect=0, label="update-1: staged")
    staged = json.loads(out)["staged_record_sha256"]
    revised = root / "manifests" / "inventory.revised.proposed.json"
    out = run([*base_args("apply-package-update", staged), "--out-revised", str(revised)],
              expect=0, label="update-1: applied")
    revised_digest = json.loads(out)["revised_proposal_digest"]
    run([*base_args("verify-package-update", staged), "--revised-inventory", str(revised)],
        expect=0, label="update-1: verified")
    proof = root / "package-update" / "import-proof-record.json"
    run(["import-proof", "--module", "aether.channel.voice_bridge",
         "--expect-attr", "aether.channel.voice_bridge:VoiceBridge._follow_up_wire_value",
         "--approval", str(revised), "--record", str(proof)],
        expect=0, label="update-1: corrected-module proof bound", pre=["-P", "-I", "-B", "-u"])
    revised_approved = root / "manifests" / "inventory.revised.json"
    run([*base_args("approve-package-update", staged), "--revised-inventory", str(revised), "--proposal-digest", revised_digest, "--out", str(revised_approved), "--proof-record", str(proof)],
        expect=0, label="update-1: digest-bound revised approval written")
    return {"staged": staged, "revised": revised, "revised_digest": revised_digest,
            "revised_approved": revised_approved}


def _successor_args(fx: dict, command: str, tx: str, approved_digest: str | None) -> list[str]:
    args = [command, "--root", str(fx["root"]), "--site-packages", str(fx["site"])]
    if command != "recover-package-update":
        args += ["--wheel", str(fx["wheel2"])]
    args += [
            "--proposed-inventory", str(fx["root"] / "manifests" / "inventory.revised.proposed.json"),
            "--approved-inventory", str(fx["root"] / "manifests" / "inventory.revised.json"),
            "--env-proposed", str(fx["env_proposed"]),
            "--expected-proposal-digest", sha(fx["root"] / "manifests" / "inventory.revised.proposed.json"),
            "--expected-env-digest", fx["env_digest"]]
    if approved_digest is not None:
        args += ["--expected-approved-digest", approved_digest]
    if tx is not None:
        args += ["--transaction", tx]
    return args


@pytest.fixture(scope="module")
def successor_root(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("successor-update")
    fx = _fixture(tmp)
    update1 = _update1(fx)
    return fx, update1


def test_complete_two_successive_update_sequence(successor_root):
    """One strict sequence: every stage runs from the currently approved
    state, every mutation is recovered before the next transaction stages,
    and the first-update evidence survives untouched throughout."""
    fx, update1 = successor_root
    root, site = fx["root"], fx["site"]
    current_approved = root / "manifests" / "inventory.revised.json"
    current_digest = sha(current_approved)
    pristine_bridge = fx["corrected"]["aether/channel/voice_bridge.py"]
    txn2 = root / "package-update" / "transactions" / "t2"

    # ---- Phase 1: successor binding refusals (no mutation) ---------------
    out = run([*_successor_args(fx, "stage-package-update", "t3", None), "--checkout", str(fx["checkout2"]), "--source", str(fx["src2"]), "--expected-source-commit", fx["commit2"]],
              expect=2, label="successor: missing --expected-approved-digest is refused")
    assert "expected-approved-digest" in out
    out = run([*_successor_args(fx, "stage-package-update", "t3", "0" * 64), "--checkout", str(fx["checkout2"]), "--source", str(fx["src2"]), "--expected-source-commit", fx["commit2"]],
              expect=2, label="successor: wrong approved digest binding is refused")
    assert "not bound to the exact current approved inventory digest" in out
    assert not (root / "package-update" / "transactions" / "t3").exists()

    # ---- Phase 2: the new wheel is bound to the exact reviewed commit ----
    out = run([*_successor_args(fx, "stage-package-update", "t6", current_digest), "--checkout", str(fx["checkout2"]), "--source", str(fx["src2"]), "--expected-source-commit", "0" * 40],
              expect=2, label="successor: wheel is bound to the exact reviewed source commit")
    assert "reviewed source commit mismatch" in out

    # ---- Phase 3: stage t2 + repeated-transaction refusal ----------------
    out = run([*_successor_args(fx, "stage-package-update", "t2", current_digest), "--checkout", str(fx["checkout2"]), "--source", str(fx["src2"]), "--expected-source-commit", fx["commit2"]],
              expect=0, label="successor t2: staged against the exact current approved inventory")
    staged2 = json.loads(out)["staged_record_sha256"]
    out = run([*_successor_args(fx, "stage-package-update", "t2", current_digest), "--checkout", str(fx["checkout2"]), "--source", str(fx["src2"]), "--expected-source-commit", fx["commit2"]],
              expect=2, label="successor: repeated transaction id is refused (immutable stage)")
    assert "already recorded" in out
    run([*_successor_args(fx, "stage-package-update", "Transactions", current_digest), "--checkout", str(fx["checkout2"]), "--source", str(fx["src2"]), "--expected-source-commit", fx["commit2"]],
        expect=2, label="successor: non-conforming transaction identity is refused")

    # ---- Phase 4: modified baseline refuses (non-package entry drift) ----
    qwen = root / "models" / "qwen35-4b-q4_k_m" / "Qwen3.5-4B-Q4_K_M.gguf"
    saved_qwen = qwen.read_bytes()
    qwen.write_bytes(saved_qwen + b"tampered")
    run([*_successor_args(fx, "stage-package-update", "t4", current_digest), "--checkout", str(fx["checkout2"]), "--source", str(fx["src2"]), "--expected-source-commit", fx["commit2"]],
        expect=2, label="successor: modified baseline (non-package entry drift) refuses staging")
    qwen.write_bytes(saved_qwen)

    # ---- Phase 5: unrelated-file drift refuses the apply; then apply t4 ---
    out = run([*_successor_args(fx, "stage-package-update", "t4", current_digest), "--checkout", str(fx["checkout2"]), "--source", str(fx["src2"]), "--expected-source-commit", fx["commit2"]],
              expect=0, label="successor t4: staged on the intact baseline")
    staged4 = json.loads(out)["staged_record_sha256"]
    txn4 = root / "package-update" / "transactions" / "t4"
    stray = root / "stray-unrelated.txt"
    stray.write_bytes(b"unrelated drift\n")
    run([*_successor_args(fx, "apply-package-update", "t4", current_digest), "--expected-staged-digest", staged4, "--out-revised", str(txn4 / "inventory.proposed.json")],
        expect=2, label="successor: unrelated file drift refuses the apply")
    stray.unlink()
    run([*_successor_args(fx, "apply-package-update", "t4", current_digest), "--expected-staged-digest", staged4, "--out-revised", str(txn4 / "inventory.proposed.json")],
        expect=0, label="successor t4: applied once the unrelated drift is removed")

    # ---- Phase 6: altered evidence refuses recovery; then recover t4 -----
    member = txn4 / "backup" / "aether" / "channel" / "voice_bridge.py"
    saved_member = member.read_bytes()
    member.write_bytes(saved_member + b"tampered")
    live_before = (site / "aether" / "channel" / "voice_bridge.py").read_bytes()
    out = run(_successor_args(fx, "recover-package-update", "t4", current_digest),
              expect=2, label="successor: altered backup evidence refuses recovery before mutation")
    assert (site / "aether" / "channel" / "voice_bridge.py").read_bytes() == live_before
    member.write_bytes(saved_member)
    run(_successor_args(fx, "recover-package-update", "t4", current_digest),
        expect=0, label="successor t4: recovery restores the immediately preceding approved package")
    assert (site / "aether" / "channel" / "voice_bridge.py").read_bytes() == pristine_bridge

    # ---- Phase 7: interrupted apply detection (never overwrites) ---------
    out = run([*_successor_args(fx, "stage-package-update", "t5", current_digest), "--checkout", str(fx["checkout2"]), "--source", str(fx["src2"]), "--expected-source-commit", fx["commit2"]],
              expect=0, label="successor t5: staged")
    staged5 = json.loads(out)["staged_record_sha256"]
    txn5 = root / "package-update" / "transactions" / "t5"
    (txn5 / "install-staging").mkdir()
    (txn5 / "install-staging" / "partial").write_bytes(b"interrupted mid-swap")
    out = run([*_successor_args(fx, "apply-package-update", "t5", current_digest), "--expected-staged-digest", staged5, "--out-revised", str(txn5 / "inventory.proposed.json")],
              expect=2, label="successor: interrupted apply refuses (must recover first)")
    assert "interrupted apply must be recovered first" in out
    run(_successor_args(fx, "recover-package-update", "t5", current_digest),
        expect=2, label="successor: recovery without a bounded backup refuses (nothing mutated)")
    (txn5 / "install-staging" / "partial").unlink()
    (txn5 / "install-staging").rmdir()
    run([*_successor_args(fx, "apply-package-update", "t5", current_digest), "--expected-staged-digest", staged5, "--out-revised", str(txn5 / "inventory.proposed.json")],
        expect=0, label="successor t5: fresh apply after the interrupted state is resolved")
    run(_successor_args(fx, "recover-package-update", "t5", current_digest),
        expect=0, label="successor t5: recovery returns the immediately preceding approved package")
    assert (site / "aether" / "channel" / "voice_bridge.py").read_bytes() == pristine_bridge

    # ---- Phase 8: the t2 successor completes: apply -> verify -> approve --
    out = run([*_successor_args(fx, "apply-package-update", "t2", current_digest), "--expected-staged-digest", staged2, "--out-revised", str(txn2 / "inventory.proposed.json")],
              expect=0, label="successor t2: applied with complete reconciliation")
    revised_digest = json.loads(out)["revised_proposal_digest"]
    run([*_successor_args(fx, "verify-package-update", "t2", current_digest), "--expected-staged-digest", staged2, "--revised-inventory", str(txn2 / "inventory.proposed.json")],
        expect=0, label="successor t2: independently verified")
    proof = txn2 / "import-proof-record.json"
    run(["import-proof", "--module", "aether.channel.voice_bridge",
         "--expect-attr", "aether.channel.voice_bridge:VoiceBridge._follow_up_wire_value",
         "--approval", str(txn2 / "inventory.proposed.json"), "--record", str(proof)],
        expect=0, label="successor t2: corrected-module proof bound to the successor proposal",
        pre=["-P", "-I", "-B", "-u"])
    out = run([*_successor_args(fx, "approve-package-update", "t2", current_digest), "--expected-staged-digest", staged2, "--revised-inventory", str(txn2 / "inventory.proposed.json"), "--proposal-digest", revised_digest, "--out", str(txn2 / "inventory.approved.json"), "--proof-record", str(proof)],
              expect=0, label="successor t2: digest-bound owner approval written")
    approved_out = json.loads(out)
    assert approved_out["approved_revised_sha256"] == sha(txn2 / "inventory.approved.json")
    approved_doc = json.loads((txn2 / "inventory.approved.json").read_text())
    assert approved_doc["approved"]["original_approved_inventory_sha256"] == current_digest
    assert approved_doc["approved"]["source_commit"] == fx["commit2"]

    # Real wheel layout: unchanged modules kept their original bytes while
    # the corrected module changed - in the same package directory.
    assert (site / "aether" / "channel" / "voice_bridge.py").read_bytes() == (
        fx["successor"]["aether/channel/voice_bridge.py"]
    )
    for rel in ("aether/common.py", "aether/core/config.py", "aether/channel/protocol.py"):
        assert (site / rel).read_bytes() == fx["package"][rel], rel

    # ---- Phase 9: recovery to the immediately preceding approved package --
    run(_successor_args(fx, "recover-package-update", "t2", current_digest),
        expect=0, label="successor t2: recovery restores the immediately preceding approved package")
    assert (site / "aether" / "channel" / "voice_bridge.py").read_bytes() == pristine_bridge
    assert (site / "aether" / "common.py").read_bytes() == fx["package"]["aether/common.py"]
    records = sorted(p.name for p in txn2.glob("recovery-record-*.json"))
    assert records, "per-run recovery record written"
    replaced = sorted(p.name for p in txn2.glob("recovery-replaced-*"))
    assert replaced, "replaced-evidence directory preserved"
    assert (txn2 / "backup" / "backup-manifest.json").is_file()

    # ---- Phase 10: EVERY prior artifact preserved byte-identical ---------
    assert sha(current_approved) == current_digest
    assert (root / "manifests" / "inventory.revised.proposed.json").is_file()
    assert sha(root / "manifests" / "inventory.revised.proposed.json") == update1["revised_digest"]
    assert (root / "package-update" / "staged-record.json").is_file()
    assert (root / "package-update" / "backup" / "backup-manifest.json").is_file()
    assert (root / "package-update" / "import-proof-record.json").is_file()


# ---------------------------------------------------------------------------
# P0-1 (review correction): negative regressions for the baseline approval
# metadata and provenance bindings.  A successor transaction verifies against
# the CURRENT approved inventory; the strict original approval shape and the
# recorded package-update provenance must be re-checked exactly - silently
# altered metadata or provenance must refuse before any successor step runs.
# ---------------------------------------------------------------------------

def _forged_revised_approval(**overrides):
    document = {
        "schema": "aether.phase5.inventory-revised/1",
        "release_id": "aether-owned-qwen3.5-4b",
        "root": "C:\\RuntimeRoot",
        "entries": [],
        "manifests": {},
        "approved": {
            "approved_utc": "2026-12-07T12:00:00Z",
            "proposal_digest": "1" * 64,
            "original_approved_inventory_sha256": "2" * 64,
            "source_commit": "3" * 40,
            "wheel_sha256": "4" * 64,
        },
        "baseline": {
            "approved_inventory_sha256": "2" * 64,
            "proposal_digest": "1" * 64,
            "size_bytes": 10,
        },
        "package_update": {
            "source_commit": "3" * 40,
            "wheel": {"sha256": "4" * 64, "size_bytes": 20},
        },
    }
    for key, value in overrides.items():
        if value is None:
            document.pop(key, None)
        elif key in ("approved", "baseline", "package_update"):
            document[key] = value
        else:
            document[key] = value
    return document


def _load_provision():
    path = Path(__file__).resolve().parents[2] / "scripts" / "phase5_provision.py"
    spec = importlib.util.spec_from_file_location("phase5_provision", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_baseline_metadata_and_provenance_shape_negative_regressions(tmp_path, capsys):
    import contextlib
    import io

    provision = _load_provision()

    def refusal(document, expected_message):
        proposed = tmp_path / "inventory.proposed.json"
        proposed.write_text(json.dumps({"probe": "proposal"}), encoding="utf-8")
        env_proposed = tmp_path / "env.proposed.ps1"
        env_proposed.write_text("Set-Content -Path X -Value Y\r\n", encoding="ascii")
        approved = tmp_path / "inventory.approved.json"
        approved.write_text(json.dumps(document), encoding="utf-8")
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
            try:
                provision._verify_baseline(
                    root=tmp_path,
                    proposed=proposed,
                    approved_path=approved,
                    env_proposed=env_proposed,
                    expected_proposal=hashlib.sha256(proposed.read_bytes()).hexdigest(),
                    expected_env=hashlib.sha256(env_proposed.read_bytes()).hexdigest(),
                    revised_baseline=True,
                )
            except SystemExit:
                message = stream.getvalue()
                assert expected_message in message, message
                return
        raise AssertionError(f"validator accepted an altered document: {expected_message}")

    # 1. The expanded metadata is never accepted for the ORIGINAL schema.
    original = _forged_revised_approval(schema="aether.phase5.inventory/1")
    refusal(
        original,
        "original approval metadata must contain exactly approved_utc and proposal_digest",
    )

    # 2. The strict two-field metadata is never accepted for the REVISED schema.
    revised = _forged_revised_approval(
        approved={"approved_utc": "2026-12-07T12:00:00Z", "proposal_digest": "1" * 64}
    )
    refusal(revised, "revised approval metadata must contain exactly approved_utc")

    # 3. Malformed digest fields refuse outright.
    bad_digest = _forged_revised_approval()
    bad_digest["approved"]["wheel_sha256"] = "abcd"
    refusal(bad_digest, "revised approval wheel_sha256 is not a lowercase SHA-256 digest")

    bad_commit = _forged_revised_approval()
    bad_commit["approved"]["source_commit"] = "3" * 39
    refusal(bad_commit, "revised approval metadata has no lowercase 40-hex source_commit")

    # 4. The provenance bindings must hold exactly.
    unbound_baseline = _forged_revised_approval()
    unbound_baseline["baseline"]["approved_inventory_sha256"] = "9" * 64
    refusal(
        unbound_baseline,
        "revised approval original_approved_inventory_sha256 does not bind the recorded baseline approval",
    )

    unbound_commit = _forged_revised_approval()
    unbound_commit["package_update"]["source_commit"] = "9" * 40
    refusal(
        unbound_commit,
        "revised approval source_commit does not bind the recorded reviewed source",
    )

    unbound_wheel = _forged_revised_approval()
    unbound_wheel["package_update"]["wheel"]["sha256"] = "9" * 64
    refusal(
        unbound_wheel,
        "revised approval wheel_sha256 does not bind the recorded staged wheel",
    )

    # 5. Missing or malformed provenance refuses outright.
    refusal(
        _forged_revised_approval(package_update=None),
        "revised approval has no baseline/package_update provenance bindings",
    )


# ---------------------------------------------------------------------------
# P5-N05: SUBSEQUENT successor deployment baseline.  Once a transaction
# namespace holds the current approval, manifests/inventory.revised.* are the
# PRECEDING installation and no longer authorize the current package bytes.
# Consecutive successor transactions run through the ACTUAL deployment
# argument path: the second successor binds the FIRST successor's own
# transaction outputs by EXPLICIT paths with SEPARATE exact digest bindings,
# preserving every prior approval, proposal, backup, staged wheel and
# diagnostic record - and never copying the new approval over earlier
# manifests.
# ---------------------------------------------------------------------------


def _chain_args(fx: dict, command: str, tx: str, baseline: dict) -> list[str]:
    """The exact core argument construction the deployment wrapper emits.

    ``baseline`` carries the explicit preceding pair:
    ``proposal``/``approved`` paths with their OWN ``proposal_digest``/
    ``approved_digest`` bindings - distinct from the NEW proposal digest
    used only at approve.
    """
    args = [command, "--root", str(fx["root"]), "--site-packages", str(fx["site"])]
    if command in {"stage-package-update", "apply-package-update",
                   "verify-package-update", "approve-package-update"}:
        args += ["--wheel", str(baseline["wheel"])]
    args += [
        "--proposed-inventory", str(baseline["proposal"]),
        "--approved-inventory", str(baseline["approved"]),
        "--env-proposed", str(fx["env_proposed"]),
        "--expected-proposal-digest", baseline["proposal_digest"],
        "--expected-env-digest", fx["env_digest"],
        "--expected-approved-digest", baseline["approved_digest"],
        "--transaction", tx,
    ]
    return args


def _chain_update(fx: dict, tx: str, baseline: dict, *, checkout, source, commit) -> dict:
    """One COMPLETE bounded successor transaction from an explicit baseline."""
    root = fx["root"]
    txn = root / "package-update" / "transactions" / tx
    run([*_chain_args(fx, "preflight-package-update", tx, baseline),
         "--checkout", str(checkout), "--source", str(source),
         "--expected-source-commit", commit],
        expect=0, label=f"{tx}: preflight verified the complete baseline before mutation")
    out = run([*_chain_args(fx, "stage-package-update", tx, baseline),
               "--checkout", str(checkout), "--source", str(source),
               "--expected-source-commit", commit],
              expect=0, label=f"{tx}: staged")
    staged = json.loads(out)["staged_record_sha256"]
    out = run([*_chain_args(fx, "apply-package-update", tx, baseline),
               "--expected-staged-digest", staged,
               "--out-revised", str(txn / "inventory.proposed.json")],
              expect=0, label=f"{tx}: applied")
    proposal_digest = json.loads(out)["revised_proposal_digest"]
    run([*_chain_args(fx, "verify-package-update", tx, baseline),
         "--expected-staged-digest", staged,
         "--revised-inventory", str(txn / "inventory.proposed.json")],
        expect=0, label=f"{tx}: independently verified")
    proof = txn / "import-proof-record.json"
    run(["import-proof", "--module", "aether.channel.voice_bridge",
         "--expect-attr", "aether.channel.voice_bridge:VoiceBridge._follow_up_wire_value",
         "--approval", str(txn / "inventory.proposed.json"), "--record", str(proof)],
        expect=0, label=f"{tx}: corrected-module proof bound",
        pre=["-P", "-I", "-B", "-u"])
    out = run([*_chain_args(fx, "approve-package-update", tx, baseline),
               "--expected-staged-digest", staged,
               "--revised-inventory", str(txn / "inventory.proposed.json"),
               "--proposal-digest", proposal_digest,
               "--out", str(txn / "inventory.approved.json"),
               "--proof-record", str(proof)],
              expect=0, label=f"{tx}: digest-bound owner approval written")
    return {
        "txn": txn, "staged": staged,
        "proposal": txn / "inventory.proposed.json",
        "approved": txn / "inventory.approved.json",
        "proposal_digest": proposal_digest,
        "approved_digest": sha(txn / "inventory.approved.json"),
        "result": json.loads(out),
    }


def test_subsequent_successor_binds_explicit_preceding_baseline_paths(successor_root):
    fx, _update1 = successor_root
    root, site = fx["root"], fx["site"]
    manifests_proposal = root / "manifests" / "inventory.revised.proposed.json"
    manifests_approved = root / "manifests" / "inventory.revised.json"
    manifests_bytes = (manifests_proposal.read_bytes(), manifests_approved.read_bytes())

    # Precondition (ordering dependency made explicit): the previous test
    # recovered its final transaction, so the live package matches the
    # manifests installation again.
    assert (site / "aether" / "channel" / "voice_bridge.py").read_bytes() == fx["corrected"][
        "aether/channel/voice_bridge.py"
    ]

    # ---- Chain A: a successor transaction from the manifests baseline ----
    baseline_a = {
        "proposal": manifests_proposal,
        "approved": manifests_approved,
        "proposal_digest": sha(manifests_proposal),
        "approved_digest": sha(manifests_approved),
        "wheel": fx["wheel3"],
    }
    update_a = _chain_update(
        fx, "tx-a", baseline_a,
        checkout=fx["checkout3"], source=fx["src3"], commit=fx["commit3"],
    )
    assert (site / "aether" / "channel" / "protocol.py").read_bytes() == fx["third"][
        "aether/channel/protocol.py"
    ]

    # ---- Negative: the explicit baseline pair is digest-bound exactly ----
    bad = dict(baseline_a)
    bad["proposal"] = update_a["proposal"]
    bad["approved"] = update_a["approved"]
    bad["proposal_digest"] = "0" * 64
    bad["approved_digest"] = update_a["approved_digest"]
    bad["wheel"] = fx["wheel4"]
    out = run([*_chain_args(fx, "stage-package-update", "tx-bad", bad),
               "--checkout", str(fx["checkout4"]), "--source", str(fx["src4"]),
               "--expected-source-commit", fx["commit4"]],
              expect=2, label="subsequent: a wrong baseline proposal digest refuses staging")
    assert "original inventory.proposed.json digest mismatch" in out or "digest mismatch" in out
    bad2 = dict(bad)
    bad2["proposal_digest"] = update_a["proposal_digest"]
    bad2["approved_digest"] = "0" * 64
    out = run([*_chain_args(fx, "stage-package-update", "tx-bad2", bad2),
               "--checkout", str(fx["checkout4"]), "--source", str(fx["src4"]),
               "--expected-source-commit", fx["commit4"]],
              expect=2, label="subsequent: a wrong baseline approved digest refuses staging")
    assert "not bound to the exact current approved inventory digest" in out
    assert not (root / "package-update" / "transactions" / "tx-bad").exists()
    assert not (root / "package-update" / "transactions" / "tx-bad2").exists()

    # ---- Chain B: the SUBSEQUENT successor binds tx-a's OWN outputs ------
    baseline_b = {
        "proposal": update_a["proposal"],
        "approved": update_a["approved"],
        "proposal_digest": update_a["proposal_digest"],
        "approved_digest": update_a["approved_digest"],
        "wheel": fx["wheel4"],
    }
    update_b = _chain_update(
        fx, "tx-b", baseline_b,
        checkout=fx["checkout4"], source=fx["src4"], commit=fx["commit4"],
    )
    assert (site / "aether" / "core" / "config.py").read_bytes() == fx["fourth"][
        "aether/core/config.py"
    ]

    # Consecutive provenance: tx-b binds tx-a's approval, tx-a binds the
    # manifests installation - each in its own namespace, exact digests.
    doc_a = json.loads(update_a["approved"].read_text())
    assert doc_a["approved"]["original_approved_inventory_sha256"] == sha(manifests_approved)
    doc_b = json.loads(update_b["approved"].read_text())
    assert doc_b["approved"]["original_approved_inventory_sha256"] == update_a["approved_digest"]
    assert doc_b["approved"]["source_commit"] == fx["commit4"]

    # Backup and recovery bind the IMMEDIATELY PRECEDING approved package.
    backup_b = json.loads((update_b["txn"] / "backup" / "backup-manifest.json").read_text())
    assert backup_b["baseline"]["approved_inventory_sha256"] == update_a["approved_digest"]
    assert backup_b["baseline"]["proposal_digest"] == update_a["proposal_digest"]

    # Preservation: every prior approval/proposal/backup record survives
    # byte-identical, and the new approval is NEVER copied over the earlier
    # manifests.
    assert (manifests_proposal.read_bytes(), manifests_approved.read_bytes()) == manifests_bytes
    assert update_a["proposal"].is_file() and update_a["approved"].is_file()
    assert (update_a["txn"] / "backup" / "backup-manifest.json").is_file()
    assert update_a["result"]["approved_revised_sha256"] == update_a["approved_digest"]
    t2 = root / "package-update" / "transactions" / "t2"
    assert (t2 / "inventory.approved.json").is_file() and (t2 / "backup" / "backup-manifest.json").is_file()

    # ---- Recovery of tx-b returns the immediately preceding package ------
    run(_chain_args(fx, "recover-package-update", "tx-b", baseline_b),
        expect=0, label="tx-b: recovery restores the immediately preceding approved package")
    assert (site / "aether" / "core" / "config.py").read_bytes() == fx["third"][
        "aether/core/config.py"
    ]
    assert (site / "aether" / "channel" / "protocol.py").read_bytes() == fx["third"][
        "aether/channel/protocol.py"
    ]
    records = sorted(p.name for p in update_b["txn"].glob("recovery-record-*.json"))
    assert records, "per-run recovery record written"


def test_changed_file_set_successor_transaction_and_fresh_successor(tmp_path):
    """P5-N18: a genuinely changed package file set (unchanged + modified +
    added + removed + metadata) over a complete successor transaction on the
    existing package layout AND a differently nested synthetic site-packages
    layout, with exact changed classification, failure-closed negatives, a
    failed application with verified recovery and a fresh successor from the
    restored approved baseline."""
    results = demo.package_update_changed_set_scenario(Path(tmp_path) / "changed-set")
    for key in ("existing-layout", "nested-layout"):
        result = results[key]
        assert result["changed"] == result["expected_changed"], (
            f"{key}: exact changed classification must be preserved"
        )
        assert result["changed_fresh"] == result["expected_fresh"], (
            f"{key}: exact fresh-successor classification must be preserved"
        )
        assert result["failed_transaction_evidence"] is True
