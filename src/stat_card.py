"""Draws a player's stats as a PNG card (used by the stats commands).

Only drawing lives here: nba.py works out the numbers and the colors, then calls render_card.
If anything here fails, nba.py falls back to the text embed.
"""
import functools
import hashlib
import io
import logging
import os
import re
import unicodedata

import requests
from PIL import Image, ImageDraw, ImageFont

log = logging.getLogger(__name__)

# Optima isn't in git: it's copied onto the server by hand and mounted into fonts/ (see
# docker-compose.yml). Without it (tests, other machines) the card uses Inter, which is in git.
OPTIMA_PATH = "fonts/Optima.ttc"
OPTIMA_FACES = {"Regular": 0, "Medium": 1, "Bold": 4}   # Optima Regular, Bold, ExtraBlack
INTER_PATH = "resources/fonts/Inter.ttf"                 # SIL Open Font License, see resources/fonts/OFL.txt

HEADSHOT_URL = "https://cdn.nba.com/headshots/nba/latest/260x190/{}.png"   # free, no proxy needed
NO_PHOTO_ID = 0   # the NBA sends a gray silhouette for players without a photo, this one included
LOGO_URL = "https://cdn.discordapp.com/emojis/{}.png?size=96"   # the team logo emojis in logos.json
DOWNLOAD_TIMEOUT = 5

WIDTH = 600
MARGIN = 28
HEADER_HEIGHT = 114
NAME_Y = 12
SUBTITLE_MIDDLE = 81    # the season line and logos share this center line, just below the name
LOGO_SIZE = 44
MIN_LOGO_SIZE = 24      # smaller than this and the logos turn into text ("DAL / LAL")
PHOTO_SIZE = (175, HEADER_HEIGHT)
ROW_HEIGHT = 78
COLUMN_WIDTH = 95

BASE = (20, 21, 24)              # near-black, where the team-color gradient fades to
LABEL_COLOR = (181, 186, 193)
VALUE_COLOR = (242, 243, 245)
TONE_COLORS = {"good": (87, 242, 135), "bad": (237, 66, 69)}
DEFAULT_COLOR = 0x1D428A         # NBA blue, for teams not in TEAM_COLORS (e.g. old teams)
MAX_TINT_BRIGHTNESS = 0.30       # light colors (silver, gold) are darkened so white text stays readable
# The stripe and gradient color of the team a player (last) played for that season.
TEAM_COLORS = {
  "ATL": 0xE03A3E, "BKN": 0x777D84, "BOS": 0x007A33, "CHA": 0x00788C, "CHI": 0xCE1141,
  "CLE": 0x860038, "DAL": 0x00538C, "DEN": 0xFEC524, "DET": 0xC8102E, "GSW": 0x1D428A,
  "HOU": 0xCE1141, "IND": 0xFDBB30, "LAC": 0xC8102E, "LAL": 0x552583, "MEM": 0x5D76A9,
  "MIA": 0x98002E, "MIL": 0x00471B, "MIN": 0x236192, "NOP": 0x85714D, "NYK": 0xF58426,
  "OKC": 0x007AC1, "ORL": 0x0077C0, "PHI": 0x006BB6, "PHX": 0xE56020, "POR": 0xE03A3E,
  "SAC": 0x5A2D81, "SAS": 0xC4CED4, "TOR": 0xCE1141, "UTA": 0x753BBD, "WAS": 0xE31837,
}

_silhouette_hash = None


@functools.lru_cache(maxsize=None)   # load each size/weight once, not on every card
def font(size, weight):
  """weight is "Regular" (season line), "Medium" (labels) or "Bold" (name and numbers)."""
  if os.path.exists(OPTIMA_PATH):
    return ImageFont.truetype(OPTIMA_PATH, size, index=OPTIMA_FACES[weight])
  f = ImageFont.truetype(INTER_PATH, size)
  f.set_variation_by_name(weight)   # Inter is one variable font with named weights
  return f


def plain(text):
  """Drops accents ("Dončić" -> "Doncic"): Optima has no letters like č or ć."""
  return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


def _download(url):
  response = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=DOWNLOAD_TIMEOUT)
  response.raise_for_status()
  return response.content


def fetch_headshot(player_id):
  """The player's photo, or None if the NBA has none (it sends a silhouette) or the CDN fails."""
  global _silhouette_hash
  try:
    data = _download(HEADSHOT_URL.format(player_id))
    if _silhouette_hash is None:
      _silhouette_hash = hashlib.sha256(_download(HEADSHOT_URL.format(NO_PHOTO_ID))).hexdigest()
    if hashlib.sha256(data).hexdigest() == _silhouette_hash:
      return None
    return Image.open(io.BytesIO(data)).convert("RGBA")
  except Exception:
    log.info("No headshot for player %s", player_id, exc_info=True)
    return None


@functools.lru_cache(maxsize=64)   # 30 teams: each logo is downloaded once
def fetch_logo(emoji):
  """A team logo from its emoji in logos.json ("<:LAL:1083...>"), or None if that fails."""
  try:
    emoji_id = re.search(r":(\d+)>", emoji).group(1)
    return Image.open(io.BytesIO(_download(LOGO_URL.format(emoji_id)))).convert("RGBA")
  except Exception:
    log.info("No logo for %s", emoji, exc_info=True)
    return None


