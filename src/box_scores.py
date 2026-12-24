"""$box <team>: the box score of a team's game today.

While the game is live, the message keeps updating. One shared loop checks every 30 seconds and
fetches each followed game's box score once (cdn.nba.com, so no proxy needed), however many
messages, channels or servers show that game. A message follows one game ID, never a team, and
stops after the game's final update.
"""
import asyncio
import logging

import discord
from discord.ext import commands
from nba_api.live.nba.endpoints import boxscore, scoreboard

from src.discord_helpers import typing_indicator
from src.nba import HALFTIME_EMOJI, LIVE_EMOJI

log = logging.getLogger(__name__)

UPDATE_INTERVAL = 30            # seconds between checks while any box score is live
MAX_FOLLOWED = 20               # live box score messages updating at once, across all servers
MAX_FOLLOW_TIME = 4 * 60 * 60   # a message stops updating after 4 hours, whatever happens
SCHEDULED, LIVE, FINAL = 1, 2, 3   # nba_api's gameStatus
NAME_WIDTH = 12                 # the table fits a phone screen (about 36 characters a line)
HEADER = f"{'Player':<{NAME_WIDTH}} MIN PTS REB AST STL BLK"
UNAVAILABLE = "**Box scores are unavailable right now. Try again later.**"
# Footers for a message that stopped updating. Discord shows its "Last updated" time after them.
REPLACED = "Stopped updating: a newer $box is below. Last updated"
TIMED_OUT = "Stopped updating after 4 hours. Type $box again. Last updated"


def find_game(tricode):
  """The team's game on today's scoreboard, or None. Blocking, so run it in a thread."""
  games = scoreboard.ScoreBoard().get_dict()["scoreboard"]["games"]
  return next((game for game in games
               if tricode in (game["awayTeam"]["teamTricode"], game["homeTeam"]["teamTricode"])), None)


def fetch_box(game_id):
  """The game's live box score. It has the status, clock and score too. Blocking."""
  return boxscore.BoxScore(game_id).get_dict()["game"]


def box_table(team):
  """One team's players who played, as a monospace table."""
  lines = [HEADER]
  for player in team["players"]:
    if str(player["played"]) != "1":          # didn't play / inactive
      continue
    name = player["nameI"]                    # "G. Antetokounmpo"
    if len(name) > NAME_WIDTH:
      name = name[:NAME_WIDTH - 1] + "…"      # -> "G. Antetoko…"
    stats = player["statistics"]
    minutes = int(stats["minutes"][2:].split("M")[0])   # "PT17M25.00S" -> 17
    numbers = [minutes, stats["points"], stats["reboundsTotal"], stats["assists"], stats["steals"], stats["blocks"]]
    lines.append(f"{name:<{NAME_WIDTH}} " + " ".join(f"{number:>3}" for number in numbers))
  return "```\n" + "\n".join(lines) + "\n```"


def shown_part(embed):
  """What a reader sees, minus the "Last updated" time, so a check can tell whether anything changed."""
  return (embed.title, embed.description, [field.value for field in embed.fields])


