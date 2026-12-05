#!/usr/bin/env bash
# Pull-based auto-deploy, run every minute by aethermind-deploy.timer on the VPS.
# If origin/main has a commit that is not deployed yet: check it out, rebuild, restart the container.
# A failed build leaves the previous container running and is retried on the next tick.
set -euo pipefail

APP_DIR=/opt/aethermind-bot
STATE=/var/lib/aethermind-bot/deployed-commit
mkdir -p "$(dirname "$STATE")"

exec 9>/run/aethermind-deploy.lock
flock -n 9 || exit 0                      # a deploy is already running

cd "$APP_DIR"
git fetch -q origin main
target=$(git rev-parse origin/main)
deployed=$(cat "$STATE" 2>/dev/null || true)
[ "$target" = "$deployed" ] && [ "${1:-}" != "--force" ] && exit 0

echo "deploying $target (was ${deployed:-none})"
git reset -q --hard "$target"             # data/ and .env are gitignored, so they are never touched
mkdir -p data && chown 1000:1000 data     # the container runs as uid 1000
docker compose up -d --build --remove-orphans
docker image prune -f --filter label=project=aethermind-bot >/dev/null   # only this project's old images
echo "$target" > "$STATE"
echo "deployed $target"
