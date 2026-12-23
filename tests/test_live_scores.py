"""Tests for src/live_scores.py: the live NBA scoreboard that updates itself during games.

NBA's feed, Discord channels and messages are all fakes, so these run offline. Time is
pinned with a fake clock, so "10 minutes before tip-off" etc. can be tested without waiting.
"""
import asyncio
import datetime
import types

import discord
import pytest

from db_store import db
from src import live_scores

UTC = datetime.timezone.utc
NOW = datetime.datetime(2026, 12, 25, 20, 0, tzinfo=UTC)   # 3 PM ET on Christmas Day


def at(hour, minute=0, day=25):
    return datetime.datetime(2026, 12, day, hour, minute, tzinfo=UTC)


def game(status=1, away="BOS", home="LAL", away_score=0, home_score=0, tip_off=at(23), text=None,
         game_id="001", leaders=("", "")):
    """One game in the shape NBA's live scoreboard uses (only the fields the bot reads)."""
    texts = {1: "6:00 pm ET", 2: "Q3 4:12", 3: "Final"}
    return {"gameId": game_id, "gameStatus": status, "gameStatusText": text or texts[status],
            "gameTimeUTC": tip_off.strftime("%Y-%m-%dT%H:%M:%SZ"), "seriesText": "",
            "awayTeam": {"teamTricode": away, "score": away_score},
            "homeTeam": {"teamTricode": home, "score": home_score},
            "gameLeaders": {
                "awayLeaders": {"name": leaders[0], "teamTricode": away, "points": 30, "rebounds": 8, "assists": 5},
                "homeLeaders": {"name": leaders[1], "teamTricode": home, "points": 28, "rebounds": 11, "assists": 7}}}


def http_error(cls, status):
    return cls(types.SimpleNamespace(status=status, reason="simulated"), "simulated")


# ---------- fakes ----------

class FakeMessage:
    def __init__(self, channel, id, embed):
        self.channel, self.id, self.embed = channel, id, embed


class FakeChannel:
    """A text channel: records messages sent and edited. Set .edit_error / .send_error to fail."""
    next_id = 1000

    def __init__(self, id, can_post=True):
        self.id, self.mention = id, f"<#{id}>"
        self.can_post = can_post
        self.messages = {}          # message id -> latest embed
        self.sent, self.edits = [], []
        self.edit_error = self.send_error = None

    def permissions_for(self, member):
        return types.SimpleNamespace(view_channel=True, send_messages=self.can_post, embed_links=self.can_post)

    async def send(self, embed=None):
        if self.send_error:
            raise self.send_error
        FakeChannel.next_id += 1
        self.messages[FakeChannel.next_id] = embed
        self.sent.append(FakeChannel.next_id)
        return FakeMessage(self, FakeChannel.next_id, embed)

    def get_partial_message(self, message_id):
        channel = self

        class Partial:
            async def edit(self, embed=None):
                if channel.edit_error:
                    raise channel.edit_error
                if message_id not in channel.messages:
                    raise http_error(discord.NotFound, 404)
                channel.messages[message_id] = embed
                channel.edits.append(message_id)
        return Partial()


class FakeClient:
    def __init__(self, nba_cog):
        self.channels = {}
        self.nba_cog = nba_cog

    def get_channel(self, id):
        return self.channels.get(id)

    def get_cog(self, name):
        assert name == "NBA"
        return self.nba_cog


class Feed:
    """Stands in for NBA's live scoreboard. Set .date and .games; .calls counts fetches."""
    def __init__(self):
        self.date, self.games, self.calls, self.error = "2026-12-25", [], 0, None

    def fetch(self):
        self.calls += 1
        if self.error:
            raise self.error
        return self.date, [dict(g) for g in self.games]


@pytest.fixture
def setup(nba, monkeypatch):
    """A LiveScores cog with a fake client, feed and clock, and no server signed up yet."""
    db["live_scores"] = {}
    feed = Feed()
    monkeypatch.setattr(live_scores, "fetch_scoreboard", feed.fetch)
    monkeypatch.setattr(discord.utils, "utcnow", lambda: NOW)
    client = FakeClient(nba)
    cog = live_scores.LiveScores(client)

    def add_server(guild_id="1", channel_id=500):
        channel = FakeChannel(channel_id)
        client.channels[channel_id] = channel
        db["live_scores"][guild_id] = {"channel": channel_id, "message": None, "date": None}
        return channel

    yield types.SimpleNamespace(cog=cog, feed=feed, client=client, add_server=add_server)
    db["live_scores"] = {}


