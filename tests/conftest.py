"""Shared test setup.

The NBA cog is tested against saved copies of real NBA data (tests/fixtures/),
so the tests are fast, give the same result every run, and never touch the
network. tests/record_fixtures.py refreshes those files.
"""
import asyncio
import atexit
import json
import os
import re
import shutil
import tempfile

# Point the bot's database at a throwaway file BEFORE anything imports db_store (main.py
# does), so the tests can never read or change the real data/db.json.
_test_db_dir = tempfile.mkdtemp(prefix="cp3-test-db-")
os.environ["DB_PATH"] = os.path.join(_test_db_dir, "db.json")
atexit.register(shutil.rmtree, _test_db_dir, ignore_errors=True)

import pytest
import requests

from discord_fakes import FakeTyping

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURE_DIR = os.path.join(ROOT, "tests", "fixtures")


class SavedPlayerProfile:
    """Stands in for nba_api's PlayerProfileV2, returning the saved JSON."""

    def __init__(self, player_id, **kwargs):
        path = os.path.join(FIXTURE_DIR, f"playerprofilev2_{player_id}.json")
        if not os.path.exists(path):
            raise FileNotFoundError(
                f"No saved data for player {player_id}. Add them to tests/record_fixtures.py and run it.")
        with open(path, encoding="utf-8") as file:
            self._data = json.load(file)

    def get_dict(self):
        return self._data


@pytest.fixture(autouse=True)
def no_network(request, monkeypatch):
    """Offline tests must never reach the NBA API by accident."""
    if request.node.get_closest_marker("live"):
        return

    def refuse(*args, **kwargs):
        raise RuntimeError("This test tried to use the network. Use saved fixture data instead.")

    monkeypatch.setattr(requests.sessions.Session, "request", refuse)


@pytest.fixture
def nba(monkeypatch):
    """A real NBA cog whose PlayerProfileV2 reads saved data."""
    monkeypatch.chdir(ROOT)  # the cog opens resources/logos.json by relative path
    from src import nba as nba_module

    monkeypatch.setattr(nba_module.playerprofilev2, "PlayerProfileV2", SavedPlayerProfile)
    return nba_module.NBA(client=None)


class FakePermissions:
    def __init__(self, attach_files):
        self.attach_files = attach_files


class FakeTextChannel:
    """A channel where CP3 may or may not attach files (stats cards need that)."""

    def __init__(self, attach_files):
        self.attach_files = attach_files

    def permissions_for(self, member):
        return FakePermissions(self.attach_files)


class FakeContext:
    """Records what a command sends, in place of a Discord channel.

    By default CP3 can't attach files here, so stats commands send their text embed; pass
    attach_files=True to get the stats card (sent as a discord.File) instead.
    """

    def __init__(self, attach_files=False):
        self.sent = []
        self.typing_log = []
        self.typing_fails = False
        self.channel = FakeTextChannel(attach_files)
        self.me = object()

    def typing(self):
        return FakeTyping(self)

    async def send(self, content=None, embed=None, file=None):
        self.sent.append(file if file is not None else embed if embed is not None else content)


@pytest.fixture
def run_command():
    """Runs a cog helper such as nba.sstats_helper and returns everything it sent."""

    def run(helper, *args):
        ctx = FakeContext()
        asyncio.run(helper(ctx, *args))
        return ctx.sent

    return run


def stat_values(embed):
    """Turns a stats embed into {"GP": "81", "PTS": "23.3", "FG%": "0.513", ...}.

    Ignores the *** and ` formatting, so tests check the numbers, not the styling.
    """
    text = " ".join(field.value for field in embed.fields)
    text = text.replace("*", "").replace("`", "")
    return dict(re.findall(r"([A-Z0-9%]+): ([0-9.]+|N/A|None)", text))
