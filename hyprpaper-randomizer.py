#!/usr/bin/env python3
"""
hyprpaper-randomizer.py  (v4)

Multi-cache wallpaper selector for hyprpaper.

Cache management:
  --cache-list
  --cache-init NAME --wallpaper-dir PATH [--wallpaper-dir PATH2 ...] --max-depth INT [--no-populate]
  --cache-update NAME
  --cache-switch NAME
  --cache-delete NAME|all
  --cache-cycle

Normal usage (requires an active cache):
  (no args)   — pick and apply next wallpaper
  --multi     — apply one randomly selected wallpaper per monitor
  --back      — rewind to previous wallpaper using global history
  --light     — prefer light wallpapers (luminance > midpoint)
  --dark      — prefer dark wallpapers (luminance < midpoint)
  --fit-mode  — change wallpaper fit mode (contain|cover|tile|fill)
  --use-vertical — choose portrait wallpapers for vertically transformed monitors

Storage layout (~/.cache/hyprpaper-randomizer/):
  active-cache        — text file with the active cache name
  history             — single global history file
  caches/<name>.json  — cache metadata (sources, max_depth, created_at)
  db/<name>.sqlite    — SQLite DB for that cache
"""

from pathlib import Path
import sqlite3
import json
import os
import sys
import time
import random
import subprocess
import argparse
import logging

try:
    from PIL import Image, ImageStat
except Exception:
    Image = None
    ImageStat = None

try:
    import argcomplete
    from argcomplete.completers import DirectoriesCompleter
except ImportError:
    argcomplete = None
    DirectoriesCompleter = None

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
APPDIR = Path.home() / ".cache" / "hyprpaper-randomizer"
ACTIVE_FILE = APPDIR / "active-cache"
HISTFILE = APPDIR / "history"
LOCKFILE = APPDIR / "lock"
CACHEDIR = APPDIR / "caches"
DBDIR = APPDIR / "db"

 # MAXHIST is per monitor (i.e. 4 monitors: MAXHIST = 50 * 4)
MAXHIST = 50
THROTTLE = Path("/tmp/hyprpaper-randomizer-throttle")
EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
VALID_FIT_MODES = ("contain", "cover", "tile", "fill")
LOGGER = logging.getLogger("hyprpaper-randomizer")


def setup_logging(verbose: bool):
    level = logging.DEBUG if verbose else logging.WARNING
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)s %(message)s")
    LOGGER.debug("Verbose logging enabled")


# ---------------------------------------------------------------------------
# App directory bootstrap
# ---------------------------------------------------------------------------

def ensure_dirs():
    for d in (APPDIR, CACHEDIR, DBDIR):
        LOGGER.debug("Ensuring directory exists: %s", d)
        d.mkdir(parents=True, exist_ok=True)
    HISTFILE.touch(exist_ok=True)
    LOCKFILE.touch(exist_ok=True)
    LOGGER.debug("Ensured history file exists: %s", HISTFILE)


# ---------------------------------------------------------------------------
# Throttle
# ---------------------------------------------------------------------------

def throttle():
    N = int(time.time())
    if THROTTLE.exists():
        try:
            prev = int(THROTTLE.read_text().strip() or "0")
            LOGGER.debug("Throttle last timestamp: %s", prev)
        except Exception:
            LOGGER.debug("Failed reading throttle file: %s", THROTTLE, exc_info=True)
            prev = 0
        if prev > N or (N - prev) < 1:
            if prev > N:
                LOGGER.warning("Throttle file timestamp is in the future (prev=%s, now=%s). Resetting.", prev, N,)
                prev = 0

            if (N - prev) < 1:
                LOGGER.debug("Throttling execution: now=%s prev=%s", N, prev)
                sys.exit(0)
    THROTTLE.write_text(str(N))
    LOGGER.debug("Updated throttle timestamp at %s", THROTTLE)


# ---------------------------------------------------------------------------
# Active-cache helpers
# ---------------------------------------------------------------------------

def get_active_cache_name():
    if not ACTIVE_FILE.exists():
        LOGGER.debug("Active cache file missing: %s", ACTIVE_FILE)
        return None
    name = ACTIVE_FILE.read_text().strip()
    LOGGER.debug("Active cache name read: %s", name if name else "(empty)")
    return name if name else None


