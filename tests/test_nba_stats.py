"""Tests for the player-stats commands in src/nba.py, using retired players only.

Every expected number below was worked out by hand from the raw NBA totals saved
in tests/fixtures/ (total / games, rounded half up to one decimal), never copied
from the bot's own output. The raw totals are written next to each check.

Tests marked xfail are known bugs: they describe the correct answer and fail
today. xfail is strict, so once a bug is fixed the test reports XPASS as a
failure, a reminder to remove its xfail marker.
"""
import pytest
from nba_api.stats.library.parameters import SeasonYear

from conftest import stat_values

CURRENT_SEASON = f"{SeasonYear.default}-{str(SeasonYear.default + 1)[-2:]}"


@pytest.fixture
def player(nba):
    def find(name):
        found = nba.get_player(name)
        assert found != [], f"get_player could not find {name!r}"
        return found
    return find


# --------------------------------------------------------------------------
# get_player
# --------------------------------------------------------------------------

@pytest.mark.parametrize("query, player_id", [
    ("tim duncan", 1495),            # full name
    ("TIM DUNCAN", 1495),            # case doesn't matter
    ("kareem abdul-jabbar", 76003),  # hyphenated last name
    ("wilt", 76375),                 # unique first name
    ("massenburg", 763),             # unique last name
])
def test_get_player_finds(nba, query, player_id):
    assert nba.get_player(query)["id"] == player_id


def test_get_player_checks_first_name_before_last_name(nba):
    # Documents the current lookup order: "duncan" is a first name (Duncan
    # Robinson) before it's a last name (Tim Duncan).
    assert nba.get_player("duncan")["full_name"] == "Duncan Robinson"


def test_get_player_unknown_name_returns_empty_list(nba):
    assert nba.get_player("zzzz nobody") == []


# --------------------------------------------------------------------------
# get_specific_stats ($sstats / $sstatspost)
# --------------------------------------------------------------------------

def test_single_team_season_every_stat(nba, player):
    # Tim Duncan 2002-03, SAS only. GP 81. Totals: MIN 3182, PTS 1884, REB 1043,
    # AST 316, STL 55, TOV 248, PF 231, BLK 237, OREB 259, DREB 784, FGM 714,
    # FGA 1392, FG3M 6, FG3A 22, FTM 450, FTA 634.
    embed = nba.get_specific_stats(player("tim duncan"), "regular", "2002-03")

    assert embed.title == "**Tim Duncan's 2002-03 Season Stats:**"
    assert stat_values(embed) == {
        "GP": "81", "GS": "81", "MIN": "39.3",
        "PTS": "23.3", "TRB": "12.9", "AST": "3.9",
        "STL": "0.7", "TOV": "3.1", "PF": "2.9",
        "BLK": "2.9", "OREB": "3.2", "DREB": "9.7",
        "FGM": "8.8", "FGA": "17.2", "FG%": "0.513",
        "3PM": "0.1", "3PA": "0.3", "3P%": "0.273",
        "FTM": "5.6", "FTA": "7.8", "FT%": "0.71",
    }


def test_traded_once_uses_full_season(nba, player):
    # Carmelo Anthony 2010-11: DEN 50 GP, NYK 27 GP, TOT 77 GP / 1970 PTS / 563 REB.
    stats = stat_values(nba.get_specific_stats(player("carmelo anthony"), "regular", "2010-11"))
    assert stats["GP"] == "77"
    assert stats["PTS"] == "25.6"
    assert stats["TRB"] == "7.3"


def test_four_teams_in_one_season_uses_full_season(nba, player):
    # Tony Massenburg 1991-92: SAN 1, CHH 3, BOS 7, GOS 7, TOT 18 GP / 29 PTS / 25 REB / 90 MIN.
    stats = stat_values(nba.get_specific_stats(player("tony massenburg"), "regular", "1991-92"))
    assert stats["GP"] == "18"
    assert stats["PTS"] == "1.6"
    assert stats["TRB"] == "1.4"
    assert stats["MIN"] == "5.0"


