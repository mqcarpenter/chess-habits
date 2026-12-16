# Installing Chess habits on diagonalley

The app runs as one container, `chess-habits`, behind the platform Caddy at **https://chess.local**.
It publishes no host port, so only Caddy can reach it, and only on the home network.
You run every server step yourself.

## 0. On the Mac: push both repos

The platform repo has the Caddy site (`sites/chess.caddy`), the `CHESS_HOST` pass-through, and the
dash.local label for the new stack:

```sh
git -C ~/Claude/Projects/platform push lippizaner main
```

The app itself is on GitHub (private repo `mqcarpenter/chess-habits`). Its `main` branch is what the server runs.

## 1. Server: get the app

```sh
git clone git@github.com:mqcarpenter/chess-habits.git ~/chess-habits
mkdir -p ~/chess-habits/data
```

If the server has no GitHub key, use `rsync -a --exclude data --exclude .venv "~/Claude/Projects/chess me baby/chess-habits/" lippizaner:~/chess-habits/` from the Mac instead. Run it from the Mac.

## 2. From the Mac: copy the pre-scored history (optional, saves the Wyse hours)

The Mac has already analyzed your last 90 days. Copy that database over **before the first start**.
Run this on the Mac:

```sh
scp "$HOME/Claude/Projects/chess me baby/seed/chess.db" lippizaner:~/chess-habits/data/chess.db
```

If you skip this step, the server analyzes the 90 days itself, newest games first. That takes a few hours on the Wyse, and the dashboard fills in as it goes.

## 3. Server: Caddy and the chess.local name

```sh
cd ~/platform      # the push in step 0 already updated these files
grep -q '^CHESS_HOST=' .env || echo 'CHESS_HOST=chess.local' >> .env
sudo systemctl enable --now mdns-alias@chess
docker compose up -d --force-recreate caddy
docker compose logs --tail 20 caddy      # no errors about CHESS_HOST
```

## 4. Server: build and start

```sh
cd ~/chess-habits
docker compose up -d --build
docker compose ps                         # chess-habits, healthy after about a minute
docker port chess-habits                  # prints nothing: no host port, LAN only through Caddy
docker compose logs -f                    # sync, then analysis of any new games
```

The first build installs Stockfish from Debian and takes a few minutes.

## 5. Phone: install it on the Home Screen

1. On home Wi-Fi, open **https://chess.local** in Safari. Your phone already trusts the Caddy certificate from the other `.local` apps.
2. Tap Share, then **Add to Home Screen**. Open it from the new Chess icon.
3. The app saves your latest stats on the phone every time it loads. Away from home, the icon still opens
   and shows those stats, with "Offline · showing stats saved …" at the top. Puzzles and Sync need home Wi-Fi,
   because Stockfish on the server checks your moves.

## Updating

diagonalley has no GitHub key, so updates go from the Mac with rsync. Run this on the Mac:

```sh
rsync -a --exclude data --exclude .venv --exclude .git "$HOME/Claude/Projects/chess me baby/chess-habits/" lippizaner:~/chess-habits/
```

Then on the server:

```sh
cd ~/chess-habits && docker compose up -d --build
```

Scoring rules are recalculated from the whole history on every page load, so a change to `app/scoring.py`
applies to every old game. A change to `app/analyze.py` (the habit labels) only affects new games, unless you
re-analyze: `docker compose exec chess-habits python -c "from app import db; db.x('UPDATE games SET analyzed=0')"`.
On the Wyse that takes hours, so it is often quicker to re-score on the Mac and copy the database as in step 2.

## Troubleshooting

- chess.local does not resolve: `systemctl status mdns-alias@chess`.
- Caddy will not start: check that `CHESS_HOST` is in `~/platform/.env` and in the caddy `environment:` list.
- The dashboard says "Sync failed": Chess.com rate-limited or was unreachable. It retries every 30 minutes.
- A game shows as failed (`failed` in the status): `docker compose logs chess-habits | grep "analyze failed"`.
