"""Tests for src/music.py.

Real playback needs Discord's voice servers, YouTube and ffmpeg, so those are faked
(tests/discord_fakes.py): the tests check what the bot DECIDES and what it tells the voice
connection to do, not whether audio comes out. YouTube lookups are replaced with a saved
song, and yt-dlp/ffmpeg processes with a recorder of the command line they'd run.
"""
import asyncio
import json
import time
import types

import pytest

from discord_fakes import FakeChannel, FakeClient, FakeContext, FakeGuild, FakeVoiceClient, call
from src import music as music_mod


def song(title, duration="3:00"):
    """A queue entry, in the same shape $play stores: [url, title, channel, duration, thumbnail, info, fetched_at]."""
    url = f"https://youtu.be/{title}"
    return [url, f"[{title}]({url})", "Some Channel", duration, "https://thumb/" + title, None, 0]


def titles(queue):
    return [entry[1].split("]")[0].lstrip("[") for entry in queue]


@pytest.fixture
def make(monkeypatch):
    """Builds a server with CP3 and a user in some situation.

    bot_in_voice: is CP3 in a voice channel.  user: "same" / "other" channel, or "none".
    playing: None = no music session in this server; True/False = session, playing or idle.
    queue: titles of songs waiting in the queue.
    """
    monkeypatch.delenv("YTDLP_COOKIES", raising=False)

    def build(bot_in_voice=True, user="same", admin=False, playing=None, queue=(), paused=False):
        client = FakeClient()
        music = client.add(music_mod.Music(client))
        guild = FakeGuild()
        bot_channel, other_channel = FakeChannel(guild, "music"), FakeChannel(guild, "other")
        if bot_in_voice:
            guild.voice_client = FakeVoiceClient(guild, bot_channel)
            guild.voice_client.paused = paused
        author_channel = {"same": bot_channel, "other": other_channel, "none": None}[user]
        ctx = FakeContext(client, guild, author_channel, admin)
        if playing is not None:
            music.is_playing[guild.id] = playing
            music.queue[guild.id] = [song(t) for t in queue]
            if playing:
                music.title[guild.id] = "[Now Playing](https://youtu.be/now)"
                music.channel[guild.id] = "Now Channel"
                music.duration[guild.id] = "4:05"
                music.thumbnail[guild.id] = "https://thumb/now"
        return types.SimpleNamespace(music=music, ctx=ctx, guild=guild, client=client,
                                     bot_channel=bot_channel, other_channel=other_channel)

    return build


# --------------------------------------------------------------------------
# The checks every queue command makes before doing anything
# --------------------------------------------------------------------------

# command -> (args, messages for each situation). Situations:
#   no_session:   CP3 has no music session in this server
#   nothing:      a session, but nothing playing (skip/current/pause/resume) or an empty queue (the rest)
#   wrong_place:  the user isn't in CP3's voice channel (checked with "not in voice" and "other channel")
CHECKS = {
    "skip": ((), {
        "no_session": "**Not in a voice chat - nothing to skip.**",
        "nothing": "**No songs in queue.**",
        "wrong_place": "**Can't skip a song if you're not in the same voice channel.**"}),
    "pause": ((), {
        "no_session": "**Not in a voice chat - no song to pause.**",
        "nothing": "**No song to pause.**",
        "wrong_place": "**Can't pause the song if you're not in the same voice channel.**"}),
    "resume": ((), {
        "no_session": "**Not in a voice chat - no song to resume.**",
        "nothing": "**No song to resume.**",
        "wrong_place": "**Can't resume the song if you're not in the same voice channel.**"}),
    "shuffle": ((), {
        "no_session": "**Not in a voice chat - queue is empty.**",
        "nothing": "**Queue is empty.**",
        "wrong_place": "**Can't shuffle the queue if you're not in the same voice channel.**"}),
    "clear": ((), {
        "no_session": "**Not in a voice chat - queue is already empty.**",
        "nothing": "**Queue is already empty.**",
        "wrong_place": "**Can't clear the queue if you're not in the same voice channel.**"}),
    "remove": (("1",), {
        "no_session": "**Not in a voice chat - queue is empty.**",
        "nothing": "**Queue is empty.**",
        "wrong_place": "**Can't remove a song from the queue if you're not in the same voice channel.**"}),
    "move": (("1", "2"), {
        "no_session": "**Not in a voice chat - queue is empty.**",
        "nothing": "**Queue is empty.**",
        "wrong_place": "**Can't move or swap a video if you're not in the same voice channel.**"}),
    "swap": (("1", "2"), {
        "no_session": "**Not in a voice chat - queue is empty.**",
        "nothing": "**Queue is empty.**",
        "wrong_place": "**Can't move or swap a video if you're not in the same voice channel.**"}),
}
# skip/pause/resume look at "is something playing"; the others at "is the queue empty".
NEEDS_PLAYING = {"skip", "pause", "resume"}


