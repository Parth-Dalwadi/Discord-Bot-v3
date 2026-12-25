"""Tests for the stats commands' card: the numbers it gets, when it's sent, and the fallback
to the text embed. Uses the saved player data in tests/fixtures/, so nothing touches the network.
"""
import asyncio
import io

import discord
import pytest
from PIL import Image

from conftest import FakeContext, stat_values
from src import league_averages
from src import nba as nba_module
from src import stat_card


@pytest.fixture
def player(nba):
    return nba.get_player


@pytest.fixture(autouse=True)
def inter_font(monkeypatch):
    monkeypatch.setattr(stat_card, "OPTIMA_PATH", "no/such/Optima.ttc")
    stat_card.font.cache_clear()
    yield
    stat_card.font.cache_clear()


def card_for_duncan_2002_03(nba, player):
    embed, card = nba.get_specific_stats(player("tim duncan"), "regular", "2002-03", with_card=True)
    return embed, card


def test_season_card_has_the_embeds_numbers(nba, player):
    # Tim Duncan 2002-03, SAS. 81 GP; PTS 1884, FGM 714 / FGA 1392, FG3 6/22, FT 450/634.
    embed, card = card_for_duncan_2002_03(nba, player)
    shown = stat_values(embed)
    for label in ("GP", "GS", "MIN", "PTS", "AST", "STL", "TOV", "PF", "BLK", "OREB", "DREB",
                  "FGM", "FGA", "3PM", "3PA", "FTM", "FTA"):
        assert card["texts"][label] == shown[label]
    assert card["texts"]["REB"] == shown["TRB"]
    assert card["texts"]["FG%"] == "51.3"          # the embed shows 0.513
    assert card["texts"]["3P%"] == "27.3"
    assert card["texts"]["FT%"] == "71.0"
    assert card["texts"]["TS%"] == "56.4"          # 1884 / (2 x (1392 + 0.44 x 634))
    assert (card["season"], card["playoffs"], card["teams"]) == ("2002-03", False, ["SAS"])
    assert card["subtitle"] == "2002-03 Regular Season"
    assert card["totals"] == {"FGA": 1392, "FG3A": 22, "FTA": 634}


def test_traded_season_card_lists_every_team(nba, player):
    # Carmelo Anthony 2010-11: DEN 50 GP, NYK 27 GP, TOT 77 GP.
    embed, card = nba.get_specific_stats(player("carmelo anthony"), "regular", "2010-11", with_card=True)
    assert card["teams"] == ["DEN", "NYK"]
    assert card["texts"]["GP"] == "77"


def test_playoff_season_card(nba, player):
    embed, card = nba.get_specific_stats(player("tim duncan"), "post", "2002-03", with_card=True)
    assert card["playoffs"] is True and card["subtitle"] == "2002-03 Playoffs"


def test_career_card_has_no_season(nba, player):
    embed, card = nba.calculate_career_stats(player("tim duncan"), "regular", with_card=True)
    assert card["season"] is None
    assert (card["teams"], card["color_team"]) == (["SAS"], "SAS")
    assert card["subtitle"] == "Career Regular Season"
    assert card["texts"]["PTS"] == stat_values(embed)["PTS"]


def test_career_card_lists_teams_in_order_and_takes_most_games_color(nba, player):
    # Carmelo Anthony: DEN 564 games, NYK 412, OKC 78, HOU 10, POR 127, LAL 69.
    embed, card = nba.calculate_career_stats(player("carmelo anthony"), "regular", with_card=True)
    assert card["teams"] == ["DEN", "NYK", "OKC", "HOU", "POR", "LAL"]
    assert card["color_team"] == "DEN"


def test_career_playoff_card_uses_playoff_games(nba, player):
    # Wilt Chamberlain's playoffs: PHW 24 games, SFW 12, PHL 44, LAL 80.
    embed, card = nba.calculate_career_stats(player("wilt chamberlain"), "post", with_card=True)
    assert card["teams"] == ["PHW", "SFW", "PHL", "LAL"] and card["color_team"] == "LAL"


def test_career_teams_counts_a_returning_team_once(nba):
    rows = [[0, "2003-04", 0, 0, "CLE", 0, 79], [0, "2010-11", 0, 0, "MIA", 0, 77],
            [0, "2014-15", 0, 0, "CLE", 0, 69], [0, "2018-19", 0, 0, "LAL", 0, 55]]
    assert nba.career_teams(rows) == (["CLE", "MIA", "LAL"], "CLE")


