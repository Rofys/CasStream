#!/usr/bin/env bash
set -euo pipefail
: "${DEPLOY_KEY:?GitLab file variable required}" "${DEPLOY_KNOWN_HOSTS:?GitLab file variable required}"
[[ $CI_COMMIT_SHA =~ ^[a-f0-9]{40}$ ]]
chmod 600 "$DEPLOY_KEY"
remote=(ssh -i "$DEPLOY_KEY" -o IdentitiesOnly=yes -o BatchMode=yes
  -o StrictHostKeyChecking=yes -o UserKnownHostsFile="$DEPLOY_KNOWN_HOSTS" u3765512@31.31.197.50)
# Stream the helper with verify/rollback, without installing files on the host.
with_database_helper() {
  cat <<'BASH_HELPER'
reg_database() { "$1" -B - "${@:2}" <<'PY_DATABASE'
BASH_HELPER
  cat deploy/reg_database.py
  printf 'PY_DATABASE\n}\n'
  cat "$1"
}
if [[ ${1:-} == --check ]]; then
  digest=$(sha256sum requirements.txt | cut -d' ' -f1)
  with_database_helper deploy/reg-preflight.sh | "${remote[@]}" "bash -s -- $digest"
  exit 0
fi
[[ $CI_PIPELINE_ID =~ ^[0-9]+$ ]]
if [[ $# == 1 && $1 == --rollback ]]; then
  with_database_helper deploy/reg-release.sh | "${remote[@]}" "cd casstream && bash -s -- rollback $CI_PIPELINE_ID-$CI_COMMIT_SHA"
  exit 0
fi
[[ $# == 1 && $1 == --postgres ]] || exit 2
release=$("${remote[@]}" "mktemp -d casstream/tmp/release-$CI_COMMIT_SHA-XXXXXXXX")
[[ $release =~ ^casstream/tmp/release-[a-f0-9]{40}-[a-zA-Z0-9]{8}$ ]]
tar --exclude=__pycache__ --exclude=app/static/uploads -czf - app migrations requirements.txt run.py deploy/reg_pg.py deploy/migrate_sqlite_to_postgres.py deploy/reg_database.py deploy/reg-release.sh deploy/reg-preflight.sh deploy/prepare-rollback.py |
  "${remote[@]}" "tar -xzf - -C '$release'"
"${remote[@]}" "cd '$release' && bash deploy/reg-release.sh deploy $CI_PIPELINE_ID-$CI_COMMIT_SHA --postgres"
