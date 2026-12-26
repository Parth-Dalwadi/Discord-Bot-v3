import asyncio
import discord
import io
import json
import logging
import os
import calendar
import nba_api
from discord.ext import commands
import requests
from decimal import Decimal, ROUND_HALF_UP
from nba_api.live.nba.endpoints import scoreboard
from nba_api.stats.static import players
from nba_api.stats.static import teams
from nba_api.stats.endpoints import alltimeleadersgrids
from nba_api.stats.endpoints import leaguestandings
from nba_api.stats.endpoints import playerprofilev2
from nba_api.stats.endpoints import teamdetails
from nba_api.stats.library.parameters import SeasonYear
from src import league_averages
from src import stat_card
from src.discord_helpers import typing_indicator

log = logging.getLogger(__name__)

# stats.nba.com often doesn't answer cloud servers (e.g. AWS) at all, so don't wait
# the default 30 seconds for it.
STATS_TIMEOUT = 8
# Residential proxy for stats.nba.com, which blocks cloud servers like AWS. Set NBA_STATS_PROXY in .env.
# "" means connect directly (also stops nba_api picking up its own NBA_API_PROXY setting).
STATS_PROXY = os.environ.get("NBA_STATS_PROXY", "")
STATS_UNAVAILABLE = "**NBA stats are unavailable right now. Try again later.**"
STATS_RETRY_PAUSE = 1   # seconds before asking again after an empty reply or a dropped connection


def worth_retrying(error):
  """An empty reply, or a dropped connection: stats.nba.com closes connections that sit idle
  (somewhere between 5 and 10 minutes), and nba_api reuses them, so the next request fails at
  once and a retry gets a new connection. Not timeouts: retrying those would make the user wait
  another STATS_TIMEOUT seconds, and from a server they usually mean stats.nba.com is blocking it."""
  if isinstance(error, requests.exceptions.Timeout):
    return False
  return isinstance(error, (json.JSONDecodeError, requests.exceptions.ConnectionError))
# Animated pulsing red dot shown next to games in progress ($games and live scores).
# An application emoji, so it works in every server CP3 is in.
LIVE_EMOJI = "<a:livegiftemp:1585457566249648230>"
# Shown instead of the pulsing dot at halftime, when play is stopped.
HALFTIME_EMOJI = "⏸️"
# The stats card's grid. REB is the embed's TRB; TS% is worked out from PTS, FGA and FTA.
CARD_ROWS = [["PTS", "REB", "AST", "STL", "BLK", "TOV"],
             ["GP", "GS", "MIN", "OREB", "DREB", "PF"],
             ["FGM", "FGA", "FG%", "3PM", "3PA", "3P%"],
             ["FTM", "FTA", "FT%", "TS%"]]
CARD_PERCENTAGES = {"FG%": "FG_PCT", "3P%": "FG3_PCT", "FT%": "FT_PCT"}

