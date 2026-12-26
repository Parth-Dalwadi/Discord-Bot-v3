"""Tests for the player stats card: drawing, fonts, colors, photos and logos.

Downloads are faked, so nothing touches the network. Optima isn't in git, so these tests
draw with Inter, the fallback font.
"""
import io

import pytest
import requests
from PIL import Image

from src import stat_card


ROWS = [
  [("PTS", "28.2", None), ("REB", "8.2", None), ("AST", "7.7", None), ("STL", "1.8", None), ("BLK", "0.4", None), ("TOV", "3.6", None)],
  [("GP", "50", None), ("GS", "50", None), ("MIN", "35.4", None), ("OREB", "0.8", None), ("DREB", "7.4", None), ("PF", "2.5", None)],
  [("FGM", "9.2", None), ("FGA", "20.5", None), ("FG%", "45.0", "bad"), ("3PM", "3.5", None), ("3PA", "9.6", None), ("3P%", "36.8", "good")],
  [("FTM", "6.2", None), ("FTA", "7.9", None), ("FT%", "N/A", None), ("TS%", "58.7", "good")],
]


@pytest.fixture(autouse=True)
def inter_only(monkeypatch):
  """Draw with Inter, as on any machine without the Optima file (GitHub Actions included)."""
  monkeypatch.setattr(stat_card, "OPTIMA_PATH", "no/such/Optima.ttc")
  stat_card.font.cache_clear()
  stat_card.fetch_logo.cache_clear()
  monkeypatch.setattr(stat_card, "_silhouette_hash", None)
  yield
  stat_card.font.cache_clear()
  stat_card.fetch_logo.cache_clear()


def image(color=(200, 30, 30), size=(96, 96)):
  return Image.new("RGBA", size, color + (255,))


def png_bytes(img):
  buffer = io.BytesIO()
  img.save(buffer, "PNG")
  return buffer.getvalue()


def opened(png):
  card = Image.open(io.BytesIO(png))
  assert card.format == "PNG"
  return card


def test_card_draws_every_row():
  card = opened(stat_card.render_card("Luka Doncic", "2024-25 Regular Season", ROWS))
  assert card.size == (stat_card.WIDTH, stat_card.HEADER_HEIGHT + 22 + stat_card.ROW_HEIGHT * len(ROWS))


def test_card_with_photo_and_logos():
  png = stat_card.render_card("Luka Doncic", "2024-25 Regular Season", ROWS,
                              teams=["DAL", "LAL"], logos=[image(), image()], photo=image(size=(260, 190)))
  assert opened(png).width == stat_card.WIDTH


def test_falls_back_to_inter_without_optima():
  font = stat_card.font(26, "Bold")
  assert font.path == stat_card.INTER_PATH


def test_uses_optima_when_the_file_is_there(monkeypatch):
  monkeypatch.setattr(stat_card, "OPTIMA_PATH", stat_card.INTER_PATH)   # any font file stands in
  monkeypatch.setattr(stat_card.ImageFont, "truetype", lambda path, size, index=0: (path, size, index))
  assert stat_card.font(26, "Bold") == (stat_card.INTER_PATH, 26, stat_card.OPTIMA_FACES["Bold"])


@pytest.mark.parametrize("name, expected", [
  ("Luka Dončić", "Luka Doncic"),
  ("Kristaps Porziņģis", "Kristaps Porzingis"),
  ("Jonas Valančiūnas", "Jonas Valanciunas"),
  ("LeBron James", "LeBron James"),
])
def test_plain_drops_accents(name, expected):
  assert stat_card.plain(name) == expected


def test_headshot_is_none_for_the_silhouette(monkeypatch):
  silhouette = png_bytes(image((128, 128, 128)))
  monkeypatch.setattr(stat_card, "_download", lambda url: silhouette)
  assert stat_card.fetch_headshot(763) is None


def test_headshot_is_the_photo_when_there_is_one(monkeypatch):
  photo, silhouette = png_bytes(image()), png_bytes(image((128, 128, 128)))
  monkeypatch.setattr(stat_card, "_download", lambda url: silhouette if url.endswith("/0.png") else photo)
  assert stat_card.fetch_headshot(2544).size == (96, 96)


