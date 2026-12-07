"""Guardrails for the Windows recovery-identity review (WP03 CP13, part B(iv)).

WP03 asks that the Windows identity work be *reviewed* without claiming
Windows-native race resistance from POSIX tests. The review lives in
``docs/engineering/WP03_WINDOWS_IDENTITY_REVIEW.md``; these tests keep it
honest and keep the reviewed code paths from silently disappearing.

Two kinds of assertion live here:

1. **Document honesty** - the review must say that Windows is unvalidated, and
   the handle-based design must be presented as a recommendation rather than an
   implemented feature.
2. **Code presence** - the properties the review describes (bounded read,
   identity comparison, historical root identity, reparse rejection) must still
   be implemented. A refactor that removes one must fail here, because the
   review would otherwise describe code that no longer exists.
"""

from __future__ import annotations

import inspect
import re
from pathlib import Path

import pytest

from aether.core.edits import reconcile
from aether.core.resources import path_safety

REPO = Path(__file__).parents[2]
BACKEND = REPO / "backend"
DOC = REPO / "docs" / "engineering" / "WP03_WINDOWS_IDENTITY_REVIEW.md"


def _doc() -> str:
    assert DOC.is_file(), f"missing identity review: {DOC}"
    return DOC.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# 1. Document honesty
# ---------------------------------------------------------------------------


def test_review_states_windows_is_not_validated() -> None:
    text = _doc().upper()
    assert "NOT VALIDATED ON WINDOWS" in text or "UNVALIDATED" in text
    assert "NO WINDOWS RUN" in text or "NO EVIDENCE" in text


def test_review_presents_handle_based_design_as_recommendation() -> None:
    text = _doc()
    assert "CreateFileW" in text
    assert "FILE_FLAG_OPEN_REPARSE_POINT" in text
    assert "FILE_SHARE_READ" in text
    assert "recommendation" in text.lower(), (
        "the handle-based design must be described as a recommendation, "
        "not as an implemented feature"
    )
    # It must not claim the recommendation is done.
    assert (
        "not a" in text.lower()
        or "not implemented" in text.lower()
        or ("is absent" in text.lower())
    )


def test_review_does_not_claim_posix_results_transfer() -> None:
    text = _doc()
    assert "do not transfer" in text.lower() or "does not transfer" in text.lower()
    for topic in ("st_ino", "st_mtime_ns", "O_NOFOLLOW"):
        assert topic in text, f"review omits the {topic} limitation"


def test_no_test_or_doc_claims_windows_native_race_resistance() -> None:
    """No artefact may assert a property that has not been measured."""

    forbidden = re.compile(
        r"windows[^.\n]{0,80}(?:race[- ]free|race resistance|provably safe)",
        re.IGNORECASE,
    )
    candidates = list((BACKEND / "tests").glob("*.py"))
    candidates += list((REPO / "docs" / "engineering").glob("*.md"))
    offenders = []
    for path in candidates:
        if path.name == "test_wp03_windows_identity_review.py":
            # This file contains the search patterns themselves.
            continue
        text = path.read_text(encoding="utf-8")
        for match in forbidden.finditer(text):
            snippet = match.group(0)
            # A sentence that *denies* the claim is fine.
            context = text[max(0, match.start() - 120) : match.end() + 120].lower()
            if "not " in context or "no " in context or "never" in context:
                continue
            offenders.append(f"{path.name}: {snippet!r}")
    assert not offenders, "unsupported Windows claims: " + "; ".join(offenders)


# ---------------------------------------------------------------------------
# 2. Code presence: every reviewed property still exists
# ---------------------------------------------------------------------------


def test_bounded_read_still_compares_identity_before_and_after() -> None:
    source = inspect.getsource(reconcile.read_bounded_recovery_target)
    assert "reject_reparse_components" in source
    assert "lstat" in source and "fstat" in source
    assert "st_ino" in source and "st_dev" in source
    # Read is bounded, not unbounded read_bytes().
    assert "read_bytes" not in source
    assert "max_bytes + 1" in source or "max_bytes+1" in source


def test_bounded_read_rejects_after_the_read_too() -> None:
    source = inspect.getsource(reconcile.read_bounded_recovery_target)
    # Two rejections: one before open, one after the read.
    assert source.count("reject_reparse_components") >= 2


def test_historical_root_identity_is_still_enforced() -> None:
    from aether.core.composition import _RegistryResourceResolver

    source = inspect.getsource(_RegistryResourceResolver.resolve_intent)
    for token in (
        "root_volume_id",
        "root_device_id",
        "root_file_id",
        "root.canonical_root",
        "fs.read_file",
    ):
        assert token in source, f"resolve_intent no longer checks {token}"
    assert "RecoveryAuthorizationDeferred" in source, (
        "insufficient identity evidence must stay recovery-required"
    )


def test_reparse_rejection_covers_junctions_and_attributes() -> None:
    source = inspect.getsource(path_safety.reject_reparse_components)
    assert "FILE_ATTRIBUTE_REPARSE_POINT" in source
    assert "isjunction" in source
    assert "S_ISLNK" in source


@pytest.mark.parametrize(
    "symbol",
    ["read_bounded_recovery_target", "RecoveryAuthorizationDeferred"],
)
def test_reviewed_symbols_are_importable(symbol: str) -> None:
    assert hasattr(reconcile, symbol), f"{symbol} disappeared from reconcile"
