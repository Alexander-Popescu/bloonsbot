"""His stream in the DefenceLab's forks (T2 of ``docs/league/LOSS_READING_2026-11-13_TAKEOVER.md``): one league game of
the working tree's table bot, then the hold forecast of DefenceLab roots that replayed his stream recomputed on the
same state with the stream off.

    python3 -I "<repo>/tools/venv_run.py" "<worktree>" tools/probe_his_stream.py [--fid FID] [--tier fast]
        [--out-dir DIR] [--roots 3] [--hold-only]

The game (``league.game.run_game``, the bot's own lab pool) records (a) every decision row whose hold row says
``his_stream.sends`` > 0 (the decision log's hold row: tick, P(death), expected leak, the stream) and (b) the inputs of
every ``DefenceLab.refresh`` whose stream is not empty (the first 40). After the game, ``--roots`` of those roots
spread over them (the first, ..., the last) are each refreshed again twice in this process (``InProcessExecutor``), ``his_stream_window_ticks``
600 and 0, and run to the end (``--hold-only``: the hold job only); per root: the hold's P(death), expected leak, the
natural fork's and every THREAT fork's raw lives lost, the generation's wall time and forks. Default fixture: the
smoke check's (the pool schedule's first). Writes ``<out-dir>/probe_his_stream.json`` and prints a summary. A probe,
not a verdict: the league judges the change.
"""

from __future__ import annotations

import argparse
import functools
import json
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

print = functools.partial(print, flush=True)  # noqa: A001


def _hold_view(row: Any, lives: int = 150) -> dict[str, Any]:
    from bloonsim.decision_core.rules import expected_leak
    from bloonsim.lab.store import thaw

    h = thaw(row, json_safe=True) if row is not None else {}
    per = h.get("per_threat") or {}
    try:
        el = round(expected_leak(h, lives=int(lives)), 3) if h else None
    except Exception as e:  # noqa: BLE001 - reported, not fatal
        el = f"{type(e).__name__}: {e}"
    return {"p_death_expected": h.get("p_death_expected"), "e_lives_lost": h.get("e_lives_lost"),
            "core_expected_leak": el,
            "p_death_natural": h.get("p_death_natural"),
            "natural_fork_lost": (h.get("natural_lives_lost") or {}).get("fork"),
            "threat_fork_lost": sorted((k, v.get("lives_lost")) for k, v in per.items()),
            "passes_p1": h.get("passes_p1"), "his_stream": h.get("his_stream")}


