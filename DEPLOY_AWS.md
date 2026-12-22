# Hosting the bot on AWS (EC2 + Docker)

A Discord bot holds a permanent connection open, so it needs an always-on host. A single small EC2 instance is the simplest fit (Lambda doesn't suit it).

What this bot runs on: **`t4g.micro` (ARM), Ubuntu 26.04 LTS, 1 GB swap**, encrypted EBS disk. That's enough for one or two servers playing music. If you see stuttering with several servers playing at once, stop the instance and change it to `t4g.small` (same family, same disk). The image builds on ARM and x86. No inbound ports are needed, so the security group only allows SSH from your own IP.

## 1. Discord Developer Portal (one time)

The bot uses `discord.Intents().all()`. In the portal, under Bot, turn on **Presence Intent, Server Members Intent and Message Content Intent**, or the bot will fail to log in. If you ever want a fresh token, reset it there.

## 2. Connect to the instance

When you create the instance, AWS gives you a `.pem` key file. Keep it private:

```bash
mv ~/Downloads/<your-key>.pem ~/.ssh/ && chmod 400 ~/.ssh/<your-key>.pem
ssh -i ~/.ssh/<your-key>.pem ubuntu@<server-ip>
```

`exit` takes you back to your own machine. If your home IP changes, update the security group's SSH rule ("My IP") or SSH will time out.

The server's public IP changes every time it starts (for example after the nightly stop/start in section 9). Look up the current one with:

```bash
aws ec2 describe-instances --instance-ids <instance-id> --region <region> \
  --query 'Reservations[0].Instances[0].PublicIpAddress' --output text
```

## 3. Set up the instance (one time)

```bash
# Docker + Compose + git
sudo apt-get update && sudo apt-get install -y docker.io docker-compose-v2 git
sudo usermod -aG docker $USER      # log out and back in afterwards

# 1 GB swap, so a 1 GB instance doesn't run out of memory during builds
sudo fallocate -l 1G /swapfile && sudo chmod 600 /swapfile
sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab

git clone https://github.com/<you>/Discord-Bot-v3.git && cd Discord-Bot-v3
```

## 4. Secrets: `.env` and `cookies.txt` (never in git)

Both files are in `.gitignore` and `.dockerignore`, so they have to be put on the server by hand.

**From your own machine** (in the project folder), copy them over:

```bash
scp -i ~/.ssh/<your-key>.pem .env cookies.txt ubuntu@<server-ip>:~/Discord-Bot-v3/
```

**Or on the server**, create `.env` with `nano .env` (save: Ctrl+O, Enter; exit: Ctrl+X). See `.env-example` for every setting. Then lock both down:

```bash
chmod 600 .env cookies.txt
```

- `cookies.txt` must stay writable by the server's user (uid 1000, the same as the container's `bot` user), because yt-dlp updates it.
- `docker-compose.yml` already mounts `cookies.txt` and sets `YTDLP_COOKIES`, so there's nothing to change there.
- On AWS, also set `NBA_STATS_PROXY` in `.env` (see "Known risks" below).
- Optional alternative for the token: keep it in SSM Parameter Store (`aws ssm put-parameter --name /discord-bot/token --type SecureString ...`) and write `.env` from it with `aws ssm get-parameter --with-decryption`. That needs an instance IAM role with `ssm:GetParameter`.

## 5. Start the bot

```bash
docker compose build
docker compose up -d
docker compose logs -f      # look for "Logged in as ...", then Ctrl+C (the bot keeps running)
```

`restart: unless-stopped` brings the bot back after crashes and reboots (Docker starts on boot). Tested with `sudo reboot`: the bot is back about 40 seconds after boot.

**Only run one copy of the bot at a time.** Two copies with the same token (e.g. PyCharm and the server) both answer every command.

`scripts/preflight.py --network` checks the setup, but its music test can hang: the search it uses returns a 24/7 livestream. Press Ctrl+C if it gets stuck there.

## 6. Move your Replit data (optional, only prefixes matter)

In your Replit, run `python3 migration/export_replit_data.py` and download `replit_export.json`. On the server:

```bash
docker compose stop
docker compose run --rm -v "$PWD/replit_export.json:/app/replit_export.json" bot \
  python migration/import_replit_data.py replit_export.json
docker compose up -d
```

Servers that aren't imported just fall back to the `$` prefix.

## 7. Updating

Pushing to `main` deploys automatically (section 8): GitHub runs the tests, then tells the server to pull and rebuild. The bot only restarts if the image actually changed (code, Dockerfile or requirements), and is offline for about 10-20 seconds while it does.

To update by hand instead (or if Actions is down):

