from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

from aether.coding.workspace import validate_workspace_evidence
from aether.core.resources.path_safety import VolumeInfo, VolumeKind
from aether.core.resources.registry import ResourceRegistry

ROOT = Path(__file__).parents[2].parents[0]
CONTRACT_JS = ROOT / "apps" / "vscode-extension" / "dist" / "src" / "evidenceContract.js"


class FixedVolume:
    def inspect(self, path: Path) -> VolumeInfo:
        del path
        return VolumeInfo("wire-interop-volume", VolumeKind.FIXED)


def test_actual_typescript_extension_payload_is_consumed_by_backend(tmp_path: Path) -> None:
    node = shutil.which("node")
    if node is None or not CONTRACT_JS.is_file():
        pytest.skip("compile the VS Code extension first to enable cross-language contract test")
    root = tmp_path / "authorized"
    root.mkdir()
    source = root / "main.py"
    content = "print('wire interoperability')\n"
    raw = content.encode("utf-8")
    source.write_bytes(raw)
    registry = ResourceRegistry(volume_inspector=FixedVolume(), windows_semantics=False)
    registry.register_root("wire-fixture", root, allowed_capabilities=frozenset({"fs.read_file"}))
    observation = {
        "workspace_folders": [root.as_uri()],
        "active_editor_uri": source.as_uri(),
        "document_version": 3,
        "dirty": False,
        "line_ending": "lf",
        "encoding": "utf-8",
        "buffer_sha256": hashlib.sha256(raw).hexdigest(),
        "disk_sha256": hashlib.sha256(raw).hexdigest(),
        "source_text": content,
        "source_truncated": False,
        "selected_text": "wire",
        "selection_truncated": False,
        "selection": {
            "start_line": 0,
            "start_character": 7,
            "end_line": 0,
            "end_character": 11,
            "selected_text_sha256": hashlib.sha256(b"wire").hexdigest(),
        },
        "diagnostics": [
            {"severity": "warning", "message": "synthetic only", "source": "fixture", "line": 0}
        ],
        "observed_at": datetime.now(UTC).isoformat(),
    }
    script = (
        "const fs=require('node:fs');"
        "const {makeWorkspaceContextWire}=require(process.argv[1]);"
        "const x=JSON.parse(fs.readFileSync(0,'utf8'));"
        "process.stdout.write(JSON.stringify(makeWorkspaceContextWire(x,'f'.repeat(32),true,true)));"
    )
    generated = subprocess.run(
        [node, "-e", script, str(CONTRACT_JS)],
        input=json.dumps(observation),
        capture_output=True,
        text=True,
        timeout=10,
        check=True,
    )
    payload = json.loads(generated.stdout)
    assert "workspace_id" not in payload
    validated = validate_workspace_evidence(payload, registry=registry)
    assert validated.active_resource_id is not None
    assert validated.workspace_id.startswith("workspace:")
    assert validated.source_text == content
    assert validated.session_id == "f" * 32
