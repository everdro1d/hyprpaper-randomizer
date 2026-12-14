#!/usr/bin/env python3

import sys

from hyprpaper_randomizer.logger import LOGGER, notify

from hyprpaper_randomizer.wallpaper import VALID_FIT_MODES

from .cache_list import cmd_cache_list

from .run import cmd_run

from hyprpaper_randomizer.cache import (
        set_active_cache_name,
        load_cache_meta,
        cache_db_path,
        run_cache_update,
        clear_history,
)

from hyprpaper_randomizer.db import (
        open_db,
        db_count_matched,
)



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
