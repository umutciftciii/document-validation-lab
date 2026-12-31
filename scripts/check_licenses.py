"""Kurulu Python ve Node bağımlılıklarının lisanslarını izin listesine göre denetler.

Kullanım: uv run python scripts/check_licenses.py [--python] [--node]
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tomllib
from collections.abc import Iterable
from importlib.metadata import Distribution, distributions
from pathlib import Path

POLICY_FILE = Path(__file__).with_name("license-policy.toml")


class Policy:
    def __init__(self, allowed: Iterable[str], packages: dict[str, str]) -> None:
        self.allowed = {self._key(name) for name in allowed}
        self.packages = packages

    @staticmethod
    def _key(name: str) -> str:
        return " ".join(name.lower().split())

    @classmethod
    def load(cls, path: Path = POLICY_FILE) -> Policy:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        return cls(data["allowed"], data["packages"])

    def accepts_expression(self, expression: str) -> bool:
        """SPDX ifadesini değerlendirir: AND'in tüm, OR'un en az bir tarafı izinli olmalı."""
        if self._key(expression) in self.allowed:
            return True
        tokens = [t for t in re.split(r"(\(|\)|\s+AND\s+|\s+OR\s+)", expression) if t and t.strip()]
        position = 0

        def parse_or() -> bool:
            nonlocal position
            result = parse_and()
            while position < len(tokens) and tokens[position].strip() == "OR":
                position += 1
                right = parse_and()
                result = result or right
            return result

        def parse_and() -> bool:
            nonlocal position
            result = parse_atom()
            while position < len(tokens) and tokens[position].strip() == "AND":
                position += 1
                right = parse_atom()
                result = result and right
            return result

        def parse_atom() -> bool:
            nonlocal position
            if position >= len(tokens):
                return False
            token = tokens[position]
            position += 1
            if token == "(":  # noqa: S105
                result = parse_or()
                position += 1
                return result
            return self._key(token) in self.allowed

        return parse_or() and position >= len(tokens)

    def violation(self, package: str, license_name: str) -> str | None:
        expected = self.packages.get(package)
        if expected is not None:
            if expected == license_name:
                return None
            return f"{package}: istisna '{expected}' için, bulunan '{license_name}'"
        if self.accepts_expression(license_name):
            return None
        return f"{package}: izin verilmeyen lisans '{license_name}'"


def python_license(dist: Distribution) -> str:
    meta = dist.metadata
    if expression := meta.get("License-Expression"):
        return expression
    classifiers = [
        c.rsplit(" :: ", 1)[-1]
        for c in meta.get_all("Classifier") or []
        if c.startswith("License :: ") and c != "License :: OSI Approved"
    ]
    if classifiers:
        return " AND ".join(classifiers)
    text = (meta.get("License") or "").strip()
    return text if text and "\n" not in text else "UNKNOWN"


def python_packages() -> dict[str, str]:
    found = {d.metadata["Name"]: python_license(d) for d in distributions()}
    return {name: lic for name, lic in found.items() if not name.startswith("docflow-")}


def node_packages() -> dict[str, str]:
    output = subprocess.run(
        ["pnpm", "licenses", "list", "--json", "--recursive"],  # noqa: S607
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return {
        package["name"]: license_name
        for license_name, packages in json.loads(output).items()
        for package in packages
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--python", action="store_true")
    parser.add_argument("--node", action="store_true")
    args = parser.parse_args()
    policy = Policy.load()
    found: dict[str, str] = {}
    if args.python:
        found |= python_packages()
    if args.node:
        found |= node_packages()
    if not found:
        print("Denetlenecek paket bulunamadı.", file=sys.stderr)
        return 2
    violations = [v for name, lic in sorted(found.items()) if (v := policy.violation(name, lic))]
    for violation in violations:
        print(violation, file=sys.stderr)
    print(f"{len(found)} paket denetlendi, {len(violations)} ihlal.")
    return 1 if violations else 0


if __name__ == "__main__":
    raise SystemExit(main())
