"""Authenticated loopback WebSocket transport for the coding extension.

One backend process hosts this server and shares the trusted composition with
the desktop channel and the extension. The server:

* binds ``127.0.0.1`` only (never ``0.0.0.0``), so it is unreachable from the
  LAN;
* requires a user-invoked, single-use, short-lived pairing code before issuing
  a per-session credential;
* authenticates every frame with HMAC-SHA256, per-direction sequence numbers
  and single-use nonces, and enforces a hard frame bound;
* rejects unknown methods, unsupported protocol versions, oversized payloads
  and non-loopback peers;
* invalidates the session on disconnect, restart, workspace change or expiry;
* exposes server-initiated requests (editor context, apply, preview) to the
  coding bridge.

Authentication is not a sandbox. A malicious process under the same Windows
security identity that obtains the pairing code or session credential can
impersonate the extension; the pairing code is short-lived and user-invoked.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import secrets
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol, cast
from uuid import uuid4

from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed

from aether.coding import protocol

SERVER_PATH = "/aether-coding"
DEFAULT_PORT = 47652
DEFAULT_SESSION_TTL = timedelta(hours=8)
DEFAULT_REQUEST_TIMEOUT = 30.0
DEFAULT_IDLE_TIMEOUT = 600.0
DEFAULT_PAIRING_TTL = timedelta(minutes=5)
_MAX_PAIRING_ATTEMPTS = 5


class TransportError(Exception):
    """The transport refused a connection or request; ``reason_code`` is set."""

    def __init__(self, reason_code: str, message: str) -> None:
        self.reason_code = reason_code
        super().__init__(f"{reason_code}: {message}")


class SessionInvalidated(TransportError):
    """The session no longer exists; the client must re-pair."""


@dataclass(frozen=True, slots=True)
class DocumentState:
    """One open editor document observed by the extension."""

    resource_id: str
    uri: str
    version: int
    dirty: bool
    line_ending: str
    encoding: str
    buffer_sha256: str | None
    disk_sha256: str | None
    observed_at: datetime


@dataclass(slots=True)
class ExtensionSession:
    """One authenticated extension instance."""

    session_id: str
    key: bytes
    instance_id: str
    workspace_id: str
    created_at: datetime
    expires_at: datetime
    documents: dict[str, DocumentState] = field(default_factory=dict)
    connected: bool = True
    invalidated_reason: str | None = None
    loopback_client_port: int | None = None

    def touch(self, now: datetime) -> None:
        if now >= self.expires_at:
            raise SessionInvalidated("session_expired", "the extension session has expired")

    def document(self, resource_id: str) -> DocumentState | None:
        return self.documents.get(resource_id)


@dataclass(slots=True)
class _Pairing:
    code: str
    expires_at: datetime
    used: bool = False
    attempts: int = 0


class CodingRequestHandler(Protocol):
    """The bridge-side handler for extension-originated requests."""

    def handle(
        self, session: ExtensionSession, method: str, params: dict[str, object]
    ) -> dict[str, object] | None: ...


class _Connection:
    """One WebSocket connection: reader loop, dispatch and outbound requests."""

    def __init__(
        self,
        transport: CodingTransport,
        websocket: ServerConnection,
        session: ExtensionSession,
    ) -> None:
        self._transport = transport
        self._websocket = websocket
        self._session = session
        self._c2s_seq = 0
        self._s2c_seq = 0
        self._seen_nonces: set[str] = set()
        self._nonce_order: deque[str] = deque()
        self._pending: dict[str, asyncio.Future[object]] = {}
        self._send_lock = asyncio.Lock()
        self._closed = False

    async def run(self) -> None:
        try:
            while True:
                try:
                    raw = await asyncio.wait_for(
                        self._websocket.recv(), timeout=self._transport._idle_timeout
                    )
                except TimeoutError:
                    raise ProtocolFailure("session_idle_timeout") from None
                if isinstance(raw, str):
                    await self._transport._reject(self, "text_frame_rejected")
                    return
                await self._on_frame(bytes(raw))
        except ConnectionClosed:
            pass
        except ProtocolFailure as failure:
            await self._transport._reject(self, failure.reason_code)
        except Exception:
            pass
        finally:
            await self._transport._drop_connection(self)

    async def _on_frame(self, raw: bytes) -> None:
        self._session.touch(self._transport._clock())
        if len(raw) > protocol.MAX_FRAME:
            raise ProtocolFailure("frame_too_large")
        if len(raw) < 2:
            raise ProtocolFailure("frame_too_small")
        kind = _peek_kind(raw)
        if kind == "response":
            message_id = _peek_id(raw)
            decoded = protocol.validate_response(
                raw,
                key=self._session.key,
                direction=protocol.CLIENT_TO_SERVER,
                expected_id=message_id,
                expected_seq=self._c2s_seq,
                expected_session=self._session.session_id,
            )
            self._c2s_seq += 1
            if decoded.ok:
                self.resolve(message_id, decoded.result)
            else:
                self.fail(
                    message_id,
                    TransportError(
                        decoded.error_code or "extension_error",
                        decoded.error_message or "the extension refused the request",
                    ),
                )
            return
        envelope = protocol.validate_request(
            raw,
            session=self._session.session_id,
            key=self._session.key,
            direction=protocol.CLIENT_TO_SERVER,
            seq=self._c2s_seq,
            seen_nonces=self._seen_nonces,
        )
        self._c2s_seq += 1
        nonce = str(envelope["nonce"])
        self._nonce_order.append(nonce)
        if len(self._nonce_order) > 256:
            self._seen_nonces.discard(self._nonce_order.popleft())
        method = str(envelope["method"])
        if method not in self._transport.allowed_client_methods:
            await self._respond_error(envelope, "unknown_method", "method is not supported")
            return
        params = envelope["params"]
        assert isinstance(params, dict)
        try:
            result = await self._transport._dispatch(self._session, method, params)
        except TransportError as exc:
            await self._respond_error(envelope, exc.reason_code, str(exc)[: protocol.MAX_ERROR_LEN])
            if not self._session.connected:
                await self.close()
            return
        await self._respond_ok(envelope, result)
        if not self._session.connected:
            await self.close()

    async def _respond_ok(self, envelope: dict[str, object], result: object) -> None:
        await self._send_sequenced(
            lambda seq: protocol.build_response(
                session=self._session.session_id,
                key=self._session.key,
                direction=protocol.SERVER_TO_CLIENT,
                seq=seq,
                nonce=secrets.token_hex(16),
                message_id=str(envelope["id"]),
                result=result,
            )
        )

    async def _respond_error(self, envelope: dict[str, object], code: str, message: str) -> None:
        with contextlib.suppress(Exception):
            await self._send_sequenced(
                lambda seq: protocol.build_error(
                    session=self._session.session_id,
                    key=self._session.key,
                    direction=protocol.SERVER_TO_CLIENT,
                    seq=seq,
                    nonce=secrets.token_hex(16),
                    message_id=str(envelope["id"]),
                    code=code,
                    message=message,
                )
            )

    async def _send(self, body: bytes) -> None:
        """Send the initial pairing response before authenticated sequencing starts."""
        if len(body) > protocol.MAX_FRAME:
            raise ProtocolFailure("response_too_large")
        async with self._send_lock:
            await self._websocket.send(body)

    async def _send_sequenced(self, build: Callable[[int], bytes]) -> None:
        async with self._send_lock:
            body = build(self._s2c_seq)
            if len(body) > protocol.MAX_FRAME:
                raise ProtocolFailure("response_too_large")
            await self._websocket.send(body)
            self._s2c_seq += 1

    async def request(self, method: str, params: dict[str, object], *, timeout: float) -> object:
        """Issue a server-to-extension request and await its response."""
        if self._closed:
            raise SessionInvalidated("session_disconnected", "the extension is disconnected")
        if method not in self._transport.allowed_server_methods:
            raise TransportError("unknown_method", "method is not supported")
        if len(self._pending) >= 32:
            raise TransportError(
                "pending_request_capacity", "too many extension requests are outstanding"
            )
        message_id = str(uuid4())
        loop = asyncio.get_running_loop()
        future: asyncio.Future[object] = loop.create_future()
        self._pending[message_id] = future
        try:
            await self._send_sequenced(
                lambda seq: protocol.build_request(
                    session=self._session.session_id,
                    key=self._session.key,
                    direction=protocol.SERVER_TO_CLIENT,
                    seq=seq,
                    nonce=secrets.token_hex(16),
                    message_id=message_id,
                    method=method,
                    params=params,
                )
            )
            return await asyncio.wait_for(future, timeout=timeout)
        finally:
            self._pending.pop(message_id, None)

    def resolve(self, message_id: str, result: object) -> None:
        future = self._pending.get(message_id)
        if future is not None and not future.done():
            future.set_result(result)

    def fail(self, message_id: str, exc: BaseException) -> None:
        future = self._pending.get(message_id)
        if future is not None and not future.done():
            future.set_exception(exc)

    async def close(self) -> None:
        self._closed = True
        for future in self._pending.values():
            if not future.done():
                future.set_exception(SessionInvalidated("session_disconnected", "closing"))
        with contextlib.suppress(Exception):
            await self._websocket.close()


def _peek_kind(raw: bytes) -> str:
    import json

    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ProtocolFailure("invalid_json") from None
    if not isinstance(value, dict) or not isinstance(value.get("kind"), str):
        raise ProtocolFailure("malformed_envelope")
    return cast(str, value["kind"])


def _peek_id(raw: bytes) -> str:
    import json

    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ProtocolFailure("invalid_json") from None
    message_id = value.get("id") if isinstance(value, dict) else None
    if not isinstance(message_id, str) or protocol.REQUEST_ID.fullmatch(message_id) is None:
        raise ProtocolFailure("malformed_request_id")
    return message_id


class ProtocolFailure(Exception):
    def __init__(self, reason_code: str) -> None:
        self.reason_code = reason_code
        super().__init__(reason_code)


class CodingTransport:
    """Loopback WebSocket server owning extension sessions."""

    allowed_client_methods: frozenset[str] = frozenset(
        {
            "coding.session.ping",
            "coding.session.disconnect",
            "coding.editor.notify",
            "coding.editor.unavailable",
            "coding.test.result",
        }
    )
    allowed_server_methods: frozenset[str] = frozenset(
        {
            "coding.editor.context",
            "coding.editor.apply",
            "coding.editor.preview",
            "coding.editor.open",
            "coding.editor.readback",
            "coding.test.run",
        }
    )

    def __init__(
        self,
        handler: CodingRequestHandler,
        *,
        host: str = "127.0.0.1",
        port: int = DEFAULT_PORT,
        session_ttl: timedelta = DEFAULT_SESSION_TTL,
        request_timeout: float = DEFAULT_REQUEST_TIMEOUT,
        pairing_ttl: timedelta = DEFAULT_PAIRING_TTL,
        clock: Callable[[], datetime] | None = None,
        allowed_origins: tuple[str, ...] = ("vscode-file://vscode-app", "vscode-webview://"),
    ) -> None:
        if host not in {"127.0.0.1", "::1", "localhost"}:
            raise ValueError("the coding transport must bind loopback only")
        self._handler = handler
        self._host = "127.0.0.1" if host == "localhost" else host
        self._port = port
        self._session_ttl = session_ttl
        self._request_timeout = request_timeout
        self._idle_timeout = min(DEFAULT_IDLE_TIMEOUT, session_ttl.total_seconds())
        self._pairing_ttl = pairing_ttl
        self._clock = clock or (lambda: datetime.now(UTC))
        self._allowed_origins = allowed_origins
        self._server: Any = None
        self._sessions: dict[str, ExtensionSession] = {}
        self._connections: dict[str, _Connection] = {}
        self._pairings: dict[str, _Pairing] = {}
        self._lock = asyncio.Lock()
        self._connection_slots = asyncio.Semaphore(8)
        self._actual_port: int | None = None

    @property
    def port(self) -> int | None:
        return self._actual_port

    async def start(self) -> int:
        if self._server is not None:
            raise TransportError("already_started", "the transport is already running")
        self._server = await serve(
            self._on_connection,
            self._host,
            self._port,
            max_size=protocol.MAX_FRAME,
            max_queue=8,
            ping_interval=20,
            ping_timeout=10,
            close_timeout=5,
            compression=None,
        )
        sockets = getattr(self._server, "sockets", None)
        if sockets:
            self._actual_port = int(sockets[0].getsockname()[1])
        return self._actual_port or 0

    async def stop(self) -> None:
        server = self._server
        self._server = None
        if server is not None:
            server.close()
            await server.wait_closed()
        for connection in list(self._connections.values()):
            await connection.close()
        self._connections.clear()
        for session in self._sessions.values():
            session.connected = False
            session.key = b""
            session.documents.clear()
            self._clear_handler_session(session.session_id)
        self._sessions.clear()
        self._pairings.clear()

    def create_pairing_code(self) -> str:
        """Create a user-invoked, single-use, short-lived pairing code."""

        now = self._clock()
        for key in [
            key for key, item in self._pairings.items() if item.used or now >= item.expires_at
        ]:
            self._pairings.pop(key, None)
        if len(self._pairings) >= 4:
            raise TransportError("pairing_capacity", "too many pairing codes are outstanding")
        code = secrets.token_hex(16)
        self._pairings[code] = _Pairing(code=code, expires_at=self._clock() + self._pairing_ttl)
        return code

    def consume_pairing_code(self, code: str) -> bool:
        pairing = self._pairings.get(code)
        if pairing is None or pairing.used or self._clock() >= pairing.expires_at:
            return False
        pairing.used = True
        return True

    def cancel_pairing_code(self, code: str) -> bool:
        """Revoke one pending code after trusted-dialog cancellation/expiry."""
        pairing = self._pairings.get(code)
        if pairing is None:
            return False
        pairing.used = True
        self._pairings.pop(code, None)
        return True

    def pairing_expires_at(self, code: str) -> datetime | None:
        pairing = self._pairings.get(code)
        if pairing is None or pairing.used:
            return None
        return pairing.expires_at

    def invalidate(self, session_id: str, reason: str) -> None:
        session = self._sessions.pop(session_id, None)
        if session is not None:
            session.connected = False
            session.key = b""
            session.documents.clear()
            session.invalidated_reason = reason
        self._clear_handler_session(session_id)
        connection = self._connections.pop(session_id, None)
        if connection is not None:
            asyncio.get_running_loop().create_task(connection.close())

    def _clear_handler_session(self, session_id: str) -> None:
        clear = getattr(self._handler, "clear_session", None)
        if callable(clear):
            clear(session_id)

    def invalidate_workspace(self, workspace_id: str) -> None:
        for session_id in [
            sid for sid, session in self._sessions.items() if session.workspace_id == workspace_id
        ]:
            self.invalidate(session_id, "workspace_changed")

    def session(self, session_id: str) -> ExtensionSession:
        session = self._sessions.get(session_id)
        if session is None or not session.connected:
            raise SessionInvalidated("session_invalidated", "the session is no longer valid")
        try:
            session.touch(self._clock())
        except SessionInvalidated:
            self.invalidate(session_id, "session_expired")
            raise
        return session

    def sessions(self) -> tuple[ExtensionSession, ...]:
        now = self._clock()
        expired = [sid for sid, session in self._sessions.items() if now >= session.expires_at]
        for sid in expired:
            self.invalidate(sid, "session_expired")
        return tuple(session for session in self._sessions.values() if session.connected)

    async def call(
        self,
        session_id: str,
        method: str,
        params: dict[str, object],
        *,
        timeout: float | None = None,
    ) -> object:
        """Call one extension method on a live connection."""

        if method not in self.allowed_server_methods:
            raise TransportError("unknown_method", "method is not supported")
        self.session(session_id)
        connection = self._connections.get(session_id)
        if connection is None:
            raise SessionInvalidated("session_disconnected", "the extension is disconnected")
        return await connection.request(method, params, timeout=timeout or self._request_timeout)

    # -- internals ------------------------------------------------------
    async def _on_connection(self, websocket: ServerConnection) -> None:
        try:
            await asyncio.wait_for(self._connection_slots.acquire(), timeout=5)
        except TimeoutError:
            await websocket.close(code=1013, reason="connection capacity")
            return
        try:
            await self._handle_connection(websocket)
        finally:
            self._connection_slots.release()

    async def _handle_connection(self, websocket: ServerConnection) -> None:
        peer = getattr(websocket, "remote_address", None)
        if peer is not None and peer[0] not in {"127.0.0.1", "::1"}:
            await websocket.close(code=1008, reason="non-loopback peer")
            return
        request = getattr(websocket, "request", None)
        path = getattr(request, "path", "") if request is not None else ""
        if path != SERVER_PATH:
            await websocket.close(code=1008, reason="unsupported path")
            return
        origin = request.headers.get("Origin") if request is not None else None
        if origin is not None and not self._origin_allowed(origin):
            await websocket.close(code=1008, reason="origin not allowed")
            return
        try:
            raw = await asyncio.wait_for(websocket.recv(), timeout=10)
        except (TimeoutError, ConnectionClosed):
            await websocket.close(code=1008, reason="pairing timeout")
            return
        if isinstance(raw, str):
            await websocket.close(code=1008, reason="binary pairing frame")
            return
        pairing_code = self._extract_pairing_code(raw)
        if pairing_code is None:
            await websocket.close(code=1008, reason="pairing required")
            return
        try:
            envelope = protocol.validate_pairing_request(
                bytes(raw), code=pairing_code, seq=0, seen_nonces=set()
            )
        except protocol.ProtocolError:
            await websocket.close(code=1008, reason="pairing rejected")
            return
        if not self.consume_pairing_code(pairing_code):
            await websocket.close(code=1008, reason="pairing code invalid or expired")
            return
        params = envelope["params"]
        if not isinstance(params, dict):
            await websocket.close(code=1008, reason="pairing rejected")
            return
        instance_id = cast(str, params["instanceId"])
        session_id = secrets.token_hex(16)
        key = secrets.token_bytes(32)
        now = self._clock()
        session = ExtensionSession(
            session_id=session_id,
            key=key,
            instance_id=instance_id,
            workspace_id="",
            created_at=now,
            expires_at=now + self._session_ttl,
            loopback_client_port=peer[1] if peer and peer[0] == "127.0.0.1" else None,
        )
        connection = _Connection(self, websocket, session)
        async with self._lock:
            self._sessions[session_id] = session
            self._connections[session_id] = connection
        await connection._send(
            protocol.build_pairing_response(
                code=pairing_code,
                direction=protocol.SERVER_TO_CLIENT,
                seq=0,
                nonce=secrets.token_hex(16),
                message_id=str(envelope["id"]),
                result={
                    "sessionId": session_id,
                    "sessionKey": key.hex(),
                    "protocol": protocol.PROTOCOL_VERSION,
                    "expiresAt": session.expires_at.isoformat(),
                },
            )
        )
        connection._s2c_seq = 1
        await connection.run()

    def _extract_pairing_code(self, raw: bytes) -> str | None:
        """Recover the pairing code by trying pending codes.

        The code is the HMAC key, so it cannot be read from the frame. Trying
        each pending code is bounded by the small number of outstanding codes
        and never reveals which code matched to an unauthenticated caller
        (the frame is rejected identically either way).
        """

        now = self._clock()
        for code in list(self._pairings):
            pairing = self._pairings[code]
            if pairing.used or now >= pairing.expires_at:
                continue
            try:
                protocol.validate_pairing_request(raw, code=code, seq=0, seen_nonces=set())
                return code
            except protocol.ProtocolError:
                continue
        return None

    def _origin_allowed(self, origin: str) -> bool:
        if origin in self._allowed_origins or origin == "null":
            return True
        # VS Code desktop webviews use an opaque vscode-webview scheme with a
        # per-window authority. No HTTP(S) or arbitrary custom origins pass.
        return origin.startswith("vscode-webview://") and len(origin) <= 256

    async def _dispatch(
        self, session: ExtensionSession, method: str, params: dict[str, object]
    ) -> object:
        try:
            result = self._handler.handle(session, method, params)
            if inspect.isawaitable(result):
                result = await asyncio.wait_for(result, timeout=self._request_timeout)
        except Exception as exc:
            reason = getattr(exc, "reason_code", None) or "handler_failed"
            raise TransportError(str(reason), "the coding handler refused the request") from exc
        return result

    async def _reject(self, connection: _Connection, reason_code: str) -> None:
        with contextlib.suppress(Exception):
            await connection._respond_error(
                {"id": str(uuid4())}, reason_code, "the connection is being closed"
            )
        await connection.close()

    async def _drop_connection(self, connection: _Connection) -> None:
        session = connection._session
        connection._closed = True
        self._connections.pop(session.session_id, None)
        self._sessions.pop(session.session_id, None)
        session.connected = False
        session.key = b""
        session.documents.clear()
        session.invalidated_reason = "disconnected"
        self._clear_handler_session(session.session_id)


__all__ = [
    "DEFAULT_IDLE_TIMEOUT",
    "DEFAULT_PAIRING_TTL",
    "DEFAULT_REQUEST_TIMEOUT",
    "DEFAULT_SESSION_TTL",
    "SERVER_PATH",
    "CodingRequestHandler",
    "CodingTransport",
    "DocumentState",
    "ExtensionSession",
    "SessionInvalidated",
    "TransportError",
]
