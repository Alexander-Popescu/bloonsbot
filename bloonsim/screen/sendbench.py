"""Synthetic validation of the screen's send inference (``screen.sends``) against the engine's own field.  [IO]

A headless match runs with natural rounds as usual; the opponent (player 1, every set unlocked, unlimited cash)
sends a fixed random schedule of grouped and spaced sets of every type to us (player 0), alone and in back-to-back
bursts, over the natural rounds. Each frame (``ticks_per_frame`` ticks apart: 6 = 10 Hz at 1x, 12 = 2x / a dropped
frame) is drawn by the synthetic renderer with the real art, degraded, and read by the full ``StateEstimator``
(HUD, both fields, tracking, send inference). The engine's ``Observation.own_field_sends`` of the same tick is the
truth. Scores (docs/io/README.md "Send inference"):

* per true wave: detected (an emitted wave of its bloon type, first tick within ``match_ticks``), bloonset right,
  ``first_tick`` error (estimate - engine), delay from the engine's first spawn to the observation that lists it
  ``new``;
* false waves: emitted waves matching no true wave (natural bloons, children or misreads taken for a send);
* layout: every entry has the engine's types, ``new`` exactly once per emitted wave.
"""

from __future__ import annotations

import time
from typing import Any

import numpy as np

#: (bloonset, camo, regrow) pool of the opponent's sends: grouped and spaced sets of every type
SEND_POOL = (
    ("RedGroup1", False, False), ("BlueSpaced1", False, False), ("BlueGroup1", True, False),
    ("PinkSpaced1", False, False), ("GreenGroup1", False, True), ("BlackSpaced1", False, False),
    ("YellowGroup1", False, False), ("WhiteSpaced1", False, False), ("PinkGroup1", False, False),
    ("LeadSpaced1", False, False), ("WhiteGroup1", False, False), ("ZebraSpaced1", False, False),
    ("BlackGroup1", False, False), ("RainbowSpaced1", False, False), ("ZebraGroup1", False, False),
    ("RainbowGroup1", False, False), ("LeadGroup1", False, False), ("CeramicSpaced1", False, False),
    ("CeramicGroup1", False, False), ("MOABSpaced1", False, False), ("MOABGroup1", False, False),
    ("BFBSpaced1", False, False), ("RainbowGroup1", True, False), ("CeramicGroup1", False, True),
)


def send_schedule(n_ticks: int, seed: int, *, mean_gap_s: float = 5.0, burst_p: float = 0.3) -> list[tuple[int, str,
                                                                                                         bool, bool]]:
    """``(tick offset, bloonset, camo, regrow)``: a send every ~``mean_gap_s`` (exponential gaps, at least 1 s), and
    with probability ``burst_p`` two or three at once (queued back to back)."""
    rng = np.random.default_rng(seed)
    out: list[tuple[int, str, bool, bool]] = []
    t = int(rng.integers(30, 240))
    while t < n_ticks:
        k = 1 if rng.random() >= burst_p else int(rng.integers(2, 4))
        for _ in range(k):
            out.append((t,) + SEND_POOL[int(rng.integers(0, len(SEND_POOL)))])
        t += max(60, int(rng.exponential(mean_gap_s * 60.0)))
    return out


def build_send_match(gd: Any, map_name: str, seed: int, start_round: int, lead_ticks: int = 150) -> Any:
    """A match with a few towers per side, both players' lives effectively infinite, the opponent with unlimited cash
    and every set unlocked; advanced headless to ``lead_ticks`` before round ``start_round`` starts (the matches are
    deterministic: a first pass finds that tick)."""
    from bloonsim.match.events import EventKind

    m = _new_send_match(gd, map_name, seed)
    target = max(1, int(start_round))
    while m.state.round.current < target and m.state.tick < 60 * 60 * 40:
        m.step(30)
    start = next((int(e.tick) for e in m.state.events.events if e.kind is EventKind.ROUND_STARTED
                  and int(e.data.get("round", -1)) == target), int(m.state.tick))
    m = _new_send_match(gd, map_name, seed)
    m.step(max(0, start - lead_ticks - int(m.state.tick)))
    for p in m.state.players:
        p.cash, p.lives = 1e7, 10_000_000
    return m