def check(cog):
    """Runs one live-scores check and returns how long it wants to sleep."""
    return asyncio.run(cog.update_all())


# ---------- when to check next (no calls unless something can change) ----------

def test_checks_every_30_seconds_while_a_game_is_on():
    assert live_scores.seconds_until_next_check([game(3), game(2)], NOW) == 30


def test_sleeps_until_10_minutes_before_the_next_tip_off():
    # 3 PM ET now, tip-off 7 PM ET (00:00 UTC the next day): sleep until 6:50 PM ET, 3 h 50 min.
    seconds = live_scores.seconds_until_next_check([game(1, tip_off=at(0, day=26))], NOW)
    assert seconds == 3 * 3600 + 50 * 60


def test_picks_the_earliest_upcoming_tip_off():
    games = [game(3), game(1, tip_off=at(23, 30)), game(1, tip_off=at(22, 0))]
    assert live_scores.seconds_until_next_check(games, NOW) == (at(21, 50) - NOW).total_seconds()


@pytest.mark.parametrize("tip_off", [at(20, 5), at(19, 0)], ids=["starts in 5 min", "late to start"])
def test_checks_every_30_seconds_near_or_past_tip_off(tip_off):
    assert live_scores.seconds_until_next_check([game(1, tip_off=tip_off)], NOW) == 30


def test_a_postponed_game_is_ignored():
    # Still "scheduled" 4 hours after its tip-off time: don't check every 30 s all night.
    assert live_scores.seconds_until_next_check([game(1, tip_off=at(16)), game(3)], NOW) is None


@pytest.mark.parametrize("games", [[], [game(3), game(3)]], ids=["no games", "all final"])
def test_done_for_the_day(games):
    assert live_scores.seconds_until_next_check(games, NOW) is None


@pytest.mark.parametrize("now, wake", [(at(6), at(17, 5)), (at(18), at(17, 5, day=26))],
                         ids=["after the last game (1 AM ET)", "after today's switch"])
def test_sleeps_until_the_feed_shows_the_next_day(now, wake):
    assert live_scores.seconds_until_new_day(now) == (wake - now).total_seconds()


def test_readable_date():
    assert live_scores.readable_date("2026-12-25") == "December 25, 2026"
    assert live_scores.readable_date("2027-01-05") == "January 5, 2027"


def test_fetch_scoreboard_reads_nba_feed(monkeypatch):
    class Board:
        def get_dict(self):
            return {"scoreboard": {"gameDate": "2026-12-25", "games": [game()]}}
    monkeypatch.setattr(live_scores.scoreboard, "ScoreBoard", Board)
    assert live_scores.fetch_scoreboard() == ("2026-12-25", [game()])


# ---------- checks: no wasted calls ----------

def test_no_call_at_all_when_no_server_has_live_scores_on(setup):
    setup.feed.games = [game(2)]
    assert check(setup.cog) is None          # sleep until $livescores wakes it
    assert setup.feed.calls == 0


def test_one_fetch_serves_every_server(setup):
    first, second = setup.add_server("1", 500), setup.add_server("2", 600)
    setup.feed.games = [game(2)]
    check(setup.cog)
    assert setup.feed.calls == 1
    assert len(first.sent) == 1 and len(second.sent) == 1


def test_no_games_today_posts_nothing_and_sleeps_until_the_next_day(setup):
    channel = setup.add_server()
    assert check(setup.cog) == live_scores.seconds_until_new_day(NOW)
    assert channel.sent == []


def test_after_the_last_game_it_waits_for_the_next_day_then_retries_until_it_appears(setup):
    setup.add_server()
    setup.feed.games = [game(3)]
    assert check(setup.cog) == live_scores.seconds_until_new_day(NOW)
    # Woke up, but the feed still shows the same (finished) day: look again in 30 minutes.
    assert check(setup.cog) == live_scores.FEED_NOT_UPDATED_RETRY


# ---------- posting and editing ----------

def test_first_check_posts_the_scoreboard_and_remembers_it(setup):
    channel = setup.add_server()
    setup.feed.games = [game(2, away_score=50, home_score=48)]
    assert check(setup.cog) == 30
    [message_id] = channel.sent
    assert db["live_scores"]["1"]["message"] == message_id
    assert db["live_scores"]["1"]["date"] == "2026-12-25"
    embed = channel.messages[message_id]
    assert embed.title == "**Live NBA Scores on December 25, 2026:**"
    assert "BOS 50 - 48 LAL" in embed.description


