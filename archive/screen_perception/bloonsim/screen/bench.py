"""Synthetic benchmark: a real bloonsim match drawn with the real art, degraded, read back by the estimator.  [IO]

Scenario (``build_match``): a match on ``map_name`` with towers on both sides (random upgrades), the round forced
to ``SCENARIO_ROUND`` (every send unlocked) and a rotation of sends on both sides covering every bloon type:
grouped sends (heavily overlapping bloons) and spaced ones, camo / regrow / camo+regrow variants, Ceramic damage
bands, MOAB / BFB / ZOMG with their damage stages (the towers damage them), bloons entering at the path start and
leaking at the path end (lives are effectively infinite). BTD Battles 1 has no fortified bloons (no such art or
property in v6.24 data), so there is no fortified variant to test.

Frames: ``frames`` at 10 Hz of game time (6 ticks per frame, in bursts of ``BURST`` frames ``BURST_GAP`` ticks
apart), then ``fast_frames`` at 2x (12 ticks per frame: a Bloon Boost, or a dropped frame), which stresses the
tracker. Degradation: ``scale`` bilinear, an offset in a larger window, Gaussian noise ``noise``.

Scores (docs/io/README.md "Accuracy"):

* **detections** per frame against the drawn Observation, two protocols:
  ``strict`` -- every bloon whose centre is visible (not under props layers >= 4 or HUD overlays) is truth;
  ``visible`` -- every bloon with some of its silhouette on screen is truth (also when its centre is off-field or
  under an overlay), and those with less than ``min_visible`` of it visible (stacked under others in a grouped
  send, mostly outside the field) are don't-care: neither a miss nor, when detected, a false positive (Caltech /
  CityPersons protocol for heavily occluded objects). Recall, precision, type and variant (type + camo + regrow) accuracy,
  position error; per type; for bloons at the path ends (entering or leaving the field, partly outside it: recall
  only); at 1x and at 2x speed.
* **observation**: the same scores for the estimator's tracked Observation (what the decision layer consumes).
* HUD numbers, opponent towers, calibration error, latency per frame and per stage.
"""

from __future__ import annotations

import time
from typing import Any

import numpy as np

SCENARIO_ROUND = 24
#: the headline protocol counts bloons at least this visible (Caltech / CityPersons "reasonable": occlusion up to
#: 35 %); less visible ones are don't-care there and reported per visibility band (``recall_by_visibility``)
MIN_VISIBLE = 0.65
VIS_BUCKETS = ((0.0, 0.3), (0.3, 0.5), (0.5, 0.65), (0.65, 0.8), (0.8, 1.01))
#: (send, camo, regrow) rotation; MOAB-class sends take no modifiers
SEND_ROTATION = (
    ("MOABSpaced1", False, False), ("ZebraGroup1", True, False), ("CeramicGroup1", False, True),
    ("YellowGroup1", False, False), ("GreenGroup1", True, True), ("BFBSpaced1", False, False),
    ("WhiteGroup1", False, False), ("RainbowGroup1", False, True), ("PinkGroup1", True, False),
    ("BlackGroup1", False, True), ("ZOMGSpaced1", False, False), ("LeadGroup1", False, False),
    ("CeramicSpaced1", True, False), ("BlueGroup1", False, False), ("RedGroup1", True, True),
    ("RainbowSpaced1", True, False), ("YellowGroup1", False, True), ("PinkGroup1", False, False),
)
#: 1x frames come in bursts of BURST consecutive frames (10 Hz), BURST_GAP ticks apart, so that the frame set
#: covers more of the match than a few seconds
BURST = 10
BURST_GAP = 180


def _loadavg() -> float:
    import os

    try:
        return float(os.getloadavg()[0])
    except (AttributeError, OSError):
        return 0.0


