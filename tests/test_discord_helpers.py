"""Tests for src/discord_helpers.py: the shared "CP3 is typing..." indicator."""
import asyncio

import pytest

from discord_fakes import FakeClient, FakeContext, FakeGuild
from src.discord_helpers import typing_indicator


@pytest.fixture
def ctx():
    return FakeContext(FakeClient(), FakeGuild())


def run(ctx, work):
    """Runs `work` inside typing_indicator(ctx) and returns what it returned."""
    async def go():
        async with typing_indicator(ctx):
            return work()
    return asyncio.run(go())


def test_typing_is_on_while_the_work_runs_and_off_after(ctx):
    seen = run(ctx, lambda: list(ctx.typing_log))
    assert seen == ["start"]                  # on during the work
    assert ctx.typing_log == ["start", "stop"]  # off afterward


def test_typing_turns_off_even_when_the_work_fails(ctx):
    def fail():
        raise ValueError("lookup broke")
    with pytest.raises(ValueError):           # the error still reaches the command
        run(ctx, fail)
    assert ctx.typing_log == ["start", "stop"]


def test_work_still_runs_when_discord_refuses_typing(ctx, caplog):
    ctx.typing_fails = True
    assert run(ctx, lambda: "stats") == "stats"
    assert ctx.typing_log == []               # never started, so nothing to stop
    assert "Couldn't show the typing indicator" in caplog.text
