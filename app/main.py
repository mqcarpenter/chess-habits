import threading
import time
import traceback
from collections import defaultdict

import chess
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import analyze, db, explain, fetch, scoring
from .config import CFG

app = FastAPI(title="Chess habit dashboard")
_wake = threading.Event()
_stop = threading.Event()
STATUS = {"state": "starting", "error": None}


def worker():
    while not _stop.is_set():
        try:
            STATUS["state"] = "syncing"
            fetch.sync()
            STATUS["error"] = None
        except Exception as e:
            STATUS["error"] = "Sync failed: %s" % e
            traceback.print_exc()
        try:
            while not _stop.is_set():
                STATUS["state"] = "analyzing"
                if not analyze.analyze_pending(limit=3, stop=_stop):
                    break
        except Exception as e:
            STATUS["error"] = "Analysis failed: %s" % e
            traceback.print_exc()
        STATUS["state"] = "idle"
        _wake.wait(CFG.poll_minutes * 60)
        _wake.clear()


@app.on_event("startup")
def start():
    db.con()
    threading.Thread(target=worker, daemon=True).start()


@app.on_event("shutdown")
def stop():
    _stop.set()
    _wake.set()
    analyze.shutdown()


def solved_ids():
    """First solve per puzzle that came before any reveal. Only these earn points."""
    rows = db.q("SELECT moment_id, ts, uci, solved FROM attempts ORDER BY ts, id")
    seen_reveal, out = set(), {}
    for r in rows:
        mid = r["moment_id"]
        if r["uci"] in ("reveal", "hint"):   # a hint or a reveal means no points for that puzzle
            seen_reveal.add(mid)
        elif r["solved"] and mid not in out and mid not in seen_reveal:
            out[mid] = r["ts"]
    return out


def compute():
    good = solved_ids()
    state, total, ledger, _ = scoring.compute(good)
    return state, total, ledger, good


@app.get("/api/summary")
def summary():
    state, total, ledger, solved = compute()
    now = time.time()
    counts = db.q("SELECT analyzed, COUNT(*) n FROM games GROUP BY analyzed")
    c = {r["analyzed"]: r["n"] for r in counts}
    last10 = ledger[-10:]
    prev10 = ledger[-20:-10]
    month = [g for g in ledger if g["end_time"] >= now - 30 * 86400]
    week = [g for g in ledger if g["end_time"] >= now - 7 * 86400]
    prev_week = [g for g in ledger if now - 14 * 86400 <= g["end_time"] < now - 7 * 86400]

    def avg(gs):
        return round(sum(g["delta"] for g in gs) / len(gs)) if gs else None

    def hits(games, h):
        return sum(1 for g in games if any(m["habit"] == h and m["kind"] == "mistake" for m in g["moments"]))

    def cost(games, h):
        return sum(l["pts"] for g in games for l in g["lines"] if l["habit"] == h and l["pts"] < 0)

    open_by = defaultdict(int)
    for g in ledger:
        for m in g["moments"]:
            if m["kind"] == "mistake" and m["id"] not in solved and m.get("best_san"):
                open_by[m["habit"]] += 1

    habits = []
    for h, spec in scoring.HABITS.items():
        st = state[h]
        habits.append({
            "key": h, "label": spec["label"], "kind": spec["kind"], "tip": spec["tip"],
            "points": st["points"], "hit_streak": st["hit_streak"], "clean_streak": st["clean_streak"],
            "best_clean": st["best_clean"], "last10": hits(last10, h), "prev10": hits(prev10, h) if len(prev10) == 10 else None,
            "cost30": cost(month, h), "open": open_by[h],
            "recent": st["history"][-20:],
        })
    worst = min(habits, key=lambda x: x["cost30"]) if habits else None

    games = []
    for g in reversed(ledger[-30:]):
        games.append({k: g[k] for k in ("uuid", "url", "end_time", "time_class", "my_color", "my_rating", "opp_name",
                                         "opp_rating", "result", "result_detail", "opening", "delta", "lines")}
                     | {"accuracy": (g["stats"] or {}).get("accuracy"),
                        "site": "lichess" if fetch.is_lichess(g["url"]) else "chesscom"}
                     | {"mistakes": [{"id": m["id"], "habit": m["habit"], "move_no": m["move_no"],
                                      "played": m["played_san"], "note": m["note"], "severity": m["severity"],
                                      "solved": m["id"] in solved}
                                     for m in g["moments"] if m["kind"] == "mistake"]})
    # Ratings are Chess.com's: Lichess uses a different scale, so its games stay out of the rating chart.
    series = {tc: [[g["end_time"], g["my_rating"]] for g in ledger
                   if g["time_class"] == tc and not fetch.is_lichess(g["url"])][-60:]
              for tc in ("rapid", "blitz", "daily", "bullet")}
    ratings = {tc: db.meta_get("rating_" + tc) or (series[tc][-1][1] if series[tc] else None)
               for tc in ("rapid", "blitz", "daily", "bullet")}
    return {
        "openings": openings(ledger),
        "user": CFG.username,
        "lichess_user": CFG.lichess_user,
        "total": total,
        "week": sum(g["delta"] for g in week),
        "week_games": len(week),
        "prev_week": sum(g["delta"] for g in prev_week),
        "prev_week_games": len(prev_week),
        # Am I improving? Average points per game, last 10 vs the 10 before.
        "form": {"last10": avg(last10), "prev10": avg(prev10) if len(prev10) == 10 else None},
        "game_series": [[g["end_time"], g["delta"]] for g in ledger][-40:],
        "last": ledger[-1]["delta"] if ledger else 0,
        "games_scored": len(ledger),
        "points_series": [[g["end_time"], g["running"]] for g in ledger][-60:],
        "habits": habits,
        "worst": worst and {"label": worst["label"], "cost30": worst["cost30"], "key": worst["key"]},
        "games": games,
        "ratings": ratings,
        "rating_series": series,
        "status": {"state": STATUS["state"], "error": STATUS["error"], "analyzed": c.get(1, 0),
                   "pending": c.get(0, 0), "failed": c.get(-1, 0), "last_sync": db.meta_get("last_sync")},
        "rules": {"penalty": scoring.PENALTY, "good": scoring.GOOD, "clean": scoring.CLEAN,
                  "redeem": scoring.REDEEM, "breakout": scoring.BREAKOUT,
                  "acc_cap": scoring.ACC_CAP, "acc_window": scoring.ACC_WINDOW, "strong_cap": scoring.STRONG_CAP,
                  "opening_ok": scoring.OPENING_OK, "opening_good": scoring.OPENING_GOOD, "comeback": scoring.COMEBACK},
    }


