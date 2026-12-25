"""Tests for league averages and the green/red coloring of percentages.

stats.nba.com is faked, so nothing touches the network.
"""
import pytest

from src import league_averages as la


HEADERS = ["TEAM_ABBREVIATION", "FGM", "FGA", "FG3M", "FG3A", "FTM", "FTA", "PTS"]
# Two made-up teams: 900/2000 FG, 300/800 3P, 400/500 FT, 2500 points in total.
ROWS = [["AAA", 500, 1000, 200, 500, 250, 300, 1450],
        ["BBB", 400, 1000, 100, 300, 150, 200, 1050]]
AVERAGES = {"FG%": 46.0, "3P%": 36.0, "FT%": 78.0, "TS%": 57.0}


class FakeEndpoint:
  """Stands in for LeagueDashTeamStats and counts the calls."""
  calls = []
  rows = ROWS
  error = None

  def __init__(self, **kwargs):
    FakeEndpoint.calls.append(kwargs)
    if FakeEndpoint.error:
      raise FakeEndpoint.error

  def get_dict(self):
    return {"resultSets": [{"headers": HEADERS, "rowSet": FakeEndpoint.rows}]}


@pytest.fixture(autouse=True)
def fake_nba(monkeypatch):
  la._cache.clear()
  FakeEndpoint.calls, FakeEndpoint.rows, FakeEndpoint.error = [], ROWS, None
  monkeypatch.setattr(la.leaguedashteamstats, "LeagueDashTeamStats", FakeEndpoint)
  monkeypatch.setattr(la.SeasonYear, "default", 2026)
  yield
  la._cache.clear()


def test_averages_add_up_every_team():
  averages = la.averages_from_teams(HEADERS, ROWS)
  assert averages["FG%"] == pytest.approx(45.0)
  assert averages["3P%"] == pytest.approx(37.5)
  assert averages["FT%"] == pytest.approx(80.0)
  assert averages["TS%"] == pytest.approx(100 * 2500 / (2 * (2000 + 0.44 * 500)))


def test_no_teams_means_no_averages():
  assert la.averages_from_teams(HEADERS, []) is None


def test_true_shooting_with_no_attempts():
  assert la.true_shooting(0, 0, 0) is None


def test_seasons_before_1996_97_come_from_the_table(monkeypatch):
  table = {"regular": {"1991-92": {"FG%": 47.25}}, "playoffs": {"1991-92": {"FG%": 46.0}}}
  monkeypatch.setattr(la, "old_seasons", lambda: table)
  assert la.league_averages("1991-92", False, 8, "") == {"FG%": 47.25}
  assert la.league_averages("1991-92", True, 8, "") == {"FG%": 46.0}
  assert la.league_averages("1948-49", False, 8, "") is None   # the NBA has no data for it
  assert FakeEndpoint.calls == []


def test_real_table_covers_1951_52_to_1995_96():
  la.old_seasons.cache_clear()
  table = la.old_seasons()
  for key in ("regular", "playoffs"):
    assert sorted(table[key])[0] == "1951-52" and sorted(table[key])[-1] == "1995-96"
  assert "3P%" not in table["regular"]["1978-79"] and "3P%" in table["regular"]["1979-80"]
  assert 40 < table["regular"]["1961-62"]["FG%"] < 45


def test_unreadable_table_means_no_colors(monkeypatch):
  monkeypatch.setattr(la, "OLD_SEASONS_PATH", "no/such/file.json")
  la.old_seasons.cache_clear()
  assert la.old_seasons() == {}
  la.old_seasons.cache_clear()


def test_no_3_point_average_before_3_pointers():
  assert la.tone("3P%", 50.0, {"FG%": 48.7, "FT%": 75.4}, {"FG3A": 100}) is None


def test_asks_for_playoffs_or_regular_season():
  la.league_averages("2024-25", True, 8, "proxy")
  la.league_averages("2024-25", False, 8, "proxy")
  assert [c["season_type_all_star"] for c in FakeEndpoint.calls] == ["Playoffs", "Regular Season"]
  assert all(c["proxy"] == "proxy" and c["timeout"] == 8 for c in FakeEndpoint.calls)


def test_past_seasons_are_fetched_once(monkeypatch):
  clock = [1000.0]
  monkeypatch.setattr(la.time, "time", lambda: clock[0])
  la.league_averages("2024-25", False, 8, "")
  clock[0] += 30 * 24 * 60 * 60   # a month later
  la.league_averages("2024-25", False, 8, "")
  assert len(FakeEndpoint.calls) == 1


def test_current_season_refreshes_after_6_hours(monkeypatch):
  clock = [1000.0]
  monkeypatch.setattr(la.time, "time", lambda: clock[0])
  la.league_averages("2026-27", False, 8, "")
  clock[0] += la.CURRENT_SEASON_TTL - 1
  la.league_averages("2026-27", False, 8, "")
  assert len(FakeEndpoint.calls) == 1
  clock[0] += 2
  la.league_averages("2026-27", False, 8, "")
  assert len(FakeEndpoint.calls) == 2


def test_a_failed_call_is_not_cached():
  FakeEndpoint.error = TimeoutError()
  assert la.league_averages("2024-25", False, 8, "") is None
  FakeEndpoint.error = None
  assert la.league_averages("2024-25", False, 8, "")["FG%"] == pytest.approx(45.0)
  assert len(FakeEndpoint.calls) == 2


def test_playoffs_not_started_means_no_averages():
  FakeEndpoint.rows = []
  assert la.league_averages("2026-27", True, 8, "") is None


@pytest.mark.parametrize("label, value, expected", [
  ("FG%", 48.0, "good"),     # exactly 2 above
  ("FG%", 47.9, None),
  ("FG%", 44.0, "bad"),      # exactly 2 below
  ("FT%", 80.9, None),       # FT% needs 3
  ("FT%", 81.0, "good"),
  ("FT%", 75.0, "bad"),
  ("TS%", 60.7, "good"),
  ("3P%", 33.5, "bad"),
])
def test_tone_uses_the_margins(label, value, expected):
  totals = {"FGA": 300, "FG3A": 100, "FTA": 80}
  assert la.tone(label, value, AVERAGES, totals) == expected


def test_too_few_attempts_has_no_color():
  assert la.tone("3P%", 100.0, AVERAGES, {"FG3A": 1}) is None
  assert la.tone("FT%", 50.0, AVERAGES, {"FTA": 24}) is None
  assert la.tone("FG%", 30.0, AVERAGES, {"FGA": None}) is None


def test_no_averages_or_value_has_no_color():
  assert la.tone("FG%", 60.0, None, {"FGA": 300}) is None
  assert la.tone("FG%", None, AVERAGES, {"FGA": 300}) is None
  assert la.tone("PTS", 30.0, AVERAGES, {"FGA": 300}) is None