@pytest.mark.parametrize("name", CHECKS)
def test_no_music_session(make, name):
    args, messages = CHECKS[name]
    s = make(bot_in_voice=False, playing=None)
    call(s.music, name, s.ctx, *args)
    assert s.ctx.sent == [messages["no_session"]]


@pytest.mark.parametrize("name", CHECKS)
def test_nothing_to_act_on(make, name):
    args, messages = CHECKS[name]
    if name in NEEDS_PLAYING:
        s = make(playing=False)
    else:
        s = make(playing=True, queue=[])
    call(s.music, name, s.ctx, *args)
    assert s.ctx.sent == [messages["nothing"]]


@pytest.mark.parametrize("user", ["none", "other"])
@pytest.mark.parametrize("name", CHECKS)
def test_user_not_in_cp3s_channel_is_refused(make, name, user):
    args, messages = CHECKS[name]
    s = make(user=user, playing=True, queue=["A", "B", "C"])
    call(s.music, name, s.ctx, *args)
    assert s.ctx.sent == [messages["wrong_place"]]
    assert titles(s.music.queue[s.guild.id]) == ["A", "B", "C"]   # nothing changed
    assert s.guild.voice_client.stops == 0 and not s.guild.voice_client.paused


@pytest.mark.parametrize("user", ["none", "other"])
@pytest.mark.parametrize("name", CHECKS)
def test_admins_can_act_from_anywhere(make, name, user):
    args, messages = CHECKS[name]
    s = make(user=user, admin=True, playing=True, queue=["A", "B", "C"])
    call(s.music, name, s.ctx, *args)
    assert messages["wrong_place"] not in s.ctx.sent
    assert s.ctx.sent  # it did something and replied


# --------------------------------------------------------------------------
# What each command does when it's allowed
# --------------------------------------------------------------------------

def test_skip_stops_the_current_song(make):
    s = make(playing=True)
    call(s.music, "skip", s.ctx)
    assert s.guild.voice_client.stops == 1   # stopping triggers play_next, which starts the next song
    assert s.ctx.sent == ["**Song has been skipped.**"]


def test_pause_and_resume(make):
    s = make(playing=True)
    call(s.music, "pause", s.ctx)
    assert s.guild.voice_client.paused and s.ctx.sent[-1] == "**CP3 has stopped playing.**"
    call(s.music, "pause", s.ctx)
    assert s.ctx.sent[-1] == "**Song is already paused.**"
    call(s.music, "resume", s.ctx)
    assert not s.guild.voice_client.paused and s.ctx.sent[-1] == "**CP3 has resumed playing.**"
    call(s.music, "resume", s.ctx)
    assert s.ctx.sent[-1] == "**Song is already being played.**"


def test_current_shows_the_playing_song(make):
    s = make(playing=True)
    call(s.music, "current", s.ctx)
    [embed] = s.ctx.sent
    assert embed.title == "**Current Song:**"
    assert embed.description == "***[Now Playing](https://youtu.be/now)***"
    assert [(f.name, f.value) for f in embed.fields] == [
        ("**Channel:**", "***Now Channel***"), ("**Duration:**", "***4:05***")]
    assert embed.thumbnail.url == "https://thumb/now"


@pytest.mark.parametrize("playing, message", [
    (None, "**Not in a voice chat - nothing is being played currently.**"),
    (False, "**No song is being played currently.**")])
