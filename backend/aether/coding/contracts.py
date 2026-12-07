"""Typed Phase 4 coding contracts.

Two kinds of contract live here:

* **Capability argument models** registered with the existing
  :class:`~aether.core.policy.capabilities.CapabilityRegistry`. They extend the
  broker's typed surface; they never replace it. Coding *mutation* deliberately
  reuses ``fs.apply_approved_edit`` so there remains exactly one authoritative
  mutation capability and one grant/ledger path.
* **Coding evidence/proposal records** exchanged with the extension. These are
  pydantic-validated, bounded and hash-bound. They are *evidence*, never
  authority: a proposal cannot authorize itself, and the plan/grant pipeline
  re-derives every security-relevant field.

Everything effectful is classified so the composition can report a truthful
default-off state.
"""

from __future__ import annotations

import re
from datetime import datetime
from enum import StrEnum
from pathlib import Path, PureWindowsPath
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from aether.core.contracts.policy import RiskTier
from aether.core.contracts.receipt import RecoveryClass
from aether.core.contracts.resource import DataClass
from aether.core.policy.capabilities import (
    CapabilityArguments,
    CapabilityDefinition,
    CapabilityRegistry,
    ResourceArguments,
)

_RESOURCE_ID = re.compile(r"^(?:file|directory):[0-9a-fA-F-]{36}$")
_HEX_SHA256 = re.compile(r"^[0-9a-fA-F]{64}$")
_B64 = re.compile(r"^[A-Za-z0-9+/]*={0,2}$")

# Effectful coding capabilities. ``coding.run_tests`` is the only one that can
# execute project code; it is registered as a contract but is never present in
# the broker's ``executors`` set in an ordinary launch, so it answers
# NOT_AVAILABLE. The mutation path is ``fs.apply_approved_edit`` (reused).
CODING_EFFECTFUL_CAPABILITIES: frozenset[str] = frozenset({"coding.run_tests"})

# Capabilities the coding transport may call without a trusted approval.
CODING_READ_CAPABILITIES: frozenset[str] = frozenset(
    {"coding.context.get", "coding.inspect.repository"}
)


class CodingContextArguments(CapabilityArguments):
    """Read-only workspace/editor evidence for the connected extension."""

    require_active_editor: bool = False


class RepositoryInspectArguments(ResourceArguments):
    """Bounded, read-only repository inspection (Git status/diff evidence)."""

    include_status: bool = True
    include_diff: bool = False
    max_entries: int = Field(default=50, ge=1, le=200)
    max_diff_bytes: int = Field(default=32_768, ge=1, le=262_144)