class NBA(commands.Cog):
  def __init__(self, client):
    self.client = client
    self.logos = self.get_logos()

  #-----Functions
  def get_logos(self):
    with open("resources/logos.json", "r") as logos_file:
      logos = json.load(logos_file)
      return logos

  def get_name_loop(self, name):
    new_name = ""
    for i in range(len(name)):
      new_name += name[i]
      if i + 1 < len(name):
        new_name += " "
    return new_name
    
  def get_player(self, name):
    player = []
    
    if len(players.find_players_by_first_name(name)) == 1:
      player = players.find_players_by_first_name(name)[0]
    elif len(players.find_players_by_last_name(name)) == 1:
      player = players.find_players_by_last_name(name)[0]
    else:
      this_player = players.find_players_by_full_name(name)
      if len(this_player) == 1 or len(this_player) == 2:
        player = this_player[0]
  
    return player
  
  def get_team(self, name):
    team = []
  
    if len(teams.find_teams_by_full_name(name)) == 1:
      team = teams.find_teams_by_full_name(name)[0]
    elif len(teams.find_teams_by_nickname(name)) == 1:
      team = teams.find_teams_by_nickname(name)[0]
    elif teams.find_team_by_abbreviation(name):
      team = teams.find_team_by_abbreviation(name)
  
    return team
  
  def name_ends_with_s(self, name):
    if name.endswith("s"):
      name = name + "'"
    else:
      name = name + "'s"
  
    return name
  
  def team_info(self, id, team_name, tricode, info):
    def check_none_team(info):
      if info != None and info != "":
        str1 = "**" + info + "**"
      else:
        str1 = "**" + "N/A" + "**"
      
      return str1
    
    if info == "Home" or info == "Away":
      stands = leaguestandings.LeagueStandings(timeout=STATS_TIMEOUT, proxy=STATS_PROXY).get_dict()["resultSets"][0]["rowSet"]

      for stand in stands:
        if id in stand:
          if info == "Home":
            record = stand[17].strip().split("-", 1)
          elif info == "Away":
            record = stand[18].strip().split("-", 1)
          record = record[0] + " - " + record[1]
          break

      embed = discord.Embed(title=check_none_team(record), description="***" + self.logos[tricode] + " " + self.name_ends_with_s(team_name) + " " + info + " Record***", color=0x76C4AE)
    else:
      team = teamdetails.TeamDetails(team_id=id, timeout=STATS_TIMEOUT, proxy=STATS_PROXY).get_dict()["resultSets"][0]["rowSet"][0]
      embed = discord.Embed(description= self.logos[tricode] + " ***" + self.name_ends_with_s(team_name) + " " + info + "***", color = 0x87CEEB)
      
      if info == "Arena":
        embed.title = check_none_team(team[5])
      elif info == "Owner":
        embed.title = check_none_team(team[7])
      elif info == "General Manager":
        embed.title = check_none_team(team[8])
      elif info == "Head Coach":
        embed.title = check_none_team(team[9])
    
    return embed

  def stats_texts(self, gs, gp, games_played, stats_dict):
    """Each stat as the embed and the card show it: per game, or "N/A" when the NBA didn't
    track it then. games_played (from less_than_1981) says how many games to divide by for stats
    only tracked in some of a career's seasons (e.g. steals from 1973-74 on)."""
    def average(stat, key=None):
      if key in games_played:
        games = games_played[key]
      elif stats_dict[stat] is None:
        return "N/A"
      else:
        games = gp
      return str(Decimal(stats_dict[stat]/games).quantize(Decimal("0.0"), rounding=ROUND_HALF_UP))

    if gs > 0:
      games_started = str(gs)
    else:
      games_started = "N/A" if stats_dict["GS"] is None else str(stats_dict["GS"])

    return {
      "GP": str(gp), "GS": games_started, "MIN": average("MIN", "mins"),
      "PTS": average("PTS"), "TRB": average("REB", "rebounds"), "AST": average("AST"),
      "STL": average("STL", "oreb_dreb_stl_blk"), "TOV": average("TOV", "tov"), "PF": average("PF"),
      "BLK": average("BLK", "oreb_dreb_stl_blk"), "OREB": average("OREB", "oreb_dreb_stl_blk"),
      "DREB": average("DREB", "oreb_dreb_stl_blk"),
      "FGM": average("FGM"), "FGA": average("FGA"), "FG%": str(stats_dict["FG_PCT"]),
      "3PM": average("FG3M", "3p_3pa_3pct"), "3PA": average("FG3A", "3p_3pa_3pct"),
      "3P%": "N/A" if stats_dict["FG3_PCT"] is None else str(stats_dict["FG3_PCT"]),
      "FTM": average("FTM"), "FTA": average("FTA"), "FT%": str(stats_dict["FT_PCT"]),
    }

  def create_stats_embed(self, gs, gp, games_played, stats_dict, embed):
    texts = self.stats_texts(gs, gp, games_played, stats_dict)
    for labels in (("GP", "GS", "MIN"), ("PTS", "TRB", "AST"), ("STL", "TOV", "PF"),
                   ("BLK", "OREB", "DREB"), ("FGM", "FGA", "FG%"), ("3PM", "3PA", "3P%"),
                   ("FTM", "FTA", "FT%")):
      embed.add_field(name="", value="".join("***" + label + ": " + texts[label] + "***\n" for label in labels),
                      inline=True)
    return embed

  def card_data(self, player, gs, games_played, stats_dict, subtitle, season=None, playoffs=False, teams=(),
                color_team=None):
    """What the stats card needs, from the same numbers as the embed. season is None for
    career cards, which get no green/red (a career spans eras); color_team is whose colors
    the card takes (the last team if None)."""
    texts = self.stats_texts(gs, stats_dict["GP"], games_played, stats_dict)
    texts["REB"] = texts["TRB"]
    percentages = {label: None if stats_dict[key] is None else 100 * stats_dict[key]
                   for label, key in CARD_PERCENTAGES.items()}
    if None in (stats_dict["PTS"], stats_dict["FGA"], stats_dict["FTA"]):
      percentages["TS%"] = None
    else:
      percentages["TS%"] = league_averages.true_shooting(stats_dict["PTS"], stats_dict["FGA"], stats_dict["FTA"])
    for label, value in percentages.items():
      texts[label] = "N/A" if value is None else f"{value:.1f}"
    return {"name": player["full_name"], "player_id": player["id"], "subtitle": subtitle,
            "season": season, "playoffs": playoffs, "teams": list(teams), "color_team": color_team, "texts": texts,
            "percentages": percentages,
            "totals": {key: stats_dict[key] for key in ("FGA", "FG3A", "FTA")}}

  def draw_card(self, card):
    """The card as PNG bytes. Blocking (downloads): run it in a worker thread."""
    averages = None
    if card["season"] is not None:
      averages = league_averages.league_averages(card["season"], card["playoffs"], STATS_TIMEOUT, STATS_PROXY)
    rows = [[(label, card["texts"][label],
              league_averages.tone(label, card["percentages"].get(label), averages, card["totals"]))
             for label in row] for row in CARD_ROWS]
    logos = [stat_card.fetch_logo(self.logos[team]) if team in self.logos else None for team in card["teams"]]
    return stat_card.render_card(card["name"], card["subtitle"], rows, card["teams"], logos,
                                 stat_card.fetch_headshot(card["player_id"]), card["color_team"],
                                 strip_if_crowded=card["season"] is None)

  def career_teams(self, player_seasons):
    """A career's teams in the order he first played for them, and the one he played the most
    games for. Season rows: [4] is the team code ("TOT" sums a traded season), [6] games played."""
    games = {}
    for row in player_seasons:
      if row[4] != "TOT":
        games[row[4]] = games.get(row[4], 0) + row[6]
    return list(games), max(games, key=games.get)

  async def send_stats(self, ctx, result):
    """Sends a stats lookup's result: a message, an embed ($seasons), or (embed, card data).
    The card goes out if CP3 can attach files in this channel; otherwise, or if the card
    fails, the text embed does."""
    if isinstance(result, str):
      await ctx.send(result)
      return
    if isinstance(result, discord.Embed):
      await ctx.send(embed=result)
      return
    embed, card = result
    if ctx.channel.permissions_for(ctx.me).attach_files:
      try:
        async with typing_indicator(ctx):
          png = await asyncio.to_thread(self.draw_card, card)
        await ctx.send(file=discord.File(io.BytesIO(png), filename="stats.png"))
        return
      except Exception:
        log.exception("Stats card for %s failed; sending the text embed instead", card["name"])
    await ctx.send(embed=embed)

  def less_than_1981(self, first_season, player_seasons):
    games_played = {}
    gs = 0
    
    if first_season < 1981:
      traded_seasons = {row[1] for row in player_seasons if row[4] == "TOT"}

      for i in range(len(player_seasons)):
        if player_seasons[i][1] in traded_seasons and player_seasons[i][4] != "TOT":
          continue  # this season is already counted through its TOT row
        season = int(player_seasons[i][1].split("-", 1)[0])
  
        def add_games_played(stat):
          if stat not in games_played:
            games_played[stat] = player_seasons[i][6]
          else:
            games_played[stat] = games_played[stat] + player_seasons[i][6]
              
        if season >= 1979:
          add_games_played("3p_3pa_3pct")
          add_games_played("tov")
          add_games_played("oreb_dreb_stl_blk")
          add_games_played("mins")
          add_games_played("rebounds")
        elif season >= 1977:
          add_games_played("tov")
          add_games_played("oreb_dreb_stl_blk")
          add_games_played("mins")
          add_games_played("rebounds")
        elif season >= 1973:
          add_games_played("oreb_dreb_stl_blk")
          add_games_played("mins")
          add_games_played("rebounds")
        elif season >= 1951:
          add_games_played("mins")
          add_games_played("rebounds")
        elif season >= 1950:
          add_games_played("rebounds")
  
        if player_seasons[i][7] != None:
          gs += player_seasons[i][7]

    return games_played, gs
  
  def calculate_career_stats(self, player, type, with_card=False):
    player_name = player["full_name"]
    player_id = player["id"]
    player_stats = playerprofilev2.PlayerProfileV2(player_id=player_id, timeout=STATS_TIMEOUT, proxy=STATS_PROXY).get_dict()["resultSets"]

    if type == "seasons" or type == "postseasons":
      def seasons_loop(type):
        seasons_played = 0
        season_checker = []

        def find_season(type):
          for i in range(len(player_stats)):
            if player_stats[i]["name"] == type:
              return player_stats[i]["rowSet"]
        
        if type == "seasons":
          embed = discord.Embed(title="**" + self.name_ends_with_s(player_name) + " Seasons Played:**", description="", color=0x3A5311)
          seasons = find_season("SeasonTotalsRegularSeason")
          end = "Seasons"
        elif type == "postseasons":
          embed = discord.Embed(title="**" + self.name_ends_with_s(player_name) + " Post Seasons Played:**", description="", color=0x028A0F)
          seasons = find_season("SeasonTotalsPostSeason")
          end = "Post Seasons"

        for i in range(len(seasons)):
          if seasons[i][1] not in season_checker:
            seasons_played += 1
            embed.description += "***__" + seasons[i][1] + "__ "
            if seasons[i][4] in self.logos:
              team = self.logos[seasons[i][4]] + " " + seasons[i][4]
            else:
              team = seasons[i][4]
            if i != len(seasons) - 1:
              j = i + 1
              while j < len(seasons) and seasons[j][1] == seasons[i][1]:
                if seasons[j][4] != "TOT":
                  if seasons[j][4] in self.logos:
                    team += ", " + self.logos[seasons[j][4]] + " " + seasons[j][4]
                  else:
                    team += ", " + seasons[j][4]
                j += 1
            embed.description += team + " | `Age: " + str(seasons[i][5]).split(".", 1)[0] + "`***\n\n"
            season_checker.append(seasons[i][1])
            
        embed.set_footer(text="Total " + end + " Played: " + str(seasons_played))
        return embed
          
      embed = seasons_loop(type)
    else:
      headers = []
      stats = []
      
      def stats_loop(season_totals, type):
        seasons = []
        stats = []
        headers = []
        for s in player_stats:
          if s["name"] == season_totals:
            seasons = s["rowSet"]
          if s["name"] == type:
            if s["rowSet"]:  # empty when the player has no games of this kind
              if type.startswith("Season"):
                stats = s["rowSet"][-1]
              else:
                stats = s["rowSet"][0]
            headers = s["headers"]
            break
        return seasons, stats, headers
    
      if type == "regular":
        player_seasons, stats, headers = stats_loop("SeasonTotalsRegularSeason", "CareerTotalsRegularSeason")
        if stats == []:
          return "**" + player_name + " has not played in an NBA regular season.**"
        first_season = int(player_seasons[0][1].split("-", 1)[0])
        embed_header = "Career Stats:"
        embed_color = 0xC0C0C0
      elif type == "post":
        player_seasons, stats, headers = stats_loop("SeasonTotalsPostSeason", "CareerTotalsPostSeason")
        if stats == []:
          return "**" + player_name + " has not played in the playoffs.**"
        first_season = int(player_seasons[0][1].split("-", 1)[0])
        embed_header = "Career Playoff Stats:"
        embed_color = 0xFFD700
      else:
        year = str(SeasonYear.default) + "-" + str(SeasonYear.default + 1)[-2:]
  
        if player["is_active"] == True:
          if type == "seasonRegular":
            player_seasons, stats, headers = stats_loop("SeasonTotalsRegularSeason", "SeasonTotalsRegularSeason")
            embed_header = year + " Season Stats:"
            embed_color = 0xB76E79
          elif type == "seasonPost":
            player_seasons, stats, headers = stats_loop("SeasonTotalsPostSeason", "SeasonTotalsPostSeason")
            embed_header = year + " Playoff Stats:"
            embed_color = 0x528AAE

            if stats == []:
              return "**" + player_name + " has never played in the playoffs.**"
            if stats[1] != year:
              return "**Either the " + year + " playoffs have not yet started, or " +  player_name + " has not played in playoffs.**"
          first_season = int(player_seasons[0][1].split("-", 1)[0])
        else:
          if type == "seasonRegular":
            err = " season."
          else:
            err = " playoffs."
          return "**" + player_name + " has not played in the " + year + err + "**"
        
      stats_dict = {}
      games_played, gs = self.less_than_1981(first_season, player_seasons)
               
      for i in range(len(stats)):
        stats_dict[headers[i]] = stats[i]
    
      embed = discord.Embed(title="**" + self.name_ends_with_s(player_name) + " " + embed_header + "**", description="", color=embed_color)
      embed = self.create_stats_embed(gs, stats_dict["GP"], games_played, stats_dict, embed)
      if with_card:
        if type in ("regular", "post"):     # career: every team, no green/red (no one season to compare)
          teams, most_games = self.career_teams(player_seasons)
          card = self.card_data(player, gs, games_played, stats_dict,
                                "Career Playoffs" if type == "post" else "Career Regular Season",
                                teams=teams, color_team=most_games)
        else:                                # this season
          playoffs = type == "seasonPost"
          teams = [row[4] for row in player_seasons if row[1] == year and row[4] != "TOT"]
          card = self.card_data(player, gs, games_played, stats_dict,
                                year + (" Playoffs" if playoffs else " Regular Season"), year, playoffs, teams)
        return embed, card
    
    return embed

  def get_specific_stats(self, player, type, season, with_card=False):
    player_name = player["full_name"]
    player_id = player["id"]
    player_stats = playerprofilev2.PlayerProfileV2(player_id=player_id, timeout=STATS_TIMEOUT, proxy=STATS_PROXY).get_dict()["resultSets"]

    def get_seasons(type):
      if type == "regular":
        name = "SeasonTotalsRegularSeason"
      elif type == "post":
        name = "SeasonTotalsPostSeason"

      for i in range(len(player_stats)):
        if player_stats[i]["name"] == name:
          return player_stats[i]["headers"], player_stats[i]["rowSet"]

    if type == "regular":
      headers, seasons = get_seasons("regular")
      embed_header = season + " Season Stats:**"
      embed_color = 0x6497B1
      err = "season."
    elif type == "post":
      headers, seasons = get_seasons("post")
      embed_header = season + " Playoff Stats:**"
      embed_color = 0xFF77AA
      err = "playoffs."

    stats = []

    matches = [row for row in seasons if row[1] == season]
    totals = [row for row in matches if row[4] == "TOT"]
    if totals:
      stats = totals[0]   # traded that season (any number of teams): use the combined row
    elif matches:
      stats = matches[0]  # one team: its only row

    if stats != []:
      first_season = int(seasons[0][1].split("-", 1)[0])
      stats_dict = {}
      games_played, gs = self.less_than_1981(first_season, [stats])

      for i in range(len(stats)):
        stats_dict[headers[i]] = stats[i]

      embed = discord.Embed(title="**" + self.name_ends_with_s(player_name) + " " + embed_header, description="", color=embed_color)
      embed = self.create_stats_embed(gs, stats_dict["GP"], games_played, stats_dict, embed)
      if with_card:
        playoffs = type == "post"
        teams = [row[4] for row in matches if row[4] != "TOT"]
        subtitle = season + (" Playoffs" if playoffs else " Regular Season")
        return embed, self.card_data(player, gs, games_played, stats_dict, subtitle, season, playoffs, teams)
      return embed

    return "**" + player_name + " did not play in the " + season + " " + err + "**"

  async def run_stats(self, ctx, func, *args):
    """Runs a stats.nba.com lookup in a background thread, so a slow or blocked request
    can't freeze the bot. Returns its result, or None after telling the user it failed."""
    try:
      async with typing_indicator(ctx):  # "CP3 is typing..." while we wait on stats.nba.com
        try:
          return await asyncio.to_thread(func, *args)
        except (json.JSONDecodeError, requests.exceptions.ConnectionError) as error:
          if not worth_retrying(error):
            raise
          log.info("%s from stats.nba.com in %s; trying once more", type(error).__name__, func.__name__)
          await asyncio.sleep(STATS_RETRY_PAUSE)
          return await asyncio.to_thread(func, *args)
    except (requests.exceptions.RequestException, json.JSONDecodeError) as error:  # timed out, refused, failed twice
      log.warning("stats.nba.com request failed in %s: %s", func.__name__, error)
      await ctx.send(STATS_UNAVAILABLE)
      return None

  async def leaders_helper(self, ctx, data_header, print_header):
    embed = await self.run_stats(ctx, self.nba_leaders, data_header, print_header)
    if embed is not None:
      await ctx.send(embed=embed)

  def nba_leaders(self, data_header, print_header):
    leaders = alltimeleadersgrids.AllTimeLeadersGrids(timeout=STATS_TIMEOUT, proxy=STATS_PROXY)
    leaders_set = leaders.get_dict()["resultSets"]
    temp = ""
    
    for s in leaders_set:
      if s['name'] == data_header:
        leaders_list = s["rowSet"]
        for l in leaders_list:
          temp +=  "***" + str(l[3]) + ". " + l[1] + " - `" + str(l[2]) + "`***\n"
        embed = discord.Embed(title="**" + print_header + ":**", description=temp, color=0x008080)
        return embed
        
  def nba_standings(self, data_conference, header_conference):
    stands = leaguestandings.LeagueStandings(timeout=STATS_TIMEOUT, proxy=STATS_PROXY).get_dict()["resultSets"][0]["rowSet"]
    position = 1
    result_str = ""
    
    for stand in stands:
      if stand[5] == data_conference:
        team_tricode = teams.find_team_name_by_id(stand[2])["abbreviation"]
        team_name = stand[4]
        result_str +=  "***" + str(position) + ". " + self.logos[team_tricode] + " " + team_name + " `(" + stand[16] + ")`***\n"
        position += 1
    
    embed = discord.Embed(title="**" + header_conference + " Conference Standings:**", description=result_str, color=0x7851a9)
    return embed
  
  def live_status(self, status):
    """How a game in progress shows its status: "Q3: 5:12", "Q4: 0:45.2", "Start of 1st Qtr", "Halftime".
    Shared by $games, live scores and $box."""
    status = status.strip()
    if "Half" in status:
      return "Halftime"
    if "Tipoff" in status:
      return "Tipoff"
    if "Qtr" in status:          # the NBA sends readable text like "Start of 1st Qtr" or "End of 3rd Qtr"
      return status
    if status.upper().startswith("END "):   # ...or short text like "END Q3"
      return "End of " + status.split(" ", 1)[1]   # -> "End of Q3"
    period, clock = status.split(" ", 1)
    clock = clock.strip()
    if clock.startswith(":"):    # under a minute the NBA sends ":58.7" (no leading 0)
      clock = "0" + clock
    return period + ": " + clock

  def nba_games(self, header, games):
    logo = lambda team: self.logos.get(team, "")   # a team missing from logos.json shows without a logo
    current_games = ""
    scheduled_games = ""
    finished_games = ""

    def check_if_series(series):
      if series:
        return "\n***`" + series + "`***\n\n"
      return "\n\n"
  
    for i in range(len(games)):
      status = games[i]["gameStatusText"]
      series_score = games[i]["seriesText"]
      away_team = games[i]["awayTeam"]["teamTricode"]
      home_team = games[i]["homeTeam"]["teamTricode"]
      away_team_score = games[i]["awayTeam"]["score"]
      home_team_score = games[i]["homeTeam"]["score"]
  
      if "ET" in status:
        scheduled_games += "***" + logo(away_team) + " " + away_team + "  @  " + home_team +  " " + logo(home_team) + " | `" + status + "`***"
        scheduled_games += check_if_series(series_score)
      elif "Final" in status:
        if away_team_score > home_team_score:
           finished_games += logo(away_team) + " __***" + away_team + " " + str(away_team_score) + "***__*** - " + str(home_team_score) + " " + home_team + " " + logo(home_team) + " | `Final`***"
        else:
          finished_games += logo(away_team) + " ***" + away_team + " " + str(away_team_score) + " - ***__***" + str(home_team_score) + " " + home_team + "***__ " + logo(home_team) + " ***| `Final`***"
        finished_games += check_if_series(series_score)
      else:
        # Halftime: play is stopped, so show a pause sign instead of the pulsing dot
        marker = HALFTIME_EMOJI if "Half" in status else LIVE_EMOJI
        current_games +=  marker + " ***" + logo(away_team) + " " + away_team + " " + str(away_team_score) + " - " + str(home_team_score) + " " + home_team + " " + logo(home_team) + " "
        
        current_games += " | `" + self.live_status(status) + "`***"

        current_games += check_if_series(series_score)
    
    embed = discord.Embed(title="**NBA Games on " + header + ":**", color=0xFF5733)
    embed.description = current_games + scheduled_games + finished_games

    return embed
  
  @commands.command()
  @commands.bot_has_permissions(send_messages=True, embed_links=True)
  async def points(self, ctx):
    """Shows the top 10 point leaders in the NBA."""
    
    await self.leaders_helper(ctx, "PTSLeaders", "Point Leaders")

  @commands.command()
  @commands.bot_has_permissions(send_messages=True, embed_links=True)
  async def rebounds(self, ctx):
    """Shows the top 10 rebound leaders in the NBA."""
    
    await self.leaders_helper(ctx, "REBLeaders", "Rebound Leaders")

  @commands.command()
  @commands.bot_has_permissions(send_messages=True, embed_links=True)
  async def assists(self, ctx):
    """Shows the top 10 assist leaders in the NBA."""
    
    await self.leaders_helper(ctx, "ASTLeaders", "Assist Leaders")

  @commands.command()
  @commands.bot_has_permissions(send_messages=True, embed_links=True)
  async def blocks(self, ctx):
    """Shows the top 10 block leaders in the NBA."""
    
    await self.leaders_helper(ctx, "BLKLeaders", "Block Leaders")

  @commands.command()
  @commands.bot_has_permissions(send_messages=True, embed_links=True)
  async def steals(self, ctx):
    """Shows the top 10 steal leaders in the NBA."""
    
    await self.leaders_helper(ctx, "STLLeaders", "Steal Leaders")

  @commands.command(aliases=["tovs"])
  @commands.bot_has_permissions(send_messages=True, embed_links=True)
  async def turnovers(self, ctx):
    """Shows the top 10 turnover leaders in the NBA."""
    
    await self.leaders_helper(ctx, "TOVLeaders", "Turnover Leaders")

  @commands.command(aliases=["3s"])
  @commands.bot_has_permissions(send_messages=True, embed_links=True)
  async def threes(self, ctx):
    """Shows the top 10 threes made leaders in the NBA."""
    
    await self.leaders_helper(ctx, "FG3MLeaders", "Three Leaders")

  @commands.command(aliases=["orebs"])
  @commands.bot_has_permissions(send_messages=True, embed_links=True)
  async def orebounds(self, ctx):
    """Shows the top 10 offensive rebound leaders in the NBA."""
    
    await self.leaders_helper(ctx, "OREBLeaders", "Offensive Rebound Leaders")

  @commands.command(aliases=["drebs"])
  @commands.bot_has_permissions(send_messages=True, embed_links=True)
  async def drebounds(self, ctx):
    """Shows the top 10 defensive rebound leaders in the NBA."""
    
    await self.leaders_helper(ctx, "DREBLeaders", "Defensive Rebound Leaders")

  @commands.command(aliases=["fts"])
  @commands.bot_has_permissions(send_messages=True, embed_links=True)
  async def freethrows(self, ctx):
    """Shows the top 10 freethrows made leaders in the NBA."""
    
    await self.leaders_helper(ctx, "FTMLeaders", "Free Throw Leaders")

  async def standings_helper(self, ctx, data_header, output_header):
    try:
      embed = await self.run_stats(ctx, self.nba_standings, data_header, output_header)
      if embed is not None:
        await ctx.send(embed=embed)
    except Exception:
      log.exception("standings failed for %s", data_header)
      await ctx.send("**No standings to display at the moment.**")

  @commands.command(aliases=["western", "westernconference", "westconference"])
  @commands.bot_has_permissions(send_messages=True, embed_links=True)
  async def west(self, ctx):
    """Shows the Western Conference standings in the NBA."""
    
    await self.standings_helper(ctx, "West", "Western")

  @commands.command(aliases=["eastern", "easternconference", "eastconference"])
  @commands.bot_has_permissions(send_messages=True, embed_links=True)
  async def east(self, ctx):
    """Shows the Eastern Conference standings in the NBA."""
    
    await self.standings_helper(ctx, "East", "Eastern")

  async def team_info_helper(self, ctx, name, mode):
    if len(name) >= 1 and len(name) <= 5:
      input_name = self.get_name_loop(name)
      team = self.get_team(input_name)

      if team != []:
          embed = await self.run_stats(ctx, self.team_info, team["id"], team["full_name"], team["abbreviation"], mode)
          if embed is not None:
            await ctx.send(embed=embed)
      else:
        await ctx.send("**Team not found.**")
    else:
      await ctx.send("**Invalid input.**")

  @commands.command()
  @commands.bot_has_permissions(send_messages=True, embed_links=True)
  async def arena(self, ctx, *name):
    """Shows the arena of the specified team in the NBA."""
    
    await self.team_info_helper(ctx, name, "Arena")

  @commands.command(aliases=["headcoach"])
  @commands.bot_has_permissions(send_messages=True, embed_links=True)
  async def coach(self, ctx, *name):
    """Shows the Head Coach of the specified team in the NBA."""
    
    await self.team_info_helper(ctx, name, "Head Coach")

  @commands.command(aliases=["generalmanager"])
  @commands.bot_has_permissions(send_messages=True, embed_links=True)
  async def gm(self, ctx, *name):
    """Shows the General Manager of the specified team."""
    
    await self.team_info_helper(ctx, name, "General Manager")

  @commands.command()
  @commands.bot_has_permissions(send_messages=True, embed_links=True)
  async def owner(self, ctx, *name):
    """Shows the owner of the specified team in the NBA."""
    
    await self.team_info_helper(ctx, name, "Owner")

  async def stats_helper(self, ctx, name, mode):
    if len(name) >= 1 and len(name) <= 5:
      input_name = self.get_name_loop(name)
      player = self.get_player(input_name)

      if player != []:
          result = await self.run_stats(ctx, self.calculate_career_stats, player, mode, True)
          if result is not None:
            await self.send_stats(ctx, result)
      else:
        await ctx.send("**Player not found.**")
    else:
      await ctx.send("**Input only allows for first name, last name, or first name and last name.**")

  @commands.command(aliases=["careerstats", "cs"])
  @commands.bot_has_permissions(send_messages=True, embed_links=True)
  async def cstats(self, ctx, *name):
    """Shows the specified NBA player's career stats."""
    
    await self.stats_helper(ctx, name, "regular")

  @commands.command(aliases=["careerstatspost", "csp"])
  @commands.bot_has_permissions(send_messages=True, embed_links=True)
  async def cstatspost(self, ctx, *name):
    """Shows the specified NBA player's career postseason stats."""
    
    await self.stats_helper(ctx, name, "post")

  @commands.command(aliases=["s"])
  @commands.bot_has_permissions(send_messages=True, embed_links=True)
  async def stats(self, ctx, *name):
    """Shows the specified NBA player's stats in the current season."""
    
    await self.stats_helper(ctx, name, "seasonRegular")

  @commands.command(aliases=["sp"])
  @commands.bot_has_permissions(send_messages=True, embed_links=True)
  async def statspost(self, ctx, *name):
    """Shows the specified NBA player's stats in the current postseason."""
    
    await self.stats_helper(ctx, name, "seasonPost")

  @commands.command()
  @commands.bot_has_permissions(send_messages=True, embed_links=True)
  async def seasons(self, ctx, *name):
    """Shows the seasons that the specified NBA player played in."""
    
    await self.stats_helper(ctx, name, "seasons")

  @commands.command(aliases=["seasonspost"])
  @commands.bot_has_permissions(send_messages=True, embed_links=True)
  async def postseasons(self, ctx, *name):
    """Shows the postseasons that the specified NBA player played in."""
    
    await self.stats_helper(ctx, name, "postseasons")

  @commands.command(aliases=["home"])
  @commands.bot_has_permissions(send_messages=True, embed_links=True)
  async def homerecord(self, ctx, *name):
    """Shows the specified NBA team's home record."""
    
    await self.team_info_helper(ctx, name, "Home")

  @commands.command(aliases=["away", "road", "roadrecord"])
  @commands.bot_has_permissions(send_messages=True, embed_links=True)
  async def awayrecord(self, ctx, *name):
    """Shows the specified NBA team's away record."""
    
    await self.team_info_helper(ctx, name, "Away")

  @commands.command(aliases=["seasonstats", "ss"])
  @commands.bot_has_permissions(send_messages=True, embed_links=True)
  async def sstats(self, ctx, *info):
    """Shows the specified NBA player's stats in the specified season."""
    
    await self.sstats_helper(ctx, info, "regular")

  @commands.command(aliases=["seasonstatspost", "ssp"])
  @commands.bot_has_permissions(send_messages=True, embed_links=True)
  async def sstatspost(self, ctx, *info):
    """Shows the specified NBA player's stats in the specified postseason."""
    
    await self.sstats_helper(ctx, info, "post")

  async def sstats_helper(self, ctx, info, mode):
    
    async def helper(ctx, season):
      player = self.get_name_loop(info[0:len(info) - 1])
      player = self.get_player(player)

      if player != []:
        result = await self.run_stats(ctx, self.get_specific_stats, player, mode, season, True)
        if result is not None:
          await self.send_stats(ctx, result)
      else:
        await ctx.send("**Player not found.**")
      
    if len(info) >= 2 and len(info) <= 6:
      season = info[len(info) - 1]
      if "-" in season:
        season_check = season.split("-", 1)
        if season_check[0].isdigit() and season_check[1].isdigit():
          await helper(ctx, season)
        else:
          await ctx.send("**Did not enter a season.**")
      else:
        if season.isdigit():
          season = str(season) + "-" + str(int(season)+1)[-2:]
          await helper(ctx, season)
        else:
          await ctx.send("**Did not enter a season.**")
    else:
      await ctx.send("**Invalid input.**")

  @commands.command()
  @commands.bot_has_permissions(send_messages=True, embed_links=True)
  async def games(self, ctx):
    """ Shows NBA Games.
    
    This function will show the NBA games that are going to be played on the current day.
    Note: NBA games get changed at 12:00 pm EST.
    """
    
    try:
      this_scoreboard = scoreboard.ScoreBoard()
      game_date = this_scoreboard.get_dict()["scoreboard"]["gameDate"]
      games = this_scoreboard.games.get_dict()
  
      if games:
        def starts_with_zero(date):
          if date[0] == "0":
            return date[1]
          else:
            return date
            
        game_date = game_date.split("-")
        game_date[1] = starts_with_zero(game_date[1])
        game_date[2] = starts_with_zero(game_date[2])
        game_date[1] = calendar.month_name[int(game_date[1])]
        game_date = game_date[1] + " " + game_date[2] + ", " + game_date[0]
        embed = self.nba_games(game_date, games)
        await ctx.send(embed=embed)
      else:
        await ctx.send("**No games to display at the moment.**")
    except Exception:
      log.exception("$games failed")
      await ctx.send("**No games to display at the moment.**")
    
async def setup(client):
  await client.add_cog(NBA(client))