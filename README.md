# Chess habit points

A live dashboard for your Chess.com games. It finds your mistakes with Stockfish, groups them by habit, and scores every game. Repeat habits cost more. Clean games and fixed habits earn points back. Each mistake also becomes a puzzle from your own game.

## Run it on the home server

See [INSTALL.md](INSTALL.md). It runs on diagonalley behind the platform Caddy at https://chess.local,
with no host port. The first run pulls the last 90 days of games and analyzes the newest first. After that,
it checks for new games every 30 minutes. "Sync now" checks right away.

On the phone, add it to the Home Screen. Each load saves your stats on the phone, so the app still opens
and shows them away from home. Puzzles and Sync need home Wi-Fi.

## What it tracks

| Habit | Type | Meaning |
|---|---|---|
| Hung a piece | defense | You moved a piece to an attacked square, or left one undefended |
| Missed their threat | defense | Your piece was already attacked and you did not deal with it |
| Walked into mate | defense | Your move allowed a forced mate |
| Allowed a tactic | defense | Your move allowed a fork, pin, skewer or similar loss |
| Time-trouble blunder | defense | A mistake made with under 10% of your clock, or 30 s if that is less than 20% of it (live games only) |
| Missed a free win | chance | They left something loose and you did not take it |
| Missed mate | chance | You had a forced mate in 3 or less and missed it |
| Endgame slip | chance | You let a winning endgame go, including stalemate |

A mistake is a move that drops your winning chances by 20% or more. A blunder drops them by 30% or more. This is the same scale Lichess uses.

## Points

- Mistake: -6. Blunder: -10.
- Repeat habit: each time that habit showed up in your last 5 games adds 0.5x to the penalty, up to 3x.
- Clean game on a defense habit: +1, plus +1 for every 3 clean games in a row (up to +4).
- Break a bad run (2 or more hits in the last 5 games, then a clean game): +3.
- Take a chance (punish a mistake, find a mate, convert a won endgame): +4.
- Solve the puzzle from your own mistake without "Reveal": +3 back to that habit.

All points are calculated again from your full history each time. You can change the numbers at the top of `app/scoring.py`, rebuild, and the whole history is rescored.

## Settings

| Variable | Default | Notes |
|---|---|---|
| `CHESS_USER` | cherrypoptart | Chess.com username |
| `LICHESS_USER` | chanklachucker | Lichess username, scored the same way (classical counts as rapid, correspondence as daily). Empty turns it off. Ratings shown are Chess.com only |
| `TIME_CLASSES` | rapid,blitz,daily,bullet | Remove `blitz` or `bullet` to score only slower games |
| `BACKFILL_DAYS` | 90 | History to analyze on first run |
| `POLL_MINUTES` | 30 | How often to check for new games |
| `ENGINE_MS` | 150 | Stockfish time per position. Higher is more accurate but slower |
| `ENGINE_THREADS` | 2 | CPU threads for Stockfish |

To start over (for example after changing `BACKFILL_DAYS`), stop the container and delete `data/chess.db`.

## Access away from home

The dashboard has no login. It is reachable only through Caddy on the home network. To use puzzles away from home, use a VPN such as Tailscale or WireGuard. Never forward a port to it on the router.

## Files

- `app/fetch.py`: pulls games from the Chess.com public API
- `app/analyze.py`: Stockfish analysis and mistake classification
- `app/scoring.py`: habit definitions and point rules
- `app/main.py`: web server, background worker and API
- `app/static/index.html`: the dashboard
- `app/static/sw.js`, `manifest.webmanifest`, `icon-*.png`: Home Screen app and offline stats
- `deploy/chess.caddy`: the Caddy site (a copy lives in the platform repo's `sites/`)
- `data/chess.db`: SQLite database (created on first run)
