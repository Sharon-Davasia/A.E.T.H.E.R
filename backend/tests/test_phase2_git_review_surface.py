"""Git review evidence completeness (WP03 CP13, part D).

Two distinct concerns are pinned here.

**Review completeness.** A reviewer must never be shown a prefix of a change
and told it is the change. ``GitFileEvidence`` now carries the full-content
digest, the true byte count and an explicit ``truncated`` flag, and
``aether.coding.review`` refuses to build evidence for protected paths or
payloads beyond its ceiling.

**Threat matrix.** The restricted inspection's protections must stay in place.
Each test below asserts one row of the matrix in the source that implements
it, so a refactor that quietly drops a protection fails here.
"""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest

from aether.coding import review, workspace
from aether.coding.contracts import GitFileEvidence
from aether.coding.review import ReviewEvidenceError, bind_context, build_review_record

# ---------------------------------------------------------------------------
# 1. Review evidence is honest about completeness
# ---------------------------------------------------------------------------


def test_small_payload_is_reported_complete() -> None:
    record = build_review_record(path="src/app.py", status="M", payload=b"print('hi')\n")
    assert record.truncated is False
    assert record.binary is False
    assert record.content_bytes == 12
    evidence = record.to_evidence()
    assert evidence.truncated is False
    assert evidence.diff_excerpt == "print('hi')\n"
    assert evidence.content_digest == record.content_digest


def test_large_payload_is_marked_truncated_with_full_digest() -> None:
    payload = b"x" * 20_000
    record = build_review_record(path="src/big.py", status="M", payload=payload)

    assert record.truncated is True, "a shortened excerpt must say it was shortened"
    assert len(record.inline) == review.DEFAULT_INLINE_CHARS
    assert record.content_bytes == 20_000
    # The digest covers the whole payload, not the excerpt.
    import hashlib

    assert record.content_digest == hashlib.sha256(payload).hexdigest()

    evidence = record.to_evidence()
    assert evidence.truncated is True
    # The excerpt alone is not enough to reconstruct the digest.
    assert hashlib.sha256(evidence.diff_excerpt.encode()).hexdigest() != (
        evidence.content_digest
    )


def test_contract_refuses_truncation_without_a_digest() -> None:
    with pytest.raises(ValueError):
        GitFileEvidence(path="a.py", status="M", truncated=True)


def test_contract_rejects_a_malformed_digest() -> None:
    with pytest.raises(ValueError):
        GitFileEvidence(path="a.py", status="M", content_digest="not-a-digest")


def test_protected_paths_never_produce_review_evidence() -> None:
    for protected in (
        ".env",
        ".git/config",
        "id_rsa",              # private key with no separator to key on
        ".ssh/config",         # credential directory
        "store.kdbx",
    ):
        with pytest.raises(ReviewEvidenceError) as raised:
            build_review_record(path=protected, status="M", payload=b"secret")
        assert raised.value.reason_code == "review_path_protected"


def test_binary_payload_is_reported_not_mangled() -> None:
    record = build_review_record(path="bin/blob", status="M", payload=b"\x00\x01\x02data")
    assert record.binary is True
    assert record.inline == ""
    assert record.truncated is True
    assert record.to_evidence().truncated is True


def test_oversized_payload_is_refused() -> None:
    with pytest.raises(ReviewEvidenceError) as raised:
        build_review_record(
            path="huge.bin", status="M", payload=b"x" * (review.MAX_REVIEW_BYTES + 1)
        )
    assert raised.value.reason_code == "review_payload_too_large"


# ---------------------------------------------------------------------------
# 2. Digests bind the reviewed bytes to the proposal context
# ---------------------------------------------------------------------------


def test_context_binding_accepts_exact_bytes() -> None:
    payload = b"exact reviewed bytes\n"
    record = build_review_record(path="a.py", status="M", payload=payload)
    assert bind_context(reviewed_digest=record.content_digest, context_payload=payload) == (
        record.content_digest
    )


