"""Allow-listed, read-only market API plus authentication and SignalR negotiation."""
import asyncio
import math
from urllib.parse import quote

import httpx


class CassandraError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


async def request_json(client: httpx.AsyncClient, method: str, url: str, **kwargs):
    for attempt in range(4):
        try:
            response = await client.request(method, url, **kwargs)
        except (httpx.NetworkError, httpx.TimeoutException):
            if attempt == 3:
                raise CassandraError("Сеть Cassandra недоступна") from None
            await asyncio.sleep(min(2 ** attempt, 8))
            continue
        if response.status_code == 429:
            try:
                delay = float(response.json().get("retryAfter", 1000)) / 1000
                if not math.isfinite(delay) or delay < 0:
                    delay = 1
            except (ValueError, TypeError, AttributeError):
                delay = 1
            if attempt == 3:
                raise CassandraError("Cassandra ограничивает частоту запросов", 429)
            await asyncio.sleep(max(delay, 0.01))
            continue
        if response.status_code >= 500 and attempt < 3:
            await asyncio.sleep(2 ** attempt)
            continue
        if response.status_code >= 400:
            # Do not propagate upstream text: it can contain private account details.
            raise CassandraError(f"Cassandra: HTTP {response.status_code}", response.status_code)
        try:
            data = response.json()
        except ValueError:
            raise CassandraError("Cassandra вернула некорректный JSON") from None
        if isinstance(data, dict) and (data.get("data") is False or data.get("success") is False
                                       or data.get("isSuccess") is False):
            raise CassandraError("Cassandra отклонила запрос (data:false)")
        return data
    raise CassandraError("Запрос Cassandra не выполнен")


class MarketClient:
    def __init__(self, base_url: str, auth, client: httpx.AsyncClient):
        self.base_url = base_url.rstrip("/")
        self.auth = auth
        self.client = client
        self.cache: dict = {}

    async def request(self, method: str, path: str, **kwargs):
        allowed = ((method == "GET" and path.startswith("/Security/"))
                   or (method == "POST" and path in ("/hubs/tick/negotiate", "/hubs/orderBook/negotiate")))
        if not allowed:
            raise ValueError("Этот клиент разрешает только рыночные данные и negotiate")
        token = await self.auth.token()
        for attempt in range(2):
            try:
                return await request_json(self.client, method, self.base_url + path,
                                          headers={"Authorization": f"Bearer {token}"}, **kwargs)
            except CassandraError as error:
                if error.status != 401 or attempt:
                    raise
                token = await self.auth.token(rejected=token)

    async def list_instruments(self, board: int, page: int = 1, page_size: int = 100):
        """GET /Security/{board}; parameters verified against the supplied Swagger."""
        if board not in (0, 1, 2) or page < 1 or not 1 <= page_size <= 100:
            raise ValueError("Некорректная страница каталога")
        return self._instruments(await self.request("GET", f"/Security/{board}",
                                 params={"pageNumber": page, "pageSize": page_size, "favorite": 0}), board)

    @staticmethod
    def _instruments(data, board):
        from .normalizer import normalize_instrument
        if isinstance(data, dict):
            data = data.get("data", data)
        if isinstance(data, dict):
            data = data.get("items")
        if not isinstance(data, list):
            raise CassandraError("Неизвестный формат справочника Security; проверьте реальный ответ")
        result = []
        for item in data:
            try:
                result.append(normalize_instrument(item, board))
            except (KeyError, ValueError, TypeError, ArithmeticError):
                continue
        return result

    async def find_instruments(self, board: int, name: str):
        key = (board, name)
        import time
        cached = self.cache.get(key)
        if cached and time.monotonic() - cached[0] < 1800:
            return cached[1]
        data = await self.request("GET", f"/Security/find/{board}/{quote(name, safe='')}")
        result = self._instruments(data, board)
        self.cache[key] = (time.monotonic(), result)
        return result

