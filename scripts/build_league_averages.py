"""One-time script: builds resources/league_averages.json, the league-average shooting for
seasons before 1996-97 (stats.nba.com's league-wide team stats start in 1996-97).

It adds up every player's season totals from stats.nba.com's league leaders list (all players,
not just leaders). Team totals don't work for this: before 1983-84 the NBA's team stats are
missing field goal attempts (Boston 1979-80 shows 0 FGA). Past seasons never change, so this
only needs running once. Run it from home, with no proxy:

  .venv/bin/python scripts/build_league_averages.py

About 104 stats.nba.com calls (52 seasons x regular season and playoffs), one every 0.6 s.
"""
import json
import time
import warnings

import requests
from nba_api.stats.endpoints import leagueleaders

OUTPUT = "resources/league_averages.json"
FIRST_SEASON, LAST_SEASON = 1946, 1995   # 1946-47 to 1995-96; from 1996-97 the bot asks live
CHECK_SEASONS = [1996, 1997]   # also built, to compare with the bot's live method (not saved)
PAUSE = 0.6               # seconds between calls, to go easy on stats.nba.com
TIMEOUT = 30
RETRIES = 3               # stats.nba.com now and then sends an empty reply; try again

# nba_api marks LeagueLeaders as deprecated, but it still answers for every season we need.
warnings.filterwarnings("ignore", category=DeprecationWarning)


def season_name(year):
  return f"{year}-{str(year + 1)[-2:]}"   # 1979 -> "1979-80"


def player_totals(season, season_type):
  """Every player's totals for one season: (headers, rows)."""
  for attempt in range(1, RETRIES + 1):
    try:
      result = leagueleaders.LeagueLeaders(
        season=season, season_type_all_star=season_type, per_mode48="Totals",
        stat_category_abbreviation="PTS", scope="S", timeout=TIMEOUT).get_dict()["resultSet"]
      return result["headers"], result["rowSet"]
    except (ValueError, KeyError, requests.exceptions.RequestException):
      if attempt == RETRIES:
        raise
      time.sleep(5 * attempt)


def league_season(headers, rows):
  """League averages from every player's totals. A stat is left out when nobody has it
  (no 3-pointers before 1979-80) or the season has no data."""
  total = {name: sum(row[headers.index(name)] or 0 for row in rows)
           for name in ("FGM", "FGA", "FG3M", "FG3A", "FTM", "FTA", "PTS")}
  def percentage(made, attempts):
    return round(100 * total[made] / total[attempts], 2) if total[attempts] else None
  ts_attempts = 2 * (total["FGA"] + 0.44 * total["FTA"])
  averages = {"FG%": percentage("FGM", "FGA"), "3P%": percentage("FG3M", "FG3A"),
              "FT%": percentage("FTM", "FTA"),
              "TS%": round(100 * total["PTS"] / ts_attempts, 2) if total["FGA"] and total["FTA"] else None}
  return {stat: value for stat, value in averages.items() if value is not None}


def main():
  output, checks, empty = {"regular": {}, "playoffs": {}}, {}, []
  for season_type, key in (("Regular Season", "regular"), ("Playoffs", "playoffs")):
    for year in list(range(FIRST_SEASON, LAST_SEASON + 1)) + CHECK_SEASONS:
      season = season_name(year)
      averages = league_season(*player_totals(season, season_type))
      time.sleep(PAUSE)
      if not averages:
        empty.append(f"{season} {key}")
      elif year in CHECK_SEASONS:
        checks[f"{season} {key}"] = averages
      else:
        output[key][season] = averages
    print(key, len(output[key]), "seasons")

  print("No data (no colors on these cards):", ", ".join(empty) or "none")
  print("For comparing with the live method:", json.dumps(checks, indent=1))
  with open(OUTPUT, "w") as f:
    json.dump(output, f, indent=1, sort_keys=True)
  print("Wrote", OUTPUT)


if __name__ == "__main__":
  main()
