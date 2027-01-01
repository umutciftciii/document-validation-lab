"""Compose ortamının uçtan uca denetimi: sağlık, yalıtım, kalıcılık, kesinti."""

from __future__ import annotations

import json
import subprocess
from typing import Any
from uuid import uuid4

import psycopg
import pytest
import redis
from docflow_core.queue import make_broker, send
from docflow_core.storage import make_client

from .conftest import PROJECT, SECRETS, Stack, eventually

pytestmark = pytest.mark.stack

SERVICES = {
    "postgres",
    "valkey",
    "seaweedfs",
    "api",
    "worker",
    "cleaner",
    "dispatcher",
    "monitor",
    "webhooks",
    "web",
    "model",
}


def valkey(stack: Stack) -> redis.Redis:
    return redis.Redis.from_url(stack.settings.queue_url.get_secret_value(), decode_responses=True)


def docker(*args: str) -> str:
    command = ["docker", *args]
    return subprocess.run(command, capture_output=True, check=True, text=True).stdout.strip()  # noqa: S603


def send_probe(stack: Stack) -> str:
    probe_id = uuid4()
    broker = make_broker(stack.settings)
    send(broker, "probe", probe_id)
    broker.close()
    return f"docflow:probe:{probe_id}"


def test_all_services_are_healthy(stack: Stack) -> None:
    containers = stack.containers()
    assert {c["Service"] for c in containers} == SERVICES
    assert {c["Health"] for c in containers} == {"healthy"}
    assert stack.get("/healthz").json() == {"status": "ok"}
    assert stack.get("/readyz").json() == {
        "status": "ok",
        "checks": {"postgres": "ok", "queue": "ok", "object_storage": "ok"},
    }
    assert stack.get("/healthz", "WEB").json() == {"status": "ok"}
    assert "DocFlow AI" in stack.get("/", "WEB").text


def test_ports_are_published_on_localhost_only(stack: Stack) -> None:
    published = {
        (c["Service"], p["TargetPort"], p["URL"])
        for c in stack.containers()
        for p in c["Publishers"]
        if p["PublishedPort"]
    }
    assert published == {
        ("web", 3000, "127.0.0.1"),
        ("api", 8000, "127.0.0.1"),
        ("postgres", 5432, "127.0.0.1"),
        ("valkey", 6379, "127.0.0.1"),
        ("seaweedfs", 8333, "127.0.0.1"),
    }


def test_application_containers_are_restricted(stack: Stack) -> None:
    for container in stack.containers():
        if container["Service"] in {"postgres", "valkey", "seaweedfs", "model"}:
            continue
        raw = subprocess.check_output(["docker", "inspect", container["ID"]])  # noqa: S603, S607
        info = json.loads(raw)[0]
        assert info["Config"]["User"] not in {"", "0", "root"}
        assert info["HostConfig"]["ReadonlyRootfs"]
        assert info["HostConfig"]["CapDrop"] == ["ALL"]


def test_only_webhooks_reach_the_internet(stack: Stack) -> None:
    def inspect(*command: str) -> Any:
        return json.loads(subprocess.check_output(["docker", *command]))[0]  # noqa: S603, S607

    def leads_outside(name: str) -> bool:
        network = inspect("network", "inspect", name)
        masquerade = network["Options"].get("com.docker.network.bridge.enable_ip_masquerade")
        return not network["Internal"] and masquerade != "false"

    outside = {
        c["Service"]
        for c in stack.containers()
        if any(map(leads_outside, inspect("inspect", c["ID"])["NetworkSettings"]["Networks"]))
    }
    assert outside == {"webhooks"}


def test_services_reject_anonymous_access(stack: Stack) -> None:
    with (
        redis.Redis(host="127.0.0.1", port=int(stack.values["VALKEY_PORT"])) as anonymous,
        pytest.raises(redis.AuthenticationError),
    ):
        anonymous.ping()
    assert stack.get("/docflow", "S3").status_code == 403


def test_application_role_is_limited(stack: Stack) -> None:
    with psycopg.connect(stack.settings.database_url.get_secret_value()) as connection:
        row = connection.execute(
            "SELECT rolsuper, rolbypassrls, rolcreaterole, rolcreatedb"
            " FROM pg_roles WHERE rolname = current_user"
        ).fetchone()
        assert row == (False, False, False, False)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            connection.execute("CREATE TABLE yasak (id int)")


def test_message_waits_for_worker(stack: Stack) -> None:
    stack.compose("stop", "worker")
    stopped = json.loads(stack.compose("ps", "--all", "--format", "json", "worker"))
    assert stopped["ExitCode"] == 0  # zorla öldürülmedi
    key = send_probe(stack)
    with valkey(stack) as client:
        assert not client.exists(key)
        stack.compose("start", "worker")
        eventually(lambda: client.get(key) == "done")


