#!/usr/bin/env python3

from pathlib import Path
import json
import sys
import time

from hyprpaper_randomizer.logger import LOGGER

from hyprpaper_randomizer.db import (
        open_db,
        db_get_by_path,
        db_upsert,
        db_touch_last_seen,
        db_prune,
)

from hyprpaper_randomizer.image import (
        iter_images,
        file_stat,
        get_image_dimensions,
        is_acceptable,
        compute_luminance,
)

APPDIR = Path.home() / ".cache" / "hyprpaper-randomizer"
ACTIVE_FILE = APPDIR / "active-cache"
CACHEDIR = APPDIR / "caches"
DBDIR = APPDIR / "db"

# MAXHIST is per monitor (i.e. 4 monitors: MAXHIST = 50 * 4)
MAXHIST = 50
HISTFILE = APPDIR / "history"
LOCKFILE = APPDIR / "lock"

THROTTLE = APPDIR / "hyprpaper-randomizer-throttle"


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
# App directory bootstrap (ensure exists)
# ---------------------------------------------------------------------------

def ensure_dirs():
    for d in (APPDIR, CACHEDIR, DBDIR):
        LOGGER.debug("Ensuring directory exists: %s", d)
        d.mkdir(parents=True, exist_ok=True)
    ACTIVE_FILE.touch(exist_ok=True)
    HISTFILE.touch(exist_ok=True)
    LOCKFILE.touch(exist_ok=True)
    LOGGER.debug("Ensured history file exists: %s", HISTFILE)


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
