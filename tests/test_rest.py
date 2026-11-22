import asyncio
import base64
import json
import time

import httpx
import pytest
from pydantic import SecretStr

from app.cassandra.auth import TokenManager
from app.cassandra.client import CassandraError, MarketClient, request_json
from app.config import Settings


def jwt(exp):
    return "x." + base64.urlsafe_b64encode(json.dumps({"exp": exp}).encode()).decode().rstrip("=") + ".x"


async def test_429_uses_milliseconds_and_data_false(monkeypatch):
    waits, count = [], 0
    async def sleep(delay):
        waits.append(delay)
    monkeypatch.setattr("app.cassandra.client.asyncio.sleep", sleep)
    def handler(request):
        nonlocal count
        count += 1
        return httpx.Response(429, json={"retryAfter": 250}) if count == 1 else httpx.Response(200, json={"data": False})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(CassandraError, match="data:false"):
            await request_json(client, "GET", "https://test/Security/0")
    assert waits == [0.25]


async def test_401_rotates_once_and_retries_without_secret_errors():
    seen = []
    old, new = jwt(time.time() + 1000), jwt(time.time() + 2000)
    def handler(request):
        seen.append(request.url.path)
        if request.url.path.endswith("refresh"):
            assert json.loads(request.content) == {"accessToken": old, "refreshToken": "refresh-old"}
            return httpx.Response(200, json={"accessToken": new, "refreshToken": "refresh-new"})
        if request.headers["Authorization"] == f"Bearer {old}":
            return httpx.Response(401, json={"message": "private account secret"})
        return httpx.Response(200, json={"data": []})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        auth = TokenManager(Settings(_env_file=None, access_token=SecretStr(old), refresh_token=SecretStr("refresh-old")), client)
        api = MarketClient("https://test", auth, client)
        assert await api.request("GET", "/Security/0") == {"data": []}
        assert auth._refresh == "refresh-new"
        assert seen == ["/Security/0", "/api/Authentication/refresh", "/Security/0"]
        with pytest.raises(ValueError):
            await api.request("POST", "/Order")


async def test_concurrent_refresh_pair_has_single_owner():
    calls = []
    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={"accessToken": jwt(time.time() + 1800), "refreshToken": "rotated"})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        auth = TokenManager(Settings(_env_file=None, access_token=SecretStr(jwt(time.time() - 1)),
                                     refresh_token=SecretStr("original")), client)
        values = await asyncio.gather(*(auth.token() for _ in range(10)))
        assert len(set(values)) == 1 and len(calls) == 1


async def test_network_failure_is_bounded(monkeypatch):
    async def sleep(_):
        pass
    monkeypatch.setattr("app.cassandra.client.asyncio.sleep", sleep)
    def handler(request):
        raise httpx.ConnectError("url_with_secret")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(CassandraError, match="Сеть Cassandra недоступна") as result:
            await request_json(client, "GET", "https://test/Security/0")
        assert "secret" not in str(result.value)

