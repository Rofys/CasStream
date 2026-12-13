#!/usr/bin/env bash
set -euo pipefail

COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.prod.yml}"
ENV_FILE="${ENV_FILE:-.env.production}"
BACKUP_DIR="${BACKUP_DIR:-./backups}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"

if [[ ! -f "$ENV_FILE" ]]; then
  echo "Ошибка: файл $ENV_FILE не найден." >&2
  exit 1
fi

set -a
# shellcheck disable=SC1090
source "$ENV_FILE"
set +a

mkdir -p "$BACKUP_DIR"
TIMESTAMP="$(date -u +%Y%m%d_%H%M%S)"
OUT_FILE="${BACKUP_DIR}/casstream_${TIMESTAMP}.sql.gz"
TMP_FILE="${OUT_FILE}.tmp"
trap 'rm -f "$TMP_FILE"' EXIT

echo "Создание резервной копии БД -> ${OUT_FILE}"
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" exec -T db \
  pg_dump -U "${POSTGRES_USER:-casstream}" "${POSTGRES_DB:-casstream}" | gzip > "$TMP_FILE"
mv "$TMP_FILE" "$OUT_FILE"

find "$BACKUP_DIR" -type f -name "casstream_*.sql.gz" -mtime +"$RETENTION_DAYS" -delete
echo "Бэкап завершён. Файлы старше ${RETENTION_DAYS} дн. удалены."