class _Counter:
    """Per fork job (``fork.pool.run_job``): rollout ``step`` calls, ticks stepped, ``submit`` calls, the fork's
    ticks (``ticks`` of its record). Patches ``Rollout.step`` / ``Rollout.submit`` and ``pool.run_job`` while on."""

    def __init__(self) -> None:
        self.jobs: list[dict[str, Any]] = []
        self.cur: dict[str, Any] | None = None

    def __enter__(self) -> "_Counter":
        from bloonsim.fast import rollout as RO
        from bloonsim.fork import pool as PL

        self._RO, self._PL = RO, PL
        self._step, self._submit, self._run_job = RO.Rollout.step, RO.Rollout.submit, PL.run_job
        c = self

        def step(r: Any, n: int = 1, *, stop: Any = None) -> Any:
            t0 = int(r.tick)
            out = c._step(r, n, stop=stop)
            if c.cur is not None:
                c.cur["steps"] += 1
                c.cur["step_ticks"] += int(r.tick) - t0
            return out

        def submit(r: Any, player: int, action: Any, at_tick: Any = None) -> Any:
            if c.cur is not None:
                c.cur["submits"] += 1
            return c._submit(r, player, action, at_tick)

        def run_job(forker: Any, job: Any) -> Any:
            c.cur = {"key": str(getattr(job, "set_key", "")), "steps": 0, "step_ticks": 0, "submits": 0}
            rec = c._run_job(forker, job)
            c.cur["fork_ticks"] = int(getattr(rec, "ticks", 0) or 0)
            c.jobs.append(c.cur)
            c.cur = None
            return rec

        RO.Rollout.step, RO.Rollout.submit, PL.run_job = step, submit, run_job
        return self

    def __exit__(self, *exc: Any) -> None:
        self._RO.Rollout.step, self._RO.Rollout.submit, self._PL.run_job = self._step, self._submit, self._run_job

    def summary(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for kind in ("natural", "threat"):
            js = [j for j in self.jobs if j["key"].endswith("|natural") == (kind == "natural")]
            n = max(1, len(js))
            out[kind] = {"forks": len(js), **{k: round(sum(j[k] for j in js) / n, 1)
                                              for k in ("steps", "step_ticks", "submits", "fork_ticks")}}
        return out


def _recompute(cap: dict[str, Any], window: int, hold_only: bool, count: bool = False,
               extra_kw: dict[str, Any] | None = None) -> dict[str, Any]:
    from bloonsim.fork.pool import InProcessExecutor
    from bloonsim.lab.defence import DefenceLab
    from bloonsim.lab.scheduler import LabScheduler
    from bloonsim.lab.store import TableStore

    if count:
        with _Counter() as c:
            out = _recompute(cap, window, hold_only, False, extra_kw)
        out["counts"] = c.summary()
        return out
    store = TableStore()
    sch = LabScheduler(InProcessExecutor(strict=False), store)
    kw = dict(cap["lab_kw"], his_stream_window_ticks=int(window), **dict(extra_kw or {}))
    if hold_only:
        kw["max_answers"] = 1
    lab = DefenceLab(cap["gd"], store, sch, **kw)
    t0 = time.perf_counter()
    extra = () if hold_only else cap["extra_answers"]
    lab.refresh(cap["state"], cap["me"], cap["tick"], cap["eco_rows"], loadout=cap["loadout"],
                his_loadout=cap["his_loadout"], extra_answers=extra, bad_spots=cap["bad_spots"],
                his_sends=cap["his_sends"])
    summ = lab.run_until_idle(timeout_s=1800.0)
    wall = time.perf_counter() - t0
    out = _hold_view(store.latest().row("answer", "hold"), int(cap["state"].players[cap["me"]].lives))
    out.update(window=int(window), wall_s=round(wall, 3), hold_s=summ.get("hold_s"), forks=summ.get("forks"),
               answers=summ.get("answers"), answers_done=summ.get("answers_done"),
               sched=dict(sch.stats()))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--fid", default=None)
    ap.add_argument("--tier", default="fast")
    ap.add_argument("--out-dir", default=str(ROOT / "tmp_check"))
    ap.add_argument("--roots", type=int, default=3)
    ap.add_argument("--hold-only", action="store_true")
    ap.add_argument("--ticks", default=None, help="comma list: recompute the captured roots at these ticks instead")
    ap.add_argument("--count", default=None, help="comma list of root ticks whose forks are counted (steps, ticks, "
                                                  "submits per fork; stream on and off)")
    ap.add_argument("--lab-kw", default=None, help='JSON: extra DefenceLab arguments for the stream-on recompute and '
                                                   'its counted run (e.g. {"his_stream_retry_ticks": 1})')
    a = ap.parse_args(argv)
    ticks = {int(x) for x in a.ticks.split(",")} if a.ticks else None
    count = {int(x) for x in a.count.split(",")} if a.count else set()
    on_kw = json.loads(a.lab_kw) if a.lab_kw else {}

    from bloonsim.lab import defence as D
    from bloonsim.league import game as G
    from bloonsim.league import pool as P
    from bloonsim.league import row as R

    out_dir = Path(a.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    pool = P.load_pool()
    fid = a.fid or P.schedule(pool)[0]["fid"]
    fixture = dict(P.fixture(pool, fid))
    fixture["dataset"] = (pool.get("dataset") or {}).get("path")
    fixture["opp_kind"] = R.opp_kind_of_fixture(fixture)
    fixture.setdefault("seat", R.seat_of_fid(fid))

    caps: list[dict[str, Any]] = []
    rows: list[dict[str, Any]] = []
    gens: list[dict[str, Any]] = []
    orig_refresh = D.DefenceLab.refresh
    orig_write = R.ForecastSink.write

    def refresh(self: Any, state: Any, me: int, tick: int, eco_rows: Any = None, *, loadout: Any,
                his_loadout: Any = None, extra_answers: Any = (), bad_spots: Any = (), his_sends: Any = ()) -> Any:
        out = orig_refresh(self, state, me, tick, eco_rows, loadout=loadout, his_loadout=his_loadout,
                           extra_answers=extra_answers, bad_spots=bad_spots, his_sends=his_sends)
        hs = out.get("his_stream") or {}
        gens.append({"tick": int(tick), "round": out.get("round"), "his_stream": hs, "answers": out.get("answers")})
        if int(hs.get("sends") or 0) > 0 and len(caps) < 40:
            caps.append({"gd": self.gd, "state": state, "me": int(me), "tick": int(tick), "eco_rows": eco_rows,
                         "loadout": tuple(loadout), "his_loadout": his_loadout, "extra_answers": tuple(extra_answers),
                         "bad_spots": tuple(bad_spots), "his_sends": tuple(his_sends), "round": out.get("round"),
                         "his_stream": hs, "window": int(self.his_stream_window_ticks),
                         "lab_kw": {"calibration": self.calib, "p_floor": self.p_floor, "horizons": self.horizons,
                                    "max_threats": self.max_threats, "max_answers": self.max_answers,
                                    "self_policy": self.self_policy, "fork_mode": self.fork_mode,
                                    "inherit_eps": self.inherit_eps, "validate_answers": self.validate_answers,
                                    "calib_family": self.calib_family, "seed": self.seed,
                                    "inherit_on_fail": self.inherit_on_fail,
                                    "dead_fork_is_death": self.dead_fork_is_death,
                                    **{k: getattr(self, k) for k in ("his_stream_retry_ticks",)
                                       if hasattr(self, k)}}})
        return out

    def write(self: Any, record: dict[str, Any]) -> None:
        if record.get("type") == "tables":
            h = record.get("hold") or {}
            hs = h.get("his_stream") or {}
            if int(hs.get("sends") or 0) > 0:
                rows.append({"tick": record.get("tick"), "round": record.get("round"),
                             "hold_base_tick": h.get("base_tick"), "p_death_expected": h.get("p_death_expected"),
                             "e_lives_lost": h.get("e_lives_lost"),
                             "natural_fork_lost": (h.get("natural_lives_lost") or {}).get("fork"),
                             "his_stream": hs, "decision": (record.get("decision") or {}).get("id")})
        orig_write(self, record)

    D.DefenceLab.refresh = refresh  # type: ignore[method-assign]
    R.ForecastSink.write = write  # type: ignore[method-assign]
    version = G.worktree_version("tables")
    print(f"game {fid} tier {a.tier} version {version['id']}")
    t0 = time.perf_counter()
    try:
        grow = G.run_game(fixture, version, a.tier, out_dir / "logs")
    finally:
        D.DefenceLab.refresh = orig_refresh  # type: ignore[method-assign]
        R.ForecastSink.write = orig_write  # type: ignore[method-assign]
    print(f"game: {grow.get('result')} ({grow.get('reason')}) round {grow.get('end_round')} lives {grow.get('lives')} "
          f"forks {grow.get('forks')} wall {round(time.perf_counter() - t0, 1)} s crash {bool(grow.get('crash'))}")
    if grow.get("crash"):
        print(str(grow["crash"])[-1500:])
    n_on = sum(1 for g in gens if int((g["his_stream"] or {}).get("sends") or 0) > 0)
    print(f"DefenceLab generations: {len(gens)}, with a stream: {n_on}; decision rows whose hold replayed a stream: "
          f"{len(rows)}")
    for r in rows[:12]:
        hs = r["his_stream"]
        print(f"  decision t{r['tick']} r{r['round']} hold t{r['hold_base_tick']}: P(death) {r['p_death_expected']} "
              f"e_leak {r['e_lives_lost']} natural fork lost {r['natural_fork_lost']} | stream {hs.get('sends')} "
              f"sends ${hs.get('cost')} (seen {hs.get('seen')}, illegal {hs.get('illegal')}, span "
              f"{hs.get('span_ticks')}) -> {r['decision']}")

    # spread the recomputed roots over the game (first, middle, last of the captured roots)
    pick: list[dict[str, Any]] = []
    if caps and ticks is not None:
        pick = [c for c in caps if c["tick"] in ticks]
    elif caps:
        k = max(1, int(a.roots))
        idx = sorted({round(i * (len(caps) - 1) / max(1, k - 1)) for i in range(k)}) if k > 1 else [0]
        pick = [caps[i] for i in idx]
    res: list[dict[str, Any]] = []
    for cap in pick:
        on = _recompute(cap, int(cap["window"]), a.hold_only, extra_kw=on_kw)
        off = _recompute(cap, 0, a.hold_only)
        if cap["tick"] in count:
            for tag, w, kw in (("on", int(cap["window"]), on_kw), ("off", 0, {})):
                cnt = _recompute(cap, w, a.hold_only, True, kw)["counts"]
                print(f"  counts {tag}: {cnt}")
                (on if tag == "on" else off)["counts"] = cnt
        res.append({"tick": cap["tick"], "round": cap["round"], "his_stream_in_game": cap["his_stream"],
                    "on": on, "off": off})
        print(f"root t{cap['tick']} r{cap['round']} stream {on.get('his_stream')}")
        for tag, v in (("on ", on), ("off", off)):
            print(f"  {tag} W={v['window']}: hold P(death) {v['p_death_expected']} e_leak {v['e_lives_lost']} "
                  f"core expected_leak {v['core_expected_leak']} "
                  f"natural P(death) {v['p_death_natural']} natural fork lost {v['natural_fork_lost']} | threat forks "
                  f"lost {[x[1] for x in v['threat_fork_lost']]} | wall {v['wall_s']} s hold {v['hold_s']} s forks "
                  f"{v['forks']} answers {v['answers_done']}/{v['answers']}")
        if on["wall_s"] and off["wall_s"]:
            print(f"  wall on/off {on['wall_s'] / max(1e-9, off['wall_s']):.2f}x")
    f = out_dir / "probe_his_stream.json"
    f.write_text(json.dumps({"fid": fid, "game": {k: grow.get(k) for k in ("result", "reason", "end_round", "lives",
                                                                          "forks", "wall_s", "crash")},
                             "generations": gens, "decision_rows": rows, "recomputed": res}, indent=1, default=str),
                 encoding="utf-8")
    print(f"-> {f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