def _new_send_match(gd: Any, map_name: str, seed: int) -> Any:
    from bloonsim.match.actions import PlaceTower, UpgradeTower
    from bloonsim.match.config import Loadout, MatchConfig, VisibilityConfig
    from bloonsim.match.match import Match
    from bloonsim.screen.synth import free_spots

    lo = (("DartMonkey", "TackTower", "BananaFarm"), ("NinjaMonkey", "BombTower", "IceTower"))
    cfg = MatchConfig(map_name=map_name, loadouts=(Loadout(lo[0]), Loadout(lo[1])), seed=seed,
                      visibility=(VisibilityConfig.full(), VisibilityConfig.full()))
    m = Match.new(cfg, gd)
    for p in m.state.players:
        p.cash, p.lives = 1e7, 10_000_000
    m.state.players[1].send_unlock_reducers = 100
    for i in (0, 1):
        side = m.state.sides[i].map_side
        for k, (x, y) in enumerate(free_spots(gd, map_name, side, "DartMonkey", 3, seed=seed + i, min_gap=40,
                                              margin=30)):
            m.submit(i, [PlaceTower(lo[i][0], x, y)])
    m.step(2)
    for i in (0, 1):
        for tid in list(m.state.sides[i].towers):
            m.submit(i, [UpgradeTower(tid, 0)])
    m.step(1)
    return m


def match_waves(truth: list[dict], est: list[dict], match_ticks: int = 90) -> tuple[list[tuple[dict, dict | None]],
                                                                                    list[dict]]:
    """One-to-one: each true wave (in first-tick order) takes the closest unused estimated wave of its bloon type
    within ``match_ticks``. Returns (pairs, unmatched estimated waves)."""
    used: set[int] = set()
    pairs: list[tuple[dict, dict | None]] = []
    for tw in sorted(truth, key=lambda w: w["first_tick"]):
        best = None
        for j, ew in enumerate(est):
            if j in used or ew["bloon"] != tw["bloon"]:
                continue
            d = abs(ew["first_tick"] - tw["first_tick"])
            if d <= match_ticks and (best is None or d < abs(est[best]["first_tick"] - tw["first_tick"])):
                best = j
        if best is not None:
            used.add(best)
        pairs.append((tw, est[best] if best is not None else None))
    return pairs, [ew for j, ew in enumerate(est) if j not in used]


#: sets that differ only in the first-spawn delay (one bloon each): indistinguishable unless queued back to back
def equivalent_sets(gd: Any) -> dict[str, str]:
    from bloonsim.screen.sends import send_families

    out: dict[str, str] = {}
    for b, fam in send_families(gd).items():
        ones = [si.name for si in fam if si.quantity == 1]
        if len(ones) > 1:
            for n in ones:
                out[n] = "|".join(sorted(ones))
    return out


