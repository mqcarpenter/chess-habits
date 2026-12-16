"""Per-game points. Replayed from the start each time, so rule changes apply to all history."""
from collections import defaultdict

from . import db

# A repeat habit costs more: each hit in your last 5 games adds 0.5x to the penalty (max 3x).
# defense: you lose points when it happens, earn a little for every clean game.
# chance: you lose points when you miss it, earn points when you take it.
HABITS = {
    "hung_piece":       {"label": "Hung a piece",            "kind": "defense",
                         "tip": "Before you let go of a piece: is the square attacked, and is the piece it left still defended?"},
    "missed_threat":    {"label": "Missed their threat",     "kind": "defense",
                         "tip": "After every opponent move, ask: what does that move attack?"},
    "walked_into_mate": {"label": "Walked into mate",        "kind": "defense",
                         "tip": "Check every enemy check and capture near your king before you move."},
    "allowed_tactic":   {"label": "Allowed a tactic",        "kind": "defense",
                         "tip": "Look for forks, pins and skewers your move allows. Are your king and queen on one line?"},
    "time_trouble":     {"label": "Time-trouble blunder",    "kind": "defense",
                         "tip": "Bank time early. Keep 20% of your clock for the last phase."},
    "missed_win":       {"label": "Missed a free win",       "kind": "chance",
                         "tip": "After their move, check if anything of theirs is loose. Free material first."},
    "missed_mate":      {"label": "Missed mate",             "kind": "chance",
                         "tip": "When their king is exposed, check every check first."},
    "endgame_slip":     {"label": "Endgame slip",            "kind": "chance",
                         "tip": "When winning: trade pieces, push passed pawns, and give the king a square to avoid stalemate."},
}

PENALTY = {"mistake": 6, "blunder": 10}
GOOD = 4            # took a chance (punished a mistake, found mate, converted)
CLEAN = 1           # clean game on a defense habit
REDEEM = 3          # solved the puzzle made from a mistake (once per puzzle)
BREAKOUT = 3        # clean game right after a bad run (2+ hits in the last 5 games)
MAX_MULT = 3.0


def compute(solved=None):
    """solved: {moment_id: ts} of puzzles that earn redemption points."""
    games = db.q("SELECT uuid,url,end_time,time_class,time_control,my_color,my_rating,opp_name,opp_rating,"
                 "result,result_detail,opening FROM games WHERE analyzed=1 ORDER BY end_time")
    moments = defaultdict(list)
    for m in db.q("SELECT id,game_uuid,kind,habit,severity,move_no,played_san,best_san,wdrop,note,phase "
                  "FROM moments ORDER BY ply"):
        moments[m["game_uuid"]].append(m)
    if solved is None:
        solved = {r["moment_id"]: r["ts"] for r in db.q(
            "SELECT moment_id, MIN(ts) ts FROM attempts WHERE solved=1 GROUP BY moment_id")}

    state = {h: {"points": 0, "hit_streak": 0, "clean_streak": 0, "best_clean": 0, "history": []} for h in HABITS}
    total = 0
    ledger = []
    for g in games:
        ms = moments.get(g["uuid"], [])
        live = "/" not in (g["time_control"] or "")
        lines = []
        clean_pts, clean_n = 0, 0
        for h, spec in HABITS.items():
            st = state[h]
            hits = [m for m in ms if m["habit"] == h and m["kind"] == "mistake"]
            goods = [m for m in ms if m["habit"] == h and m["kind"] == "good"]
            pts = 0
            if hits:
                repeats = sum(st["history"][-5:])
                mult = min(1 + 0.5 * repeats, MAX_MULT)
                base = sum(PENALTY.get(m["severity"], 6) for m in hits)
                pts -= round(base * mult)
                why = "%dx %s" % (len(hits), spec["label"].lower())
                if repeats:
                    why += ", repeat habit x%.1f" % mult
                lines.append({"habit": h, "pts": -round(base * mult), "why": why})
                st["hit_streak"] += 1
                st["clean_streak"] = 0
            else:
                applicable = spec["kind"] == "defense" and (h != "time_trouble" or live)
                if applicable:
                    recent_hits = sum(st["history"][-5:])
                    st["clean_streak"] += 1
                    st["best_clean"] = max(st["best_clean"], st["clean_streak"])
                    bonus = CLEAN + min(st["clean_streak"] // 3, 4)
                    clean_pts += bonus
                    clean_n += 1
                    if st["hit_streak"] and recent_hits >= 2:
                        lines.append({"habit": h, "pts": BREAKOUT, "why": "Broke a bad run: " + spec["label"].lower()})
                        bonus += BREAKOUT
                    pts += bonus
                st["hit_streak"] = 0
            if goods:
                pts += GOOD * len(goods)
                lines.append({"habit": h, "pts": GOOD * len(goods), "why": goods[0]["note"]})
            st["history"].append(1 if hits else 0)
            st["points"] += pts
            total += pts
        if clean_pts:
            lines.append({"habit": "clean", "pts": clean_pts, "why": "Clean on %d habits" % clean_n})
        ledger.append({**g, "moments": ms, "lines": lines, "running": total})
    # per-game delta = running total difference
    prev = 0
    for row in ledger:
        row["delta"] = row["running"] - prev
        prev = row["running"]

    # puzzle redemptions
    by_id = {m["id"]: m for g in ledger for m in g["moments"]}
    for m_id in solved:
        m = by_id.get(m_id)
        if m and m["kind"] == "mistake":
            state[m["habit"]]["points"] += REDEEM
            total += REDEEM
    return state, total, ledger, solved
