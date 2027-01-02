"""Testler için ayrı parola, port ve birimlerle geçici bir Compose ortamı açar.

Geliştiricinin `make up` ortamına ve .env dosyasına dokunmaz.
"""

from __future__ import annotations

import json
import os
import secrets
import socket
import subprocess
import time
from collections.abc import Callable, Generator, Iterator
from pathlib import Path
from typing import Any

import httpx2
import psycopg
import pytest
from docflow_core.settings import Settings
from pydantic import SecretStr

from .client import Client, reset_limits

ROOT = Path(__file__).resolve().parents[2]
PROJECT = os.environ.get("DOCFLOW_TEST_PROJECT", "docflow-test")
SECRETS = (
    "POSTGRES_PASSWORD",
    "DOCFLOW_OWNER_PASSWORD",
    "DOCFLOW_APP_PASSWORD",
    "DOCFLOW_DISPATCHER_PASSWORD",
    "DOCFLOW_DEMO_PASSWORD",
    "DOCFLOW_WEBHOOK_KEY",
    "DOCFLOW_TOTP_KEY",
    "DOCFLOW_WEB_KEY",
    "VALKEY_PASSWORD",
    "S3_ACCESS_KEY",
    "S3_SECRET_KEY",
)
PORTS = ("WEB_PORT", "API_PORT", "POSTGRES_PORT", "VALKEY_PORT", "S3_PORT")


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
        return port


def eventually(check: Callable[[], bool], timeout: float = 45, interval: float = 0.5) -> float:
    started = time.monotonic()
    while time.monotonic() - started < timeout:
        if check():
            return time.monotonic() - started
        time.sleep(interval)
    raise AssertionError(f"{timeout} saniyede gerçekleşmedi")


class Stack:
    project = PROJECT

    def __init__(self) -> None:
        self.values = {name: secrets.token_hex(24) for name in SECRETS}
        self.values |= {name: str(free_port()) for name in PORTS}
        # Akış testleri belgenin içeriğine bakmaz; gerçek katmanlar test_real_layers.py'dedir.
        layers = ("OCR", "CLASSIFIER", "EXTRACTOR")
        self.values |= {f"DOCFLOW_{layer}_BACKEND": "mock" for layer in layers}
        # Testler web arayüzüne, önündeki kenar vekili gibi bağlanır.
        self.values["DOCFLOW_TRUSTED_PROXIES"] = "1"
        self.settings = Settings(
            database_url=SecretStr(self.database_url("docflow_app", "DOCFLOW_APP_PASSWORD")),
            queue_url=SecretStr(
                f"redis://:{self.values['VALKEY_PASSWORD']}@127.0.0.1:{self.values['VALKEY_PORT']}/0"
            ),
            s3_endpoint_url=f"http://127.0.0.1:{self.values['S3_PORT']}",
            s3_access_key=SecretStr(self.values["S3_ACCESS_KEY"]),
            s3_secret_key=SecretStr(self.values["S3_SECRET_KEY"]),
            s3_bucket="docflow",
        )

    def database_url(self, role: str, password: str) -> str:
        port = self.values["POSTGRES_PORT"]
        return f"postgresql://{role}:{self.values[password]}@127.0.0.1:{port}/docflow"

    @property
    def owner_url(self) -> str:
        return self.database_url("docflow_owner", "DOCFLOW_OWNER_PASSWORD")

    def compose(self, *args: str, stdin: bytes | None = None) -> str:
        result = subprocess.run(  # noqa: S603
            ["docker", "compose", "--project-name", self.project, *args],  # noqa: S607
            cwd=ROOT,
            env=os.environ | self.values,
            input=stdin,
            capture_output=True,
            check=False,
        )
        assert result.returncode == 0, result.stderr.decode(errors="replace")[-3000:]
        return result.stdout.decode()

    def up(self, *options: str) -> None:
        self.compose("up", "--detach", "--wait", "--wait-timeout", "120", *options)

    def kill(self, *services: str) -> None:
        """SIGKILL. Süreçler gerçekten ölmeden dönmez; yoksa `up` onları hâlâ çalışıyor sanar."""

        def dead() -> bool:
            running = {c["Service"] for c in self.containers() if c["State"] == "running"}
            left = running & set(services) if services else running
            if not left:
                return True
            try:
                self.compose("kill", "--signal", "SIGKILL", *left)
            except AssertionError as error:
                # Az önce duran konteyner bir an daha çalışıyor görünebilir; Compose o zaman
                # ötekileri de öldürmeden hata verir. Yeniden denenir.
                if "is not running" not in str(error):
                    raise
            return False

        eventually(dead)

    def containers(self) -> list[dict[str, Any]]:
        output = self.compose("ps", "--format", "json")
        return [json.loads(line) for line in output.splitlines()]

    def get(self, path: str, service: str = "API") -> httpx2.Response:
        port = self.values[f"{service}_PORT"]
        return httpx2.get(f"http://127.0.0.1:{port}{path}", timeout=15, trust_env=False)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(
    item: pytest.Item,
) -> Generator[None, pytest.TestReport, pytest.TestReport]:
    """Düşen testin raporuna o anki servis durumunu ve günlükleri ekler; ortam sonra silinir."""
    report = yield
    stack = getattr(item, "funcargs", {}).get("stack")
    if report.when == "call" and report.failed and isinstance(stack, Stack):
        for command in (["ps", "--all"], ["logs", "--timestamps", "--tail", "60"]):
            try:
                text = stack.compose(*command)
            except AssertionError as error:
                text = str(error)
            report.sections.append((f"compose {command[0]}", text))
    return report


@pytest.fixture(scope="session")
def stack() -> Iterator[Stack]:
    stack = Stack()
    stack.compose("down", "--volumes")
    try:
        stack.up("--build")
        yield stack
    finally:
        stack.compose("down", "--volumes")


@pytest.fixture(scope="module")
def client(stack: Stack) -> Iterator[Client]:
    client = Client(stack)
    yield client
    client.http.close()
    reset_limits(stack)


@pytest.fixture(scope="module")
def admin(stack: Stack) -> Iterator[psycopg.Connection[Any]]:
    url = stack.database_url("postgres", "POSTGRES_PASSWORD")
    with psycopg.connect(url, autocommit=True) as connection:
        yield connection
