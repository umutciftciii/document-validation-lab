"""Üretim imajlarında yalnızca üretim bağımlılıkları var mı? (TEC-20)"""

from __future__ import annotations

import json
import re
import subprocess

import pytest

from .conftest import ROOT, Stack

pytestmark = pytest.mark.stack

INSTALLED = (
    "import importlib.metadata as m, json;"
    "print(json.dumps(sorted({d.metadata['Name'] for d in m.distributions()})))"
)


@pytest.fixture(scope="module")
def production() -> set[str]:
    command = ["uv", "export", "--locked", "--all-packages", "--no-dev", "--no-emit-workspace"]
    text = subprocess.run(  # noqa: S603
        [*command, "--quiet"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout
    return {n.lower() for n in re.findall(r"^([A-Za-z0-9][\w.-]*)==", text, re.MULTILINE)}


@pytest.mark.parametrize("service", ["api", "worker"])
def test_image_has_only_production_packages(
    stack: Stack, production: set[str], service: str
) -> None:
    output = stack.compose("exec", "-T", service, "python", "-c", INSTALLED)
    installed = {re.sub(r"[-_.]+", "-", name).lower() for name in json.loads(output)}
    assert f"docflow-{service}" in installed
    assert "pillow" not in installed
    assert {name for name in installed if not name.startswith("docflow-")} <= production


@pytest.mark.parametrize("service", ["api", "worker"])
def test_image_has_no_pillow_files(stack: Stack, service: str) -> None:
    """Paket kaydı silinmiş veya sistem Python'una konmuş kopyayı da yakalar."""
    search = (
        "find / -xdev \\( -path /proc -o -path /sys \\) -prune -o"
        " \\( -iname 'pillow*' -o -name PIL -o -name '_imaging*' \\) -print 2>/dev/null || true"
    )
    assert stack.compose("exec", "-T", service, "sh", "-c", search).strip() == ""
