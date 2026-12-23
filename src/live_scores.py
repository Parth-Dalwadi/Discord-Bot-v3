"""Live NBA scores: one scoreboard message per server, kept up to date during games.

An admin picks a channel with $livescores #channel. A background loop fetches NBA's live
scoreboard (cdn.nba.com, so no proxy needed) every 30 seconds while a game is on, and makes
no calls otherwise: between games it sleeps until 10 minutes before the next tip-off, and
after the last game it sleeps until the next day's games appear. It edits each server's
message only when something changed. Each new game day gets a new message, so earlier
days' final scores stay in the channel.
"""
import asyncio
import datetime
import logging

import discord
from discord.ext import commands
from nba_api.live.nba.endpoints import scoreboard

from db_store import db

log = logging.getLogger(__name__)

LIVE_INTERVAL = 30       # seconds between checks while a game is on (or about to start)
ERROR_INTERVAL = 60      # seconds to wait after a failed check
STARTING_SOON = datetime.timedelta(minutes=10)  # start checking this long before tip-off
GIVE_UP_AFTER = datetime.timedelta(hours=3)     # a "scheduled" game this late was postponed: ignore it
NEW_DAY_UTC = datetime.time(17, 5)  # the feed switches to the next day's games at noon ET;
                                    # 17:05 UTC is after that in both EST and EDT
FEED_NOT_UPDATED_RETRY = 30 * 60    # if it hasn't switched yet, look again in 30 minutes
LIVE, FINAL = 2, 3       # nba_api's gameStatus: 1 = scheduled, 2 = in progress, 3 = final


def fetch_scoreboard():
  """Today's game date and games from NBA's live feed. Blocking, so run it in a thread."""
  board = scoreboard.ScoreBoard().get_dict()["scoreboard"]
  return board["gameDate"], board["games"]


def snapshot(games):
  """Everything the message shows, so a check can tell whether anything changed."""
  return [(g["gameId"], g["gameStatus"], g["gameStatusText"], g["awayTeam"]["score"],
           g["homeTeam"]["score"], g["seriesText"]) for g in games]


def seconds_until_next_check(games, now):
  """How long to wait before checking again, or None if today's games are all done.

  No calls between games: every 30 seconds while a game is on, otherwise sleep until
  10 minutes before the next tip-off."""
  next_tip_off = None
  for game in games:
    if game["gameStatus"] == LIVE:
      return LIVE_INTERVAL
    if game["gameStatus"] < FINAL:
      tip_off = datetime.datetime.fromisoformat(game["gameTimeUTC"].replace("Z", "+00:00"))
      if now - tip_off > GIVE_UP_AFTER:
        continue               # hours past its start time and still not started: postponed
      if next_tip_off is None or tip_off < next_tip_off:
        next_tip_off = tip_off
  if next_tip_off is None:
    return None                # every game is final (or there were none)
  # Within 10 minutes of tip-off, or a game that's late to start: check every 30 s.
  return max(LIVE_INTERVAL, (next_tip_off - STARTING_SOON - now).total_seconds())


def seconds_until_new_day(now):
  """Seconds until the feed shows the next day's games (17:05 UTC)."""
  target = datetime.datetime.combine(now.date(), NEW_DAY_UTC, tzinfo=datetime.timezone.utc)
  if target <= now:
    target += datetime.timedelta(days=1)
  return (target - now).total_seconds()


def readable_date(date):
  """'2026-12-25' -> 'December 25, 2026'."""
  day = datetime.date.fromisoformat(date)
  return f"{day:%B} {day.day}, {day.year}"


