"""P5-N23 (P0-2): physical stream settlement following a capture failure.

The capture read failure must settle the interval with DEVICE_LOST AND
initiate owned PHYSICAL stream closure; the explicit release's finalized-
record adoption must not bypass outstanding teardown; verified closure is
never falsely reported when close fails; fresh capture stays refused until
worker and device ownership are settled; fresh consent + recovery work.

Faithful SoundDevice-compatible stream doubles assert ACTUAL close
invocation and stream ownership immediately after the read failure and the
release - BEFORE harness shutdown or a second capture.  Test doubles are
TEST INFRASTRUCTURE, distinct from production hardware; no Windows
hardware acceptance is claimed from this synthetic execution.
"""

from __future__ import annotations

import sys
import types

import pytest
from test_phase5_capture_to_conversation import (
    BLOCK,
    Harness,
    eventually,
    model_ops,
)

from aether.voice.audio.microphone import MicrophoneError

TERMINAL_STATES = {"completed", "failed", "cancelled", "unavailable"}


class CloseControlledScript:
    """Shared capture script with close() call counting and failure budget."""

    def __init__(self, blocks: list[bytes] | None = None, *, fail_read: bool = False) -> None:
        self.blocks = list(blocks or [])
        self.fail_read = fail_read
        self.delivered = 0
        self.close_calls = 0
        self.close_failures = 0


class CloseControlledStream:
    """SoundDevice RawInputStream double: read requires start(); close()
    counts invocations and can fail (bounded budget)."""

    def __init__(self, shared: CloseControlledScript) -> None:
        self.shared = shared
        self.started = False
        self.closed = False

    def start(self) -> None:
        if self.closed:
            raise RuntimeError("stream is closed")
        self.started = True

    def read(self, frames: int):
        if not self.started or self.closed:
            raise RuntimeError("stream is not running")
        if self.shared.fail_read:
            raise OSError("physical read failure")
        size = frames * 2
        if not self.shared.blocks:
            return None
        block = self.shared.blocks.pop(0)
        self.shared.delivered += 1
        return memoryview(block[:size].ljust(size, b"\x00")), False

    def close(self) -> None:
        self.shared.close_calls += 1
        if self.shared.close_failures > 0:
            self.shared.close_failures -= 1
            raise OSError("close failure")
        self.closed = True


def install_close_controlled(monkeypatch: pytest.MonkeyPatch, shared: CloseControlledScript) -> None:
    module = types.ModuleType("sounddevice")
    module.RawInputStream = lambda **_kwargs: CloseControlledStream(shared)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "sounddevice", module)


def build(monkeypatch: pytest.MonkeyPatch, *, fail_read: bool = True, close_failures: int = 0):
    script = CloseControlledScript(
        [b"\x10\x40" * BLOCK for _ in range(6)] + [b"\x00\x00" * BLOCK for _ in range(2)],
        fail_read=fail_read,
    )
    script.close_failures = close_failures
    # Route the shared P5-N21 harness through the close-controlled double:
    # the harness module's stream factory is replaced for this test only.
    import test_phase5_capture_to_conversation as base

    monkeypatch.setattr(base, "StreamScript", lambda *a, **k: script)
    monkeypatch.setattr(
        base, "install_stream", lambda mp, shared: install_close_controlled(mp, shared)
    )
    harness = Harness(monkeypatch)
    return script, harness


def test_read_failure_initiates_owned_physical_stream_closure(monkeypatch):
    """The read failure settles the interval AND closes the physical stream
    immediately - asserted BEFORE the release and BEFORE shutdown."""
    script, harness = build(monkeypatch, fail_read=True)
    try:
        assert harness.press(1)["status"] == "ready"
        assert eventually(lambda: harness.service._capture_errors > 0, timeout=5.0)
        # The owned teardown has INITIATED and VERIFIED physical closure.
        assert eventually(lambda: script.close_calls >= 1, timeout=5.0), (
            f"close_calls={script.close_calls}"
        )
        assert harness.service._microphone._stream is None, (
            "verified closure released stream ownership"
        )
    finally:
        harness.shutdown()


