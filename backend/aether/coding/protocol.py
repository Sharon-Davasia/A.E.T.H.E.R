"""Stdlib-only wire protocol for the private VS Code companion extension.

This module deliberately mirrors the discipline of
:mod:`aether.channel.protocol` (canonical JSON, HMAC-SHA256 signed envelopes,
per-direction sequence and nonce replay guards, a hard frame bound and strict
timestamp skew) while using a bidirectional JSON-RPC-like shape suited to a
WebSocket transport. Either peer may issue requests; each direction has its own
sequence and nonce replay guard.

The protocol carries *evidence and approved-effect instructions only*. It has
no authorization semantics: a perfectly authenticated extension still cannot
approve its own actions, and a message that is not bound to an exact persisted
plan revision is refused by the coding bridge before any mutation is attempted.

Threat boundary (see ``docs/security/TRUST_BOUNDARIES.md``): authentication
proves that the peer holds the per-session credential. It does not protect
against a malicious process running under the same Windows security identity,
and it is not a sandbox.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
from dataclasses import dataclass

PROTOCOL_VERSION = 1
SUPPORTED_VERSIONS: frozenset[int] = frozenset({1})
MAX_FRAME = 64 * 1024
MAX_SKEW_MS = 30_000
MAX_METHOD_LEN = 64
MAX_ERROR_LEN = 256
SERVER_TO_CLIENT = "s2c"
CLIENT_TO_SERVER = "c2s"
DIRECTIONS = frozenset({SERVER_TO_CLIENT, CLIENT_TO_SERVER})
REQUEST_ID = re.compile(
    r"^[a-f0-9]{8}-[a-f0-9]{4}-[1-8][a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$"
)
METHOD = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")
NONCE = re.compile(r"^[0-9a-f]{32}$")
INSTANCE_ID = re.compile(r"^[0-9a-f]{32}$")

_REQUEST_FIELDS = frozenset(
    {"kind", "v", "direction", "session", "seq", "nonce", "ts", "id", "method", "params", "mac"}
)
_PAIR_FIELDS = frozenset(
    {"kind", "v", "direction", "seq", "nonce", "ts", "id", "method", "params", "mac"}
)
_RESPONSE_FIELDS = frozenset(
    {
        "kind",
        "v",
        "direction",
        "session",
        "seq",
        "nonce",
        "ts",
        "id",
        "ok",
        "result",
        "error",
        "mac",
    }
)
_PAIR_RESPONSE_FIELDS = frozenset(
    {"kind", "v", "direction", "seq", "nonce", "ts", "id", "ok", "result", "error", "mac"}
)


class ProtocolError(ValueError):
    """A frame violated the wire protocol. ``reason_code`` is authoritative."""

    def __init__(self, reason_code: str, message: str) -> None:
        self.reason_code = reason_code
        super().__init__(f"{reason_code}: {message}")


def canonical(value: object) -> bytes:
    """Canonical JSON bytes: sorted keys, no whitespace, UTF-8."""

    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode(
        "utf-8"
    )


def sign(unsigned: dict[str, object], key: bytes) -> dict[str, object]:
    mac = hmac.new(key, canonical(unsigned), hashlib.sha256).hexdigest()
    return {**unsigned, "mac": mac}


def _check_common(
    raw: object, *, expected_fields: frozenset[str], expected_kind: str
) -> dict[str, object]:
    if not isinstance(raw, dict):
        raise ProtocolError("frame_not_object", "envelope must be a JSON object")
    if set(raw) != set(expected_fields):
        raise ProtocolError("unexpected_envelope_fields", "envelope field set is invalid")
    if raw.get("kind") != expected_kind:
        raise ProtocolError("unexpected_envelope_kind", "envelope kind is invalid")
    version = raw.get("v")
    if type(version) is not int or version not in SUPPORTED_VERSIONS:
        raise ProtocolError("unsupported_protocol_version", "protocol version is not supported")
    direction = raw.get("direction")
    if direction not in DIRECTIONS:
        raise ProtocolError("malformed_direction", "direction is invalid")
    seq = raw.get("seq")
    if type(seq) is not int or seq < 0:
        raise ProtocolError("malformed_sequence", "sequence must be a non-negative integer")
    nonce = raw.get("nonce")
    if not isinstance(nonce, str) or NONCE.fullmatch(nonce) is None:
        raise ProtocolError("malformed_nonce", "nonce must be 32 lowercase hex characters")
    ts = raw.get("ts")
    if type(ts) is not int or abs(int(time.time() * 1000) - ts) > MAX_SKEW_MS:
        raise ProtocolError("stale_timestamp", "timestamp is outside the skew window")
    message_id = raw.get("id")
    if not isinstance(message_id, str) or REQUEST_ID.fullmatch(message_id) is None:
        raise ProtocolError("malformed_request_id", "request id is not a valid UUID")
    method = raw.get("method")
    if not isinstance(method, str) or METHOD.fullmatch(method) is None:
        raise ProtocolError("malformed_method", "method is malformed")
    if len(method) > MAX_METHOD_LEN:
        raise ProtocolError("malformed_method", "method is too long")
    params = raw.get("params")
    if not isinstance(params, dict):
        raise ProtocolError("malformed_params", "params must be a JSON object")
    mac = raw.get("mac")
    if not isinstance(mac, str) or not re.fullmatch(r"[0-9a-f]{64}", mac):
        raise ProtocolError("malformed_mac", "mac must be 64 lowercase hex characters")
    return raw


def _verify_mac(raw: dict[str, object], *, key: bytes, reason: str) -> None:
    unsigned = {name: value for name, value in raw.items() if name != "mac"}
    expected = hmac.new(key, canonical(unsigned), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(str(raw["mac"]), expected):
        raise ProtocolError("bad_mac", reason)


def validate_request(
    raw: bytes,
    *,
    session: str,
    key: bytes,
    direction: str,
    seq: int,
    seen_nonces: set[str],
) -> dict[str, object]:
    """Validate one authenticated inbound request frame.

    Raises :class:`ProtocolError` on any anomaly. On success the nonce is
    recorded, so a replayed frame is refused by the sequence/nonce guard.
    """

    if len(raw) > MAX_FRAME:
        raise ProtocolError("frame_too_large", "frame exceeds the protocol bound")
    try:
        text = raw.decode("utf-8")
        parsed = json.loads(text)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProtocolError("invalid_json", "frame is not valid UTF-8 JSON") from exc
    if isinstance(parsed, dict) and canonical(parsed).decode("utf-8") != text:
        raise ProtocolError("non_canonical_json", "envelope JSON is not canonical")
    envelope = _check_common(raw=parsed, expected_fields=_REQUEST_FIELDS, expected_kind="request")
    if envelope["direction"] != direction:
        raise ProtocolError("wrong_direction", "envelope direction is invalid")
    if envelope["session"] != session:
        raise ProtocolError("wrong_session", "envelope names a different session")
    if envelope["seq"] != seq:
        raise ProtocolError(
            "replayed_or_out_of_order_sequence", "sequence is not the expected value"
        )
    nonce = str(envelope["nonce"])
    if nonce in seen_nonces:
        raise ProtocolError("replayed_nonce", "nonce was already used")
    _verify_mac(envelope, key=key, reason="request failed authentication")
    seen_nonces.add(nonce)
    if len(seen_nonces) > 4096:
        raise ProtocolError("session_nonce_capacity_exceeded", "too many nonces in this session")
    return envelope


def validate_pairing_request(
    raw: bytes,
    *,
    code: str,
    seq: int,
    seen_nonces: set[str],
) -> dict[str, object]:
    """Validate the unauthenticated ``pair.start`` bootstrap frame.

    The pairing code is the HMAC key, so it is never transmitted. The frame is
    still sequence/nonce/timestamp guarded and the code must be the pending,
    unexpired, single-use pairing code held by the server.
    """

    if len(raw) > MAX_FRAME:
        raise ProtocolError("frame_too_large", "frame exceeds the protocol bound")
    try:
        text = raw.decode("utf-8")
        parsed = json.loads(text)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProtocolError("invalid_json", "frame is not valid UTF-8 JSON") from exc
    if isinstance(parsed, dict) and canonical(parsed).decode("utf-8") != text:
        raise ProtocolError("non_canonical_json", "envelope JSON is not canonical")
    envelope = _check_common(raw=parsed, expected_fields=_PAIR_FIELDS, expected_kind="request")
    if envelope["direction"] != CLIENT_TO_SERVER:
        raise ProtocolError("wrong_direction", "pairing must be client-to-server")
    if envelope["method"] != "pair.start":
        raise ProtocolError("unexpected_pairing_method", "only pair.start may be unauthenticated")
    if envelope["seq"] != seq:
        raise ProtocolError(
            "replayed_or_out_of_order_sequence", "sequence is not the expected value"
        )
    nonce = str(envelope["nonce"])
    if nonce in seen_nonces:
        raise ProtocolError("replayed_nonce", "nonce was already used")
    _verify_mac(envelope, key=code.encode("utf-8"), reason="pairing code was rejected")
    seen_nonces.add(nonce)
    params = envelope["params"]
    if not isinstance(params, dict):
        raise ProtocolError("malformed_params", "params must be an object")
    instance = params.get("instanceId")
    if not isinstance(instance, str) or INSTANCE_ID.fullmatch(instance) is None:
        raise ProtocolError("malformed_instance_id", "instanceId must be 32 hex characters")
    return envelope


def build_request(
    *,
    session: str,
    key: bytes,
    direction: str,
    seq: int,
    nonce: str,
    message_id: str,
    method: str,
    params: dict[str, object],
) -> bytes:
    unsigned: dict[str, object] = {
        "kind": "request",
        "v": PROTOCOL_VERSION,
        "direction": direction,
        "session": session,
        "seq": seq,
        "nonce": nonce,
        "ts": int(time.time() * 1000),
        "id": message_id,
        "method": method,
        "params": params,
    }
    return canonical(sign(unsigned, key))


def build_pairing_request(
    *,
    code: str,
    seq: int,
    nonce: str,
    message_id: str,
    instance_id: str,
    params: dict[str, object] | None = None,
) -> bytes:
    unsigned: dict[str, object] = {
        "kind": "request",
        "v": PROTOCOL_VERSION,
        "direction": CLIENT_TO_SERVER,
        "seq": seq,
        "nonce": nonce,
        "ts": int(time.time() * 1000),
        "id": message_id,
        "method": "pair.start",
        "params": {"instanceId": instance_id, **(params or {})},
    }
    return canonical(sign(unsigned, code.encode("utf-8")))


def build_response(
    *,
    session: str,
    key: bytes,
    direction: str,
    seq: int,
    nonce: str,
    message_id: str,
    result: object,
) -> bytes:
    unsigned: dict[str, object] = {
        "kind": "response",
        "v": PROTOCOL_VERSION,
        "direction": direction,
        "session": session,
        "seq": seq,
        "nonce": nonce,
        "ts": int(time.time() * 1000),
        "id": message_id,
        "ok": True,
        "result": result,
        "error": None,
    }
    return canonical(sign(unsigned, key))


def build_error(
    *,
    session: str,
    key: bytes,
    direction: str,
    seq: int,
    nonce: str,
    message_id: str,
    code: str,
    message: str,
) -> bytes:
    if len(code) > MAX_ERROR_LEN or len(message) > MAX_ERROR_LEN:
        raise ProtocolError("error_metadata_too_large", "error metadata exceeds the bound")
    unsigned: dict[str, object] = {
        "kind": "response",
        "v": PROTOCOL_VERSION,
        "direction": direction,
        "session": session,
        "seq": seq,
        "nonce": nonce,
        "ts": int(time.time() * 1000),
        "id": message_id,
        "ok": False,
        "result": None,
        "error": {"code": code, "message": message},
    }
    return canonical(sign(unsigned, key))


def build_pairing_response(
    *,
    code: str,
    direction: str,
    seq: int,
    nonce: str,
    message_id: str,
    result: object,
    error: tuple[str, str] | None = None,
) -> bytes:
    """Pairing responses are signed with the pairing code (the bootstrap key)."""

    unsigned: dict[str, object] = {
        "kind": "response",
        "v": PROTOCOL_VERSION,
        "direction": direction,
        "seq": seq,
        "nonce": nonce,
        "ts": int(time.time() * 1000),
        "id": message_id,
        "ok": error is None,
        "result": result,
        "error": None if error is None else {"code": error[0], "message": error[1]},
    }
    if error is not None and (len(error[0]) > MAX_ERROR_LEN or len(error[1]) > MAX_ERROR_LEN):
        raise ProtocolError("error_metadata_too_large", "error metadata exceeds the bound")
    return canonical(sign(unsigned, code.encode("utf-8")))


@dataclass(frozen=True, slots=True)
class DecodedResponse:
    """One validated response envelope."""

    message_id: str
    ok: bool
    result: object | None
    error_code: str | None
    error_message: str | None


def validate_response(
    raw: bytes,
    *,
    key: bytes,
    direction: str,
    expected_id: str,
    expected_seq: int = 0,
    expected_session: str | None = None,
) -> DecodedResponse:
    """Validate one server response on the extension side."""

    if len(raw) > MAX_FRAME:
        raise ProtocolError("frame_too_large", "frame exceeds the protocol bound")
    try:
        text = raw.decode("utf-8")
        parsed = json.loads(text)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProtocolError("invalid_json", "response is not valid UTF-8 JSON") from exc
    if not isinstance(parsed, dict):
        raise ProtocolError("frame_not_object", "response must be a JSON object")
    if set(parsed) != set(_RESPONSE_FIELDS):
        raise ProtocolError("unexpected_envelope_fields", "response field set is invalid")
    if parsed.get("kind") != "response":
        raise ProtocolError("unexpected_envelope_kind", "a response envelope is required")
    if canonical(parsed).decode("utf-8") != text:
        raise ProtocolError("non_canonical_json", "response JSON is not canonical")
    version = parsed["v"]
    if type(version) is not int or version not in SUPPORTED_VERSIONS:
        raise ProtocolError("unsupported_protocol_version", "protocol version is not supported")
    _validate_response_common(
        parsed,
        direction=direction,
        expected_id=expected_id,
        key=key,
        expected_seq=expected_seq,
    )
    if expected_session is not None and parsed.get("session") != expected_session:
        raise ProtocolError("wrong_session", "response names a different session")
    return _decode_response(parsed, expected_id)


def validate_pairing_response(
    raw: bytes, *, code: str, expected_id: str, expected_direction: str = SERVER_TO_CLIENT
) -> DecodedResponse:
    """Validate a ``pair.start`` response (signed with the pairing code)."""

    if len(raw) > MAX_FRAME:
        raise ProtocolError("frame_too_large", "frame exceeds the protocol bound")
    try:
        text = raw.decode("utf-8")
        parsed = json.loads(text)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProtocolError("invalid_json", "pairing response is not valid UTF-8 JSON") from exc
    if not isinstance(parsed, dict):
        raise ProtocolError("frame_not_object", "pairing response must be a JSON object")
    if set(parsed) != set(_PAIR_RESPONSE_FIELDS):
        raise ProtocolError("unexpected_envelope_fields", "pairing response field set is invalid")
    if parsed.get("kind") != "response":
        raise ProtocolError("unexpected_envelope_kind", "a response envelope is required")
    if canonical(parsed).decode("utf-8") != text:
        raise ProtocolError("non_canonical_json", "pairing response JSON is not canonical")
    _validate_response_common(
        parsed,
        direction=expected_direction,
        expected_id=expected_id,
        key=code.encode("utf-8"),
        expected_seq=0,
    )
    return _decode_response(parsed, expected_id)


def _validate_response_common(
    parsed: dict[str, object],
    *,
    direction: str,
    expected_id: str,
    key: bytes,
    expected_seq: int,
) -> None:
    if parsed.get("direction") != direction:
        raise ProtocolError("wrong_direction", "response direction is invalid")
    if parsed.get("id") != expected_id:
        raise ProtocolError("response_id_mismatch", "response does not answer this request")
    seq = parsed.get("seq")
    if type(seq) is not int or seq != expected_seq:
        raise ProtocolError("replayed_or_out_of_order_sequence", "response sequence is invalid")
    nonce = parsed.get("nonce")
    if not isinstance(nonce, str) or NONCE.fullmatch(nonce) is None:
        raise ProtocolError("malformed_nonce", "nonce must be 32 lowercase hex characters")
    ts = parsed.get("ts")
    if type(ts) is not int or abs(int(time.time() * 1000) - ts) > MAX_SKEW_MS:
        raise ProtocolError("stale_timestamp", "timestamp is outside the skew window")
    mac = parsed.get("mac")
    if not isinstance(mac, str) or not re.fullmatch(r"[0-9a-f]{64}", mac):
        raise ProtocolError("malformed_mac", "mac must be 64 lowercase hex characters")
    _verify_mac(parsed, key=key, reason="response failed authentication")


def _decode_response(parsed: dict[str, object], expected_id: str) -> DecodedResponse:
    ok = parsed["ok"]
    if type(ok) is not bool:
        raise ProtocolError("malformed_ok", "ok must be a boolean")
    error = parsed["error"]
    if ok:
        if error is not None:
            raise ProtocolError("malformed_error", "a successful response cannot carry an error")
        return DecodedResponse(expected_id, True, parsed["result"], None, None)
    if not isinstance(error, dict) or set(error) != {"code", "message"}:
        raise ProtocolError("malformed_error", "an error response must carry code and message")
    return DecodedResponse(expected_id, False, None, str(error["code"]), str(error["message"]))


__all__ = [
    "CLIENT_TO_SERVER",
    "DIRECTIONS",
    "MAX_FRAME",
    "MAX_METHOD_LEN",
    "MAX_SKEW_MS",
    "PROTOCOL_VERSION",
    "SERVER_TO_CLIENT",
    "SUPPORTED_VERSIONS",
    "DecodedResponse",
    "ProtocolError",
    "build_error",
    "build_pairing_request",
    "build_pairing_response",
    "build_request",
    "build_response",
    "canonical",
    "sign",
    "validate_pairing_request",
    "validate_pairing_response",
    "validate_request",
    "validate_response",
]
