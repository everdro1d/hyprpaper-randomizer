#!/usr/bin/env python3

"""
hyprpaper-randomizer.py  (v4)

Multi-cache wallpaper selector for hyprpaper.

Cache management:
  --cache-list
  --cache-init NAME --wallpaper-dir PATH [--wallpaper-dir PATH2 ...] --max-depth INT [--no-populate]
  --cache-update NAME
  --cache-switch NAME
  --cache-delete NAME|all
  --cache-cycle

Normal usage (requires an active cache):
  (no args)   — pick and apply next wallpaper
  --multi     — apply one randomly selected wallpaper per monitor
  --back      — rewind to previous wallpaper using global history
  --light     — prefer light wallpapers (luminance > midpoint)
  --dark      — prefer dark wallpapers (luminance < midpoint)
  --fit-mode  — change wallpaper fit mode (contain|cover|tile|fill)
  --use-vertical — choose portrait wallpapers for vertically transformed monitors

Storage layout (~/.cache/hyprpaper-randomizer/):
  active-cache        — text file with the active cache name
  history             — single global history file
  caches/<name>.json  — cache metadata (sources, max_depth, created_at)
  db/<name>.sqlite    — SQLite DB for that cache
"""


from pathlib import Path
import sys
import time
import argparse
try:
    import argcomplete
    from argcomplete.completers import DirectoriesCompleter
except ImportError:
    argcomplete = None
    DirectoriesCompleter = None


from hyprpaper_randomizer.commands import (
        cmd_cache_list,
        cmd_cache_init,
        cmd_cache_update,
        cmd_cache_switch,
        cmd_cache_cycle,
        cmd_cache_delete,
        cmd_back,
        cmd_lock,
        cmd_run,
)

from hyprpaper_randomizer.cache import (
        list_cache_names,
        ensure_dirs,
)

from hyprpaper_randomizer.logger import LOGGER, setup_logging

from hyprpaper_randomizer.wallpaper import VALID_FIT_MODES


THROTTLE = Path("/tmp/hyprpaper-randomizer-throttle")


# ---------------------------------------------------------------------------
# Throttle
# ---------------------------------------------------------------------------

def throttle():
    N = int(time.time())
    if THROTTLE.exists():
        try:
            prev = int(THROTTLE.read_text().strip() or "0")
            LOGGER.debug("Throttle last timestamp: %s", prev)
        except Exception:
            LOGGER.debug("Failed reading throttle file: %s", THROTTLE, exc_info=True)
            prev = 0
        if prev > N or (N - prev) < 1:
            if prev > N:
                LOGGER.warning("Throttle file timestamp is in the future (prev=%s, now=%s). Resetting.", prev, N,)
                prev = 0

            if (N - prev) < 1:
                LOGGER.debug("Throttling execution: now=%s prev=%s", N, prev)
                sys.exit(0)
    THROTTLE.write_text(str(N))
    LOGGER.debug("Updated throttle timestamp at %s", THROTTLE)


# ---------------------------------------------------------------------------
# Argument parsing & Tab-completion
# ---------------------------------------------------------------------------

def _complete_cache_names(**kwargs):
    """Return existing cache names for argcomplete; --cache-delete also accepts 'all'."""
    # Expose "all" only when completing --cache-delete (passed via action.option_strings).
    action = kwargs.get("action")
    if action is not None and "--cache-delete" in getattr(action, "option_strings", []):
        return list_cache_names() + ["all"]
    return list_cache_names()


def resolve_fit_mode(raw_fit_mode):
    if raw_fit_mode is None:
        return "contain"

    fit_mode = raw_fit_mode.lower()
    if fit_mode not in VALID_FIT_MODES:
        print("Error: invalid --fit-mode. Valid values: contain, cover, tile, fill.")
        sys.exit(2)
    return fit_mode