def run_send_bench(gd: Any, map_name: str = "the_rift", *, start_round: int = 6, frames: int = 600,
                   ticks_per_frame: int = 6, seed: int = 11, scale: float = 1.3, noise: float = 4.0,
                   jitter_s: float = 0.004, parallel: bool | str = False, mean_gap_s: float = 5.0,
                   progress: Any = None, on_frame: Any = None, boosts: int = 0,
                   schedule: list[tuple[int, str, bool, bool]] | None = None) -> dict:
    """Run the comparison; returns the summary plus the per-wave rows. ``on_frame(engine_obs, estimate,
    estimator)`` is called after every frame (the live Observation is ``estimate.observation``). ``boosts``: the
    opponent activates Bloon Boost this many times, evenly spread (sent bloons x1.2 speed for 12 s); waves that spawn
    under it are scored apart (``boosted``). ``schedule``: ``(tick offset, bloonset, camo, regrow)`` sends instead of
    the random ``send_schedule``."""
    from bloonsim.match.events import EventKind
    from bloonsim.screen.calibrate import calibrate
    from bloonsim.screen.estimator import StateEstimator
    from bloonsim.screen.layout import sim_ui_layout
    from bloonsim.screen.sends import summarize
    from bloonsim.screen.synth import SIM_UI_OCCLUDERS, Degrade, SimUiRenderer, embed

    m = build_send_match(gd, map_name, seed, start_round)
    rend = SimUiRenderer(map_name, gd=gd)
    rng = np.random.default_rng(seed + 1)
    tick0 = int(m.state.tick)
    round0 = int(m.state.round.current)
    sched = sorted(schedule) if schedule is not None else send_schedule(frames * ticks_per_frame, seed,
                                                                         mean_gap_s=mean_gap_s)
    from bloonsim.match.actions import SendBloons

    def frame(i: int, obs: Any) -> np.ndarray:
        f, _geo = embed(rend.render(obs), Degrade(scale, (17, 33), (9, 9), noise=noise, seed=seed + i))
        return f

    obs0 = m.observe(0)
    cal = calibrate(frame(0, obs0), map_name, sim_ui_layout(), my_map_side=m.state.sides[0].map_side)
    est = StateEstimator(gd, cal, m.state.players[0].loadout.towers, start_t=0.0, field_occluders=list(SIM_UI_OCCLUDERS),
                         parallel=parallel)
    from bloonsim.match.actions import PlaceTower, UpgradeTower

    for t in m.state.sides[0].towers.values():  # a real bot knows its own towers
        tid = est.note_action(PlaceTower(t.type_name, float(t.x), float(t.y)), 0.0)
        for _ in range(t.p1):
            est.note_action(UpgradeTower(tid, 0), 0.0)
        for _ in range(t.p2):
            est.note_action(UpgradeTower(tid, 1), 0.0)
    est.cash.value = None
    if est.sends is not None:
        est.sends.history = []  # keep forgotten track records for the miss diagnostics
    truth: list[dict] = []
    emitted: list[dict] = []
    layout_errors: list[str] = []
    new_ids: dict[tuple[int, str], int] = {}
    rounds_started = 0
    true_starts: dict[int, int] = {}
    k = 0
    lat: list[float] = []
    t_wall = time.perf_counter()
    last_ev = len(m.state.events.events)
    from bloonsim.match.actions import ActivatePower

    n_ticks = frames * ticks_per_frame
    boost_at = [int((j + 0.5) * n_ticks / boosts) for j in range(boosts)] if boosts else []
    boost_windows: list[tuple[int, int]] = []
    for i in range(frames):
        tick_from = int(m.state.tick) - tick0
        while k < len(sched) and sched[k][0] < tick_from + ticks_per_frame:
            _t, bs, camo, regrow = sched[k]
            m.submit(1, [SendBloons(bs, camo=camo, regrow=regrow)])
            k += 1
        if boost_at and boost_at[0] < tick_from + ticks_per_frame:
            boost_at.pop(0)
            m.submit(1, [ActivatePower("BloonPower_Boost")])
        m.step(ticks_per_frame)
        evs = m.state.events.events
        for e in evs[last_ev:]:
            if e.kind is EventKind.ROUND_STARTED:
                rounds_started += 1
                true_starts[int(e.data.get("round", -1))] = int(e.tick)
            elif e.kind is EventKind.POWER_ACTIVATED and e.player == 1 and "Bloon" in str(e.data.get("power", "")):
                boost_windows.append((int(e.tick), int(e.tick) + 12 * 60 + 2))
        last_ev = len(evs)
        obs = m.observe(0)
        for e in obs.own_field_sends:
            if e[5]:
                truth.append({"first_tick": int(e[0]), "bloonset": e[1], "bloon": e[2], "quantity": int(e[4]),
                              "obs_tick": int(obs.tick),
                              "boosted": any(a <= int(e[0]) < b for a, b in boost_windows)})
        c0 = time.perf_counter()
        t_game = float(m.state.tick) / 60.0 + float(rng.normal(0.0, jitter_s))
        es = est.update(frame(i + 1, obs), t_game)
        lat.append(time.perf_counter() - c0)
        o = es.observation
        for e in o.own_field_sends:
            if (len(e) != 6 or not isinstance(e[0], int) or not isinstance(e[1], str) or not isinstance(e[2], str)
                    or not isinstance(e[3], int) or not isinstance(e[4], int) or not isinstance(e[5], bool)
                    or not 1 <= e[3] <= e[4]):
                layout_errors.append(f"bad entry {e!r} at {o.tick}")
            key = (int(e[0]), e[1])
            if e[5]:
                if key in new_ids:
                    layout_errors.append(f"wave {key} listed new twice")
                new_ids[key] = int(o.tick)
                emitted.append({"first_tick": int(e[0]), "bloonset": e[1], "bloon": e[2], "quantity": int(e[4]),
                                "obs_tick": int(o.tick)})
            elif key not in new_ids:
                layout_errors.append(f"wave {key} listed before it was new")
        if on_frame is not None:
            on_frame(obs, es, est)
        if progress is not None and (i + 1) % 100 == 0:
            progress(f"frame {i + 1}/{frames} tick {m.state.tick} round {m.state.round.current} truth {len(truth)} "
                     f"emitted {len(emitted)} {np.mean(lat[-100:]) * 1000:.0f} ms/frame")
    wall = time.perf_counter() - t_wall
    inf = est.sends
    est.close()
    # waves whose engine first spawn is too late in the run to be visible by its end are not scored
    end_tick = int(m.state.tick)
    vis = {b: inf.vis_lat(b) for b in {w["bloon"] for w in truth}}
    scored = [w for w in truth if w["first_tick"] + vis[w["bloon"]] + 30 < end_tick]
    pairs, false = match_waves(scored, emitted)
    _late, false = match_waves([w for w in truth if w not in scored], false)  # true waves seen late: not false
    false = [w for w in false if w["first_tick"] + 30 < end_tick]
    res = summarize_bench(gd, pairs, false, truth, emitted, layout_errors, rounds_started=rounds_started,
                          frames=frames, ticks_per_frame=ticks_per_frame, map_name=map_name, wall_s=wall,
                          frame_ms=float(np.mean(lat) * 1000) if lat else 0.0, start_round=start_round,
                          diag=summarize(inf.waves))
    # round start: engine tick vs the inference's estimate (HUD read window refined by the natural schedule)
    res["round_start_err"] = {r: (inf.round_starts.get(r) - t if inf.round_starts.get(r) is not None else None)
                              for r, t in sorted(true_starts.items())}
    res["start"] = {"tick": tick0, "round": round0, "end_tick": end_tick, "end_round": int(m.state.round.current)}
    # for every missed or badly timed true wave: what the inference saw of that bloon type around it
    diag_miss = []
    for r in res["rows"]:
        if r["detected"] and r.get("set_ok_eq") and abs(r.get("err", 0)) <= 6:
            continue
        b = gd.send(r["truth"]).bloon
        f = r["first_tick"]
        sp = [(s.tick, s.track_id, "N" if s.natural else ("n" if s.near_natural else "s"))
              for s in inf.spawns if s.bloon == b and f - 60 <= s.tick <= f + 400]
        tr = [(t.id, t.status, t.obs[0][0], round(t.obs[0][1], 1), len(t.obs),
               None if inf._motion(t) is None else tuple(round(x, 2) for x in inf._motion(t)))
              for t in [*inf.history, *inf.tracks.values()] if t.bloon == b and f - 30 <= t.obs[0][0] <= f + 500]
        diag_miss.append({"truth": r["truth"], "first": f, "row": {k: r.get(k) for k in ("est", "err", "delay")},
                          "spawns": sp, "tracks": tr[:20]})
    res["diag_miss"] = diag_miss
    # for every false wave: the tracks behind it
    allt = {t.id: t for t in [*inf.history, *inf.tracks.values()]}
    diag_false = []
    for fw in res["false"]:
        w = next((x for x in inf.waves if x.emitted_tick is not None and x.first_tick == fw["first_tick"]
                  and x.bloonset == fw["bloonset"]), None)
        if w is None:
            continue
        diag_false.append({"wave": fw, "spawns": [
            (sp.tick, sp.track_id, sp.route, [(t, round(d, 1)) for t, d in allt[sp.track_id].obs[:6]]
             if sp.track_id in allt else None) for sp in w.spawns]})
    res["diag_false"] = diag_false
    nat = [s for s in inf.spawns if s.natural]
    res["spawns"] = {"seen": len(inf.spawns), "natural": len(nat),
                     "near_natural_unemitted": sum(1 for w in inf.waves if w.emitted_tick is None and w.near_natural)}
    return res


