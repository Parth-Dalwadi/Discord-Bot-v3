"""Draws the stats cards for a fixed list of tricky cases into one image, for a quick visual check
before a pull request (see docs/QA.md). Uses live NBA data, so run it from home, not the server:

    .venv/bin/python scripts/qa_gallery.py              # writes data/qa/gallery.png
    .venv/bin/python scripts/qa_gallery.py --out x.png

It only reads public NBA data (about 15 KB per case) and writes one PNG. Cases that answer with
a message instead of a card (e.g. "has not played in the playoffs") show that message as a tile.
"""
import argparse
import io
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image, ImageDraw   # noqa: E402

from src import nba as nba_module  # noqa: E402
from src import stat_card          # noqa: E402

MAC_OPTIMA = "/System/Library/Fonts/Optima.ttc"
ROOKIE = "AJ Dybantsa"   # update each season to a current rookie
# (what the user types, what it checks, lookup, mode, season). The player comes from the
# typed command, searched the way the bot searches, so a command that fails in Discord fails here.
CASES = [
  ("$stats lebron", "this season, green/red", "career", "seasonRegular", None),
  (f"$stats {ROOKIE.split()[-1].lower()}", "rookie", "career", "seasonRegular", None),
  ("$ss doncic 2024", "traded season: 2 logos", "season", "regular", "2024-25"),
  ("$ss massenburg 1991", "4 teams, old codes, no photo", "season", "regular", "1991-92"),
  ("$ssp michael jordan 1990", "old playoffs, colored from the table", "season", "post", "1990-91"),
  ("$cs tim duncan", "career, 1 team", "career", "regular", None),
  ("$cs kawhi", "career, 3 logos in the header", "career", "regular", None),
  ("$cs ish smith", "career, 13 teams: strip", "career", "regular", None),
  ("$cs gary payton", "old team: SEA text, Sonics green", "career", "regular", None),
  ("$cs wilt", "before 3-pointers: 3P% N/A", "career", "regular", None),
  ("$csp lebron", "career playoffs", "career", "post", None),
  ("$csp anthony bennett", "message: no playoffs", "career", "post", None),
]
TILE_WIDTH, GAP, CAPTION = stat_card.WIDTH, 20, 34


def typed_name(typed, kind):
  """The player's name in a command, as the bot reads it: the words after the command,
  minus the year for a season command ("$ss doncic 2024" -> "doncic")."""
  words = typed.split()[1:]
  return " ".join(words[:-1] if kind == "season" else words)


def lookup(nba, typed, kind, mode, season):
  """The bot's own lookup (what the command runs), retrying stats.nba.com's empty replies."""
  name = typed_name(typed, kind)
  player = nba.get_player(name)
  if player == []:
    return "Player not found: " + name
  for attempt in range(4):
    try:
      if kind == "career":
        return nba.calculate_career_stats(player, mode, True)
      return nba.get_specific_stats(player, mode, season, True)
    except json.JSONDecodeError:
      time.sleep(2)
  return "stats.nba.com sent empty replies 4 times"


def message_tile(text):
  tile = Image.new("RGB", (TILE_WIDTH, 120), (49, 51, 56))   # Discord's dark message color
  ImageDraw.Draw(tile).text((20, 60), text.replace("*", ""), font=stat_card.font(20, "Medium"),
                            fill=(242, 243, 245), anchor="lm")
  return tile


def main():
  parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
  parser.add_argument("--out", default=os.path.join("data", "qa", "gallery.png"))
  out = parser.parse_args().out
  if not os.path.exists(stat_card.OPTIMA_PATH) and os.path.exists(MAC_OPTIMA):
    stat_card.OPTIMA_PATH = MAC_OPTIMA   # the server's font, from the Mac's copy

  nba = nba_module.NBA(client=None)
  tiles = []
  for typed, checks, kind, mode, season in CASES:
    result = lookup(nba, typed, kind, mode, season)
    try:
      tile = message_tile(result) if isinstance(result, str) else Image.open(io.BytesIO(nba.draw_card(result[1])))
    except Exception as error:   # a drawing bug: show it instead of stopping the gallery
      tile = message_tile(f"CARD FAILED: {type(error).__name__}: {error}")
    print(f"{typed:24} {checks}")
    tiles.append((typed + "  -  " + checks, tile.convert("RGB")))
    time.sleep(0.6)   # be gentle with stats.nba.com

  rows = [tiles[i:i + 2] for i in range(0, len(tiles), 2)]
  heights = [CAPTION + max(t.height for _, t in row) for row in rows]
  sheet = Image.new("RGB", (2 * TILE_WIDTH + 3 * GAP, sum(heights) + GAP * (len(rows) + 1)), (255, 255, 255))
  draw, y = ImageDraw.Draw(sheet), GAP
  for row, height in zip(rows, heights):
    for i, (caption, tile) in enumerate(row):
      x = GAP + i * (TILE_WIDTH + GAP)
      draw.text((x, y), caption, font=stat_card.font(18, "Medium"), fill=(30, 30, 30))
      sheet.paste(tile, (x, y + CAPTION))
    y += height + GAP
  os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
  sheet.save(out)
  print("Saved", out)


if __name__ == "__main__":
  main()
