#!/usr/bin/env python3

import sys

from hyprpaper_randomizer.logger import LOGGER, notify

from hyprpaper_randomizer.wallpaper import VALID_FIT_MODES

from hyprpaper_randomizer.monitor import get_monitor_data

from hyprpaper_randomizer.cache import (
        load_cache_meta,
        get_active_cache_name,
        get_lockfile_state,
        append_history,
)

from hyprpaper_randomizer.wallpaper import (
        choose_wallpaper,
        apply_wallpaper_to_monitor,
)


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
