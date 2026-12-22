# Discord-Bot
![CI/CD](https://github.com/Parth-Dalwadi/Discord-Bot-v3/actions/workflows/ci-cd.yml/badge.svg)

This Discord Bot has two main functions: showing information about the NBA and playing music. For the NBA aspect, it can do things such as showing the stats of players in various seasons, and showing the current NBA standings. For the music aspect, you can do the typical things that you could expect such as playing a song and removing them, but you also have the option to do things such as shuffling the queue and clearing it.

## Development

Run the tests with `python -m pip install -r requirements-dev.txt`, then `pytest`.

Every push and pull request runs the tests on GitHub Actions. A push to `main` that passes is deployed to the AWS server automatically (see [DEPLOY_AWS.md](DEPLOY_AWS.md)).