def test_current_with_nothing_playing(make, playing, message):
    s = make(bot_in_voice=playing is not None, playing=playing)
    call(s.music, "current", s.ctx)
    assert s.ctx.sent == [message]


def test_clear_empties_the_queue(make):
    s = make(playing=True, queue=["A", "B"])
    call(s.music, "clear", s.ctx)
    assert s.music.queue[s.guild.id] == []
    assert s.ctx.sent == ["**Queue has been cleared.**"]


def test_shuffle_keeps_the_same_songs_and_shows_the_queue(make):
    s = make(playing=True, queue=["A", "B", "C", "D", "E"])
    call(s.music, "shuffle", s.ctx)
    assert sorted(titles(s.music.queue[s.guild.id])) == ["A", "B", "C", "D", "E"]
    assert s.ctx.sent[0].title == "**Queue:**"


def test_shuffle_needs_two_songs(make):
    s = make(playing=True, queue=["A"])
    call(s.music, "shuffle", s.ctx)
    assert s.ctx.sent == ["**Need more than one song in queue to shuffle.**"]


def test_remove_takes_out_the_right_song(make):
    s = make(playing=True, queue=["A", "B", "C"])
    call(s.music, "remove", s.ctx, "2")
    assert titles(s.music.queue[s.guild.id]) == ["A", "C"]
    [embed] = s.ctx.sent
    assert embed.title == "**Song Removed:**" and "B" in embed.description
    assert embed.thumbnail.url == "https://thumb/B"


@pytest.mark.parametrize("pos, message", [
    ("0", "**Position 0 is invalid.**"),
    ("4", "**Position 4 is invalid.**"),
    ("two", "**Invalid input.**"),
    ("-1", "**Invalid input.**"),
])
def test_remove_bad_position(make, pos, message):
    s = make(playing=True, queue=["A", "B", "C"])
    call(s.music, "remove", s.ctx, pos)
    assert s.ctx.sent == [message]
    assert titles(s.music.queue[s.guild.id]) == ["A", "B", "C"]


@pytest.mark.parametrize("name, args, expected", [
    ("move", ("1", "3"), ["B", "C", "A", "D"]),   # move forward: A lands at position 3
    ("move", ("4", "1"), ["D", "A", "B", "C"]),   # move back: D lands at position 1
    ("move", ("2", "3"), ["A", "C", "B", "D"]),
    ("swap", ("1", "4"), ["D", "B", "C", "A"]),
    ("swap", ("3", "2"), ["A", "C", "B", "D"]),
])
def test_move_and_swap_reorder_the_queue(make, name, args, expected):
    s = make(playing=True, queue=["A", "B", "C", "D"])
    call(s.music, name, s.ctx, *args)
    assert titles(s.music.queue[s.guild.id]) == expected
    assert s.ctx.sent[0].title == "**Queue:**"   # shows the new order


@pytest.mark.parametrize("name", ["move", "swap"])
@pytest.mark.parametrize("args, message", [
    (("0", "2"), "**Positions are not valid.**"),
    (("1", "5"), "**Positions are not valid.**"),
    (("2", "2"), "**Positions are not valid.**"),
    (("a", "2"), "**Invalid inputs.**"),
    (("1", "b"), "**Invalid inputs.**"),
])
def test_move_and_swap_bad_positions(make, name, args, message):
    s = make(playing=True, queue=["A", "B", "C", "D"])
    call(s.music, name, s.ctx, *args)
    assert s.ctx.sent == [message]
    assert titles(s.music.queue[s.guild.id]) == ["A", "B", "C", "D"]


# --------------------------------------------------------------------------
# $queue display
# --------------------------------------------------------------------------

def test_queue_lists_songs_in_order_with_durations(make):
    s = make(playing=True, queue=["A", "B"])
    s.music.queue[s.guild.id][1][3] = "10:30"
    call(s.music, "queue", s.ctx)
    [embed] = s.ctx.sent
    assert embed.title == "**Queue:**"
    assert embed.description == ("***1. [A](https://youtu.be/A) | `3:00`***\n\n"
                                 "***2. [B](https://youtu.be/B) | `10:30`***\n\n")
    assert embed.footer.text == "Page 1/1"