def test_nothing_changed_means_no_edit(setup):
    channel = setup.add_server()
    setup.feed.games = [game(2, away_score=50)]
    check(setup.cog)
    check(setup.cog)
    assert len(channel.sent) == 1 and channel.edits == []


def test_a_score_change_edits_the_same_message(setup):
    channel = setup.add_server()
    setup.feed.games = [game(2, away_score=50)]
    check(setup.cog)
    setup.feed.games = [game(2, away_score=53)]
    check(setup.cog)
    [message_id] = channel.sent                      # no second message
    assert channel.edits == [message_id]
    assert "BOS 53 - 0 LAL" in channel.messages[message_id].description


def test_a_new_day_gets_a_new_message(setup):
    channel = setup.add_server()
    setup.feed.games = [game(3)]
    check(setup.cog)
    setup.feed.date, setup.feed.games = "2026-12-26", [game(1)]
    check(setup.cog)
    assert len(channel.sent) == 2                    # yesterday's finals stay in the channel
    assert db["live_scores"]["1"]["date"] == "2026-12-26"


def test_after_a_restart_it_catches_up_on_a_live_game_in_the_same_message(setup, nba):
    channel = setup.add_server()
    setup.feed.games = [game(2, away_score=10)]
    check(setup.cog)
    [message_id] = channel.sent

    # Deploy or 1 PM start: a brand-new cog, while the game is already on.
    restarted = live_scores.LiveScores(setup.client)
    setup.feed.games = [game(2, away_score=61)]
    assert check(restarted) == 30
    assert channel.sent == [message_id]              # no duplicate message
    assert channel.edits == [message_id]
    assert "BOS 61 - 0 LAL" in channel.messages[message_id].description


def test_bot_starting_while_a_game_is_already_on_posts_right_away(setup):
    channel = setup.add_server()                     # turned on earlier, nothing posted yet today
    setup.feed.games = [game(2, away_score=48, home_score=45)]
    check(setup.cog)
    assert len(channel.sent) == 1


def test_final_games_show_their_top_scorers(setup):
    channel = setup.add_server()
    setup.feed.games = [game(3, away_score=110, home_score=104, leaders=("Jayson Tatum", "Luka Doncic")),
                        game(2, away="NYK", home="MIA", game_id="002", leaders=("Jalen Brunson", "Bam Adebayo"))]
    check(setup.cog)
    embed = channel.messages[channel.sent[0]]
    assert [field.name for field in embed.fields] == ["BOS @ LAL top scorers"]   # live game: none yet
    assert embed.fields[0].value == ("BOS: Jayson Tatum 30 PTS, 8 REB, 5 AST\n"
                                     "LAL: Luka Doncic 28 PTS, 11 REB, 7 AST")


# ---------- things going wrong ----------

def test_deleted_message_is_posted_again(setup):
    channel = setup.add_server()
    setup.feed.games = [game(2, away_score=1)]
    check(setup.cog)
    channel.messages.clear()                         # someone deleted it
    setup.feed.games = [game(2, away_score=3)]
    check(setup.cog)
    assert len(channel.sent) == 2
    assert db["live_scores"]["1"]["message"] == channel.sent[1]


def test_lost_permission_turns_live_scores_off_for_that_server_only(setup):
    blocked, fine = setup.add_server("1", 500), setup.add_server("2", 600)
    blocked.send_error = http_error(discord.Forbidden, 403)
    setup.feed.games = [game(2)]
    check(setup.cog)
    assert "1" not in db["live_scores"]
    assert "2" in db["live_scores"] and len(fine.sent) == 1


def test_deleted_channel_turns_live_scores_off_there(setup):
    setup.add_server("1", 500)
    del setup.client.channels[500]
    setup.feed.games = [game(2)]
    check(setup.cog)
    assert "1" not in db["live_scores"]


def test_a_temporary_discord_error_is_retried_on_the_next_check(setup):
    channel = setup.add_server()
    setup.feed.games = [game(2, away_score=1)]
    check(setup.cog)
    channel.edit_error = http_error(discord.HTTPException, 500)
    setup.feed.games = [game(2, away_score=3)]
    check(setup.cog)                                 # fails, but live scores stay on
    assert "1" in db["live_scores"]
    channel.edit_error = None
    check(setup.cog)                                 # same scores, but not shown yet: try again
    assert len(channel.edits) == 1
    assert "BOS 3 - 0 LAL" in channel.messages[channel.sent[0]].description


