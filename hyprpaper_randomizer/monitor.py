#!/usr/bin/env python3

import subprocess
import json

from hyprpaper_randomizer.logger import LOGGER


def get_monitor_data():
    try:
        result = subprocess.run(
            ["hyprctl", "monitors", "-j"],
            capture_output=True,
            text=True,
            check=True,
        )
    except Exception:
        LOGGER.debug("Failed to query monitor data via hyprctl", exc_info=True)
        return []

    try:
        monitors = json.loads(result.stdout)
    except Exception:
        LOGGER.debug("Failed to parse monitor JSON output", exc_info=True)
        return []

    if not isinstance(monitors, list):
        LOGGER.debug("Unexpected monitor payload type: %s", type(monitors).__name__)
        return []

    data = []
    for monitor in monitors:
        if not isinstance(monitor, dict):
            continue
        name = monitor.get("name")
        transform = monitor.get("transform")
        if isinstance(name, str) and name:
            data.append(
                {
                    "name": name,
                    "transform": int(transform) if isinstance(transform, int) else 0,
                }
            )
    LOGGER.debug("Discovered %s monitor(s): %s", len(data), [m["name"] for m in data])
    return data


def get_monitor_names():
    return [monitor["name"] for monitor in get_monitor_data()]
