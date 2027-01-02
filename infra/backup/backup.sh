#!/usr/bin/env bash
# Veritabanını ve dosyaları şifreleyip sunucunun dışına yazar.
#   run       sürekli çalışır: saatte bir silme defteri, günde bir tam yedek
#   once      şimdi tam yedek alır
#   ledger    şimdi yalnızca silme defterini yedekler
#   list      yedekleri listeler
#   restore   son yedeğe veya verilen kimliğe döner; öteki servisler kapalı olmalıdır (docs/20)
#   health    son tam yedek 26 saatten yeni mi?
set -euo pipefail

WORK=/backup/work
DONE=/backup/last-full
HOURS=24
LIMIT=26
# Kapsayıcının adı her kurulumda değişir; süre kuralı aynı adla saklananlara işler.
export RESTIC_HOST=docflow RESTIC_CACHE_DIR=/tmp/restic RESTIC_PROGRESS_FPS=0.01
export RCLONE_CONFIG=/tmp/rclone.conf
export RCLONE_CONFIG_STORE_TYPE=s3 RCLONE_CONFIG_STORE_PROVIDER=SeaweedFS
export RCLONE_CONFIG_STORE_ENV_AUTH=false
STORE="store:${BACKUP_BUCKET:?}"

log() { echo "backup: $*"; }

age_hours() {
  [[ -e $DONE ]] || { echo 999999; return; }
  echo $(( ($(date +%s) - $(stat -c %Y "$DONE")) / 3600 ))
}

prepare() {
  # Geçici kopyada silinmiş belge kalmasın: her çalışmanın başında ve sonunda boşaltılır.
  rm -rf "$WORK"
  mkdir -p "$WORK"
  trap 'rm -rf "$WORK"' EXIT
}

repository() {
  # 10: depo yok. Parola yanlışsa veya depoya ulaşılamıyorsa yenisi açılmaz.
  # restic ulaşamadığı depoyu 15 dakika dener; iki dakika yeter.
  local code=0 answer
  answer=$(timeout 120 restic cat config 2>&1) || code=$?
  if [[ $code == 10 ]]; then restic init --quiet; elif [[ $code != 0 ]]; then
    log "yedek deposuna ulaşılamadı veya parola yanlış (restic $code): $(tail -n 1 <<<"$answer")" >&2
    return 1
  fi
}

full() (
  prepare
  repository
  # Önce veritabanı: aradaki yüklemenin dosyası sahipsiz kalır ve silinir; tersi eksik dosya olurdu.
  pg_dump --format=custom --file "$WORK/docflow.dump"
  rclone copy --quiet "$STORE" "$WORK/objects"
  mkdir -p "$WORK/objects"
  restic backup --quiet --tag full "$WORK"
  restic forget --quiet --group-by '' --tag full --keep-within "${BACKUP_DAYS}d"
  restic forget --quiet --group-by '' --tag ledger --keep-within "${BACKUP_DAYS}d"
  restic prune --quiet
  touch "$DONE"
  log "tam yedek alındı"
)

ledger() (
  prepare
  repository
  mkdir -p "$WORK/objects/deleted"
  rclone copy --quiet "$STORE/deleted" "$WORK/objects/deleted"
  restic backup --quiet --tag ledger "$WORK/objects/deleted"
  log "silme defteri yedeklendi"
)

restore() (
  prepare
  restic restore --quiet "$1" --tag full --target "$WORK/full"
  local found="$WORK/full$WORK"
  [[ -s $found/docflow.dump ]] || { log "yedekte veritabanı yok" >&2; return 1; }
  # Yedekten sonraki silmeler en yeni defterdedir; yerinde duran kayıtlar da korunur.
  if [[ $(restic snapshots --json --tag ledger) != "[]" ]]; then
    restic restore --quiet latest --tag ledger --target "$WORK/ledger"
    rclone copy --quiet "$WORK/ledger$WORK/objects/deleted" "$STORE/deleted"
  fi
  if [[ -d $found/objects/deleted ]]; then
    rclone copy --quiet "$found/objects/deleted" "$STORE/deleted"
  fi
  # Servislerden biri bağlıysa veritabanı silinmez ve geri yükleme durur.
  pg_restore --clean --if-exists --create --exit-on-error --dbname postgres "$found/docflow.dump"
  # Yedekten sonra kapatılmış oturumlar geri gelmesin; herkes yeniden giriş yapar.
  psql --quiet --set ON_ERROR_STOP=1 --command "DELETE FROM session"
  rclone sync --quiet --exclude "/deleted/**" "$found/objects" "$STORE"
  log "geri yüklendi; servisleri açmadan önce cleaner --after-restore çalıştırın"
)

run() {
  trap 'exit 0' TERM INT
  while true; do
    if (( $(age_hours) >= HOURS )); then
      full || log "HATA: tam yedek alınamadı" >&2
    else
      ledger || log "HATA: silme defteri yedeklenemedi" >&2
    fi
    sleep 3600 &
    wait $!
  done
}

# Silme defteri 90 gün tutulur; daha eski yedekten dönen silinmiş belge tanınmaz.
[[ ${BACKUP_DAYS:?} =~ ^[1-8]?[0-9]$ && $BACKUP_DAYS != 0 ]] || { log "BACKUP_DAYS 1-89 olmalı" >&2; exit 2; }
case "${1:-}" in
  run) run ;;
  once) full ;;
  ledger) ledger ;;
  list) restic snapshots ;;
  restore) restore "${2:-latest}" ;;
  health) (( $(age_hours) < LIMIT )) ;;
  *) sed -n '2,9p' "$0" >&2; exit 2 ;;
esac
