import sqlite3
import threading
import os

DB_PATH = os.environ.get("DB_PATH", "/data/chess.db")
_lock = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS games (
  uuid TEXT PRIMARY KEY,
  url TEXT,
  end_time INTEGER,
  time_class TEXT,
  time_control TEXT,
  my_color TEXT,
  my_rating INTEGER,
  opp_name TEXT,
  opp_rating INTEGER,
  result TEXT,
  result_detail TEXT,
  opening TEXT,
  pgn TEXT,
  analyzed INTEGER DEFAULT 0,
  analyzed_at INTEGER
);
CREATE TABLE IF NOT EXISTS moments (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  game_uuid TEXT,
  kind TEXT,
  habit TEXT,
  severity TEXT,
  ply INTEGER,
  move_no INTEGER,
  fen_before TEXT,
  played_uci TEXT,
  played_san TEXT,
  best_uci TEXT,
  best_san TEXT,
  win_before REAL,
  win_after REAL,
  wdrop REAL,
  clock REAL,
  phase TEXT,
  note TEXT
);
CREATE INDEX IF NOT EXISTS ix_m_game ON moments(game_uuid);
CREATE TABLE IF NOT EXISTS attempts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  moment_id INTEGER,
  ts INTEGER,
  uci TEXT,
  solved INTEGER
);
-- Per-game good-play numbers from the same Stockfish pass (win chances are 0-100, from your side).
CREATE TABLE IF NOT EXISTS game_stats (
  game_uuid TEXT PRIMARY KEY,
  my_moves INTEGER,
  accuracy REAL,       -- Lichess-style accuracy, 0-100
  strong_moves INTEGER,
  opening_win REAL,    -- your winning chances after move 12 (NULL if the game ended sooner)
  low_win REAL         -- your lowest winning chances in the game
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


def connect():
    os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
    con = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    return con


_con = None


def con():
    global _con
    with _lock:
        if _con is None:
            _con = connect()
        return _con


def q(sql, args=()):
    with _lock:
        return [dict(r) for r in con().execute(sql, args).fetchall()]


def x(sql, args=()):
    with _lock:
        c = con().execute(sql, args)
        con().commit()
        return c.lastrowid


def many(sql, rows):
    with _lock:
        con().executemany(sql, rows)
        con().commit()


def meta_get(key, default=None):
    r = q("SELECT value FROM meta WHERE key=?", (key,))
    return r[0]["value"] if r else default


def meta_set(key, value):
    x("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))
