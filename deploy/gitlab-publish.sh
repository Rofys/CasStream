#!/usr/bin/env bash
set -euo pipefail
: "${DEPLOY_KEY:?GitLab file variable required}" "${DEPLOY_KNOWN_HOSTS:?GitLab file variable required}"
[[ $CI_COMMIT_SHA =~ ^[a-f0-9]{40}$ ]]
chmod 600 "$DEPLOY_KEY"
remote=(ssh -i "$DEPLOY_KEY" -o IdentitiesOnly=yes -o BatchMode=yes
  -o StrictHostKeyChecking=yes -o UserKnownHostsFile="$DEPLOY_KNOWN_HOSTS" u3765512@31.31.197.50)
release=$("${remote[@]}" "mktemp -d casstream/tmp/release-$CI_COMMIT_SHA-XXXXXXXX")
[[ $release =~ ^casstream/tmp/release-[a-f0-9]{40}-[a-zA-Z0-9]{8}$ ]]
tar --exclude=__pycache__ --exclude=app/static/uploads -czf - app migrations requirements.txt run.py deploy/reg-release.sh |
  "${remote[@]}" "tar -xzf - -C '$release'"
"${remote[@]}" "cd '$release' && bash deploy/reg-release.sh"
