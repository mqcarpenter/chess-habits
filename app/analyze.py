"""Run Stockfish over each game and turn bad moves into habit-tagged moments."""
import atexit
import io
import math
import threading
import time

import chess
import chess.engine
import chess.pgn

from . import db
from .config import CFG

VALUES = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9, chess.KING: 0}
MISTAKE = 20.0   # win% drop for a mistake (Lichess scale)
BLUNDER = 30.0
MATE_CP = 10000

_engine = None
_elock = threading.Lock()


def shutdown():
    global _engine
    with _elock:
        if _engine is not None:
            try:
                _engine.quit()
            except Exception:
                pass
            _engine = None


atexit.register(shutdown)


def engine():
    global _engine
    if _engine is None:
        _engine = chess.engine.SimpleEngine.popen_uci(CFG.engine_path)
        _engine.configure({"Threads": CFG.engine_threads, "Hash": CFG.engine_hash})
    return _engine


def win_pct(cp):
    cp = max(-1500, min(1500, cp))
    return 50 + 50 * (2 / (1 + math.exp(-0.00368208 * cp)) - 1)


class Eval:
    __slots__ = ("cp", "mate", "best")

    def __init__(self, cp, mate, best):
        self.cp, self.mate, self.best = cp, mate, best


def evaluate(board, ms=None):
    """Score from White's point of view, plus the engine's best move."""
    if board.is_checkmate():
        return Eval(-MATE_CP if board.turn == chess.WHITE else MATE_CP, 0, None)
    if board.is_stalemate() or board.is_insufficient_material():
        return Eval(0, None, None)
    with _elock:
        info = engine().analyse(board, chess.engine.Limit(time=(ms or CFG.engine_ms) / 1000))
    s = info["score"].white()
    pv = info.get("pv") or [None]
    return Eval(s.score(mate_score=MATE_CP), s.mate(), pv[0])


def non_pawn(board):
    return sum(VALUES[p.piece_type] for p in board.piece_map().values() if p.piece_type not in (chess.PAWN, chess.KING))


def phase(board, move_no):
    if move_no <= 10:
        return "opening"
    npm = non_pawn(board)
    queens = len(board.pieces(chess.QUEEN, chess.WHITE)) + len(board.pieces(chess.QUEEN, chess.BLACK))
    if npm <= 13 or (queens == 0 and npm <= 20):
        return "endgame"
    return "middlegame"


def en_prise(board, sq, owner):
    piece = board.piece_at(sq)
    if not piece or piece.color != owner:
        return False
    attackers = board.attackers(not owner, sq)
    if not attackers:
        return False
    if not board.attackers(owner, sq):
        return True
    low = min(VALUES[board.piece_at(a).piece_type] or 100 for a in attackers)
    return low < VALUES[piece.piece_type]


def move_accuracy(drop):
    """Lichess's per-move accuracy from the drop in winning chances (0-100)."""
    return max(0.0, min(100.0, 103.1668 * math.exp(-0.04354 * max(0.0, drop)) - 3.1669))


def game_accuracy(accs):
    """Average of the plain mean and the harmonic mean, so one blunder pulls the score down (Lichess-style)."""
    if not accs:
        return None
    mean = sum(accs) / len(accs)
    harm = len(accs) / sum(1 / max(a, 1.0) for a in accs)
    return round((mean + harm) / 2, 1)


OPENING_END = 12     # the opening is judged after your 12th move
STRONG_DROP = 2.0    # a strong move loses under 2% winning chance
BOOK_MOVES = 8       # moves 1-8 are mostly memorized theory, so they don't count as strong moves


def base_seconds(tc):
    try:
        if "/" in tc:
            return None  # daily
        return int(tc.split("+")[0])
    except Exception:
        return None


