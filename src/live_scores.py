"""Live NBA scores: one scoreboard message per server, kept up to date during games.

An admin types $livescores in the channel they want. A background loop checks NBA's live
scoreboard (cdn.nba.com, so no proxy needed) every 30 seconds while a game is live and every
5 minutes otherwise, for as long as the bot is on. It edits each server's message only when
something changed. Each new game day gets a new message, so earlier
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

LIVE_INTERVAL = 30       # seconds between checks while a game is live
IDLE_INTERVAL = 5 * 60   # seconds between checks otherwise
ERROR_INTERVAL = 60      # seconds to wait after a failed check
LIVE, FINAL = 2, 3       # nba_api's gameStatus: 1 = scheduled, 2 = in progress, 3 = final


def fetch_scoreboard():
  """Today's game date and games from NBA's live feed. Blocking, so run it in a thread."""
  board = scoreboard.ScoreBoard().get_dict()["scoreboard"]
  return board["gameDate"], board["games"]


def snapshot(games):
  """Everything the message shows, so a check can tell whether anything changed."""
  return [(g["gameId"], g["gameStatus"], g["gameStatusText"], g["awayTeam"]["score"],
           g["homeTeam"]["score"], g["seriesText"]) for g in games]


def next_interval(games):
  """30 seconds while any game is live, 5 minutes otherwise."""
  return LIVE_INTERVAL if any(game["gameStatus"] == LIVE for game in games) else IDLE_INTERVAL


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
    """Checks scores every 30 s while a game is live, every 5 min otherwise. Started by on_ready."""
    while True:
      self.wake_up.clear()
      try:
        delay = await self.update_all()
      except Exception:          # never let one bad check stop live scores for good
        log.exception("Live scores check failed; trying again in %s s", ERROR_INTERVAL)
        delay = ERROR_INTERVAL
      try:
        # Sleep for `delay` seconds, or until $livescores wakes us to check right away.
        await asyncio.wait_for(self.wake_up.wait(), timeout=delay)
      except asyncio.TimeoutError:
        pass

  async def update_all(self):
    """One check: fetch the scoreboard once, then post or edit each server's message.
    Returns how many seconds to sleep before the next check."""
    async with self.lock:
      if not db["live_scores"]:
        return IDLE_INTERVAL     # nobody has live scores on: skip the fetch, look again in 5 min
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

      return next_interval(games)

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
    embed.title = "**Live NBA Scores on " + readable_date(date) + ":**"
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
    embed.set_footer(text="Updates live during games. Last updated")
    embed.timestamp = discord.utils.utcnow()   # Discord shows this in each reader's own time zone
    return embed

  #-----Command
  @commands.command(aliases=["live"])
  @commands.bot_has_permissions(send_messages=True)
  async def livescores(self, ctx, setting=None):
    """Admins only. $livescores turns live scores on in this channel; $livescores off turns them off."""
    if not ctx.message.author.guild_permissions.administrator:
      await ctx.send("**Only admins can turn live scores on or off.**")
      return

    guild_id = str(ctx.guild.id)
    current = db["live_scores"].get(guild_id)

    if setting is not None:
      if setting.lower() != "off":
        await ctx.send(f"**Use `{ctx.prefix}livescores` in the channel you want them in, "
                       f"or `{ctx.prefix}livescores off` to turn them off.**")
      elif current:
        self.turn_off(guild_id)
        await ctx.send("**Live scores turned off.**")
      else:
        await ctx.send("**Live scores are already off.**")
      return

    if current and current["channel"] == ctx.channel.id:
      await ctx.send("**Live scores are already on in this channel.**")
      return
    if not ctx.channel.permissions_for(ctx.guild.me).embed_links:
      await ctx.send("**CP3 needs the Embed Links permission in this channel to show live scores.**")
      return

    db["live_scores"][guild_id] = {"channel": ctx.channel.id, "message": None, "date": None}
    self.shown.pop(guild_id, None)
    await ctx.send("**Live scores moved to this channel.**" if current else "**Live scores turned on in this channel.**")
    self.wake_up.set()           # check now, instead of waiting for the next planned check

async def setup(client):
  await client.add_cog(LiveScores(client))