def build_match(gd: Any, map_name: str = "park", seed: int = 3, sends: int = 8) -> Any:
    from bloonsim.match.actions import PlaceTower, SendBloons, UpgradeTower
    from bloonsim.match.config import Loadout, MatchConfig, VisibilityConfig
    from bloonsim.match.match import Match
    from bloonsim.screen.synth import free_spots

    lo = (("DartMonkey", "TackTower", "BananaFarm"), ("NinjaMonkey", "BombTower", "IceTower"))
    cfg = MatchConfig(map_name=map_name, loadouts=(Loadout(lo[0]), Loadout(lo[1])), seed=seed,
                      visibility=(VisibilityConfig.full(), VisibilityConfig.full()))
    m = Match.new(cfg, gd)
    for p in m.state.players:
        p.cash, p.lives = 1e6, 100000
    sides = [m.state.sides[i].map_side for i in (0, 1)]
    for i in (0, 1):
        spots = free_spots(gd, map_name, sides[i], "DartMonkey", 5, seed=seed + i, min_gap=36, margin=24)
        for k, (x, y) in enumerate(spots):
            m.submit(i, [PlaceTower(lo[i][k % 3], x, y)])
    m.step(2)
    rng = np.random.default_rng(seed)
    for i in (0, 1):
        for tid in list(m.state.sides[i].towers):
            for _ in range(int(rng.integers(0, 4))):
                m.submit(i, [UpgradeTower(tid, int(rng.integers(0, 2)))])
    m.step(60 * 25)
    n = len(SEND_ROTATION)
    for k in range(sends):
        m.state.round.current = max(m.state.round.current, SCENARIO_ROUND)
        for sd in m.state.sides:
            sd.round.round = max(sd.round.round, SCENARIO_ROUND)
        for player, off in ((1, 0), (0, 5)):
            s, camo, regrow = SEND_ROTATION[(k + off + seed) % n]
            m.submit(player, [SendBloons(s, camo=camo, regrow=regrow)])
        m.step(55)
    return m


class _Scores:
    """Detection scores split by protocol and subset."""

    def __init__(self) -> None:
        from bloonsim.screen.evaluate import DetectionScore

        self.new = DetectionScore
        self.s: dict[str, Any] = {}

    def add(self, key: str, sc: Any) -> None:
        self.s.setdefault(key, self.new()).add(sc)

    def summary(self, key: str) -> dict:
        b = self.s.get(key) or self.new()
        return {"truth": b.truth, "recall": round(b.recall, 3), "precision": round(b.precision, 3),
                "type_acc": round(b.type_accuracy, 3), "variant_acc": round(b.variant_accuracy, 3),
                "pos_err_units": round(b.mean_pos_err, 2)}


