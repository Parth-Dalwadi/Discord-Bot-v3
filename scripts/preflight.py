"""Checks that this machine is ready to run the bot. Run it from the project folder:

    python3 scripts/preflight.py            # local checks only
    python3 scripts/preflight.py --network  # also tries NBA and YouTube

(In Docker: docker compose run --rm bot python scripts/preflight.py --network)
Nothing here logs in to Discord.
"""
import os
import shutil
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

problems = []


def check(label, ok, detail=""):
  print(("[ ok ] " if ok else "[FAIL] ") + label + (" - " + str(detail) if detail else ""))
  if not ok:
    problems.append(label)


check("Python 3.11+", sys.version_info >= (3, 11), sys.version.split()[0])

for module in ["discord", "nacl", "davey", "yt_dlp", "nba_api"]:
  try:
    imported = __import__(module)
    check("import " + module, True, getattr(imported, "__version__", ""))
  except Exception as error:
    check("import " + module, False, error)

check("ffmpeg on PATH", shutil.which("ffmpeg") is not None)
check("deno or node on PATH (yt-dlp needs one for YouTube)", shutil.which("deno") is not None or shutil.which("node") is not None)
check("environment variable 'token' is set", bool(os.environ.get("token")))

try:
  from nba_api.stats.library.parameters import SeasonYear
  print("[info] nba_api SeasonYear.default =", SeasonYear.default, "(this is the 'current season' the stats commands use; it should match today's season)")
except Exception as error:
  check("read SeasonYear.default", False, error)

if "--network" in sys.argv:
  try:
    from nba_api.stats.endpoints import leaguestandings
    rows = leaguestandings.LeagueStandings(timeout=15).get_dict()["resultSets"][0]["rowSet"]
    check("stats.nba.com reachable (standings)", len(rows) > 0, str(len(rows)) + " teams")
  except Exception as error:
    check("stats.nba.com reachable (standings)", False, error)

  try:
    from nba_api.live.nba.endpoints import scoreboard
    scoreboard.ScoreBoard(timeout=15).get_dict()
    check("cdn.nba.com reachable (live scoreboard)", True)
  except Exception as error:
    check("cdn.nba.com reachable (live scoreboard)", False, error)

  try:
    import yt_dlp
    options = {"format": "bestaudio/best[protocol^=m3u8]/best", "quiet": True}
    if os.environ.get("YTDLP_COOKIES"):
      options["cookiefile"] = os.environ["YTDLP_COOKIES"]
    with yt_dlp.YoutubeDL(options) as ydl:
      info = ydl.extract_info("ytsearch:lofi hip hop", download=False)["entries"][0]
    check("YouTube extraction works", bool(info.get("url")), info.get("title"))
  except Exception as error:
    check("YouTube extraction works", False, str(error)[:200])

  # The bot plays music by letting yt-dlp download the audio and pipe it to ffmpeg.
  try:
    import subprocess
    command = [sys.executable, "-m", "yt_dlp", "-f", "bestaudio/best[protocol^=m3u8]/best", "-o", "-", "--quiet", "--no-warnings", "--no-playlist"]
    if os.environ.get("YTDLP_COOKIES"):
      command += ["--cookies", os.environ["YTDLP_COOKIES"]]
    command.append("ytsearch1:lofi hip hop")
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    data = process.stdout.read(200000)
    process.kill()
    error_text = process.communicate()[1].decode("utf-8", "replace")[-200:]
    check("yt-dlp can stream audio to the bot (pipe)", len(data) >= 100000, str(len(data)) + " bytes" + ("" if len(data) >= 100000 else " - " + error_text))
  except Exception as error:
    check("yt-dlp can stream audio to the bot (pipe)", False, str(error)[:200])

print()
print("All checks passed." if not problems else str(len(problems)) + " problem(s): " + "; ".join(problems))
sys.exit(1 if problems else 0)
