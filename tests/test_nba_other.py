"""Tests for the NBA commands other than player stats: $games, standings, all-time leaders,
team info ($arena, $coach, $gm, $owner, $home, $away) and team-name lookup.

Standings, leaders and team details use real responses saved by tests/record_fixtures.py.
The expected values are read from those same files, so re-recording them doesn't break
the tests. $games uses hand-made scoreboards, so every game status can be covered.
"""
import json
import os

import pytest
import requests

from conftest import FIXTURE_DIR
from src import nba as nba_module


def saved(name):
    with open(os.path.join(FIXTURE_DIR, name), encoding="utf-8") as file:
        return json.load(file)


class Saved:
    """Stands in for an nba_api endpoint class, returning a saved response."""

    def __init__(self, data):
        self.data = data

    def __call__(self, **kwargs):
        self.kwargs = kwargs
        return self

    def get_dict(self):
        return self.data


@pytest.fixture
def league(nba, monkeypatch):
    """The NBA cog with standings, leaders and Lakers details served from saved data."""
    endpoints = {
        "standings": Saved(saved("leaguestandings.json")),
        "leaders": Saved(saved("alltimeleadersgrids.json")),
        "team": Saved(saved("teamdetails_1610612747.json")),
    }
    monkeypatch.setattr(nba_module.leaguestandings, "LeagueStandings", endpoints["standings"])
    monkeypatch.setattr(nba_module.alltimeleadersgrids, "AllTimeLeadersGrids", endpoints["leaders"])
    monkeypatch.setattr(nba_module.teamdetails, "TeamDetails", endpoints["team"])
    nba.endpoints = endpoints
    return nba


def rows(name):
    data = saved(name)["resultSets"][0]
    return [dict(zip(data["headers"], row)) for row in data["rowSet"]]


# --------------------------------------------------------------------------
# Team-name lookup
# --------------------------------------------------------------------------

@pytest.mark.parametrize("name", ["los angeles lakers", "lakers", "LAKERS", "lal"])
def test_get_team_by_full_name_nickname_or_abbreviation(nba, name):
    assert nba.get_team(name)["id"] == 1610612747


@pytest.mark.parametrize("name", ["los angeles", "not a team", ""])
def test_get_team_ambiguous_or_unknown(nba, name):
    assert nba.get_team(name) == []   # "los angeles" matches the Lakers and the Clippers


def test_every_team_has_a_logo(nba):
    from nba_api.stats.static import teams
    missing = [t["abbreviation"] for t in teams.get_teams() if t["abbreviation"] not in nba.logos]
    assert missing == []


# --------------------------------------------------------------------------
# Team info commands
# --------------------------------------------------------------------------

DETAILS = rows("teamdetails_1610612747.json")[0]


@pytest.mark.parametrize("mode, expected", [
    ("Arena", DETAILS["ARENA"]),
    ("Owner", DETAILS["OWNER"]),
    ("General Manager", DETAILS["GENERALMANAGER"]),
    ("Head Coach", DETAILS["HEADCOACH"]),
])
def test_team_details(league, run_command, mode, expected):
    [embed] = run_command(league.team_info_helper, ("lakers",), mode)
    assert embed.title == f"**{expected}**"
    assert embed.description == f"{league.logos['LAL']} ***Los Angeles Lakers' {mode}***"
    assert league.endpoints["team"].kwargs["team_id"] == 1610612747
    assert league.endpoints["team"].kwargs["timeout"] == nba_module.STATS_TIMEOUT


def test_missing_team_detail_shows_n_a(league, run_command):
    league.endpoints["team"].data = json.loads(json.dumps(league.endpoints["team"].data))
    league.endpoints["team"].data["resultSets"][0]["rowSet"][0][9] = ""   # no head coach listed
    [embed] = run_command(league.team_info_helper, ("lakers",), "Head Coach")
    assert embed.title == "**N/A**"


LAKERS_STANDING = next(r for r in rows("leaguestandings.json") if r["TeamID"] == 1610612747)


@pytest.mark.parametrize("mode, column", [("Home", "HOME"), ("Away", "ROAD")])
def test_home_and_away_records(league, run_command, mode, column):
    wins, losses = LAKERS_STANDING[column].split("-")
    [embed] = run_command(league.team_info_helper, ("lakers",), mode)
    assert embed.title == f"**{wins} - {losses}**"
    assert embed.description == f"***{league.logos['LAL']} Los Angeles Lakers' {mode} Record***"


