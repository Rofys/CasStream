#!/usr/bin/env bash
set -euo pipefail

COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.sqlite.yml}"
ENV_FILE="${ENV_FILE:-.env.production}"
BACKUP_DIR="${BACKUP_DIR:-./backups}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"
DB_PATH="${SQLITE_DB_PATH:-/app/instance/app.db}"

if [[ ! -f "$ENV_FILE" ]]; then
  echo "Ошибка: файл $ENV_FILE не найден." >&2
  exit 1
fi

mkdir -p "$BACKUP_DIR"
TIMESTAMP="$(date -u +%Y%m%d_%H%M%S)"
OUT_FILE="${BACKUP_DIR}/casstream_sqlite_${TIMESTAMP}.db.gz"
TMP_FILE="${OUT_FILE}.tmp"
trap 'rm -f "$TMP_FILE"' EXIT

echo "Создание горячего бэкапа SQLite (${DB_PATH}) -> ${OUT_FILE}"
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" exec -T web python -c "
import os, sqlite3, sys, tempfile
src_path = sys.argv[1]
fd, tmp_path = tempfile.mkstemp(suffix='.db')
os.close(fd)
try:
    with sqlite3.connect(src_path, timeout=30) as src, sqlite3.connect(tmp_path) as dst:
        src.backup(dst)
    with open(tmp_path, 'rb') as fp:
        while True:
            chunk = fp.read(65536)
            if not chunk:
                break
            sys.stdout.buffer.write(chunk)
finally:
    if os.path.exists(tmp_path):
        os.remove(tmp_path)
" "$DB_PATH" | gzip > "$TMP_FILE"
mv "$TMP_FILE" "$OUT_FILE"

find "$BACKUP_DIR" -type f -name "casstream_sqlite_*.db.gz" -mtime +"$RETENTION_DAYS" -delete
echo "Бэкап SQLite завершён. Файлы старше ${RETENTION_DAYS} дн. удалены."
