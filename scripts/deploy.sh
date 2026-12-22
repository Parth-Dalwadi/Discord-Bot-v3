#!/bin/sh
# Rebuild and restart the bot with the code that's currently checked out.
# The CI/CD workflow runs this on the server after git pull; you can also run it by hand.
set -e
cd "$(dirname "$0")/.."

echo "Deploying: $(git log -1 --format='%h %s')"
before=$(docker compose ps -q bot)
docker compose build --quiet
docker compose up -d
docker image prune -f
after=$(docker compose ps -q bot)

if [ "$before" = "$after" ]; then
  echo "Image unchanged, bot was not restarted."
  exit 0
fi

# Wait up to 2 minutes for the new container to log in to Discord.
i=0
while [ $i -lt 24 ]; do
  if docker compose logs bot 2>&1 | grep -q "Logged in as"; then
    echo "Bot is back online."
    exit 0
  fi
  i=$((i + 1))
  sleep 5
done
echo "Bot did not log in within 2 minutes. Check 'docker compose logs bot' on the server."
exit 1
