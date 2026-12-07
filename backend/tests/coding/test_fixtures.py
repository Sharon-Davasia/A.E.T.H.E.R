from __future__ import annotations

import hashlib
import json
from pathlib import Path

FIXTURE_ROOT = Path(__file__).parents[1] / "fixtures" / "coding"


def test_synthetic_fixture_manifest_matches_bytes() -> None:
    manifest = json.loads((FIXTURE_ROOT / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["classification"] == "synthetic"
    assert set(manifest["fixtures"]) == {
        "single_file/before.py",
        "single_file/test_answer.py.fixture",
        "multi_file/src/rate.py",
        "multi_file/tests/test_rate.py.fixture",
        "line_endings/crlf_no_final_newline.py",
        "line_endings/crlf_final_newline.py",
        "dependency_change/pyproject.toml",
        "stale_editor/observed.py",
        "stale_editor/disk_after_observation.py",
    }
    for relative, expected in manifest["fixtures"].items():
        data = (FIXTURE_ROOT / relative).read_bytes()
        assert len(data) == expected["bytes"]
        assert hashlib.sha256(data).hexdigest() == expected["sha256"]
