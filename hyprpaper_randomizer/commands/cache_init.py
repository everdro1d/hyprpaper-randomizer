#!/usr/bin/env python3

from pathlib import Path
import time

from hyprpaper_randomizer.logger import notify

from hyprpaper_randomizer.cache import (
        save_cache_meta,
        set_active_cache_name,
        run_cache_update,
)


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

