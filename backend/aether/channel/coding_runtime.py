"""Lazy, local-only model runtime for the trusted coding workflow.

This owns the existing verified llama.cpp supervisor and gateway for the
backend-child lifetime. It never downloads assets or falls back to cloud. If
model assets are not configured or fail integrity/startup checks, coding
proposal requests remain unavailable.
"""

from __future__ import annotations

import asyncio
import contextlib
import re

from aether.model_gateway.base import (
    ModelGateway,
    UnavailableGateway,
    classify_runtime_failure,
)
from aether.model_gateway.llama_cpp import LlamaCppGateway
from aether.model_runtime.config import RuntimeSettings
from aether.model_runtime.manifest import ManifestError, load_manifest
from aether.model_runtime.supervisor import LlamaCppSupervisor, SupervisorError


class CodingModelRuntime:
    """Start the configured, integrity-checked local model at first use."""

    def __init__(
        self, injected: ModelGateway | None = None, *, manifest_sha256: str | None = None
    ) -> None:
        self._gateway = injected
        self._manifest_sha256 = manifest_sha256
        self._supervisor: LlamaCppSupervisor | None = None
        self._attempted = injected is not None
        self._retry_at = 0.0
        self._failure_count = 0
        self._lock = asyncio.Lock()

    async def gateway(self) -> ModelGateway:
        async with self._lock:
            if self._gateway is not None:
                return self._gateway
            now = asyncio.get_running_loop().time()
            if self._attempted and now < self._retry_at:
                return UnavailableGateway("failed", "coding_model_runtime_retry_backoff")
            self._attempted = True
            supervisor: LlamaCppSupervisor | None = None
            gateway: ModelGateway | None = None
            try:
                settings = RuntimeSettings.from_env()
                if not (
                    settings.model_root and settings.manifest_path and settings.llama_server_path
                ):
                    return self._failed("not_installed", "model_manifest_pending")
                if not self._manifest_sha256 or not re.fullmatch(
                    r"[a-f0-9]{64}", self._manifest_sha256
                ):
                    return self._failed("not_installed", "coding_model_manifest_pin_missing")
                if not all(
                    path.is_absolute()
                    for path in (
                        settings.model_root,
                        settings.manifest_path,
                        settings.llama_server_path,
                    )
                ):
                    return self._failed("failed", "coding_model_paths_not_absolute")
                manifest = load_manifest(
                    settings.manifest_path, expected_sha256=self._manifest_sha256
                )
                if not manifest.text_generation:
                    return self._failed("failed", "model_text_generation_unsupported")
                supervisor = LlamaCppSupervisor(
                    executable=settings.llama_server_path,
                    manifest=manifest,
                    model_root=settings.model_root,
                    port=settings.model_port,
                    context_tokens=settings.context_tokens,
                    gpu_layers=settings.gpu_layers,
                    startup_timeout_seconds=settings.startup_timeout_seconds,
                )
                await supervisor.start()
                api_key = supervisor.api_key
                if not api_key:
                    return self._failed("failed", "runtime_credential_missing")
                gateway = LlamaCppGateway(
                    base_url=supervisor.base_url,
                    api_key=api_key,
                    model_id=manifest.model_id,
                    timeout_seconds=settings.request_timeout_seconds,
                )
                health = await gateway.health()
                if not health.ready:
                    return self._failed(
                        "failed", health.detail_code or "runtime_authentication_failed"
                    )
                active_gateway = gateway
                active_supervisor = supervisor
                self._supervisor = active_supervisor
                self._gateway = active_gateway
                self._failure_count = 0
                self._retry_at = 0.0
                supervisor = None
                gateway = None
                return active_gateway
            except asyncio.CancelledError:
                self._attempted = False
                self._retry_at = 0.0
                raise
            except ManifestError:
                return self._failed("failed", "runtime_integrity_failed")
            except SupervisorError as exc:
                # P5-B05: the supervisor's specific bounded reason (e.g.
                # runtime_version_mismatch) survives to the conversational
                # surface instead of collapsing into a generic failure.
                return self._failed("failed", classify_runtime_failure(str(exc)))
            except Exception:
                return self._failed("failed", "runtime_unavailable")
            finally:
                if gateway is not None:
                    close = getattr(gateway, "close", None)
                    if close is not None:
                        with contextlib.suppress(Exception):
                            await close()
                if supervisor is not None:
                    with contextlib.suppress(Exception):
                        await supervisor.stop()

    def _failed(self, state: str, detail: str) -> UnavailableGateway:
        self._failure_count += 1
        delay = min(30.0, 2.0 ** min(self._failure_count - 1, 5))
        self._retry_at = asyncio.get_running_loop().time() + delay
        self._attempted = True
        return UnavailableGateway(state, detail)

    async def close(self) -> None:
        gateway = self._gateway
        supervisor = self._supervisor
        self._gateway = None
        self._supervisor = None
        if gateway is not None:
            close = getattr(gateway, "close", None)
            if close is not None:
                await close()
        if supervisor is not None:
            await supervisor.stop()
