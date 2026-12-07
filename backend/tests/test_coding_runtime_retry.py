from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

import aether.channel.coding_runtime as coding_runtime
from aether.channel.coding_runtime import CodingModelRuntime
from aether.model_gateway.base import GatewayHealth, UnavailableGateway
from aether.model_runtime.config import RuntimeSettings


@pytest.mark.asyncio
async def test_failed_local_model_startup_retries_after_bounded_backoff(monkeypatch, tmp_path) -> None:
    settings = RuntimeSettings(
        model_root=tmp_path / "model",
        manifest_path=tmp_path / "manifest.json",
        llama_server_path=tmp_path / "llama-server",
    )
    monkeypatch.setattr(RuntimeSettings, "from_env", classmethod(lambda cls: settings))
    monkeypatch.setattr(
        coding_runtime,
        "load_manifest",
        lambda _, **kwargs: SimpleNamespace(text_generation=True, model_id="fixture-local"),
    )

    attempts = 0

    class Supervisor:
        def __init__(self, **_kwargs) -> None:
            self.api_key = "fixture-key"
            self.base_url = "http://127.0.0.1:9932"

        async def start(self) -> None:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise RuntimeError("synthetic transient startup failure")

        async def stop(self) -> None:
            return None

    class Gateway:
        def __init__(self, **_kwargs) -> None:
            pass

        async def health(self) -> GatewayHealth:
            return GatewayHealth(True, "fixture-local", "ready")

        async def close(self) -> None:
            return None

    monkeypatch.setattr(coding_runtime, "LlamaCppSupervisor", Supervisor)
    monkeypatch.setattr(coding_runtime, "LlamaCppGateway", Gateway)
    runtime = CodingModelRuntime(manifest_sha256="a" * 64)

    failed = await runtime.gateway()
    assert isinstance(failed, UnavailableGateway)
    assert attempts == 1

    await asyncio.sleep(1.2)
    recovered = await runtime.gateway()
    assert isinstance(recovered, Gateway)
    assert attempts == 2
    await runtime.close()