def test_context_binding_refuses_anything_else() -> None:
    record = build_review_record(path="a.py", status="M", payload=b"reviewed")
    with pytest.raises(ReviewEvidenceError) as raised:
        bind_context(reviewed_digest=record.content_digest, context_payload=b"different")
    assert raised.value.reason_code == "review_context_digest_mismatch"


def test_binding_is_insensitive_to_digest_case() -> None:
    payload = b"case"
    record = build_review_record(path="a.py", status="M", payload=payload)
    assert bind_context(
        reviewed_digest=record.content_digest.upper(), context_payload=payload
    )


# ---------------------------------------------------------------------------
# 3. Threat matrix: every protection is still implemented
# ---------------------------------------------------------------------------


def _run_raw_source() -> str:
    return inspect.getsource(workspace.RepositoryInspector._run_raw)


@pytest.mark.parametrize(
    ("setting", "why"),
    [
        ("GIT_CONFIG_NOSYSTEM", "system config could select helpers"),
        ("GIT_CONFIG_GLOBAL", "global config could select helpers"),
        ("GIT_ATTR_NOSYSTEM", "system attributes could invoke filters"),
        ("GIT_NO_LAZY_FETCH", "implicit fetching must be impossible"),
        ("GIT_NO_REPLACE_OBJECTS", "replace objects would rewrite history silently"),
        ("GIT_OPTIONAL_LOCKS", "inspection must not take optional locks"),
        ("GIT_TERMINAL_PROMPT", "no interactive credential prompts"),
        ("GIT_CONFIG_COUNT", "no injected config entries"),
    ],
)
def test_environment_denies_configuration_and_network(setting: str, why: str) -> None:
    assert setting in _run_raw_source(), f"{setting} removed: {why}"


@pytest.mark.parametrize(
    "neutraliser",
    [
        "diff.external=",
        "diff.textconv=",
        "credential.helper=",
        "core.fsmonitor=",
        "core.pager=cat",
        "core.quotepath=false",
        "core.editor=",
    ],
)
def test_helpers_are_neutralised_on_the_command_line(neutraliser: str) -> None:
    assert neutraliser in _run_raw_source()


def test_hooks_are_disabled() -> None:
    source = _run_raw_source()
    assert "core.hooksPath" in source


def test_no_generic_shell_is_ever_used() -> None:
    for method in (
        workspace.RepositoryInspector._run_raw,
        workspace.RepositoryInspector.status,
        workspace.RepositoryInspector.diff,
    ):
        source = inspect.getsource(method)
        assert "shell=True" not in source
        assert "os.system" not in source


def test_repository_config_is_restricted_to_inert_keys() -> None:
    source = inspect.getsource(workspace.RepositoryInspector._preflight_repository)
    # Includes are refused by shape, and only inert sections are allowed.
    assert "config includes and subsections are unsupported" in source
    assert '"core", "user"' in source or "{'core', 'user'}" in source
    for forbidden_metadata in (
        "config.worktree",
        "commondir",
        "alternates",
        ".gitmodules",
    ):
        assert forbidden_metadata in source, f"{forbidden_metadata} is no longer refused"


def test_layout_hazards_are_refused() -> None:
    source = inspect.getsource(workspace.RepositoryInspector._preflight_repository)
    for marker in (
        "nested repositories",
        ".gitattributes",
        "symbolic links",
        "promisor",
    ):
        assert marker in source, f"layout check for {marker} disappeared"


def test_output_and_deadline_are_bounded() -> None:
    source = inspect.getsource(workspace._communicate_bounded)
    assert "max_bytes" in source
    assert "deadline" in source
    assert "_terminate_tree" in source
    # Overflow and timeout are refusals, not truncations.
    assert "git_output_too_large" in source
    assert "git_timeout" in source


def test_diff_disables_external_tools_and_renames() -> None:
    source = inspect.getsource(workspace.RepositoryInspector._diff)
    for flag in ("--no-ext-diff", "--no-textconv", "--no-renames", "--ignore-submodules=all"):
        assert flag in source, f"{flag} removed from the diff invocation"
    # Rename/copy detection could disclose a protected path's old name.
    assert "--find-renames" not in source