def parse_args():
    parser = argparse.ArgumentParser(
        description="hyprpaper-randomizer v4 — multi-cache wallpaper selector",
    )

    # Cache management
    parser.add_argument("--cache-list", action="store_true",
                        help="list all caches")
    parser.add_argument("--cache-init", metavar="NAME",
                        help="initialize a new cache (sets it as active)")
    wallpaper_dir_arg = parser.add_argument(
        "--wallpaper-dir", metavar="PATH", action="append", dest="wallpaper_dirs",
        help="wallpaper source directory (repeatable, used with --cache-init)")

    if DirectoriesCompleter is not None:
        wallpaper_dir_arg.completer = DirectoriesCompleter()

    parser.add_argument("--max-depth", type=int, default=2,
                        help="maximum directory depth to scan (used with --cache-init, default: 2)")
    parser.add_argument("--no-populate", action="store_true",
                        help="skip initial population when using --cache-init")
    cache_update_arg = parser.add_argument("--cache-update", metavar="NAME",
                        help="update and prune a cache DB")
    cache_update_arg.completer = _complete_cache_names
    cache_switch_arg = parser.add_argument("--cache-switch", metavar="NAME",
                        help="switch to a cache, clear history, and apply a wallpaper immediately")
    cache_switch_arg.completer = _complete_cache_names
    cache_delete_arg = parser.add_argument("--cache-delete", metavar="NAME",
                        help="delete a cache (or 'all')")
    cache_delete_arg.completer = _complete_cache_names
    parser.add_argument("--cache-cycle", action="store_true",
                        help="cycle (switch) through existing caches")

    # Normal usage
    parser.add_argument("--back", action="store_true",
                        help="rewind to previous wallpaper using global history")

    lum_group = parser.add_mutually_exclusive_group()
    lum_group.add_argument("--light", action="store_true",
                           help="select only light wallpapers (luminance > midpoint)")
    lum_group.add_argument("--dark", action="store_true",
                           help="select only dark wallpapers (luminance < midpoint)")
    parser.add_argument("--multi", action="store_true",
                        help="apply one randomly selected wallpaper per monitor")
    parser.add_argument("--fit-mode", metavar="MODE",
                        help="change wallpaper fit mode (contain|cover|tile|fill)")
    parser.add_argument("--use-vertical", action="store_true",
                        help="when monitor transform is vertical (1/3/5/7), select portrait images instead")
    parser.add_argument("--verbose", action="store_true",
                        help="enable verbose debug logging to help diagnose failures")
    parser.add_argument("--lock", action="store_true",
                        help="switch lock state of the currently applied wallpapers")

    if argcomplete is not None:
        argcomplete.autocomplete(parser)

    return parser.parse_args()


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main():
    setup_logging("--verbose" in sys.argv[1:])
    LOGGER.debug("Startup arguments: %s", sys.argv[1:])

    throttle()
    ensure_dirs()

    args = parse_args()
    LOGGER.debug(
        "Parsed args: cache_list=%s cache_init=%s cache_update=%s cache_switch=%s cache_delete=%s "
        "cache_cycle=%s back=%s light=%s dark=%s multi=%s fit_mode=%s use_vertical=%s verbose=%s lock=%s",
        args.cache_list, args.cache_init, args.cache_update, args.cache_switch, args.cache_delete,
        args.cache_cycle, args.back, args.light, args.dark, args.multi, args.fit_mode, args.use_vertical, args.verbose,
        args.lock
    )

    if args.cache_list:
        LOGGER.debug("Executing command path: --cache-list")
        cmd_cache_list()
        return

    if args.cache_init:
        LOGGER.debug("Executing command path: --cache-init name=%s", args.cache_init)
        if not args.wallpaper_dirs:
            print("Error: --cache-init requires at least one --wallpaper-dir PATH")
            sys.exit(2)
        cmd_cache_init(
            name=args.cache_init,
            sources=args.wallpaper_dirs,
            max_depth=args.max_depth,
            populate=not args.no_populate,
        )
        return

    if args.cache_update:
        LOGGER.debug("Executing command path: --cache-update name=%s", args.cache_update)
        cmd_cache_update(args.cache_update)
        return

    if args.cache_switch:
        fit_mode = resolve_fit_mode(args.fit_mode)
        LOGGER.debug(
            "Executing command path: --cache-switch name=%s fit_mode=%s multi=%s use_vertical=%s",
            args.cache_switch, fit_mode, args.multi, args.use_vertical
        )
        cmd_cache_switch(args.cache_switch, light=args.light, dark=args.dark, fit_mode=fit_mode, multi=args.multi,
                         use_vertical=args.use_vertical)
        return

    if args.cache_delete:
        LOGGER.debug("Executing command path: --cache-delete target=%s", args.cache_delete)
        cmd_cache_delete(args.cache_delete)
        return

    if args.back:
        LOGGER.debug("Executing command path: --back")
        cmd_back()
        return

    if args.cache_cycle:
        fit_mode = resolve_fit_mode(args.fit_mode)
        LOGGER.debug(
            "Executing command path: --cache-cycle fit_mode=%s multi=%s use_vertical=%s",
            fit_mode, args.multi, args.use_vertical
        )
        cmd_cache_cycle(light=args.light, dark=args.dark, fit_mode=fit_mode, multi=args.multi,
                        use_vertical=args.use_vertical)
        return

    fit_mode = resolve_fit_mode(args.fit_mode)
    LOGGER.debug(
        "Executing command path: default run fit_mode=%s multi=%s use_vertical=%s",
        fit_mode, args.multi, args.use_vertical
    )

    if args.lock:
        LOGGER.debug("Executing command path: --lock")
        cmd_lock()
        return

    cmd_run(light=args.light, dark=args.dark, fit_mode=fit_mode, multi=args.multi, use_vertical=args.use_vertical)


if __name__ == "__main__":
    main()