def summarize_bench(gd: Any, pairs: list, false: list, truth: list, emitted: list, layout_errors: list, *,
                    rounds_started: int, frames: int, ticks_per_frame: int, map_name: str, wall_s: float,
                    frame_ms: float, start_round: int, diag: list | None = None) -> dict:
    eq = equivalent_sets(gd)
    cost = {d.name: float(d.cost) for d in gd.sends}
    rows = []
    for tw, ew in pairs:
        r = {"truth": tw["bloonset"], "first_tick": tw["first_tick"], "cost": cost.get(tw["bloonset"], 0.0),
             "detected": ew is not None, "boosted": bool(tw.get("boosted", False))}
        if ew is not None:
            r.update(est=ew["bloonset"], set_ok=ew["bloonset"] == tw["bloonset"],
                     set_ok_eq=ew["bloonset"] == tw["bloonset"] or eq.get(ew["bloonset"]) == eq.get(tw["bloonset"],
                                                                                                     "-"),
                     err=ew["first_tick"] - tw["first_tick"], delay=ew["obs_tick"] - tw["first_tick"],
                     engine_delay=tw["obs_tick"] - tw["first_tick"])
        rows.append(r)

    def stats(sel: list[dict]) -> dict:
        det = [r for r in sel if r["detected"]]
        errs = np.array([abs(r["err"]) for r in det]) if det else np.array([0])
        dl = np.array([r["delay"] for r in det]) if det else np.array([0])
        return {"waves": len(sel), "detected": round(len(det) / len(sel), 3) if sel else None,
                "set_acc": round(sum(r["set_ok"] for r in det) / len(det), 3) if det else None,
                "set_acc_eq": round(sum(r["set_ok_eq"] for r in det) / len(det), 3) if det else None,
                "abs_err_p50": float(np.percentile(errs, 50)), "abs_err_p90": float(np.percentile(errs, 90)),
                "abs_err_max": float(errs.max()),
                "err_mean": round(float(np.mean([r["err"] for r in det])), 2) if det else None,
                "delay_p50": float(np.percentile(dl, 50)), "delay_p90": float(np.percentile(dl, 90))}

    by_type: dict[str, dict] = {}
    for b in sorted({gd.send(r["truth"]).bloon for r in rows}):
        by_type[b] = stats([r for r in rows if gd.send(r["truth"]).bloon == b])
    rounds = max(1, rounds_started)
    return {
        "map": map_name, "start_round": start_round, "frames": frames, "ticks_per_frame": ticks_per_frame,
        "rounds_started": rounds_started, "truth_waves": len(truth), "scored_waves": len(pairs),
        "emitted_waves": len(emitted),
        "all": stats(rows), "cost_ge_250": stats([r for r in rows if r["cost"] >= 250]),
        "boosted": stats([r for r in rows if r["boosted"]]) if any(r["boosted"] for r in rows) else None,
        "by_type": by_type,
        "false_waves": len(false), "false_per_10_rounds": round(10.0 * len(false) / rounds, 2),
        "false": false[:30], "layout_errors": layout_errors[:20],
        "wall_s": round(wall_s, 1), "frame_ms": round(frame_ms, 1), "rows": rows, "diag": (diag or [])[-80:],
    }


