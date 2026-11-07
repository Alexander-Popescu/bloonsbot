"""Headless CLI: ``python -m bloonsim --map park --p0 scripted --p1 idle --seed 1 [--max-round 30]``.  [WS5]

Prints the MatchResult, the final digest and the counts of UNKNOWN_FALLBACK / UNIMPLEMENTED events.

Other options: ``--towers0/--towers1 A,B,C`` (loadouts; default ``DartMonkey,TackTower,BombTower``),
``--max-ticks N``, ``--latency S`` (``UnknownsConfig.network_latency_s``), ``--strict``, ``--decision-period N``,
``--record PATH`` (save a ReplayLog with digests every 60 ticks), ``--replay PATH`` (play a ReplayLog back and
check its digests), ``--game-data DIR``.
"""

from __future__ import annotations

import argparse
import sys

DEFAULT_TOWERS = "DartMonkey,TackTower,BombTower"
PLAYER_KINDS = ("idle", "scripted", "search", "tables")
#: sim convention: one hour of game time, so a match that cannot end (e.g. missing phases) still terminates
SAFETY_MAX_TICKS = 60 * 60 * 60
#: the ``search`` player's decision budget here (in-process forks: a headless smoke run, not an evaluation)
SEARCH_FORKS = 24
SEARCH_WALL_S = 0.5


def _make_player(kind: str, gd=None, towers: str = DEFAULT_TOWERS, *, workers: int = 0,  # noqa: ANN001, ANN202
                 lab_budget_s: float = 1.0, record_tables: str | None = None):
    if kind == "tables":  # [T9] the table core (decision_core.player.TablesPlayer): labs stepped inside each decision
        from bloonsim.decision_core.player import TablesPlayer

        sink = None
        if record_tables:
            from bloonsim.live.declog import JsonlWriter

            sink = JsonlWriter(record_tables)
        return TablesPlayer(gd, workers=int(workers), log_sink=sink, towers=tuple(t for t in towers.split(",") if t),
                            lab_budget_s=float(lab_budget_s), background=False)
    if kind == "idle":
        from bloonsim.players.idle import IdlePlayer

        return IdlePlayer()
    if kind == "scripted":
        from bloonsim.players.scripted import ScriptedPlayer

        return ScriptedPlayer()
    if kind == "search":  # [W10] the root player (search.root.decide every decision period and on every event)
        from bloonsim.search.evaluate import Budget
        from bloonsim.search.player import RootPlayer

        return RootPlayer(gd, towers=tuple(t for t in towers.split(",") if t),
                          budget=Budget(forks=SEARCH_FORKS, wall_s=SEARCH_WALL_S))
    raise SystemExit(f"unknown player kind {kind!r} (choose from {', '.join(PLAYER_KINDS)})")


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="python -m bloonsim", description="Run a headless bloonsim match.")
    ap.add_argument("--map", default="park")
    ap.add_argument("--p0", default="scripted", choices=PLAYER_KINDS)
    ap.add_argument("--p1", default="idle", choices=PLAYER_KINDS)
    ap.add_argument("--towers0", default=DEFAULT_TOWERS)
    ap.add_argument("--towers1", default=DEFAULT_TOWERS)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--max-round", type=int, default=None)
    ap.add_argument("--max-ticks", type=int, default=None)
    ap.add_argument("--latency", type=float, default=0.0)
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--decision-period", type=int, default=1)
    ap.add_argument("--record", default=None)
    ap.add_argument("--replay", default=None)
    ap.add_argument("--game-data", default=None)
    ap.add_argument("--workers", type=int, default=0,
                    help="the tables player's lab pool (0 = in process; the labs run inside each decision either way)")
    ap.add_argument("--lab-budget-s", type=float, default=1.0,
                    help="the tables player's lab time per decision (s)")
    ap.add_argument("--record-tables", default=None, help="the tables player's tables/1 decision log (.jsonl[.gz])")
    return ap


def _summary(match) -> str:  # noqa: ANN001
    from collections import Counter

    from bloonsim.match.events import EventKind

    c = Counter(e.kind for e in match.state.events.events
                if e.kind in (EventKind.UNKNOWN_FALLBACK, EventKind.UNIMPLEMENTED))
    r = match.result
    lines = [f"result: {r}", f"tick: {match.tick}  round: {match.state.round.current}",
             f"lives: {match.state.players[0].lives} / {match.state.players[1].lives}",
             f"digest: {match.digest()}",
             f"unknown_fallback: {c[EventKind.UNKNOWN_FALLBACK]}  unimplemented: {c[EventKind.UNIMPLEMENTED]}"]
    for e in match.state.events.events:
        if e.kind in (EventKind.UNKNOWN_FALLBACK, EventKind.UNIMPLEMENTED):
            lines.append(f"  {e.kind.value}: {e.data}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    from pathlib import Path

    from bloonsim.data.gamedata import load_game_data
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.runner import PlayerSlot, run_headless_match
    from bloonsim.players.replay import ReplayLog, play_back
    from bloonsim.unknowns import UnknownsConfig

    args = _parser().parse_args(argv)
    gd = load_game_data(args.game_data)
    if args.replay:
        log = ReplayLog.load(Path(args.replay))
        match = play_back(log, gd)
        print(f"replay ok ({len(log.digests)} digests checked)")
        print(_summary(match))
        return 0
    if args.max_ticks is None and args.max_round is None:
        args.max_ticks = SAFETY_MAX_TICKS
        print(f"no --max-ticks/--max-round given: stopping after {SAFETY_MAX_TICKS} ticks at the latest")
    unknowns = UnknownsConfig(strict=args.strict, network_latency_s=args.latency)
    cfg = MatchConfig(map_name=args.map, seed=args.seed, max_round=args.max_round, max_ticks=args.max_ticks,
                      loadouts=(Loadout(tuple(args.towers0.split(","))), Loadout(tuple(args.towers1.split(",")))),
                      unknowns=unknowns, data_fingerprint=gd.fingerprint)
    tkw = {"workers": args.workers, "lab_budget_s": args.lab_budget_s}
    slots = (PlayerSlot(_make_player(args.p0, gd, args.towers0, record_tables=args.record_tables, **tkw),
                        decision_period_ticks=args.decision_period),
             PlayerSlot(_make_player(args.p1, gd, args.towers1,
                                     record_tables=None if args.p0 == "tables" else args.record_tables, **tkw),
                        decision_period_ticks=args.decision_period))
    import time

    t0 = time.perf_counter()
    try:
        match = run_headless_match(cfg, slots, gd, max_ticks=args.max_ticks,
                                   digest_every=60 if args.record else None)
    finally:
        for s in slots:  # the tables player's labs (pool, log)
            close = getattr(s.player, "close", None)
            if callable(close):
                close()
    wall = time.perf_counter() - t0
    if args.record:
        ReplayLog.from_match(match).save(Path(args.record))
        print(f"replay written to {args.record}")
    print(_summary(match))
    for i, s in enumerate(slots):
        rep = getattr(s.player, "report", None)
        if getattr(s.player, "name", "") == "tables" and callable(rep):
            print(f"tables p{i}: wall {wall:.1f} s; {rep()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