def test_release_adopts_failure_record_without_bypassing_teardown(monkeypatch):
    """When the initial close FAILED, the explicit release adopts the
    DEVICE_LOST record AND carries the outstanding teardown (close retry),
    never returning as if the device were settled."""
    script, harness = build(monkeypatch, fail_read=True, close_failures=1)
    try:
        assert harness.press(1)["status"] == "ready"
        assert eventually(lambda: harness.service._capture_errors > 0, timeout=5.0)
        assert eventually(lambda: script.close_calls >= 1, timeout=5.0)
        # First close failed: ownership RETAINED, never falsely reported.
        assert harness.service._microphone._stream is not None
        response = harness.release(1)
        assert response["status"] == "ready", response
        operation_id = response["operationId"]
        entry = eventually(
            lambda: (
                harness.conversation(operation_id)
                if harness.conversation(operation_id).get("state") in TERMINAL_STATES
                else None
            ),
            timeout=8.0,
        )
        assert entry is not None
        assert entry.get("failureCode") == "DEVICE_LOST", entry
        # The release performed the outstanding teardown: close RETRIED.
        assert script.close_calls >= 2, f"close_calls={script.close_calls}"
        assert harness.service._microphone._stream is None
    finally:
        harness.shutdown()


def test_combined_read_and_closure_failure_then_fresh_consent_recovery(monkeypatch):
    """Read failure + repeated closure failure: ownership is retained
    truthfully (never falsely verified), closure retries succeed eventually,
    and after FRESH CONSENT a subsequent capture completes without restart."""
    script, harness = build(monkeypatch, fail_read=True, close_failures=2)
    try:
        assert harness.press(1)["status"] == "ready"
        assert eventually(lambda: harness.service._capture_errors > 0, timeout=5.0)
        response = harness.release(1)
        assert response["status"] == "ready", response
        entry = eventually(
            lambda: (
                harness.conversation(response["operationId"])
                if harness.conversation(response["operationId"]).get("state") in TERMINAL_STATES
                else None
            ),
            timeout=8.0,
        )
        assert entry is not None
        assert entry.get("failureCode") == "DEVICE_LOST", entry
        # Two close attempts (failure initiation + release retry) both failed.
        assert script.close_calls >= 2, f"close_calls={script.close_calls}"
        assert harness.service._microphone._stream is not None, (
            "failed closure retains ownership - never falsely verified"
        )
        # Fresh capture is REFUSED while closure is unresolved.
        with pytest.raises(MicrophoneError):
            harness.service._microphone.open("session-x", 99)
        # Closure retry verifies closure.
        harness.service._microphone.close()
        assert harness.service._microphone._stream is None
        # Fresh consent + device reconnect: the honest post-loss path.
        session_id = harness.service.session.session_id
        harness.permissions.request_consent()
        harness.permissions.grant_consent(session_id)
        harness.permissions.note_device_reconnected("1")
        harness.stream.fail_read = False
        harness.stream.blocks = [b"\x10\x40" * BLOCK for _ in range(6)] + [
            b"\x00\x00" * BLOCK for _ in range(2)
        ]
        harness.stream.delivered = 0
        assert harness.press(2)["status"] == "ready"
        harness.drain(8)
        response = harness.release(2)
        assert response["status"] == "ready", response
        assert eventually(lambda: harness.model.submitted or None, timeout=8.0)
        harness.model.settle(model_ops(harness.model)[-1], "recovered answer")
        entry = eventually(
            lambda: (
                harness.conversation(response["operationId"])
                if harness.conversation(response["operationId"]).get("state") in TERMINAL_STATES
                else None
            ),
            timeout=8.0,
        )
        assert entry is not None
        assert entry["state"] == "completed", entry
    finally:
        harness.shutdown()
