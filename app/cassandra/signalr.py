"""Minimal JSON SignalR v1 receive client; no server method invocations or trading paths.

    Implements Microsoft HubProtocol/TransportProtocols for WebSockets only.
    SSE/LongPolling and stateful reconnect are deliberately not negotiated.
"""
import asyncio
import json
import logging
import time
from contextlib import suppress
from urllib.parse import urlencode

from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

from .client import CassandraError

log = logging.getLogger(__name__)
RS = "\x1e"


class FrameParser:
    def __init__(self):
        self.buffer = ""
        self.malformed = 0

    def feed(self, data: str | bytes) -> list[dict]:
        try:
            self.buffer += data.decode("utf8") if isinstance(data, bytes) else data
        except UnicodeError:
            self.malformed += 1
            return []
        if len(self.buffer) > 2_000_000:
            self.buffer = ""
            raise CassandraError("SignalR: превышен лимит кадра")
        parts = self.buffer.split(RS)
        self.buffer = parts.pop()
        messages = []
        for part in parts:
            if not part.strip():
                continue
            try:
                message = json.loads(part)
                if isinstance(message, dict):
                    messages.append(message)
                else:
                    self.malformed += 1
            except (ValueError, TypeError):
                self.malformed += 1
        return messages


class SignalRHub:
    def __init__(self, market, path: str, security_id: str, callback, status, reset=lambda: None,
                 stale_seconds: float = 60):
        if path not in ("/hubs/tick", "/hubs/orderBook"):
            raise ValueError("Неподдерживаемый хаб")
        self.market, self.path, self.security_id = market, path, security_id
        self.callback, self.status, self.reset = callback, status, reset
        self.stale_seconds = stale_seconds

    async def run(self):
        attempt = 0
        while True:
            try:
                self.status("connecting", "Подключение к Cassandra…")
                await self._connection()
            except asyncio.CancelledError:
                raise
            except CassandraError as error:
                self.status("error", str(error))
                if error.status in (400, 401, 403):
                    return
            except Exception:
                # Exception reprs can contain WebSocket URL credentials. Do not log them.
                self.status("reconnecting", "Поток разорван; переподключение…")
                log.warning("signalr_reconnecting")
            attempt += 1
            await asyncio.sleep(min(2 ** min(attempt - 1, 4), 15))

    async def _connection(self):
        query = {"securityId": self.security_id, "scale": 1, "negotiateVersion": 1}
        reply = await self.market.request("POST", self.path + "/negotiate", params=query)
        if not isinstance(reply, dict) or not isinstance(reply.get("connectionToken"), str):
            raise CassandraError("SignalR: некорректный negotiate")
        if not any(t.get("transport") == "WebSockets" for t in reply.get("availableTransports", [])
                   if isinstance(t, dict)):
            raise CassandraError("SignalR: WebSocket недоступен")
        token = await self.market.auth.token()
        base = self.market.base_url.replace("https://", "wss://").replace("http://", "ws://")
        url = base + self.path + "?" + urlencode({"securityId": self.security_id, "scale": 1,
                                                   "id": reply["connectionToken"], "access_token": token})
        try:
            async with connect(url, open_timeout=15, close_timeout=3, max_size=2_000_000,
                               max_queue=16, ping_interval=None) as socket:
                parser = FrameParser()
                await socket.send('{"protocol":"json","version":1}' + RS)
                messages = []
                async with asyncio.timeout(15):
                    while not messages:
                        messages = parser.feed(await socket.recv())
                handshake = messages.pop(0)
                if handshake.get("error") or "type" in handshake:
                    raise CassandraError("SignalR: ошибка handshake")
                self.reset()  # new book snapshot boundary after every successful handshake
                self.status("waiting", "Cassandra подключена · ожидание рыночных данных")
                last_data = time.monotonic()

                async def ping_and_renew():
                    while True:
                        await asyncio.sleep(15)
                        if await self.market.auth.token() != token:
                            await socket.close()  # reconnect with a freshly rotated token
                            return
                        await socket.send('{"type":6}' + RS)

                keepalive = asyncio.create_task(ping_and_renew())
                try:
                    while True:
                        for message in messages:
                            if message.get("type") == 7:
                                raise CassandraError("SignalR: сервер закрыл соединение")
                            if message.get("type") != 1:
                                continue
                            target = message.get("target")
                            expected = ("Tick", "ChangePrice") if self.path.endswith("tick") else ("OrderBook",)
                            args = message.get("arguments")
                            if target not in expected or not isinstance(args, list) or not args:
                                continue
                            accepted = await self.callback(target, args[0])
                            if accepted and target != "ChangePrice":
                                last_data = time.monotonic()
                                self.status("streaming", "Cassandra · поступают данные")
                        if time.monotonic() - last_data > self.stale_seconds:
                            self.status("stale", "Нет рыночных данных · повторное подключение")
                            raise CassandraError("Рыночные данные не поступают; возможна пауза торгов")
                        if keepalive.done():
                            keepalive.result()
                        messages = parser.feed(await asyncio.wait_for(socket.recv(), timeout=30))
                finally:
                    keepalive.cancel()
                    with suppress(asyncio.CancelledError):
                        await keepalive
        except InvalidStatus as error:
            if error.response.status_code == 401:
                await self.market.auth.token(rejected=token)
                raise CassandraError("SignalR: токен обновлён; повтор подключения") from None
            raise CassandraError("SignalR: WebSocket не установлен", error.response.status_code) from None

