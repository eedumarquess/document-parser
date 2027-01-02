#!/usr/bin/env bash
# Encrypted backup of the database and of the original documents, outside this server.
#
# backup schedule               once a day, at BACKUP_TIME
# backup now                    one backup, now
# backup list                   the backups there are
# backup restore [id] [--replace]   the latest one, or the chosen one
# backup healthy                whether the last good backup is recent
#
# The images of the doubts are left out: they have to disappear after 30 days. The queue also is.
set -euo pipefail

STATE=/state
DUMP=$STATE/mongodb.archive
LAST=$STATE/last-backup
CROPS=$MINIO_BUCKET_ORIGINALS-crops
MAX_AGE=$((26 * 3600))
RETRY=1800

say() { echo "$(date '+%F %T') $*"; }
fail() { say "ERRO: $*" >&2; exit 1; }

# The tools of MongoDB write a lot, and with --quiet they hide even the reason of a failure.
quietly() {
  "$@" > /tmp/output 2>&1 || { code=$?; tail -n 20 /tmp/output >&2; return "$code"; }
}

mongo_config() {
  # In a file, because the arguments of a process are visible to others.
  umask 077
  echo "uri: mongodb://root:$MONGO_ROOT_PASSWORD@mongodb:27017/?authSource=admin&directConnection=true" > /tmp/mongo.yaml
}

in_mongo() { mongosh --quiet "$(sed 's/^uri: //' /tmp/mongo.yaml)" --eval "$1"; }

make_backup() (
  set -euo pipefail
  trap 'rm -f "$DUMP"' EXIT
  mongo_config
  code=0
  restic cat config > /dev/null 2> /tmp/restic-error || code=$?
  if [ "$code" = 10 ]; then  # there is no repository yet
    restic init
  elif [ "$code" != 0 ]; then
    cat /tmp/restic-error >&2
    exit 1
  fi
  restic unlock --quiet  # only the locks left by a process that is gone

  # The database first: every document it mentions is already in the storage. Without --oplog, because
  # it would bring back the users too, with the passwords of the old server.
  umask 077
  quietly mongodump --config /tmp/mongo.yaml --db document-parser --archive="$DUMP"
  restic backup --quiet --host document-parser "$DUMP" /minio \
    --exclude "/minio/$CROPS" --exclude "/minio/.minio.sys/buckets/$CROPS" \
    --exclude /minio/.minio.sys/tmp --exclude /minio/.minio.sys/multipart
  restic forget --quiet --host document-parser --prune \
    --keep-daily "$BACKUP_KEEP_DAILY" --keep-weekly "$BACKUP_KEEP_WEEKLY"
  if [ "$(date +%u)" = 7 ]; then restic check --quiet; fi
  touch "$LAST"
)

schedule() {
  trap 'exit 0' TERM INT
  [ -e "$LAST" ] || touch -d "@$(date +%s)" "$STATE/started"
  while true; do
    now=$(date +%s)
    next=$(date -d "today $BACKUP_TIME" +%s)
    [ "$next" -gt "$now" ] || next=$(date -d "tomorrow $BACKUP_TIME" +%s)
    say "Próximo backup: $(date -d "@$next" '+%F %T')"
    sleep $((next - now)) & wait $!
    until try_backup; do
      say "ERRO: o backup falhou. Nova tentativa em $((RETRY / 60)) minutos" >&2
      sleep "$RETRY" & wait $!
    done
  done
}

try_backup() {
  # Inside a condition bash ignores `set -e`, so the work runs in a process of its own.
  "$0" now
}

healthy() {
  reference=$LAST
  [ -e "$reference" ] || reference=$STATE/started
  [ -e "$reference" ] && [ $(($(date +%s) - $(stat -c %Y "$reference"))) -lt "$MAX_AGE" ]
}

is_up() { timeout 3 bash -c "exec 3<> /dev/tcp/$1/$2" 2> /dev/null; }

restore() {
  snapshot=latest replace=
  for argument in "$@"; do
    if [ "$argument" = --replace ]; then replace=yes; else snapshot=$argument; fi
  done
  if is_up api 3000 || is_up minio 9000; then
    fail "pare a API, o worker e o MinIO antes: docker compose stop api worker minio tailscale"
  fi
  mongo_config
  collections=$(in_mongo 'db.getSiblingDB("document-parser").getCollectionNames().length')
  if [ -z "$replace" ] && { [ "$collections" != 0 ] || [ -e "/minio/$MINIO_BUCKET_ORIGINALS" ]; }; then
    fail "já existem dados aqui. Para trocar pelos do backup, e perder os atuais, use --replace"
  fi
  trap 'rm -rf "$STATE/restore"' EXIT
  say "Baixando o backup $snapshot"
  restic restore "$snapshot" --host document-parser --target "$STATE/restore"
  [ -s "$STATE/restore$DUMP" ] && [ -d "$STATE/restore/minio" ] || fail "o backup está incompleto; nada foi mudado"
  say "Restaurando o banco"
  # --drop only takes away what the backup also has.
  in_mongo 'db.getSiblingDB("document-parser").dropDatabase()' > /dev/null
  quietly mongorestore --config /tmp/mongo.yaml --archive="$STATE/restore$DUMP" --stopOnError \
    || fail "o banco não foi restaurado, e os documentos não foram mudados. Corrija e repita com --replace"
  say "Restaurando os documentos"
  find /minio -mindepth 1 -delete
  cp -a "$STATE/restore/minio/." /minio/
  say "Pronto. Suba tudo com: docker compose up -d"
}

command=${1:-schedule}
shift || true
case $command in
  schedule) schedule ;;
  now) say "Backup começou"; make_backup; say "Backup pronto" ;;
  list) restic snapshots --host document-parser ;;
  restore) restore "$@" ;;
  healthy) healthy ;;
  *) fail "comando desconhecido: $command" ;;
esac