def test_career_teams_skip_traded_season_totals(nba):
    rows = [[0, "2020-21", 0, 0, "HOU", 0, 8], [0, "2020-21", 0, 0, "BKN", 0, 36],
            [0, "2020-21", 0, 0, "TOT", 0, 44]]
    assert nba.career_teams(rows) == (["HOU", "BKN"], "BKN")


def test_season_card_has_no_color_team(nba, player):
    assert card_for_duncan_2002_03(nba, player)[1]["color_team"] is None   # last team's colors


def test_career_before_3_pointers_shows_na(nba, player):
    embed, card = nba.calculate_career_stats(player("wilt chamberlain"), "regular", with_card=True)
    assert card["texts"]["3P%"] == "N/A" and card["percentages"]["3P%"] is None


def test_without_with_card_the_embed_comes_back_alone(nba, player):
    assert isinstance(nba.get_specific_stats(player("tim duncan"), "regular", "2002-03"), discord.Embed)


def test_season_card_is_colored_against_the_league(nba, player, monkeypatch):
    asked = []
    def averages(season, playoffs, timeout, proxy):
        asked.append((season, playoffs))
        return {"FG%": 44.5, "3P%": 35.0, "FT%": 75.0, "TS%": 52.0}
    monkeypatch.setattr(league_averages, "league_averages", averages)
    drawn = {}
    monkeypatch.setattr(stat_card, "render_card", lambda name, subtitle, rows, *args, **kwargs: drawn.update(rows=rows, kwargs=kwargs) or b"")
    nba.draw_card(card_for_duncan_2002_03(nba, player)[1])
    tones = {label: tone for row in drawn["rows"] for label, _, tone in row}
    assert drawn["kwargs"] == {"strip_if_crowded": False}
    assert asked == [("2002-03", False)]
    assert tones["FG%"] == "good"     # 51.3 vs 44.5
    assert tones["FT%"] == "bad"      # 71.0 vs 75.0
    assert tones["3P%"] is None       # only 22 attempts
    assert tones["PTS"] is None


def test_career_card_skips_league_averages(nba, player, monkeypatch):
    monkeypatch.setattr(league_averages, "league_averages", lambda *args: pytest.fail("career cards aren't colored"))
    drawn = {}
    monkeypatch.setattr(stat_card, "render_card", lambda *args, **kwargs: drawn.update(args=args, kwargs=kwargs) or b"")
    nba.draw_card(nba.calculate_career_stats(player("tim duncan"), "regular", with_card=True)[1])
    assert drawn["args"][3] == ["SAS"] and drawn["args"][6] == "SAS"      # teams, color_team
    assert drawn["kwargs"] == {"strip_if_crowded": True}


def test_card_is_sent_when_cp3_can_attach_files(nba):
    ctx = FakeContext(attach_files=True)
    asyncio.run(nba.stats_helper(ctx, ("tim", "duncan"), "regular"))
    assert len(ctx.sent) == 1 and isinstance(ctx.sent[0], discord.File)
    assert ctx.sent[0].filename == "stats.png"
    card = Image.open(io.BytesIO(ctx.sent[0].fp.read()))     # a real card, drawn offline
    assert card.format == "PNG" and card.width == stat_card.WIDTH


def test_embed_is_sent_when_cp3_cant_attach_files(nba, monkeypatch):
    monkeypatch.setattr(nba, "draw_card", lambda card: pytest.fail("no card without attach files"))
    ctx = FakeContext(attach_files=False)
    asyncio.run(nba.stats_helper(ctx, ("tim", "duncan"), "regular"))
    assert len(ctx.sent) == 1 and isinstance(ctx.sent[0], discord.Embed)


def test_embed_is_sent_when_the_card_fails(nba, monkeypatch):
    def broken(card):
        raise ValueError("drawing broke")
    monkeypatch.setattr(nba, "draw_card", broken)
    ctx = FakeContext(attach_files=True)
    asyncio.run(nba.sstats_helper(ctx, ("tim", "duncan", "2002"), "regular"))
    assert len(ctx.sent) == 1 and isinstance(ctx.sent[0], discord.Embed)


def test_seasons_list_is_still_an_embed(nba):
    ctx = FakeContext(attach_files=True)
    asyncio.run(nba.stats_helper(ctx, ("tim", "duncan"), "seasons"))
    assert len(ctx.sent) == 1 and isinstance(ctx.sent[0], discord.Embed)


def test_messages_are_still_sent_as_text(nba):
    ctx = FakeContext(attach_files=True)
    asyncio.run(nba.stats_helper(ctx, ("anthony", "bennett"), "post"))
    assert ctx.sent == ["**Anthony Bennett has not played in the playoffs.**"]
