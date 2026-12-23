"""Downloads the NBA data the tests use and saves it in tests/fixtures/.

Run it only when a fixture needs adding or refreshing (it calls the real NBA API, which
blocks cloud servers, so run it from a home connection):

    .venv/bin/python tests/record_fixtures.py            # everything
    .venv/bin/python tests/record_fixtures.py players    # only the player profiles
    .venv/bin/python tests/record_fixtures.py league     # only standings, leaders and team details

Only retired players are recorded, so the saved player numbers never change. The league
data (standings, leaders, team details) is a snapshot from the day it was recorded; the
tests read their expected values from the same files, so they don't need updating.
"""
import json
import os
import sys
import time

from nba_api.stats.endpoints import alltimeleadersgrids, leaguestandings, playerprofilev2, teamdetails

# name -> NBA player id. Each one covers a different path through src/nba.py.
PLAYERS = {
    "Tim Duncan": 1495,             # one team for his whole career
    "Carmelo Anthony": 2546,        # traded mid-season once (2010-11, DEN -> NYK)
    "Tony Massenburg": 763,         # four teams in one season (1991-92)
    "Kareem Abdul-Jabbar": 76003,   # career crosses the 1973 / 1977 / 1979 stat cut-offs
    "George Mikan": 600012,         # played before 1951 (rebounds / minutes not yet tracked)
    "Anthony Bennett": 203461,      # never played a playoff game
    "Wilt Chamberlain": 76375,      # pre-1981 career with a mid-season trade (1964-65)
}

# Team whose details ($arena, $coach, $gm, $owner) are saved.
TEAM_DETAILS = {"Los Angeles Lakers": 1610612747}

FIXTURE_DIR = os.path.join(os.path.dirname(__file__), "fixtures")


def save(name, data):
    path = os.path.join(FIXTURE_DIR, name)
    with open(path, "w", encoding="utf-8") as file:
        json.dump(data, file, indent=1)
    print(f"saved {path}")
    time.sleep(0.6)  # the NBA API rate-limits quick bursts


def record_players():
    for name, player_id in PLAYERS.items():
        print(name)
        save(f"playerprofilev2_{player_id}.json", playerprofilev2.PlayerProfileV2(player_id=player_id).get_dict())


def record_league():
    save("leaguestandings.json", leaguestandings.LeagueStandings().get_dict())
    save("alltimeleadersgrids.json", alltimeleadersgrids.AllTimeLeadersGrids().get_dict())
    for name, team_id in TEAM_DETAILS.items():
        print(name)
        save(f"teamdetails_{team_id}.json", teamdetails.TeamDetails(team_id=team_id).get_dict())


def main():
    os.makedirs(FIXTURE_DIR, exist_ok=True)
    which = sys.argv[1] if len(sys.argv) > 1 else "all"
    if which in ("all", "players"):
        record_players()
    if which in ("all", "league"):
        record_league()


if __name__ == "__main__":
    main()
