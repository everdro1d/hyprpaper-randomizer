#!/usr/bin/env python3

import sys

from hyprpaper_randomizer.cache import (
        load_cache_meta,
        list_cache_names,
        run_cache_update,
)


def cmd_cache_update(name: str):
    if load_cache_meta(name) is None:
        print(f"Error: cache '{name}' not found.")
        names = list_cache_names()
        if names:
            print("Available caches:", ", ".join(names))
        sys.exit(1)
    run_cache_update(name)