@pytest.mark.parametrize("name, message", [
    (("not", "a", "team"), "**Team not found.**"),
    ((), "**Invalid input.**"),
    (("a", "b", "c", "d", "e", "f"), "**Invalid input.**"),
])
def test_team_info_bad_names(league, run_command, name, message):
    assert run_command(league.team_info_helper, name, "Arena") == [message]


def test_team_info_when_stats_site_is_blocked(nba, run_command, monkeypatch):
    def timed_out(**kwargs):
        raise requests.exceptions.ReadTimeout("simulated")
    monkeypatch.setattr(nba_module.teamdetails, "TeamDetails", timed_out)
    assert run_command(nba.team_info_helper, ("lakers",), "Arena") == [nba_module.STATS_UNAVAILABLE]


# --------------------------------------------------------------------------
# Standings
# --------------------------------------------------------------------------

@pytest.mark.parametrize("conference, header", [("East", "Eastern"), ("West", "Western")])
def test_standings_list_the_conferences_teams_in_order(league, run_command, conference, header):
    expected = [r for r in rows("leaguestandings.json") if r["Conference"] == conference]
    [embed] = run_command(league.standings_helper, conference, header)
    assert embed.title == f"**{header} Conference Standings:**"
    lines = embed.description.strip().split("\n")
    assert len(lines) == len(expected) == 15
    for position, (line, team) in enumerate(zip(lines, expected), start=1):
        assert line.startswith(f"***{position}. ")
        assert f" {team['TeamName']} `({team['Record']})`***" in line


def test_standings_when_stats_site_is_blocked(nba, run_command, monkeypatch):
    def timed_out(**kwargs):
        raise requests.exceptions.ConnectTimeout("simulated")
    monkeypatch.setattr(nba_module.leaguestandings, "LeagueStandings", timed_out)
    assert run_command(nba.standings_helper, "East", "Eastern") == [nba_module.STATS_UNAVAILABLE]


def test_standings_with_unexpected_data_says_so(league, run_command):
    league.endpoints["standings"].data = {"resultSets": []}
    assert run_command(league.standings_helper, "East", "Eastern") == ["**No standings to display at the moment.**"]


# --------------------------------------------------------------------------
# All-time leaders
# --------------------------------------------------------------------------

# Every (data set, heading) pair the leaders commands use, read from src/nba.py itself.
LEADER_COMMANDS = [
    ("PTSLeaders", "Point Leaders"), ("REBLeaders", "Rebound Leaders"), ("ASTLeaders", "Assist Leaders"),
    ("BLKLeaders", "Block Leaders"), ("STLLeaders", "Steal Leaders"), ("TOVLeaders", "Turnover Leaders"),
    ("FG3MLeaders", "Three Leaders"), ("OREBLeaders", "Offensive Rebound Leaders"),
    ("DREBLeaders", "Defensive Rebound Leaders"), ("FTMLeaders", "Free Throw Leaders"),
]


def test_leader_list_matches_the_code():
    import re
    source = open(nba_module.__file__, encoding="utf-8").read()
    assert sorted(re.findall(r'leaders_helper\(ctx, "(\w+)", "([^"]+)"\)', source)) == sorted(LEADER_COMMANDS)


@pytest.mark.parametrize("data_set, heading", LEADER_COMMANDS)
def test_leaders_show_the_top_ten(league, run_command, data_set, heading):
    result = next(s for s in saved("alltimeleadersgrids.json")["resultSets"] if s["name"] == data_set)
    [embed] = run_command(league.leaders_helper, data_set, heading)
    assert embed.title == f"**{heading}:**"
    lines = embed.description.strip().split("\n")
    assert len(lines) == len(result["rowSet"]) == 10
    for line, (_, name, total, rank, *_rest) in zip(lines, result["rowSet"]):
        assert line == f"***{rank}. {name} - `{total}`***"


def test_leaders_when_stats_site_is_blocked(nba, run_command, monkeypatch):
    def timed_out(**kwargs):
        raise requests.exceptions.ReadTimeout("simulated")
    monkeypatch.setattr(nba_module.alltimeleadersgrids, "AllTimeLeadersGrids", timed_out)
    assert run_command(nba.leaders_helper, "PTSLeaders", "Point Leaders") == [nba_module.STATS_UNAVAILABLE]


# --------------------------------------------------------------------------
# $games
# --------------------------------------------------------------------------

def game(status, away="BOS", home="LAL", away_score=0, home_score=0, series=""):
    return {"gameStatusText": status, "seriesText": series,
            "awayTeam": {"teamTricode": away, "score": away_score},
            "homeTeam": {"teamTricode": home, "score": home_score}}


