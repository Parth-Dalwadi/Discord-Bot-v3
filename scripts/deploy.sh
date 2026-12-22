#!/bin/sh
# Rebuild the bot with the code that's currently checked out, and restart it only if the image changed.
# The CI/CD workflow runs this on the server after git pull; you can also run it by hand.
# (.env changes aren't picked up here: run `docker compose up -d` after editing .env.)
set -e
cd "$(dirname "$0")/.."

echo "Deploying: $(git log -1 --format='%h %s')"
image=$(docker compose config --images bot)
old_image=$(docker image inspect -f '{{.Id}}' "$image" 2>/dev/null || true)
docker compose build --quiet
new_image=$(docker image inspect -f '{{.Id}}' "$image")

# Compare image IDs ourselves: Compose sometimes recreates the container even when nothing changed.
if [ "$old_image" = "$new_image" ] && [ -n "$(docker compose ps -q --status running bot)" ]; then
  echo "Image unchanged and bot running, not restarting."
  exit 0
fi

started=$(date -u +%Y-%m-%dT%H:%M:%SZ)
docker compose up -d
docker image prune -f

# Wait up to 2 minutes for the bot to log in to Discord (only counting log lines since the restart).
i=0
while [ $i -lt 24 ]; do
  if docker compose logs --since "$started" bot 2>&1 | grep -q "Logged in as"; then
    echo "Bot is back online."
    exit 0
  fi
  i=$((i + 1))
  sleep 5
done
echo "Bot did not log in within 2 minutes. Check 'docker compose logs bot' on the server."
exit 1
