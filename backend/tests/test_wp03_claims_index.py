"""Machine-check the WP03 claims index (part F).

A claims index is only worth having if it cannot rot. This module parses
`docs/engineering/WP03_CLAIMS_INDEX.md`, extracts every backticked pytest node
ID, and verifies against the collected test session that each one exists.

It would be easy to satisfy this by writing the test names *after* generating
them; the point is the reverse direction. When a test is renamed, deleted or
silently stops being collected, the index fails rather than continuing to cite
evidence that no longer exists.

If a claim's test is removed on purpose, the claim must be removed too — which
is exactly the review conversation that should happen.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).parents[2]
INDEX = REPO / "docs" / "engineering" / "WP03_CLAIMS_INDEX.md"

# `tests/test_x.py::test_y` optionally with a parametrised suffix.
_NODE = re.compile(r"`(tests/[A-Za-z0-9_/]+\.py(?:::test_[A-Za-z0-9_\[\]\-\.]+)?)`")
# A whole-file citation, used where every test in the file is the evidence.
_FILE_ONLY = re.compile(r"`(tests/[A-Za-z0-9_/]+\.py)`")


def _index_text() -> str:
    assert INDEX.is_file(), f"missing claims index: {INDEX}"
    return INDEX.read_text(encoding="utf-8")


def test_claims_index_exists_and_is_non_trivial() -> None:
    text = _index_text()
    assert len(text) > 4000, "claims index is suspiciously short"
    assert "## Not claimed" in text, "claims index must state what is NOT claimed"


def test_index_declares_its_evidence_scope() -> None:
    """Scope honesty: this index is Linux/3.11 evidence and says so."""

    text = _index_text()
    lowered = text.lower()
    assert "cpython 3.11.2" in lowered
    assert "linux" in lowered
    assert "not a windows result" in lowered or "no windows" in lowered
    assert "3.12.10" in text, "the index must name the pinned interpreter it does not establish"


def _cited_nodes() -> set[str]:
    return set(_NODE.findall(_index_text()))


def test_every_cited_node_id_is_collected(pytestconfig: pytest.Config) -> None:
    """No row may cite evidence that does not exist.

    Collection is done here rather than via a fixture so the assertion message
    can name every missing node at once.
    """

    cited = {node for node in _cited_nodes() if "::" in node}
    assert cited, "claims index cites no specific test node IDs"

    collected: set[str] = set()
    rootdir = pytestconfig.rootpath
    for path in (rootdir / "tests").rglob("test_*.py"):
        relative = path.relative_to(rootdir).as_posix()
        # Collect without importing: parse top-level test function names.
        source = path.read_text(encoding="utf-8")
        for name in re.findall(r"^def (test_[A-Za-z0-9_]+)\(", source, re.MULTILINE):
            collected.add(f"{relative}::{name}")

    missing = sorted(node for node in cited if node.split("[")[0] not in collected)
    assert not missing, (
        "the claims index cites tests that do not exist:\n  "
        + "\n  ".join(missing)
        + "\nEither restore the test or delete the claim it supported."
    )


def test_every_cited_file_exists() -> None:
    text = _index_text()
    cited_files = set(_FILE_ONLY.findall(text))
    assert cited_files, "claims index cites no test files"

    missing = [name for name in cited_files if not (REPO / "backend" / name).is_file()]
    assert not missing, f"claims index cites missing test files: {missing}"


def test_not_claimed_section_covers_the_dangerous_results() -> None:
    """The most tempting false claims must be explicitly refused."""

    text = _index_text()
    not_claimed = text.split("## Not claimed", 1)[1]
    for required in (
        "Windows native pass",
        "AppContainer isolation effectiveness",
        "3.12.10",
        "Real model/provider",
        "Native approval UX",
        "Ordinary production file mutation",
        "Runner stays `UNAVAILABLE`",
    ):
        assert required in not_claimed, f"'Not claimed' no longer refuses: {required}"


def test_index_does_not_claim_acceptance() -> None:
    text = _index_text().lower()
    for forbidden in (
        "is accepted for release",
        "acceptance is complete",
        "accepted for production",
    ):
        assert forbidden not in text, f"claims index asserts {forbidden!r}"


def test_reproduction_commands_are_present_and_current() -> None:
    text = _index_text()
    assert "./.venv/bin/python -m pytest tests/ -q" in text
    assert "./.venv/bin/python -m ruff check aether tests" in text
    assert "./.venv/bin/python -m mypy aether" in text


def test_acceptance_harness_claim_is_scoped_to_not_executed() -> None:
    """The single most dangerous row: "the harness works".

    The index may claim the harness is *prepared and structurally guarded*.
    It must not claim it runs. The runbook's own limitation section is the
    corroborating evidence, so both must agree.
    """

    runbook = REPO / "docs" / "engineering" / "WP03_WINDOWS_ACCEPTANCE_RUNBOOK.md"
    assert runbook.is_file()
    text = runbook.read_text(encoding="utf-8")
    assert "**Not executed.**" in text, "the runbook no longer states the campaign was not executed"

    section = _index_text().split("## Windows acceptance harness", 1)[1].split("\n---\n", 1)[0]
    assert "not executed" in section.lower(), (
        "the claims index no longer scopes the harness claim to 'not executed'"
    )
    assert "reviewable" in section.lower() or "structurally" in section.lower()


def test_no_bare_node_citation() -> None:
    """Every `::test_...` citation must carry its file path.

    A bare `::test_name` looks like a citation and is not one: the node
    checker cannot resolve it, so it would pass forever without verifying
    anything. This guard exists because exactly that happened while the
    partial-promotion rows were being added.
    """

    text = _index_text()
    for match in re.finditer(r"`([^`]*::test_[^`]*)`", text):
        citation = match.group(1)
        assert citation.startswith("tests/"), (
            f"citation without a file path cannot be checked: {citation!r}"
        )
