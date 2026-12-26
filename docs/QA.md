# QA: testing CP3 before and after a release

The unit tests (`pytest`, run by GitHub Actions on every pull request) check the logic. This
checklist covers what they can't: how things look in Discord, real NBA data, live games, and the
server. Follow it for every pull request that changes how the bot behaves.

| When | What | Time |
|---|---|---|
| Before opening a PR | Visual check: `scripts/qa_gallery.py` | ~1 min |
| Before merging | Smoke test + the feature's own cases, on the dev bot | ~10 min |
| Right after the deploy | Post-deploy check on the real bot | ~2 min |
| Changes to `$livescores` or `$box` | Live-game pass during a game | one game |
| Any bug found | GitHub Issue, then a unit test with the fix | — |

## 1. The dev bot (one-time setup)

Test on a second Discord app, never on the real CP3. It has its own token, so it can run on your
Mac while the real bot keeps running on the server (the server has its own `.env`).

1. In the [Discord Developer Portal](https://discord.com/developers/applications), create a
   second application (e.g. "CP3-Dev"). Under **Bot**, turn on all three **Privileged Gateway
   Intents**: Presence, Server Members and Message Content. The bot asks for every intent
   (`Intents.all()`), so with any of them off, Discord drops the login ("session has been
   invalidated", over and over).
2. Create a private test server and invite the dev bot with only the permissions CP3 uses
   (OAuth2 > URL Generator: `bot` scope, permissions `3525632`):
   View Channels, Send Messages, Embed Links, Attach Files, Read Message History,
   Use External Emojis, Connect, Speak. Not Administrator: it overrides channel permissions,
   which step 3 needs.
3. Make a channel where the bot **can't** attach files (Edit Channel > Permissions > the dev
   bot's role > Attach Files off), for the embed fallback.
4. Put the dev bot's token in your local `.env` (`token=...`) and run `main.py` (PyCharm, or
   `.venv/bin/python main.py`). Wait for `Logged in as CP3-Dev#...`.
5. Optional: copy Optima into `fonts/` (`cp /System/Library/Fonts/Optima.ttc fonts/`) so cards
   look as they do on the server. `fonts/` is ignored by git and Docker. Without it, cards fall
   back to Inter.

**Expected differences on the dev bot (not bugs):** custom emojis in text messages (team logos
in `$games`, `$livescores` and text embeds, and the live dot) belong to the real CP3, so the dev
bot shows them as `:LAL:` text. Logos on the cards are fine: they're downloaded as images.

## 2. Visual check (before opening a PR)

```
.venv/bin/python scripts/qa_gallery.py
```
It runs 12 stats commands through the bot's real code (no Discord needed), with live NBA data,
and puts every card into one labeled image: `data/qa/gallery.png`. Look for overlapping text or
logos, a wrong color, missing logos or text, wrong numbers, a `CARD FAILED` tile. Add a case to
`CASES` in the script whenever a new edge case comes up, and update `ROOKIE` each season.

## 3. Smoke test (before merging, on the dev bot)

Run every line; each takes seconds. Check on **desktop and phone** for anything with a card.

**NBA stats**
- [ ] `$stats lebron` — card, this season, green/red
- [ ] `$ss doncic 2024` — traded season, 2 logos
- [ ] `$cs ish smith` — career, logo strip
- [ ] `$cs wilt` — old team codes in the strip, all the same size
- [ ] `$csp lebron` — career playoffs
- [ ] `$seasons tim duncan` — embed list
- [ ] `$stats notarealplayer` — "Player not found."
- [ ] `$stats lebron` in the no-attach channel — text embed instead of a card

**Other NBA**
- [ ] `$games`, `$west`, `$points`
- [ ] `$livescores` — today's games (or "no games")
- [ ] `$box <a team playing today>` — box score
- [ ] `$coach lakers`, `$arena lakers`

**Music** (join a voice channel first)
- [ ] `$play <song name>` — joins and plays
- [ ] `$play <second song>`, `$q`, `$skip`, `$pause`, `$resume`
- [ ] `$leave`

**Other**
- [ ] `$help` — lists every command group
- [ ] `$crisis`, `$math`

Then the **feature's own cases**: write them in the PR description while building the feature
(what should happen, and the odd inputs: empty, too long, old seasons, missing data, no permission).

## 4. Post-deploy check (right after merging)

1. In the Actions tab, the CI/CD run for `main` is green (tests, then deploy).
2. CP3 shows as online in Discord.
3. Run 2-3 commands the change touched, plus `$stats lebron`.
4. Check the server logs for errors:
   ```
   docker compose logs --since 15m bot | grep -A3 "Ignoring exception"
   ```
   (on the server, in `~/Discord-Bot-v3`). Nothing printed = no errors.

If something's broken: revert the merge on GitHub (or `git revert -m 1 <merge commit>`, push),
which redeploys the previous version.

## 5. Live-game pass

`$livescores` and `$box` only show their real behavior during games. For changes to them, watch
one game on the dev bot and check each stage: before tip-off, tip-off, each quarter break,
halftime, overtime if any, final.

What the NBA's live scoreboard does (seen by logging a whole game every 10 seconds):
- `gameStatus` is only ever 1 (scheduled), 2 (live) or 3 (final). Quarter breaks and halftime
  stay 2; only `gameStatusText` tells them apart.
- Break texts aren't consistent: `END Q1`, `Half` (not `END Q2`), `END Q3`. Before the text
  changes, the clock sits at `:00.0` (e.g. `Q2 :00.0`) for 10-30 seconds.
- A game stays 1 ("8:00 pm ET") past its start time until tip-off, which can be 10+ minutes late.
- `Final` (3) comes about 10 seconds after the last live update.

Note any new status text in an Issue.

## 6. Bugs

- Log every bug as a GitHub Issue with the label `bug` and where it was found (`qa` or `prod`):
  the command typed, what happened, what should have happened, a screenshot or log lines.
- Fix it with a unit test for that exact case, so it can't come back, and close the Issue from
  the PR ("Fixes #12").

## Known edge cases

Inputs that have broken or confused things before, worth trying when nearby code changes:

| Case | Example | Expected |
|---|---|---|
| stats.nba.com empty reply | (random) | retried once, else "unavailable" |
| 2-digit year | `$ssp jokic 23` | today: "did not play in 23-24" (confusing) |
| Game just ended | `$stats <player>` right after a final | not counted yet: stats.nba.com adds a game 10-35 min after the final |
| Traded mid-season | `$ss doncic 2024` | both logos; numbers are the season total |
| Many teams | `$cs ish smith` | logos in a strip under the header |
| Old teams, no logos | `$cs wilt` | codes as text, all one size, not touching |
| Old team, no logo | `$cs gary payton` | `SEA` as text; Sonics green |
| A first name that is someone's last name | `$cs duncan` | Duncan Robinson, not Tim Duncan: a single first-name match wins before last names are checked. Use `$cs tim duncan` |
| Before 1979-80 | `$cs wilt` | 3P% N/A, no 3P% color |
| Before 1951 | a 1940s player | no league averages: no colors |
| No headshot | `$ss massenburg 1991` | card without a photo |
| Never in playoffs | `$csp anthony bennett` | a message, no card |
| Playoffs not started | `$sp lebron` (in the regular season) | a message |
| Accents | `$stats jokic` | name without accents |
| No Attach Files | any stats command | text embed |