class RepositoryInspectionEvidence(BaseModel):
    """Typed bounded Git output returned for explicit human review."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    root_id: str = Field(min_length=1, max_length=128)
    executable_sha256: str = Field(pattern=_HEX_SHA256)
    runtime_manifest_sha256: str = Field(pattern=_HEX_SHA256)
    status_return_code: int
    status_text: str = Field(max_length=32_768)
    status_stderr: str = Field(max_length=2_048)
    status_duration_ms: int = Field(ge=0, le=30_000)
    diff_return_code: int
    diff_text: str = Field(max_length=32_768)
    diff_stderr: str = Field(max_length=2_048)
    diff_duration_ms: int = Field(ge=0, le=30_000)


class TestRunArguments(ResourceArguments):
    """Typed, exact test invocation. No shell string can be expressed.

    The working directory is a registry-issued ``directory:`` resource, the
    executable is identified by an absolute path *and* a SHA-256 that the
    runner verifies, and the argument vector is an immutable list. ``argv``
    may not contain a shell metacharacter because it is never passed to a
    shell; the runner ``exec``s the verified executable directly.
    """

    __test__ = False

    operation: Literal["run_tests"] = "run_tests"
    executable_path: str = Field(min_length=1, max_length=1024)
    executable_sha256: str = Field(pattern=_HEX_SHA256)
    argv: tuple[str, ...] = Field(default=(), max_length=64)
    env_policy: Literal["inherit_minimal", "explicit"] = "inherit_minimal"
    network_policy: Literal["disabled", "loopback_only"] = "disabled"
    timeout_seconds: int = Field(default=60, ge=1, le=600)
    max_output_bytes: int = Field(default=65_536, ge=1, le=1_048_576)
    max_memory_mb: int = Field(default=512, ge=16, le=8192)

    @field_validator("executable_path")
    @classmethod
    def require_absolute_executable(cls, value: str) -> str:
        if not (Path(value).is_absolute() or PureWindowsPath(value).is_absolute()):
            raise ValueError("test executable path must be absolute")
        if any(ord(char) < 32 for char in value):
            raise ValueError("test executable path contains control characters")
        return value

    @field_validator("argv")
    @classmethod
    def validate_argument_vector(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if any(
            len(argument) > 1024 or "\\x00" in argument or any(ord(ch) < 32 for ch in argument)
            for argument in value
        ):
            raise ValueError("test arguments must be bounded plain argv strings")
        return value


class LineEnding(StrEnum):
    LF = "lf"
    CRLF = "crlf"


class SupportedEncoding(StrEnum):
    """Encodings currently rendered by the canonical exact-diff authority."""

    UTF_8 = "utf-8"
    UTF_8_BOM = "utf-8-bom"


SUPPORTED_ENCODINGS: frozenset[str] = frozenset({item.value for item in SupportedEncoding})
SUPPORTED_LINE_ENDINGS: frozenset[str] = frozenset({item.value for item in LineEnding})


class FilePatch(BaseModel):
    """One exact file change proposed by the coding model or a fixture.

    The post-image is carried as base64 so the planner can bind it by hash; the
    persisted plan stores only digests (the executor re-derives the canonical
    rendering from the actual bytes at execution time). ``ranges`` is optional
    human evidence; authorization is bound to the exact pre/post images, not to
    a range a client asserts.
    """

    model_config = ConfigDict(extra="forbid")

    resource_id: str = Field(pattern=_RESOURCE_ID)
    display_name: str = Field(min_length=1, max_length=256)
    pre_sha256: str = Field(pattern=_HEX_SHA256)
    post_sha256: str = Field(pattern=_HEX_SHA256)
    pre_bytes: int = Field(ge=0, le=4_194_304)
    post_bytes: int = Field(ge=0, le=4_194_304)
    document_version: int | None = Field(default=None, ge=0)
    editor_uri: str | None = Field(default=None, max_length=1_000)
    buffer_sha256: str | None = Field(default=None, pattern=_HEX_SHA256)
    disk_sha256: str | None = Field(default=None, pattern=_HEX_SHA256)
    dirty: bool = False
    encoding: SupportedEncoding = SupportedEncoding.UTF_8
    line_ending: LineEnding = LineEnding.LF
    final_newline: bool = True
    post_image_base64: str = Field(min_length=0, max_length=5_580_000)
    unified_diff: str = Field(default="", max_length=64_000)
    diff_sha256: str = Field(pattern=_HEX_SHA256)
    effect_sha256: str = Field(pattern=_HEX_SHA256)
    ranges: tuple[str, ...] = Field(default=(), max_length=64)

    @field_validator("post_image_base64")
    @classmethod
    def validate_base64_alphabet(cls, value: str) -> str:
        if _B64.fullmatch(value) is None or len(value) % 4 != 0:
            raise ValueError("post_image_base64 must be canonical base64")
        return value

    @property
    def post_image(self) -> bytes:
        import base64

        try:
            return base64.b64decode(self.post_image_base64, validate=True)
        except Exception as exc:  # pragma: no cover - guarded by validation
            raise ValueError("post_image_base64 is not valid base64") from exc


class PatchDependency(BaseModel):
    """A declared ordering/dependency relationship between two file patches.

    Dependencies reference the affected resource, never a client-asserted step
    identity; the planner derives step IDs deterministically from the task,
    revision and resource.
    """

    model_config = ConfigDict(extra="forbid")

    resource_id: str = Field(pattern=_RESOURCE_ID)
    depends_on_resource_ids: tuple[str, ...] = Field(default=(), max_length=32)


class CodingPatchProposal(BaseModel):
    """A bounded multi-file coding proposal.

    ``source`` distinguishes a real local model proposal from a deterministic
    fixture. Fixture proposals are used only for repeatable integration tests
    and are never presented as evidence of model capability.
    """

    model_config = ConfigDict(extra="forbid")

    proposal_id: UUID
    task_id: UUID
    plan_revision: int = Field(ge=1)
    session_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    workspace_id: str = Field(min_length=1, max_length=128)
    active_editor_uri: str | None = Field(default=None, max_length=1_000)
    files: tuple[FilePatch, ...] = Field(min_length=1, max_length=32)
    dependencies: tuple[PatchDependency, ...] = Field(default=(), max_length=32)
    risk_tier: RiskTier = RiskTier.MODIFY
    recovery_class: RecoveryClass = RecoveryClass.SNAPSHOT_RESTORABLE
    expected_side_effects: tuple[str, ...] = Field(default=(), max_length=32)
    verification_plan: tuple[str, ...] = Field(default=(), max_length=32)
    source: Literal["local_model", "fixture"] = "local_model"
    model_id: str | None = Field(default=None, max_length=128)
    created_at: datetime

    @property
    def resource_ids(self) -> tuple[str, ...]:
        return tuple(item.resource_id for item in self.files)


class ConsentedSourceContext(BaseModel):
    """One backend-issued opaque, per-resource source-consent reference.

    Instances are minted by the trusted CodingBridge only after its caller has
    completed a separate explicit source-disclosure step. They are not accepted
    in extension-originated WorkspaceContextInbound payloads.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    resource_ref: str = Field(pattern=r"^[a-f0-9]{32}$")
    resource_id: str = Field(pattern=_RESOURCE_ID)
    uri: str = Field(min_length=1, max_length=1_000)
    source_text: str = Field(max_length=49_152)
    buffer_sha256: str = Field(pattern=_HEX_SHA256)
    disk_sha256: str = Field(pattern=_HEX_SHA256)
    document_version: int | None = Field(default=None, ge=0)
    encoding: SupportedEncoding = SupportedEncoding.UTF_8
    line_ending: LineEnding = LineEnding.LF
    observed_at: datetime


class EditorSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start_line: int = Field(ge=0)
    start_character: int = Field(ge=0)
    end_line: int = Field(ge=0)
    end_character: int = Field(ge=0)
    selected_text_sha256: str | None = Field(default=None, pattern=_HEX_SHA256)

    @model_validator(mode="after")
    def validate_order(self) -> EditorSelection:
        if (self.end_line, self.end_character) < (self.start_line, self.start_character):
            raise ValueError("selection end must not precede its start")
        return self


class DiagnosticEvidence(BaseModel):
    """One bounded language diagnostic. Content is untrusted source data."""

    model_config = ConfigDict(extra="forbid")

    severity: Literal["error", "warning", "information", "hint"]
    message: str = Field(max_length=2_000)
    source: str = Field(default="", max_length=64)
    line: int = Field(ge=0, le=1_000_000)
    code: str | None = Field(default=None, max_length=64)


class GitFileEvidence(BaseModel):
    """Complete-content evidence for human review of one changed file.

    Checkpoint 13 replaced a truncated message-box preview with this record.
    The earlier shape carried a ``diff_excerpt`` capped at 8,192 characters
    with no indication that anything had been cut, so a reviewer could approve
    a change while looking at a prefix of it. This record never pretends to be
    complete when it is not:

    * ``content_digest`` is the SHA-256 of the *entire* reviewed payload, so an
      authorized proposal-context payload can be bound to exactly these bytes
      even when the inline copy had to be shortened;
    * ``content_bytes`` is the true size of the reviewed payload;
    * ``truncated`` states plainly whether ``diff_excerpt`` is the whole
      payload or only its head.

    A payload larger than the inline bound is delivered through the review
    surface (see ``aether.coding.review``), not silently shortened here.
    """

    model_config = ConfigDict(extra="forbid")

    path: str = Field(min_length=1, max_length=512)
    status: str = Field(min_length=1, max_length=64)
    diff_excerpt: str = Field(default="", max_length=8_192)
    content_digest: str = Field(default="", max_length=64)
    content_bytes: int = Field(default=0, ge=0, le=64 * 1024 * 1024)
    truncated: bool = False

    @field_validator("content_digest")
    @classmethod
    def _digest_shape(cls, value: str) -> str:
        if value and not _HEX_SHA256.fullmatch(value):
            raise ValueError("content_digest must be a SHA-256 hex digest or empty")
        return value.lower()

    @model_validator(mode="after")
    def _truncation_is_consistent(self) -> GitFileEvidence:
        if self.truncated and not self.content_digest:
            raise ValueError("a truncated excerpt must still carry the full-content digest")
        if (
            not self.truncated
            and self.content_digest
            and self.content_bytes < len(self.diff_excerpt)
        ):
            raise ValueError("content_bytes cannot be smaller than the inline excerpt")
        return self


class WorkspaceContextEvidence(BaseModel):
    """Authorized, privacy-gated editor/workspace observation.

    The extension collects this on demand. Source text, diagnostics and Git
    output are ``UNTRUSTED`` data; this record carries evidence, not authority.
    """

    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    user_invoked: bool = False
    source_consent: bool = False
    include_diagnostics: bool = False
    workspace_id: str = Field(min_length=1, max_length=128)
    workspace_folders: tuple[str, ...] = Field(default=(), max_length=16)
    active_editor_uri: str | None = Field(default=None, max_length=1_000)
    active_resource_id: str | None = Field(default=None, pattern=_RESOURCE_ID)
    source_text: str | None = Field(default=None, max_length=49_152)
    source_truncated: bool = False
    selected_text: str | None = Field(default=None, max_length=8_192)
    selection_truncated: bool = False
    document_version: int | None = Field(default=None, ge=0)
    dirty: bool = False
    line_ending: LineEnding = LineEnding.LF
    encoding: SupportedEncoding = SupportedEncoding.UTF_8
    buffer_sha256: str | None = Field(default=None, pattern=_HEX_SHA256)
    disk_sha256: str | None = Field(default=None, pattern=_HEX_SHA256)
    selection: EditorSelection | None = None
    diagnostics: tuple[DiagnosticEvidence, ...] = Field(default=(), max_length=200)
    git_branch: str | None = Field(default=None, max_length=256)
    git_status: tuple[GitFileEvidence, ...] = Field(default=(), max_length=200)
    observed_at: datetime
    data_class: DataClass = DataClass.PRIVATE


