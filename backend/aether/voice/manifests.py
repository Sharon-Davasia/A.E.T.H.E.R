"""Verified runtime/model manifests for voice assets (Phase 5, Work Package H).

Every local runtime executable, model and voice package used by the voice
pipeline is described by a :class:`VoiceAssetManifest` carrying version,
SHA-256, provenance, supported platform, identity, license record and
compatibility.  Assets that are missing or fail integrity verification
surface an explicit unavailable state — there is no automatic download and
no provider fallback.

License distinctions preserved here (Master Specification):

* openWakeWord **code** (Apache-2.0) versus its **supplied pretrained
  weights** (non-commercial-sharealike) are recorded separately;
* the whisper.cpp **runtime** and the **Whisper weights** require separate
  verification;
* Kokoro **runtime**, **model** and **voice packages** each need exact
  license review;
* the maintained Piper fork carries **GPL-3.0** implications for
  redistribution.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from aether.voice.contracts import (
    RuntimeComponentState,
    RuntimeHealth,
    VoiceFailureCode,
)

MAX_MANIFEST_BYTES = 65_536
_HEX_SHA256 = r"^[0-9a-fA-F]{64}$"
_HEX_SHA256_PATTERN = re.compile(_HEX_SHA256)


class AssetLicenseRecord(BaseModel):
    """Exact license record; redistribution is never assumed."""

    model_config = ConfigDict(extra="forbid", strict=True)

    spdx_id: str = Field(min_length=1, max_length=128)
    component: Literal["code", "runtime", "weights", "model", "voice_package"]
    redistributable: bool = False
    commercial_use: bool = False
    notes: str = Field(default="", max_length=1024)

    @model_validator(mode="after")
    def _no_unproven_redistribution(self) -> AssetLicenseRecord:
        if self.redistributable and not self.notes:
            raise ValueError("a redistributable claim requires evidence recorded in notes")
        return self


class VoiceAssetManifest(BaseModel):
    """Manifest for one verified voice runtime/model/voice asset."""

    model_config = ConfigDict(extra="forbid", strict=True)

    schema_version: str = "1.0"
    component: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9._:-]{1,64}$")
    version: str = Field(min_length=1, max_length=128)
    sha256: str = Field(pattern=_HEX_SHA256)
    provenance: str = Field(min_length=1, max_length=512)
    supported_platform: str = Field(min_length=1, max_length=128)
    identity: str = Field(min_length=1, max_length=256)
    license: AssetLicenseRecord
    compatibility: str = Field(min_length=1, max_length=512)


class VerifiedAsset:
    """A manifest plus its resolved local path."""

    def __init__(self, manifest: VoiceAssetManifest, path: Path) -> None:
        self.manifest = manifest
        self.path = path


def load_pinned_manifest(path: Path, pinned_sha256: str) -> VoiceAssetManifest:
    """Load a manifest ONLY under an independently approved byte pin.

    ``pinned_sha256`` is the SHA-256 of the MANIFEST FILE BYTES — approved
    out of band by the owner (runtime provisioning procedure).  It is
    distinct from the asset digest recorded inside the manifest.  A missing
    or mismatched pin is an explicit unavailable state: there is no automatic
    pin creation and an environment-supplied manifest is never trusted on its
    own.
    """
    if not pinned_sha256 or not _HEX_SHA256_PATTERN.fullmatch(pinned_sha256.strip()):
        raise ValueError("manifest byte pin is absent or malformed")
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise ValueError("voice asset manifest is missing") from exc
    digest = hashlib.sha256(data).hexdigest()
    if digest.lower() != pinned_sha256.strip().lower():
        raise ValueError("manifest byte pin does not match the reviewed manifest")
    return load_voice_asset_manifest(path)


def load_voice_asset_manifest(path: Path) -> VoiceAssetManifest:
    """Load and validate a bounded manifest document."""
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise ValueError("voice asset manifest is missing") from exc
    if len(data) > MAX_MANIFEST_BYTES:
        raise ValueError("voice asset manifest exceeds its size limit")
    try:
        raw = json.loads(data.decode("utf-8"))
        return VoiceAssetManifest.model_validate(raw)
    except (UnicodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError("voice asset manifest is invalid") from exc


def verify_asset(asset: VerifiedAsset, expected_path: str) -> tuple[bool, str]:
    """Verify presence, identity and SHA-256 of one provisioned asset.

    The trust model (runtime completion, WP1.5):

    * the asset file must live at the EXACT provisioned path the caller
      expects — an asset cannot be verified against one path and used at
      another, and multiple identities never share one runtime path;
    * the asset's bytes must match the SHA-256 recorded INSIDE its reviewed
      manifest;
    * the manifest itself is trusted through an independent byte pin
      (:func:`load_pinned_manifest`), not through this function.

    Returns ``(ok, detail)``; a missing or mismatched asset is an explicit
    unavailable state, never a download trigger.
    """
    target = asset.path
    try:
        expected = Path(expected_path)
        if not expected_path or expected.resolve() != target.resolve():
            return (
                False,
                f"{asset.manifest.component}: asset path does not match its reviewed location",
            )
    except OSError:
        return False, f"{asset.manifest.component}: asset path could not be resolved"
    if not target.is_file():
        return False, f"{asset.manifest.component}: asset file is not provisioned"
    try:
        digest = hashlib.sha256()
        with target.open("rb") as stream:
            while True:
                block = stream.read(1 << 20)
                if not block:
                    break
                digest.update(block)
    except OSError:
        return False, f"{asset.manifest.component}: asset file could not be read"
    if digest.hexdigest().lower() != asset.manifest.sha256.lower():
        return False, f"{asset.manifest.component}: SHA-256 mismatch (integrity failure)"
    return True, f"{asset.manifest.component}: verified"


def asset_health(component: str, asset: VerifiedAsset | None, path: str) -> RuntimeHealth:
    """Truthful health for a provisioned-or-not asset."""
    from datetime import UTC, datetime

    now = datetime.now(UTC)
    if asset is None or not path:
        return RuntimeHealth(
            component=component,
            state=RuntimeComponentState.UNAVAILABLE,
            reason=VoiceFailureCode.RUNTIME_UNAVAILABLE,
            detail=f"{component}: runtime/model asset is not provisioned",
            checked_at=now,
        )
    ok, detail = verify_asset(asset, path)
    if not ok:
        return RuntimeHealth(
            component=component,
            state=RuntimeComponentState.UNAVAILABLE,
            reason=VoiceFailureCode.ASSET_INTEGRITY_FAILED,
            detail=detail,
            checked_at=now,
        )
    return RuntimeHealth(
        component=component,
        state=RuntimeComponentState.AVAILABLE,
        detail=detail,
        checked_at=now,
    )


__all__ = [
    "AssetLicenseRecord",
    "VerifiedAsset",
    "VoiceAssetManifest",
    "asset_health",
    "load_voice_asset_manifest",
    "verify_asset",
]
