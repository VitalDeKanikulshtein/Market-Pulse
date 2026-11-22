import asyncio
import json
from contextlib import suppress
from types import SimpleNamespace

import httpx
import pytest
from websockets.asyncio.server import serve

from app.cassandra.client import CassandraError, MarketClient
from app.cassandra.signalr import RS, SignalRHub


class Auth:
    async def token(self, rejected=None):
        return "test-token"


async def test_real_websocket_handshake_events_and_reconnect():
    calls, received, resets = [], [], []
    completed = asyncio.Event()
    async def handler(socket):
        assert json.loads((await socket.recv()).rstrip(RS)) == {"protocol": "json", "version": 1}
        assert "access_token=test-token" in socket.request.path
        await socket.send('{}' + RS + 'broken' + RS + '{"type":6}' + RS)
        await socket.send(json.dumps({"type": 1, "target": "Tick", "arguments": [[{"p": 27400}]]}) + RS)
        await asyncio.sleep(0.05)
        await socket.close()
    async def callback(target, data):
        received.append((target, data))
        if len(received) == 2:
            completed.set()
        return True
    def transport(request):
        calls.append(request)
        return httpx.Response(200, json={"connectionToken": "connection", "availableTransports": [{"transport": "WebSockets"}]})
    async with serve(handler, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
            market = MarketClient(f"http://127.0.0.1:{port}", Auth(), client)
            hub = SignalRHub(market, "/hubs/tick", "SBER@TQBR", callback, lambda *_: None,
                             lambda: resets.append(True))
            task = asyncio.create_task(hub.run())
            try:
                await asyncio.wait_for(completed.wait(), timeout=5)
            finally:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
    assert len(resets) == 2 and len(calls) == 2
    assert calls[0].url.params["securityId"] == "SBER@TQBR"
    assert calls[0].headers["Authorization"] == "Bearer test-token"


async def test_ping_without_market_data_is_detected_as_stale():
    async def handler(socket):
        await socket.recv()
        await socket.send('{}' + RS)
        for _ in range(3):
            await asyncio.sleep(0.03)
            with suppress(Exception):
                await socket.send('{"type":6}' + RS)
    async def callback(*_):
        return False
    def transport(_):
        return httpx.Response(200, json={"connectionToken": "connection", "availableTransports": [{"transport": "WebSockets"}]})
    async with serve(handler, "127.0.0.1", 0) as server:
        async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
            market = MarketClient(f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}", Auth(), client)
            hub = SignalRHub(market, "/hubs/tick", "X", callback, lambda *_: None, stale_seconds=0.01)
            with pytest.raises(CassandraError, match="не поступают"):
                await hub._connection()