# ---------- the background loop ----------

def test_loop_starts_on_ready_and_only_once(setup, monkeypatch):
    started = []

    async def fake_run_loop():
        started.append(1)
        await asyncio.sleep(3600)
    monkeypatch.setattr(setup.cog, "run_loop", fake_run_loop)

    async def scenario():
        await setup.cog.on_ready()
        await setup.cog.on_ready()                   # a reconnect fires on_ready again
        await asyncio.sleep(0)
        assert len(started) == 1
        await setup.cog.cog_unload()
    asyncio.run(scenario())


def test_loop_keeps_going_after_a_failed_check(setup, monkeypatch):
    monkeypatch.setattr(live_scores, "ERROR_INTERVAL", 0.01)
    results = [RuntimeError("NBA feed broke"), 0.01, asyncio.CancelledError()]

    async def fake_update_all():
        result = results.pop(0)
        if isinstance(result, BaseException):
            raise result
        return result
    monkeypatch.setattr(setup.cog, "update_all", fake_update_all)

    with pytest.raises(asyncio.CancelledError):      # how the test stops the loop
        asyncio.run(setup.cog.run_loop())
    assert results == []                             # it ran again after the error


def test_turning_live_scores_on_wakes_the_loop(setup):
    async def scenario():
        sleeping = asyncio.create_task(asyncio.wait_for(setup.cog.wake_up.wait(), timeout=None))
        await asyncio.sleep(0)
        setup.cog.wake_up.set()
        await asyncio.wait_for(sleeping, timeout=1)  # woke up immediately, not hours later
    asyncio.run(scenario())


# ---------- the $livescores command ----------

@pytest.fixture
def command(setup):
    """Runs $livescores in a channel (id 700 by default), as an admin or not; returns the replies."""
    def run(*args, admin=True, channel=None):
        channel = channel or FakeChannel(700)
        sent = []

        async def send(content):
            sent.append(content)
        ctx = types.SimpleNamespace(
            guild=types.SimpleNamespace(id=1, me=None), channel=channel, prefix="$", send=send,
            message=types.SimpleNamespace(author=types.SimpleNamespace(
                guild_permissions=types.SimpleNamespace(administrator=admin))))
        asyncio.run(setup.cog.livescores.callback(setup.cog, ctx, *args))
        return sent
    return run


def test_admin_turns_live_scores_on_in_this_channel_and_the_loop_wakes(setup, command):
    assert command() == ["**Live scores turned on in this channel.**"]
    assert db["live_scores"]["1"] == {"channel": 700, "message": None, "date": None}
    assert setup.cog.wake_up.is_set()


def test_already_on_in_this_channel(setup, command):
    setup.add_server("1", 700)
    assert command() == ["**Live scores are already on in this channel.**"]
    assert not setup.cog.wake_up.is_set()


def test_moves_to_this_channel(setup, command):
    setup.add_server("1", 500)
    assert command() == ["**Live scores moved to this channel.**"]
    assert db["live_scores"]["1"] == {"channel": 700, "message": None, "date": None}
    assert setup.cog.wake_up.is_set()


def test_admin_turns_live_scores_off(setup, command):
    setup.add_server("1", 500)
    assert command("off") == ["**Live scores turned off.**"]
    assert "1" not in db["live_scores"]
    assert command("OFF") == ["**Live scores are already off.**"]


def test_other_text_shows_how_to_use_it(setup, command):
    assert command("#nba-scores") == ["**Use `$livescores` in the channel you want them in, "
                                      "or `$livescores off` to turn them off.**"]
    assert db["live_scores"] == {}


@pytest.mark.parametrize("args", [(), ("off",), ("whatever",)], ids=["on", "off", "other"])
def test_non_admins_cant_use_it(setup, command, args):
    setup.add_server("1", 500)
    assert command(*args, admin=False) == ["**Only admins can turn live scores on or off.**"]
    assert db["live_scores"]["1"]["channel"] == 500        # unchanged
    assert not setup.cog.wake_up.is_set()


def test_channel_without_embed_links(setup, command):
    reply = command(channel=FakeChannel(800, can_post=False))
    assert reply == ["**CP3 needs the Embed Links permission in this channel to show live scores.**"]
    assert db["live_scores"] == {}
