"""JSON log biçimi ve maskeleme.

Belge içeriği ve gizli değer loglanmaz. Maskeleme son savunmadır; kodun bunları loga
vermemesi gerekir. İstisna mesajları içerik taşıyabildiği için yalnızca tür ve konum yazılır.
"""

from __future__ import annotations

import json
import logging
import re
import sys
import traceback
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

MASK = "***"

SENSITIVE_KEY = re.compile(
    r"(?i)(password|passwd|secret|token|api[_-]?key|authorization|cookie|credential|session"
    r"|excerpt|raw_value|^value$|^content$|^body$|^text$|iban|tax[_-]?id|email)"
)
PATTERNS = (
    (re.compile(r"(?i)\b(bearer|basic)\s+[a-z0-9._~+/=-]+"), rf"\1 {MASK}"),
    (re.compile(r"(?i)([a-z][a-z0-9+.-]*://)[^\s/@]*@"), rf"\1{MASK}@"),
    (
        re.compile(r"(?i)\b(password|passwd|secret|token|api[_-]?key)(\s*[=:]\s*)[^\s,;&]+"),
        rf"\1\2{MASK}",
    ),
    (re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+"), MASK),
    (re.compile(r"\bTR\d{2}(?: ?\d{4}){5} ?\d{2}\b"), MASK),
    (re.compile(r"\b\d{10,11}\b"), MASK),  # VKN ve TCKN
)
STANDARD = frozenset(vars(logging.makeLogRecord({}))) | {
    "message",
    "asctime",
    "taskName",
    "color_message",  # uvicorn
}


def redact(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {
            str(k): MASK if SENSITIVE_KEY.search(str(k)) else redact(v) for k, v in value.items()
        }
    if isinstance(value, list | tuple | set | frozenset):
        return [redact(v) for v in value]
    if value is None or isinstance(value, bool | int | float):
        return value
    text = str(value)
    for pattern, replacement in PATTERNS:
        text = pattern.sub(replacement, text)
    return text


class JsonFormatter(logging.Formatter):
    def __init__(self, service: str) -> None:
        super().__init__()
        self.service = service

    def format(self, record: logging.LogRecord) -> str:
        extra = {k: v for k, v in vars(record).items() if k not in STANDARD}
        entry: dict[str, Any] = {
            **redact(extra),
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "service": self.service,
            "logger": record.name,
            "message": redact(record.getMessage()),
        }
        if record.exc_info and record.exc_info[0] is not None:
            frames = traceback.extract_tb(record.exc_info[2])
            entry["exception"] = {
                "type": f"{record.exc_info[0].__module__}.{record.exc_info[0].__qualname__}",
                "frames": [f"{f.filename}:{f.lineno} {f.name}" for f in frames[-20:]],
            }
        return json.dumps(entry, ensure_ascii=False)


def configure_logging(service: str, level: str = "INFO") -> None:
    """Tüm logları tek JSON işleyicisine bağlar; kütüphanelerin kendi işleyicilerini kaldırır."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter(service))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    for name in list(logging.Logger.manager.loggerDict):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True
    # Sorgu dizesini de yazar; yerine docflow_api.access_log kullanılır.
    logging.getLogger("uvicorn.access").disabled = True
