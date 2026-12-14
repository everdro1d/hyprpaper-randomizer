#!/usr/bin/env python3

from hyprpaper_randomizer.logger import notify

from hyprpaper_randomizer.cache import get_lockfile_state, write_lockfile_state


def cmd_lock():
    lock_state = get_lockfile_state()
    new_state = not lock_state
    write_lockfile_state(new_state)
    msg = f"Lock state set to: {str(new_state)}"
    print(msg)
    notify(msg)
