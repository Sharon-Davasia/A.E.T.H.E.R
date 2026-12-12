"""Voice-configuration response boundary: canonical wire form of the
follow-up duration (PR #40 correction, desktop/session-scope regression).

The production Python canonical serializer and the production TypeScript
canonical parser must agree BYTE-FOR-BYTE on the framed payload.  A Python
float such as 6.0 serialises as ``6.0`` while JavaScript's single numeric
type reserialises the parsed number as ``6``; the production client then
rejects the frame as non-canonical and the fail-closed session dies (the
native "Backend channel failed closed" failure).  The correction emits a
JSON integer for a whole-number follow-up duration at the response boundary
and preserves supported fractional durations.  Internal duration semantics
(float) and the existing range validation are unchanged.

No model weights, no inference, no audio hardware, no owner storage: the
service runs with disabled microphone/wake and synthetic test adapters, and
these tests assert only the wire representation of config responses.
"""

from __future__ import annotations

import json

import pytest

from aether.channel.protocol import canonical as canonical_bytes
from aether.channel.voice_bridge import VoiceBridge, VoiceBridgeRefused
from aether.voice.audio.microphone import DisabledMicrophone
from aether.voice.audio.playback import PlaybackEngine, RecordingOutput
from aether.voice.audio.stt import SyntheticSTT
from aether.voice.audio.tts import SyntheticTTS
from aether.voice.audio.wake_word import DisabledWakeWord
from aether.voice.contracts import VoiceConfig
from aether.voice.permissions import MicrophonePermissionController
from aether.voice.routing import VoiceActionGateway, VoiceActionPorts
from aether.voice.service import VoiceService


def _bridge() -> tuple[VoiceBridge, VoiceService]:
    service = VoiceService(
        VoiceConfig(),
        microphone=DisabledMicrophone(),
        wake_word=DisabledWakeWord(),
        stt=SyntheticSTT(),
        tts=SyntheticTTS(),
        playback=PlaybackEngine(output=RecordingOutput()),
        permissions=MicrophonePermissionController(),
        gateway=VoiceActionGateway(VoiceActionPorts()),
        acquire_frames=False,
    )
    return VoiceBridge(service=service), service


def _js_reserialize(value: object) -> object:
    """``JSON.parse`` -> ``JSON.stringify`` number semantics: JavaScript has
    one numeric type, so a whole float (6.0) reserialises as an int (6).
    Everything else round-trips unchanged for the scalar payloads under
    test."""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, dict):
        return {key: _js_reserialize(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_js_reserialize(item) for item in value]
    return value


def _wire(response: dict[str, object]) -> str:
    return canonical_bytes(response).decode("utf-8")


def _js_canonical(response: dict[str, object]) -> str:
    parsed = json.loads(_wire(response))
    return canonical_bytes(_js_reserialize(parsed)).decode("utf-8")


def test_default_follow_up_duration_is_a_json_integer_on_the_wire() -> None:
    bridge, service = _bridge()
    response = bridge.config_get({})
    duration = response["config"]["followUpWindowSeconds"]  # type: ignore[index]
    assert type(duration) is int and duration == 6
    wire = _wire(response)
    assert '"followUpWindowSeconds":6' in wire
    assert "6.0" not in wire
    # Internal semantics unchanged: the stored duration stays a Python float.
    assert service.config.follow_up_window_seconds == 6.0
    assert isinstance(service.config.follow_up_window_seconds, float)


def test_whole_duration_set_ack_and_readback_are_json_integers() -> None:
    bridge, service = _bridge()
    ack = bridge.config_set({"followUpWindowSeconds": 5})
    applied = ack["applied"]["followUpWindowSeconds"]  # type: ignore[index]
    assert type(applied) is int and applied == 5
    assert '"followUpWindowSeconds":5' in _wire(ack)
    readback = bridge.config_get({})
    assert type(readback["config"]["followUpWindowSeconds"]) is int  # type: ignore[index]
    assert readback["config"]["followUpWindowSeconds"] == 5  # type: ignore[index]
    # Internal duration semantics preserved (float, exact bounds apply).
    assert service.config.follow_up_window_seconds == 5.0
    assert isinstance(service.config.follow_up_window_seconds, float)


def test_fractional_duration_is_preserved_on_the_wire() -> None:
    bridge, service = _bridge()
    ack = bridge.config_set({"followUpWindowSeconds": 0.5})
    applied = ack["applied"]["followUpWindowSeconds"]  # type: ignore[index]
    assert isinstance(applied, float) and applied == 0.5
    assert '"followUpWindowSeconds":0.5' in _wire(ack)
    readback = bridge.config_get({})
    assert readback["config"]["followUpWindowSeconds"] == 0.5  # type: ignore[index]
    assert service.config.follow_up_window_seconds == 0.5


@pytest.mark.parametrize("value", [0.4, 60.5, "six"])
def test_existing_range_and_type_validation_is_unchanged(value: object) -> None:
    bridge, _service = _bridge()
    with pytest.raises(VoiceBridgeRefused) as raised:
        bridge.config_set({"followUpWindowSeconds": value})
    assert raised.value.reason == "invalid_follow_up_window"


def test_null_follow_up_window_remains_a_preserved_no_op() -> None:
    # Established semantics: an explicit JSON null reads as "not provided"
    # (keys are optional), so it neither validates nor changes the duration.
    bridge, service = _bridge()
    ack = bridge.config_set({"followUpWindowSeconds": None})
    assert "followUpWindowSeconds" not in ack["applied"]  # type: ignore[operator]
    assert service.config.follow_up_window_seconds == 6.0


@pytest.mark.parametrize(
    ("setter", "expected_wire"),
    [(None, 6), (5, 5), (0.5, 0.5), (59.25, 59.25)],
)
def test_production_typescript_canonical_round_trip_accepts_config_responses(
    setter: float | None, expected_wire: float | int
) -> None:
    """The exact property the production TS parser enforces (canonical(parsed)
    must equal the source): the framed config responses survive the
    JavaScript number round-trip byte-for-byte."""
    bridge, _service = _bridge()
    if setter is not None:
        response = bridge.config_set({"followUpWindowSeconds": setter})
        assert _js_canonical(response) == _wire(response)
    response = bridge.config_get({})
    assert response["config"]["followUpWindowSeconds"] == expected_wire  # type: ignore[index]
    assert _js_canonical(response) == _wire(response)