def test_status_disables_renames_and_protected_paths_are_filtered() -> None:
    source = inspect.getsource(workspace.RepositoryInspector._status)
    assert "--no-renames" in source
    assert "is_protected_relative" in source
    assert "continue" in source


def test_no_arbitrary_git_rpc_exists() -> None:
    """Only fixed subcommand builders may exist on the inspection class."""

    public = {
        name
        for name, _ in inspect.getmembers(
            workspace.RepositoryInspector, predicate=inspect.isfunction
        )
        if not name.startswith("_")
    }
    assert public == {"status", "diff", "inspect"}, f"unexpected public Git surface: {sorted(public)}"


def test_argument_lists_are_literals_not_caller_supplied() -> None:
    """No public method may accept arbitrary Git arguments."""

    for name in ("status", "diff"):
        signature = inspect.signature(
            getattr(workspace.RepositoryInspector, name)
        )
        assert list(signature.parameters) == ["self"], (
            f"{name} accepts caller-supplied input; Git arguments must stay fixed"
        )


# ---------------------------------------------------------------------------
# 4. Legitimate configurations the restricted policy deliberately refuses
# ---------------------------------------------------------------------------


def test_refusals_are_documented_for_operators() -> None:
    doc = (
        workspace.RepositoryInspector.__doc__ or ""
    ) + (workspace.__doc__ or "")
    # The policy refuses real, legitimate setups; the runbook records them so
    # an operator is not surprised. See the threat-matrix document.
    from pathlib import Path

    matrix = (
        Path(__file__).parents[2]
        / "docs"
        / "engineering"
        / "WP03_GIT_THREAT_MATRIX.md"
    )
    assert matrix.is_file(), "the Git threat matrix must be documented"
    text = matrix.read_text(encoding="utf-8")
    for refused in (
        "submodule",
        "worktree",
        "alternates",
        ".gitattributes",
        "filter",
        "merge driver",
        "partial clone",
        "symlink",
    ):
        assert refused.lower() in text.lower(), (
            f"the threat matrix does not record the refused '{refused}' configuration"
        )
    assert "legitimate" in text.lower()
    assert doc  # keep the docstrings referenced for readers


# ---------------------------------------------------------------------------
# CP14 part F: the review surface is NOT integrated, and says so
# ---------------------------------------------------------------------------


def test_review_module_is_not_wired_into_production() -> None:
    """The review contract is a tested library, not an integrated control.

    CP13 added `review.py` and described it as the user-review surface. It is
    imported by nothing in `aether/`, so calling it "implemented review" would
    be describing a capability the application does not have. This test states
    the fact so the claim cannot drift back.
    """

    package = Path(__file__).parents[1] / "aether"
    importers = []
    for source in package.rglob("*.py"):
        if source.name == "review.py":
            continue
        text = source.read_text(encoding="utf-8")
        if "from aether.coding.review import" in text or "import aether.coding.review" in text:
            importers.append(source)
    assert importers == [], (
        "review.py is now imported by production code; if the complete-content "
        "surface has genuinely been wired, update this test AND the desktop "
        "main.ts refusal together: " + ", ".join(str(p) for p in importers)
    )


def test_desktop_refuses_repository_inclusion_with_an_explicit_reason() -> None:
    """The application must refuse, not present a bounded excerpt as review."""

    main = Path(__file__).parents[2] / "apps" / "desktop" / "electron" / "main.ts"
    assert main.is_file(), "desktop main process source is missing"
    text = main.read_text(encoding="utf-8")

    assert "repository_review_surface_unavailable" in text
    assert "is NOT equivalent to full review" in text or "NOT equivalent to full review" in text

    # The bounded-excerpt message box must be gone from the proposal path.
    assert "Review bounded Git evidence" not in text, (
        "the bounded-excerpt message box is back; a truncated excerpt plus a "
        "digest is not a review of complete content"
    )
    assert "Authorize inclusion in local proposal" not in text