def test_headshot_is_none_when_the_cdn_fails(monkeypatch):
  def fail(url):
    raise requests.exceptions.ConnectTimeout()
  monkeypatch.setattr(stat_card, "_download", fail)
  assert stat_card.fetch_headshot(2544) is None


def test_logo_is_downloaded_once(monkeypatch):
  urls = []
  def download(url):
    urls.append(url)
    return png_bytes(image())
  monkeypatch.setattr(stat_card, "_download", download)
  stat_card.fetch_logo("<:LAL:1083607749591584838>")
  stat_card.fetch_logo("<:LAL:1083607749591584838>")
  assert urls == [stat_card.LOGO_URL.format("1083607749591584838")]


def test_logo_is_none_when_the_download_fails(monkeypatch):
  def fail(url):
    raise requests.exceptions.ConnectionError()
  monkeypatch.setattr(stat_card, "_download", fail)
  assert stat_card.fetch_logo("<:LAL:1083607749591584838>") is None


def test_dark_team_colors_are_kept():
  stripe, tint = stat_card.team_colors("LAL")
  assert stripe == tint == (0x55, 0x25, 0x83)


def test_light_team_colors_are_darkened_for_the_gradient():
  stripe, tint = stat_card.team_colors("SAS")
  assert stripe == (0xC4, 0xCE, 0xD4)       # the stripe keeps the real color
  brightness = (0.2126 * tint[0] + 0.7152 * tint[1] + 0.0722 * tint[2]) / 255
  assert brightness <= stat_card.MAX_TINT_BRIGHTNESS + 0.01


def test_unknown_team_gets_nba_blue():
  assert stat_card.team_colors("TRI")[0] == (0x1D, 0x42, 0x8A)    # Tri-Cities, before 1951


def test_old_teams_have_colors():
  assert stat_card.team_colors("SEA")[0] == (0x00, 0x65, 0x3A)    # SuperSonics green
  assert stat_card.team_colors("SAN") == stat_card.team_colors("SAS")  # old code, same look


class Recorder:
  """Stands in for the card and its draw object, recording what draw_teams draws."""
  def __init__(self):
    self.logos, self.texts, self.text_items = [], [], []

  def alpha_composite(self, logo, xy):
    self.logos.append((logo.size, xy))

  def text(self, xy, text, font, fill, anchor=None):
    self.texts.append(text)
    self.text_items.append((xy, text, font))

  def textlength(self, text, font):
    return stat_card.ImageDraw.Draw(Image.new("RGB", (1, 1))).textlength(text, font=font)


def draw_teams(teams, logos, room):
  recorder = Recorder()
  stat_card.draw_teams(recorder, recorder, 300, 300 + room, teams, logos)
  return recorder


def test_logos_are_full_size_when_they_fit():
  drawn = draw_teams(["DAL", "LAL"], [image(), image()], room=200)
  assert [size for size, _ in drawn.logos] == [(44, 44), (44, 44)]
  assert drawn.texts == ["/"]


def test_logos_shrink_to_fit_before_the_photo():
  drawn = draw_teams(["DAL", "PHI", "LAL"], [image(), image(), image()], room=130)
  sizes = [size[0] for size, _ in drawn.logos]
  assert len(sizes) == 3 and all(stat_card.MIN_LOGO_SIZE <= s < 44 for s in sizes)
  right_edge = drawn.logos[-1][1][0] + sizes[-1]
  assert right_edge <= 300 + 130


def test_text_when_logos_would_be_too_small():
  drawn = draw_teams(["DAL", "PHI", "BOS", "LAL"], [image()] * 4, room=120)
  assert drawn.logos == [] and drawn.texts == ["DAL / PHI / BOS / LAL"]


def test_text_when_any_logo_is_missing():
  drawn = draw_teams(["SAN", "BOS"], [None, image()], room=300)
  assert drawn.logos == [] and drawn.texts == ["SAN / BOS"]


def test_long_name_shrinks_to_fit():
  draw = stat_card.ImageDraw.Draw(Image.new("RGB", (1, 1)))
  font = stat_card.fit_font(draw, "Giannis Antetokounmpo", 300, 34, "Bold")
  assert font.size < 34 and draw.textlength("Giannis Antetokounmpo", font=font) <= 300