class WorkspaceContextInbound(BaseModel):
    """Strict TypeScript extension wire schema without client workspace identity."""

    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    user_invoked: bool = False
    source_consent: bool = False
    include_diagnostics: bool = False
    workspace_folders: tuple[str, ...] = Field(default=(), max_length=16)
    active_editor_uri: str | None = Field(default=None, max_length=1_000)
    active_resource_id: str | None = Field(default=None, pattern=_RESOURCE_ID)
    source_text: str | None = Field(default=None, max_length=49_152)
    source_truncated: bool = False
    selected_text: str | None = Field(default=None, max_length=8_192)
    selection_truncated: bool = False
    document_version: int | None = Field(default=None, ge=0)
    dirty: bool = False
    line_ending: LineEnding = LineEnding.LF
    encoding: SupportedEncoding = SupportedEncoding.UTF_8
    buffer_sha256: str | None = Field(default=None, pattern=_HEX_SHA256)
    disk_sha256: str | None = Field(default=None, pattern=_HEX_SHA256)
    selection: EditorSelection | None = None
    diagnostics: tuple[DiagnosticEvidence, ...] = Field(default=(), max_length=200)
    git_branch: str | None = Field(default=None, max_length=256)
    git_status: tuple[GitFileEvidence, ...] = Field(default=(), max_length=200)
    observed_at: datetime
    data_class: DataClass = DataClass.PRIVATE


class WorkspaceUnavailable(BaseModel):
    """Explicit absence of an active document; never masquerades as evidence."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["unavailable"]
    reason: Literal[
        "no_active_editor",
        "unsupported_document",
        "unsafe_path",
        "consent_revoked",
        "observation_changed",
    ]


class TestRunOutcome(BaseModel):
    """Structured test-runner outcome. A skipped run is never a pass."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["SUCCEEDED", "FAILED", "TIMED_OUT", "CANCELLED", "UNAVAILABLE"]
    return_code: int | None = None
    stdout_excerpt: str = Field(default="", max_length=8_192)
    stderr_excerpt: str = Field(default="", max_length=8_192)
    duration_ms: int | None = Field(default=None, ge=0)
    executed: bool = False
    reason_code: str | None = Field(default=None, max_length=128)


def coding_capability_registry() -> CapabilityRegistry:
    """Phase 2 filesystem contracts plus the typed Phase 4 coding surface.

    Registration is a contract only. ``coding.run_tests`` is deliberately not
    added to any broker's ``executors`` set in an ordinary launch, so it
    answers ``CAPABILITY_EXECUTOR_NOT_AVAILABLE``; turning it on requires the
    separately reviewed isolation and approval decision.
    """

    registry = CapabilityRegistry.phase2_filesystem()
    registry.register(
        CapabilityDefinition(
            "coding.context.get",
            RiskTier.OBSERVE,
            CodingContextArguments,
            None,
        )
    )
    registry.register(
        CapabilityDefinition(
            "coding.inspect.repository",
            RiskTier.OBSERVE,
            RepositoryInspectArguments,
            "directory",
        )
    )
    registry.register(
        CapabilityDefinition(
            "coding.run_tests",
            RiskTier.MODIFY,
            TestRunArguments,
            "directory",
        )
    )
    return registry


__all__ = [
    "CODING_EFFECTFUL_CAPABILITIES",
    "CODING_READ_CAPABILITIES",
    "SUPPORTED_ENCODINGS",
    "SUPPORTED_LINE_ENDINGS",
    "CapabilityRegistry",
    "CodingContextArguments",
    "CodingPatchProposal",
    "ConsentedSourceContext",
    "DiagnosticEvidence",
    "EditorSelection",
    "FilePatch",
    "GitFileEvidence",
    "LineEnding",
    "PatchDependency",
    "RepositoryInspectArguments",
    "SupportedEncoding",
    "TestRunArguments",
    "TestRunOutcome",
    "WorkspaceContextEvidence",
    "WorkspaceContextInbound",
    "WorkspaceUnavailable",
    "coding_capability_registry",
]
