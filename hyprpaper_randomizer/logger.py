#!/usr/bin/env python3

import logging
import subprocess


LOGGER = logging.getLogger("hyprpaper_randomizer")


def setup_logging(verbose: bool):
    level = logging.DEBUG if verbose else logging.WARNING
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)s %(message)s")
    LOGGER.debug("Verbose logging enabled")


def notify(summary: str, body: str = ""):
    """Fire a desktop notification, ignoring errors (e.g. no display / no notify-send)."""
    try:
        cmd = ["notify-send", "hyprpaper-randomizer", summary]
        if body:
            cmd.append(body)
        result = subprocess.run(cmd, stderr=subprocess.DEVNULL)
        if result.returncode != 0:
            LOGGER.debug("notify-send exited non-zero (%s) for summary='%s'", result.returncode, summary)
    except Exception:
        LOGGER.debug("Failed to send desktop notification", exc_info=True)


