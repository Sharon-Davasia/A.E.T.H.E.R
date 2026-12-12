"""P5-N21 (P0-1): physical SoundDevice capture lifecycle regressions.

A faithful SoundDevice-compatible stream double REQUIRES start() before
read() (the real RawInputStream only produces audio after Pa_StartStream).
The production adapter must start the actual input stream before reporting
capture admission, handle construction and startup failures independently,
close partially constructed streams on failure, and never publish capture
admission after failed startup.  The double is test infrastructure for the
optional sounddevice dependency - it is NOT production hardware evidence.
"""

from __future__ import annotations

import re
import sys
import types
from datetime import UTC, datetime
from typing import ClassVar

import pytest

from aether.voice.audio.microphone import (
    MicrophoneError,
    SoundDeviceMicrophone,
)
from aether.voice.contracts import VoiceFailureCode
from aether.voice.permissions import MicrophonePermissionController


class _Clock:
    def __call__(self) -> datetime:
        return datetime.now(UTC)


class StreamDouble:
    """SoundDevice-compatible RawInputStream double: read() REQUIRES a
    started stream, exactly like the real PortAudio binding."""

    instances: ClassVar[list[StreamDouble]] = []

    def __init__(self, **kwargs: object) -> None:
        self.kwargs = kwargs
        self.started = False
        self.closed = False
        self.reads = 0
        self.start_calls = 0
        self.close_calls = 0
        StreamDouble.instances.append(self)

    def start(self) -> None:
        self.start_calls += 1
        if self.started:
            raise RuntimeError("stream already started")
        self.started = True

    def read(self, frames: int):
        if not self.started:
            raise RuntimeError("Pa_ReadStream on a stopped stream: start() first")
        if self.closed:
            raise RuntimeError("stream is closed")
        self.reads += 1
        data = bytearray(b"\x10\x00" * frames)
        return memoryview(bytes(data)), False

    def close(self) -> None:
        self.close_calls += 1
        self.closed = True


class _FailingStartStream(StreamDouble):
    def start(self) -> None:
        self.start_calls += 1
        raise RuntimeError("Pa_StartStream failed: device busy")


def _fake_module(stream_cls=StreamDouble) -> types.ModuleType:
    module = types.ModuleType("sounddevice")
    module.RawInputStream = stream_cls  # type: ignore[attr-defined]
    return module


def _permissions() -> MicrophonePermissionController:
    permissions = MicrophonePermissionController(clock=_Clock())
    permissions.request_consent()
    permissions.grant_consent("session-1", device_id="1")
    return permissions


def _adapter(stream_cls=StreamDouble) -> tuple[SoundDeviceMicrophone, MicrophonePermissionController]:
    permissions = _permissions()
    return SoundDeviceMicrophone(permissions, sample_rate_hz=16_000, frame_ms=30), permissions


def _install(monkeypatch: pytest.MonkeyPatch, stream_cls=StreamDouble) -> None:
    StreamDouble.instances.clear()
    monkeypatch.setitem(sys.modules, "sounddevice", _fake_module(stream_cls))


def test_open_starts_the_actual_stream_before_capture_admission(monkeypatch):
    _install(monkeypatch)
    adapter, _permissions_ctrl = _adapter()
    adapter.open("session-1", 1, device_id="1")
    stream = StreamDouble.instances[-1]
    assert stream.start_calls == 1 and stream.started, "the input stream must be started"
    # Admission is published only through a working stream: reads succeed.
    frame = adapter.read()
    assert frame is not None
    assert stream.reads == 1
    # Explicit selected-device binding is preserved (no default fallback).
    assert stream.kwargs.get("device") == "1"
    assert stream.kwargs.get("samplerate") == 16_000
    assert stream.kwargs.get("channels") == 1
    assert stream.kwargs.get("dtype") == "int16"
    adapter.close()
    assert stream.close_calls == 1


def test_read_without_start_would_fail_the_stream_double():
    """The double itself enforces start-before-read: the previous adapter
    (RawInputStream constructed but never started) could never capture."""
    stream = StreamDouble()
    with pytest.raises(RuntimeError, match=re.escape("start()")):
        stream.read(480)
    stream.start()
    data, _overflow = stream.read(480)
    assert len(bytes(data)) == 960


def test_construction_failure_is_unavailable_and_leaks_nothing(monkeypatch):
    _install(monkeypatch)

    class _NoStreamModule(types.ModuleType):
        def __getattr__(self, name: str):
            if name == "RawInputStream":

                def _factory(**_kwargs: object) -> object:
                    raise OSError("no such device")

                return _factory
            raise AttributeError(name)

    monkeypatch.setitem(sys.modules, "sounddevice", _NoStreamModule("sounddevice"))
    adapter, _permissions = _adapter()
    with pytest.raises(MicrophoneError) as excinfo:
        adapter.open("session-1", 1, device_id="1")
    failure = excinfo.value.failure
    assert failure.code is VoiceFailureCode.DEVICE_UNAVAILABLE
    assert failure.component == "voice.microphone.sounddevice"
    # No partially constructed stream exists; the adapter is not open.
    assert StreamDouble.instances == []
    with pytest.raises(MicrophoneError):
        adapter.read()
    adapter.close()  # clean no-op; no false closure evidence


def test_startup_failure_closes_the_partial_stream_and_never_admits(monkeypatch):
    _install(monkeypatch, _FailingStartStream)
    adapter, _permissions_ctrl = _adapter()
    with pytest.raises(MicrophoneError) as excinfo:
        adapter.open("session-1", 1, device_id="1")
    failure = excinfo.value.failure
    assert failure.code is VoiceFailureCode.DEVICE_UNAVAILABLE
    assert "could not be started" in failure.message
    stream = StreamDouble.instances[-1]
    assert stream.start_calls == 1
    assert stream.close_calls == 1, "partially constructed stream must be closed"
    assert stream.closed
    # Never publish successful capture admission after failed startup:
    # the adapter is not open and refuses reads.
    with pytest.raises(MicrophoneError) as read_exc:
        adapter.read()
    assert read_exc.value.failure.code is VoiceFailureCode.INVALID_STATE_TRANSITION
    # close() after failed startup is a clean no-op (no double-close, no
    # false closure evidence).
    adapter.close()
    assert stream.close_calls == 1


def test_read_failure_after_start_reports_device_lost(monkeypatch):
    _install(monkeypatch)

    class _LostStream(StreamDouble):
        def read(self, frames: int):
            raise OSError("device disconnected")

    monkeypatch.setitem(sys.modules, "sounddevice", _fake_module(_LostStream))
    adapter, _permissions_ctrl = _adapter()
    adapter.open("session-1", 1, device_id="1")
    with pytest.raises(MicrophoneError) as excinfo:
        adapter.read()
    assert excinfo.value.failure.code is VoiceFailureCode.DEVICE_LOST
    adapter.close()


def test_health_reports_dependency_absence_honestly(monkeypatch):
    monkeypatch.delitem(sys.modules, "sounddevice", raising=False)
    monkeypatch.setattr(
        SoundDeviceMicrophone,
        "_module",
        staticmethod(lambda: None),
    )
    adapter, _permissions_ctrl = _adapter()
    health = adapter.health()
    assert health.state.value == "UNAVAILABLE"
    assert health.reason == VoiceFailureCode.RUNTIME_UNAVAILABLE
