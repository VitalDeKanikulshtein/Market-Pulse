from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[1]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="MP_", env_file=ROOT / ".env", extra="ignore")
    host: str = "127.0.0.1"
    port: int = 8080
    database: Path = ROOT / "data/market-pulse.sqlite3"
    api_url: str = "https://api-cassandra.lite-invest.com"
    auth_url: str = "https://cassandra.lite-invest.com"
    access_token: SecretStr = SecretStr("")
    refresh_token: SecretStr = SecretStr("")
    email: SecretStr = SecretStr("")
    password: SecretStr = SecretStr("")
    time_mode: str = "moscow_encoded_utc"
    stale_seconds: float = Field(60, ge=10)
    order_book: bool = True

