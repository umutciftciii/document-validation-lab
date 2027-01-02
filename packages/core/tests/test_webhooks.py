import pytest
from docflow_core.webhooks import is_public, split_target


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