class LiveScores(commands.Cog):
  def __init__(self, client):
    self.client = client
    self.shown = {}                 # server id -> snapshot last shown there (in memory only)
    self.lock = asyncio.Lock()      # one check at a time
    self.wake_up = asyncio.Event()  # set by $livescores to check right away instead of sleeping
    self.finished_date = None       # the feed date whose games were all done at the last check
    self.loop_task = None
    if "live_scores" not in db.keys():
      db["live_scores"] = {}        # server id -> {"channel": id, "message": id, "date": "2026-12-25"}

  @commands.Cog.listener()
  async def on_ready(self):
    # Start the loop only once the bot is logged in. on_ready can fire again after a
    # reconnect, so don't start a second copy if it's already running.
    if self.loop_task is None or self.loop_task.done():
      self.loop_task = asyncio.create_task(self.run_loop())

  async def cog_unload(self):
    if self.loop_task is not None:
      self.loop_task.cancel()

  #-----Background loop
  async def run_loop(self):
    """Checks scores only when needed and sleeps in between. Started by on_ready."""
    while True:
      self.wake_up.clear()
      try:
        delay = await self.update_all()
      except Exception:          # never let one bad check stop live scores for good
        log.exception("Live scores check failed; trying again in %s s", ERROR_INTERVAL)
        delay = ERROR_INTERVAL
      try:
        # Sleep for `delay` seconds (None = until woken), or until $livescores wakes us.
        await asyncio.wait_for(self.wake_up.wait(), timeout=delay)
      except asyncio.TimeoutError:
        pass

  async def update_all(self):
    """One check: fetch the scoreboard once, then post or edit each server's message.
    Returns how many seconds to sleep before the next check (None = until woken)."""
    async with self.lock:
      if not db["live_scores"]:
        return None              # nobody has live scores on: no calls until $livescores
      date, games = await asyncio.to_thread(fetch_scoreboard)

      if games:
        current = snapshot(games)
        embed = None
        for guild_id, entry in list(db["live_scores"].items()):
          new_day = entry["message"] is None or entry["date"] != date
          if not new_day and self.shown.get(guild_id) == current:
            continue             # nothing changed for this server
          embed = embed or self.build_embed(date, games)
          if await self.update_guild(guild_id, entry, date, embed, new_day):
            self.shown[guild_id] = current

      now = discord.utils.utcnow()
      delay = seconds_until_next_check(games, now)
      if delay is not None:
        return delay
      # Today's games are done (or there are none): sleep until the next day's games appear.
      if date == self.finished_date:
        return FEED_NOT_UPDATED_RETRY   # the feed hasn't switched days yet
      self.finished_date = date
      return seconds_until_new_day(now)

  async def update_guild(self, guild_id, entry, date, embed, new_day):
    """Posts or edits one server's scoreboard. Returns True if the server now shows it."""
    channel = self.client.get_channel(entry["channel"])
    if channel is None:        # the channel was deleted, or CP3 was removed from the server
      log.info("Live scores channel for server %s is gone; turning live scores off there", guild_id)
      self.turn_off(guild_id)
      return False
    try:
      if not new_day:
        try:
          await channel.get_partial_message(entry["message"]).edit(embed=embed)
          return True
        except discord.NotFound:
          pass                 # someone deleted the message: post a new one below
      message = await channel.send(embed=embed)
      entry.update({"message": message.id, "date": date})   # saved to db.json straight away
      return True
    except discord.Forbidden:  # CP3 lost permission to post there
      log.warning("No permission to post live scores in server %s; turning them off there", guild_id)
      self.turn_off(guild_id)
    except discord.HTTPException:
      log.exception("Couldn't update live scores in server %s; will retry", guild_id)
    return False

  def turn_off(self, guild_id):
    db["live_scores"].pop(guild_id, None)
    self.shown.pop(guild_id, None)

  def build_embed(self, date, games):
    """Same look as $games, plus the top scorers of finished games."""
    embed = self.client.get_cog("NBA").nba_games(readable_date(date), games)
    embed.title = "**Live NBA Scores: " + readable_date(date) + "**"
    for game in games:
      if game["gameStatus"] != FINAL:
        continue
      lines = []
      for side in ("awayLeaders", "homeLeaders"):
        leader = game["gameLeaders"][side]
        if leader["name"]:
          lines.append(f"{leader['teamTricode']}: {leader['name']} "
                       f"{leader['points']} PTS, {leader['rebounds']} REB, {leader['assists']} AST")
      if lines:
        name = game["awayTeam"]["teamTricode"] + " @ " + game["homeTeam"]["teamTricode"] + " top scorers"
        embed.add_field(name=name, value="\n".join(lines), inline=False)
    embed.set_footer(text="Updates automatically during games. Last updated")
    embed.timestamp = discord.utils.utcnow()   # Discord shows this in each reader's own time zone
    return embed

  #-----Command
  @commands.command(aliases=["live"])
  @commands.bot_has_permissions(send_messages=True)
  async def livescores(self, ctx, target=None):
    """$livescores shows the setting. Admins: $livescores #channel turns live scores on, $livescores off turns them off."""
    guild_id = str(ctx.guild.id)
    current = db["live_scores"].get(guild_id)

    if target is None:
      if current:
        await ctx.send(f"**Live scores are on in <#{current['channel']}>. "
                       f"An admin can turn them off with `{ctx.prefix}livescores off`.**")
      else:
        await ctx.send(f"**Live scores are off. An admin can turn them on with `{ctx.prefix}livescores #channel`.**")
      return

    if not ctx.message.author.guild_permissions.administrator:
      await ctx.send("**Only admins can change live scores.**")
      return

    if target.lower() == "off":
      if current:
        self.turn_off(guild_id)
        await ctx.send("**Live scores turned off.**")
      else:
        await ctx.send("**Live scores are already off.**")
      return

    try:
      channel = await commands.TextChannelConverter().convert(ctx, target)
    except commands.BadArgument:
      await ctx.send("**Couldn't find that channel. Mention it like #nba-scores.**")
      return
    perms = channel.permissions_for(ctx.guild.me)
    if not (perms.view_channel and perms.send_messages and perms.embed_links):
      await ctx.send(f"**CP3 needs to view, send messages and embed links in {channel.mention}.**")
      return

    db["live_scores"][guild_id] = {"channel": channel.id, "message": None, "date": None}
    self.shown.pop(guild_id, None)
    await ctx.send(f"**Live scores turned on in {channel.mention}.**")
    self.wake_up.set()           # check now, instead of waiting for the next planned check


async def setup(client):
  await client.add_cog(LiveScores(client))