def openings(ledger, min_games=3):
    """Your record and play in each opening you've played at least 3 times, by colour."""
    by = defaultdict(list)
    for g in ledger:
        if g["opening"]:
            by[(g["opening"], g["my_color"])].append(g)
    out = []
    for (name, color), gs in by.items():
        if len(gs) < min_games:
            continue
        st = [g["stats"] for g in gs if g["stats"] and g["stats"].get("accuracy") is not None]
        ow = [s["opening_win"] for s in st if s.get("opening_win") is not None]
        w = sum(g["result"] == "win" for g in gs)
        d = sum(g["result"] == "draw" for g in gs)
        out.append({"name": name, "color": color, "games": len(gs), "w": w, "d": d, "l": len(gs) - w - d,
                    "score": round(100 * (w + d / 2) / len(gs)),
                    "accuracy": round(sum(s["accuracy"] for s in st) / len(st)) if st else None,
                    "after12": round(sum(ow) / len(ow)) if ow else None})
    out.sort(key=lambda o: (-o["score"], -o["games"]))
    return out


@app.post("/api/sync")
def sync_now():
    _wake.set()
    return {"ok": True}


@app.get("/api/puzzles")
def puzzles(habit: str = ""):
    solved = solved_ids()
    tried = {r["moment_id"] for r in db.q("SELECT DISTINCT moment_id FROM attempts")}
    sql = ("SELECT m.id,m.habit,m.move_no,m.note,m.severity,g.opp_name,g.end_time FROM moments m "
           "JOIN games g ON g.uuid=m.game_uuid WHERE m.kind='mistake' AND m.best_san IS NOT NULL "
           "AND m.habit!='time_trouble'")
    args = ()
    if habit:
        if habit == "time_trouble":
            sql = sql.replace("AND m.habit!='time_trouble'", "AND m.habit='time_trouble'")
        else:
            sql += " AND m.habit=?"
            args = (habit,)
    rows = db.q(sql + " ORDER BY g.end_time DESC, m.ply", args)
    for r in rows:
        r["solved"] = r["id"] in solved
        r["tried"] = r["id"] in tried
    rows.sort(key=lambda r: (r["solved"], -r["end_time"]))
    return rows


def _moment(mid):
    rows = db.q("SELECT m.*, g.url, g.opp_name, g.end_time, g.my_color FROM moments m JOIN games g "
                "ON g.uuid=m.game_uuid WHERE m.id=?", (mid,))
    if not rows or not rows[0]["fen_before"]:
        raise HTTPException(404, "No such puzzle")
    return rows[0]


def _help_used(mid):
    rows = db.q("SELECT uci FROM attempts WHERE moment_id=? AND uci IN ('hint','reveal')", (mid,))
    return {"hints": sum(r["uci"] == "hint" for r in rows), "revealed": any(r["uci"] == "reveal" for r in rows)}