def classify(before_board, move, after_board, me, ev_b, ev_a, opp_drop, move_no):
    sign = 1 if me == chess.WHITE else -1
    if after_board.is_stalemate():
        return "endgame_slip", "Stalemated the opponent"
    if ev_a.mate is not None and ev_a.mate * sign < 0 or after_board.is_checkmate():
        return "walked_into_mate", "Allowed a forced mate"
    if ev_b.mate is not None and ev_b.mate * sign > 0 and not (ev_a.mate is not None and ev_a.mate * sign > 0):
        return "missed_mate", "Had a forced mate in %d" % abs(ev_b.mate)
    reply = ev_a.best
    if reply is not None and after_board.is_capture(reply):
        target = reply.to_square
        victim = after_board.piece_at(target)
        if victim and VALUES[victim.piece_type] >= 3:
            name = chess.piece_name(victim.piece_type)
            if target == move.to_square:
                return "hung_piece", "Moved your %s to an attacked square" % name
            if before_board.piece_at(target) == victim and en_prise(before_board, target, me):
                return "missed_threat", "Your %s was already under attack" % name
            return "hung_piece", "Left your %s undefended" % name
    if opp_drop >= MISTAKE or (ev_b.best is not None and before_board.is_capture(ev_b.best)):
        return "missed_win", "Missed a chance to win material"
    if phase(before_board, move_no) == "endgame":
        return "endgame_slip", "Let a good endgame slip"
    return "allowed_tactic", "Allowed a tactic"


def analyze_game(g):
    game = chess.pgn.read_game(io.StringIO(g["pgn"]))
    if game is None:
        return [], dict(game_uuid=g["uuid"])
    me = chess.WHITE if g["my_color"] == "white" else chess.BLACK
    sign = 1 if me == chess.WHITE else -1
    nodes = list(game.mainline())
    boards = [game.board()]
    for n in nodes:
        boards.append(n.board())
    evals = [evaluate(b) for b in boards]
    base = base_seconds(g["time_control"] or "")
    out = []
    drops = [0.0] * len(nodes)
    for i, n in enumerate(nodes):
        mover = boards[i].turn
        s = 1 if mover == chess.WHITE else -1
        drops[i] = win_pct(s * evals[i].cp) - win_pct(s * evals[i + 1].cp)

    reached_winning_endgame = False
    found_mate = False
    accs, strong, opening_win, low = [], 0, None, 100.0
    for i, n in enumerate(nodes):
        b, a = boards[i], boards[i + 1]
        if b.turn != me:
            continue
        move = n.move
        move_no = b.fullmove_number
        wb = win_pct(sign * evals[i].cp)
        wa = win_pct(sign * evals[i + 1].cp)
        drop = wb - wa
        opp_drop = drops[i - 1] if i > 0 else 0.0
        ph = phase(b, move_no)
        accs.append(move_accuracy(drop))
        low = min(low, wa)
        if move_no == OPENING_END:
            opening_win = wa
        # Strong move: best or nearly best, in a position that was still in play, with a real choice to make.
        if (move_no > BOOK_MOVES and drop < STRONG_DROP and 3 < wb < 97
                and b.legal_moves.count() > 1 and not (i > 0 and b.is_capture(move) and nodes[i - 1].move
                                                       and move.to_square == nodes[i - 1].move.to_square)):
            strong += 1
        if ph == "endgame" and wb >= 80:
            reached_winning_endgame = True
        best = evals[i].best
        had_mate = evals[i].mate is not None and evals[i].mate * sign > 0
        keeps_mate = evals[i + 1].mate is not None and evals[i + 1].mate * sign > 0 or a.is_checkmate()
        clock = n.clock()
        row = dict(game_uuid=g["uuid"], ply=i, move_no=move_no, fen_before=b.fen(),
                   played_uci=move.uci(), played_san=b.san(move),
                   best_uci=best.uci() if best else None, best_san=b.san(best) if best else None,
                   win_before=round(wb, 1), win_after=round(wa, 1), wdrop=round(drop, 1),
                   clock=clock, phase=ph)
        is_mistake = drop >= MISTAKE or (had_mate and not keeps_mate and abs(evals[i].mate) <= 3)
        if is_mistake and best is not None and best != move:
            habit, note = classify(b, move, a, me, evals[i], evals[i + 1], opp_drop, move_no)
            sev = "blunder" if drop >= BLUNDER else "mistake"
            out.append(dict(row, kind="mistake", habit=habit, severity=sev, note=note))
            # Under 10% of the clock, but never more than 30 s (in bullet, 30 s is half the game).
            if base and clock is not None and clock < max(base * 0.1, min(30, base * 0.2)):
                out.append(dict(row, kind="mistake", habit="time_trouble", severity=sev,
                                note="Blundered with %ds left" % int(clock)))
        else:
            if had_mate and keeps_mate and abs(evals[i].mate) <= 4 and not found_mate:
                found_mate = True  # one reward per mating attack, not one per move of it
                out.append(dict(row, kind="good", habit="missed_mate", severity="", note="Found the mating attack"))
            elif opp_drop >= MISTAKE and drop < 10 and b.is_capture(move):
                out.append(dict(row, kind="good", habit="missed_win", severity="", note="Punished their mistake"))
    if reached_winning_endgame and g["result"] == "win":
        out.append(dict(game_uuid=g["uuid"], ply=len(nodes), move_no=boards[-1].fullmove_number, fen_before=None,
                        played_uci=None, played_san=None, best_uci=None, best_san=None, win_before=None,
                        win_after=None, wdrop=None, clock=None, phase="endgame", kind="good",
                        habit="endgame_slip", severity="", note="Converted a winning endgame"))
    stats = dict(game_uuid=g["uuid"], my_moves=len(accs), accuracy=game_accuracy(accs), strong_moves=strong,
                 opening_win=None if opening_win is None else round(opening_win, 1), low_win=round(low, 1))
    return out, stats


