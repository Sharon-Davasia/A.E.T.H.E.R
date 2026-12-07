"""One status document, and it must stay honest (WP03 CP13 closeout).

Checkpoint 13 began with two competing status files: a 212-line checkpoint-12
document at the repository root and a 42-line checkpoint-11 document under
`docs/engineering/`. Whichever one a reader opened decided what they believed
about the project's readiness. They are now one file.

The risk after consolidating is not that a second file reappears by accident —
it is that the surviving file quietly acquires a claim. So the guards here
cover both: exactly one current status document, and its content refusing the
results that were never obtained.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).parents[2]
STATUS = REPO / "docs" / "engineering" / "WP03_STATUS.md"
ROOT_STATUS = REPO / "WP03_STATUS.md"


def _status() -> str:
    assert STATUS.is_file(), f"missing consolidated status document: {STATUS}"
    return STATUS.read_text(encoding="utf-8")


def test_exactly_one_current_status_document() -> None:
    assert not ROOT_STATUS.exists(), (
        "a second WP03_STATUS.md exists at the repository root; "
        "readers will disagree about which one is current"
    )

    candidates = [
        path
        for path in REPO.rglob("WP03_STATUS*.md")
        if not any(
            part in {".git", "node_modules", ".venv", "dist", "build"} for part in path.parts
        )
    ]
    current = [path for path in candidates if "archive" not in path.name]
    assert current == [STATUS], f"expected exactly one current status document, found {current}"

    # Historical snapshots must be clearly marked as archives.
    for path in candidates:
        if path != STATUS:
            assert "archive" in path.name, f"unmarked historical status document: {path}"


def test_status_names_its_evidence_scope() -> None:
    text = _status()
    lowered = text.lower()
    assert "cpython 3.11.2" in lowered, (
        "status must state the interpreter that produced the numbers"
    )
    assert "3.12.10" in text, "status must name the pinned interpreter it does not establish"
    assert "no windows result" in lowered
    assert "incomplete" in lowered


def test_status_reports_current_counts_consistently() -> None:
    """The test count must appear once, and match the recorded verification."""

    text = _status()
    counts = re.findall(r"\*\*(\d+) passed, (\d+) skipped\*\*", text)
    assert counts, "status no longer records a pass/skip count"
    passed = {int(p) for p, _ in counts}
    skipped = {int(s) for _, s in counts}
    assert len(passed) == 1 and len(skipped) == 1, (
        f"status reports inconsistent counts: passed={passed} skipped={skipped}"
    )


def test_status_does_not_claim_acceptance() -> None:
    """Negations are fine; assertions are not.

    "not accepted for release" must pass while "accepted for release" fails,
    so each occurrence is judged by the words immediately before it rather
    than by presence alone.
    """

    text = _status().lower()
    negations = ("not ", "no ", "never ", "neither ", "n't ", "cannot ", "incomplete")
    for forbidden in (
        "accepted for release",
        "accepted for production",
        "windows acceptance passed",
        "isolation proven",
        "ready for release",
    ):
        start = 0
        while (index := text.find(forbidden, start)) != -1:
            prefix = text[max(0, index - 60) : index]
            assert any(word in prefix for word in negations), (
                f"status asserts {forbidden!r} in: ...{prefix}{forbidden}..."
            )
            start = index + 1


def test_status_keeps_the_dangerous_limitations() -> None:
    """The limitations that matter most must survive future edits."""

    text = _status()
    limitations = text.split("## 4. Blocking limitations", 1)
    assert len(limitations) == 2, "the blocking-limitations section was removed"
    section = limitations[1].split("##", 1)[0].lower()
    for required in (
        "no pinned-interpreter acceptance",
        "no windows result",
        "unavailable",
        "real model/provider boundary unproven",
        "native approval ux unproven",
        "production mutation closed",
        "fail-closed",
    ):
        assert required in section, f"blocking limitation dropped: {required}"


def test_status_points_at_the_evidence_index() -> None:
    text = _status()
    assert "WP03_CLAIMS_INDEX.md" in text, (
        "status must route readers to the machine-checked evidence index"
    )


def test_archived_status_records_are_reachable() -> None:
    text = _status()
    assert "docs/wp03/WP03_STATUS_checkpoint12_archive.md" in text
    assert "docs/wp03/WP03_STATUS_checkpoint10_archive.md" in text
    for path in (
        REPO / "docs" / "wp03" / "WP03_STATUS_checkpoint12_archive.md",
        REPO / "docs" / "wp03" / "WP03_STATUS_checkpoint10_archive.md",
    ):
        assert path.is_file(), f"status references a missing archive: {path}"


def test_no_abbreviated_digests_in_status_or_claims() -> None:
    """A digest with an ellipsis is not an identity.

    CP14 part G required correcting "stale canonical VSIX example digests". The
    values were real but shortened for readability, which is how a digest stops
    being checkable: nobody can compare `a652a5c1...f215ad` to a file.
    """

    for path in (STATUS, REPO / "docs" / "engineering" / "WP03_CLAIMS_INDEX.md"):
        text = path.read_text(encoding="utf-8")
        for match in re.finditer(r"\b[0-9a-f]{6,}\s*(?:\.\.\.|…)\s*[0-9a-f]{4,}\b", text):
            raise AssertionError(
                f"{path.name} presents an abbreviated digest: {match.group(0)!r}. "
                "Record the full 64-hex value."
            )


def test_recorded_artifact_digests_match_the_actual_files() -> None:
    """The canonical VSIX digest in the docs must match the built artifact."""

    import hashlib

    extension = REPO / "apps" / "vscode-extension"
    canonical = extension / "aether-private-companion-0.1.0.canonical.vsix"
    inventory = extension / "aether-private-companion-0.1.0.inventory.json"
    if not canonical.is_file() or not inventory.is_file():
        pytest.skip("packaged VSIX artifacts are not present in this checkout")

    actual_canonical = hashlib.sha256(canonical.read_bytes()).hexdigest()
    status = _status()
    assert actual_canonical in status, (
        "the canonical VSIX digest recorded in the status document does not "
        f"match the built artifact ({actual_canonical})"
    )

    import json

    recorded_inventory = json.loads(inventory.read_text(encoding="utf-8"))["inventorySha256"]
    assert recorded_inventory in status, (
        "the inventorySha256 recorded in the status document does not match "
        f"the built inventory ({recorded_inventory})"
    )


def test_preserved_correction_commits_are_recorded_unrewritten() -> None:
    """The correction commits are engineering work and must stay identifiable.

    Rewriting either one would orphan the evidence the owner has already
    reviewed. Recording the pair here means a rewrite is caught by the suite
    rather than discovered later, when the SHAs no longer resolve.
    """

    text = _status()

    # The relationship is the part that matters: each commit's parent.
    assert "| `2127842` | `b992c83` |" in text, "the correction's parent is not recorded"
    assert "| `8f35b9f` | `2127842` |" in text, "the ordering fix's parent is not recorded"

    # And the publication state, because a correction that quietly became
    # published would change what all of this means.
    assert "The remote remains at `b992c83`" in text


def test_patch_artifacts_are_recorded_with_digests() -> None:
    """Both artifacts, with distinct digests, and the incremental one separate."""

    import re

    text = _status()
    digests = dict(
        (name, digest)
        for name, digest in re.findall(
            r"`(exports/[a-z0-9-]+\.patch)`[^|]*\| (?:[^|]*\| )?`([0-9a-f]{64})`", text
        )
    )
    for expected in (
        "exports/cp17-correction-1-2127842.patch",
        "exports/cp17-correction-2-08c839b.patch",
        "exports/cp17-corrections-b992c83-to-0f33432.patch",
        "exports/cp17-full-line-a0916da-to-0f33432.patch",
    ):
        assert expected in digests, (expected, sorted(digests))

    # The defect the reviewer found: two artifacts under different names shared
    # one digest, because both were exported over the same range. A set of
    # artifacts claiming different scopes must not contain that.
    assert len(set(digests.values())) == len(digests), (
        f"two artifacts share a digest, so one scope is exported twice: {digests}"
    )

    # Each artifact must name the range it actually covers.
    assert "`b992c83..HEAD` (3)" in text
    assert "`a0916da..HEAD` (5)" in text
    # Reconstruction is the only claim worth making about a patch.
    assert "verified by reconstruction" in text.lower()
