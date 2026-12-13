#!/usr/bin/env bash
set -euo pipefail

COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.prod.yml}"
ENV_FILE="${ENV_FILE:-.env.production}"

if [[ ! -f "$ENV_FILE" ]]; then
  echo "Ошибка: файл $ENV_FILE не найден. Создайте его из .env.production.example." >&2
  exit 1
fi

set -a
# shellcheck disable=SC1090
source "$ENV_FILE"
set +a

if [[ -z "${DOMAIN:-}" ]]; then
  echo "Ошибка: переменная DOMAIN не задана в $ENV_FILE." >&2
  exit 1
fi

if [[ -z "${CERTBOT_EMAIL:-}" ]]; then
  echo "Ошибка: переменная CERTBOT_EMAIL не задана в $ENV_FILE." >&2
  exit 1
fi

STAGING="${STAGING:-0}"
RSA_KEY_SIZE=4096
CERT_PATH="/etc/letsencrypt/live/${DOMAIN}"

echo ">>> 1/5 Создание временного самоподписанного сертификата для ${DOMAIN}..."
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" run --rm --entrypoint "sh -c" certbot \
  "mkdir -p '${CERT_PATH}' && openssl req -x509 -nodes -newkey rsa:2048 -days 1 \
   -keyout '${CERT_PATH}/privkey.pem' \
   -out '${CERT_PATH}/fullchain.pem' \
   -subj '/CN=localhost'"

echo ">>> 2/5 Запуск сервисов..."
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" up -d --build

echo ">>> 3/5 Удаление временного сертификата..."
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" run --rm --entrypoint "sh -c" certbot \
  "rm -rf '/etc/letsencrypt/live/${DOMAIN}' '/etc/letsencrypt/archive/${DOMAIN}' '/etc/letsencrypt/renewal/${DOMAIN}.conf'"

echo ">>> 4/5 Запрос сертификата Let's Encrypt для ${DOMAIN}..."
STAGING_ARG=""
if [[ "$STAGING" != "0" ]]; then
  STAGING_ARG="--staging"
  echo "    (включён режим --staging)"
fi

docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" run --rm --entrypoint "certbot" certbot \
  certonly --webroot -w /var/www/certbot \
  ${STAGING_ARG} \
  --email "${CERTBOT_EMAIL}" \
  -d "${DOMAIN}" \
  --rsa-key-size "${RSA_KEY_SIZE}" \
  --agree-tos \
  --no-eff-email \
  --non-interactive

echo ">>> 5/5 Перезагрузка Nginx с боевым сертификатом..."
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" exec nginx nginx -s reload

echo "Готово! HTTPS для https://${DOMAIN} активирован."
