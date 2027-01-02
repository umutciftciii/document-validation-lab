from base64 import b32encode
from datetime import UTC, datetime

import pytest
from docflow_api.errors import ApiError
from docflow_api.second_factor import (
    RECOVERY_CODES,
    Factor,
    code_at,
    new_recovery_codes,
    new_secret,
    recovery_hash,
    setup_uri,
)
from docflow_core.secret_box import SecretBox
from pydantic import SecretStr

BOX = SecretBox(SecretStr("t" * 32), "ANAHTAR")
# RFC 6238, ek B: ASCII "12345678901234567890" anahtarının SHA-1 örnekleri, son altı hane.
RFC_KEY = b32encode(b"12345678901234567890").decode()


@pytest.fixture(autouse=True)
def noon(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("time.time", lambda: 30 * 1000 + 5.0)


def factor(last_step: int = 0, recovery: tuple[str, ...] = ()) -> Factor:
    hashes = [recovery_hash(code) for code in recovery]
    return Factor(BOX.seal(RFC_KEY), datetime.now(UTC), last_step, hashes)


@pytest.mark.parametrize(
    ("seconds", "code"),
    [
        (59, "287082"),
        (1111111109, "081804"),
        (1111111111, "050471"),
        (1234567890, "005924"),
        (2000000000, "279037"),
        (20000000000, "353130"),
    ],
)
def test_codes_match_the_standard(seconds: int, code: str) -> None:
    assert code_at(RFC_KEY, seconds // 30) == code


@pytest.mark.parametrize(
    ("step", "accepted"), [(998, False), (999, True), (1000, True), (1001, True), (1002, False)]
)
def test_clock_may_drift_one_step(step: int, accepted: bool) -> None:
    after = factor().after(BOX, code_at(RFC_KEY, step))
    assert (after is not None and after.last_step == step) is accepted


def test_code_passes_once() -> None:
    code = code_at(RFC_KEY, 1000)
    after = factor().after(BOX, f" {code[:3]} {code[3:]} ")
    assert after is not None
    assert after.after(BOX, code) is None
    assert after.after(BOX, code_at(RFC_KEY, 999)) is None
    assert after.after(BOX, code_at(RFC_KEY, 1001)) is not None


def test_recovery_code_passes_once_however_it_is_typed() -> None:
    first, second = new_recovery_codes()[:2]
    after = factor(recovery=(first, second)).after(BOX, first.replace("-", " ").upper())
    assert after is not None
    assert after.after(BOX, first) is None
    assert after.after(BOX, second) is not None


@pytest.mark.parametrize("code", ["", "-", "000000", "٠٠٠٠٠٠", "\ud800", "ş" * 64, "0" * 7])
def test_other_input_is_refused(code: str) -> None:
    assert factor(recovery=("abcd",)).after(BOX, code) is None
    with pytest.raises(ApiError) as caught:
        factor().require(BOX, code)
    assert (caught.value.status, caught.value.code) == (401, "TOTP_INVALID")


def test_secrets_are_unique_and_long() -> None:
    codes = new_recovery_codes()
    assert len(set(codes)) == RECOVERY_CODES
    assert all(len(code) == 19 for code in codes)
    secret = new_secret()
    assert len(secret) == 32
    assert secret != new_secret()
    assert setup_uri(secret, "a+b@x.example") == (
        f"otpauth://totp/DocFlow%20AI:a%2Bb%40x.example?secret={secret}&issuer=DocFlow%20AI"
    )