@pytest.mark.parametrize("stop", ["down", "kill"])
def test_data_survives(stack: Stack, stop: str) -> None:
    """down: konteynerler silinir, birimler kalır. kill: süreçler SIGKILL ile ölür."""
    marker = str(uuid4())
    with psycopg.connect(stack.owner_url) as connection:
        connection.execute("INSERT INTO tenant (name) VALUES (%s)", [marker])
    body = marker.encode() * 200_000  # 7 MB; SeaweedFS'in parça sınırından büyük
    s3 = make_client(stack.settings)
    s3.put_object(Bucket="docflow", Key=marker, Body=body)
    stack.compose("stop", "worker")
    key = send_probe(stack)
    with valkey(stack) as client:
        # appendfsync everysec: yazma diske inene kadar bekle.
        client.execute_command("WAITAOF", 1, 0, 3000)

    if stop == "down":
        stack.compose("down")
    else:
        stack.kill()
    stack.up()

    with psycopg.connect(stack.owner_url) as connection:
        rows = connection.execute("SELECT 1 FROM tenant WHERE name = %s", [marker])
        assert rows.fetchall() == [(1,)]
    assert make_client(stack.settings).get_object(Bucket="docflow", Key=marker)["Body"].read() == (
        body
    )
    with valkey(stack) as client:
        eventually(lambda: client.get(key) == "done")


@pytest.mark.parametrize(
    ("service", "check", "code", "status"),
    [
        ("postgres", "postgres", 503, "unavailable"),
        ("seaweedfs", "object_storage", 503, "unavailable"),
        ("valkey", "queue", 200, "degraded"),
    ],
)
def test_outage_is_reported_and_recovers(
    stack: Stack, service: str, check: str, code: int, status: str
) -> None:
    stack.compose("stop", service)
    try:
        response = stack.get("/readyz")
        assert response.status_code == code
        assert response.json()["status"] == status
        assert response.json()["checks"][check] == "unavailable"
        assert stack.get("/healthz").status_code == 200
    finally:
        stack.compose("start", service)
    # API ve worker yeniden başlatılmadan toparlanır.
    eventually(lambda: stack.get("/readyz").json()["status"] == "ok")
    key = send_probe(stack)
    with valkey(stack) as client:
        eventually(lambda: client.get(key) == "done")


def test_unresponsive_dns_does_not_hang_requests(stack: Stack) -> None:
    """Durmuş servisin adı dış DNS'e sorulur; o DNS susarsa istek asılı kalmamalıdır."""
    api = json.loads(stack.compose("config", "--format", "json"))["services"]["api"]
    image = docker("inspect", stack.compose("ps", "-q", "api").strip(), "--format", "{{.Image}}")
    network = f"{PROJECT}_backend"
    listen = (
        "import socket, time; s = socket.socket(type=socket.SOCK_DGRAM); "
        "s.bind(('', 53)); print('hazir', flush=True); time.sleep(300)"
    )
    resolve = (
        "import socket, time; t = time.monotonic()\n"
        "try: socket.getaddrinfo('durmus-servis', 1)\n"
        "except socket.gaierror as e: print(e.errno == socket.EAI_AGAIN, time.monotonic() - t)"
    )
    python = ("--network", network, "--entrypoint", "python")
    silent = docker("run", "-d", "--rm", "--user", "0", *python, image, "-c", listen)
    try:
        eventually(lambda: "hazir" in docker("logs", silent))
        address = docker(
            "inspect",
            silent,
            "--format",
            "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}",
        )
        options = [f"--dns-opt={option}" for option in api["dns_opt"]]
        options += [f"--dns-search={domain}" for domain in api["dns_search"]]
        output = docker("run", "--rm", "--dns", address, *options, *python, image, "-c", resolve)
    finally:
        docker("rm", "-f", silent)
    unanswered, seconds = output.split()
    assert unanswered == "True"
    assert float(seconds) < 2


def test_logs_contain_no_secrets(stack: Stack) -> None:
    logs = stack.compose("logs", "--no-color")
    assert logs
    # S3 erişim kimliği bir tanımlayıcıdır, gizli değildir; SeaweedFS açılışta yazar.
    names = [name for name in SECRETS if name != "S3_ACCESS_KEY"]
    assert not [name for name in names if stack.values[name] in logs]
    for line in stack.compose("logs", "--no-log-prefix", "api", "worker").splitlines():
        json.loads(line)
