"""Tests for $box: the table, each reply, and the shared loop that keeps live box scores updated.

NBA's scoreboard and box scores are faked, so nothing touches the network.
"""
import asyncio
import types

import discord
import pytest

from discord_fakes import FakeTyping
from src import box_scores
from src import nba as nba_module


# ---------- data in the shape NBA's live feed uses (only the fields the bot reads) ----------

def player(name, minutes="PT30M00.00S", pts=0, reb=0, ast=0, stl=0, blk=0, played=True):
    return {"nameI": name, "played": "1" if played else "0",
            "statistics": {"minutes": minutes, "points": pts, "reboundsTotal": reb, "assists": ast,
                           "steals": stl, "blocks": blk}}


def box(status=2, text="Q3 5:12", away_score=70, home_score=68, away_players=None, home_players=None):
    return {"gameStatus": status, "gameStatusText": text,
            "awayTeam": {"teamTricode": "DEN", "teamCity": "Denver", "teamName": "Nuggets", "score": away_score,
                         "players": away_players or [player("N. Jokic", pts=20)]},
            "homeTeam": {"teamTricode": "LAL", "teamCity": "Los Angeles", "teamName": "Lakers", "score": home_score,
                         "players": home_players or [player("L. James", pts=18)]}}


def scoreboard_game(status=2, game_id="001", away="DEN", home="LAL", text="Q3 5:12"):
    return {"gameId": game_id, "gameStatus": status, "gameStatusText": text,
            "awayTeam": {"teamTricode": away}, "homeTeam": {"teamTricode": home}}


# ---------- fakes ----------

class FakeMessage:
    next_id = 1

    def __init__(self, channel, embed):
        FakeMessage.next_id += 1
        self.id, self.channel, self.embed = FakeMessage.next_id, channel, embed
        self.edits, self.edit_error = 0, None

    async def edit(self, embed=None):
        if self.edit_error:
            raise self.edit_error
        self.embed = embed
        self.edits += 1


class FakeChannelContext:
    """A command run in a text channel. .sent holds what CP3 sent (text or FakeMessage)."""

    def __init__(self, channel_id=500):
        self.channel = types.SimpleNamespace(id=channel_id)
        self.sent, self.typing_log, self.typing_fails = [], [], False

    def typing(self):
        return FakeTyping(self)

    async def send(self, content=None, embed=None):
        if embed is None:
            self.sent.append(content)
            return None
        message = FakeMessage(self.channel, embed)
        self.sent.append(message)
        return message


class NBAFeed:
    """Stands in for NBA's scoreboard and box scores. .fetches lists box score game ids fetched."""

    def __init__(self):
        self.games, self.boxes, self.fetches, self.error = [], {}, [], None

    def scoreboard(self):
        if self.error:
            raise self.error
        return types.SimpleNamespace(get_dict=lambda: {"scoreboard": {"games": self.games}})

    def boxscore(self, game_id):
        self.fetches.append(game_id)
        if self.error:
            raise self.error
        return types.SimpleNamespace(get_dict=lambda: {"game": self.boxes[game_id]})


@pytest.fixture
def setup(nba, monkeypatch):
    feed = NBAFeed()
    monkeypatch.setattr(box_scores.scoreboard, "ScoreBoard", feed.scoreboard)
    monkeypatch.setattr(box_scores.boxscore, "BoxScore", feed.boxscore)
    client = types.SimpleNamespace(get_cog=lambda name: nba)
    cog = box_scores.BoxScores(client)
    return types.SimpleNamespace(cog=cog, feed=feed, nba=nba)


def run(coro):
    return asyncio.run(coro)


async def box_command(cog, *name, channel_id=500):
    ctx = FakeChannelContext(channel_id)
    await cog.box.callback(cog, ctx, *name)
    return ctx.sent[0]


def http_error(cls, status):
    return cls(types.SimpleNamespace(status=status, reason="simulated"), "simulated")


# ---------- the table ----------

def test_table_lists_players_who_played_with_their_stats():
    team = {"players": [player("N. Jokic", "PT34M51.00S", 31, 12, 9, 1, 1),
                        player("J. Murray", "PT33M02.00S", 22, 3, 6, 2, 0),
                        player("C. Braun", played=False)]}
    assert box_scores.box_table(team) == (
        "```\n"
        "Player       MIN PTS REB AST STL BLK\n"
        "N. Jokic      34  31  12   9   1   1\n"
        "J. Murray     33  22   3   6   2   0\n"
        "```")


def test_long_names_are_cut_and_every_line_fits_a_phone():
    team = {"players": [player("S. Gilgeous-Alexander", "PT40M00.00S", 41, 10, 12, 3, 2),
                        player("G. Antetokounmpo", pts=34), player("D. Lillard", pts=27)]}
    lines = box_scores.box_table(team).split("\n")[1:-1]
    assert lines[1].startswith("S. Gilgeous… ")
    assert lines[2].startswith("G. Antetoko… ")
    assert lines[3].startswith("D. Lillard   ")
    assert all(len(line) <= 36 for line in lines)


