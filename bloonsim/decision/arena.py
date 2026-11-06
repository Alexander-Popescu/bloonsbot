"""Head-to-head evaluation: full headless matches between player specs, in parallel processes.

Player specs (strings, so jobs pickle and results are self-describing):

* ``"meta"``, ``"easy"``: a ``ScriptedPlayer`` opponent script (``bloonsim/eval/opponents``); ``"none"``
  (``lines.BOT_BASE``): the decision player's own base config (``decision/bot_base.json``, no build, no rush);
* ``"pool:<name>"``: a strategy of the regression pool ``tests/ws7/strategies/<name>.json``;
* ``"search"`` or ``"search:<preset>"``: :class:`bloonsim.decision.player.SearchPlayer` with a preset of
  :mod:`bloonsim.decision.config` (its analyses run inline in the match process: the decisions depend only on the
  state and the work budget, never on wall time, so results are reproducible; latency is measured separately with
  the worker pool, see :mod:`bloonsim.decision.latency`); ``,loadout=map`` in the preset plays the per-map loadout
  of :mod:`bloonsim.decision.loadouts` (the strategy's tower list when the table has no row for the map).

``play(map, spec0, spec1, seed)`` plays one match (player 0 is the host and has map side ``left``);
``tournament(jobs, processes)`` runs many on a fork-start process pool and returns one dict per match.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Sequence

REPO_ROOT = Path(__file__).resolve().parents[2]
POOL_DIR = REPO_ROOT / "tests" / "ws7" / "strategies"

#: The opponent pool of the regression suite (tests/ws7/test_ws7_meta_strength.py) plus the packaged presets.
POOL = ("meta", "pool:meta_v0", "easy", "pool:eco_rush", "pool:early_rush", "pool:greedy_farm")
#: The five competitive maps of the strategy docs plus five others (fixed, for comparable tables).
MAPS = ("park", "the_rift", "offside", "shipwreck", "hydro_dam", "cards", "temple", "swamp", "inlets", "airfield")
DECISION_PERIOD = 6
TICKS_PER_MIN = 3600


@dataclass(frozen=True, slots=True)
class MatchJob:
    map_name: str
    p0: str
    p1: str
    seed: int = 1
    max_minutes: float = 40.0
    max_round: int | None = None
    tag: str = ""
    #: ``match.config.visibility_preset`` name: "memory" (the live bot's view, default), "hidden", "full"
    visibility: str = "memory"


def strategy_config(spec: str) -> Any:
    """The ``ScriptConfig`` of ``spec``: ``"none"`` = the decision player's own base (``lines.bot_config``: never a
    hand-built strategy), ``"pool:<name>"`` a regression-pool script, else an opponent script or a JSON path."""
    from bloonsim.decision.lines import BOT_BASE, bot_config
    from bloonsim.players.scripted import load_strategy

    if spec == BOT_BASE:
        return bot_config()
    if spec.startswith("pool:"):
        return load_strategy(POOL_DIR / f"{spec[5:]}.json")
    return load_strategy(spec)


def make_player(spec: str, gd: Any) -> Any:
    """A fresh player for ``spec`` (see the module docstring). A ``search`` spec with ``loadout=map``
    (``search:default,loadout=map``) marks the player (``loadout_param``): :func:`loadout_towers` with the job's map
    then gives the per-map loadout of ``decision/loadouts.py``."""
    from bloonsim.decision.loadouts import split_loadout

    spec, lo = split_loadout(spec)
    if spec == "search" or spec.startswith("search:"):
        from bloonsim.decision.config import preset
        from bloonsim.decision.player import SearchPlayer

        name = spec.split(":", 1)[1] if ":" in spec else "default"
        p = SearchPlayer(preset(name), gd=gd)
        if lo is not None:
            p.loadout_param = lo
        return p
    from bloonsim.players.scripted import ScriptedPlayer

    return ScriptedPlayer(strategy_config(spec), gd=gd)


def loadout_towers(player: Any, map_name: str | None = None, side: str | None = None) -> tuple[str, ...]:
    """The player's loadout: its strategy's tower list; for a ``loadout=map`` player (:func:`make_player`) with
    ``map_name`` given, ``decision.loadouts.choose(map_name, side)`` (the tower list when the table has no row)."""
    cfg = getattr(player, "cfg", None)
    towers = tuple(cfg.towers)
    if map_name is not None and getattr(player, "loadout_param", None) == "map":
        from bloonsim.decision.loadouts import choose

        return choose(map_name, side, fallback=towers)
    return towers


def play(job: MatchJob, gd: Any = None) -> dict[str, Any]:
    """Play one match; returns a JSON-able record."""
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.match.config import Loadout, MatchConfig, visibility_preset
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players
    from bloonsim.match.state import MatchResult

    gd = gd or load_game_data()
    players = [make_player(job.p0, gd), make_player(job.p1, gd)]
    sides = ("left", "right")  # MatchConfig.map_sides default: player 0 defends the left field
    towers = [loadout_towers(p, job.map_name, sides[i]) for i, p in enumerate(players)]
    for p, t in zip(players, towers):
        if getattr(p, "loadout_param", None) == "map":
            from bloonsim.decision.loadouts import follow

            follow(p, t)
    config = MatchConfig(map_name=job.map_name, seed=int(job.seed), max_round=job.max_round,
                         loadouts=(Loadout(towers[0]), Loadout(towers[1])),
                         visibility=visibility_preset(job.visibility))
    m = Match.new(config, gd)
    for i, p in enumerate(players):
        bind = getattr(p, "bind_match", None)
        if bind is not None:
            bind(m, i)
    slots = tuple(PlayerSlot(player=p, decision_period_ticks=DECISION_PERIOD) for p in players)
    start_players(m, slots)  # type: ignore[arg-type]
    max_ticks = int(job.max_minutes * TICKS_PER_MIN)
    t0 = time.perf_counter()
    while m.result is None:
        n = min(600, max_ticks - m.tick)
        if n <= 0:
            ms = m.state
            ms.result = MatchResult(winner=None, reason="limit", tick=ms.tick, round=ms.round.current)
            break
        drive(m, slots, n)  # type: ignore[arg-type]
    wall = time.perf_counter() - t0
    r = m.result
    rec: dict[str, Any] = {
        "map": job.map_name, "p0": job.p0, "p1": job.p1, "seed": job.seed, "tag": job.tag,
        "visibility": job.visibility,
        "winner": r.winner, "reason": r.reason, "round": r.round, "tick": r.tick,
        "lives": [p.lives for p in m.state.players], "income": [round(p.income, 1) for p in m.state.players],
        "wall_s": round(wall, 2),
    }
    for i, p in enumerate(players):
        rep = getattr(p, "report", None)
        if rep is not None:
            rec[f"p{i}_report"] = rep()
    return rec


def _play_job(job: MatchJob) -> dict[str, Any]:
    try:
        return play(job)
    except Exception as e:  # noqa: BLE001 - a crashed match is a result, not a crashed tournament
        import traceback

        return {"map": job.map_name, "p0": job.p0, "p1": job.p1, "seed": job.seed, "tag": job.tag,
                "error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc()[-2000:]}


def tournament(jobs: Sequence[MatchJob], processes: int | None = None, out_path: str | Path | None = None,
               progress: bool = True) -> list[dict[str, Any]]:
    """Run ``jobs`` on a fork-start process pool (GameData is loaded once in the parent and inherited).
    Each record is appended to ``out_path`` (JSON lines) as it completes. Records come back in job order."""
    import multiprocessing as mp

    from bloonsim.data.gamedata import load_game_data

    load_game_data()  # inherited by the forked workers
    # imported before the fork, so every worker runs the same code even if the files change during a long run
    import bloonsim.decision.belief  # noqa: F401
    import bloonsim.decision.executor  # noqa: F401
    import bloonsim.decision.opponent  # noqa: F401
    import bloonsim.decision.player  # noqa: F401
    import bloonsim.decision.search  # noqa: F401
    n = max(1, min(processes or (os.cpu_count() or 1), len(jobs)))
    out: list[dict[str, Any] | None] = [None] * len(jobs)
    fh = open(out_path, "a", encoding="utf-8") if out_path else None
    t0 = time.perf_counter()
    try:
        if n == 1:
            it: Iterable[tuple[int, dict[str, Any]]] = ((i, _play_job(j)) for i, j in enumerate(jobs))
            for i, rec in it:
                out[i] = rec
                _emit(fh, rec, i, len(jobs), t0, progress)
        else:
            ctx = mp.get_context("fork")
            with ctx.Pool(processes=n, maxtasksperchild=4) as pool:
                for i, rec in pool.imap_unordered(_indexed, list(enumerate(jobs))):
                    out[i] = rec
                    _emit(fh, rec, i, len(jobs), t0, progress)
    finally:
        if fh:
            fh.close()
    return [r for r in out if r is not None]


def _indexed(item: tuple[int, MatchJob]) -> tuple[int, dict[str, Any]]:
    i, job = item
    return i, _play_job(job)


def _emit(fh: Any, rec: dict[str, Any], i: int, n: int, t0: float, progress: bool) -> None:
    if fh:
        fh.write(json.dumps(rec) + "\n")
        fh.flush()
    if progress:
        res = rec.get("error") or f"winner={rec.get('winner')} {rec.get('reason')} r{rec.get('round')}"
        print(f"[{time.perf_counter() - t0:7.1f}s] {i + 1}/{n} {rec['map']} {rec['p0']} vs {rec['p1']} "
              f"s{rec['seed']}: {res}", flush=True)


def head_to_head_jobs(subject: str, opponents: Sequence[str], maps: Sequence[str] = MAPS,
                      seeds: Sequence[int] = (1,), max_minutes: float = 40.0) -> list[MatchJob]:
    """``subject`` against every opponent on every map, on both sides (as player 0 and as player 1)."""
    jobs = []
    for m in maps:
        for opp in opponents:
            for s in seeds:
                jobs.append(MatchJob(m, subject, opp, s, max_minutes, tag="A0"))
                jobs.append(MatchJob(m, opp, subject, s, max_minutes, tag="A1"))
    return jobs


def summarize(records: Sequence[dict[str, Any]], subject: str) -> dict[str, Any]:
    """Win/loss/draw of ``subject`` per opponent and per map (a draw = limit or both dead)."""
    by_opp: dict[str, list[int]] = {}
    by_map: dict[str, list[int]] = {}
    errors = 0
    for r in records:
        if "error" in r:
            errors += 1
            continue
        if r["p0"] == subject:
            me, opp = 0, r["p1"]
        elif r["p1"] == subject:
            me, opp = 1, r["p0"]
        else:
            continue
        w = r["winner"]
        k = 0 if w == me else (1 if w == 1 - me else 2)
        for d, key in ((by_opp, opp), (by_map, r["map"])):
            row = d.setdefault(key, [0, 0, 0])
            row[k] += 1
    tot = [sum(v[i] for v in by_opp.values()) for i in range(3)]
    return {"subject": subject, "by_opponent": by_opp, "by_map": by_map, "total": tot, "errors": errors}


def format_summary(s: dict[str, Any]) -> str:
    def rate(v: list[int]) -> str:
        n = sum(v)
        return f"{v[0]}-{v[1]}-{v[2]} ({100.0 * (v[0] + 0.5 * v[2]) / n:.0f}%)" if n else "-"

    lines = [f"subject {s['subject']}: W-L-D total {rate(s['total'])}, errors {s['errors']}",
             "| opponent | W-L-D (score) |", "|---|---|"]
    lines += [f"| {k} | {rate(v)} |" for k, v in sorted(s["by_opponent"].items())]
    lines += ["", "| map | W-L-D (score) |", "|---|---|"]
    lines += [f"| {k} | {rate(v)} |" for k, v in sorted(s["by_map"].items())]
    return "\n".join(lines)
