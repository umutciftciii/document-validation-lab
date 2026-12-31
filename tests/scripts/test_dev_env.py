from __future__ import annotations

import importlib.util
from pathlib import Path

PATH = Path(__file__).resolve().parents[2] / "scripts" / "dev_env.py"
spec = importlib.util.spec_from_file_location("dev_env", PATH)
assert spec is not None
assert spec.loader is not None
dev_env = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dev_env)

EXAMPLE = "# not\nA_PASSWORD=\nPORT=8000\n"


def test_fills_empty_values_with_random_secret() -> None:
    first, second = dev_env.merge(EXAMPLE, ""), dev_env.merge(EXAMPLE, "")
    assert first != second
    assert len(first.splitlines()[1].removeprefix("A_PASSWORD=")) == 48
    assert "PORT=8000" in first


def test_keeps_existing_values_and_adds_missing_ones() -> None:
    merged = dev_env.merge(EXAMPLE, "A_PASSWORD=benim\n")
    assert merged == "A_PASSWORD=benim\nPORT=8000\n"
    assert dev_env.merge(EXAMPLE, merged) == merged
