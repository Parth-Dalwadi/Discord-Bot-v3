"""Small Discord helpers shared by more than one cog."""
import contextlib
import logging

log = logging.getLogger(__name__)


@contextlib.asynccontextmanager
async def typing_indicator(ctx):
  """Shows "CP3 is typing..." while the code inside runs.

  Use it around slow work (an NBA stats download, a YouTube lookup) so users see the bot
  reacting right away. If Discord refuses the typing request, carries on without it
  instead of failing the command.
  """
  try:
    typing = ctx.typing()
    await typing.__aenter__()
  except Exception:
    log.warning("Couldn't show the typing indicator", exc_info=True)
    typing = None
  try:
    yield
  finally:
    if typing is not None:
      await typing.__aexit__(None, None, None)
