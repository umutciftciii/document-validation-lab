"""Sunucunun .env dosyasını oluşturur: production_env.py ALAN_ADI E_POSTA

Var olan değerlere dokunmaz. E-posta yalnızca sertifika sağlayıcısının bildirimleri içindir.
"""

from __future__ import annotations

import re
import sys

from dev_env import ROOT, merge, write

DOMAIN = re.compile(r"(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")
EMAIL = re.compile(r"[^@\s{}\"]+@[^@\s{}\"]+\.[a-z]{2,63}")
# Yerel ortamın ayarları; sunucuda compose.production.yaml belirler.
LOCAL = re.compile(r"(\w+_PORT|DOCFLOW_DEMO_PASSWORD|DOCFLOW_PUBLIC_API_URL)=")


def production(example: str, domain: str, email: str) -> str:
    kept = [line for line in example.splitlines() if "=" in line and not LOCAL.match(line)]
    settings = ["COMPOSE_FILE=compose.yaml:compose.production.yaml"]
    settings += [f"DOCFLOW_DOMAIN={domain}", f"DOCFLOW_TLS={email}", "DOCFLOW_BACKUP_PASSWORD="]
    return "\n".join(settings + [line for line in kept if not line.startswith("#")])


def main(arguments: list[str]) -> int:
    match arguments:
        case [domain, email] if DOMAIN.fullmatch(domain) and EMAIL.fullmatch(email):
            pass
        case _:
            print(__doc__, file=sys.stderr)
            return 2
    target = ROOT / ".env"
    current = target.read_text(encoding="utf-8") if target.exists() else ""
    if current and "COMPOSE_FILE=" not in current:
        print("Yapılmadı: .env yerel ortama ait. Önce taşıyın veya silin.", file=sys.stderr)
        return 1
    example = (ROOT / ".env.example").read_text(encoding="utf-8")
    merged = merge(production(example, domain, email), current)
    write(target, current, merged)
    if "DOCFLOW_BACKUP_REPOSITORY=" not in merged:
        print("Yedek deposunu .env dosyasına yazın (docs/20, 3. adım).")
    print(".env hazır. Bir kopyasını sunucunun dışında, şifreli saklayın.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