@pytest.fixture
def scoreboard(nba, monkeypatch):
    """Serves a made-up scoreboard to $games. Set .date and .games, or .error."""
    class Board:
        date, games, error = "2026-01-05", [], None

        def __init__(self):
            if Board.error:
                raise Board.error
            self.games = type("Games", (), {"get_dict": lambda _: Board.games})()

        def get_dict(self):
            return {"scoreboard": {"gameDate": Board.date}}

    monkeypatch.setattr(nba_module.scoreboard, "ScoreBoard", Board)
    return Board


def run_games(nba, run_command):
    return run_command(lambda ctx: nba.games.callback(nba, ctx))


@pytest.mark.parametrize("date, shown", [
    ("2026-01-05", "January 5, 2026"), ("2025-12-25", "December 25, 2025"), ("2026-10-10", "October 10, 2026")])
def test_games_heading_shows_a_readable_date(nba, run_command, scoreboard, date, shown):
    scoreboard.date, scoreboard.games = date, [game("7:30 pm ET")]
    [embed] = run_games(nba, run_command)
    assert embed.title == f"**NBA Games on {shown}:**"


def test_games_every_status(nba, run_command, scoreboard):
    L = nba.logos
    LIVE_EMOJI = nba_module.LIVE_EMOJI   # pulsing dot: only on games in progress
    scoreboard.games = [
        game("Final", "BOS", "LAL", 110, 102),                           # away team won
        game("Final", "MIA", "NYK", 99, 101, series="NYK leads 2-1"),     # home team won, playoffs
        game("7:30 pm ET", "GSW", "PHX"),                                # not started
        game("Q3 5:12", "DEN", "DAL", 70, 68),                           # live
        game("Q4 :45.2", "NOP", "UTA", 98, 97),                         # live, under a minute
        game("Start of 1st Qtr", "CHI", "DET", 0, 0),                    # live, quarter starting
        game("End of 3rd Qtr", "IND", "PHX", 80, 84),                    # live, quarter break
        game("Halftime", "MIL", "ATL", 55, 50),
        game("Tipoff", "OKC", "SAS"),
    ]
    [embed] = run_games(nba, run_command)
    text = embed.description
    expected_in_order = [
        # live games first, then scheduled, then finished
        f"{LIVE_EMOJI} ***{L['DEN']} DEN 70 - 68 DAL {L['DAL']}  | `Q3: 5:12`***\n\n",
        f"{LIVE_EMOJI} ***{L['NOP']} NOP 98 - 97 UTA {L['UTA']}  | `Q4: 0:45.2`***\n\n",
        f"{LIVE_EMOJI} ***{L['CHI']} CHI 0 - 0 DET {L['DET']}  | `Start of 1st Qtr`***\n\n",
        f"{LIVE_EMOJI} ***{L['IND']} IND 80 - 84 PHX {L['PHX']}  | `End of 3rd Qtr`***\n\n",
        f"{nba_module.HALFTIME_EMOJI} ***{L['MIL']} MIL 55 - 50 ATL {L['ATL']}  | `Halftime`***\n\n",
        f"{LIVE_EMOJI} ***{L['OKC']} OKC 0 - 0 SAS {L['SAS']}  | `Tipoff`***\n\n",
        f"***{L['GSW']} GSW  @  PHX {L['PHX']} | `7:30 pm ET`***\n\n",
        f"{L['BOS']} __***BOS 110***__*** - 102 LAL {L['LAL']} | `Final`***\n\n",
        f"{L['MIA']} ***MIA 99 - ***__***101 NYK***__ {L['NYK']} ***| `Final`***\n***`NYK leads 2-1`***\n\n",
    ]
    assert text == "".join(expected_in_order)


def test_no_games_today(nba, run_command, scoreboard):
    scoreboard.games = []
    assert run_games(nba, run_command) == ["**No games to display at the moment.**"]


def test_games_when_the_scoreboard_cant_be_reached(nba, run_command, scoreboard):
    scoreboard.error = requests.exceptions.ConnectionError("simulated")
    assert run_games(nba, run_command) == ["**No games to display at the moment.**"]


def test_games_with_a_team_missing_a_logo_still_shows_the_game(nba, run_command, scoreboard):
    # "XXX" stands for a team that isn't in logos.json (e.g. an All-Star or exhibition team).
    scoreboard.games = [game("Final", "XXX", "LAL", 1, 2), game("7:30 pm ET", "BOS", "MIA")]
    [embed] = run_games(nba, run_command)
    assert "XXX 1 - ***__***2 LAL***__ " + nba.logos["LAL"] in embed.description   # shown, just no XXX logo
    assert nba.logos["BOS"] + " BOS  @  MIA " + nba.logos["MIA"] in embed.description   # other games unaffected
