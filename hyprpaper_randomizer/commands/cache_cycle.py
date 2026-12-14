#!/usr/bin/env python3

from .cache_switch import cmd_cache_switch

from hyprpaper_randomizer.wallpaper import VALID_FIT_MODES

from hyprpaper_randomizer.cache import (
    list_cache_names,
    get_active_cache_name,
)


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