def test_minutes_under_one_minute_show_as_zero():
    team = {"players": [player("A. Rookie", "PT00M45.00S", 2)]}
    assert box_scores.box_table(team).split("\n")[2] == "A. Rookie      0   2   0   0   0   0"


# ---------- the shared live_status helper ----------

@pytest.mark.parametrize("status, shown", [
    ("Q3 5:12", "Q3: 5:12"), ("Q4 :45.2", "Q4: 0:45.2"), ("Q2 :06.3", "Q2: 0:06.3"),
    ("Half", "Halftime"), ("Halftime", "Halftime"), ("Tipoff", "Tipoff"),
    ("Start of 1st Qtr", "Start of 1st Qtr"), ("End of 3rd Qtr", "End of 3rd Qtr"), ("OT1 2:10", "OT1: 2:10")])
def test_live_status(nba, status, shown):
    assert nba.live_status(status) == shown


# ---------- the command's replies ----------

def test_a_live_game_shows_both_teams_and_starts_updating(setup):
    setup.feed.games = [scoreboard_game()]
    setup.feed.boxes["001"] = box()
    message = run(box_command(setup.cog, "lakers"))
    embed = message.embed
    assert embed.title == "**Box Score: DEN 70 - 68 LAL**"
    assert embed.description == nba_module.LIVE_EMOJI + " `Q3: 5:12`"
    assert [field.name.split(" ", 1)[1] for field in embed.fields] == ["Denver Nuggets", "Los Angeles Lakers"]
    assert "N. Jokic" in embed.fields[0].value and "L. James" in embed.fields[1].value
    assert embed.footer.text == "Last updated"
    assert list(setup.cog.following["001"]) == [500]


def test_halftime_shows_the_pause_sign(setup):
    setup.feed.games = [scoreboard_game()]
    setup.feed.boxes["001"] = box(text="Half")
    message = run(box_command(setup.cog, "den"))
    assert message.embed.description == nba_module.HALFTIME_EMOJI + " `Halftime`"


def test_a_finished_game_shows_final_and_does_not_update(setup):
    setup.feed.games = [scoreboard_game(status=3, text="Final/OT")]
    setup.feed.boxes["001"] = box(status=3, text="Final/OT", away_score=121, home_score=119)
    message = run(box_command(setup.cog, "lakers"))
    assert message.embed.description == "`Final/OT`"
    assert message.embed.footer.text is None
    assert setup.cog.following == {}


def test_a_game_that_has_not_started(setup):
    setup.feed.games = [scoreboard_game(status=1, text="10:00 pm ET")]
    assert run(box_command(setup.cog, "lakers")) == "**DEN @ LAL hasn't started yet (10:00 pm ET).**"
    assert setup.feed.fetches == []                  # the NBA has no box score before tip-off


def test_a_team_without_a_game_today(setup):
    setup.feed.games = [scoreboard_game(away="BOS", home="NYK")]
    assert run(box_command(setup.cog, "lakers")) == "**LAL don't have a game today.**"


def test_unknown_team_and_bad_input(setup):
    assert run(box_command(setup.cog, "notateam")) == "**Team not found.**"
    assert run(box_command(setup.cog)) == "**Invalid input.**"


def test_the_nba_feed_failing(setup):
    setup.feed.error = RuntimeError("simulated: CDN down")
    assert run(box_command(setup.cog, "lakers")) == box_scores.UNAVAILABLE


# ---------- keeping live box scores updated ----------

def test_a_change_edits_the_message_and_no_change_does_not(setup):
    async def go():
        setup.feed.games = [scoreboard_game()]
        setup.feed.boxes["001"] = box()
        message = await box_command(setup.cog, "lakers")
        await setup.cog.update_all()                         # nothing changed
        assert message.edits == 0
        setup.feed.boxes["001"] = box(away_score=72, away_players=[player("N. Jokic", pts=22)])
        await setup.cog.update_all()
        assert message.edits == 1
        assert message.embed.title == "**Box Score: DEN 72 - 68 LAL**"
        assert "N. Jokic      30  22" in message.embed.fields[0].value
    run(go())


def test_one_fetch_per_game_however_many_channels_show_it(setup):
    async def go():
        setup.feed.games = [scoreboard_game(), scoreboard_game(game_id="002", away="BOS", home="NYK")]
        setup.feed.boxes["001"], setup.feed.boxes["002"] = box(), box()
        for channel_id in (500, 501, 502):                   # same game in 3 channels (any servers)
            await box_command(setup.cog, "lakers", channel_id=channel_id)
        await box_command(setup.cog, "celtics", channel_id=503)
        setup.feed.fetches.clear()
        await setup.cog.update_all()
        assert sorted(setup.feed.fetches) == ["001", "002"]
    run(go())


