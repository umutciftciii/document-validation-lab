"""Lisans denetiminin AGPL/GPL paketleri gerçekten durdurduğunu sınar."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_licenses.py"


def load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_licenses", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["check_licenses"] = module
    spec.loader.exec_module(module)
    return module


script = load_script()
policy = script.Policy.load()


@pytest.mark.parametrize(
    "name",
    [
        "MIT",
        "Apache-2.0 OR BSD-2-Clause",
        "GPL-2.0-only OR MIT",
        "(MIT OR CC0-1.0)",
        "MIT AND (Apache-2.0 OR GPL-3.0-only)",
        "ISC License (ISCL)",
        "Mozilla Public License 2.0 (MPL 2.0)",
    ],
)
def test_allowed(name: str) -> None:
    assert policy.violation("paket", name) is None


@pytest.mark.parametrize(
    "name",
    [
        "AGPL-3.0-only",
        "GNU Affero General Public License v3",
        "GPL-3.0-or-later",
        "LGPL-3.0-or-later",
        "MIT AND AGPL-3.0-only",
        "MIT GPL-3.0-only",
        "Dual Licensed - GNU AFFERO GPL 3.0 or Artifex Commercial License",
        "UNKNOWN",
        "",
    ],
)
def test_rejected(name: str) -> None:
    assert policy.violation("paket", name) is not None


def test_exception_is_tied_to_the_declared_license() -> None:
    custom = script.Policy(["MIT"], {"ornek": "LGPL-3.0-or-later"})
    assert custom.violation("ornek", "LGPL-3.0-or-later") is None
    assert custom.violation("ornek", "AGPL-3.0-only") is not None
    assert custom.violation("baska", "LGPL-3.0-or-later") is not None
