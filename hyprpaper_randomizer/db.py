#!/usr/bin/env python3

from pathlib import Path
import sqlite3

from hyprpaper_randomizer.logger import LOGGER


# ---------------------------------------------------------------------------
# SQLite DB layer (v4 schema)
# ---------------------------------------------------------------------------

_V4_CREATE = """
CREATE TABLE IF NOT EXISTS images (
    path      TEXT PRIMARY KEY,
    match     INTEGER,
    isHorizontal INTEGER,
    width     INTEGER,
    height    INTEGER,
    mtime     INTEGER,
    size      INTEGER,
    last_seen INTEGER,
    luminance REAL
)
"""
_V4_IDX_MATCH = "CREATE INDEX IF NOT EXISTS idx_match ON images(match)"
_V4_IDX_LAST  = "CREATE INDEX IF NOT EXISTS idx_last_seen ON images(last_seen)"
_V4_IDX_ORIENTATION = "CREATE INDEX IF NOT EXISTS idx_orientation ON images(isHorizontal)"


def _is_legacy_db(conn):
    """Return True if this DB uses the old 'cache' table schema."""
    cur = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='cache'")
    return cur.fetchone() is not None


def _has_column(conn, column: str):
    """Return True if the images table already has the given column."""
    cur = conn.execute("PRAGMA table_info(images)")
    return any(row[1] == column for row in cur.fetchall())


def open_db(db_path: Path):
    """Open (or create) a v4 cache DB at db_path.  Migrates legacy/v2/v3 DBs."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    LOGGER.debug("Opening DB: %s", db_path)
    conn = sqlite3.connect(str(db_path), timeout=5)
    conn.row_factory = sqlite3.Row
    if _is_legacy_db(conn):
        # Legacy schema detected — drop and recreate.
        LOGGER.debug("Legacy DB schema detected for %s; recreating tables", db_path)
        conn.execute("DROP TABLE IF EXISTS cache")
        conn.execute("DROP TABLE IF EXISTS images")
        conn.commit()
    conn.execute(_V4_CREATE)
    conn.execute(_V4_IDX_MATCH)
    conn.execute(_V4_IDX_LAST)
    conn.commit()
    # Migrate v2 → v3: add luminance column if missing.
    if not _has_column(conn, "luminance"):
        LOGGER.debug("Applying DB migration: add luminance column")
        conn.execute("ALTER TABLE images ADD COLUMN luminance REAL")
        conn.commit()
    # Migrate v3 → v4: add image orientation column if missing.
    if not _has_column(conn, "isHorizontal"):
        LOGGER.debug("Applying DB migration: add isHorizontal column")
        conn.execute("ALTER TABLE images ADD COLUMN isHorizontal INTEGER")
        conn.execute(
            "UPDATE images SET isHorizontal = CASE WHEN width > height THEN 1 ELSE 0 END "
            "WHERE isHorizontal IS NULL"
        )
        conn.commit()

    # applies to index not column, needs to be below col check
    conn.execute(_V4_IDX_ORIENTATION)
    return conn


def db_get_by_path(conn, path: str):
    cur = conn.execute("SELECT * FROM images WHERE path = ?", (path,))
    return cur.fetchone()


def db_upsert(conn, path: str, match: int, is_horizontal: int, width: int, height: int,
              mtime: int, size: int, last_seen: int, luminance):
    conn.execute(
        """INSERT INTO images(path, match, isHorizontal, width, height, mtime, size, last_seen, luminance)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(path) DO UPDATE SET
               match=excluded.match,
               isHorizontal=excluded.isHorizontal,
               width=excluded.width,
               height=excluded.height,
               mtime=excluded.mtime,
               size=excluded.size,
               last_seen=excluded.last_seen,
               luminance=excluded.luminance""",
        (path, match, is_horizontal, width, height, mtime, size, last_seen, luminance),
    )


def db_touch_last_seen(conn, path: str, ts: int):
    conn.execute("UPDATE images SET last_seen=? WHERE path=?", (ts, path))


def db_prune(conn, scan_started_at: int):
    cur = conn.execute("DELETE FROM images WHERE last_seen < ?", (scan_started_at,))
    return cur.rowcount


def db_count_rows(conn):
    return conn.execute("SELECT COUNT(*) FROM images").fetchone()[0]


def db_count_matched(conn):
    return conn.execute("SELECT COUNT(*) FROM images WHERE match=1").fetchone()[0]