def team_colors(team):
  """(stripe color, gradient color) for a team."""
  value = TEAM_COLORS.get(team, DEFAULT_COLOR)
  stripe = ((value >> 16) & 255, (value >> 8) & 255, value & 255)
  brightness = (0.2126 * stripe[0] + 0.7152 * stripe[1] + 0.0722 * stripe[2]) / 255
  if brightness <= MAX_TINT_BRIGHTNESS:
    return stripe, stripe
  return stripe, tuple(int(c * MAX_TINT_BRIGHTNESS / brightness) for c in stripe)


def blend(a, b, amount):
  return tuple(int(a[i] + (b[i] - a[i]) * amount) for i in range(3))


def fit_font(draw, text, max_width, size, weight, min_size=20):
  """The largest font size (down to min_size) at which text fits max_width."""
  while size > min_size and draw.textlength(text, font=font(size, weight)) > max_width:
    size -= 2
  return font(size, weight)


def draw_teams(card, draw, x, max_x, teams, logos):
  """Draws the teams after the season line: logos ("[DAL] / [LAL]"), shrunk to fit before the
  photo, or text codes ("DAL / LAL") if any logo is missing or they can't fit."""
  separator_font = font(22, "Regular")
  separator = draw.textlength("/", font=separator_font) + 16   # "/" with 8 px on each side
  gaps = separator * (len(teams) - 1)
  size = min(LOGO_SIZE, int((max_x - x - gaps) / len(teams)))
  if all(logos) and size >= MIN_LOGO_SIZE:
    for i, logo in enumerate(logos):
      if i:
        draw.text((x + 8, SUBTITLE_MIDDLE), "/", font=separator_font, fill=LABEL_COLOR, anchor="lm")
        x += separator
      logo = logo.copy()
      logo.thumbnail((size, size))
      card.alpha_composite(logo, (int(x), SUBTITLE_MIDDLE - logo.height // 2))
      x += size
  else:
    text = " / ".join(teams)
    draw.text((x, SUBTITLE_MIDDLE), text, font=fit_font(draw, text, max_x - x, 22, "Medium", 14),
              fill=VALUE_COLOR, anchor="lm")


def render_card(name, subtitle, rows, teams=(), logos=(), photo=None):
  """Returns PNG bytes.

  rows: a list of rows, each a list of (label, text, tone) where tone is None, "good" or "bad".
  teams: the season's teams in order (["DAL", "LAL"]); the card takes the last one's colors.
    Empty for career cards.
  logos: a logo image (from fetch_logo) or None for each team.
  photo: a PIL image (from fetch_headshot) or None.
  """
  name, subtitle = plain(name), plain(subtitle)
  stripe, tint = team_colors(teams[-1] if teams else None)
  height = HEADER_HEIGHT + 22 + ROW_HEIGHT * len(rows)
  card = Image.new("RGBA", (WIDTH, height))
  draw = ImageDraw.Draw(card)

  top = blend(BASE, tint, 0.6)   # team color at the top, fading to near-black at the bottom
  for y in range(height):
    draw.line([(0, y), (WIDTH, y)], fill=blend(top, BASE, y / height))
  draw.rectangle([0, 0, 8, HEADER_HEIGHT], fill=stripe)

  photo_left = WIDTH - MARGIN
  if photo is not None:
    photo = photo.copy()
    photo.thumbnail(PHOTO_SIZE)
    photo_left = WIDTH - photo.width - 16
    card.alpha_composite(photo, (photo_left, HEADER_HEIGHT - photo.height))

  name_font = fit_font(draw, name, photo_left - 12 - MARGIN, 34, "Bold")
  draw.text((MARGIN, NAME_Y), name, font=name_font, fill=VALUE_COLOR)
  subtitle_font = font(22, "Regular")
  draw.text((MARGIN, SUBTITLE_MIDDLE), subtitle, font=subtitle_font, fill=LABEL_COLOR, anchor="lm")
  if teams:
    x = MARGIN + draw.textlength(subtitle, font=subtitle_font) + 14
    draw_teams(card, draw, x, photo_left - 12, list(teams), list(logos))
  draw.rectangle([0, HEADER_HEIGHT, WIDTH, HEADER_HEIGHT + 3], fill=stripe)

  label_font, value_font = font(17, "Medium"), font(26, "Bold")
  for r, row in enumerate(rows):
    for c, (label, text, tone) in enumerate(row):
      x, y = MARGIN + c * COLUMN_WIDTH, HEADER_HEIGHT + 22 + r * ROW_HEIGHT
      draw.text((x, y), label, font=label_font, fill=LABEL_COLOR)
      draw.text((x, y + 22), text, font=value_font, fill=TONE_COLORS.get(tone, VALUE_COLOR))

  buffer = io.BytesIO()
  card.convert("RGB").save(buffer, "PNG", optimize=True)
  return buffer.getvalue()
