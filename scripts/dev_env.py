"""Yerel .env dosyasını .env.example'dan oluşturur; var olan değerlere dokunmaz."""

from __future__ import annotations

import os
import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def merge(example: str, current: str) -> str:
    """Eksik anahtarları ekler; boş örnek değerlerini rastgele parolayla doldurur."""
    existing = {line.split("=", 1)[0] for line in current.splitlines() if "=" in line}
    lines = current.splitlines()
    for line in example.splitlines():
        if line.startswith("#") or "=" not in line:
            if not current:
                lines.append(line)
            continue
        name, value = line.split("=", 1)
        if name not in existing:
            lines.append(f"{name}={value or secrets.token_hex(24)}")
    return "\n".join(lines) + "\n"


def write(target: Path, current: str, merged: str) -> bool:
    if merged == current:
        return False
    descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as file:
        file.write(merged)
    return True


def main() -> None:
    target = ROOT / ".env"
    current = target.read_text(encoding="utf-8") if target.exists() else ""
    merged = merge((ROOT / ".env.example").read_text(encoding="utf-8"), current)
    if write(target, current, merged):
        print(".env hazır")


if __name__ == "__main__":
    main()
