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


async def test_browser_login_uses_documented_endpoint_and_keeps_only_tokens():
    def handler(request):
        assert request.url.path == "/api/Authentication/login"
        assert json.loads(request.content) == {"email": "judge@example.com", "password": "test-password"}
        return httpx.Response(200, json={"data": {"accessToken": jwt(time.time() + 1800),
                                                  "refreshToken": "new-refresh"}})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        auth = TokenManager(Settings(_env_file=None), client)
        assert not auth.has_session
        await auth.login(" judge@example.com ", "test-password")
        assert auth.has_session
        assert auth._refresh == "new-refresh"
        assert await auth.token() == auth._access
        assert "test-password" not in repr(vars(auth))


async def test_failed_browser_login_preserves_previous_token_pair():
    def handler(_):
        return httpx.Response(401, json={"message": "private upstream response"})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        auth = TokenManager(Settings(_env_file=None, access_token=SecretStr(jwt(time.time() + 1800)),
                                     refresh_token=SecretStr("previous-refresh")), client)
        before = auth._access
        with pytest.raises(CassandraError) as result:
            await auth.login("judge@example.com", "wrong-password")
        assert result.value.status == 401
        assert "private" not in str(result.value)
        assert auth._access == before and auth._refresh == "previous-refresh"


async def test_refresh_rejection_clears_account_session():
    async with httpx.AsyncClient(transport=httpx.MockTransport(
            lambda _: httpx.Response(401, json={}))) as client:
        auth = TokenManager(Settings(_env_file=None, access_token=SecretStr(jwt(time.time() - 1)),
                                     refresh_token=SecretStr("expired-refresh")), client)
        assert auth.has_session
        with pytest.raises(CassandraError):
            await auth.token()
        assert not auth.has_session and not auth.has_credentials


async def test_rejected_access_without_refresh_clears_account_session():
    async with httpx.AsyncClient() as client:
        access = jwt(time.time() + 1800)
        auth = TokenManager(Settings(_env_file=None, access_token=SecretStr(access)), client)
        with pytest.raises(CassandraError) as result:
            await auth.token(rejected=access)
        assert result.value.status == 401 and not auth.has_session


async def test_temporary_refresh_failure_keeps_account_session(monkeypatch):
    async def sleep(_):
        pass
    monkeypatch.setattr("app.cassandra.client.asyncio.sleep", sleep)
    def handler(_):
        raise httpx.ConnectError("offline")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        auth = TokenManager(Settings(_env_file=None, access_token=SecretStr(jwt(time.time() - 1)),
                                     refresh_token=SecretStr("valid-refresh")), client)
        with pytest.raises(CassandraError):
            await auth.token()
        assert auth.has_session and auth._refresh == "valid-refresh"


async def test_catalog_uses_documented_pagination_and_preserves_instrument_metadata():
    seen = []
    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"data": {"items": [None, {"securityId": "10021", "decimals": 4,
            "priceStep": "0.0025", "shortName": "SiZ6", "fullName": "Доллар / рубль"}]}})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        auth = TokenManager(Settings(_env_file=None, access_token=SecretStr(jwt(time.time() + 1800))), client)
        api = MarketClient("https://test", auth, client)
        rows = await api.list_instruments(1, page=2)
        assert len(rows) == 1 and rows[0].security_id == "10021" and rows[0].decimals == 4
        assert str(rows[0].price_step) == "0.0025" and rows[0].board == 1
        assert seen[0].url.path == "/Security/1"
        assert dict(seen[0].url.params) == {"pageNumber": "2", "pageSize": "100", "favorite": "0"}
        with pytest.raises(ValueError):
            await api.list_instruments(1, page=0)
        assert len(seen) == 1

