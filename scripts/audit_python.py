"""Python bağımlılıklarının zafiyet denetimi (TEC-20).

Üretim ve geliştirme bağımlılıkları kilit dosyasından ayrı ayrı çıkarılır. Üretim listesi hiçbir
istisna kabul etmez. Geliştirme istisnası şu durumlarda da hata verir: paket üretime girdiyse,
düzeltilmiş sürüm çıktıysa veya zafiyet artık bildirilmiyorsa.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tomllib
from collections.abc import Iterable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
POLICY = ROOT / "scripts" / "audit-policy.toml"
SELECTIONS = {
    "production": ["--all-packages", "--no-dev"],
    "development": ["--only-group", "dev"],
}


def requirements(selection: str) -> str:
    return subprocess.run(  # noqa: S603
        ["uv", "export", "--locked", "--no-emit-workspace", "--quiet", *SELECTIONS[selection]],  # noqa: S607
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout


def package_names(text: str) -> set[str]:
    return {name.lower() for name in re.findall(r"^([A-Za-z0-9][\w.-]*)==", text, re.MULTILINE)}


def audit(selection: str, text: str) -> list[dict[str, Any]]:
    """pip-audit'i istisnasız çalıştırır; bulguları döner."""
    path = ROOT / ".tools" / f"{selection}.txt"
    path.parent.mkdir(exist_ok=True)
    path.write_text(text, encoding="utf-8")
    result = subprocess.run(  # noqa: S603
        [  # noqa: S607
            "pip-audit",
            "--requirement",
            str(path),
            "--disable-pip",
            "--require-hashes",
            "--format",
            "json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    # 1: zafiyet bulundu. Diğer kodlarda denetim yapılamamıştır; sessizce geçilmez.
    if result.returncode not in {0, 1} or not result.stdout.strip():
        raise RuntimeError(f"pip-audit çalışmadı:\n{result.stderr}")
    packages = json.loads(result.stdout)["dependencies"]
    audited = {p["name"].lower() for p in packages if "skip_reason" not in p}
    # Yalnızca başka işletim sistemine özgü (ortam koşullu) satırlar atlanabilir.
    conditional = set(re.findall(r"^([\w.-]+)==[^\n]* ;", text, re.MULTILINE))
    missing = package_names(text) - audited - conditional
    if missing:
        raise RuntimeError(f"denetlenmeyen paket var: {sorted(missing)}")
    return [
        {"package": package["name"].lower(), **vulnerability}
        for package in packages
        for vulnerability in package.get("vulns", [])
    ]


def evaluate(
    production: Iterable[dict[str, Any]],
    development: Iterable[dict[str, Any]],
    production_names: set[str],
    exceptions: Iterable[dict[str, str]],
) -> list[str]:
    problems = [f"üretim: {f['package']} {f['id']} (istisna uygulanmaz)" for f in production]
    remaining = list(development)
    for exception in exceptions:
        name, identifier = exception["package"], exception["id"]
        if name in production_names:
            problems.append(f"istisna: {name} üretim bağımlılığı olmuş; istisna geçersiz")
            continue
        matches = [
            f
            for f in remaining
            if f["package"] == name and identifier in {f["id"], *f.get("aliases", [])}
        ]
        if not matches:
            problems.append(f"istisna: {name} {identifier} artık bildirilmiyor; istisnayı silin")
        for finding in matches:
            remaining.remove(finding)
            if finding["fix_versions"]:
                fixed = ", ".join(finding["fix_versions"])
                problems.append(
                    f"istisna: {name} {identifier} için düzeltme çıktı ({fixed});"
                    f" yükseltip istisnayı silin: {exception['issue']}"
                )
    return problems + [f"geliştirme: {f['package']} {f['id']}" for f in remaining]


def main() -> int:
    exceptions = tomllib.loads(POLICY.read_text(encoding="utf-8")).get("exceptions", [])
    lists = {selection: requirements(selection) for selection in SELECTIONS}
    names = package_names(lists["production"])
    if not names:
        raise RuntimeError("üretim listesi boş")
    problems = evaluate(
        audit("production", lists["production"]),
        audit("development", lists["development"]),
        names,
        exceptions,
    )
    print(f"üretim: {len(names)} paket, istisnasız denetlendi")
    print(
        f"geliştirme: {len(package_names(lists['development']))} paket,"
        f" {len(exceptions)} istisna tanımlı"
    )
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