def test_queue_doesnt_double_bold_titles_that_already_have_stars(make):
    s = make(playing=True, queue=["A"])
    s.music.queue[s.guild.id][0][1] = "***already bold***"
    call(s.music, "queue", s.ctx)
    assert s.ctx.sent[0].description == "1. ***already bold*** ***| `3:00`***\n\n"


def test_long_queue_is_split_into_pages_under_discords_limit(make):
    s = make(playing=True, queue=[f"Song{i:02d}" + "x" * 150 for i in range(60)])
    call(s.music, "queue", s.ctx)
    embeds = s.ctx.sent
    assert len(embeds) > 1
    assert all(len(e.description) <= 4096 for e in embeds)   # Discord rejects longer descriptions
    assert [e.footer.text for e in embeds] == [f"Page {i}/{len(embeds)}" for i in range(1, len(embeds) + 1)]
    assert embeds[1].title == "**Queue Continued:**"
    text = "".join(e.description for e in embeds)
    assert all(f"***{i}. " in text for i in range(1, 61))     # every song listed once


@pytest.mark.parametrize("playing, queue, message", [
    (None, (), "**Not in a voice chat - no songs in queue.**"),
    (True, (), "**No songs in queue.**")])
def test_queue_when_empty(make, playing, queue, message):
    s = make(bot_in_voice=playing is not None, playing=playing, queue=queue)
    call(s.music, "queue", s.ctx)
    assert s.ctx.sent == [message]


# --------------------------------------------------------------------------
# $play
# --------------------------------------------------------------------------

def found(title="Song A", duration=245):
    """What a YouTube lookup returns (only the fields $play uses)."""
    return {"url": "https://audio/" + title, "webpage_url": "https://youtube.com/watch?v=" + title,
            "title": title, "channel": "Uploader", "duration": duration, "thumbnail": "https://thumb/" + title}


@pytest.fixture
def playable(make, monkeypatch):
    """A session with fake YouTube lookups; returns (setup, looked_up_queries)."""
    def build(lookup=None, **kwargs):
        s = make(**kwargs)
        queries = []
        def fake_lookup(url):
            queries.append(url)
            return lookup(url) if lookup else found()
        monkeypatch.setattr(s.music, "lookup", fake_lookup)
        monkeypatch.setattr(s.music, "ytdlp_source", lambda url, info=None, fetched_at=None: ("SOURCE", url))
        return s, queries
    return build


def test_play_when_idle_starts_right_away(playable):
    s, queries = playable(playing=False)
    call(s.music, "play", s.ctx, "song", "a")
    assert queries == [("song", "a")]
    assert s.guild.voice_client.played == [("SOURCE", "https://youtube.com/watch?v=Song A")]
    assert s.music.is_playing[s.guild.id] is True
    assert s.music.title[s.guild.id] == "[Song A](https://youtube.com/watch?v=Song A)"
    assert s.music.duration[s.guild.id] == "4:05"
    assert s.ctx.sent[-1].title == "**Current Song:**"   # announces it


def test_play_when_busy_adds_to_the_queue(playable):
    s, _ = playable(playing=True, queue=["A"])
    call(s.music, "play", s.ctx, "song")
    assert s.guild.voice_client.played == []
    assert len(s.music.queue[s.guild.id]) == 2
    [embed] = s.ctx.sent
    assert embed.title == "**Song added:**"
    assert ("**Queue Position:**", "***2***") in [(f.name, f.value) for f in embed.fields]


@pytest.mark.parametrize("seconds, shown", [(5, "0:05"), (61, "1:01"), (245, "4:05"), (600, "10:00"), (3725, "62:05")])
def test_play_formats_durations(playable, seconds, shown):
    s, _ = playable(lookup=lambda url: found(duration=seconds), playing=False)
    call(s.music, "play", s.ctx, "x")
    assert s.music.duration[s.guild.id] == shown


def test_play_says_so_when_the_video_cant_be_found(playable):
    def broken(url):
        raise Exception("Sign in to confirm you're not a bot")
    s, _ = playable(lookup=broken, playing=False)
    call(s.music, "play", s.ctx, "x")
    assert s.ctx.sent == ["**Either link is not valid, or video was not located.**"]
    assert s.music.is_playing[s.guild.id] is False


