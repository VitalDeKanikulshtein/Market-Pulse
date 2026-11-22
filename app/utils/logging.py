"""Structured, allow-listed logs. Never serialize upstream messages or exception strings."""
import json
import logging
import re
from datetime import datetime, timezone


class SafeFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        # A second line of defence for third-party logs. Our own logs only use fixed messages.
        message = record.getMessage()
        message = re.sub(r"(?i)(bearer\s+)\S+", r"\1[REDACTED]", message)
        message = re.sub(r"(?i)((?:access_token|refreshToken|accessToken|password|connectionToken)=)[^&\s]+",
                         r"\1[REDACTED]", message)
        message = re.sub(r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", "[JWT]", message)
        return json.dumps({"time": datetime.now(timezone.utc).isoformat(), "level": record.levelname,
                           "component": record.name, "event": message}, ensure_ascii=False)


def configure_logging() -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(SafeFormatter())
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    for name in ("httpx", "httpcore", "websockets", "uvicorn.access"):
        logging.getLogger(name).setLevel(logging.CRITICAL)

