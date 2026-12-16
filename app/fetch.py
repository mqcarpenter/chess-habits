"""Pull games from the Chess.com public API into the database."""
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
    db.meta_set("last_sync", int(time.time()))
    try:
        stats = _get(base + "/stats")
        for tc in ("rapid", "blitz", "daily", "bullet"):
            r = stats.get("chess_" + tc, {}).get("last", {}).get("rating")
            if r:
                db.meta_set("rating_" + tc, r)
    except Exception:
        pass
    return new
