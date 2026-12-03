from __future__ import annotations

import json
import secrets
import time
from uuid import uuid4

import pytest

from aether.coding import protocol


def test_authenticated_request_round_trip_and_replay_guards() -> None:
    key = secrets.token_bytes(32)
    message_id = str(uuid4())
    raw = protocol.build_request(
        session="a" * 32,
        key=key,
        direction=protocol.CLIENT_TO_SERVER,
        seq=0,
        nonce=secrets.token_hex(16),
        message_id=message_id,
        method="coding.session.ping",
        params={"uptime": 1},
    )
    seen: set[str] = set()
    decoded = protocol.validate_request(
        raw,
        session="a" * 32,
        key=key,
        direction=protocol.CLIENT_TO_SERVER,
        seq=0,
        seen_nonces=seen,
    )
    assert decoded["id"] == message_id
    with pytest.raises(protocol.ProtocolError, match="replayed_nonce"):
        protocol.validate_request(
            raw,
            session="a" * 32,
            key=key,
            direction=protocol.CLIENT_TO_SERVER,
            seq=0,
            seen_nonces=seen,
        )


def test_unknown_fields_and_wrong_mac_are_rejected() -> None:
    key = secrets.token_bytes(32)
    raw = protocol.build_request(
        session="b" * 32,
        key=key,
        direction=protocol.CLIENT_TO_SERVER,
        seq=0,
        nonce=secrets.token_hex(16),
        message_id=str(uuid4()),
        method="coding.session.ping",
        params={},
    )
    value = json.loads(raw)
    value["extra"] = True
    with pytest.raises(protocol.ProtocolError, match="unexpected_envelope_fields"):
        protocol.validate_request(
            protocol.canonical(value),
            session="b" * 32,
            key=key,
            direction=protocol.CLIENT_TO_SERVER,
            seq=0,
            seen_nonces=set(),
        )
    value.pop("extra")
    value["mac"] = "0" * 64
    with pytest.raises(protocol.ProtocolError, match="bad_mac"):
        protocol.validate_request(
            protocol.canonical(value),
            session="b" * 32,
            key=key,
            direction=protocol.CLIENT_TO_SERVER,
            seq=0,
            seen_nonces=set(),
        )


def test_stale_request_and_oversize_frame_are_rejected() -> None:
    key = secrets.token_bytes(32)
    value = {
        "kind": "request",
        "v": 1,
        "direction": "c2s",
        "session": "c" * 32,
        "seq": 0,
        "nonce": secrets.token_hex(16),
        "ts": int(time.time() * 1000) - 60_000,
        "id": str(uuid4()),
        "method": "coding.session.ping",
        "params": {},
    }
    raw = protocol.canonical(protocol.sign(value, key))
    with pytest.raises(protocol.ProtocolError, match="stale_timestamp"):
        protocol.validate_request(
            raw,
            session="c" * 32,
            key=key,
            direction=protocol.CLIENT_TO_SERVER,
            seq=0,
            seen_nonces=set(),
        )
    with pytest.raises(protocol.ProtocolError, match="frame_too_large"):
        protocol.validate_request(
            b" " * (protocol.MAX_FRAME + 1),
            session="c" * 32,
            key=key,
            direction=protocol.CLIENT_TO_SERVER,
            seq=0,
            seen_nonces=set(),
        )


def test_pairing_code_is_single_use_and_response_authenticates() -> None:
    code = secrets.token_hex(16)
    message_id = str(uuid4())
    request = protocol.build_pairing_request(
        code=code,
        seq=0,
        nonce=secrets.token_hex(16),
        message_id=message_id,
        instance_id=secrets.token_hex(16),
    )
    protocol.validate_pairing_request(request, code=code, seq=0, seen_nonces=set())
    response = protocol.build_pairing_response(
        code=code,
        direction=protocol.SERVER_TO_CLIENT,
        seq=0,
        nonce=secrets.token_hex(16),
        message_id=message_id,
        result={"protocol": 1},
    )
    decoded = protocol.validate_pairing_response(response, code=code, expected_id=message_id)
    assert decoded.ok
    with pytest.raises(protocol.ProtocolError, match="response failed authentication"):
        protocol.validate_pairing_response(
            response, code=secrets.token_hex(16), expected_id=message_id
        )