class BoxScores(commands.Cog):
  def __init__(self, client):
    self.client = client
    # game id -> {channel id: {"message": message, "embed": last embed shown, "shown": shown_part,
    #                          "until": loop time to stop}}
    # Only the newest $box per game per channel is here. Kept in memory only: a restart ends updates.
    self.following = {}
    self.loop_task = None

  def cog_unload(self):
    if self.loop_task:
      self.loop_task.cancel()

  def build_embed(self, box):
    nba = self.client.get_cog("NBA")
    away, home = box["awayTeam"], box["homeTeam"]
    if box["gameStatus"] == LIVE:
      marker = HALFTIME_EMOJI if "Half" in box["gameStatusText"] else LIVE_EMOJI
      status = marker + " `" + nba.live_status(box["gameStatusText"]) + "`"
    else:
      status = "`" + box["gameStatusText"].strip() + "`"   # "Final", or "Final/OT" after overtime
    embed = discord.Embed(title="**Box Score: " + away["teamTricode"] + " " + str(away["score"]) + " - "
                                + str(home["score"]) + " " + home["teamTricode"] + "**",
                          description=status, color=0x1D428A)
    for team in (away, home):
      embed.add_field(name=nba.logos.get(team["teamTricode"], "") + " " + team["teamCity"] + " " + team["teamName"],
                      value=box_table(team), inline=False)
    if box["gameStatus"] == LIVE:
      embed.set_footer(text="Last updated")
      embed.timestamp = discord.utils.utcnow()   # Discord shows this in each reader's own time zone
    return embed

  @commands.command(aliases=["boxscore"])
  @commands.bot_has_permissions(send_messages=True, embed_links=True)
  async def box(self, ctx, *name):
    """Shows the box score of the specified team's game today. Updates live during the game."""
    nba = self.client.get_cog("NBA")
    if not 1 <= len(name) <= 5:
      await ctx.send("**Invalid input.**")
      return
    team = nba.get_team(nba.get_name_loop(name))
    if team == []:
      await ctx.send("**Team not found.**")
      return
    tricode = team["abbreviation"]
    async with typing_indicator(ctx):
      try:
        game = await asyncio.to_thread(find_game, tricode)
        box = None
        if game is not None and game["gameStatus"] != SCHEDULED:   # the NBA has no box score before tip-off
          box = await asyncio.to_thread(fetch_box, game["gameId"])
      except Exception:
        log.exception("Box score for %s failed", tricode)
        await ctx.send(UNAVAILABLE)
        return
    if game is None:
      await ctx.send("**" + tricode + " don't have a game today.**")
    elif box is None:
      await ctx.send("**" + game["awayTeam"]["teamTricode"] + " @ " + game["homeTeam"]["teamTricode"]
                     + " hasn't started yet (" + game["gameStatusText"].strip() + ").**")
    else:
      embed = self.build_embed(box)
      message = await ctx.send(embed=embed)
      if box["gameStatus"] == LIVE:
        await self.follow(message, game["gameId"], embed)

  async def follow(self, message, game_id, embed):
    """Keeps a live box score message updated. A newer $box for the same game in the same
    channel takes over, and the older message's footer says it stopped."""
    messages = self.following.setdefault(game_id, {})
    channel_id = message.channel.id
    if channel_id not in messages and sum(len(m) for m in self.following.values()) >= MAX_FOLLOWED:
      log.info("Already updating %s box scores; this one won't update", MAX_FOLLOWED)
      if not messages:
        del self.following[game_id]
      return
    older = messages.get(channel_id)
    until = asyncio.get_running_loop().time() + MAX_FOLLOW_TIME
    messages[channel_id] = {"message": message, "embed": embed, "shown": shown_part(embed), "until": until}
    if older:
      await self.mark_stopped(older, REPLACED)
    if self.loop_task is None or self.loop_task.done():
      self.loop_task = asyncio.create_task(self.run_loop())

  async def run_loop(self):
    """Checks every 30 seconds while any box score message is live, then ends."""
    while self.following:
      await asyncio.sleep(UPDATE_INTERVAL)
      try:
        await self.update_all()
      except Exception:
        log.exception("Box score update failed; trying again next check")

  async def update_all(self):
    """One check: fetch each followed game once, then edit the messages that show it."""
    now = asyncio.get_running_loop().time()
    for game_id, messages in list(self.following.items()):
      for channel_id, entry in list(messages.items()):
        if now >= entry["until"]:
          self.stop_following(game_id, channel_id, entry)
          await self.mark_stopped(entry, TIMED_OUT)
      if not messages:
        continue
      try:
        box = await asyncio.to_thread(fetch_box, game_id)
      except Exception:
        log.warning("Couldn't get the box score for game %s; trying again next check", game_id, exc_info=True)
        continue
      embed = self.build_embed(box)
      current = shown_part(embed)
      for channel_id, entry in list(messages.items()):
        if entry["shown"] != current:
          try:
            await entry["message"].edit(embed=embed)
            entry["shown"], entry["embed"] = current, embed
          except (discord.NotFound, discord.Forbidden):    # message deleted, or CP3 lost access
            self.stop_following(game_id, channel_id, entry)
            continue
          except discord.HTTPException:
            log.warning("Couldn't edit box score message %s; trying again next check",
                        entry["message"].id, exc_info=True)
            continue
        if box["gameStatus"] != LIVE:          # final numbers shown: done with this message
          self.stop_following(game_id, channel_id, entry)

  async def mark_stopped(self, entry, reason):
    """Changes a message's footer to say it no longer updates. Keeps its "Last updated" time."""
    embed = entry["embed"].copy()
    embed.set_footer(text=reason)
    try:
      await entry["message"].edit(embed=embed)
    except discord.HTTPException:                    # deleted, no access, or Discord hiccup
      log.info("Couldn't mark box score message %s as stopped", entry["message"].id)

  def stop_following(self, game_id, channel_id, entry):
    messages = self.following.get(game_id, {})
    if messages.get(channel_id) is entry:     # not a newer $box that took over meanwhile
      del messages[channel_id]
    if not messages:
      self.following.pop(game_id, None)


async def setup(client):
  await client.add_cog(BoxScores(client))