def run_bench(gd: Any, map_name: str = "park", frames: int = 20, scale: float = 1.3, noise: float = 4.0,
              seed: int = 3, parallel: bool | str = True, *, fast_frames: int = 0, min_visible: float = MIN_VISIBLE,
              detector: str | None = None) -> dict:
    """``detector``: the field reader's bloon method (``"pursuit"`` default, ``"ncc"`` the earlier one)."""
    from bloonsim.match.actions import PlaceTower, UpgradeTower
    from bloonsim.screen.calibrate import calibrate
    from bloonsim.screen.estimator import StateEstimator
    from bloonsim.screen.evaluate import score_bloons, visible_fractions
    from bloonsim.screen.layout import sim_ui_layout
    from bloonsim.screen.synth import SIM_UI_OCCLUDERS, Degrade, SimUiRenderer, embed

    m = build_match(gd, map_name, seed)
    rend = SimUiRenderer(map_name, gd=gd)
    occl = list(SIM_UI_OCCLUDERS)  # the bloonsim UI's YOU / OPPONENT banners

    def frame_at(i: int) -> tuple[np.ndarray, Any, Any]:
        obs = m.observe(0)
        canvas = rend.render(obs)
        f, geo = embed(canvas, Degrade(scale, (17, 33), (9, 9), noise=noise, seed=seed + i))
        return f, geo, obs

    f0, geo0, _ = frame_at(0)
    t0 = time.perf_counter()
    cal = calibrate(f0, map_name, sim_ui_layout(), my_map_side=m.state.sides[0].map_side)
    calib_s = time.perf_counter() - t0
    origin_err = max(abs(a - b) for s in ("left", "right")
                     for a, b in zip(cal.geometry.field_origin[s], geo0.field_origin[s])) / 2.0  # units
    kw = {} if detector is None else {"detector": detector}
    est = StateEstimator(gd, cal, m.state.players[0].loadout.towers, start_t=0.0, field_occluders=occl,
                         opponent_loadout=None, parallel=parallel, **kw)
    # own towers are known to a real bot (it placed them); book the match's ones
    for t in m.state.sides[0].towers.values():
        tid = est.note_action(PlaceTower(t.type_name, float(t.x), float(t.y)), 0.0)
        for _ in range(t.p1):
            est.note_action(UpgradeTower(tid, 0), 0.0)
        for _ in range(t.p2):
            est.note_action(UpgradeTower(tid, 1), 0.0)
    est.cash.value = None  # bookkeeping above is not real spending
    t_start = m.time
    sc = _Scores()
    per_type: dict[str, list[int]] = {}
    nums = {"cash": 0, "lives": 0, "round": 0}
    lat: list[float] = []
    cpu_main: list[float] = []
    stages: dict[str, list[float]] = {}
    total = frames + fast_frames
    obs = None
    e = None
    for i in range(total):
        fast = i >= frames
        if not fast and i and i % BURST == 0:
            m.step(BURST_GAP)
        m.step(12 if fast else 6)  # 10 Hz of game time; 2x speed for the fast frames
        f, geo, obs = frame_at(i + 1)
        t1 = time.perf_counter()
        c1 = time.thread_time()
        e = est.update(f, m.time - t_start)
        lat.append(time.perf_counter() - t1)
        cpu_main.append((time.thread_time() - c1) * 1000)
        for k, v in e.timings_ms.items():
            stages.setdefault(k, []).append(v)
        me = obs.me
        nums["cash"] += int(e.observation.me.cash is not None and abs(e.observation.me.cash - int(me.cash)) < 1)
        nums["lives"] += int(e.observation.me.lives == me.lives)
        nums["round"] += int(e.observation.round == obs.round)
        tracked = {e.observation.my_board.map_side: e.observation.my_board.bloons or (),
                   e.observation.opponent_board.map_side: e.observation.opponent_board.bloons or ()}
        for board in (obs.my_board, obs.opponent_board):
            side = board.map_side
            sm = est.sides[side]
            vf = visible_fractions(board, sm)

            def vis(b: Any, sm: Any = sm) -> bool:
                ix, iy = int(b.x), int(b.y)
                if not (0 <= ix < 240 and 0 <= iy < 320) or sm.occluded[iy, ix]:
                    return False
                return not (sm.extra_occluders is not None and sm.extra_occluders[iy, ix])

            def drawn(b: Any, vf: dict = vf) -> bool:  # some of it on screen (its centre may be off-field / hidden)
                return vf.get(b.id, 0.0) > 0.0

            def ign(b: Any, vf: dict = vf) -> bool:
                return vf.get(b.id, 0.0) < min_visible

            def at_end(b: Any) -> bool:  # entering or leaving the field: partly outside it
                return min(b.x, 240.0 - b.x, b.y, 320.0 - b.y) < 14.0

            truth = board.bloons or ()
            dets = e.detections.get(side, ())
            speed = "2x" if fast else "1x"
            sc.add("strict", score_bloons(truth, dets, visible=vis))
            sc.add("partial", score_bloons(truth, dets, visible=drawn, ignore=lambda b, vf=vf: vf.get(b.id, 0.0) < 0.3))
            for lo, hi in VIS_BUCKETS:  # recall per visibility band (everything outside the band don't-care)
                sc.add(f"vis_{lo:.2f}-{hi:.2f}", score_bloons(
                    truth, dets, visible=drawn, ignore=lambda b, vf=vf, lo=lo, hi=hi: not lo <= vf.get(b.id, 0.0) < hi))
            sc.add("visible", score_bloons(truth, dets, visible=drawn, ignore=ign))
            sc.add(f"visible_{speed}", score_bloons(truth, dets, visible=drawn, ignore=ign))
            sc.add("observation", score_bloons(truth, tracked.get(side, ()), visible=drawn, ignore=ign))
            sc.add(f"observation_{speed}", score_bloons(truth, tracked.get(side, ()), visible=drawn, ignore=ign))
            ends = [b for b in truth if at_end(b)]
            sc.add("path_ends", score_bloons(ends, [d for d in dets if any(
                (d.x - b.x) ** 2 + (d.y - b.y) ** 2 <= 64 for b in ends)], visible=drawn, ignore=ign))
            for tn in {b.type_name for b in truth}:
                sub = [b for b in truth if b.type_name == tn]
                s1 = score_bloons(sub, dets, visible=drawn, ignore=ign)
                row = per_type.setdefault(tn, [0, 0, 0])
                row[0] += s1.truth
                row[1] += s1.matched
                row[2] += s1.type_ok
    opp_truth = list(obs.opponent_board.towers or ())
    opp_est = list(e.observation.opponent_board.towers or ())
    tower_ok = 0
    for tv in opp_truth:
        best = min(opp_est, key=lambda o: (o.x - tv.x) ** 2 + (o.y - tv.y) ** 2, default=None)
        if best is not None and (best.x - tv.x) ** 2 + (best.y - tv.y) ** 2 < 36 and best.type_name == tv.type_name:
            tower_ok += 1
    est.close()
    lat_ms = np.array(lat[2:] or lat) * 1000
    cm = np.array(cpu_main[2:] or cpu_main)
    dc = stages.get("detect_cpu") or [0.0] * len(cpu_main)  # one per frame, like cpu_main
    cd = np.array(dc[2:] or dc)
    bloons = sc.summary("visible")
    return {
        "map": map_name, "frames": frames, "fast_frames": fast_frames, "frame_size": list(f0.shape[:2]),
        "scale": scale, "noise": noise, "parallel": parallel, "detector": detector or "pursuit",
        "min_visible": min_visible,
        "calibration_s": round(calib_s, 2), "field_origin_err_units": round(float(origin_err), 3),
        "hud_accuracy": {k: round(v / total, 3) for k, v in nums.items()},
        "bloons": bloons,
        "bloons_strict": sc.summary("strict"),
        "bloons_vis30": sc.summary("partial"),
        "recall_by_visibility": {f"{lo:.2f}-{min(hi, 1.0):.2f}": {
            "truth": sc.summary(f"vis_{lo:.2f}-{hi:.2f}")["truth"],
            "recall": sc.summary(f"vis_{lo:.2f}-{hi:.2f}")["recall"]} for lo, hi in VIS_BUCKETS},
        "bloons_by_speed": {k: sc.summary(f"visible_{k}") for k in ("1x", "2x") if f"visible_{k}" in sc.s},
        "bloons_path_ends": {k: v for k, v in sc.summary("path_ends").items() if k in ("truth", "recall", "type_acc")},
        "observation": sc.summary("observation"),
        "observation_by_speed": {k: sc.summary(f"observation_{k}") for k in ("1x", "2x")
                                 if f"observation_{k}" in sc.s},
        "per_type": {t: {"truth": v[0], "recall": round(v[1] / v[0], 3) if v[0] else None,
                         "type_acc": round(v[2] / v[1], 3) if v[1] else None}
                     for t, v in sorted(per_type.items(), key=lambda kv: -kv[1][0])},
        "opp_towers": {"truth": len(opp_truth), "tracked": len(opp_est), "type_ok": tower_ok},
        "latency_ms": {"mean": round(float(lat_ms.mean()), 1), "p95": round(float(np.percentile(lat_ms, 95)), 1),
                       "max": round(float(lat_ms.max()), 1),
                       "stages_mean": {k: round(float(np.mean(v[2:] or v)), 1) for k, v in stages.items()}},
        # CPU per frame, which machine load inflates far less than wall time: the estimator thread (canon, HUD,
        # tracking, towers) and the slower side's detection (its own process / thread, beside the HUD read);
        # their sum bounds the frame's critical path on two free cores
        "cpu_ms": {"main_mean": round(float(np.mean(cm)), 1), "detect_mean": round(float(np.mean(cd)), 1),
                   "critical_mean": round(float(np.mean(cm + cd)), 1),
                   "critical_p95": round(float(np.percentile(cm + cd, 95)), 1)},
        "loadavg": round(_loadavg(), 1),
    }
