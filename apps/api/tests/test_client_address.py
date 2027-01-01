"""Giriş sınırı hangi adresi sayar?"""

from __future__ import annotations

import pytest
from docflow_api.client_address import client_address
from pydantic import SecretStr
from starlette.requests import Request

KEY = "w" * 32


def seen(**headers: str) -> str:
    raw = [(name.replace("_", "-").encode(), value.encode()) for name, value in headers.items()]
    scope = {"type": "http", "headers": raw, "client": ("10.0.0.5", 1234)}
    return client_address(Request(scope), SecretStr(KEY))


@pytest.mark.parametrize(
    ("address", "expected"),
    [
        ("203.0.113.7", "203.0.113.7"),
        ("::ffff:203.0.113.7", "203.0.113.7"),
        ("2001:db8:1:2:aaaa::1", "2001:db8:1:2::/64"),
        ("2001:db8:1:2:bbbb::9", "2001:db8:1:2::/64"),
        ("fe80::1%eth0", "fe80::/64"),
        ("", "10.0.0.5"),
        ("203.0.113.7, 10.0.0.1", "10.0.0.5"),
        ("uydurma", "10.0.0.5"),
    ],
)
def test_address_from_the_web_service(address: str, expected: str) -> None:
    assert seen(x_docflow_client_address=address, x_docflow_web_key=KEY) == expected


@pytest.mark.parametrize("key", ["", "yanlış", KEY[:-1]])
def test_address_without_the_key_is_ignored(key: str) -> None:
    assert seen(x_docflow_client_address="203.0.113.7", x_docflow_web_key=key) == "10.0.0.5"
    assert seen(x_docflow_client_address="203.0.113.7") == "10.0.0.5"
    assert seen(x_forwarded_for="203.0.113.7") == "10.0.0.5"
