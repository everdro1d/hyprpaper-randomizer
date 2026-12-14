#!/usr/bin/env python3

from pathlib import Path
import random
import subprocess

from hyprpaper_randomizer.logger import LOGGER

from hyprpaper_randomizer.cache import cache_db_path, load_history

from hyprpaper_randomizer.db import open_db

from hyprpaper_randomizer.image import LUMINANCE_MIDPOINT


VALID_FIT_MODES = ("contain", "cover", "tile", "fill")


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
            params = (1 if is_horizontal else 0, LUMINANCE_MIDPOINT)
        elif dark:
            sql = "SELECT path FROM images WHERE match=1 AND isHorizontal=? AND luminance < ?"
            params = (1 if is_horizontal else 0, LUMINANCE_MIDPOINT)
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


def apply_wallpaper(p: Path, fit_mode: str = VALID_FIT_MODES[0]):
    apply_wallpaper_to_monitor(p,"",fit_mode)


def apply_wallpaper_to_monitor(p: Path, monitor: str, fit_mode: str = VALID_FIT_MODES[0]):
    cmd = ["hyprctl", "hyprpaper", "wallpaper", f"{monitor},{str(p)},{fit_mode}"]
    result = subprocess.run(cmd)
    if result.returncode != 0:
        LOGGER.warning("hyprctl wallpaper command failed (code=%s): %s", result.returncode, cmd)
    else:
        LOGGER.debug("Applied wallpaper command: %s", cmd)
