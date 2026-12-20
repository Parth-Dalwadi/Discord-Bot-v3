"""Downloads the NBA data the player-stats tests use and saves it in tests/fixtures/.

Run it only when a fixture needs adding or refreshing (it calls the real NBA API):

    .venv/bin/python tests/record_fixtures.py

Only retired players are recorded, so the saved numbers never change.
"""
import json
import os
import time

from nba_api.stats.endpoints import playerprofilev2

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

FIXTURE_DIR = os.path.join(os.path.dirname(__file__), "fixtures")


def main():
    os.makedirs(FIXTURE_DIR, exist_ok=True)
    for name, player_id in PLAYERS.items():
        data = playerprofilev2.PlayerProfileV2(player_id=player_id).get_dict()
        path = os.path.join(FIXTURE_DIR, f"playerprofilev2_{player_id}.json")
        with open(path, "w", encoding="utf-8") as file:
            json.dump(data, file, indent=1)
        print(f"saved {name} -> {path}")
        time.sleep(0.6)  # the NBA API rate-limits quick bursts


if __name__ == "__main__":
    main()