def set_active_cache_name(name):
    ACTIVE_FILE.write_text(name + "\n")
    LOGGER.debug("Set active cache to '%s'", name)


def clear_active_cache():
    if ACTIVE_FILE.exists():
        ACTIVE_FILE.unlink()
        LOGGER.debug("Cleared active cache file")


# ---------------------------------------------------------------------------
# Cache metadata helpers
# ---------------------------------------------------------------------------

def cache_meta_path(name):
    return CACHEDIR / f"{name}.json"


def cache_db_path(name):
    return DBDIR / f"{name}.sqlite"


def list_cache_names():
    return sorted(p.stem for p in CACHEDIR.glob("*.json"))


def load_cache_meta(name):
    p = cache_meta_path(name)
    if not p.exists():
        LOGGER.debug("Cache metadata not found for '%s' at %s", name, p)
        return None
    LOGGER.debug("Loading cache metadata for '%s' from %s", name, p)
    with open(p) as f:
        return json.load(f)


def save_cache_meta(meta):
    p = cache_meta_path(meta["name"])
    with open(p, "w") as f:
        json.dump(meta, f, indent=2)
    LOGGER.debug("Saved cache metadata for '%s' to %s", meta["name"], p)


# ---------------------------------------------------------------------------
# History helpers
# ---------------------------------------------------------------------------

def load_history():
    if not HISTFILE.exists():
        return []
    return [ln for ln in HISTFILE.read_text().splitlines() if ln.strip()]


def write_history(lines):
    HISTFILE.write_text("\n".join(lines) + ("\n" if lines else ""))


def clear_history():
    HISTFILE.write_text("")


def append_history(path: Path, monitor: str, fit: str, num_monitors: int = 1):
    history = load_history()
    history.append(f"{monitor} : {fit} : {str(path)}")
    history = history[-(MAXHIST * num_monitors):]
    write_history(history)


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

_LUMINANCE_MIDPOINT = 127.5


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


# ---------------------------------------------------------------------------
# Lock file helpers
# ---------------------------------------------------------------------------

def get_lockfile_state():
    if not LOCKFILE.exists():
        LOGGER.error("Failed to get lockfile state - lockfile does not exist")
        return
    text = LOCKFILE.read_text()
    state = False
    if text == "True":
        state = True
    elif text != "False":
        LOGGER.warning("Lockfile state is not 'True' or 'False', assuming false. lockfile_state='%s'", text)
    return state


def write_lockfile_state(state: bool):
    LOCKFILE.write_text(f"{str(state)}")


# ---------------------------------------------------------------------------
# Image helpers
# ---------------------------------------------------------------------------

def file_stat(path: Path):
    try:
        st = path.stat()
        return int(st.st_mtime), int(st.st_size)
    except Exception:
        LOGGER.debug("Failed to stat file: %s", path, exc_info=True)
        return 0, 0


