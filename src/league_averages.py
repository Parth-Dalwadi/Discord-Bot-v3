"""League-average shooting for a season, so stats cards can color a player's percentages.

From 1996-97 on, the NBA gives every team's totals in one stats.nba.com call (through the
proxy), and the league average comes from adding them up. Older seasons come from a table
built once by scripts/build_league_averages.py (1951-52 to 1995-96; the NBA has no shooting
data for 1946-51, so those cards get no colors).
"""
import functools
import json
import logging
import time

from nba_api.stats.endpoints import leaguedashteamstats
from nba_api.stats.library.parameters import SeasonYear

log = logging.getLogger(__name__)

FIRST_SEASON = 1996           # stats.nba.com has no team totals before 1996-97
OLD_SEASONS_PATH = "resources/league_averages.json"   # built by scripts/build_league_averages.py
CURRENT_SEASON_TTL = 6 * 60 * 60   # this season's averages change daily; past seasons never do
# A percentage is green or red only when it's at least this far from the league average.
MARGINS = {"FG%": 2.0, "3P%": 2.0, "FT%": 3.0, "TS%": 2.0}
# ...and only with enough attempts to mean something (season totals), so 1-for-1 isn't green.
MIN_ATTEMPTS = {"FG%": ("FGA", 50), "3P%": ("FG3A", 25), "FT%": ("FTA", 25), "TS%": ("FGA", 50)}

_cache = {}   # (season, playoffs) -> (averages or None, time fetched)


def true_shooting(pts, fga, fta):
  """TS%: points per shooting possession, as a percentage."""
  attempts = 2 * (fga + 0.44 * fta)
  return 100 * pts / attempts if attempts else None


def averages_from_teams(headers, rows):
  """League-average FG%, 3P%, FT% and TS% from every team's season totals."""
  if not rows:
    return None
  total = {name: sum(row[headers.index(name)] for row in rows)
           for name in ("FGM", "FGA", "FG3M", "FG3A", "FTM", "FTA", "PTS")}
  return {
    "FG%": 100 * total["FGM"] / total["FGA"],
    "3P%": 100 * total["FG3M"] / total["FG3A"],
    "FT%": 100 * total["FTM"] / total["FTA"],
    "TS%": true_shooting(total["PTS"], total["FGA"], total["FTA"]),
  }


@functools.lru_cache(maxsize=1)   # read the file once
def old_seasons():
  try:
    with open(OLD_SEASONS_PATH) as f:
      return json.load(f)
  except (OSError, ValueError):
    log.warning("Couldn't read %s; older seasons won't have colors", OLD_SEASONS_PATH, exc_info=True)
    return {}


def is_current(season):
  return int(season.split("-", 1)[0]) == SeasonYear.default


def league_averages(season, playoffs, timeout, proxy):
  """{"FG%": 46.1, ...} for a season like "2024-25", or None (no data, too old, or the call
  failed: the card then just has no colors). Blocking: call it from a worker thread."""
  if int(season.split("-", 1)[0]) < FIRST_SEASON:
    return old_seasons().get("playoffs" if playoffs else "regular", {}).get(season)
  key = (season, playoffs)
  if key in _cache:
    averages, fetched = _cache[key]
    if not is_current(season) or time.time() - fetched < CURRENT_SEASON_TTL:
      return averages
  try:
    result = leaguedashteamstats.LeagueDashTeamStats(
      season=season, season_type_all_star="Playoffs" if playoffs else "Regular Season",
      per_mode_detailed="Totals", timeout=timeout, proxy=proxy).get_dict()["resultSets"][0]
    averages = averages_from_teams(result["headers"], result["rowSet"])
  except Exception:
    log.warning("League averages for %s unavailable; the card won't have colors", season, exc_info=True)
    return None                 # not cached, so the next card tries again
  _cache[key] = (averages, time.time())
  return averages


def tone(label, value, averages, totals):
  """"good", "bad" or None for a percentage on the card.

  value: the player's percentage (e.g. 51.2). averages: from league_averages, or None.
  totals: the player's season totals, for the attempts check (e.g. {"FGA": 303, ...}).
  """
  if averages is None or value is None or label not in MARGINS or label not in averages:
    return None                  # e.g. no 3P% average before 3-pointers (1979-80)
  attempts_stat, minimum = MIN_ATTEMPTS[label]
  if (totals.get(attempts_stat) or 0) < minimum:
    return None
  difference = value - averages[label]
  if difference >= MARGINS[label]:
    return "good"
  if difference <= -MARGINS[label]:
    return "bad"
  return None
