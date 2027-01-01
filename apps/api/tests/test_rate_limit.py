"""İstek sınırının Valkey'siz hâli. Gerçek sayım tests/stack/test_identity.py'de."""

from __future__ import annotations

import time
from uuid import uuid4

from docflow_api.rate_limit import RequestLimiter

from .test_health import SETTINGS


def test_requests_pass_when_the_counter_is_down() -> None:
    limiter = RequestLimiter(SETTINGS, limit=0)
    limiter.count(uuid4())
    assert limiter.skip_until > time.monotonic()
