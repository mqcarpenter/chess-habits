import os


class Config:
    username = os.environ.get("CHESS_USER", "cherrypoptart")
    # Lichess account to track as well; set LICHESS_USER to an empty string to turn it off.
    lichess_user = os.environ.get("LICHESS_USER", "chanklachucker").strip()
    time_classes = [t.strip() for t in os.environ.get("TIME_CLASSES", "rapid,blitz,daily,bullet").split(",") if t.strip()]
    backfill_days = int(os.environ.get("BACKFILL_DAYS", "90"))
    poll_minutes = int(os.environ.get("POLL_MINUTES", "30"))
    engine_path = os.environ.get("STOCKFISH_PATH", "/usr/games/stockfish")
    engine_ms = int(os.environ.get("ENGINE_MS", "150"))
    engine_threads = int(os.environ.get("ENGINE_THREADS", "2"))
    engine_hash = int(os.environ.get("ENGINE_HASH_MB", "64"))


CFG = Config()
