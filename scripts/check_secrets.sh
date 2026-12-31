#!/usr/bin/env bash
# Git geçmişinde gizli anahtar arar. Önce taramanın sahte bir anahtarı yakaladığını doğrular.
set -euo pipefail
cd "$(dirname "$0")/.."

VERSION=8.30.1
SHA256_LINUX_X64=551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb

if command -v gitleaks >/dev/null; then
  gitleaks=gitleaks
elif [[ "$(uname -sm)" == "Linux x86_64" ]]; then
  gitleaks=".tools/gitleaks-$VERSION"
  if [[ ! -x "$gitleaks" ]]; then
    mkdir -p .tools
    archive="$(mktemp)"
    curl -fsSL -o "$archive" \
      "https://github.com/gitleaks/gitleaks/releases/download/v$VERSION/gitleaks_${VERSION}_linux_x64.tar.gz"
    echo "$SHA256_LINUX_X64  $archive" | sha256sum --check --quiet
    tar -xzf "$archive" -C .tools gitleaks
    mv .tools/gitleaks "$gitleaks"
    rm -f "$archive"
  fi
else
  echo "gitleaks bulunamadı. macOS: brew install gitleaks" >&2
  exit 2
fi

canary="$(mktemp -d)"
trap 'rm -rf "$canary"' EXIT
# Anahtar çalışma anında üretilir; repoda örnek anahtar durmaz.
printf 'token = "ghp_%s"\n' "$(LC_ALL=C tr -dc 'A-Za-z0-9' < <(head -c 4096 /dev/urandom) | cut -c1-36)" \
  > "$canary/sahte.txt"
status=0
"$gitleaks" dir "$canary" --config .gitleaks.toml --no-banner --log-level error --redact >/dev/null 2>&1 || status=$?
if [[ "$status" -ne 1 ]]; then
  echo "Tarama sahte anahtarı yakalamadı (çıkış kodu $status)." >&2
  exit 1
fi

"$gitleaks" git . --config .gitleaks.toml --no-banner --redact