def test_play_handles_cp3_leaving_during_the_lookup(playable):
    holder = {}
    def slow_lookup(url):
        holder["s"].guild.voice_client.connected = False   # someone used $dc while YouTube was answering
        return found()
    s, _ = playable(lookup=slow_lookup, playing=False)
    holder["s"] = s
    call(s.music, "play", s.ctx, "x")
    assert s.ctx.sent == ["**CP3 left the voice channel before the song could start.**"]
    assert s.guild.voice_client.played == []


@pytest.mark.parametrize("kwargs, message", [
    (dict(bot_in_voice=False), "**Not in a channel - can't play a video.**"),
    (dict(user="none", playing=False), "**Can't play a video if you're not in the same channel.**"),
    (dict(user="other", playing=False), "**Can't play a video if you're not in the same channel.**"),
])
def test_play_refused(playable, kwargs, message):
    s, queries = playable(**kwargs)
    call(s.music, "play", s.ctx, "x")
    assert s.ctx.sent == [message]
    assert queries == []   # didn't even ask YouTube


def test_admin_can_play_from_another_channel(playable):
    s, _ = playable(user="other", admin=True, playing=False)
    call(s.music, "play", s.ctx, "x")
    assert len(s.guild.voice_client.played) == 1


def test_typing_shows_during_the_youtube_lookup(playable):
    holder = {}
    seen = []
    def watching_lookup(url):
        seen.append(list(holder["s"].ctx.typing_log))
        return found()
    s, _ = playable(lookup=watching_lookup, playing=False)
    holder["s"] = s
    call(s.music, "play", s.ctx, "x")
    assert seen == [["start"]]                    # on while searching YouTube
    assert s.ctx.typing_log == ["start", "stop"]  # off before the song is announced


def test_typing_turns_off_when_the_video_cant_be_found(playable):
    def broken(url):
        raise Exception("Sign in to confirm you're not a bot")
    s, _ = playable(lookup=broken, playing=False)
    call(s.music, "play", s.ctx, "x")
    assert s.ctx.typing_log == ["start", "stop"]


@pytest.mark.parametrize("kwargs", [dict(bot_in_voice=False), dict(user="none", playing=False),
                                    dict(user="other", playing=False)])
def test_no_typing_when_play_is_refused(playable, kwargs):
    s, _ = playable(**kwargs)
    call(s.music, "play", s.ctx, "x")
    assert s.ctx.typing_log == []


def test_play_still_works_when_discord_refuses_typing(playable):
    s, _ = playable(playing=False)
    s.ctx.typing_fails = True
    call(s.music, "play", s.ctx, "x")
    assert len(s.guild.voice_client.played) == 1


# --------------------------------------------------------------------------
# play_next: what happens when a song ends
# --------------------------------------------------------------------------

def test_next_song_starts_when_one_ends(make, monkeypatch):
    s = make(playing=True, queue=["A", "B"])
    monkeypatch.setattr(s.music, "ytdlp_source", lambda url, info=None, fetched_at=None: ("SOURCE", url))
    s.music.play_next(s.ctx)
    assert s.guild.voice_client.played == [("SOURCE", "https://youtu.be/A")]
    assert s.music.title[s.guild.id] == "[A](https://youtu.be/A)"
    assert titles(s.music.queue[s.guild.id]) == ["B"]
    # when A ends, discord.py calls the "after" callback, which plays B
    s.guild.voice_client.after(None)
    assert s.guild.voice_client.played[-1] == ("SOURCE", "https://youtu.be/B")
    assert s.music.queue[s.guild.id] == []


def test_queue_running_out_leaves_cp3_idle_in_the_channel(make):
    s = make(playing=True, queue=[])
    s.music.play_next(s.ctx)
    assert s.music.is_playing[s.guild.id] is False
    assert s.guild.voice_client is not None   # normal sessions stay in the channel


def test_play_next_after_disconnect_does_nothing(make):
    s = make(bot_in_voice=False, playing=None)
    s.music.play_next(s.ctx)   # must not crash: on_voice_state_update already cleaned up


