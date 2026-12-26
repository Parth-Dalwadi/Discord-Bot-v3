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
STRIP_HEIGHT = 52       # career cards: the row of logos under the header, when they don't fit in it
STRIP_LOGO_SIZE = 36
STRIP_GAP = 6
STRIP_TEXT_SIZE = 18    # one size for every team code in the strip
STRIP_TEXT_GAP = 14     # space next to a team code (logos keep STRIP_GAP)
ROW_HEIGHT = 78
COLUMN_WIDTH = 95

BASE = (20, 21, 24)              # near-black, where the team-color gradient fades to
LABEL_COLOR = (181, 186, 193)
VALUE_COLOR = (242, 243, 245)
TONE_COLORS = {"good": (87, 242, 135), "bad": (237, 66, 69)}
DEFAULT_COLOR = 0x1D428A         # NBA blue, for teams in neither color table (e.g. teams before 1951)
MAX_TINT_BRIGHTNESS = 0.30       # light colors (silver, gold) are darkened so white text stays readable
# The stripe and gradient color of the team a player (last) played for that season, or (career
# cards) the team he played the most games for.
TEAM_COLORS = {
  "ATL": 0xE03A3E, "BKN": 0x777D84, "BOS": 0x007A33, "CHA": 0x00788C, "CHI": 0xCE1141,
  "CLE": 0x860038, "DAL": 0x00538C, "DEN": 0xFEC524, "DET": 0xC8102E, "GSW": 0x1D428A,
  "HOU": 0xCE1141, "IND": 0xFDBB30, "LAC": 0xC8102E, "LAL": 0x552583, "MEM": 0x5D76A9,
  "MIA": 0x98002E, "MIL": 0x00471B, "MIN": 0x236192, "NOP": 0x85714D, "NYK": 0xF58426,
  "OKC": 0x007AC1, "ORL": 0x0077C0, "PHI": 0x006BB6, "PHX": 0xE56020, "POR": 0xE03A3E,
  "SAC": 0x5A2D81, "SAS": 0xC4CED4, "TOR": 0xCE1141, "UTA": 0x753BBD, "WAS": 0xE31837,
}
# Codes the NBA's data uses for teams that have since moved or been renamed (1951-52 on). Teams with
# their own look get their own color; old names of a team that kept its look borrow today's color.
OLD_TEAM_COLORS = {
  "SEA": 0x00653A, "VAN": 0x00B2A9, "NJN": 0x002A60, "NYN": 0x002A60, "CHH": 0x00778B,
  "NOH": 0x00778B, "NOK": 0x00778B, "NOJ": 0x5C2D91, "SDR": 0x00843D, "SDC": 0x0072CE,
  "BUF": 0x0066B3, "KCK": 0x0046AD, "CIN": 0x0046AD, "ROC": 0x0046AD,
  "PHW": TEAM_COLORS["GSW"], "SFW": TEAM_COLORS["GSW"], "GOS": TEAM_COLORS["GSW"],
  "PHL": TEAM_COLORS["PHI"], "SYR": TEAM_COLORS["PHI"], "SAN": TEAM_COLORS["SAS"],
  "UTH": TEAM_COLORS["UTA"], "MNL": TEAM_COLORS["LAL"], "FTW": TEAM_COLORS["DET"],
  "MIH": TEAM_COLORS["ATL"], "STL": TEAM_COLORS["ATL"], "CHP": TEAM_COLORS["WAS"],
  "CHZ": TEAM_COLORS["WAS"], "BLT": TEAM_COLORS["WAS"], "CAP": TEAM_COLORS["WAS"],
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
  value = TEAM_COLORS.get(team) or OLD_TEAM_COLORS.get(team, DEFAULT_COLOR)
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


def separator_width():
  return font(22, "Regular").getlength("/") + 16   # "/" with 8 px on each side


def header_logo_size(x, max_x, count):
  """How big count logos ("[DAL] / [LAL]") can be between x and max_x, up to LOGO_SIZE."""
  return min(LOGO_SIZE, int((max_x - x - separator_width() * (count - 1)) / count))


def draw_teams(card, draw, x, max_x, teams, logos):
  """Draws the teams after the season line: logos ("[DAL] / [LAL]"), shrunk to fit before the
  photo, or text codes ("DAL / LAL") if any logo is missing or they can't fit."""
  separator_font = font(22, "Regular")
  separator = separator_width()
  size = header_logo_size(x, max_x, len(teams))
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


def strip_layout(draw, teams, logos, size):
  """Each item's width and the gaps between them, with one font for all team codes,
  shrunk together until the whole strip fits between the margins."""
  text_size = STRIP_TEXT_SIZE
  while True:
    code_font = font(text_size, "Bold")
    widths = [size if logo is not None else draw.textlength(team, font=code_font)
              for team, logo in zip(teams, logos)]
    gaps = [STRIP_GAP if logos[i] is not None and logos[i + 1] is not None else STRIP_TEXT_GAP
            for i in range(len(teams) - 1)]
    if sum(widths) + sum(gaps) <= WIDTH - 2 * MARGIN or text_size <= 11:
      return code_font, widths, gaps
    text_size -= 1


def draw_strip(card, draw, top, teams, logos):
  """Draws a career's teams in a centered row from top down (STRIP_HEIGHT tall). A team with
  no logo (an old team) shows its code in its place, all codes at the same size."""
  size = min(STRIP_LOGO_SIZE, (WIDTH - 2 * MARGIN - STRIP_GAP * (len(teams) - 1)) // len(teams))
  code_font, widths, gaps = strip_layout(draw, teams, logos, size)
  x = (WIDTH - sum(widths) - sum(gaps)) / 2
  middle = top + STRIP_HEIGHT // 2
  for i, (team, logo) in enumerate(zip(teams, logos)):
    if logo is None:
      draw.text((x + widths[i] / 2, middle), team, font=code_font, fill=VALUE_COLOR, anchor="mm")
    else:
      logo = logo.copy()
      logo.thumbnail((size, size))
      card.alpha_composite(logo, (int(x + (size - logo.width) / 2), middle - logo.height // 2))
    x += widths[i] + (gaps[i] if i < len(gaps) else 0)


def render_card(name, subtitle, rows, teams=(), logos=(), photo=None, color_team=None, strip_if_crowded=False):
  """Returns PNG bytes.

  rows: a list of rows, each a list of (label, text, tone) where tone is None, "good" or "bad".
  teams: the teams in order (["DAL", "LAL"]), shown after the season line.
  logos: a logo image (from fetch_logo) or None for each team.
  photo: a PIL image (from fetch_headshot) or None.
  color_team: whose colors the card takes; the last team if None.
  strip_if_crowded: if the logos can't fit after the season line (even shrunk), show them in a row
    under the header instead of as text (career cards).
  """
  name, subtitle = plain(name), plain(subtitle)
  teams, logos = list(teams), list(logos)
  stripe, tint = team_colors(color_team or (teams[-1] if teams else None))

  photo_left = WIDTH - MARGIN
  if photo is not None:
    photo = photo.copy()
    photo.thumbnail(PHOTO_SIZE)
    photo_left = WIDTH - photo.width - 16
  subtitle_font = font(22, "Regular")
  teams_x = MARGIN + subtitle_font.getlength(subtitle) + 14
  in_strip = bool(teams) and strip_if_crowded and header_logo_size(teams_x, photo_left - 12, len(teams)) < MIN_LOGO_SIZE
  stats_top = HEADER_HEIGHT + (STRIP_HEIGHT if in_strip else 0)
  height = stats_top + 22 + ROW_HEIGHT * len(rows)
  card = Image.new("RGBA", (WIDTH, height))
  draw = ImageDraw.Draw(card)

  top = blend(BASE, tint, 0.6)   # team color at the top, fading to near-black at the bottom
  for y in range(height):
    draw.line([(0, y), (WIDTH, y)], fill=blend(top, BASE, y / height))
  draw.rectangle([0, 0, 8, HEADER_HEIGHT], fill=stripe)
  if photo is not None:
    card.alpha_composite(photo, (photo_left, HEADER_HEIGHT - photo.height))

  name_font = fit_font(draw, name, photo_left - 12 - MARGIN, 34, "Bold")
  draw.text((MARGIN, NAME_Y), name, font=name_font, fill=VALUE_COLOR)
  draw.text((MARGIN, SUBTITLE_MIDDLE), subtitle, font=subtitle_font, fill=LABEL_COLOR, anchor="lm")
  if teams and not in_strip:
    draw_teams(card, draw, teams_x, photo_left - 12, teams, logos)
  draw.rectangle([0, HEADER_HEIGHT, WIDTH, HEADER_HEIGHT + 3], fill=stripe)
  if in_strip:
    draw_strip(card, draw, HEADER_HEIGHT + 3, teams, logos)
    draw.line([(MARGIN, stats_top + 3), (WIDTH - MARGIN, stats_top + 3)], fill=blend(stripe, BASE, 0.5))

  label_font, value_font = font(17, "Medium"), font(26, "Bold")
  for r, row in enumerate(rows):
    for c, (label, text, tone) in enumerate(row):
      x, y = MARGIN + c * COLUMN_WIDTH, stats_top + 22 + r * ROW_HEIGHT
      draw.text((x, y), label, font=label_font, fill=LABEL_COLOR)
      draw.text((x, y + 22), text, font=value_font, fill=TONE_COLORS.get(tone, VALUE_COLOR))

  buffer = io.BytesIO()
  card.convert("RGB").save(buffer, "PNG", optimize=True)
  return buffer.getvalue()
