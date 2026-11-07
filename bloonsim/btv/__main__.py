"""The headless Battles TV harvester CLI (``docs/live/BTV_HEADLESS_2026-10-29.md``).

    python -m bloonsim.btv harvest [--lists popular,trending/assault] [--pages N] [--pace-s 25] [--max-fetches N]
        [--rooms pro] [--search NAME] [--dry] [--hide invisible|offscreen|hide|policy|none]
        [--watch-live [--watch-s 3600] [--live-poll-s 120] [--every-s 900] [--settle-s 90] [--live-min-s 0]
         [--live-retry-s 120,300,900]]          # live watch: running pro matches fetched once they ended
                                                 # headless: the dylib calls the client's own BTV requests

The menu-walking recorder's commands (``dryrun``, ``script``, ``run``, ``replay-nav``, ``selfcheck``) are archived in
``archive/btv_recorder/bloonsim/btv/__main__.py`` (last run in bbeff39a).

Launching the game is the coordinator's, after the user's approval. ``touch game_data/traces/STOP`` stops it before
the next request.

Exit codes: 0 done (also after the stop file), 1 failed, 2 usage, 3 refused (stop file, preconditions).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from bloonsim.btv import session as S


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="python -m bloonsim.btv", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    h = sub.add_parser("harvest", help="headless: the dylib calls the client's own Battles TV list / replay "
                                       "requests (features replay,harvest); no clicks, no screenshots")
    h.add_argument("--lists", default="popular,trending",
                   help="comma list of category[/filter]: categories live, trending, popular, followed; filters any, "
                        "prestige, assault, long (default popular,trending = both /any)")
    h.add_argument("--search", default="", help="search text of every list (a player name or a match id)")
    h.add_argument("--pages", type=int, default=1, help="pages per list (offset = page x limit; at most 10)")
    h.add_argument("--limit", type=int, default=0, help="entries per page (default 0 = the client's 100)")
    h.add_argument("--pace-s", type=float, default=25.0, help="seconds between two replay fetches (dylib floor 5)")
    h.add_argument("--list-pace-s", type=float, default=10.0, help="seconds between two list requests")
    h.add_argument("--max-fetches", type=int, default=None, help="stop after N fetches")
    h.add_argument("--rooms", default="", help="fetch only entries whose room / icon holds one of these comma words "
                                               "('pro' = session.PRO_ROOM_WORDS; entries without a room are kept)")
    h.add_argument("--include-live", action="store_true", help="also try running matches (no file expected)")
    h.add_argument("--dry", action="store_true", help="list only: fetch nothing")
    h.add_argument("--ready-wait-s", type=float, default=240.0,
                   help="retry 'not ready' (the game still loading / signing in) this long")
    h.add_argument("--hide", default="invisible", choices=("none", "policy", "hide", "offscreen", "invisible"),
                   # (= harvest.DEFAULT_HIDE / HIDE_MODES; harvest is imported only by the command itself)
                   help="the game window (BTDB_HIDE): invisible (default) = still ordered in (the game keeps "
                        "running and drawing) but below the desktop picture and off screen; offscreen = moved off "
                        "screen only (a ~40x28 px sliver stays); hide = the app hidden; policy = no window, no Dock "
                        "icon, but this game QUITS then (2026-10-29); none = as today. While a hidden window's frame "
                        "stalls the dylib pumps the game's network answers itself (docs/live/"
                        "BTV_HEADLESS_2026-10-29.md, Hidden window)")
    h.add_argument("--no-awake", action="store_true",
                   help="do not run 'caffeinate -i -w <game pid>' (by default the Mac is kept from idle sleep while "
                        "the game runs: the 2026-10-30 overnight watch lost 4.4 of 8.5 h to system sleep)")
    h.add_argument("--watch-live", action="store_true",
                   help="live watch: poll Live/Any (+ the live/* entries of --lists) every --live-poll-s, keep the "
                        "matching running ids in <traces>/replays/pending_live.json and fetch each once it left the "
                        "Live list (+ --settle-s); the other --lists are re-listed every --every-s; every request "
                        "(list or fetch) at least --pace-s apart; the game is quit after --watch-s")
    h.add_argument("--watch-s", type=float, default=3600.0, help="watch: run this long (default 3600)")
    h.add_argument("--live-poll-s", type=float, default=120.0, help="watch: Live lists every this long (default 120, "
                                                                    "floor 30)")
    h.add_argument("--every-s", type=float, default=900.0, help="watch: the non-live --lists every this long "
                                                                "(default 900, floor 60)")
    h.add_argument("--settle-s", type=float, default=90.0, help="watch: fetch a live id this long after it left the "
                                                                "Live list (default 90)")
    h.add_argument("--live-min-s", type=float, default=0.0,
                   help="watch: and not before this long after it was first seen (default 0; the Live list holds only "
                        "the ~45 s of newest match starts, so most ids leave it while still running)")
    h.add_argument("--live-retry-s", default="120,300,900",
                   help="watch: the waits after a failed attempt (nk_error / 0 bytes / timeout), comma seconds; the "
                        "id is dropped after the last (default 120,300,900 = 4 attempts)")
    h.add_argument("--traces", type=Path, default=S.DEFAULT_TRACES, help="trace directory (the recorder's --dir)")
    h.add_argument("--stop-file", type=Path, default=None, help="default <traces>/STOP")
    h.add_argument("--log", type=Path, default=None, help="JSONL session log (default "
                                                         "screen_calibration/btv/harvest_<time>.jsonl)")
    h.add_argument("--quiet", action="store_true", help="do not echo log rows")
    return ap


def harvest_config(a: argparse.Namespace):
    from bloonsim.btv import harvest as H

    rooms = S.PRO_ROOM_WORDS if a.rooms.strip().lower() == "pro" else a.rooms
    try:
        retry = tuple(float(x) for x in a.live_retry_s.split(",") if x.strip())
    except ValueError:
        raise ValueError(f"--live-retry-s {a.live_retry_s!r}: comma seconds, e.g. 120,300,900") from None
    if any(r < 0 for r in retry) or a.watch_s <= 0:
        raise ValueError("--live-retry-s and --watch-s must be positive")
    return H.HarvestConfig(traces=a.traces, lists=H.parse_lists(a.lists), search=a.search,
                           pages=max(1, min(H.MAX_PAGE + 1, a.pages)), limit=max(0, min(H.MAX_LIMIT, a.limit)),
                           pace_s=max(H.MIN_GAP_S + 1.0, a.pace_s), list_pace_s=max(H.MIN_GAP_S + 1.0, a.list_pace_s),
                           max_fetches=a.max_fetches, dry=a.dry, rooms=rooms, include_live=a.include_live,
                           stop_file=a.stop_file, ready_wait_s=a.ready_wait_s, hide=a.hide, awake=not a.no_awake,
                           watch_live=a.watch_live, watch_s=a.watch_s, live_poll_s=max(30.0, a.live_poll_s),
                           every_s=max(60.0, a.every_s), settle_s=max(0.0, a.settle_s),
                           live_min_s=max(0.0, a.live_min_s), live_retry_s=retry)


def harvest_main(a: argparse.Namespace, *, harvester=None) -> int:
    """``harvest``: preconditions, then one :class:`bloonsim.btv.harvest.Harvester` session. ``harvester(cfg, log)``
    replaces the real components (tests)."""
    from bloonsim.btv import harvest as H

    try:
        cfg = harvest_config(a)
    except ValueError as e:
        print(f"harvest: {e}")
        return S.EXIT_USAGE
    log_path = a.log or (S.DEFAULT_CALIB_DIR / f"harvest_{time.strftime('%Y%m%d_%H%M%S')}.jsonl")
    log = S.SessionLog(log_path, echo=None if a.quiet else print)
    if harvester is None:
        problems = H.preconditions(cfg)
        if problems:
            log.row("refused", problems=problems)
            print(json.dumps({"exit": S.EXIT_REFUSED, "problems": problems}, indent=1))
            return S.EXIT_REFUSED
        h = H.real_harvester(cfg, log)
    else:
        h = harvester(cfg, log)
    summary = h.run()
    log.close()
    print(json.dumps(summary, indent=1, default=str))
    return int(summary.get("exit", S.EXIT_OK))


def main(argv: list[str] | None = None, *, harvester=None) -> int:
    a = build_parser().parse_args(argv)
    return harvest_main(a, harvester=harvester)


if __name__ == "__main__":
    sys.exit(main())