def main(argv: list[str] | None = None) -> int:
    import argparse
    import json

    from bloonsim.data.gamedata import load_game_data
    from bloonsim.screen.synth import ensure_pygame

    ap = argparse.ArgumentParser(prog="python -m bloonsim.screen.sendbench")
    ap.add_argument("--map", default="the_rift")
    ap.add_argument("--start-round", type=int, default=6)
    ap.add_argument("--frames", type=int, default=600)
    ap.add_argument("--tpf", type=int, default=6, help="ticks per frame (6 = 1x at 10 Hz, 12 = 2x)")
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--gap", type=float, default=5.0, help="mean seconds between sends")
    ap.add_argument("--boosts", type=int, default=0, help="opponent Bloon Boost activations, evenly spread")
    ap.add_argument("--out", default=None, help="JSON file for the full result")
    a = ap.parse_args(argv)
    ensure_pygame()
    gd = load_game_data()
    res = run_send_bench(gd, a.map, start_round=a.start_round, frames=a.frames, ticks_per_frame=a.tpf, seed=a.seed,
                         mean_gap_s=a.gap, boosts=a.boosts, progress=lambda s: print(s, flush=True))
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump(res, fh, indent=1)
    short = {k: v for k, v in res.items() if k not in ("rows", "diag", "false", "diag_miss", "diag_false")}
    print(json.dumps(short, indent=1))
    print("false waves:", json.dumps(res["false"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
