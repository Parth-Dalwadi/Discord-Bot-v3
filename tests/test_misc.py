"""Tests for src/misc.py: the video commands, $math, and the voice clips ($crisis, $stepaside)."""
import ast
import asyncio
import json
import os
import re
import types

import discord
import pytest

from conftest import ROOT
from discord_fakes import FakeChannel, FakeClient, FakeContext, FakeGuild, FakeVoiceClient, call
from src import misc as misc_mod
from src import music as music_mod


@pytest.fixture
def misc(monkeypatch):
    monkeypatch.chdir(ROOT)   # the cog opens resources/ relative to the project folder
    return misc_mod.Misc(FakeClient())


# --------------------------------------------------------------------------
# Every file the code opens actually exists
# --------------------------------------------------------------------------

def referenced_resource_files():
    """Every "resources/..." path written in the bot's code, plus files load_json opens by name."""
    paths = set()
    for source in ["main.py"] + [os.path.join("src", f) for f in os.listdir(os.path.join(ROOT, "src")) if f.endswith(".py")]:
        tree = ast.parse(open(os.path.join(ROOT, source), encoding="utf-8").read())
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if node.value.startswith("resources/") and node.value != "resources/":
                    paths.add(node.value)
            if (isinstance(node, ast.Call) and getattr(node.func, "attr", None) == "load_json"
                    and node.args and isinstance(node.args[0], ast.Constant)):
                paths.add("resources/" + node.args[0].value)
    return sorted(paths)


def test_the_resource_scan_finds_the_files_we_know_about():
    found = referenced_resource_files()
    for known in ["resources/cp3.json", "resources/highlights.json", "resources/logos.json", "resources/sega-math.png"]:
        assert known in found


@pytest.mark.parametrize("path", referenced_resource_files())
def test_every_file_the_code_opens_exists(path):
    # Would have caught $math pointing at resources/math.png when the file was sega-math.png.
    assert os.path.isfile(os.path.join(ROOT, path)), f"{path} is used in the code but missing"


def test_resources_are_copied_into_the_docker_image():
    ignored = open(os.path.join(ROOT, ".dockerignore"), encoding="utf-8").read().split()
    assert not any(line.strip("/") in ("resources", "resources/*", "src") for line in ignored)


# --------------------------------------------------------------------------
# Video lists
# --------------------------------------------------------------------------

@pytest.mark.parametrize("name", ["cp3.json", "highlights.json"])
def test_video_lists_have_one_title_per_video(misc, name):
    data = misc.load_json(name)
    assert len(data["titles"]) == len(data["videos"]) > 0
    assert all(isinstance(t, str) and t.strip() for t in data["titles"])
    assert all(re.match(r"https?://", v) for v in data["videos"]), "every video must be a link"


@pytest.mark.parametrize("name", ["cp3", "highlights"])
def test_random_video_is_from_the_list(misc, name):
    videos = getattr(misc, name)["videos"]
    for _ in range(20):
        assert misc.random_video(name) in videos


@pytest.mark.parametrize("command, data", [("cp3", "cp3"), ("highlights", "highlights")])
def test_video_commands_post_one_link(misc, command, data):
    ctx = FakeContext(misc.client, FakeGuild())
    call(misc, command, ctx)
    assert len(ctx.sent) == 1 and ctx.sent[0] in getattr(misc, data)["videos"]


@pytest.mark.parametrize("command, name, data", [("allcp3", "CP3", "cp3"), ("allhighlights", "Highlights", "highlights")])
def test_full_lists_show_every_video_numbered(misc, command, name, data):
    ctx = FakeContext(misc.client, FakeGuild())
    call(misc, command, ctx)
    text = "".join(e.description for e in ctx.sent)
    titles, videos = getattr(misc, data)["titles"], getattr(misc, data)["videos"]
    for i, (title, video) in enumerate(zip(titles, videos), start=1):
        assert f"***{i}: [{title}]({video})***\n" in text
    assert ctx.sent[0].title == f"**{name}**"
    assert all(len(e.description) <= 4096 for e in ctx.sent)