def test_season_not_played_returns_message(nba, player):
    message = nba.get_specific_stats(player("tim duncan"), "regular", "1990-91")
    assert message == "**Tim Duncan did not play in the 1990-91 season.**"


def test_no_playoff_games_returns_message(nba, player):
    # Anthony Bennett never played a playoff game: his playoff season list is empty.
    message = nba.get_specific_stats(player("anthony bennett"), "post", "2014-15")
    assert message == "**Anthony Bennett did not play in the 2014-15 playoffs.**"


def test_playoff_season(nba, player):
    # Tim Duncan 2002-03 playoffs. Totals checked against the saved fixture below.
    embed = nba.get_specific_stats(player("tim duncan"), "post", "2002-03")
    assert embed.title == "**Tim Duncan's 2002-03 Playoff Stats:**"
    stats = stat_values(embed)
    assert stats["GP"] == "24"
    assert stats["PTS"] == "24.7"   # 593 / 24
    assert stats["TRB"] == "15.4"   # 369 / 24


def test_pre_1951_season_shows_missing_stats_as_na(nba, player):
    # George Mikan 1948-49: minutes, rebounds, steals, blocks, turnovers and
    # threes weren't recorded yet (None in the data). GP 60, PTS 1698, AST 218.
    stats = stat_values(nba.get_specific_stats(player("george mikan"), "regular", "1948-49"))
    assert stats["GP"] == "60"
    assert stats["PTS"] == "28.3"
    assert stats["AST"] == "3.6"
    for missing in ("GS", "MIN", "TRB", "STL", "BLK", "TOV", "OREB", "DREB", "3PM", "3PA", "3P%"):
        assert stats[missing] == "N/A", missing


# --------------------------------------------------------------------------
# calculate_career_stats ($cstats / $cstatspost / $stats / $seasons ...)
# --------------------------------------------------------------------------

def test_career_stats_modern_player(nba, player):
    # Tim Duncan career: GP 1392, GS 1389, MIN 47379, PTS 26496, REB 15091,
    # AST 4225, STL 1025, BLK 3020.
    embed = nba.calculate_career_stats(player("tim duncan"), "regular")
    assert embed.title == "**Tim Duncan's Career Stats:**"
    stats = stat_values(embed)
    assert stats["GP"] == "1392"
    assert stats["GS"] == "1389"
    assert stats["MIN"] == "34.0"
    assert stats["PTS"] == "19.0"
    assert stats["TRB"] == "10.8"
    assert stats["AST"] == "3.0"
    assert stats["STL"] == "0.7"
    assert stats["BLK"] == "2.2"


def test_career_stats_average_each_stat_over_the_years_it_was_tracked(nba, player):
    # Kareem Abdul-Jabbar, 1969-70 to 1988-89, 1560 GP total.
    #   Steals/blocks/OREB/DREB tracked from 1973-74: 1239 GP.
    #   Turnovers tracked from 1977-78: 929 GP.
    #   Threes tracked from 1979-80: 787 GP.
    # Totals: MIN 57446, REB 17440, PTS 38387, STL 1160, BLK 3189, OREB 2975,
    # DREB 9394, TOV 2527, FG3M 1, FG3A 18.
    stats = stat_values(nba.calculate_career_stats(player("kareem abdul-jabbar"), "regular"))
    assert stats["GP"] == "1560"
    assert stats["MIN"] == "36.8"
    assert stats["TRB"] == "11.2"
    assert stats["PTS"] == "24.6"
    assert stats["STL"] == "0.9"    # 1160 / 1239, not 1160 / 1560 (0.7)
    assert stats["BLK"] == "2.6"    # 3189 / 1239
    assert stats["OREB"] == "2.4"
    assert stats["DREB"] == "7.6"
    assert stats["TOV"] == "2.7"    # 2527 / 929
    assert stats["3PM"] == "0.0"    # 1 / 787
    assert stats["3PA"] == "0.0"    # 18 / 787


