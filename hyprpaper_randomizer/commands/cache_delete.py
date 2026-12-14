#!/usr/bin/env python3

from hyprpaper_randomizer.logger import notify

from hyprpaper_randomizer.cache import (
    list_cache_names,
    get_active_cache_name,
    cache_db_path,
    cache_meta_path,
    clear_active_cache,
    clear_history,
)


def _delete_one_cache(name: str):
    meta_p = cache_meta_path(name)
    db_p = cache_db_path(name)
    if meta_p.exists():
        meta_p.unlink()
    if db_p.exists():
        db_p.unlink()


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