def test_long_lists_are_split_under_discords_limit(misc):
    misc.cp3 = {"titles": [f"Video number {i} " + "x" * 100 for i in range(100)],
                "videos": [f"https://youtu.be/{i}" for i in range(100)]}
    embeds = misc.all_videos("CP3")
    assert len(embeds) > 1
    assert all(0 < len(e.description) <= 4096 for e in embeds)
    assert [e.title for e in embeds[1:]] == ["**CP3 Continued**"] * (len(embeds) - 1)
    text = "".join(e.description for e in embeds)
    assert all(f"***{i + 1}: [Video number {i} " in text for i in range(100))


def test_math_sends_the_picture(misc):
    ctx = FakeContext(misc.client, FakeGuild())
    call(misc, "math", ctx)
    [file] = ctx.sent
    assert isinstance(file, discord.File) and file.filename == "sega-math.png"


# --------------------------------------------------------------------------
# Voice clips: $crisis and $stepaside
# --------------------------------------------------------------------------

CRISIS = "https://www.youtube.com/watch?v=ubG3JWeYokI"
STEPASIDE = "https://www.youtube.com/watch?v=r5X2Qb4vbk8"


@pytest.fixture
def clip(monkeypatch):
    """A server with both cogs; playing a song just records it and marks the session as playing."""
    monkeypatch.chdir(ROOT)

    def build(bot_in_voice=False, user="same", music_works=True, can_join=True):
        client = FakeClient()
        music = client.add(music_mod.Music(client))
        misc = client.add(misc_mod.Misc(client))
        guild = FakeGuild()
        here, elsewhere = FakeChannel(guild, "here", can_join), FakeChannel(guild, "elsewhere")
        if bot_in_voice:
            guild.voice_client = FakeVoiceClient(guild, here if bot_in_voice == "same" else elsewhere)
            music.is_playing[guild.id] = False
            music.queue[guild.id] = []
        ctx = FakeContext(client, guild, {"same": here, "none": None}[user])
        played = []

        async def fake_play(self, ctx, *url):
            played.append(url)
            music.is_playing[ctx.guild.id] = music_works

        # Commands are copied per cog instance, so patch the callback on this cog's copy.
        monkeypatch.setattr(next(c for c in music.get_commands() if c.name == "play"), "callback", fake_play)
        return types.SimpleNamespace(music=music, misc=misc, guild=guild, ctx=ctx, played=played)

    return build


@pytest.mark.parametrize("command, url", [("crisis", CRISIS), ("stepaside", STEPASIDE)])
def test_clip_joins_plays_and_is_marked_to_leave(clip, command, url):
    s = clip()
    call(s.misc, command, s.ctx)
    assert s.guild.voice_client is not None and s.guild.voice_client.channel.name == "here"
    assert s.played == [(url,)]
    assert s.guild.id in s.music.leave_when_done


def test_clip_when_user_isnt_in_voice_just_posts_the_link(clip):
    s = clip(user="none")
    call(s.misc, "crisis", s.ctx)
    assert s.ctx.sent == [CRISIS] and s.played == [] and s.guild.voice_client is None


def test_clip_when_cp3_is_busy_elsewhere_doesnt_pull_it_away(clip):
    s = clip(bot_in_voice="elsewhere")
    call(s.misc, "crisis", s.ctx)
    assert s.ctx.sent == [CRISIS] and s.played == []
    assert s.guild.voice_client.channel.name == "elsewhere"


def test_clip_when_cp3_is_already_here_joins_the_queue_and_stays_after(clip):
    s = clip(bot_in_voice="same")
    call(s.misc, "crisis", s.ctx)
    assert s.played == [(CRISIS,)]
    assert s.guild.id not in s.music.leave_when_done   # it was already here, so it stays


def test_clip_that_fails_to_start_leaves_instead_of_sitting_there(clip):
    s = clip(music_works=False)
    call(s.misc, "crisis", s.ctx)
    assert s.played == [(CRISIS,)]
    assert s.guild.disconnects == 1


def test_clip_when_cp3_cant_join_stops_quietly(clip):
    s = clip(can_join=False)
    call(s.misc, "crisis", s.ctx)
    assert s.played == [] and s.guild.voice_client is None
    assert s.ctx.sent == ["**Make sure that CP3 can view the channel, connect to the channel, and speak in the channel!**"]