def run_with_loop(s, steps):
    """Runs play_next steps with a real event loop, which leave-when-done needs to disconnect."""
    async def main():
        s.client.loop = asyncio.get_running_loop()
        for step in steps:
            step()
            await asyncio.sleep(0.01)
    asyncio.run(main())


def test_leave_when_done_disconnects_after_the_last_song(make):
    s = make(playing=True, queue=[])
    s.music.leave_when_done.add(s.guild.id)       # set by $crisis / $stepaside
    run_with_loop(s, [lambda: s.music.play_next(s.ctx)])
    assert s.guild.disconnects == 1


def test_a_song_queued_after_a_clip_turns_it_into_a_normal_session(make, monkeypatch):
    # Regression: $crisis then $play ff16 away, then skipping both, used to make CP3 leave.
    s = make(playing=True, queue=["ff16 away"])
    monkeypatch.setattr(s.music, "ytdlp_source", lambda url, info=None, fetched_at=None: "SOURCE")
    s.music.leave_when_done.add(s.guild.id)
    run_with_loop(s, [lambda: s.music.play_next(s.ctx),    # the clip ends -> ff16 starts
                      lambda: s.music.play_next(s.ctx)])   # ff16 is skipped -> queue empty
    assert s.guild.id not in s.music.leave_when_done
    assert s.guild.disconnects == 0


# --------------------------------------------------------------------------
# $join and $leave
# --------------------------------------------------------------------------

def test_join_connects_to_the_users_channel(make):
    s = make(bot_in_voice=False)
    call(s.music, "join", s.ctx)
    assert s.guild.voice_client.channel is s.bot_channel
    assert s.music.queue[s.guild.id] == [] and s.music.is_playing[s.guild.id] is False


def test_join_moves_from_another_channel_and_clears_the_queue(make):
    s = make(user="other", playing=True, queue=["A"])
    call(s.music, "join", s.ctx)
    assert s.guild.voice_client.channel is s.other_channel
    assert s.music.queue[s.guild.id] == []


def test_join_when_already_there(make):
    s = make(playing=False)
    call(s.music, "join", s.ctx)
    assert s.ctx.sent == ["**Already in the voice channel.**"]


def test_join_needs_the_user_in_voice(make):
    s = make(bot_in_voice=False, user="none")
    call(s.music, "join", s.ctx)
    assert s.ctx.sent == ["**You're not in a voice channel.**"]


def test_join_without_permission_to_connect(make):
    s = make(bot_in_voice=False)
    s.bot_channel.can_join = False
    call(s.music, "join", s.ctx)
    assert s.ctx.sent == ["**Make sure that CP3 can view the channel, connect to the channel, and speak in the channel!**"]
    assert s.guild.voice_client is None


@pytest.mark.parametrize("kwargs, left, message", [
    (dict(), True, None),
    (dict(user="other"), False, "**Can't disconnect the bot unless you're in the same channel.**"),
    (dict(user="none"), False, "**Can't disconnect the bot unless you're in the same channel.**"),
    (dict(user="other", admin=True), True, None),
    (dict(bot_in_voice=False), False, "**Already not in voice channel.**"),
])
def test_leave(make, kwargs, left, message):
    s = make(**kwargs)
    call(s.music, "leave", s.ctx)
    assert (s.guild.disconnects == 1) is left
    assert s.ctx.sent == ([message] if message else [])


# --------------------------------------------------------------------------
# Cleanup when CP3 leaves voice, and leaving an empty channel
# --------------------------------------------------------------------------

class Member:
    def __init__(self, name, bot=False):
        self.name, self.bot = name, bot

    def __str__(self):
        return self.name


def voice_event(s, member, after_channel):
    """Runs on_voice_state_update the way discord.py would, inside a running event loop."""
    async def main():
        member.guild = s.guild
        await s.music.on_voice_state_update(member, None, types.SimpleNamespace(channel=after_channel))
    asyncio.run(main())