def test_the_final_update_is_the_last(setup):
    async def go():
        setup.feed.games = [scoreboard_game()]
        setup.feed.boxes["001"] = box()
        message = await box_command(setup.cog, "lakers")
        setup.feed.boxes["001"] = box(status=3, text="Final", away_score=110, home_score=104)
        await setup.cog.update_all()
        assert message.edits == 1
        assert message.embed.description == "`Final`"
        assert message.embed.footer.text is None              # "Updates live" is gone
        assert setup.cog.following == {}
        setup.feed.fetches.clear()
        await setup.cog.update_all()
        assert setup.feed.fetches == [] and message.edits == 1   # never touched again
    run(go())


def test_a_newer_box_in_the_same_channel_takes_over(setup):
    async def go():
        setup.feed.games = [scoreboard_game()]
        setup.feed.boxes["001"] = box()
        first = await box_command(setup.cog, "lakers")
        posted_at = first.embed.timestamp
        second = await box_command(setup.cog, "nuggets")      # same game, same channel
        assert first.edits == 1                               # its footer now says it stopped
        assert first.embed.footer.text == box_scores.REPLACED
        assert first.embed.timestamp == posted_at             # still shows when its numbers are from
        assert first.embed.title == second.embed.title        # numbers unchanged
        setup.feed.boxes["001"] = box(away_score=75)
        await setup.cog.update_all()
        assert (first.edits, second.edits) == (1, 1)          # only the newer one updates
        assert second.embed.footer.text == "Last updated"
    run(go())


def test_a_box_in_another_channel_does_not_stop_the_first(setup):
    async def go():
        setup.feed.games = [scoreboard_game()]
        setup.feed.boxes["001"] = box()
        first = await box_command(setup.cog, "lakers", channel_id=500)
        await box_command(setup.cog, "lakers", channel_id=501)
        assert first.edits == 0 and first.embed.footer.text == "Last updated"
        assert sorted(setup.cog.following["001"]) == [500, 501]
    run(go())


def test_a_replaced_message_that_was_deleted_does_not_break_the_new_one(setup):
    async def go():
        setup.feed.games = [scoreboard_game()]
        setup.feed.boxes["001"] = box()
        first = await box_command(setup.cog, "lakers")
        first.edit_error = http_error(discord.NotFound, 404)  # someone deleted it
        second = await box_command(setup.cog, "lakers")
        assert setup.cog.following["001"][500]["message"] is second
        setup.feed.boxes["001"] = box(away_score=75)
        await setup.cog.update_all()
        assert second.edits == 1
    run(go())


def test_a_deleted_message_stops_updating(setup):
    async def go():
        setup.feed.games = [scoreboard_game()]
        setup.feed.boxes["001"] = box()
        message = await box_command(setup.cog, "lakers")
        message.edit_error = http_error(discord.NotFound, 404)
        setup.feed.boxes["001"] = box(away_score=75)
        await setup.cog.update_all()
        assert setup.cog.following == {}
    run(go())


def test_a_failed_fetch_or_edit_is_tried_again(setup):
    async def go():
        setup.feed.games = [scoreboard_game()]
        setup.feed.boxes["001"] = box()
        message = await box_command(setup.cog, "lakers")
        setup.feed.boxes["001"] = box(away_score=75)
        setup.feed.error = RuntimeError("simulated: CDN hiccup")
        await setup.cog.update_all()
        setup.feed.error = None
        message.edit_error = http_error(discord.HTTPException, 500)
        await setup.cog.update_all()
        assert message.edits == 0 and "001" in setup.cog.following
        message.edit_error = None
        await setup.cog.update_all()
        assert message.edits == 1
    run(go())


def test_at_most_20_messages_update(setup, monkeypatch):
    monkeypatch.setattr(box_scores, "MAX_FOLLOWED", 2)
    async def go():
        setup.feed.games = [scoreboard_game()]
        setup.feed.boxes["001"] = box()
        for channel_id in (500, 501, 502):
            await box_command(setup.cog, "lakers", channel_id=channel_id)
        assert list(setup.cog.following["001"]) == [500, 501]
        await box_command(setup.cog, "lakers", channel_id=501)   # replacing one still works at the limit
        assert list(setup.cog.following["001"]) == [500, 501]
    run(go())


def test_updates_stop_after_4_hours(setup, monkeypatch):
    monkeypatch.setattr(box_scores, "MAX_FOLLOW_TIME", 0)
    async def go():
        setup.feed.games = [scoreboard_game()]
        setup.feed.boxes["001"] = box()
        message = await box_command(setup.cog, "lakers")
        setup.feed.fetches.clear()
        await setup.cog.update_all()
        assert setup.cog.following == {} and setup.feed.fetches == []
        assert message.embed.footer.text == box_scores.TIMED_OUT
    run(go())


def test_the_loop_ends_by_itself_when_nothing_is_live(setup, monkeypatch):
    monkeypatch.setattr(box_scores, "UPDATE_INTERVAL", 0)
    async def go():
        setup.feed.games = [scoreboard_game()]
        setup.feed.boxes["001"] = box()
        await box_command(setup.cog, "lakers")
        setup.feed.boxes["001"] = box(status=3, text="Final")   # ends on the first check
        await asyncio.wait_for(setup.cog.loop_task, timeout=2)
        assert setup.cog.following == {}
    run(go())
