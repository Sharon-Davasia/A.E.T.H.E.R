"""Lazy, local-only model runtime for the trusted coding workflow.

This owns the existing verified llama.cpp supervisor and gateway for the
backend-child lifetime. It never downloads assets or falls back to cloud. If
model assets are not configured or fail integrity/startup checks, coding
proposal requests remain unavailable.
"""

from __future__ import annotations

import asyncio
import contextlib

from aether.model_gateway.base import ModelGateway, UnavailableGateway
from aether.model_gateway.llama_cpp import LlamaCppGateway
from aether.model_runtime.config import RuntimeSettings
from aether.model_runtime.manifest import load_manifest
from aether.model_runtime.supervisor import LlamaCppSupervisor


class CodingModelRuntime:
    """Start the configured, integrity-checked local model at first use."""

    def __init__(self, injected: ModelGateway | None = None) -> None:
        self._gateway = injected
        self._supervisor: LlamaCppSupervisor | None = None
        self._attempted = injected is not None
        self._lock = asyncio.Lock()

    async def gateway(self) -> ModelGateway:
        async with self._lock:
            if self._gateway is not None:
                return self._gateway
            if self._attempted:
                return UnavailableGateway("failed", "coding_model_runtime_unavailable")
            self._attempted = True
            supervisor: LlamaCppSupervisor | None = None
            gateway: ModelGateway | None = None
            try:
                settings = RuntimeSettings.from_env()
                if not (
                    settings.model_root and settings.manifest_path and settings.llama_server_path
                ):
                    return UnavailableGateway("not_installed", "model_manifest_pending")
                manifest = load_manifest(settings.manifest_path)
                if not manifest.text_generation:
                    return UnavailableGateway("failed", "model_text_generation_unsupported")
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
                    return UnavailableGateway("failed", "runtime_credential_missing")
                gateway = LlamaCppGateway(
                    base_url=supervisor.base_url,
                    api_key=api_key,
                    model_id=manifest.model_id,
                    timeout_seconds=settings.request_timeout_seconds,
                )
                health = await gateway.health()
                if not health.ready:
                    return UnavailableGateway(
                        "failed", health.detail_code or "runtime_authentication_failed"
                    )
                active_gateway = gateway
                active_supervisor = supervisor
                self._supervisor = active_supervisor
                self._gateway = active_gateway
                supervisor = None
                gateway = None
                return active_gateway
            except asyncio.CancelledError:
                raise
            except Exception:
                return UnavailableGateway("failed", "coding_model_runtime_start_failed")
            finally:
                if gateway is not None:
                    close = getattr(gateway, "close", None)
                    if close is not None:
                        with contextlib.suppress(Exception):
                            await close()
                if supervisor is not None:
                    with contextlib.suppress(Exception):
                        await supervisor.stop()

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
