#!/bin/sh
# Rebuild the bot with the code that's currently checked out, and restart it only if the image's contents changed.
# The CI/CD workflow runs this on the server after git pull; you can also run it by hand.
# (.env changes aren't picked up here: run `docker compose up -d` after editing .env.)
set -e
cd "$(dirname "$0")/.."

# Fingerprint of an image's contents (layers + run settings), or nothing if the image can't be read.
# We can't compare image IDs: with Docker's containerd image store, every build gets a new ID
# even when nothing changed.
content() {
  out=$(docker image inspect -f '{{json .RootFS.Layers}} {{json .Config}}' "$1" 2>/dev/null) || return 0
  if [ -n "$out" ]; then printf '%s' "$out" | sha256sum; fi
}

echo "Deploying: $(git log -1 --format='%h %s')"
image=$(docker compose config --images bot)

# Fingerprint what the bot is running BEFORE building: a build moves the tag, and the bot's
# original image can't be inspected after that. If it already can't be (an earlier deploy
# skipped the restart), use the tagged image: we only skip restarts when the two match.
container=$(docker compose ps -q --status running bot)
before=""
if [ -n "$container" ]; then
  before=$(content "$(docker inspect -f '{{.Image}}' "$container")")
  [ -n "$before" ] || before=$(content "$image")
fi

docker compose build --quiet

if [ -n "$before" ] && [ "$before" = "$(content "$image")" ]; then
  echo "Image contents unchanged and bot running, not restarting."
  docker image prune -f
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