def get_image_dimensions(path: Path):
    if Image is not None:
        try:
            with Image.open(path) as im:
                return im.width, im.height
        except Exception:
            LOGGER.debug("PIL failed reading dimensions for %s", path, exc_info=True)
            pass
    try:
        out = subprocess.check_output(
            ["identify", "-ping", "-format", "%w %h", str(path)],
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
        parts = out.decode("utf-8", "ignore").strip().split()
        if len(parts) >= 2:
            return int(parts[0]), int(parts[1])
    except Exception:
        LOGGER.debug("identify failed reading dimensions for %s", path, exc_info=True)
        pass
    LOGGER.debug("Could not determine image dimensions: %s", path)
    return None


def is_acceptable(w, h):
    """Return True if the image is non-square (landscape or portrait).

    Square images (w == h) are intentionally excluded.
    """
    if not w or not h:
        return False
    return int(w) != int(h)


def compute_luminance(path: Path):
    """Return the luminance of an image as a float in [0, 255], or None on failure.

    Pixels with alpha=0 are excluded.  The mean luminance is returned unless
    it falls within 5% of the midpoint (127.5), in which case the median is
    used instead to better distinguish light from dark images.
    """
    if Image is None or ImageStat is None:
        LOGGER.debug("PIL unavailable; luminance disabled for %s", path)
        return None
    try:
        with Image.open(path) as im:
            im = im.convert("RGBA")
            # Downsample for faster luminance estimation on very large images.
            im.thumbnail((256, 256))
            alpha = im.getchannel("A")
            if alpha.getbbox() is None:
                return None
            lum = im.convert("L")
            mean_lum = ImageStat.Stat(lum, mask=alpha).mean[0]
        if abs(mean_lum - _LUMINANCE_MIDPOINT) <= _LUMINANCE_MIDPOINT * 0.05:
            hist = lum.histogram(mask=alpha)
            total = sum(hist)
            if total == 0:
                return None
            halfway = (total - 1) // 2
            running = 0
            for value, count in enumerate(hist):
                running += count
                if running > halfway:
                    return float(value)
        return float(mean_lum)
    except Exception:
        LOGGER.debug("Failed computing luminance for %s", path, exc_info=True)
        return None


# ---------------------------------------------------------------------------
# Multi-directory scanning
# ---------------------------------------------------------------------------

def iter_images(sources, maxdepth: int, followlinks: bool = True):
    """Yield image paths from all source directories up to maxdepth."""
    for base in sources:
        base = Path(base)
        if not base.exists():
            LOGGER.debug("Skipping missing source directory: %s", base)
            continue
        LOGGER.debug("Scanning source directory: %s (maxdepth=%s)", base, maxdepth)
        for root, dirs, files in os.walk(str(base), followlinks=followlinks):
            try:
                rel = Path(root).relative_to(base)
                # rel.parts is empty when root == base (depth 0).
                depth = len(rel.parts) if rel.parts else 0
            except Exception:
                LOGGER.debug("Failed depth calculation for root=%s base=%s", root, base, exc_info=True)
                depth = maxdepth
            if depth >= maxdepth:
                dirs[:] = []
            for f in files:
                p = Path(root) / f
                if p.suffix.lower() in EXTS:
                    yield p


# ---------------------------------------------------------------------------
# Cache update (with prune)
# ---------------------------------------------------------------------------

def run_cache_update(name: str):
    meta = load_cache_meta(name)
    if meta is None:
        print(f"Error: cache '{name}' not found.")
        sys.exit(1)

    sources = [Path(s) for s in meta["sources"]]
    max_depth = meta.get("max_depth", 2)
    db_path = cache_db_path(name)
    conn = open_db(db_path)

    scan_started_at = int(time.time())
    scanned = updated = unchanged = pruned = matched = nonmatch = 0
    LOGGER.debug("Running cache update for '%s' using sources=%s max_depth=%s", name, sources, max_depth)

    image_paths = list(iter_images(sources, max_depth))
    total_images = len(image_paths)
    LOGGER.debug("Cache '%s' scan discovered %s image(s)", name, total_images)

    if total_images == 0:
        print("[Processing image 0 / 0]")

    for idx, p in enumerate(image_paths, start=1):
        print(f"\r[Processing image {idx} / {total_images}]", end="", flush=True)
        sp = str(p)
        scanned += 1
        mtime, size = file_stat(p)
        row = db_get_by_path(conn, sp)

        if row is None or row["mtime"] != mtime or row["size"] != size:
            dims = get_image_dimensions(p)
            w, h = (dims if dims else (0, 0))
            m = 1 if is_acceptable(w, h) else 0
            is_horizontal = 1 if int(w) > int(h) else 0
            lum = compute_luminance(p) if m else None
            if not m:
                LOGGER.debug("Image rejected by match criteria: %s (w=%s h=%s)", p, w, h)
            db_upsert(conn, sp, m, is_horizontal, w, h, mtime, size, scan_started_at, lum)
            updated += 1
            if m:
                matched += 1
            else:
                nonmatch += 1
        else:
            db_touch_last_seen(conn, sp, scan_started_at)
            unchanged += 1
            if row["match"]:
                matched += 1
            else:
                nonmatch += 1

    if total_images > 0:
        print()

    pruned = db_prune(conn, scan_started_at)
    conn.commit()
    conn.close()
    LOGGER.debug(
        "Cache '%s' update stats scanned=%s updated=%s unchanged=%s pruned=%s matched=%s nonmatch=%s",
        name, scanned, updated, unchanged, pruned, matched, nonmatch
    )

    print(f"Cache '{name}' update complete:")
    print(f"  scanned:   {scanned}")
    print(f"  updated:   {updated}")
    print(f"  unchanged: {unchanged}")
    print(f"  pruned:    {pruned}")
    print(f"  matched:   {matched}")
    print(f"  nonmatch:  {nonmatch}")


# ---------------------------------------------------------------------------
# Choose next wallpaper from a named cache
# ---------------------------------------------------------------------------

def choose_wallpaper(name: str, light: bool = False, dark: bool = False, is_horizontal: bool = True):
    db_path = cache_db_path(name)
    conn = open_db(db_path)
    history_paths = []
    for ln in load_history():
        parts = ln.split(" : ", 2)
        if len(parts) < 3:
            continue
        history_paths.append(parts[2]) # gets the path
    history_set = set(history_paths)

    def _query(ignore_history: bool):
        if light:
            sql = "SELECT path FROM images WHERE match=1 AND isHorizontal=? AND luminance > ?"
            params = (1 if is_horizontal else 0, _LUMINANCE_MIDPOINT)
        elif dark:
            sql = "SELECT path FROM images WHERE match=1 AND isHorizontal=? AND luminance < ?"
            params = (1 if is_horizontal else 0, _LUMINANCE_MIDPOINT)
        else:
            sql = "SELECT path FROM images WHERE match=1 AND isHorizontal=?"
            params = (1 if is_horizontal else 0,)
        rows = conn.execute(sql, params).fetchall()
        LOGGER.debug(
            "Wallpaper query cache='%s' ignore_history=%s light=%s dark=%s is_horizontal=%s rows=%s",
            name, ignore_history, light, dark, is_horizontal, len(rows)
        )
        if ignore_history:
            return [row[0] for row in rows]
        return [row[0] for row in rows if row[0] not in history_set]

    # Prefer match=1 candidates not in history.
    candidates = _query(ignore_history=False)

    if not candidates:
        # Fallback: any match=1 candidate (ignore history).
        LOGGER.debug("No non-history candidates for cache '%s'; retrying with history allowed", name)
        candidates = _query(ignore_history=True)

    conn.close()

    if not candidates:
        LOGGER.debug(
            "No candidates found for cache='%s' light=%s dark=%s is_horizontal=%s",
            name, light, dark, is_horizontal
        )
        return None
    LOGGER.debug("Selected from %s candidate(s) for cache '%s'", len(candidates), name)
    return Path(random.choice(candidates))


# ---------------------------------------------------------------------------
# Apply wallpaper
# ---------------------------------------------------------------------------

def notify(summary: str, body: str = ""):
    """Fire a desktop notification, ignoring errors (e.g. no display / no notify-send)."""
    try:
        cmd = ["notify-send", "hyprpaper-randomizer", summary]
        if body:
            cmd.append(body)
        result = subprocess.run(cmd, stderr=subprocess.DEVNULL)
        if result.returncode != 0:
            LOGGER.debug("notify-send exited non-zero (%s) for summary='%s'", result.returncode, summary)
    except Exception:
        LOGGER.debug("Failed to send desktop notification", exc_info=True)


def apply_wallpaper(p: Path, fit_mode: str = VALID_FIT_MODES[0]):
    apply_wallpaper_to_monitor(p,"",fit_mode)


def apply_wallpaper_to_monitor(p: Path, monitor: str, fit_mode: str = VALID_FIT_MODES[0]):
    cmd = ["hyprctl", "hyprpaper", "wallpaper", f"{monitor},{str(p)},{fit_mode}"]
    result = subprocess.run(cmd)
    if result.returncode != 0:
        LOGGER.warning("hyprctl wallpaper command failed (code=%s): %s", result.returncode, cmd)
    else:
        LOGGER.debug("Applied wallpaper command: %s", cmd)


def get_monitor_data():
    try:
        result = subprocess.run(
            ["hyprctl", "monitors", "-j"],
            capture_output=True,
            text=True,
            check=True,
        )
    except Exception:
        LOGGER.debug("Failed to query monitor data via hyprctl", exc_info=True)
        return []

    try:
        monitors = json.loads(result.stdout)
    except Exception:
        LOGGER.debug("Failed to parse monitor JSON output", exc_info=True)
        return []

    if not isinstance(monitors, list):
        LOGGER.debug("Unexpected monitor payload type: %s", type(monitors).__name__)
        return []

    data = []
    for monitor in monitors:
        if not isinstance(monitor, dict):
            continue
        name = monitor.get("name")
        transform = monitor.get("transform")
        if isinstance(name, str) and name:
            data.append(
                {
                    "name": name,
                    "transform": int(transform) if isinstance(transform, int) else 0,
                }
            )
    LOGGER.debug("Discovered %s monitor(s): %s", len(data), [m["name"] for m in data])
    return data


def get_monitor_names():
    return [monitor["name"] for monitor in get_monitor_data()]


# ---------------------------------------------------------------------------
# --cache-list
# ---------------------------------------------------------------------------

def cmd_cache_list():
    names = list_cache_names()
    active = get_active_cache_name()
    if not names:
        print("No caches found. Use --cache-init to create one.")
        return
    for name in names:
        marker = "*" if name == active else " "
        meta = load_cache_meta(name)
        sources = meta.get("sources", []) if meta else []
        max_depth = meta.get("max_depth", "?") if meta else "?"
        db_path = cache_db_path(name)
        if db_path.exists():
            try:
                conn = open_db(db_path)
                total = db_count_rows(conn)
                matched = db_count_matched(conn)
                conn.close()
                db_info = f"  db: {matched}/{total} matched"
            except Exception:
                LOGGER.debug("Failed reading DB stats for cache '%s'", name, exc_info=True)
                db_info = "  db: (error)"
        else:
            db_info = "  db: (empty)"
        print(f"[{marker}] {name}  (max_depth={max_depth}){db_info}")
        for s in sources:
            print(f"      source: {s}")


# ---------------------------------------------------------------------------
# --cache-init
# ---------------------------------------------------------------------------

def cmd_cache_init(name: str, sources: list, max_depth: int, populate: bool):
    meta = {
        "name": name,
        "sources": [str(Path(s).expanduser().resolve()) for s in sources],
        "max_depth": max_depth,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    save_cache_meta(meta)
    set_active_cache_name(name)
    print(f"Cache '{name}' initialized.")
    print(f"  sources:   {meta['sources']}")
    print(f"  max_depth: {max_depth}")
    print(f"  active:    yes")

    if populate:
        run_cache_update(name)
        notify(f"Cache '{name}' initialized and populated.")
    else:
        notify(f"Cache '{name}' initialized (no populate).")


# ---------------------------------------------------------------------------
# --cache-update
# ---------------------------------------------------------------------------

def cmd_cache_update(name: str):
    if load_cache_meta(name) is None:
        print(f"Error: cache '{name}' not found.")
        names = list_cache_names()
        if names:
            print("Available caches:", ", ".join(names))
        sys.exit(1)
    run_cache_update(name)


# ---------------------------------------------------------------------------
# --cache-switch
# ---------------------------------------------------------------------------

def cmd_cache_switch(name: str, light: bool = False, dark: bool = False, fit_mode: str = VALID_FIT_MODES[0],
                     multi: bool = False, use_vertical: bool = False):
    if load_cache_meta(name) is None:
        print(f"Error: cache '{name}' does not exist.")
        print()
        cmd_cache_list()
        print()
        print(f"To create it:  hyprpaper-randomizer --cache-init {name} --wallpaper-dir PATH --max-depth 2")
        notify(f"Cache '{name}' not found. Use --cache-init.")
        sys.exit(1)

    set_active_cache_name(name)
    # Clear global history on cache switch so the new cache starts fresh.
    clear_history()

    # Ensure DB is populated.
    db_path = cache_db_path(name)
    need_update = True
    if db_path.exists():
        try:
            conn = open_db(db_path)
            if db_count_matched(conn) > 0:
                need_update = False
            conn.close()
        except Exception:
            LOGGER.debug("Failed probing cache DB '%s'; forcing update", db_path, exc_info=True)

    if need_update:
        print(f"Cache '{name}' is empty — running update...")
        run_cache_update(name)

    cmd_run(light, dark, fit_mode=fit_mode, multi=multi, use_vertical=use_vertical)
    print(f"Switched to cache '{name}'.")
    notify(f"Switched to cache '{name}'.")


# ---------------------------------------------------------------------------
# --cache-delete
# ---------------------------------------------------------------------------

def cmd_cache_delete(target: str):
    active = get_active_cache_name()

    if target == "all":
        names = list_cache_names()
        for name in names:
            _delete_one_cache(name)
        clear_history()
        clear_active_cache()
        print("Deleted all caches, history, and active-cache.")
        notify("All caches deleted.")
        return

    _delete_one_cache(target)
    if active == target:
        clear_active_cache()
        print(f"Active cache '{target}' deleted; active-cache cleared.")
    else:
        print(f"Cache '{target}' deleted.")
    notify(f"Cache '{target}' deleted.")


def _delete_one_cache(name: str):
    meta_p = cache_meta_path(name)
    db_p = cache_db_path(name)
    if meta_p.exists():
        meta_p.unlink()
    if db_p.exists():
        db_p.unlink()


# ---------------------------------------------------------------------------
# --cache-cycle
# ---------------------------------------------------------------------------

def cmd_cache_cycle(light: bool = False, dark: bool = False, fit_mode: str = VALID_FIT_MODES[0],
                    multi: bool = False, use_vertical: bool = False):
    names = list_cache_names()
    n = len(names)
    active = get_active_cache_name()

    if n <= 1: # ensure exists
        print("Unable to cycle the cache: One or less caches found. Use --cache-init to create one.")
        return

    active_idx = 0
    if active is None: # normal use shouldnt happen, but can if cleared
        print("No active cache defined, starting from idx = 0.")
    else:
        active_idx = names.index(active)

    new_idx = active_idx + 1
    if new_idx >= n: # wrap to begin
        new_idx = 0

    new_name = names[new_idx]
    cmd_cache_switch(new_name, light=light, dark=dark, fit_mode=fit_mode, multi=multi, use_vertical=use_vertical)

# ---------------------------------------------------------------------------
# Normal run
# ---------------------------------------------------------------------------

def cmd_run(light: bool = False, dark: bool = False, fit_mode: str = VALID_FIT_MODES[0], multi: bool = False,
            use_vertical: bool = False):
    name = get_active_cache_name()
    if name is None:
        msg = "No active cache. Use --cache-init NAME --wallpaper-dir PATH --max-depth INT"
        print(msg)
        notify(msg)
        sys.exit(1)

    if load_cache_meta(name) is None:
        msg = f"Active cache '{name}' metadata missing. Re-initialize with --cache-init."
        print(msg)
        notify(msg)
        sys.exit(1)

    # If --multi is used, hyprpaper no longer allows empty mon fallback
    # so we must explicitly set the wallpaper to the monitor. Rather than
    # track whether --multi was used, just set with monitor every time.
    monitors = get_monitor_data()
    if not monitors:
        msg = "Unable to discover monitors (hyprctl monitors -j)."
        print(msg)
        notify(msg)
        sys.exit(1)

    num_monitors = len(monitors)

    # check if the curent wallpapers are locked
    if get_lockfile_state():
        print("Wallpapers are locked, skipping change...")
        return

    applied = []
    for monitor_data in monitors:
        monitor = monitor_data["name"]
        transform = monitor_data.get("transform", 0)
        use_horizontal = True
        if use_vertical:
            use_horizontal = transform in (0, 2, 4, 6)
        LOGGER.debug(
            "Selecting wallpaper for monitor='%s' transform=%s use_horizontal=%s multi=%s",
            monitor, transform, use_horizontal, multi
        )
        if multi:
            choice = choose_wallpaper(name, light=light, dark=dark, is_horizontal=use_horizontal)
            if choice is None:
                orientation = "horizontal" if use_horizontal else "vertical"
                msg = f"No acceptable {orientation} wallpapers in cache '{name}'. Try --cache-update {name}."
                print(msg)
                notify(msg)
                sys.exit(1)
            # try again if img already chosen, but not more than once to avoid
            # hanging in a loop when matches < len(monitors).
            if any(choice in entry for entry in applied):
                choice = choose_wallpaper(name, light=light, dark=dark, is_horizontal=use_horizontal)

            apply_wallpaper_to_monitor(choice, monitor, fit_mode=fit_mode)
            append_history(choice, monitor, fit_mode, num_monitors)
            applied.append((monitor, choice))
        else:
            choice = choose_wallpaper(name, light=light, dark=dark, is_horizontal=use_horizontal)
            if choice is None:
                orientation = "horizontal" if use_horizontal else "vertical"
                msg = f"No acceptable {orientation} wallpapers in cache '{name}'. Try --cache-update {name}."
                print(msg)
                notify(msg)
                sys.exit(1)
            apply_wallpaper_to_monitor(choice, monitor, fit_mode=fit_mode)
            append_history(choice, monitor, fit_mode, num_monitors)
            applied.append((monitor, choice))

    for monitor, choice in applied:
        print(f"Applied wallpaper on {monitor}: {choice}")

# ---------------------------------------------------------------------------
# --back
# ---------------------------------------------------------------------------

def cmd_back():
    history = load_history()
    monitors = get_monitor_names()
    if not monitors:
        msg = "Unable to discover monitors (hyprctl monitors -j)."
        print(msg)
        notify(msg)
        sys.exit(1)

    num_monitors = len(monitors)
    if len(history) < num_monitors or len(history) < 2:
        print("No previous wallpaper in history.")
        notify("No previous wallpaper in history.")
        sys.exit(1)

    prev_history = history[:-num_monitors] # negative slices are 1-indexed

    targets = {}
    for ln in reversed(prev_history):
        if " : " not in ln: # mon : fit : /path/
            continue
        parts = ln.split(" : ", 2)
        if len(parts) < 3:
            continue
        monitor_name, fit, path = parts

        if monitor_name in monitors and monitor_name not in targets:
            targets[monitor_name] = {
                "path": path,
                "fit": fit
            }

        if len(targets) == len(monitors):
            break

    for monitor, data in targets.items():
        prev_path = data["path"]
        fit = data["fit"]
        apply_wallpaper_to_monitor(Path(prev_path), monitor, fit)
        print(f"Reverted {monitor} to {fit} previous wallpaper: {prev_path}")

    write_history(prev_history)


# ---------------------------------------------------------------------------
# --lock
# ---------------------------------------------------------------------------

def cmd_lock():
    lock_state = get_lockfile_state()
    new_state = not lock_state
    write_lockfile_state(new_state)
    msg = f"Lock state set to: {str(new_state)}"
    print(msg)
    notify(msg)


# ---------------------------------------------------------------------------
# Tab-completion helpers
# ---------------------------------------------------------------------------

def _complete_cache_names(**kwargs):
    """Return existing cache names for argcomplete; --cache-delete also accepts 'all'."""
    # Expose "all" only when completing --cache-delete (passed via action.option_strings).
    action = kwargs.get("action")
    if action is not None and "--cache-delete" in getattr(action, "option_strings", []):
        return list_cache_names() + ["all"]
    return list_cache_names()


def resolve_fit_mode(raw_fit_mode):
    if raw_fit_mode is None:
        return "contain"

    fit_mode = raw_fit_mode.lower()
    if fit_mode not in VALID_FIT_MODES:
        print("Error: invalid --fit-mode. Valid values: contain, cover, tile, fill.")
        sys.exit(2)
    return fit_mode


# ---------------------------------------------------------------------------
# Argument parsing
# ---------------------------------------------------------------------------

def parse_args():
    parser = argparse.ArgumentParser(
        description="hyprpaper-randomizer v4 — multi-cache wallpaper selector",
    )

    # Cache management
    parser.add_argument("--cache-list", action="store_true",
                        help="list all caches")
    parser.add_argument("--cache-init", metavar="NAME",
                        help="initialize a new cache (sets it as active)")
    wallpaper_dir_arg = parser.add_argument(
        "--wallpaper-dir", metavar="PATH", action="append", dest="wallpaper_dirs",
        help="wallpaper source directory (repeatable, used with --cache-init)")

    if DirectoriesCompleter is not None:
        wallpaper_dir_arg.completer = DirectoriesCompleter()

    parser.add_argument("--max-depth", type=int, default=2,
                        help="maximum directory depth to scan (used with --cache-init, default: 2)")
    parser.add_argument("--no-populate", action="store_true",
                        help="skip initial population when using --cache-init")
    cache_update_arg = parser.add_argument("--cache-update", metavar="NAME",
                        help="update and prune a cache DB")
    cache_update_arg.completer = _complete_cache_names
    cache_switch_arg = parser.add_argument("--cache-switch", metavar="NAME",
                        help="switch to a cache, clear history, and apply a wallpaper immediately")
    cache_switch_arg.completer = _complete_cache_names
    cache_delete_arg = parser.add_argument("--cache-delete", metavar="NAME",
                        help="delete a cache (or 'all')")
    cache_delete_arg.completer = _complete_cache_names
    parser.add_argument("--cache-cycle", action="store_true",
                        help="cycle (switch) through existing caches")

    # Normal usage
    parser.add_argument("--back", action="store_true",
                        help="rewind to previous wallpaper using global history")

    lum_group = parser.add_mutually_exclusive_group()
    lum_group.add_argument("--light", action="store_true",
                           help="select only light wallpapers (luminance > midpoint)")
    lum_group.add_argument("--dark", action="store_true",
                           help="select only dark wallpapers (luminance < midpoint)")
    parser.add_argument("--multi", action="store_true",
                        help="apply one randomly selected wallpaper per monitor")
    parser.add_argument("--fit-mode", metavar="MODE",
                        help="change wallpaper fit mode (contain|cover|tile|fill)")
    parser.add_argument("--use-vertical", action="store_true",
                        help="when monitor transform is vertical (1/3/5/7), select portrait images instead")
    parser.add_argument("--verbose", action="store_true",
                        help="enable verbose debug logging to help diagnose failures")
    parser.add_argument("--lock", action="store_true",
                        help="switch lock state of the currently applied wallpapers")

    if argcomplete is not None:
        argcomplete.autocomplete(parser)

    return parser.parse_args()


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main():
    setup_logging("--verbose" in sys.argv[1:])
    LOGGER.debug("Startup arguments: %s", sys.argv[1:])

    throttle()
    ensure_dirs()

    args = parse_args()
    LOGGER.debug(
        "Parsed args: cache_list=%s cache_init=%s cache_update=%s cache_switch=%s cache_delete=%s "
        "cache_cycle=%s back=%s light=%s dark=%s multi=%s fit_mode=%s use_vertical=%s verbose=%s lock=%s",
        args.cache_list, args.cache_init, args.cache_update, args.cache_switch, args.cache_delete,
        args.cache_cycle, args.back, args.light, args.dark, args.multi, args.fit_mode, args.use_vertical, args.verbose,
        args.lock
    )

    if args.cache_list:
        LOGGER.debug("Executing command path: --cache-list")
        cmd_cache_list()
        return

    if args.cache_init:
        LOGGER.debug("Executing command path: --cache-init name=%s", args.cache_init)
        if not args.wallpaper_dirs:
            print("Error: --cache-init requires at least one --wallpaper-dir PATH")
            sys.exit(2)
        cmd_cache_init(
            name=args.cache_init,
            sources=args.wallpaper_dirs,
            max_depth=args.max_depth,
            populate=not args.no_populate,
        )
        return

    if args.cache_update:
        LOGGER.debug("Executing command path: --cache-update name=%s", args.cache_update)
        cmd_cache_update(args.cache_update)
        return

    if args.cache_switch:
        fit_mode = resolve_fit_mode(args.fit_mode)
        LOGGER.debug(
            "Executing command path: --cache-switch name=%s fit_mode=%s multi=%s use_vertical=%s",
            args.cache_switch, fit_mode, args.multi, args.use_vertical
        )
        cmd_cache_switch(args.cache_switch, light=args.light, dark=args.dark, fit_mode=fit_mode, multi=args.multi,
                         use_vertical=args.use_vertical)
        return

    if args.cache_delete:
        LOGGER.debug("Executing command path: --cache-delete target=%s", args.cache_delete)
        cmd_cache_delete(args.cache_delete)
        return

    if args.back:
        LOGGER.debug("Executing command path: --back")
        cmd_back()
        return

    if args.cache_cycle:
        fit_mode = resolve_fit_mode(args.fit_mode)
        LOGGER.debug(
            "Executing command path: --cache-cycle fit_mode=%s multi=%s use_vertical=%s",
            fit_mode, args.multi, args.use_vertical
        )
        cmd_cache_cycle(light=args.light, dark=args.dark, fit_mode=fit_mode, multi=args.multi,
                        use_vertical=args.use_vertical)
        return

    fit_mode = resolve_fit_mode(args.fit_mode)
    LOGGER.debug(
        "Executing command path: default run fit_mode=%s multi=%s use_vertical=%s",
        fit_mode, args.multi, args.use_vertical
    )

    if args.lock:
        LOGGER.debug("Executing command path: --lock")
        cmd_lock()
        return

    cmd_run(light=args.light, dark=args.dark, fit_mode=fit_mode, multi=args.multi, use_vertical=args.use_vertical)


if __name__ == "__main__":
    main()
