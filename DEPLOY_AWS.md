# Hosting the bot on AWS (EC2 + Docker)

A Discord bot holds a permanent connection open, so it needs an always-on host. A single small EC2 instance is the simplest fit (Lambda doesn't suit it).

Recommended: Ubuntu 24.04 or Amazon Linux 2023, `t4g.small` (ARM) or `t3.small` (x86), 20 GB disk. The image builds on both architectures. No inbound ports are needed, so the security group can allow SSH from your IP only.

## 1. Discord Developer Portal (one time)

The bot uses `discord.Intents().all()`. In the portal, under Bot, turn on **Presence Intent, Server Members Intent and Message Content Intent**, or the bot will fail to log in. If you ever want a fresh token, reset it there.

## 2. Store the token in SSM Parameter Store

```bash
aws ssm put-parameter --name /discord-bot/token --type SecureString --value 'YOUR_TOKEN'
```

Give the instance an IAM role with `ssm:GetParameter` on that parameter (and `kms:Decrypt` if you use a custom key).

## 3. Set up the instance

```bash
# Ubuntu: install Docker
sudo apt-get update && sudo apt-get install -y docker.io docker-compose-v2 awscli unzip
sudo usermod -aG docker $USER   # log out and back in afterwards
```

Copy the project folder to the instance (git clone, scp or rsync), then in that folder:

```bash
echo "token=$(aws ssm get-parameter --name /discord-bot/token --with-decryption \
  --query Parameter.Value --output text)" > .env
chmod 600 .env

docker compose build
docker compose run --rm bot python scripts/preflight.py --network   # read the output!
docker compose up -d
docker compose logs -f      # look for "Logged in as ..."
```

`restart: unless-stopped` brings the bot back after crashes and reboots (Docker starts on boot).

## 4. Move your Replit data (optional, only prefixes matter)

In your Replit, run `python3 migration/export_replit_data.py` and download `replit_export.json`. On the server:

```bash
docker compose stop
docker compose run --rm -v "$PWD/replit_export.json:/app/replit_export.json" bot \
  python migration/import_replit_data.py replit_export.json
docker compose up -d
```

Servers that aren't imported just fall back to the `$` prefix.

## 5. Updating

```bash
git pull   # or copy the new files
docker compose build --pull && docker compose up -d
```

Rebuild every few weeks even without code changes: yt-dlp needs to stay current to keep YouTube working.

## Known risks on AWS

- **YouTube may refuse AWS addresses** ("Sign in to confirm you're not a bot"). If so, export cookies from a throwaway Google account, save them as `cookies.txt`, enable the volume line in `docker-compose.yml` and set `YTDLP_COOKIES=/app/cookies.txt` in `.env`. Cookies expire and the account can be flagged, so don't use a personal account. The alternative is a residential proxy or a PO-token provider plugin.
- **stats.nba.com is known to time out or block cloud IPs.** `preflight.py --network` tells you right away whether the NBA commands will work from your instance.
- Replit's keep-alive web server is gone, so nothing listens on a port anymore. That is intentional.