def test_cp3_leaving_voice_clears_the_servers_music_state(make):
    s = make(playing=True, queue=["A"])
    s.music.leave_when_done.add(s.guild.id)
    s.guild.voice_client = None
    voice_event(s, Member("CP3#0084", bot=True), None)
    for state in (s.music.is_playing, s.music.queue, s.music.title, s.music.channel,
                  s.music.duration, s.music.thumbnail):
        assert s.guild.id not in state
    assert s.guild.id not in s.music.leave_when_done


def test_someone_else_leaving_doesnt_clear_cp3s_state(make):
    s = make(playing=True, queue=["A"])
    s.bot_channel.members = [Member("CP3#0084", bot=True), Member("friend")]
    voice_event(s, Member("someone"), None)
    assert titles(s.music.queue[s.guild.id]) == ["A"]


def alone_scenario(make, monkeypatch, steps):
    """Runs voice events with a 0.1-second 'alone' countdown instead of 5 minutes."""
    monkeypatch.setattr(music_mod, "ALONE_TIMEOUT", 0.1)
    s = make(playing=True)
    friend = Member("friend")
    s.bot_channel.members = [Member("CP3#0084", bot=True), friend]

    async def main():
        await steps(s, friend, lambda: s.music.check_alone(s.guild))
    asyncio.run(main())
    return s


def test_cp3_leaves_once_the_channel_has_been_empty_for_the_timeout(make, monkeypatch):
    async def steps(s, friend, event):
        s.bot_channel.members.remove(friend); event()
        await asyncio.sleep(0.2)
    s = alone_scenario(make, monkeypatch, steps)
    assert s.guild.disconnects == 1 and s.music.alone_timers == {}


def test_cp3_stays_if_someone_comes_back_in_time(make, monkeypatch):
    async def steps(s, friend, event):
        s.bot_channel.members.remove(friend); event()
        await asyncio.sleep(0.05)
        s.bot_channel.members.append(friend); event()
        await asyncio.sleep(0.2)
    s = alone_scenario(make, monkeypatch, steps)
    assert s.guild.disconnects == 0 and s.music.alone_timers == {}


def test_lots_of_joining_and_leaving_runs_only_one_countdown(make, monkeypatch):
    async def steps(s, friend, event):
        for _ in range(5):
            s.bot_channel.members.remove(friend); event()
            s.bot_channel.members.append(friend); event()
        s.bot_channel.members.remove(friend); event(); event(); event()
        assert len(s.music.alone_timers) == 1
        await asyncio.sleep(0.2)
    s = alone_scenario(make, monkeypatch, steps)
    assert s.guild.disconnects == 1


def test_other_bots_dont_count_as_people(make, monkeypatch):
    async def steps(s, friend, event):
        s.bot_channel.members.remove(friend)
        s.bot_channel.members.append(Member("OtherBot", bot=True)); event()
        await asyncio.sleep(0.2)
    s = alone_scenario(make, monkeypatch, steps)
    assert s.guild.disconnects == 1


def test_no_countdown_while_someone_is_there(make, monkeypatch):
    async def steps(s, friend, event):
        event()
        await asyncio.sleep(0.2)
    s = alone_scenario(make, monkeypatch, steps)
    assert s.guild.disconnects == 0 and s.music.alone_timers == {}


def test_countdown_is_cancelled_if_cp3_is_disconnected_first(make, monkeypatch):
    async def steps(s, friend, event):
        s.bot_channel.members.remove(friend); event()
        await asyncio.sleep(0.02)
        await s.guild.voice_client.disconnect(); event()   # someone used $dc
        await asyncio.sleep(0.2)
    s = alone_scenario(make, monkeypatch, steps)
    assert s.guild.disconnects == 1 and s.music.alone_timers == {}   # only the $dc, no second disconnect


# --------------------------------------------------------------------------
# Looking songs up on YouTube, and building the playback command
# --------------------------------------------------------------------------

class FakeYoutubeDL:
    """Stands in for yt_dlp.YoutubeDL and remembers what it was asked."""
    asked = []

    def __init__(self, options):
        self.options = options

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def extract_info(self, query, download):
        FakeYoutubeDL.asked.append(query)
        info = {"title": "T", "automatic_captions": {"en": "..."}, "subtitles": {}, "heatmap": [1, 2]}
        return {"entries": [info]} if query.startswith("ytsearch:") else info

    def sanitize_info(self, info):
        return dict(info)


