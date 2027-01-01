#!/usr/bin/env bash
# Çalışan yerel ortamda tam akış, yalnızca API ile: anahtar oluştur, belge yükle, sonucu bekle,
# sonucu yaz, anahtarı iptal et. Parola ve anahtar komut satırına yazılmaz; `ps` ile görülebilirdi.
# Kullanım: scripts/smoke.sh belge.pdf > sonuc.json
set -euo pipefail

file="${1:?Kullanım: scripts/smoke.sh belge.pdf}"
env_file="$(dirname "$0")/../.env"
setting() { # ortam değişkeni, yoksa .env
  if [[ -n "${!1:-}" ]]; then echo "${!1}"; else sed -n "s/^$1=//p" "$env_file" | tail -1; fi
}
password="$(setting DOCFLOW_DEMO_PASSWORD)"
api="http://127.0.0.1:$(setting API_PORT)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

say() { echo "$@" >&2; }
field() { python3 -c 'import json,sys; v=json.load(sys.stdin)
for k in sys.argv[1].split("."): v=v[int(k)] if k.isdigit() else v[k]
print(v)' "$1"; }
call() { curl --silent --show-error --fail-with-body --noproxy 127.0.0.1 --max-time 60 "$@"; }

printf '{"email":"owner@demo-a.example","password":"%s"}' "$password" |
  call --cookie-jar "$work/cookies" --json @- "$api/v1/auth/login" >"$work/session"
printf 'X-CSRF-Token: %s' "$(field csrf_token <"$work/session")" >"$work/csrf"
session=(--cookie "$work/cookies" --header "@$work/csrf")

call "${session[@]}" --json '{"name":"smoke","scopes":["flows:read","documents:read","documents:write","results:read"]}' \
  "$api/v1/api-keys" >"$work/created"
key_id="$(field api_key.id <"$work/created")"
printf 'X-API-Key: %s' "$(field secret <"$work/created")" >"$work/key"
key=(--header "@$work/key")

flow="$(call "${key[@]}" "$api/v1/flows?limit=100" | python3 -c 'import json, sys
print(next(f["id"] for f in json.load(sys.stdin)["items"] if f["status"] == "active"))')"
document="$(call "${key[@]}" --header "Idempotency-Key: $(python3 -c 'import uuid; print(uuid.uuid4())')" \
  --form-string "flow_id=$flow" --form "file=@$file" "$api/v1/documents" | field document_id)"
say "Yüklendi: $document"

status=queued
for _ in $(seq 120); do
  call "${key[@]}" "$api/v1/documents/$document" >"$work/document"
  status="$(field status <"$work/document")"
  [[ "$status" == queued || "$status" == processing ]] || break
  sleep 0.5
done
say "Durum: $status"
if [[ "$status" == needs_review ]]; then
  call "${key[@]}" "$api/v1/documents/$document/result"
  call "${key[@]}" --output "$work/page.png" "$api/v1/documents/$document/pages/1"
  say "Sayfa görüntüsü: $(wc -c <"$work/page.png") bayt"
else
  say "Hata: $(field latest_job.error_code <"$work/document")"
fi

call "${session[@]}" --request DELETE "$api/v1/api-keys/$key_id"
revoked="$(curl --silent --noproxy 127.0.0.1 --output /dev/null --write-out '%{http_code}' "${key[@]}" "$api/v1/flows")"
say "İptal edilen anahtar: $revoked"
[[ "$status" == needs_review && "$revoked" == 401 ]]
