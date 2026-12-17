"""Pull games from the Chess.com and Lichess public APIs into the database."""
import json
import re
import time
import requests

from . import db
from .config import CFG

API = "https://api.chess.com/pub/player/{u}"
HEADERS = {"User-Agent": "chess-habit-dashboard/1.0 (personal use; username %s)" % CFG.username}


def _get(url):
    for attempt in range(3):
        r = requests.get(url, headers=HEADERS, timeout=30)
        if r.status_code == 429:
            time.sleep(5 * (attempt + 1))
            continue
        r.raise_for_status()
        return r.json()
    r.raise_for_status()


def opening_name(pgn):
    m = re.search(r'\[ECOUrl "[^"]*/openings/([^"]+)"', pgn or "")
    if not m:
        return ""
    name = m.group(1).replace("-", " ")
    name = re.split(r"\s\d", name)[0]
    return " ".join(name.split()[:5])


def game_row(g, me):
    white = g["white"]["username"].lower() == me
    mine, opp = (g["white"], g["black"]) if white else (g["black"], g["white"])
    res = mine.get("result", "")
    if res == "win":
        result = "win"
    elif res in ("agreed", "repetition", "stalemate", "insufficient", "50move", "timevsinsufficient"):
        result = "draw"
    else:
        result = "loss"
    detail = res if result != "win" else opp.get("result", "")
    return (
        g.get("uuid") or g["url"], g["url"], g.get("end_time", 0), g.get("time_class", ""),
        g.get("time_control", ""), "white" if white else "black", mine.get("rating"),
        opp.get("username"), opp.get("rating"), result, detail, opening_name(g.get("pgn", "")),
        g.get("pgn", ""),
    )


def store(games):
    me = CFG.username.lower()
    rows = [game_row(g, me) for g in games
            if g.get("rules") == "chess" and g.get("time_class") in CFG.time_classes and g.get("pgn")]
    db.many("""INSERT OR IGNORE INTO games(uuid,url,end_time,time_class,time_control,my_color,my_rating,
               opp_name,opp_rating,result,result_detail,opening,pgn) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""", rows)
    return len(rows)


def sync():
    """Sync Chess.com, then Lichess. One site failing doesn't stop the other."""
    errors, new = [], 0
    for name, fn in (("Chess.com", sync_chesscom), ("Lichess", sync_lichess)):
        try:
            new += fn()
        except Exception as e:
            errors.append("%s: %s" % (name, e))
    db.meta_set("last_sync", int(time.time()))
    if errors:
        raise RuntimeError("; ".join(errors))
    return new


def sync_chesscom():
    """Fetch archives in the backfill window. Old months are fetched once, the last two every time."""
    base = API.format(u=CFG.username.lower())
    archives = _get(base + "/games/archives").get("archives", [])
    cutoff = time.time() - CFG.backfill_days * 86400
    cut = time.strftime("%Y/%m", time.gmtime(cutoff))
    done = set((db.meta_get("months_done") or "").split(","))
    recent = archives[-2:]
    new = 0
    for url in archives:
        month = url[-7:]
        if month < cut:
            continue
        if url not in recent and month in done:
            continue
        games = _get(url).get("games", [])
        new += store(games)
        if url not in recent:
            done.add(month)
        time.sleep(0.5)
    db.meta_set("months_done", ",".join(sorted(m for m in done if m)))
    try:
        stats = _get(base + "/stats")
        for tc in ("rapid", "blitz", "daily", "bullet"):
            r = stats.get("chess_" + tc, {}).get("last", {}).get("rating")
            if r:
                db.meta_set("rating_" + tc, r)
    except Exception:
        pass
    return new


# ---- Lichess ----------------------------------------------------------------
# Public game export, no token needed. Lichess games are stored in the same table
# with uuid "lichess:<id>" and a lichess.org url; is_lichess() tells them apart.

LICHESS_API = "https://lichess.org/api/games/user/{u}"
# Lichess speed -> the time classes this app uses (Chess.com's names).
LICHESS_SPEED = {"ultraBullet": "bullet", "bullet": "bullet", "blitz": "blitz",
                 "rapid": "rapid", "classical": "rapid", "correspondence": "daily"}
LICHESS_SKIP = {"created", "started", "aborted", "noStart", "unknownFinish", "cheat"}


def is_lichess(url):
    return "lichess.org" in (url or "")


def lichess_row(g, me):
    """One exported Lichess game -> a games row, or None if it shouldn't count."""
    if g.get("variant") != "standard" or g.get("status") in LICHESS_SKIP or not g.get("pgn"):
        return None
    tc = LICHESS_SPEED.get(g.get("speed"))
    if tc not in CFG.time_classes:
        return None
    players = g.get("players", {})
    white_id = (players.get("white", {}).get("user") or {}).get("id", "")
    color = "white" if white_id == me else "black"
    mine, opp = players.get(color, {}), players.get("black" if color == "white" else "white", {})
    if (mine.get("user") or {}).get("id", "") != me:
        return None
    winner = g.get("winner")
    # A finished Lichess game with no winner is a draw (agreed, stalemate, repetition, timeout vs insufficient...).
    result = "draw" if not winner else "win" if winner == color else "loss"
    opp_name = (opp.get("user") or {}).get("name") or (
        "Lichess AI level %s" % opp["aiLevel"] if opp.get("aiLevel") else "Anonymous")
    clock = g.get("clock")
    tcontrol = "%d+%d" % (clock["initial"], clock["increment"]) if clock else (
        "1/%d" % (g["daysPerTurn"] * 86400) if g.get("daysPerTurn") else "-")
    opening = re.sub(r"[:,]", "", (g.get("opening") or {}).get("name", ""))
    return (
        "lichess:" + g["id"], "https://lichess.org/" + g["id"], int(g.get("lastMoveAt", 0)) // 1000, tc,
        tcontrol, color, mine.get("rating"), opp_name, opp.get("rating"), result, g.get("status", ""),
        " ".join(opening.split()[:5]), g["pgn"],
    )


def sync_lichess():
    """Fetch every finished Lichess game started in the backfill window.

    Lichess filters by start time, so a correspondence game that began before the newest stored
    game would be missed by an incremental "since". Re-reading the window is one small streamed
    request, and INSERT OR IGNORE skips games already stored."""
    user = CFG.lichess_user.lower()
    if not user:
        return 0
    since = (int(time.time()) - CFG.backfill_days * 86400) * 1000
    r = requests.get(LICHESS_API.format(u=user),
                     params={"since": since, "pgnInJson": "true", "opening": "true", "clocks": "false",
                             "evals": "false", "moves": "true"},
                     headers={"User-Agent": "chess-habit-dashboard/1.0 (personal use)", "Accept": "application/x-ndjson"},
                     timeout=60)
    if r.status_code == 429:   # Lichess asks clients to wait a full minute after a 429
        raise RuntimeError("rate limited, will retry next sync")
    r.raise_for_status()
    rows = []
    for line in r.text.splitlines():
        if line.strip():
            row = lichess_row(json.loads(line), user)
            if row:
                rows.append(row)
    db.many("""INSERT OR IGNORE INTO games(uuid,url,end_time,time_class,time_control,my_color,my_rating,
               opp_name,opp_rating,result,result_detail,opening,pgn) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""", rows)
    return len(rows)