@pytest.mark.parametrize("words, asked", [
    (("https://www.youtube.com/watch?v=abc",), "https://www.youtube.com/watch?v=abc"),
    (("youtu.be/abc",), "youtu.be/abc"),             # has "/" or "." -> treated as a link
    (("lofi",), "ytsearch:lofi"),                   # one plain word -> search
    (("ff16", "away"), "ytsearch:ff16 away"),       # several words -> search for all of them
])
def test_lookup_turns_input_into_a_link_or_a_search(make, monkeypatch, words, asked):
    s = make()
    FakeYoutubeDL.asked = []
    monkeypatch.setattr(music_mod.youtube_dl, "YoutubeDL", FakeYoutubeDL)
    info = s.music.lookup(words)
    assert FakeYoutubeDL.asked == [asked]
    assert info["title"] == "T"


def test_lookup_drops_big_unused_fields(make, monkeypatch):
    s = make()
    monkeypatch.setattr(music_mod.youtube_dl, "YoutubeDL", FakeYoutubeDL)
    info = s.music.lookup(("lofi",))
    assert not {"automatic_captions", "subtitles", "heatmap"} & set(info)


class FakePopen:
    """Stands in for subprocess.Popen: records the command and anything written to stdin."""
    last = None

    def __init__(self, command, stdin=None, stdout=None, stderr=None):
        self.command = command
        self.stdin_data = b""
        self.stdin = self if stdin is not None else None
        self.stdout = "STDOUT"
        FakePopen.last = self

    def write(self, data):
        self.stdin_data += data

    def close(self):
        pass


@pytest.fixture
def source_builder(make, monkeypatch):
    s = make()
    monkeypatch.setattr(music_mod.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(music_mod, "YTDLPOpusAudio", lambda process, **kwargs: ("AUDIO", process))
    return s.music


def test_fresh_lookup_is_reused_instead_of_asking_youtube_again(source_builder):
    info = {"title": "T", "url": "https://audio"}
    source_builder.ytdlp_source("https://youtu.be/T", info, time.time())
    command = FakePopen.last.command
    assert command[-2:] == ["--load-info-json", "-"]
    assert "https://youtu.be/T" not in command
    assert json.loads(FakePopen.last.stdin_data) == info


def test_old_lookup_is_redone_by_url(source_builder):
    stale = time.time() - music_mod.LOOKUP_MAX_AGE - 1   # YouTube's stream links expire
    source_builder.ytdlp_source("https://youtu.be/T", {"title": "T"}, stale)
    assert FakePopen.last.command[-1] == "https://youtu.be/T"
    assert "--load-info-json" not in FakePopen.last.command
    assert FakePopen.last.stdin is None


def test_no_saved_lookup_uses_the_url(source_builder):
    source_builder.ytdlp_source("https://youtu.be/T")
    assert FakePopen.last.command[-1] == "https://youtu.be/T"


def test_cookies_are_passed_to_yt_dlp_when_set(source_builder):
    source_builder.ytdlp_source("https://youtu.be/T")
    assert "--cookies" not in FakePopen.last.command
    source_builder.YDL_OPTIONS["cookiefile"] = "/app/cookies.txt"
    source_builder.ytdlp_source("https://youtu.be/T")
    command = FakePopen.last.command
    assert command[command.index("--cookies") + 1] == "/app/cookies.txt"


def test_cookie_setting_is_read_from_the_environment(monkeypatch):
    monkeypatch.setenv("YTDLP_COOKIES", "/app/cookies.txt")
    assert music_mod.Music(FakeClient()).YDL_OPTIONS["cookiefile"] == "/app/cookies.txt"
    monkeypatch.delenv("YTDLP_COOKIES")
    assert "cookiefile" not in music_mod.Music(FakeClient()).YDL_OPTIONS


@pytest.mark.parametrize("title, shown", [("Song", "***Song***"), ("***Bold***", "***Bold***")])
def test_has_star_adds_bold_only_when_missing(make, title, shown):
    assert make().music.has_star(title) == shown
