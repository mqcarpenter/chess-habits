"""Plain-language descriptions of puzzle moves: what your game move allowed, and why the better move works."""
import chess

from .analyze import evaluate, win_pct, VALUES

NAMES = {chess.PAWN: "pawn", chess.KNIGHT: "knight", chess.BISHOP: "bishop", chess.ROOK: "rook",
         chess.QUEEN: "queen", chess.KING: "king"}


def _captured(board, move):
    """The piece a move takes, or None."""
    if not board.is_capture(move):
        return None
    if board.is_en_passant(move):
        return chess.PAWN
    p = board.piece_at(move.to_square)
    return p.piece_type if p else None


def _targets(after, square, color):
    """Valuable enemy pieces the piece on `square` attacks after the move (king included)."""
    out = []
    for sq in after.attacks(square):
        p = after.piece_at(sq)
        if p and p.color != color and (p.piece_type == chess.KING or VALUES[p.piece_type] >= 3):
            out.append(p.piece_type)
    return sorted(out, key=lambda t: -(100 if t == chess.KING else VALUES[t]))


def _join(names):
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def describe(board, move, owner="the", ms=250):
    """One sentence on what `move` does. owner is how to name the other side's pieces ("your" / "their")."""
    san = board.san(move)
    me = board.turn
    parts = []
    cap = _captured(board, move)
    if cap:
        parts.append("takes %s %s on %s" % (owner, NAMES[cap], chess.square_name(move.to_square)))
    after = board.copy()
    after.push(move)
    if after.is_checkmate():
        parts.append("is checkmate")
        return "%s %s." % (san, " and ".join(parts))
    if after.is_stalemate():
        return "%s is stalemate." % san
    targets = _targets(after, move.to_square, me)
    if len(targets) >= 2:
        parts.append("attacks %s %s at once" % (owner, _join([NAMES[t] for t in targets])))
    elif after.is_check():
        parts.append("gives check")
    elif len(targets) == 1 and not cap:
        sq = next(q for q in after.attacks(move.to_square)
                  if after.piece_at(q) and after.piece_at(q).color != me and after.piece_at(q).piece_type == targets[0])
        parts.append("attacks %s %s on %s" % (owner, NAMES[targets[0]], chess.square_name(sq)))
    ev = evaluate(after, ms)
    if ev.mate is not None and (ev.mate > 0) == (me == chess.WHITE) and ev.mate != 0:
        parts.append("leads to mate in %d" % abs(ev.mate))
    if not parts:
        return "%s is a quiet move that keeps your position safe." % san
    return "%s %s." % (san, _join(parts))


def after_played(fen, played_uci, ms=300):
    """The position after your game move, the opponent's best answer and what it does."""
    board = chess.Board(fen)
    me = board.turn
    s = 1 if me == chess.WHITE else -1
    move = chess.Move.from_uci(played_uci)
    after = board.copy()
    after.push(move)
    if after.is_game_over():
        return {"fen": after.fen(), "reply_uci": None, "reply_san": None, "text": "The game ended there."}
    ev = evaluate(after, ms)
    reply = ev.best
    if reply is None:
        return {"fen": after.fen(), "reply_uci": None, "reply_san": None, "text": ""}
    text = describe(after, reply, owner="your", ms=ms)
    return {"fen": after.fen(), "reply_uci": reply.uci(), "reply_san": after.san(reply),
            "text": "Their best answer: " + text, "win_after": round(win_pct(s * ev.cp))}


def win_after_move(fen, uci, ms=300):
    """Your winning chances (0-100) after playing `uci` in `fen`."""
    board = chess.Board(fen)
    s = 1 if board.turn == chess.WHITE else -1
    board.push(chess.Move.from_uci(uci))
    if board.is_checkmate():
        return 100
    return round(win_pct(s * evaluate(board, ms).cp))
