"""Tests for main.py: the bot loads every cog and command, prefixes work, and DMs are ignored.

Importing main.py doesn't start the bot (it only starts when run directly), and the
database it sets up is a temporary one (see conftest.py).
"""
import asyncio
import types

import pytest

from discord_fakes import FakeClient, FakeContext, FakeGuild


@pytest.fixture(scope="module")
def bot():
    """main.py's real bot with all its cogs loaded, without logging in to Discord."""
    import os
    from conftest import ROOT
    old = os.getcwd()
    os.chdir(ROOT)   # the cogs read resources/ when they load
    try:
        import main
        asyncio.run(main.cogs_start())
    finally:
        os.chdir(old)
    return main


def test_all_cogs_load(bot):
    assert set(bot.client.cogs) == {"Music", "NBA", "LiveScores", "BoxScores", "Misc"}


# Commands people use, with their aliases, that must keep working. A rename or a clash
# between cogs shows up here.
EXPECTED = {
    "join": [], "leave": ["disconnect", "dc"], "play": ["add"], "skip": ["next"],
    "current": ["now", "np", "playing"], "pause": ["stop"], "resume": ["start"], "queue": ["q"],
    "shuffle": [], "clear": [], "remove": ["rm", "delete", "del"], "move": ["mv"], "swap": [],
    "cp3": [], "highlights": ["hl", "hls"], "allcp3": [], "allhighlights": ["allhl", "allhls"],
    "math": [], "crisis": [], "stepaside": [],
    "changeprefix": ["changesymbol", "changecommand"], "help": ["info", "information", "commands"],
    "games": [], "east": [], "west": [], "arena": [], "coach": ["headcoach"], "gm": ["generalmanager"],
    "owner": [], "stats": ["s"], "statspost": ["sp"], "cstats": ["careerstats", "cs"],
    "cstatspost": ["careerstatspost", "csp"], "sstats": ["seasonstats", "ss"],
    "sstatspost": ["seasonstatspost", "ssp"], "seasons": [], "postseasons": ["seasonspost"],
    "homerecord": ["home"], "awayrecord": ["away", "road", "roadrecord"],
    "orebounds": ["orebs"], "drebounds": ["drebs"], "freethrows": ["fts"],
    "livescores": ["live"], "box": ["boxscore"],
}


@pytest.mark.parametrize("name", EXPECTED)
def test_command_and_aliases_are_registered(bot, name):
    command = bot.client.get_command(name)
    assert command is not None, f"${name} is missing"
    for alias in EXPECTED[name]:
        assert bot.client.get_command(alias) is command, f"${alias} doesn't run ${name}"


def test_no_two_commands_share_a_name(bot):
    names = []
    for command in bot.client.walk_commands():
        names += [command.name, *command.aliases]
    assert len(names) == len(set(names))


def test_every_command_checks_the_bot_can_send_messages(bot):
    # Without this check, a command in a channel CP3 can't write to fails with a confusing error.
    missing = [c.name for c in bot.client.walk_commands()
               if not any("bot_has_permissions" in getattr(check, "__qualname__", "") for check in c.checks)]
    assert missing == []


# --------------------------------------------------------------------------
# Prefixes
# --------------------------------------------------------------------------

def message_in(guild_id):
    return types.SimpleNamespace(guild=types.SimpleNamespace(id=guild_id))


def test_new_server_gets_the_default_prefix(bot):
    assert bot.get_prefix(bot.client, message_in(111)) == "$"
    assert bot.db["guild_symbols"]["111"] == "$"


def test_server_uses_its_saved_prefix(bot):
    bot.db["guild_symbols"]["222"] = "!"
    assert bot.get_prefix(bot.client, message_in(222)) == "!"


def change_prefix(bot, prefix, admin):
    ctx = FakeContext(FakeClient(), FakeGuild(id=333), admin=admin)
    bot.db["guild_symbols"]["333"] = "$"
    asyncio.run(bot.changeprefix.callback(ctx, prefix))
    return ctx.sent, bot.db["guild_symbols"]["333"]


def test_admin_can_change_the_prefix(bot):
    assert change_prefix(bot, "!", admin=True) == (["**Prefix changed to !**"], "!")


def test_prefix_must_be_on_the_allowed_list(bot):
    sent, prefix = change_prefix(bot, "#", admin=True)
    assert sent == ["**Valid prefixes are: " + bot.db["symbols"] + "**"] and prefix == "$"


def test_only_admins_can_change_the_prefix(bot):
    assert change_prefix(bot, "!", admin=False) == (["**Only admins can change the prefix.**"], "$")


def test_allowed_prefixes_message_lists_every_symbol(bot):
    assert bot.db["symbols"].split(",  ") == list(bot.db["symbol_list"])


def test_joining_and_leaving_a_server_adds_and_removes_its_prefix(bot):
    guild = types.SimpleNamespace(id=444)
    asyncio.run(bot.on_guild_join(guild))
    assert bot.db["guild_symbols"]["444"] == "$"
    asyncio.run(bot.on_guild_remove(guild))
    assert "444" not in bot.db["guild_symbols"]


# --------------------------------------------------------------------------
# Messages
# --------------------------------------------------------------------------

@pytest.fixture
def processed(bot, monkeypatch):
    seen = []

    async def record(message):
        seen.append(message)
    monkeypatch.setattr(bot.client, "process_commands", record)
    return seen


def test_server_messages_are_processed(bot, processed):
    message = types.SimpleNamespace(author="someone", guild=object())
    asyncio.run(bot.on_message(message))
    assert processed == [message]


def test_direct_messages_are_ignored(bot, processed):
    asyncio.run(bot.on_message(types.SimpleNamespace(author="someone", guild=None)))
    assert processed == []


def test_bot_ignores_its_own_messages(bot, processed, monkeypatch):
    monkeypatch.setattr(type(bot.client), "user", property(lambda self: "CP3"))
    asyncio.run(bot.on_message(types.SimpleNamespace(author="CP3", guild=object())))
    assert processed == []


def test_help_text_mentions_every_section(bot):
    for section in ("General:", "Music:", "NBA:"):
        assert f"**__{section}__**" in bot.db["info"]