def test_career_stats_pre_1951_player(nba, player):
    # George Mikan: GP 439. Rebounds tracked from 1950-51 (311 GP), minutes from
    # 1951-52 (243 GP). Totals: REB 4167, MIN 8350, PTS 10156, AST 1245.
    stats = stat_values(nba.calculate_career_stats(player("george mikan"), "regular"))
    assert stats["GP"] == "439"
    assert stats["TRB"] == "13.4"
    assert stats["MIN"] == "34.4"
    assert stats["PTS"] == "23.1"
    assert stats["AST"] == "2.8"
    assert stats["GS"] == "N/A"
    assert stats["STL"] == "N/A"


def test_career_stats_pre_1981_player_traded_mid_season(nba, player):
    # Wilt Chamberlain: GP 1045, MIN 47859, REB 23924. In 1964-65 he has rows
    # SFW 38 + PHL 35 + TOT 73; counting all three gives 1118 games (MIN 42.8).
    stats = stat_values(nba.calculate_career_stats(player("wilt chamberlain"), "regular"))
    assert stats["MIN"] == "45.8"
    assert stats["TRB"] == "22.9"


def test_career_playoff_stats(nba, player):
    embed = nba.calculate_career_stats(player("tim duncan"), "post")
    assert embed.title == "**Tim Duncan's Career Playoff Stats:**"
    stats = stat_values(embed)
    assert stats["GP"] == "251"
    assert stats["PTS"] == "20.6"   # 5172 / 251


def test_career_playoff_stats_for_player_without_playoffs(nba, player):
    # Anthony Bennett's CareerTotalsPostSeason has no rows.
    result = nba.calculate_career_stats(player("anthony bennett"), "post")
    assert result == "**Anthony Bennett has not played in the playoffs.**"


def test_current_playoffs_for_active_player_who_never_made_playoffs(nba, player):
    # $statspost for an active player with no playoff games. Retired players never
    # reach this code, so this uses Bennett's real (empty) playoff data with the
    # player marked active, which is how a current non-playoff player looks.
    active_bennett = dict(player("anthony bennett"), is_active=True)
    result = nba.calculate_career_stats(active_bennett, "seasonPost")
    assert result == "**Anthony Bennett has never played in the playoffs.**"


def test_stats_helper_sends_no_playoffs_message(nba, run_command):
    # The whole $csp command path: the text reply reaches the channel.
    sent = run_command(nba.stats_helper, ("anthony", "bennett"), "post")
    assert sent == ["**Anthony Bennett has not played in the playoffs.**"]


@pytest.mark.parametrize("mode, kind", [("seasonRegular", "season."), ("seasonPost", "playoffs.")])
def test_current_season_for_retired_player(nba, player, mode, kind):
    message = nba.calculate_career_stats(player("tim duncan"), mode)
    assert message == f"**Tim Duncan has not played in the {CURRENT_SEASON} {kind}**"


def test_seasons_list_single_team(nba, player):
    embed = nba.calculate_career_stats(player("tim duncan"), "seasons")
    assert embed.footer.text == "Total Seasons Played: 19"
    assert "__1997-98__" in embed.description
    assert "__2015-16__" in embed.description


def test_seasons_list_counts_a_four_team_season_once(nba, player):
    # 13 different seasons; 1991-92 has four teams and 1995-96 two.
    embed = nba.calculate_career_stats(player("tony massenburg"), "seasons")
    assert embed.footer.text == "Total Seasons Played: 13"
    assert embed.description.count("__1991-92__") == 1
    line = next(l for l in embed.description.split("\n") if "1991-92" in l)
    for team in ("SAN", "CHH", "BOS", "GOS"):
        assert team in line
    assert "TOT" not in line
    assert "Age: 24" in line


def test_postseasons_list(nba, player):
    embed = nba.calculate_career_stats(player("tim duncan"), "postseasons")
    assert embed.footer.text == "Total Post Seasons Played: 18"


def test_postseasons_list_for_player_without_playoffs(nba, player):
    embed = nba.calculate_career_stats(player("anthony bennett"), "postseasons")
    assert embed.footer.text == "Total Post Seasons Played: 0"


# --------------------------------------------------------------------------
# sstats_helper: how "$ss <name> <season>" is read
# --------------------------------------------------------------------------

