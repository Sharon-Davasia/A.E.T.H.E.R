"""Cancellable delayed model used only by the canonical acceptance fixture.

The gateway writes bounded marker files so the authenticated integration test
can prove that inference began and that cancellation reached the gateway. It
has no filesystem access except the two explicitly supplied test marker paths,
and it emits no proposal after cancellation.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

from aether.coding.fixture_model import FixedAnswerFixtureGateway


class DelayedFixtureGateway(FixedAnswerFixtureGateway):
    cancellation_is_confirmed = True

    async def generate_structured(self, messages, *, schema, max_tokens):  # type: ignore[no-untyped-def]
        trigger = os.environ.get("AETHER_CODING_FIXTURE_DELAY_NEXT")
        started = os.environ.get("AETHER_CODING_FIXTURE_MODEL_STARTED")
        cancelled = os.environ.get("AETHER_CODING_FIXTURE_MODEL_CANCELLED")
        if trigger and Path(trigger).is_file():
            Path(trigger).unlink(missing_ok=True)
            if started:
                Path(started).write_text("inference-started", encoding="ascii")
            try:
                await asyncio.sleep(120)
            except asyncio.CancelledError:
                if cancelled:
                    Path(cancelled).write_text("gateway-cancel-received", encoding="ascii")
                raise
        return await super().generate_structured(
            messages, schema=schema, max_tokens=max_tokens
        )


__all__ = ["DelayedFixtureGateway"]
