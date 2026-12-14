#!/usr/bin/env python3

from hyprpaper_randomizer.logger import LOGGER

from hyprpaper_randomizer.cache import (
    list_cache_names,
    get_active_cache_name,
    load_cache_meta,
    cache_db_path,
)

from hyprpaper_randomizer.db import open_db, db_count_rows, db_count_matched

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