@pytest.mark.parametrize("season_word", ["2002", "2002-03"])
def test_sstats_reads_season(nba, run_command, season_word):
    sent = run_command(nba.sstats_helper, ("tim", "duncan", season_word), "regular")
    assert len(sent) == 1
    assert sent[0].title == "**Tim Duncan's 2002-03 Season Stats:**"


def test_sstats_turns_1999_into_1999_00(nba, run_command):
    sent = run_command(nba.sstats_helper, ("tim", "duncan", "1999"), "regular")
    assert sent[0].title == "**Tim Duncan's 1999-00 Season Stats:**"


def test_sstats_postseason(nba, run_command):
    sent = run_command(nba.sstats_helper, ("tim", "duncan", "2002"), "post")
    assert sent[0].title == "**Tim Duncan's 2002-03 Playoff Stats:**"


@pytest.mark.parametrize("args, reply", [
    (("tim", "duncan", "abc"), "**Did not enter a season.**"),
    (("tim", "duncan", "20a2-03"), "**Did not enter a season.**"),
    (("duncan",), "**Invalid input.**"),
    (("zzzz", "nobody", "2002"), "**Player not found.**"),
])
def test_sstats_bad_input(nba, run_command, args, reply):
    assert run_command(nba.sstats_helper, args, "regular") == [reply]


def test_stats_helper_unknown_player(nba, run_command):
    assert run_command(nba.stats_helper, ("zzzz", "nobody"), "regular") == ["**Player not found.**"]


def test_stats_helper_too_many_words(nba, run_command):
    sent = run_command(nba.stats_helper, ("a", "b", "c", "d", "e", "f"), "regular")
    assert sent == ["**Input only allows for first name, last name, or first name and last name.**"]


# ---------- stats.nba.com unreachable (e.g. blocked from a cloud server) ----------

import requests

from src import nba as nba_module


@pytest.fixture
def blocked_stats(monkeypatch):
    """Makes every stats.nba.com player lookup time out, like it does from AWS."""
    def timed_out(*args, **kwargs):
        raise requests.exceptions.ReadTimeout("simulated: stats.nba.com did not answer")
    monkeypatch.setattr(nba_module.playerprofilev2, "PlayerProfileV2", timed_out)


def test_career_stats_reply_unavailable_when_stats_site_is_blocked(nba, run_command, blocked_stats):
    assert run_command(nba.stats_helper, ("tim", "duncan"), "regular") == [nba_module.STATS_UNAVAILABLE]


def test_season_stats_reply_unavailable_when_stats_site_is_blocked(nba, run_command, blocked_stats):
    assert run_command(nba.sstats_helper, ("tim", "duncan", "2002"), "regular") == [nba_module.STATS_UNAVAILABLE]


def empty_replies(monkeypatch, how_many):
    """stats.nba.com sends an empty reply (nba_api then raises JSONDecodeError) how_many
    times, then the saved data. Returns the list of calls made."""
    import json
    from conftest import SavedPlayerProfile
    calls = []
    def profile(player_id, **kwargs):
        calls.append(player_id)
        if len(calls) <= how_many:
            raise json.JSONDecodeError("Expecting value", "", 0)
        return SavedPlayerProfile(player_id, **kwargs)
    monkeypatch.setattr(nba_module.playerprofilev2, "PlayerProfileV2", profile)
    monkeypatch.setattr(nba_module, "STATS_RETRY_PAUSE", 0)
    return calls


def test_one_empty_reply_is_retried(nba, run_command, monkeypatch):
    calls = empty_replies(monkeypatch, 1)
    sent = run_command(nba.stats_helper, ("tim", "duncan"), "regular")
    assert len(calls) == 2
    assert len(sent) == 1 and not isinstance(sent[0], str)    # the stats, on the second try


def test_two_empty_replies_say_unavailable(nba, run_command, monkeypatch):
    calls = empty_replies(monkeypatch, 2)
    assert run_command(nba.sstats_helper, ("tim", "duncan", "2002"), "regular") == [nba_module.STATS_UNAVAILABLE]
    assert len(calls) == 2                                     # tried once more, not forever


