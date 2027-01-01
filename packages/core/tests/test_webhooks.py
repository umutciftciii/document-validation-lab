import pytest
from cryptography.fernet import InvalidToken
from docflow_core.webhooks import SecretBox, is_public, split_target
from pydantic import SecretStr


@pytest.mark.parametrize(
    "address",
    [
        "0.0.0.0",  # noqa: S104
        "10.1.2.3",
        "100.64.0.1",
        "127.0.0.1",
        "169.254.169.254",
        "172.16.0.1",
        "192.168.1.1",
        "224.0.0.1",
        "239.1.1.1",
        "255.255.255.255",
        "::",
        "::1",
        "::ffff:127.0.0.1",
        "::ffff:8.8.8.8",
        "64:ff9b::7f00:1",
        "2002:7f00:1::",
        "fc00::1",
        "fd00:ec2::254",
        "fe80::1",
        "ff02::1",
        "ff0e::1",
    ],
)
def test_internal_addresses(address: str) -> None:
    assert not is_public(address)


@pytest.mark.parametrize("address", ["8.8.8.8", "2606:4700:4700::1111"])
def test_public_addresses(address: str) -> None:
    assert is_public(address)


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://a.example", ("a.example", 443, "/")),
        ("https://A.example:8443/k/b?x=1", ("a.example", 8443, "/k/b?x=1")),
        ("https://[2606:4700:4700::1111]/x", ("2606:4700:4700::1111", 443, "/x")),
    ],
)
def test_target(url: str, expected: tuple[str, int, str]) -> None:
    assert split_target(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        "",
        "https://",
        "http://a.example/",
        "ftp://a.example/",
        "https://a.example:22/",
        "https://a.example:99999/",
        "https://user:secret@a.example/",
        "https://a.example/#x",
        "https://a.example/\r\nX: 1",
        "https://a.example/a b",
        "https://ö.example/",
        "https://127.0.0.1/",
        "https://[::1]/",
        "https://[::1/",
        "https://169.254.169.254/latest",
    ],
)
def test_refused_target(url: str) -> None:
    with pytest.raises(ValueError, match=r".*"):
        split_target(url)


def test_secret_survives_key_change() -> None:
    old, new = "a" * 32, "b" * 32
    sealed = SecretBox(SecretStr(old)).seal("whsec_x")
    assert b"whsec_x" not in sealed
    assert SecretBox(SecretStr(f"{new},{old}")).open(sealed) == "whsec_x"
    with pytest.raises(InvalidToken):
        SecretBox(SecretStr(new)).open(sealed)


@pytest.mark.parametrize("key", ["", ",", "kisa", "a" * 32 + ",kisa"])
def test_weak_key_is_refused(key: str) -> None:
    with pytest.raises(ValueError, match="DOCFLOW_WEBHOOK_KEY"):
        SecretBox(SecretStr(key))
