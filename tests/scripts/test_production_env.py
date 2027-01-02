from __future__ import annotations

from pathlib import Path

import production_env
import pytest
from dev_env import merge

ROOT = Path(__file__).resolve().parents[2]


def test_server_settings_have_secrets_but_nothing_local() -> None:
    example = (ROOT / ".env.example").read_text(encoding="utf-8")
    text = production_env.production(example, "belge.example.com", "yonetici@example.com")
    values = dict(line.split("=", 1) for line in merge(text, "").splitlines())
    assert values["COMPOSE_FILE"] == "compose.yaml:compose.production.yaml"
    assert values["DOCFLOW_DOMAIN"] == "belge.example.com"
    assert len(values["DOCFLOW_OWNER_PASSWORD"]) == 48
    assert len(values["DOCFLOW_BACKUP_PASSWORD"]) == 48
    assert "DOCFLOW_DEMO_PASSWORD" not in values
    assert not [name for name in values if name.endswith("_PORT")]


@pytest.mark.parametrize(
    "arguments",
    [[], ["belge.example.com"], ["https://belge.example.com", "a@example.com"], ["a.com", "x y"]],
)
def test_wrong_arguments_write_nothing(arguments: list[str]) -> None:
    assert production_env.main(arguments) == 2


def test_local_environment_is_not_turned_into_a_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / ".env").write_text("A=1\n", encoding="utf-8")
    monkeypatch.setattr(production_env, "ROOT", tmp_path)
    assert production_env.main(["belge.example.com", "a@example.com"]) == 1
    assert (tmp_path / ".env").read_text(encoding="utf-8") == "A=1\n"