def failing_requests(monkeypatch, how_many, error):
    """The request to stats.nba.com fails with error how_many times, then gets the saved data.
    Returns the list of calls made."""
    from conftest import SavedPlayerProfile
    calls = []
    def profile(player_id, **kwargs):
        calls.append(player_id)
        if len(calls) <= how_many:
            raise error
        return SavedPlayerProfile(player_id, **kwargs)
    monkeypatch.setattr(nba_module.playerprofilev2, "PlayerProfileV2", profile)
    monkeypatch.setattr(nba_module, "STATS_RETRY_PAUSE", 0)
    return calls


# What requests raises when stats.nba.com has closed an idle connection.
DROPPED = requests.exceptions.ConnectionError(
    "('Connection aborted.', RemoteDisconnected('Remote end closed connection without response'))")


def test_a_dropped_connection_is_retried(nba, run_command, monkeypatch):
    calls = failing_requests(monkeypatch, 1, DROPPED)
    sent = run_command(nba.stats_helper, ("tim", "duncan"), "regular")
    assert len(calls) == 2
    assert len(sent) == 1 and not isinstance(sent[0], str)    # the stats, on the second try


def test_two_dropped_connections_say_unavailable(nba, run_command, monkeypatch):
    calls = failing_requests(monkeypatch, 2, DROPPED)
    assert run_command(nba.sstats_helper, ("tim", "duncan", "2002"), "regular") == [nba_module.STATS_UNAVAILABLE]
    assert len(calls) == 2


@pytest.mark.parametrize("timeout", [requests.exceptions.ReadTimeout("read timed out"),
                                     requests.exceptions.ConnectTimeout("connect timed out")])
def test_a_timeout_is_not_retried(nba, run_command, monkeypatch, timeout):
    # ConnectTimeout is also a ConnectionError in requests, but retrying would wait 8 s more.
    calls = failing_requests(monkeypatch, 1, timeout)
    assert run_command(nba.stats_helper, ("tim", "duncan"), "regular") == [nba_module.STATS_UNAVAILABLE]
    assert len(calls) == 1


# ---------- "CP3 is typing..." while waiting on stats.nba.com ----------

import asyncio

from conftest import FakeContext, SavedPlayerProfile


def run_with_ctx(helper, *args, typing_fails=False):
    ctx = FakeContext()
    ctx.typing_fails = typing_fails
    asyncio.run(helper(ctx, *args))
    return ctx


def test_typing_shows_during_the_stats_download(nba, monkeypatch):
    seen = []
    ctx_holder = {}
    def watching_profile(player_id, **kwargs):
        seen.append(list(ctx_holder["ctx"].typing_log))
        return SavedPlayerProfile(player_id, **kwargs)
    monkeypatch.setattr(nba_module.playerprofilev2, "PlayerProfileV2", watching_profile)

    ctx = FakeContext()
    ctx_holder["ctx"] = ctx
    asyncio.run(nba.stats_helper(ctx, ("tim", "duncan"), "regular"))
    assert seen == [["start"]]                    # on while downloading
    assert ctx.typing_log == ["start", "stop"]    # off before the reply
    assert len(ctx.sent) == 1 and not isinstance(ctx.sent[0], str)


def test_typing_turns_off_when_the_stats_site_fails(nba, blocked_stats):
    ctx = run_with_ctx(nba.stats_helper, ("tim", "duncan"), "regular")
    assert ctx.sent == [nba_module.STATS_UNAVAILABLE]
    assert ctx.typing_log == ["start", "stop"]


def test_no_typing_for_an_unknown_player(nba):
    ctx = run_with_ctx(nba.stats_helper, ("zzqx", "notaplayer"), "regular")
    assert ctx.typing_log == []                   # answered instantly, nothing downloaded


def test_stats_still_sent_when_discord_refuses_typing(nba):
    ctx = run_with_ctx(nba.stats_helper, ("tim", "duncan"), "regular", typing_fails=True)
    assert len(ctx.sent) == 1 and not isinstance(ctx.sent[0], str)