@app.get("/api/puzzle/{mid}")
def puzzle(mid: int):
    m = _moment(mid)
    board = chess.Board(m["fen_before"])
    spec = scoring.HABITS.get(m["habit"], {})
    return {
        "id": m["id"], "fen": m["fen_before"], "turn": "white" if board.turn else "black",
        "legal": [mv.uci() for mv in board.legal_moves], "habit": m["habit"], "label": spec.get("label"),
        "tip": spec.get("tip"), "move_no": m["move_no"], "opp": m["opp_name"], "url": m["url"],
        "end_time": m["end_time"], "solved": m["id"] in solved_ids(),
        "in_check": board.is_check(),
        # What happened in the game, so the puzzle starts from your mistake.
        "played_san": m["played_san"], "played_uci": m["played_uci"], "severity": m["severity"],
        "win_before": round(m["win_before"]) if m["win_before"] is not None else None,
        "win_after": round(m["win_after"]) if m["win_after"] is not None else None,
        **_help_used(mid),
    }


_what_cache = {}


@app.get("/api/puzzle/{mid}/what")
def what_happened(mid: int):
    """The position after your game move and the opponent's best answer to it."""
    if mid not in _what_cache:
        m = _moment(mid)
        _what_cache[mid] = explain.after_played(m["fen_before"], m["played_uci"])
    return _what_cache[mid]


class Hint(BaseModel):
    level: int = 1


@app.post("/api/puzzle/{mid}/hint")
def hint(mid: int, body: Hint):
    """Level 1: which piece to move. Level 2: where it goes. Either one ends the chance of points."""
    m = _moment(mid)
    db.x("INSERT INTO attempts(moment_id,ts,uci,solved) VALUES(?,?,?,0)", (mid, int(time.time()), "hint"))
    board = chess.Board(m["fen_before"])
    frm = m["best_uci"][:2]
    piece = board.piece_at(chess.parse_square(frm))
    out = {"level": 1, "from": frm, "piece": chess.piece_name(piece.piece_type) if piece else "piece"}
    if body.level >= 2:
        out.update(level=2, to=m["best_uci"][2:4])
    return out


def _solution(m):
    board = chess.Board(m["fen_before"])
    best = chess.Move.from_uci(m["best_uci"])
    return {"best": m["best_san"], "best_uci": m["best_uci"], "why": explain.describe(board, best, owner="their"),
            "best_win": explain.win_after_move(m["fen_before"], m["best_uci"]),
            "played": m["played_san"], "played_uci": m["played_uci"], "note": m["note"],
            "win_before": round(m["win_before"]) if m["win_before"] is not None else None,
            "win_after": round(m["win_after"]) if m["win_after"] is not None else None}


class Try(BaseModel):
    uci: str


@app.post("/api/puzzle/{mid}/try")
def try_move(mid: int, body: Try):
    m = _moment(mid)
    first = mid not in solved_ids()
    ok, msg = analyze.check_move(m["fen_before"], body.uci, m["best_uci"])
    db.x("INSERT INTO attempts(moment_id,ts,uci,solved) VALUES(?,?,?,?)", (mid, int(time.time()), body.uci, int(ok)))
    earned = scoring.REDEEM if ok and first and mid in solved_ids() else 0
    out = {"ok": ok, "msg": msg, "earned": earned, **_help_used(mid)}
    if ok:
        out.update(_solution(m))
        if body.uci != m["best_uci"]:  # their own good move: describe it too
            board = chess.Board(m["fen_before"])
            mv = chess.Move.from_uci(body.uci)
            out.update(yours=board.san(mv), yours_why=explain.describe(board, mv, owner="their"),
                       yours_win=explain.win_after_move(m["fen_before"], body.uci))
    return out


@app.post("/api/puzzle/{mid}/reveal")
def reveal(mid: int):
    m = _moment(mid)
    db.x("INSERT INTO attempts(moment_id,ts,uci,solved) VALUES(?,?,?,0)", (mid, int(time.time()), "reveal"))
    return _solution(m)


STATIC = __file__.rsplit("/", 1)[0] + "/static"
NO_CACHE = {"Cache-Control": "no-cache"}


@app.get("/")
def index():
    return FileResponse(STATIC + "/index.html", headers=NO_CACHE)


@app.get("/sw.js")
def service_worker():
    # Served from the root so it controls the whole app.
    return FileResponse(STATIC + "/sw.js", media_type="text/javascript", headers=NO_CACHE)


@app.get("/manifest.webmanifest")
def manifest():
    return FileResponse(STATIC + "/manifest.webmanifest", media_type="application/manifest+json")


app.mount("/static", StaticFiles(directory=__file__.rsplit("/", 1)[0] + "/static"), name="static")
