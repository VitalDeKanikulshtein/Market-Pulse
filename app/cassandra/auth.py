import asyncio
import base64
import json
import time

import httpx

from app.config import Settings

from .client import CassandraError, request_json


class TokenManager:
    """One owner, one lock, rotating refresh pair kept in server memory only."""
    def __init__(self, settings: Settings, client: httpx.AsyncClient):
        self.settings = settings
        self.client = client
        self._access = settings.access_token.get_secret_value()
        self._refresh = settings.refresh_token.get_secret_value()
        self._due = self._expiry(self._access, 1800)
        self._lock = asyncio.Lock()
        self._signed_out = False

    @property
    def has_credentials(self) -> bool:
        return not self._signed_out and bool(self._access or (self.settings.email.get_secret_value()
                                    and self.settings.password.get_secret_value()))

    @property
    def has_session(self) -> bool:
        """Server-side session presence, independent of a browser page's lifetime."""
        return bool(self._access)

    def _clear_session(self) -> None:
        self._access = self._refresh = ""
        self._due = 0

    async def logout(self) -> None:
        async with self._lock:
            self._clear_session()
            self._signed_out = True

    @staticmethod
    def _expiry(token: str, lifetime: float) -> float:
        now = time.time()
        try:
            part = token.split(".")[1]
            exp = float(json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))["exp"])
            # Decoding exp only schedules renewal; it does not establish token authenticity.
            return now + max(0, (exp - now) * 0.8)
        except (ValueError, KeyError, IndexError, TypeError):
            return now + lifetime * 0.8 if token else 0

    async def token(self, rejected: str | None = None) -> str:
        async with self._lock:
            if self._signed_out:
                raise CassandraError("Войдите в Cassandra повторно", 401)
            if self._access and time.time() < self._due and (not rejected or rejected != self._access):
                return self._access
            if self._refresh and self._access:
                body = {"accessToken": self._access, "refreshToken": self._refresh}
                path = "/api/Authentication/refresh"
            elif not self._access and self.settings.email.get_secret_value() and self.settings.password.get_secret_value():
                body = {"email": self.settings.email.get_secret_value(),
                        "password": self.settings.password.get_secret_value()}
                path = "/api/Authentication/login"
            elif self._access and not rejected and time.time() < self._due:
                return self._access
            else:
                if rejected and rejected == self._access:
                    self._clear_session()
                    raise CassandraError("Сессия Cassandra истекла. Войдите повторно", 401)
                raise CassandraError("Войдите в Cassandra через форму подключения")
            try:
                data = await request_json(self.client, "POST", self.settings.auth_url.rstrip("/") + path, json=body)
            except CassandraError as error:
                if error.status in (400, 401, 403):
                    self._clear_session()
                raise
            self._accept_tokens(data)
            return self._access

    async def login(self, email: str, password: str) -> None:
        if not email.strip() or not password:
            raise CassandraError("Введите email и пароль")
        async with self._lock:
            data = await request_json(self.client, "POST", self.settings.auth_url.rstrip("/")
                                      + "/api/Authentication/login",
                                      json={"email": email.strip(), "password": password})
            self._accept_tokens(data)

    def _accept_tokens(self, data) -> None:
        if isinstance(data, dict) and isinstance(data.get("data"), dict):
            data = data["data"]
        if not isinstance(data, dict) or not isinstance(data.get("accessToken"), str) or not isinstance(
                data.get("refreshToken"), str) or not data["accessToken"] or not data["refreshToken"]:
            raise CassandraError("Неизвестный формат ответа авторизации")
        access, refresh = data["accessToken"], data["refreshToken"]
        try:
            lifetime = float(data.get("expireMinute", data.get("accessTokenLifetimeInMinutes", 30))) * 60
        except (ValueError, TypeError):
            lifetime = 1800
        self._access, self._refresh = access, refresh
        self._signed_out = False
        self._due = self._expiry(access, lifetime)

