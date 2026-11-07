"""The Battles TV auto-recorder CLI (design ``docs/live/BATTLES_TV_AUTORECORD_2026-10-25.md`` sections 1e, 2, 5, 7).

    python -m bloonsim.btv dryrun --phase 0 [--out screen_calibration/btv/dryrun0]       # D1: no recording, no click
    python -m bloonsim.btv dryrun --phase 1 [--out screen_calibration/btv/dryrun1] [--no-click]  # D2: menu clicks

(The dry runs load the recorder dylib with ``BTDB_TRACE_FEATURES=screen,input`` only: nothing is recorded, and the
menu clicks are delivered inside the game process, design 1g; ``run`` loads it with ``trace,ring,screen,input``.)
    python -m bloonsim.btv run --matches N | --hours H --armed [--discover] [--ff | --ff-trial] [--board global]
        [--route auto|B1|B2|C] [--min-round 12] [--rules Default] [--traces game_data/traces] [--log L]
    python -m bloonsim.btv harvest [--lists popular,trending/assault] [--pages N] [--pace-s 25] [--max-fetches N]
        [--rooms pro] [--search NAME] [--dry] [--hide invisible|offscreen|hide|policy|none]
        [--watch-live [--watch-s 3600] [--live-poll-s 120] [--every-s 900] [--settle-s 90] [--live-min-s 0]
         [--live-retry-s 120,300,900]]          # live watch: running pro matches fetched once they ended
                                                 # headless: the dylib calls the client's own BTV requests
    python -m bloonsim.btv replay-nav DIR [--log session.jsonl]                              # offline
    python -m bloonsim.btv selfcheck                                                          # offline

Every command that launches the game is the coordinator's, after the user's approval (Gate 1 for the dry runs,
Gate 3 for ``run``). ``run`` refuses without ``--armed``, and ``--armed`` refuses without an approved click map
(``"approved": true`` + ``"approved_by"``). ``touch game_data/traces/STOP`` stops any of them before the next action.

Exit codes: 0 done (also after the stop file), 1 failed, 2 usage, 3 refused (gate, stop file, preconditions),
4 a human item (sign-in, no window, an unknown first screen), 5 safety abort (we would be a player, a refused click,
the rate cap).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from bloonsim.btv import session_recorder as S  # [archive 2026-11-07] was bloonsim.btv.session (bbeff39a)


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--traces", type=Path, default=S.DEFAULT_TRACES, help="trace directory (the recorder's --dir)")
    p.add_argument("--click-map", type=Path, default=S.DEFAULT_CLICK_MAP)
    p.add_argument("--stop-file", type=Path, default=None, help="default <traces>/STOP")
    p.add_argument("--ring", default=S.DEFAULT_RING)
    p.add_argument("--log", type=Path, default=None, help="JSONL session log")
    p.add_argument("--quiet", action="store_true", help="do not echo log rows")


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="python -m bloonsim.btv", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("dryrun", help="D1 (--phase 0: no click) / D2 (--phase 1: menu clicks only, in-process); "
                                      "nothing recorded (dylib features screen,input)")
    d.add_argument("--phase", type=int, choices=(0, 1), required=True)
    d.add_argument("--out", type=Path, default=None, help="screenshot folder (default screen_calibration/btv/dryrun<P>)")
    d.add_argument("--board", default="global", choices=("global", "weekly"))
    d.add_argument("--shots-s", type=float, default=30.0)
    d.add_argument("--every-s", type=float, default=2.0)
    d.add_argument("--settle-s", type=float, default=90.0, help="wait this long for the window / main menu")
    d.add_argument("--no-click", action="store_true", help="phase 1: print the planned points only")
    _common(d)
    sc = sub.add_parser("script", help="fixed script of clicks / waits / screenshots at window points (dry posture: "
                                       "nothing recorded; default: the Battles TV lists and the world board)")
    sc.add_argument("--steps", type=Path, default=None, help="JSON list of steps (default: session.DEFAULT_SCRIPT)")
    sc.add_argument("--out", type=Path, default=None, help="screenshot folder (default screen_calibration/btv/script)")
    sc.add_argument("--settle-s", type=float, default=90.0, help="wait this long for the window / main menu")
    sc.add_argument("--armed", action="store_true", help="the recorder's full posture (needs the approved click "
                                                         "map); default steps: session.RECORD_SCRIPT (one replay)")
    sc.add_argument("--matches", type=int, default=None, help="iterations (launch, one replay, quit) of the script "
                                                             "(default 1; with --names: every name x --per-name)")
    sc.add_argument("--category", default="popular,trending",
                    help="the Battles TV lists swept by the {\"category\": \"cfg\"} step, a comma list of live, "
                         "trending, popular, followed (default popular,trending: 8 cards of each, round after round)")
    sc.add_argument("--names", type=Path, default=None, help="players to search for, one per line (# comments); "
                                                            "the {\"search\": \"cfg\"} step")
    sc.add_argument("--per-name", type=int, default=4, help="cards recorded per searched name (default 4)")
    sc.add_argument("--every", type=int, default=1, help="record every N-th tick (BTDB_TRACE_EVERY; default 1)")
    sc.add_argument("--compact", action="store_true", help="after each match: extract it into the dataset "
                                                          "(tools/build_dataset.py --ingest) and delete the raw trace")
    sc.add_argument("--replay", action="store_true",
                    help="capture each card's replay file instead of playing it back (dylib feature replay, files "
                         "under <traces>/replays/; needs the approved click map; seconds per card)")
    sc.add_argument("--pro-rooms", default=S.PRO_ROOM_WORDS,
                    help="comma list of words of the arena rooms that count as pro play; a match in another room is "
                         "not ingested (default: ZOMG and above, boss arenas, tournaments)")
    _common(sc)
    r = sub.add_parser("run", help="record T100 matches (needs --armed and an approved click map)")
    r.add_argument("--matches", type=int, default=None, help="stop after N useful matches")
    r.add_argument("--hours", type=float, default=None, help="stop after H hours")
    r.add_argument("--max-attempts", type=int, default=None)
    r.add_argument("--min-round", type=int, default=12)
    r.add_argument("--rules", default="Default")
    r.add_argument("--board", default="global", choices=("global", "weekly"))
    r.add_argument("--route", default="auto", choices=("auto", "B1", "B2", "C"))
    r.add_argument("--ff", action="store_true", help="fast forward every recorded replay (after D3 measured it)")
    r.add_argument("--ff-trial", action="store_true", help="D3: the second and later matches with fast forward")
    r.add_argument("--discover", action="store_true", help="D3: screenshot + discover every new state")
    r.add_argument("--armed", action="store_true", help="real clicks (refused without an approved click map)")
    r.add_argument("--no-quit-on-stop", action="store_true", help="leave the game running on the stop file")
    r.add_argument("--stall-s", type=float, default=20.0)
    r.add_argument("--max-match-min", type=float, default=40.0)
    _common(r)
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
    n = sub.add_parser("replay-nav", help="a session's screenshots through the detector (offline)")
    n.add_argument("dir", type=Path)
    n.add_argument("--log", type=Path, default=None)
    sub.add_parser("selfcheck", help="import the component modules and list the expected symbols (offline)")
    return ap


def config_from_args(a: argparse.Namespace) -> S.SessionConfig:
    cfg = S.SessionConfig(traces=a.traces, click_map=a.click_map, stop_file=a.stop_file, ring_name=a.ring,
                          log_path=a.log)
    if a.cmd == "dryrun":
        cfg.dry_out = a.out or (S.DEFAULT_CALIB_DIR / f"dryrun{a.phase}")
        cfg.board = a.board
        cfg.shots_s, cfg.shot_every_s, cfg.menu_wait_s = a.shots_s, a.every_s, a.settle_s
        cfg.no_click = a.no_click
    elif a.cmd == "script":
        cfg.dry_out = a.out or (S.DEFAULT_CALIB_DIR / "script")
        cfg.menu_wait_s = a.settle_s
        cfg.armed, cfg.matches, cfg.category = a.armed, a.matches, a.category
        cfg.every, cfg.compact, cfg.per_name, cfg.pro_rooms = a.every, a.compact, a.per_name, a.pro_rooms
        cfg.replay = a.replay
        if a.names is not None:
            lines = Path(a.names).read_text(encoding="utf-8").splitlines()
            cfg.names = [ln.strip() for ln in lines if ln.strip() and not ln.strip().startswith("#")]
    else:
        cfg.matches, cfg.hours, cfg.max_attempts = a.matches, a.hours, a.max_attempts
        cfg.min_round, cfg.rules, cfg.board, cfg.route = a.min_round, a.rules, a.board, a.route
        cfg.ff, cfg.ff_trial, cfg.discover, cfg.armed = a.ff, a.ff_trial, a.discover, a.armed
        cfg.quit_on_stop = not a.no_quit_on_stop
        cfg.stall_s, cfg.max_match_s = a.stall_s, 60.0 * a.max_match_min
        if cfg.log_path is None:
            cfg.log_path = S.DEFAULT_CALIB_DIR / f"session_{time.strftime('%Y%m%d_%H%M%S')}.jsonl"
    return cfg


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


def main(argv: list[str] | None = None, *, components: S.Components | None = None, harvester=None) -> int:
    a = build_parser().parse_args(argv)
    if a.cmd == "selfcheck":
        print(json.dumps(S.selfcheck(), indent=1))
        return S.EXIT_OK
    if a.cmd == "replay-nav":
        from bloonsim.screen.imaging import load_png

        det = S._LazyFn(S._real_detector)
        res = S.replay_nav(a.dir, det, lambda p: load_png(str(p)), log_path=a.log)
        print(json.dumps(res, indent=1))
        return S.EXIT_OK if not res["mismatches"] else S.EXIT_FAILED
    if a.cmd == "harvest":
        return harvest_main(a, harvester=harvester)
    if a.cmd == "run" and a.matches is None and a.hours is None:
        print("run needs --matches N and/or --hours H")
        return S.EXIT_USAGE
    cfg = config_from_args(a)
    echo = None if a.quiet else print
    comps = components or S.real_components(cfg)
    if a.cmd == "dryrun":
        log = S.SessionLog(cfg.log_path, echo=echo) if cfg.log_path is not None else None
        if log is None:
            out = Path(cfg.dry_out)
            log = S.SessionLog(out / f"dryrun{a.phase}_{time.strftime('%Y%m%d_%H%M%S')}.jsonl", echo=echo)
        res = S.dryrun_phase0(cfg, comps, log=log) if a.phase == 0 else S.dryrun_phase1(cfg, comps, log=log)
        print(json.dumps({k: v for k, v in res.items() if k != "planned"}, indent=1, default=str))
        return int(res.get("exit", S.EXIT_OK))
    if a.cmd == "script":
        steps = json.loads(Path(a.steps).read_text(encoding="utf-8")) if a.steps is not None else None
        out = Path(cfg.dry_out)
        log = S.SessionLog(cfg.log_path or out / f"script_{time.strftime('%Y%m%d_%H%M%S')}.jsonl", echo=echo)
        res = S.run_script(cfg, comps, steps, log=log)
        print(json.dumps(res, indent=1, default=str))
        return int(res.get("exit", S.EXIT_OK))
    sess = S.Session(cfg, comps, log=S.SessionLog(cfg.log_path, echo=echo))
    summary = sess.run()
    print(json.dumps(summary, indent=1, default=str))
    return int(summary.get("exit", S.EXIT_OK))


if __name__ == "__main__":
    sys.exit(main())
