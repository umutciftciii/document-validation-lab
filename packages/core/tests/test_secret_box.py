import pytest
from cryptography.fernet import InvalidToken
from docflow_core.secret_box import SecretBox
from pydantic import SecretStr


def test_secret_survives_key_change() -> None:
    old, new = "a" * 32, "b" * 32
    sealed = SecretBox(SecretStr(old), "ANAHTAR").seal("whsec_x")
    assert b"whsec_x" not in sealed
    assert SecretBox(SecretStr(f"{new},{old}"), "ANAHTAR").open(sealed) == "whsec_x"
    with pytest.raises(InvalidToken):
        SecretBox(SecretStr(new), "ANAHTAR").open(sealed)


@pytest.mark.parametrize("key", ["", ",", "kisa", "a" * 32 + ",kisa"])
def test_weak_key_is_refused(key: str) -> None:
    with pytest.raises(ValueError, match="ANAHTAR"):
        SecretBox(SecretStr(key), "ANAHTAR")