COLS = ["game_uuid", "kind", "habit", "severity", "ply", "move_no", "fen_before", "played_uci", "played_san",
        "best_uci", "best_san", "win_before", "win_after", "wdrop", "clock", "phase", "note"]


STAT_COLS = ["game_uuid", "my_moves", "accuracy", "strong_moves", "opening_win", "low_win"]


def save(g, result):
    moments, stats = result
    db.x("INSERT OR REPLACE INTO game_stats(%s) VALUES(%s)" % (",".join(STAT_COLS), ",".join("?" * len(STAT_COLS))),
         tuple(stats.get(c) for c in STAT_COLS))
    db.x("DELETE FROM moments WHERE game_uuid=?", (g["uuid"],))
    db.many("INSERT INTO moments(%s) VALUES(%s)" % (",".join(COLS), ",".join("?" * len(COLS))),
            [tuple(m.get(c) for c in COLS) for m in moments])
    db.x("UPDATE games SET analyzed=1, analyzed_at=? WHERE uuid=?", (int(time.time()), g["uuid"]))


def analyze_pending(limit=None, stop=None):
    rows = db.q("SELECT * FROM games WHERE analyzed=0 ORDER BY end_time DESC" + (" LIMIT %d" % limit if limit else ""))
    done = 0
    for g in rows:
        if stop and stop.is_set():
            break
        try:
            save(g, analyze_game(g))
        except Exception as e:  # keep going, mark as failed
            db.x("UPDATE games SET analyzed=-1 WHERE uuid=?", (g["uuid"],))
            print("analyze failed", g["uuid"], e, flush=True)
        done += 1
    return done


def check_move(fen, uci, best_uci):
    """Accept the engine move, or any move that keeps nearly the same winning chances."""
    board = chess.Board(fen)
    move = chess.Move.from_uci(uci)
    if move not in board.legal_moves:
        return False, "Illegal move"
    if uci == best_uci:
        return True, "That's the best move."
    me = board.turn
    s = 1 if me == chess.WHITE else -1
    ref = evaluate(board, 400)
    after = board.copy()
    after.push(move)
    if after.is_checkmate():
        return True, "Checkmate. That works too."
    ev = evaluate(after, 400)
    gap = win_pct(s * ref.cp) - win_pct(s * ev.cp)
    if gap <= 5:
        return True, "That works too."
    return False, "Not quite. Look again."
