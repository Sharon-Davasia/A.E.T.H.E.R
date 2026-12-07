from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from websockets.asyncio.client import connect

from aether.coding import protocol
from aether.coding.transport import CodingTransport, TransportError


class Handler:
    def handle(self, session, method, params):
        assert method == "coding.session.ping"
        return {"pong": True, "session": session.session_id}


@pytest.mark.asyncio
async def test_pairing_and_authenticated_loopback_rpc() -> None:
    transport = CodingTransport(Handler(), port=0)
    with pytest.raises(ValueError):
        CodingTransport(Handler(), host="0.0.0.0")
    port = await transport.start()
    code = transport.create_pairing_code()
    message_id = str(uuid4())
    try:
        async with connect(
            f"ws://127.0.0.1:{port}/aether-coding", max_size=protocol.MAX_FRAME
        ) as ws:
            await ws.send(
                protocol.build_pairing_request(
                    code=code,
                    seq=0,
                    nonce=secrets.token_hex(16),
                    message_id=message_id,
                    instance_id=secrets.token_hex(16),
                )
            )
            pairing_response = await ws.recv()
            pairing = protocol.validate_pairing_response(
                bytes(pairing_response), code=code, expected_id=message_id
            )
            assert pairing.ok and isinstance(pairing.result, dict)
            session_id = str(pairing.result["sessionId"])
            key = bytes.fromhex(str(pairing.result["sessionKey"]))
            rpc_id = str(uuid4())
            await ws.send(
                protocol.build_request(
                    session=session_id,
                    key=key,
                    direction=protocol.CLIENT_TO_SERVER,
                    seq=0,
                    nonce=secrets.token_hex(16),
                    message_id=rpc_id,
                    method="coding.session.ping",
                    params={},
                )
            )
            response = protocol.validate_response(
                bytes(await ws.recv()),
                key=key,
                direction=protocol.SERVER_TO_CLIENT,
                expected_id=rpc_id,
                expected_seq=1,
                expected_session=session_id,
            )
            assert response.ok and response.result == {"pong": True, "session": session_id}
    finally:
        await transport.stop()


def test_pairing_code_expires_and_cannot_be_reused() -> None:
    now = datetime.now(UTC)
    current = [now]
    transport = CodingTransport(Handler(), clock=lambda: current[0])
    code = transport.create_pairing_code()
    assert transport.consume_pairing_code(code)
    assert not transport.consume_pairing_code(code)
    code2 = transport.create_pairing_code()
    current[0] += timedelta(minutes=6)
    assert not transport.consume_pairing_code(code2)


def test_only_allowlisted_methods_can_be_called() -> None:
    transport = CodingTransport(Handler())
    with pytest.raises(TransportError, match="unknown_method"):
        import asyncio

        asyncio.run(transport.call("0" * 32, "terminal.exec", {}))
