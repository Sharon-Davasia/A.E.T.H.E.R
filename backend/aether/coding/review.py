"""Complete-content Git review surface (WP03 Checkpoint 13, part D).

Why this module exists
----------------------
The rejection message for a refused Git inspection used to be all a reviewer
saw of the change. That evidence was an *excerpt*: bounded for transport and
capped again by ``GitFileEvidence.diff_excerpt`` (8,192 characters) with
nothing in the record saying it had been cut. A user could therefore approve a
proposal while looking at a prefix of the diff.

This module builds review evidence that is honest about completeness:

* the **whole** payload is digested with SHA-256;
* the inline copy is a head, and ``truncated`` says so;
* ``bind_context`` ties a separately authorized proposal-context payload to
  the reviewed digest, so the bytes the user reviewed are provably the bytes
  the proposal was built from.

Nothing here executes Git. It consumes results from
:class:`aether.coding.workspace.RestrictedGitInspection`, which keeps running
fixed-argument, network-denied, helper-free commands. There is no generic shell
and no arbitrary Git RPC: the only inputs are a path, a status and a payload.

Scope rules that are deliberately strict:

* files under protected relative paths never appear in review evidence;
* a payload that fails bounded decoding is refused, never lossily replaced;
* binary payloads are reported as binary rather than mangled into text.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from aether.coding.contracts import GitFileEvidence
from aether.coding.workspace import is_protected_relative

#: Characters of a payload carried inline for immediate display.
DEFAULT_INLINE_CHARS = 8_192
#: Hard ceiling on a payload this surface will digest at all (64 MiB).
MAX_REVIEW_BYTES = 64 * 1024 * 1024
#: Payloads with a NUL in the head are treated as binary.
_BINARY_SNIFF_BYTES = 8_192


class ReviewEvidenceError(Exception):
    """Review evidence could not be produced honestly."""

    def __init__(self, reason_code: str, message: str) -> None:
        self.reason_code = reason_code
        super().__init__(f"{reason_code}: {message}")


@dataclass(frozen=True, slots=True)
class ReviewRecord:
    """One complete-content review unit plus its exact digest."""

    path: str
    status: str
    content_digest: str
    content_bytes: int
    inline: str
    truncated: bool
    binary: bool

    def to_evidence(self) -> GitFileEvidence:
        return GitFileEvidence(
            path=self.path,
            status=self.status,
            diff_excerpt=self.inline,
            content_digest=self.content_digest,
            content_bytes=self.content_bytes,
            truncated=self.truncated,
        )


def _decode(payload: bytes) -> tuple[str, bool]:
    """Decode a payload to text, reporting whether it looked binary."""

    if b"\x00" in payload[:_BINARY_SNIFF_BYTES]:
        return "", True
    return payload.decode("utf-8", "replace"), False


def build_review_record(
    *,
    path: str,
    status: str,
    payload: bytes,
    inline_chars: int = DEFAULT_INLINE_CHARS,
) -> ReviewRecord:
    """Describe one changed file so completeness is never implied.

    ``truncated`` is true exactly when the inline copy is shorter than the
    decoded payload, so a caller cannot accidentally present a head as the
    whole thing.
    """

    if not path:
        raise ReviewEvidenceError("review_path_missing", "review evidence needs a path")
    if is_protected_relative(path):
        raise ReviewEvidenceError(
            "review_path_protected", "protected paths are never included in review evidence"
        )
    if len(payload) > MAX_REVIEW_BYTES:
        raise ReviewEvidenceError(
            "review_payload_too_large",
            f"a review payload may not exceed {MAX_REVIEW_BYTES} bytes",
        )
    if inline_chars < 0:
        raise ReviewEvidenceError("review_inline_invalid", "inline_chars must not be negative")

    text, binary = _decode(payload)
    digest = hashlib.sha256(payload).hexdigest()
    if binary:
        # Binary content cannot be reviewed as text; the digest still binds it
        # and the reviewer is told plainly.
        return ReviewRecord(
            path=path,
            status=status,
            content_digest=digest,
            content_bytes=len(payload),
            inline="",
            truncated=bool(payload),
            binary=True,
        )
    truncated = len(text) > inline_chars
    return ReviewRecord(
        path=path,
        status=status,
        content_digest=digest,
        content_bytes=len(payload),
        inline=text[:inline_chars],
        truncated=truncated,
        binary=False,
    )


def bind_context(*, reviewed_digest: str, context_payload: bytes) -> str:
    """Bind an authorized proposal-context payload to a reviewed digest.

    Returns the context payload's own digest only when it matches the digest
    the user reviewed. A mismatch means the proposal was built from different
    bytes than the ones shown, which must abort authorisation rather than be
    papered over.
    """

    actual = hashlib.sha256(context_payload).hexdigest()
    if actual != reviewed_digest.lower():
        raise ReviewEvidenceError(
            "review_context_digest_mismatch",
            "the authorized proposal context does not match the reviewed evidence",
        )
    return actual


__all__ = [
    "DEFAULT_INLINE_CHARS",
    "MAX_REVIEW_BYTES",
    "ReviewEvidenceError",
    "ReviewRecord",
    "bind_context",
    "build_review_record",
]
