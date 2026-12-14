#!/usr/bin/env python3

from pathlib import Path
import sys


from hyprpaper_randomizer.logger import notify

from hyprpaper_randomizer.monitor import get_monitor_names

from hyprpaper_randomizer.cache import (
        load_history,
        write_history
)

from hyprpaper_randomizer.wallpaper import (
        apply_wallpaper_to_monitor,
)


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
