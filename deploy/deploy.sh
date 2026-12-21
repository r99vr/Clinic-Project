#!/bin/bash
# Deploys one commit on the server. GitHub Actions runs it over SSH: the deploy
# key is locked to this script (see setup.sh), and its only input is
# "<commit sha> <registry user>" plus a short-lived registry token on stdin.
#
# The repository is public, so this output is public: never print container
# logs or .env values here.
set -euo pipefail

APP_DIR=${APP_DIR:-/opt/clinic}

main() {
  local sha user token
  read -r sha user <<<"${SSH_ORIGINAL_COMMAND:-$*}"
  [[ $sha =~ ^[0-9a-f]{40}$ ]] || { echo "Bad commit id"; exit 2; }
  [[ $user =~ ^[][A-Za-z0-9_-]+$ ]] || { echo "Bad registry user"; exit 2; }
  IFS= read -r token || true
  [[ -n $token ]] || { echo "No registry token on stdin"; exit 2; }

  cd "$APP_DIR"
  exec 9>.deploy.lock
  flock -w 600 9

  git fetch --quiet origin main
  git merge-base --is-ancestor "$sha" origin/main || { echo "Commit is not on main"; exit 2; }
  git checkout --quiet --detach "$sha"

  # Keep the registry login only for this run.
  DOCKER_CONFIG=$(mktemp -d)
  export DOCKER_CONFIG
  trap 'rm -rf "$DOCKER_CONFIG"' EXIT
  docker login ghcr.io -u "$user" --password-stdin <<<"$token" >/dev/null 2>&1 \
    || { echo "Registry login failed"; exit 1; }

  # Pull before touching .env, so a failed pull leaves the running version as is.
  IMAGE_TAG=$sha docker compose pull --quiet
  sed -i "s/^IMAGE_TAG=.*/IMAGE_TAG=$sha/" .env
  docker compose up -d --no-build --remove-orphans
  # The Caddyfile is a mounted file; restart so Caddy reads the checked-out one.
  docker compose restart caddy

  echo "Waiting for the API..."
  local ok=
  for _ in $(seq 1 45); do
    if docker compose exec -T api python -c \
      "import urllib.request as u; u.urlopen('http://localhost:8000/api/health', timeout=3)" \
      >/dev/null 2>&1; then ok=1; break; fi
    sleep 2
  done
  if [[ -z $ok ]]; then
    docker compose ps --format 'table {{.Service}}\t{{.Status}}'
    echo "API is not healthy. On the server run: cd $APP_DIR && sudo docker compose logs --tail 50 api"
    exit 1
  fi

  # Fake demo data, first deploy only.
  if [[ ! -f .seeded ]]; then
    docker compose exec -T api python -m app.seed >/dev/null 2>&1 \
      || { echo "Seeding failed. On the server run: cd $APP_DIR && sudo docker compose exec api python -m app.seed"; exit 1; }
    touch .seeded
  fi

  docker image prune -af >/dev/null
  echo "Deployed $sha"
}

# Everything is inside main(), so replacing this file mid-run (git checkout) is safe.
main "$@"
exit