# ---------- career cards: color and the strip of logos ----------

def career_card(teams, logos, color_team=None, strip_if_crowded=True, photo=True):
  rows = [[("PTS", "7.1", None)]]
  png = stat_card.render_card("Ish Smith", "Career Regular Season", rows, teams, logos,
                              image((90, 90, 90), (260, 190)) if photo else None, color_team, strip_if_crowded)
  return Image.open(io.BytesIO(png)).convert("RGB")


ISH = ["HOU", "MEM", "GSW", "ORL", "MIL", "PHX", "OKC", "PHI", "NOP", "DET", "WAS", "CHA", "DEN"]


def test_card_takes_the_color_team():
  card = career_card(["SAS"], [image()], color_team="DET")
  assert card.getpixel((4, 50)) == stat_card.team_colors("DET")[0]          # the stripe


def test_card_takes_the_last_team_without_a_color_team():
  card = career_card(["DAL", "LAL"], [image(), image()], strip_if_crowded=False)
  assert card.getpixel((4, 50)) == stat_card.team_colors("LAL")[0]


def test_few_teams_stay_in_the_header():
  plain_height = career_card([], []).height
  assert career_card(["SAS", "TOR", "LAC"], [image()] * 3).height == plain_height


def test_many_teams_get_a_strip():
  plain_height = career_card([], []).height
  assert career_card(ISH, [image()] * 13).height == plain_height + stat_card.STRIP_HEIGHT


def test_season_cards_never_get_a_strip():
  plain_height = career_card([], []).height
  assert career_card(ISH, [image()] * 13, strip_if_crowded=False).height == plain_height


def test_strip_draws_every_logo_in_order():
  drawn = Recorder()
  stat_card.draw_strip(drawn, drawn, 117, ISH, [image()] * 13)
  xs = [xy[0] for _, xy in drawn.logos]
  assert len(xs) == 13 and xs == sorted(xs)
  assert xs[0] >= stat_card.MARGIN and xs[-1] + drawn.logos[-1][0][0] <= stat_card.WIDTH - stat_card.MARGIN


def test_strip_shows_a_code_for_a_team_without_a_logo():
  drawn = Recorder()
  stat_card.draw_strip(drawn, drawn, 117, ["SEA", "OKC", "GSW", "BKN", "PHX", "HOU"], [None] + [image()] * 5)
  assert drawn.texts == ["SEA"] and len(drawn.logos) == 5


WILT = ["PHW", "SFW", "PHL", "LAL"]


def strip_spans(drawn):
  """Every strip item's (left, right) x, logos and codes together, left to right."""
  spans = [(xy[0], xy[0] + size[0]) for size, xy in drawn.logos]
  for xy, text, font in drawn.text_items:
    half = drawn.textlength(text, font) / 2
    spans.append((xy[0] - half, xy[0] + half))
  return sorted(spans)


def test_strip_codes_share_one_size():
  drawn = Recorder()
  stat_card.draw_strip(drawn, drawn, 117, WILT, [None, None, None, image()])
  assert drawn.texts == ["PHW", "SFW", "PHL"]
  assert len({font.size for _, _, font in drawn.text_items}) == 1


def test_strip_items_never_overlap():
  drawn = Recorder()
  stat_card.draw_strip(drawn, drawn, 117, WILT, [None, None, None, image()])
  spans = strip_spans(drawn)
  assert len(spans) == 4
  for (_, right), (left, _) in zip(spans, spans[1:]):
    assert left - right >= stat_card.STRIP_GAP


def test_a_strip_of_many_codes_fits_the_margins():
  old = ["PHW", "SFW", "PHL", "SYR", "CIN", "ROC", "KCK", "SDR", "BUF", "NOJ", "SEA", "VAN", "NJN"]
  drawn = Recorder()
  stat_card.draw_strip(drawn, drawn, 117, old, [None] * 13)
  spans = strip_spans(drawn)
  assert spans[0][0] >= stat_card.MARGIN and spans[-1][1] <= stat_card.WIDTH - stat_card.MARGIN
  assert len({font.size for _, _, font in drawn.text_items}) == 1