```bash
cd ~/Discord-Bot-v3
git pull
sh scripts/deploy.sh    # rebuilds; if anything changed, restarts and waits for the bot to log in
```

After editing `.env` on the server, run `docker compose up -d` to apply it.

Rebuild from scratch every few weeks even without code changes (`docker compose build --pull --no-cache && docker compose up -d`): yt-dlp needs to stay current to keep YouTube working. `--no-cache` matters: a normal build reuses the cached `pip install` step and keeps the old yt-dlp.

## 8. Automatic deploys (GitHub Actions)

`.github/workflows/ci-cd.yml` runs the tests on every push and pull request. On a push to `main` that passes, it signs in to AWS with OIDC (no stored AWS keys) and uses SSM Run Command to run `git pull` and `scripts/deploy.sh` on the server (no SSH needed).

One-time AWS setup:

1. **Instance role:** an IAM role for EC2 with `AmazonSSMManagedInstanceCore`, attached to the instance (EC2 → Actions → Security → Modify IAM role). The instance should then show Online in Systems Manager → Fleet Manager. If it doesn't, `sudo snap restart amazon-ssm-agent`.
2. **OIDC provider:** IAM → Identity providers → OpenID Connect, URL `https://token.actions.githubusercontent.com`, audience `sts.amazonaws.com`.
3. **Deploy role:** IAM role with Web identity trust for that provider, limited to this repo and the `main` branch. Check the trust policy's `sub` afterwards: GitHub now sends `repo:<owner>@<owner-id>/<repo>@<repo-id>:ref:refs/heads/main` (with numeric IDs), but the console wizard writes the older `repo:<owner>/<repo>:ref:refs/heads/main`, which fails with "Not authorized to perform sts:AssumeRoleWithWebIdentity". CloudTrail's `AssumeRoleWithWebIdentity` events show the exact value GitHub sent. Inline policy allowing only `ec2:DescribeInstances`, `ssm:SendCommand` on this instance and the `AWS-RunShellScript` document, and `ssm:GetCommandInvocation` / `ssm:ListCommandInvocations`. It can't start, stop or delete anything.
4. **GitHub secrets** (repo → Settings → Secrets and variables → Actions): `AWS_DEPLOY_ROLE_ARN` (the deploy role's ARN) and `BOT_INSTANCE_ID`.

The workflow also runs every day at 11:05 AM ET, just after the server starts. If the server was off when you pushed (the nightly schedule in section 9 stops it from 4 to 11 AM ET), that push's deploy is skipped with a warning, and the 11:05 run deploys it. If nothing changed, the 11:05 run doesn't restart the bot. **Run workflow** on the Actions tab deploys by hand at any time.

`scripts/deploy.sh` compares the image's contents (layers and settings), not its ID: with Docker's containerd image store, every build gets a new ID even when nothing changed.

## 9. Nightly stop/start (optional, saves money)

The bot is rarely used overnight, so EventBridge Scheduler stops the instance at 4 AM and starts it at 11 AM (America/New_York). That cuts about 30% off the EC2 and public IP cost. The bot comes back by itself after the start (Docker starts on boot and `restart: unless-stopped` starts the bot) in about 35 seconds.

- Two recurring schedules, `cron(0 4 * * ? *)` with target EC2 StopInstances and `cron(0 11 * * ? *)` with StartInstances, flexible time window off.
- An IAM role trusted by `scheduler.amazonaws.com`, allowed only `ec2:StartInstances` and `ec2:StopInstances` on this one instance.
- The public IP changes on every start (see section 2). Deploys don't care, because SSM finds the server by instance ID.
- To test without waiting, create one-time `at(...)` schedules with "Action after completion" set to DELETE.

## Known risks on AWS

- **YouTube refuses AWS addresses without cookies** ("Sign in to confirm you're not a bot"). Export cookies from a throwaway Google account, save them as `cookies.txt` and copy it to the server (step 4). Cookies expire and the account can be flagged, so don't use a personal account. If `$play` starts failing with "Sign in", export fresh cookies, copy them over and run `docker compose restart`.
- **stats.nba.com blocks cloud IPs** (AWS, GCP, Azure...): stats commands time out without it. The fix is a residential proxy used only for the stats commands: set `NBA_STATS_PROXY=http://username:password@host:port` in `.env` and restart. Without it, the stats commands reply "unavailable" after 8 seconds and the rest of the bot keeps working. `$games` uses cdn.nba.com, which works from AWS without a proxy. Each stats command uses about 15 KB of proxy traffic.
- Replit's keep-alive web server is gone, so nothing listens on a port anymore. That is intentional.
