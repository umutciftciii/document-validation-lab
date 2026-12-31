"""Zafiyet istisnası geliştirme bağımlılıklarıyla sınırlı kalıyor mu? Ağ gerekmez."""

from __future__ import annotations

import importlib.util
import tomllib
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "audit_python.py"
EXCEPTION = {"package": "pillow", "id": "CVE-1", "issue": "https://ornek.example/1"}


@pytest.fixture(scope="module")
def script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("audit_python", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def finding(package: str = "pillow", identifier: str = "GHSA-1", **extra: Any) -> dict[str, Any]:
    return {"package": package, "id": identifier, "aliases": ["CVE-1"], "fix_versions": []} | extra


def test_accepts_only_the_listed_development_finding(script: ModuleType) -> None:
    assert script.evaluate([], [finding()], {"fastapi"}, [EXCEPTION]) == []


@pytest.mark.parametrize(
    ("production", "development", "names", "expected"),
    [
        ([finding()], [finding()], {"fastapi"}, "istisna uygulanmaz"),
        ([], [finding()], {"pillow"}, "üretim bağımlılığı olmuş"),
        ([], [finding(fix_versions=["13.0.1"])], {"fastapi"}, "düzeltme çıktı (13.0.1)"),
        ([], [], {"fastapi"}, "artık bildirilmiyor"),
        ([], [finding(), finding(aliases=["CVE-2"])], {"fastapi"}, "geliştirme: pillow"),
        ([], [finding(), finding("ruff")], {"fastapi"}, "geliştirme: ruff"),
    ],
)
def test_rejects_everything_else(
    script: ModuleType,
    production: list[dict[str, Any]],
    development: list[dict[str, Any]],
    names: set[str],
    expected: str,
) -> None:
    problems = script.evaluate(production, development, names, [EXCEPTION])
    assert any(expected in problem for problem in problems), problems


def test_pillow_is_a_development_dependency_only(script: ModuleType) -> None:
    production = script.package_names(script.requirements("production"))
    development = script.package_names(script.requirements("development"))
    assert "fastapi" in production
    assert "pillow" in development
    assert "pillow" not in production


def test_every_exception_is_documented() -> None:
    policy = tomllib.loads(SCRIPT.with_name("audit-policy.toml").read_text(encoding="utf-8"))
    for exception in policy["exceptions"]:
        assert set(exception) == {"package", "id", "reason", "issue"}
        assert all(exception.values())
