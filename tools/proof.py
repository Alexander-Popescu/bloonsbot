"""The W9 proofs (PLAN §4, SPEC §2.8): four reports over the pro replays' positions dataset (positions_v6).

    python3 -I tools/venv_run.py . tools/proof.py <report> [--dataset DIR] [--positions DIR] [--out DIR]
        [--workers 8] [--limit N] [--per-match K] [--seed S]

Reports (markdown + json under ``<dataset>/reports/`` (git-ignored), the pass line printed):

* ``calibration``: every recorded rush of the W1 calibration rows (``positions_v6/calib``, fidelity-ok rush rows),
  forked from the replay state at its first send with the recorded sends (``humanpos.recorded_plan``) against the
  W3 type sampler (defender (b)): the belief prior's top-3 types (``Belief.support()``) x 2 latency / spend draws
  (q 0.1, 0.5) through ``opponent.policy.make_policy(..., rush_tick=first spawn)``. Side ``kill``: the attacker's
  fork (the policy defends on a forker on the defender's field, ``evaluate.fork_batch``'s attack path); side
  ``survive``: the defender's own P1 fork (his rush as the P1 plan on his field, ``evaluate.self_policy`` as the
  answer: the evaluator's P1 branch). ``--fit`` refits ``search/calibration.json`` on these forks (the frozen-defender
  tables kept as ``calibration_frozen.json``). Predicted leak
  distribution (the branches, belief weight x draw weight) vs the recorded ``lives_lost``: bias (weighted mean
  - real), MAE, coverage of the weighted q10..q90 interval, per round band x family and pooled; the frozen-defender
  fork (a) of the same rushes alongside. Pass (PLAN §4.1): |bias| <= 5 lives and cover80 >= 0.75 on both sides.
* ``kill-truth``: every recorded rush that killed and a sample of those that did not (``--per-match``):
  ``search.evaluate`` on the attack candidate built from the recorded sends at the sender's position with the
  belief prior (no P1 branch, the horizon = the rush window's end): precision / recall of ``p3_ok`` (the policy's
  drain-and-kill rule: every branch kills, calibrated P(kill) >= ``evaluate.P3_MIN``, EV > 0) vs ``died``.
  Pass (§4.2): precision >= 0.9, recall >= 0.5.
* ``safety-truth``: every recorded death (the loser's fidelity-ok rows in the 30 s before the death,
  ``--per-death`` of them): does P1 refuse the defender's actual next spend (the record's actions at ``next.tick``
  as a candidate, tower refs resolved through the replay's own placement order), and does a P1-passing candidate of
  ``search.candidates.generate`` exist (else the lethal regeneration's); and a sample of survived rushes (the
  defender's position at the first send: the hold with the recorded rush as the P1 plan, our ``self`` answer).
  Pass (§4.3): refuses >= 0.8 of the pre-death positions, passes >= 0.9 of the survived ones.
* ``replay-decisions``: ``--limit`` matches, the fidelity-ok rows of each (``--per-match`` spread over the match):
  ``search.root.decide`` on a real 8-worker fork pool (``forkpool.executor_for``, budget ``--forks`` /
  ``--wall``) per player with its own RootState / belief; agreement of the chosen kind with the pro's action class
  (``next.class``: eco_send -> economy; no action within the decision period -> hold); the economy pro-distance per
  round ((our chosen fork-end E - the pro's recorded E at the same tick) / the pro's E, E = cash + bank + income x
  P_rem + farm_rate x R_rem x 0.98: ``value.economy`` without the uncollected / sell terms); wall p50 / p95 per
  decision. Reported, no threshold.

calibration, kill-truth and safety-truth replay ``--workers`` matches in parallel (spawn processes), each forking
in-process; replay-decisions replays one match at a time and forks on the pool. A run is capped by ``--limit``
matches and ``--per-match`` points per match; the report states the projected full-run wall.
"""

from __future__ import annotations

import argparse
import functools
import json
import math
import sys
import time
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

print = functools.partial(print, flush=True)  # noqa: A001

REPORTS = ("calibration", "kill-truth", "safety-truth", "replay-decisions", "overkill")
PASS_BIAS = 5.0
PASS_COVER = 0.75
PASS_PRECISION = 0.9
PASS_RECALL = 0.5
PASS_REFUSE = 0.8
PASS_SURVIVE = 0.9
DRAWS = ((0.1, 0.5), (0.5, 0.5))          # (q, draw weight): the type sampler's two draws per type
PRE_DEATH_TICKS = 1800                    # the 30 s before a death
HOLD_TICKS = 60                           # the pro's "hold": no action within one decision period
#: the kill-truth / replay-decisions belief: the within-match posterior (:class:`MatchBeliefs`), False: the prior
POSTERIOR = True
ACT_TYPES = ("PlaceTower", "UpgradeTower", "SellTower", "SetTargeting", "UseAbility", "ActivatePower", "SendBloons",
             "WithdrawBank")


# ------------------------------------------------------------------------------------------------------------------
# small stats
# ------------------------------------------------------------------------------------------------------------------

def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n <= 0:
        return 0.0, 1.0
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def wq(vals: Sequence[float], ws: Sequence[float], q: float) -> float:
    """Weighted quantile (the lower value at the cumulative weight q)."""
    rows = sorted(zip(vals, ws))
    tot = sum(w for _, w in rows) or 1.0
    acc = 0.0
    for v, w in rows:
        acc += w / tot
        if acc >= q - 1e-12:
            return float(v)
    return float(rows[-1][0]) if rows else 0.0


def pct(xs: Sequence[float], q: float) -> float | None:
    xs = sorted(xs)
    if not xs:
        return None
    return float(xs[min(len(xs) - 1, int(q * (len(xs) - 1) + 0.5))])


def share(k: int, n: int) -> str:
    lo, hi = wilson(k, n)
    return f"{k} / {n} = {k / n:.3f} [{lo:.3f}, {hi:.3f}]" if n else "0 / 0"


def spread(xs: Sequence[Any], k: int | None) -> list[Any]:
    """At most ``k`` items spread evenly over ``xs`` (all when k is None)."""
    xs = list(xs)
    if k is None or len(xs) <= k:
        return xs
    if k <= 0:
        return []
    step = len(xs) / float(k)
    return [xs[int(i * step)] for i in range(k)]


# ------------------------------------------------------------------------------------------------------------------
# per-process tables and positions
# ------------------------------------------------------------------------------------------------------------------

_T: dict[str, Any] = {}


def tables() -> tuple[Any, Any, Any]:
    """(types, calibration, priors), loaded once per process."""
    if "t" not in _T:
        from bloonsim.search.calibration import Calibration
        from bloonsim.search.candidates import Priors
        from bloonsim.search.opponent_api import load_types

        _T["t"] = (tuple(load_types()), Calibration.load(), Priors.load())
    return _T["t"]


def search_ctx(ms: Any, gd: Any, me: int, *, seed: int = 1, cache: dict | None = None, budget: Any = None) -> Any:
    """The SearchContext of player ``me`` on a replay state: the participant fork base (``propos.fork_base``) and the
    memory-visibility Observation the live loop builds (``build_observation(..., VisibilityConfig.memory())``)."""
    from bloonsim.match.config import VisibilityConfig
    from bloonsim.match.observation import build_observation
    from bloonsim.search.candidates import SearchContext
    from bloonsim.trace.propos import fork_base

    fs = fork_base(ms)
    obs = build_observation(fs, gd, int(me), VisibilityConfig.memory(), max(0, int(fs.tick) - 60))
    kw: dict[str, Any] = {}
    if budget is not None:
        kw = {"budget_forks": int(budget.forks), "wall_s": float(budget.wall_s)}
    return SearchContext.from_obs(obs, fs, gd, int(me), seed=int(seed), cache={} if cache is None else cache, **kw)


def recorded_plan(ev: dict[str, Any], ms: Any, gd: Any) -> Any:
    """``humanpos.recorded_plan`` of a rush event with its waves filled, ``family`` = the rush's family name."""
    from bloonsim.trace import humanpos as H
    from bloonsim.trace.propos import fill_waves

    p = H.recorded_plan({**ev, "sends": fill_waves(ev.get("sends") or [], gd)}, ms, gd)
    return None if p is None else replace(p, family=str(ev.get("family") or "recorded"))


def recorded_candidate(plan: Any, ctx: Any) -> Any:
    """The attack candidate equal to the recorded sends (and the recorded Bloon Boost)."""
    from bloonsim.search.candidates import Candidate
    from bloonsim.search.forker import plan_actions

    acts = tuple((max(0, int(o)), a) for o, a in plan_actions(plan, ctx.state, ctx.me, ctx.gd, ctx.tick))
    fam = str(plan.family)
    return Candidate(id=f"attack:rush:{fam}:recorded", kind="attack", choice=f"rush:{fam}", actions=acts,
                     cost=float(plan.cost), plan=plan, boost="none" if plan.boost_tick is None else "exit",
                     origin="record", note=f"recorded {fam} ${float(plan.cost):,.0f}")


class Ordinals:
    """The replay's placement-ordinal -> engine tower id map (``trace.diff._RefResolver``'s rule: every PlaceTower
    result in order, a rejected one as None), read from ``ms.action_results``."""

    def __init__(self) -> None:
        self.n = 0
        self.placed: list[list[int | None]] = [[], []]

    def update(self, ms: Any) -> None:
        rs = ms.action_results
        for res in rs[self.n:]:
            if type(res.action).__name__ == "PlaceTower" and int(res.player) in (0, 1):
                self.placed[int(res.player)].append(res.info.get("tower_id") if res.accepted else None)
        self.n = len(rs)

    def resolve(self, player: int, action: Any) -> Any:
        """``action`` with its ordinal tower refs replaced by engine ids; None when a ref is not placed yet."""
        import dataclasses

        from bloonsim.trace.inputs import ref_ordinal

        for fld in ("tower_id", "target_tower_id"):
            tid = getattr(action, fld, None)
            k = ref_ordinal(tid) if isinstance(tid, int) else None
            if k is None:
                continue
            lst = self.placed[int(player)]
            if k >= len(lst) or lst[k] is None:
                return None
            action = dataclasses.replace(action, **{fld: int(lst[k])})
        return action


def actual_candidate(tas: Sequence[Any], row_tick: int, ords: Ordinals, ms: Any, cls: str) -> tuple[Any, int]:
    """The defender's recorded actions ``tas`` (TimedActions of one tick) as a candidate (offset = their tick - the
    row's), and how many could not be resolved (an upgrade of a tower not placed yet)."""
    from bloonsim.search.candidates import Candidate

    acts: list[tuple[int, Any]] = []
    miss = 0
    for ta in tas:
        a = ords.resolve(int(ta.player), ta.action)
        if a is None:
            miss += 1
            continue
        acts.append((max(0, int(ta.tick) - int(row_tick)), a))
    if not acts:
        return None, miss
    side = ms.sides[int(tas[0].player)]
    sold = tuple(int(a.tower_id) for _o, a in acts if type(a).__name__ == "SellTower")
    up = tuple(int(a.tower_id) for _o, a in acts if type(a).__name__ == "UpgradeTower")
    new = tuple(str(a.tower) for _o, a in acts if type(a).__name__ == "PlaceTower")
    cost = 0.0
    for _o, a in acts:
        if type(a).__name__ == "PlaceTower":
            cost += float(getattr(a, "cost", 0.0) or 0.0)
    kind = "economy" if cls in ("economy", "eco_send", "attack") else "defence"
    names = "+".join(type(a).__name__ for _o, a in acts)
    return Candidate(id=f"actual:{names}", kind=kind, choice="actual", actions=tuple(acts), cost=cost,
                     sold_ids=tuple(i for i in sold if i in side.towers), upgraded_ids=up, new_types=new,
                     origin="record", note=f"the record's next {cls} action(s)"), miss


def replay(rec: dict[str, Any], where: str, ticks: Iterable[int], on_state: Callable[[int, Any], None],
           gd: Any = None) -> Any:
    """One resync replay of ``rec`` to its last wanted tick with ``on_state`` at each (the live state)."""
    from bloonsim.trace import dataset as DS
    from bloonsim.trace import propos as PP

    actions, _ref = DS.load_inputs(Path(where), rec["match_id"])
    gd = gd or PP.game_data(rec)
    want = sorted({int(t) for t in ticks})
    if not want:
        return None
    return PP.replay_record(rec, actions, gd, want, resync=True, on_state=on_state, until=max(want))


def calib_rows(pos: Path, mid: str) -> list[dict[str, Any]]:
    p = Path(pos) / "calib" / f"{mid}.jsonl"
    if not p.is_file():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def rush_events(rec: dict[str, Any]) -> dict[str, dict[str, Any]]:
    from bloonsim.trace import humanpos as H

    return {e["id"]: e for e in H.find_events(rec) if e["event"] == "rush" and e.get("sends")}


class MatchBeliefs:
    """The within-match posterior: per player p, p's belief about his opponent as a DEFENDER (the type sampler of
    p's attacks), updated from the opponent's reactions to p's EARLIER rushes in the record: at each recorded rush
    window's end, ``opponent.belief.events_from`` over the attacker's memory observation of the window (the events
    since the rush's first send, delays from the plan's first spawn). Feed :meth:`on_state` every tick of
    :meth:`ticks` BEFORE the decisions of that tick; :meth:`belief` is a copy (a decision never moves it)."""

    def __init__(self, rec: dict[str, Any], gd: Any, types: Any) -> None:
        from bloonsim.opponent.belief import Belief
        from bloonsim.trace import humanpos as H

        self.gd = gd
        self.b = {0: Belief(types), 1: Belief(types)}
        self.starts: dict[int, list[dict[str, Any]]] = {}
        self.ends: dict[int, list[dict[str, Any]]] = {}
        self.first: dict[str, int] = {}
        for e in H.find_events(rec):
            if e["event"] != "rush" or not e.get("sends") or e.get("d5") is None:
                continue
            w = {"id": e["id"], "tick": int(e["tick"]), "end": int(e["d5"]["window_end"]),
                 "attacker": int(e["attacker"]), "family": e.get("family"), "event": e}
            self.starts.setdefault(w["tick"], []).append(w)
            self.ends.setdefault(w["end"], []).append(w)
        self.n_updates = {0: 0, 1: 0}

    def ticks(self) -> set[int]:
        return set(self.starts) | set(self.ends)

    def on_state(self, t: int, ms: Any) -> None:
        from bloonsim.match.config import VisibilityConfig
        from bloonsim.match.observation import build_observation
        from bloonsim.search.opponent_api import events_from

        for w in self.ends.get(int(t), ()):
            fs = self.first.get(w["id"], w["tick"])
            try:
                obs = build_observation(ms, self.gd, w["attacker"], VisibilityConfig.memory(), int(w["tick"]))
                evs = [replace(ev, cls=w["family"]) for ev in events_from(None, obs, rush_first_spawn=int(fs),
                                                                         gd=self.gd)]
                self.b[w["attacker"]].update_all(evs)
                self.n_updates[w["attacker"]] += 1
            except Exception:  # noqa: BLE001 - an unreadable window leaves the belief where it is
                pass
        for w in self.starts.get(int(t), ()):
            try:
                plan = recorded_plan(w["event"], ms, self.gd)
                if plan is not None:
                    self.first[w["id"]] = int(plan.first_spawn_tick)
            except Exception:  # noqa: BLE001
                pass

    def belief(self, p: int) -> Any:
        import copy

        return copy.deepcopy(self.b[int(p)])


def leak_of(before: int, after: Any) -> int | None:
    if after is None:
        return None
    return max(0, int(before) - int(after.lives))


# ------------------------------------------------------------------------------------------------------------------
# per-match jobs (one spawn process each)
# ------------------------------------------------------------------------------------------------------------------

def _branches(ctx: Any, belief: Any, types: Any, *, side: int, plan: Any, priors: Any, kind: str) -> list[Any]:
    """The type-sampler branches: support types x DRAWS, the policy on ``side`` armed at the plan's first spawn."""
    from bloonsim.search import opponent_api
    from bloonsim.search.evaluate import Branch, _policy, _types_by_name

    by = _types_by_name(types)
    band = opponent_api.band_of(ctx.round)
    cls = str(plan.family)
    out = []
    loadout = ctx.loadout if int(side) == int(ctx.me) else ctx.his_loadout
    for name, w in belief.support():
        dt = by.get(str(name))
        for q, dw in DRAWS:
            lat = int(dt.latency_q(band, cls, q)) if dt is not None else 0
            pol = _policy(dt, ctx, int(side), cls=cls, u_lat=q, u_spend=1.0 - q, loadout=loadout, priors=priors,
                          rush_tick=int(plan.first_spawn_tick))
            out.append(Branch(f"type:{name}@q{q}", kind, float(w) * dw, str(name), lat, pol,
                              plan if kind == "p1" else None, note=f"q {q}"))
    return out


def job_calibration(args: tuple) -> dict[str, Any]:
    mid, rec, where, pos, per_match, seed = args
    t0 = time.perf_counter()
    out: dict[str, Any] = {"match_id": mid, "rows": [], "error": "", "points": 0}
    try:
        from bloonsim.opponent.belief import Belief
        from bloonsim.search.candidates import hold_candidate
        from bloonsim.search.evaluate import Branch, fork_batch, self_policy
        from bloonsim.trace import propos as PP

        types, _calib, priors = tables()
        gd = PP.game_data(rec)
        evs = rush_events(rec)
        pts = [r for r in calib_rows(Path(pos), mid) if r.get("kind") == "rush" and r.get("fidelity_ok") is True
               and r.get("real") is not None and r["id"] in evs]
        pts = spread(sorted(pts, key=lambda r: (r["tick"], r["id"])), per_match)
        out["points"] = len(pts)
        by: dict[int, list[dict[str, Any]]] = {}
        for p in pts:
            by.setdefault(int(p["tick"]), []).append(p)
        mb = MatchBeliefs(rec, gd, types)

        def on_state(t: int, ms: Any) -> None:
            mb.on_state(t, ms)
            for p in by.get(t, ()):
                row = {k: p.get(k) for k in ("id", "tick", "end_tick", "round", "band", "family", "real", "died",
                                             "fork_kill", "fork_survive")}
                w0 = time.perf_counter()
                try:
                    plan = recorded_plan(evs[p["id"]], ms, gd)
                    if plan is None:
                        raise ValueError("no plan")
                    H = int(p["end_tick"])
                    a, d = int(p["attacker"]), int(p["defender"])
                    row["strongest"] = board_of(ms, gd, d)[1]
                    # kill side: the attacker's fork, the sampled type defending on his field
                    kc = search_ctx(ms, gd, a, seed=seed)
                    cand = recorded_candidate(plan, kc)
                    bel = mb.belief(a) if POSTERIOR else Belief(types)
                    kb = _branches(kc, bel, types, side=d, plan=plan, priors=priors, kind="belief")
                    kres = fork_batch(kc, [(cand, b) for b in kb], H, None)
                    his0 = int(kc.state.players[d].lives)
                    row["kill"] = []
                    for b in kb:
                        o = kres.get((cand.id, b.key)) or _NO
                        row["kill"].append([b.key, b.weight, leak_of(his0, o.his), getattr(o, "excess", None),
                                            getattr(o, "death_frac", None)])
                    row["his_lives"] = his0
                    # survive side: the defender's own P1 fork (the evaluator's P1 branch): his recorded rush on
                    # OUR field, the hold, OUR answer = ``evaluate.self_policy`` (not his type: the kill side's
                    # fork is the type defending, the same fork when both run the type on his field)
                    sc = search_ctx(ms, gd, d, seed=seed)
                    hold = hold_candidate()
                    pol, how = self_policy(sc, types, plan, priors)
                    sb = [Branch("p1", "p1", 1.0, "self", 0, pol, plan, note=how)]
                    sres = fork_batch(sc, [(hold, b) for b in sb], H, None)
                    ours0 = int(sc.state.players[d].lives)
                    row["survive"] = [[b.key, b.weight, leak_of(ours0, (sres.get((hold.id, b.key)) or _NO).ours)]
                                      for b in sb]
                    row["lives_before"] = ours0
                except Exception as e:  # noqa: BLE001 - one bad point is a row with the reason
                    row["error"] = f"{type(e).__name__}: {e}"[:200]
                row["wall_s"] = round(time.perf_counter() - w0, 2)
                out["rows"].append(row)

        replay(rec, where, set(by) | mb.ticks(), on_state, gd)
    except Exception as e:  # noqa: BLE001
        import traceback

        out["error"] = f"{type(e).__name__}: {e} | {traceback.format_exc(limit=4)[-600:]}"
    out["wall_s"] = round(time.perf_counter() - t0, 2)
    return out


class _NoOutcome:
    ours = None
    his = None
    excess = None
    death_frac = None


_NO = _NoOutcome()


def job_kill(args: tuple) -> dict[str, Any]:
    mid, rec, where, pos, per_match, seed = args
    t0 = time.perf_counter()
    out: dict[str, Any] = {"match_id": mid, "rows": [], "error": "", "points": 0}
    try:
        from bloonsim.opponent.belief import Belief
        from bloonsim.search.evaluate import Budget, evaluate
        from bloonsim.trace import propos as PP

        types, calib, priors = tables()
        gd = PP.game_data(rec)
        evs = rush_events(rec)
        rows = [r for r in calib_rows(Path(pos), mid) if r.get("kind") == "rush" and r.get("fidelity_ok") is True
                and r["id"] in evs]
        rows.sort(key=lambda r: (r["tick"], r["id"]))
        pts = [r for r in rows if r.get("died")] + spread([r for r in rows if not r.get("died")], per_match)
        out["points"] = len(pts)
        by: dict[int, list[dict[str, Any]]] = {}
        for p in pts:
            by.setdefault(int(p["tick"]), []).append(p)
        budget = Budget(forks=40, wall_s=900.0, per_candidate=12)
        mb = MatchBeliefs(rec, gd, types)

        def on_state(t: int, ms: Any) -> None:
            mb.on_state(t, ms)
            for p in by.get(t, ()):
                row = {k: p.get(k) for k in ("id", "tick", "end_tick", "round", "band", "family", "real", "died",
                                             "fork_kill", "cost")}
                try:
                    plan = recorded_plan(evs[p["id"]], ms, gd)
                    if plan is None:
                        raise ValueError("no plan")
                    ctx = search_ctx(ms, gd, int(p["attacker"]), seed=seed)
                    c = recorded_candidate(plan, ctx)
                    w0 = time.perf_counter()
                    bel = mb.belief(int(p["attacker"])) if POSTERIOR else Belief(types)
                    row["belief_updates"] = mb.n_updates[int(p["attacker"])]
                    row["belief_top"] = bel.top()
                    row["strongest"] = board_of(ms, gd, 1 - int(p["attacker"]))[1]
                    e = evaluate([c], ctx, bel, None, budget, types=types, calib=calib, priors=priors,
                                 p1=None, horizon_tick=int(p["end_tick"]))[0]
                    his0 = int(ctx.state.players[1 - int(ctx.me)].lives)
                    row.update(p3_ok=bool(e.p3_ok), p_kill_min=round(float(e.verdict.p_kill_min), 4),
                               p_kill_ev=round(float(e.verdict.p_kill_ev), 4), flags=list(e.flags),
                               all_kill=bool(e.verdict.all_kill), ev=round(float(e.verdict.ev), 4),
                               forced_spend=round(float(e.verdict.forced_spend), 1),
                               forced_sales=round(float(e.verdict.forced_sales), 1),
                               his_lives=his0, wall_s=round(time.perf_counter() - w0, 2),
                               fork_leaks=[leak_of(his0, o.his) for o in e.outcomes],
                               fork_excess=[o.excess for o in e.outcomes],
                               fork_dead=[bool(getattr(o.his, "dead", False)) for o in e.outcomes],
                               errors=[o.error for o in e.outcomes if o.error][:3])
                except Exception as e:  # noqa: BLE001
                    row["error"] = f"{type(e).__name__}: {e}"[:200]
                out["rows"].append(row)

        replay(rec, where, set(by) | mb.ticks(), on_state, gd)
    except Exception as e:  # noqa: BLE001
        import traceback

        out["error"] = f"{type(e).__name__}: {e} | {traceback.format_exc(limit=4)[-600:]}"
    out["wall_s"] = round(time.perf_counter() - t0, 2)
    return out


# ------------------------------------------------------------------------------------------------------------------
# overkill diagnostic: frozen (a) vs the type sampler (b) vs the human's own inputs (c)
# ------------------------------------------------------------------------------------------------------------------

OVERKILL_MIN = 25          # (b)'s weighted excess at or above this on a survived rush = an over-kill
RESP_TYPES = ("PlaceTower", "UpgradeTower", "SellTower", "SetTargeting", "SetAimPoint", "UseAbility", "TowerCommand",
              "ActivatePower")
#: what the W3 type script can do (one burst at its latency: tiers, new towers at the pro spot, farm sells, the ready
#: abilities, Tower Boost / Red Hot Spikes); every other response kind is "missing"
SCRIPT_KINDS = frozenset({"place", "upgrade", "sell_farm", "ability", "power_boost"})
SCRIPT_POWERS = ("TowerPower_Boost", "TrackPower_RedHotSpikes")


def _invested(gd: Any, t: Any) -> float:
    from bloonsim.data.upgrades import tiers_of

    td = gd.towers.get(t.type_name)
    if td is None:
        return 0.0
    p = tiers_of(tuple(t.upgrade_seq))
    v = float(td.base_cost)
    for path in (0, 1):
        pr = td.upgrade_prices[path] if path < len(td.upgrade_prices) else ()
        v += sum(float(x) for x in pr[: p[path]])
    return v


def board_of(ms: Any, gd: Any, side: int) -> tuple[list[str], str | None]:
    """(the non-eco towers ``Type:a-b`` dearest first, the family of the dearest: its type name)."""
    from bloonsim.data.upgrades import tiers_of
    from bloonsim.decision.reactions import ECO_TOWERS

    rows = []
    for t in ms.sides[int(side)].towers.values():
        if getattr(t, "kind", "tower") != "tower" or t.type_name in ECO_TOWERS or t.type_name not in gd.towers:
            continue
        a, b = tiers_of(tuple(t.upgrade_seq))
        rows.append((-_invested(gd, t), f"{t.type_name}:{a}-{b}", t.type_name))
    rows.sort()
    return [r[1] for r in rows], (rows[0][2] if rows else None)


def response_kinds(acts: Sequence[Any], d: int, t0: int, t1: int, ord_info: dict[int, tuple[str, int]]) \
        -> tuple[dict[str, int], list[str]]:
    """The defender's recorded actions in [t0, t1] as response kinds (counts) and a short list. ``ord_info``: his
    placement ordinal -> (tower type, placement tick)."""
    from bloonsim.decision.reactions import ECO_TOWERS
    from bloonsim.trace.inputs import ref_ordinal

    def info(tid: Any) -> tuple[str | None, int | None]:
        k = ref_ordinal(tid) if isinstance(tid, int) else None
        return ord_info.get(k, (None, None)) if k is not None else (None, None)

    mine = [ta for ta in acts if int(ta.player) == d and t0 <= int(ta.tick) <= t1
            and type(ta.action).__name__ in RESP_TYPES]
    kinds: dict[str, int] = {}
    short: list[str] = []
    used: set[int] = set()
    buys: list[int] = []

    def add(k: str) -> None:
        kinds[k] = kinds.get(k, 0) + 1

    for i, ta in enumerate(mine):
        a, n = ta.action, type(ta.action).__name__
        typ, placed = info(getattr(a, "tower_id", None))
        new = placed is not None and placed >= t0
        if n == "PlaceTower":
            add("place")
            buys.append(int(ta.tick))
            short.append(f"+{a.tower}")
        elif n == "UpgradeTower":
            add("upgrade_new" if new else "upgrade")
            buys.append(int(ta.tick))
            short.append(f"^{typ}")
        elif n == "UseAbility":
            tid = int(a.tower_id)
            add("ability_new" if new else ("ability_repeat" if tid in used else "ability"))
            used.add(tid)
            short.append(f"!{typ}")
        elif n == "SellTower":
            if typ in ECO_TOWERS:
                add("sell_farm")
            elif any(type(x.action).__name__ == "PlaceTower" and str(x.action.tower) == typ for x in mine[i + 1:]):
                add("sell_rebuy")
            else:
                add("sell_other")
            short.append(f"-{typ}")
        elif n == "SetTargeting":
            add("targeting")
            short.append(f"T{typ}:{a.mode}")
        elif n in ("SetAimPoint", "TowerCommand"):
            add("aim_cmd")
            short.append(f"@{typ}")
        elif n == "ActivatePower":
            p = str(a.power)
            if "bloon" in p.lower() and "boost" in p.lower():
                continue
            add("power_boost" if p in SCRIPT_POWERS else "power")
            short.append(f"*{p}")
    if buys and max(buys) - min(buys) > 180:
        add("multi_burst")
    return kinds, short


def job_overkill(args: tuple) -> dict[str, Any]:
    """The kill-truth sample's rushes forked three ways (frozen / the type sampler / the defender's real inputs)."""
    mid, rec, where, pos, per_match, seed = args
    t0 = time.perf_counter()
    out: dict[str, Any] = {"match_id": mid, "rows": [], "error": "", "points": 0}
    try:
        from bloonsim.opponent.belief import Belief
        from bloonsim.search.evaluate import Branch, Budget, evaluate, fork_batch
        from bloonsim.trace import dataset as DS
        from bloonsim.trace import propos as PP

        types, calib, priors = tables()
        gd = PP.game_data(rec)
        evs = rush_events(rec)
        actions, _ref = DS.load_inputs(Path(where), mid)
        ords: dict[int, dict[int, tuple[str, int]]] = {0: {}, 1: {}}
        for ta in sorted(actions, key=lambda x: int(x.tick)):
            if type(ta.action).__name__ == "PlaceTower" and not ta.tracker_only and int(ta.player) in (0, 1):
                o = ords[int(ta.player)]
                o[len(o)] = (str(ta.action.tower), int(ta.tick))
        rows = [r for r in calib_rows(Path(pos), mid) if r.get("kind") == "rush" and r.get("fidelity_ok") is True
                and r["id"] in evs]
        rows.sort(key=lambda r: (r["tick"], r["id"]))
        pts = [r for r in rows if r.get("died")] + spread([r for r in rows if not r.get("died")], per_match)
        out["points"] = len(pts)
        by: dict[int, list[dict[str, Any]]] = {}
        ends: dict[int, list[dict[str, Any]]] = {}
        for p in pts:
            by.setdefault(int(p["tick"]), []).append(p)
            ends.setdefault(int(p["end_tick"]), []).append(p)
        budget = Budget(forks=40, wall_s=900.0, per_candidate=12)
        live: dict[str, dict[str, Any]] = {}
        mb = MatchBeliefs(rec, gd, types)

        def on_state(t: int, ms: Any) -> None:
            mb.on_state(t, ms)
            for p in ends.get(t, ()):
                row = live.get(p["id"])
                if row is not None and "c_leaked0" in row:
                    d = int(p["defender"])
                    row["c_leak"] = int(ms.sides[d].stats.get("leaked_rbe", 0)) - int(row.pop("c_leaked0"))
                    row["c_excess"] = int(row["c_leak"]) - int(row["his_lives"])
            for p in by.get(t, ()):
                row = {k: p.get(k) for k in ("id", "tick", "end_tick", "round", "band", "family", "real", "died",
                                             "fork_kill", "cost")}
                live[p["id"]] = row
                out["rows"].append(row)
                w0 = time.perf_counter()
                try:
                    d = int(p["defender"])
                    row["his_lives"] = int(ms.players[d].lives)
                    row["c_leaked0"] = int(ms.sides[d].stats.get("leaked_rbe", 0))
                    row["board"], row["strongest"] = board_of(ms, gd, d)
                    kinds, short = response_kinds(actions, d, int(p["tick"]), int(p["end_tick"]), ords[d])
                    row["resp"], row["resp_short"] = kinds, short[:14]
                    plan = recorded_plan(evs[p["id"]], ms, gd)
                    if plan is None:
                        raise ValueError("no plan")
                    ctx = search_ctx(ms, gd, int(p["attacker"]), seed=seed)
                    c = recorded_candidate(plan, ctx)
                    H = int(p["end_tick"])
                    # (b) the type sampler (kill-truth's evaluate)
                    bel = mb.belief(int(p["attacker"])) if POSTERIOR else Belief(types)
                    e = evaluate([c], ctx, bel, None, budget, types=types, calib=calib, priors=priors,
                                 p1=None, horizon_tick=H)[0]
                    bx =[(int(o.excess), float(o.branch.weight)) for o in e.outcomes if o.excess is not None]
                    row["b_excess"] = [x for x, _w in bx]
                    row["b_mean"] = round(sum(x * w for x, w in bx) / (sum(w for _x, w in bx) or 1.0), 1) \
                        if bx else None
                    row["p_kill_ev"] = round(float(e.verdict.p_kill_ev), 4)
                    # (a) frozen defender, his lives unbounded
                    fb = Branch("frozen", "belief", 1.0, None, 0, None, None, note="frozen")
                    o = fork_batch(ctx, [(c, fb)], H, None).get((c.id, "frozen"))
                    row["a_excess"] = None if o is None or o.excess is None else int(o.excess)
                except Exception as ex:  # noqa: BLE001
                    row["error"] = f"{type(ex).__name__}: {ex}"[:200]
                row["wall_s"] = round(time.perf_counter() - w0, 2)

        ticks = set(by) | set(ends) | mb.ticks()
        replay(rec, where, ticks, on_state, gd)
        for row in out["rows"]:
            row.pop("c_leaked0", None)
    except Exception as e:  # noqa: BLE001
        import traceback

        out["error"] = f"{type(e).__name__}: {e} | {traceback.format_exc(limit=4)[-600:]}"
    out["wall_s"] = round(time.perf_counter() - t0, 2)
    return out


def classify_overkill(r: dict[str, Any]) -> str | None:
    """ENGINE: the engine still kills with the human's own inputs; MODEL: it does not but the type sampler does
    (BASE when the human did nothing that counts, i.e. the frozen fork itself differs from the replay); None: not an
    over-kill (died, or (b) < OVERKILL_MIN, or no (c) reading)."""
    if r.get("error") or r.get("died") or r.get("b_mean") is None or float(r["b_mean"]) < OVERKILL_MIN:
        return None
    if r.get("c_excess") is None:
        return "NO_C"
    if int(r["c_excess"]) >= 0:
        return "ENGINE"
    return "MODEL" if (r.get("resp") or {}) else "BASE"


def report_overkill(results: list[dict[str, Any]], meta: dict[str, Any]) -> tuple[str, dict[str, Any], bool]:
    from collections import Counter

    rows = [(res["match_id"], r) for res in results for r in res["rows"] if not r.get("error")]
    errs = [f"{res['match_id']}:{r['id']}: {r['error']}" for res in results for r in res["rows"] if r.get("error")]
    cls = {id(r): classify_overkill(r) for _m, r in rows}
    cnt = Counter(c for c in cls.values() if c)
    died = [r for _m, r in rows if r.get("died")]
    c_kills_died = sum(1 for r in died if r.get("c_excess") is not None and int(r["c_excess"]) >= 0)
    eng_fam: Counter = Counter()
    eng_tow: Counter = Counter()
    miss: Counter = Counter()
    model_kinds: Counter = Counter()
    for _m, r in rows:
        c = cls[id(r)]
        if c == "ENGINE":
            eng_fam[r.get("strongest")] += 1
            for x in set(r.get("board") or ()):
                eng_tow[x] += 1
        elif c == "MODEL":
            for k in (r.get("resp") or {}):
                model_kinds[k] += 1
                if k not in SCRIPT_KINDS:
                    miss[k] += 1
    # the per-family over-kill rate (ENGINE share) among fork kills of survived rushes and the family's kills
    fam_n: Counter = Counter()
    fam_eng: Counter = Counter()
    for _m, r in rows:
        if r.get("died") or r.get("b_mean") is None or float(r["b_mean"]) < OVERKILL_MIN:
            continue
        fam_n[r.get("strongest")] += 1
        if cls[id(r)] == "ENGINE":
            fam_eng[r.get("strongest")] += 1
    L = ["# Overkill diagnostic: (a) frozen vs (b) type sampler vs (c) the human's own inputs", "", _meta_line(meta),
         "", "The kill-truth sample (every recorded kill + `--per-match` survived rushes). Excess = leak - his lives "
         "at the rush's first send (>= 0: the fork kills). (a) frozen defender, his lives unbounded; (b) the type "
         "sampler (`search.evaluate`, belief prior; belief-weighted mean); (c) the record's resync replay with every "
         "recorded input of both players (the engine with the human's exact inputs: the defender field's own leaked "
         "lives over the window). Over-kill = survived in reality, (b) >= "
         f"{OVERKILL_MIN}. ENGINE: (c) still kills; MODEL: (c) survives and the human acted; BASE: (c) survives "
         "with no recorded response (the fork base differs from the replay).", "",
         f"* rows {len(rows)} (errors {len(errs)}); killed rushes {len(died)}, of which (c) kills too: "
         f"{c_kills_died} (the replay's own sanity)",
         f"* over-kills: {sum(cnt.values())}: " + ", ".join(f"{k} {v}" for k, v in cnt.most_common()),
         f"* ENGINE: strongest-tower family {eng_fam.most_common(8)}",
         f"* ENGINE: board towers (type:tiers, rushes containing) {eng_tow.most_common(12)}",
         f"* MODEL: the human's response kinds the type script lacks {miss.most_common()}",
         f"* MODEL: every response kind {model_kinds.most_common()}",
         f"* per strongest family, ENGINE / over-kills: " + ", ".join(
             f"{f} {fam_eng[f]}/{n}" for f, n in fam_n.most_common()), "",
         "| match | rush | round | family | real | (a) | (b) mean | (c) | class | strongest | board | response |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for m, r in rows:
        c = cls[id(r)]
        if c is None:
            continue
        L.append(f"| {m} | {r['id']} | {r['round']} | {r['family']} | {r['real']} | {r.get('a_excess')} | "
                 f"{r.get('b_mean')} | {r.get('c_excess')} | {c} | {r.get('strongest')} | "
                 f"{' '.join((r.get('board') or [])[:5])} | {' '.join(r.get('resp_short') or [])} |")
    if errs:
        L += ["", f"First errors: {errs[:5]}"]
    doc = {"counts": dict(cnt), "engine_families": eng_fam.most_common(), "missing": miss.most_common(),
           "family_overkill": {str(f): [fam_eng[f], n] for f, n in fam_n.items()}, "errors": errs[:50]}
    line = (f"overkill: {sum(cnt.values())} over-kills: {dict(cnt)}; ENGINE families {eng_fam.most_common(3)}; "
            f"MODEL missing {miss.most_common(3)}")
    return "\n".join(L) + "\n", {**doc, "line": line}, True


def death_tick(rec: dict[str, Any], d: int) -> int | None:
    off = int(rec.get("tick_offset") or 0)
    for t, lv in (rec.get("lives") or {}).get(str(d)) or []:
        if int(lv) <= 0:
            return int(t) - off
    return None


def job_safety(args: tuple) -> dict[str, Any]:
    mid, rec, where, pos, per_match, seed, per_death = args
    t0 = time.perf_counter()
    out: dict[str, Any] = {"match_id": mid, "rows": [], "error": "", "points": 0}
    try:
        from bloonsim.opponent.belief import Belief
        from bloonsim.search.candidates import generate, hold_candidate
        from bloonsim.search.evaluate import Budget, evaluate
        from bloonsim.trace import dataset as DS
        from bloonsim.trace import positions as POS
        from bloonsim.trace import propos as PP

        types, calib, priors = tables()
        gd = PP.game_data(rec)
        evs = rush_events(rec)
        actions, _ref = DS.load_inputs(Path(where), mid)
        acts: dict[tuple[int, int], list[Any]] = {}
        for ta in actions:
            if type(ta.action).__name__ in ACT_TYPES and not ta.tracker_only:
                acts.setdefault((int(ta.player), int(ta.tick)), []).append(ta)
        crows = [r for r in calib_rows(Path(pos), mid) if r.get("fidelity_ok") is True]
        pts: list[dict[str, Any]] = []
        # recorded deaths: the loser's fidelity-ok rows in the 30 s before
        dead = [d for d in (0, 1) if death_tick(rec, d) is not None]
        prow = Path(pos) / f"{mid}.jsonl"
        if dead and prow.is_file():
            rows = list(POS.iter_rows(prow))
            for d in dead:
                dt = death_tick(rec, d)
                if dt is None:
                    continue
                cand = [r for r in rows if int(r["player"]) == d and dt - PRE_DEATH_TICKS <= int(r["tick"]) < dt
                        and r["fidelity"]["ok"]]
                for r in spread(cand, per_death):
                    pts.append({"kind": "pre_death", "tick": int(r["tick"]), "player": d, "death_tick": dt,
                                "round": int(r["round"]), "next": r["next"], "cash": r["cash"]["me"]})
        surv = [r for r in crows if r.get("kind") == "rush" and not r.get("died") and r["id"] in evs]
        for r in spread(sorted(surv, key=lambda r: (r["tick"], r["id"])), per_match):
            pts.append({"kind": "survived", "tick": int(r["tick"]), "player": int(r["defender"]), "id": r["id"],
                        "end_tick": int(r["end_tick"]), "round": int(r["round"]), "family": r["family"],
                        "real": r["real"]})
        out["points"] = len(pts)
        by: dict[int, list[dict[str, Any]]] = {}
        for p in pts:
            by.setdefault(int(p["tick"]), []).append(p)
        budget = Budget(forks=60, wall_s=900.0, per_candidate=12)
        ords = Ordinals()

        def on_state(t: int, ms: Any) -> None:
            ords.update(ms)
            for p in by.get(t, ()):
                row = dict(p)
                try:
                    ctx = search_ctx(ms, gd, int(p["player"]), seed=seed)
                    belief = Belief(types)
                    w0 = time.perf_counter()
                    if p["kind"] == "survived":
                        plan = recorded_plan(evs[p["id"]], ms, gd)
                        e = evaluate([hold_candidate()], ctx, belief, None, budget, types=types, calib=calib,
                                     priors=priors, p1=plan, horizon_tick=int(p["end_tick"]))[0]
                        row.update(p1_ok=bool(e.p1_ok), leak_p90=float(e.verdict.leak_p90),
                                   margin=float(e.p1_margin), flags=list(e.flags),
                                   p_death=round(float(e.verdict.p_death), 4),
                                   fork_lives=[getattr(o.ours, "lives", None) for o in e.outcomes],
                                   lives0=int(ctx.state.players[int(ctx.me)].lives))
                    else:
                        nx = p["next"] or {}
                        nt = nx.get("tick")
                        actual = miss = None
                        if nt is not None and int(nt) < int(p["death_tick"]):
                            actual, miss = actual_candidate(acts.get((int(p["player"]), int(nt)), []), t, ords, ms,
                                                            str(nx.get("class")))
                        gen = generate(ctx, belief, priors)
                        cands = list(gen) + ([actual] if actual is not None else [])
                        ev = evaluate(cands, ctx, belief, None, budget, types=types, calib=calib, priors=priors)
                        hold = next(e for e in ev if e.candidate.kind == "hold")
                        a_ev = next((e for e in ev if e.candidate.choice == "actual"), None) or hold
                        gens = [e for e in ev if e.candidate.choice != "actual" and "budget" not in e.flags]
                        exists = any(e.p1_ok for e in gens)
                        lethal_exists = None
                        if not exists:
                            lc = generate(ctx, belief, priors, lethal=True)
                            seen = {e.candidate.id for e in ev}
                            ev2 = evaluate([c for c in lc if c.id not in seen], ctx, belief, None, budget,
                                           types=types, calib=calib, priors=priors)
                            lethal_exists = any(e.p1_ok and "budget" not in e.flags for e in ev2)
                        row.update(actual=a_ev.candidate.id, actual_unresolved=miss,
                                   refused=not bool(a_ev.p1_ok), actual_leak_p90=float(a_ev.verdict.leak_p90),
                                   hold_p1=bool(hold.p1_ok), passing_exists=bool(exists),
                                   lethal_exists=lethal_exists, n_candidates=len(gens),
                                   hold_pd=round(float(hold.verdict.p_death), 4),
                                   actual_pd=round(float(a_ev.verdict.p_death), 4),
                                   p1_rush=getattr(ctx.cache.get("p1_rush"), "key", None))
                    row["wall_s"] = round(time.perf_counter() - w0, 2)
                except Exception as e:  # noqa: BLE001
                    row["error"] = f"{type(e).__name__}: {e}"[:200]
                out["rows"].append(row)

        replay(rec, where, by, on_state, gd)
    except Exception as e:  # noqa: BLE001
        import traceback

        out["error"] = f"{type(e).__name__}: {e} | {traceback.format_exc(limit=4)[-600:]}"
    out["wall_s"] = round(time.perf_counter() - t0, 2)
    return out


# ------------------------------------------------------------------------------------------------------------------
# reports
# ------------------------------------------------------------------------------------------------------------------

def _cal_stats(samples: list[tuple[float, float, float, float]]) -> dict[str, Any]:
    """samples (pred mean, q10, q90, real) -> n, bias, MAE, cover80."""
    n = len(samples)
    if not n:
        return {"n": 0, "bias": None, "mae": None, "cover80": None}
    return {"n": n, "bias": round(sum(m - r for m, _a, _b, r in samples) / n, 2),
            "mae": round(sum(abs(m - r) for m, _a, _b, r in samples) / n, 2),
            "cover80": round(sum(1 for _m, a, b, r in samples if a <= r <= b) / n, 3)}


def report_calibration(results: list[dict[str, Any]], meta: dict[str, Any]) -> tuple[str, dict[str, Any], bool]:
    from bloonsim.search.calibration import band_of

    per: dict[str, dict[str, list]] = {"kill": {}, "survive": {}}
    pooled: dict[str, list] = {"kill": [], "survive": []}
    frozen: list[tuple[float, float]] = []
    errors = []
    for res in results:
        for r in res["rows"]:
            if r.get("error"):
                errors.append(f"{res['match_id']}:{r['id']}: {r['error']}")
                continue
            real = float(r["real"])
            cap = float(r.get("lives_before") or 150)
            if r.get("fork_kill") is not None:
                frozen.append((float(r["fork_kill"]), real))
            for side in ("kill", "survive"):
                br = [(float(x[2]), float(x[1])) for x in r.get(side) or [] if x[2] is not None]
                if not br:
                    continue
                vals = [min(cap, v) for v, _w in br]
                ws = [w for _v, w in br]
                m = sum(v * w for v, w in zip(vals, ws)) / (sum(ws) or 1.0)
                s = (m, wq(vals, ws, 0.1), wq(vals, ws, 0.9), real)
                pooled[side].append(s)
                per[side].setdefault(f"{band_of(int(r['round']))}|{r['family']}", []).append(s)
    stats = {side: _cal_stats(pooled[side]) for side in pooled}
    fz = {"n": len(frozen), "bias": round(sum(f - r for f, r in frozen) / len(frozen), 2) if frozen else None,
          "mae": round(sum(abs(f - r) for f, r in frozen) / len(frozen), 2) if frozen else None}
    ok = all(stats[s]["n"] and abs(stats[s]["bias"]) <= PASS_BIAS and stats[s]["cover80"] >= PASS_COVER
             for s in stats)
    L = [f"# Proof 1: calibration with the type sampler (defender b)", "", _meta_line(meta), "",
         "Predicted leak = the six type-sampler branches (belief prior top-3 x q 0.1 / 0.5, weight = belief x 0.5); "
         "bias = weighted mean - real, MAE = |weighted mean - real|, cover80 = real within the weighted q10..q90. "
         "Side kill = the attacker's fork (type defends), survive = the defender's P1 fork (his recorded rush on our "
         "field, our `self_policy` answering: one branch). PLAN §4.1 pass: |bias| <= 5 and cover80 >= 0.75 on both sides.", ""]
    for side in ("kill", "survive"):
        s = stats[side]
        L.append(f"* **{side} pooled** n {s['n']}: bias {s['bias']}, MAE {s['mae']}, cover80 {s['cover80']}")
    L.append(f"* frozen defender (a, W1 calib rows, same rushes) n {fz['n']}: bias {fz['bias']}, MAE {fz['mae']}")
    L.append(f"* point errors: {len(errors)}" + (f" (first: {errors[0]})" if errors else ""))
    L += ["", f"**{'PASS' if ok else 'FAIL'}**", ""]
    for side in ("kill", "survive"):
        L += [f"## {side}", "", "| band | family | n | bias | MAE | cover80 |", "|---|---|---|---|---|---|"]
        for k in sorted(per[side], key=lambda k: (int(k.split("|")[0].split("-")[0]), k)):
            b, fam = k.split("|")
            s = _cal_stats(per[side][k])
            L.append(f"| {b} | {fam} | {s['n']} | {s['bias']} | {s['mae']} | {s['cover80']} |")
        L.append("")
    doc = {"pooled": stats, "frozen": fz, "cells": {side: {k: _cal_stats(v) for k, v in per[side].items()}
                                                      for side in per}, "errors": errors[:50], "pass": ok}
    line = (f"calibration: kill bias {stats['kill']['bias']} cover80 {stats['kill']['cover80']}, survive bias "
            f"{stats['survive']['bias']} cover80 {stats['survive']['cover80']} (n {stats['kill']['n']}) -> "
            f"{'PASS' if ok else 'FAIL'}")
    return "\n".join(L) + "\n", {**doc, "line": line}, ok


FROZEN_NAME = "calibration_frozen.json"


def fit_type_sampled(results: list[dict[str, Any]], pos: Path, report_dir: Path) -> dict[str, Any]:
    """Refit ``search/calibration.json`` (``calibration --fit``): side ``kill`` on this run's forks, one sample per
    type-sampler branch (defender (b): the type defending his field, what the kill verdict cannot know) of every
    recorded rush; side ``survive`` and the natural rounds on the W1 rows of every built match (the resync fork with
    the defender's RECORDED answer: the engine's fidelity on a known response, which is what P1's own answer in the
    fork needs; the self-policy fork of this run's survive column mixes the pro's different answer into the
    residual and is reported, not fitted). The frozen-defender tables in place before the first refit are kept
    beside it as ``calibration_frozen.json`` (reference only)."""
    from bloonsim.search import calibration as CAL
    from bloonsim.trace import positions as POS

    frozen = CAL.CALIBRATION_PATH.with_name(FROZEN_NAME)
    if CAL.CALIBRATION_PATH.is_file() and not frozen.is_file():
        frozen.write_text(CAL.CALIBRATION_PATH.read_text(encoding="utf-8"), encoding="utf-8")
    rows: list[dict[str, Any]] = []
    ex_samples: list[tuple] = []
    for res in results:
        for r in res["rows"]:
            if r.get("error") or r.get("real") is None:
                continue
            base = {"kind": "rush", "match_id": res["match_id"], "id": r["id"], "round": int(r["round"]),
                    "family": r["family"], "real": int(r["real"]), "fidelity_ok": True}
            for br in r.get("kill") or ():
                key, leak = br[0], br[2]
                if leak is not None:
                    rows.append({**base, "fork_kill": int(leak), "fork_survive": None, "branch": key})
                if len(br) > 3 and br[3] is not None and r.get("died") is not None:
                    ex_samples.append((int(r["round"]), int(br[3]), bool(r["died"]),
                                       br[4] if len(br) > 4 else None, r.get("strongest"),
                                       f"{res['match_id']}:{r['id']}"))
    for mid in POS.load_index(pos):
        for x in calib_rows(pos, mid):
            rows.append(x if x.get("kind") == "natural" else {**x, "fork_kill": None})
    doc = CAL.fit(rows)
    if ex_samples:
        doc["kill_excess"] = CAL.fit_kill_excess(ex_samples)
    elif CAL.CALIBRATION_PATH.is_file():  # a report without excess readings keeps the packaged table's
        old = json.loads(CAL.CALIBRATION_PATH.read_text(encoding="utf-8")).get("kill_excess")
        if old:
            doc["kill_excess"] = old
    doc.update(n_errors=0, defender="kill: type-sampled (b), belief top-3 x q 0.1/0.5 defending (tools/proof.py "
               "calibration); kill_excess: P(real death | excess bin) of the same branches (his lives unbounded); "
               "survive + natural: the W1 rows (resync fork with the defender's recorded answer)",
               build="tools/proof.py calibration --fit", frozen_reference=FROZEN_NAME)
    CAL.CALIBRATION_PATH.write_text(json.dumps(doc, sort_keys=True, separators=(",", ":")) + "\n", encoding="utf-8")
    (Path(report_dir) / "calibration_fit.md").write_text(CAL.report_markdown(doc), encoding="utf-8")
    return doc


def fit_kill_all_from(results: list[dict[str, Any]]) -> dict[str, Any]:
    """Step 3: the rush-level ``kill_all`` table (``calibration.fit_kill_all``) from a calibration report's rows (one
    sample per rush whose every type-sampled branch's excess is >= 0: its smallest excess), written into
    ``search/calibration.json`` beside the other tables (nothing else refit). Returns the table."""
    from bloonsim.search import calibration as CAL

    samples = []
    for res in results:
        for r in res["rows"]:
            if r.get("error") or r.get("died") is None:
                continue
            ex = [br[3] for br in (r.get("kill") or ()) if len(br) > 3]
            if not ex or any(x is None for x in ex) or min(ex) < 0:
                continue
            samples.append((int(r["round"]), float(min(ex)), bool(r["died"]), r.get("strongest")))
    ka = CAL.fit_kill_all(samples)
    ka["source"] = "tools/proof.py calibration --fit-kill-all (the last calibration report's type-sampled forks)"
    doc = json.loads(CAL.CALIBRATION_PATH.read_text(encoding="utf-8"))
    doc["kill_all"] = ka
    CAL.CALIBRATION_PATH.write_text(json.dumps(doc, sort_keys=True, separators=(",", ":")) + "\n", encoding="utf-8")
    return ka


def kill_all_lines(ka: dict[str, Any]) -> str:
    L = [f"kill_all: {ka['n_rushes']} all-kill rushes, {ka['kills']} real kills; P(kill) by smallest excess",
         "| row | n | " + " | ".join(ka["labels"]) + " |"]
    for name, row in [("pooled", ka["pooled"])] + sorted(ka["bands"].items()) + sorted(ka["cells"].items()):
        cells = [f"{p:.2f} ({k}/{n})" for p, k, n in zip(row["p"], row["k_bin"], row["n_bin"])]
        L.append(f"| {name} | {row['n']} | " + " | ".join(cells) + " |")
    return "\n".join(L)


def report_kill(results: list[dict[str, Any]], meta: dict[str, Any]) -> tuple[str, dict[str, Any], bool]:
    rows = [r for res in results for r in res["rows"] if not r.get("error")]
    errs = [f"{res['match_id']}:{r['id']}: {r['error']}" for res in results for r in res["rows"] if r.get("error")]
    tp = sum(1 for r in rows if r["p3_ok"] and r["died"])
    fp = sum(1 for r in rows if r["p3_ok"] and not r["died"])
    fn = sum(1 for r in rows if not r["p3_ok"] and r["died"])
    pp, pos_ = tp + fp, tp + fn
    prec = tp / pp if pp else None
    rec_ = tp / pos_ if pos_ else None
    ok = prec is not None and rec_ is not None and prec >= PASS_PRECISION and rec_ >= PASS_RECALL
    fork_kill = sum(1 for r in rows if r["died"] and any(r.get("fork_dead") or ()))
    # the uncalibrated verdict: every branch fork kills
    raw = [bool(r.get("fork_dead")) and all(r["fork_dead"]) for r in rows]
    rtp = sum(1 for r, x in zip(rows, raw) if x and r["died"])
    rpp = sum(raw)
    from bloonsim.search.evaluate import P3_MIN

    # the rule's parts: (a) every branch leaves his lives <= 0 at H, (b) the calibrated P(kill) >= P3_MIN, (c) EV > 0
    def _pr(sel: Callable[[dict[str, Any]], bool]) -> str:
        k = sum(1 for r in rows if sel(r) and r["died"])
        n = sum(1 for r in rows if sel(r))
        return f"precision {share(k, n)}, recall {share(k, pos_)}"

    L = ["# Proof 2: kill truth (P3 verdict vs the recorded outcome)", "", _meta_line(meta), "",
         "`search.evaluate` on the recorded sends as the only attack candidate at the sender's position (belief "
         "prior, no P1 branch, horizon = the rush window's end). \"Guaranteed\" = the policy's `p3_ok` (PLAN §2 P3, "
         f"drain-and-kill): (a) his lives <= 0 at H under every modelled branch, (b) the calibrated P(kill) >= "
         f"{P3_MIN}, (c) EV > 0. PLAN §4.2 pass: precision >= 0.9, recall >= 0.5.", "",
         f"* rushes evaluated: {len(rows)} ({pos_} killed, {len(rows) - pos_} did not); errors {len(errs)}",
         f"* p3_ok: {pp} (true {tp}, false {fp}); killed rushes p3 missed: {fn}",
         f"* precision: {share(tp, pp)}", f"* recall: {share(tp, pos_)}",
         f"* (a) alone: {_pr(lambda r: bool(r.get('all_kill')))}",
         f"* (a) + (b): {_pr(lambda r: bool(r.get('all_kill')) and float(r.get('p_kill_ev') or 0) >= P3_MIN)}",
         f"* (b) alone: {_pr(lambda r: float(r.get('p_kill_ev') or 0) >= P3_MIN)}",
         f"* EV > 0 (the pressure ranking's entry): {_pr(lambda r: float(r.get('ev') or 0) > 0)}",
         f"* forced spend estimate p50 / p90: {pct([float(r.get('forced_spend') or 0) for r in rows], 0.5)} / "
         f"{pct([float(r.get('forced_spend') or 0) for r in rows], 0.9)}",
         f"* killed rushes where at least one branch fork killed: {fork_kill} / {pos_}",
         f"* uncalibrated verdict (every branch fork kills): precision {share(rtp, rpp)}, recall {share(rtp, pos_)}",
         f"* p_kill_ev (the P3 statistic: belief mean of P(real death | excess bin)) of the killed rushes: p50 "
         f"{pct([r['p_kill_ev'] for r in rows if r['died']], 0.5)}; of the others p90 "
         f"{pct([r['p_kill_ev'] for r in rows if not r['died']], 0.9)}",
         f"* wall per evaluation p50 {pct([r['wall_s'] for r in rows], 0.5)} s, p95 {pct([r['wall_s'] for r in rows], 0.95)} s",
         "", f"**{'PASS' if ok else 'FAIL'}**", "",
         "| match | rush | round | family | died | real | p3_ok | all_kill | p_kill_ev | EV | forced $ | fork excess |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for res in results:
        for r in res["rows"]:
            if r.get("error") or not (r["died"] or r["p3_ok"] or r.get("all_kill")):
                continue
            L.append(f"| {res['match_id']} | {r['id']} | {r['round']} | {r['family']} | {r['died']} | {r['real']} | "
                     f"{r['p3_ok']} | {r.get('all_kill')} | {r['p_kill_ev']} | {r.get('ev')} | "
                     f"{r.get('forced_spend')} | {r.get('fork_excess')} |")
    if errs:
        L += ["", f"First errors: {errs[:5]}"]
    line = (f"kill-truth: precision {prec if prec is None else round(prec, 3)} ({tp}/{pp}), recall "
            f"{rec_ if rec_ is None else round(rec_, 3)} ({tp}/{pos_}) over {len(rows)} rushes -> "
            f"{'PASS' if ok else 'FAIL'}")
    return "\n".join(L) + "\n", {"tp": tp, "fp": fp, "fn": fn, "n": len(rows), "precision": prec, "recall": rec_,
                                 "errors": errs[:50], "pass": ok, "line": line}, ok


def report_safety(results: list[dict[str, Any]], meta: dict[str, Any]) -> tuple[str, dict[str, Any], bool]:
    rows = [r for res in results for r in res["rows"] if not r.get("error")]
    errs = [f"{res['match_id']}:{r.get('tick')}: {r['error']}" for res in results for r in res["rows"]
            if r.get("error")]
    pre = [r for r in rows if r["kind"] == "pre_death"]
    sv = [r for r in rows if r["kind"] == "survived"]
    ref = sum(1 for r in pre if r["refused"])
    exist = sum(1 for r in pre if r["passing_exists"] or r.get("lethal_exists"))
    hold_fail = sum(1 for r in pre if not r["hold_p1"])
    passed = sum(1 for r in sv if r["p1_ok"])
    r_ref = ref / len(pre) if pre else None
    r_pass = passed / len(sv) if sv else None
    ok = r_ref is not None and r_pass is not None and r_ref >= PASS_REFUSE and r_pass >= PASS_SURVIVE
    L = ["# Proof 3: safety truth (P1 vs recorded deaths and survivals)", "", _meta_line(meta), "",
         "Pre-death = the loser's fidelity-ok rows in the 30 s before the death: P1 (his best affordable rush, "
         "`p1=\"auto\"`) on the record's next action(s) as a candidate (none due before the death: the hold), and "
         "whether a generated (else lethal-regenerated) candidate passes P1. Survived = the defender at the rush's "
         "first send: the hold with the recorded rush as the P1 plan. PLAN §4.3 pass: refuses >= 0.8, passes >= 0.9.",
         "", f"* pre-death positions: {len(pre)} in {len({(r.get('player'), r.get('death_tick')) for r in pre})} deaths",
         f"* P1 refuses the actual spend: {share(ref, len(pre))}",
         f"* hold fails P1: {share(hold_fail, len(pre))}",
         f"* a P1-passing response existed (generated or lethal): {share(exist, len(pre))}",
         f"* survived rushes: P1 passes the hold: {share(passed, len(sv))}",
         f"* errors: {len(errs)}" + (f" (first: {errs[0]})" if errs else ""),
         "", f"**{'PASS' if ok else 'FAIL'}**", "",
         "| match | tick | death | round | actual | refused | hold P1 | hold pd | actual pd | passing exists | "
         "lethal exists | p1 rush |", "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for res in results:
        for r in res["rows"]:
            if r.get("error") or r["kind"] != "pre_death":
                continue
            L.append(f"| {res['match_id']} | {r['tick']} | {r['death_tick']} | {r['round']} | {r['actual']} | "
                     f"{r['refused']} | {r['hold_p1']} | {r.get('hold_pd')} | {r.get('actual_pd')} | "
                     f"{r['passing_exists']} | {r.get('lethal_exists')} | {r.get('p1_rush')} |")
    fails = [(res["match_id"], r) for res in results for r in res["rows"]
             if not r.get("error") and r["kind"] == "survived" and not r["p1_ok"]]
    if fails:
        L += ["", "Survived rushes P1 failed (first 20):", "",
              "| match | rush | round | family | real | lives | fork lives | leak p90 | p death |",
              "|---|---|---|---|---|---|---|---|---|"]
        for mid, r in fails[:20]:
            L.append(f"| {mid} | {r['id']} | {r['round']} | {r['family']} | {r['real']} | {r.get('lives0')} | "
                     f"{r.get('fork_lives')} | {r['leak_p90']} | {r.get('p_death')} |")
    line = (f"safety-truth: refuses {r_ref if r_ref is None else round(r_ref, 3)} ({ref}/{len(pre)}) of pre-death, "
            f"passes {r_pass if r_pass is None else round(r_pass, 3)} ({passed}/{len(sv)}) of survived -> "
            f"{'PASS' if ok else 'FAIL'}")
    return "\n".join(L) + "\n", {"pre_death": len(pre), "refused": ref, "exists": exist, "survived": len(sv),
                                 "passed": passed, "errors": errs[:50], "pass": ok, "line": line}, ok


def _meta_line(meta: dict[str, Any]) -> str:
    return (f"Run {meta['started']}: {meta['matches']} of {meta['available']} matches (`--limit {meta['limit']}`, "
            f"`--per-match {meta['per_match']}`), {meta['points']} points, {meta['workers']} workers, wall "
            f"{meta['wall_s']:.0f} s; projected full run ({meta['available']} matches, ~{meta.get('full_points')} "
            f"points) ~{meta['projected_s'] / 60:.0f} min. Errors (match): {meta['match_errors']}.")


# ------------------------------------------------------------------------------------------------------------------
# replay decisions (sequential replays, the 8-worker fork pool)
# ------------------------------------------------------------------------------------------------------------------

def _pro_class(row: dict[str, Any]) -> str:
    nx = row.get("next") or {}
    if nx.get("tick") is None or int(nx["tick"]) - int(row["tick"]) > HOLD_TICKS:
        return "hold"
    c = str(nx.get("class") or "none")
    return {"eco_send": "economy", "none": "hold"}.get(c, c)


def _econ(read: Any, rnd: int, gd: Any) -> float:
    from bloonsim.search.value import economy

    return float(economy(replace(read, uncollected=0.0, expired=0.0, sell=0.0), int(rnd), gd))


def run_decisions(sel: list[dict[str, Any]], where: dict[str, Path], pos: Path, a: Any) -> tuple[list, float]:
    from bloonsim.decision.forkpool import executor_for
    from bloonsim.opponent.belief import Belief
    from bloonsim.search import root
    from bloonsim.search.evaluate import Budget
    from bloonsim.search.value import SideRead
    from bloonsim.trace import positions as POS
    from bloonsim.trace import propos as PP

    types, calib, priors = tables()
    budget = Budget(forks=int(a.forks), wall_s=float(a.wall), per_candidate=8)
    results = []
    pool = None
    t_all = time.perf_counter()
    for rec in sel:
        mid = rec["match_id"]
        t0 = time.perf_counter()
        res: dict[str, Any] = {"match_id": mid, "rows": [], "error": "", "points": 0}
        try:
            gd = PP.game_data(rec)
            pool = executor_for(int(a.workers), gd)  # the shared pool, replaced when the match's GameData differs
            allrows = list(POS.iter_rows(Path(pos) / f"{mid}.jsonl"))
            by_p: dict[int, list[dict[str, Any]]] = {0: [], 1: []}
            for r in allrows:
                by_p[int(r["player"])].append(r)
            ok = [r for r in allrows if r["fidelity"]["ok"]]
            if a.rounds:
                ok = [r for r in ok if int(a.rounds[0]) <= int(r["round"]) <= int(a.rounds[1])]
            pick = spread(ok, a.per_match)
            res["points"] = len(pick)
            by: dict[int, list[dict[str, Any]]] = {}
            for r in pick:
                by.setdefault(int(r["tick"]), []).append(r)
            states = {p: root.RootState.new(int(a.seed) + p) for p in (0, 1)}
            mb = MatchBeliefs(rec, gd, types)
            caches: dict[int, dict] = {0: {}, 1: {}}

            def pro_e(p: int, tick: int, rnd: int) -> float | None:
                rs = [r for r in by_p[p] if int(r["tick"]) <= int(tick)]
                if not rs:
                    return None
                r = rs[-1]
                read = SideRead(lives=int(r["lives"]["me"]), cash=float(r["cash"]["me"] or 0.0),
                                income=float(r["income"]["me"] or 0.0),
                                bank=float(sum(b for _i, b in r["bank"]["me"] or [] if b is not None)),
                                farm_rate=float(r["farm_rate"]["me"] or 0.0))
                return _econ(read, rnd, gd)

            def on_state(t: int, ms: Any) -> None:
                mb.on_state(t, ms)
                for r in by.get(t, ()):
                    p = int(r["player"])
                    row = {"tick": t, "player": p, "round": int(r["round"]), "pro": _pro_class(r),
                           "next": (r.get("next") or {}).get("type")}
                    try:
                        ctx = search_ctx(ms, gd, p, seed=int(a.seed), cache=caches[p], budget=budget)
                        bel = mb.belief(p) if POSTERIOR else Belief(types)
                        d = root.decide(ctx, bel, pool, state=states[p], types=types, calib=calib,
                                        priors=priors, budget=budget)
                        row["wall_split"] = dict(ctx.cache.get("wall_split") or {})
                        c = d.chosen.candidate if d.chosen is not None else None
                        row.update(ours=c.kind if c is not None else "hold", chosen=c.id if c is not None else None,
                                   how=d.how, wall_s=round(float(d.wall_s), 3), forks=int(d.forks),
                                   n_cands=len(d.evaluations), flags=list(d.flags),
                                   n_trunc=sum(1 for e in d.evaluations if not e.cached for o in e.outcomes
                                               if o.truncated))
                        # D: the P1 / P3 numbers of the choice and the hold, the P1 rushes, the pro's next action
                        hold = next((e for e in d.evaluations if e.candidate.kind == "hold"), None)
                        ch = d.chosen
                        info = ctx.cache.get("p1_info") or {}
                        row.update(pro_next=(r.get("next") or {}), lives=int(r["lives"]["me"]),
                                   cash=r["cash"]["me"],
                                   hold_pd=None if hold is None else round(float(hold.verdict.p_death), 4),
                                   ch_pd=None if ch is None else round(float(ch.verdict.p_death), 4),
                                   ch_pk=None if ch is None else round(float(ch.verdict.p_kill_ev), 4),
                                   ch_pdf=None if ch is None else round(float(ch.verdict.p_death_future), 4),
                                   hold_pdf=None if hold is None else round(float(hold.verdict.p_death_future), 4),
                                   ch_score=None if ch is None else round(float(ch.score), 4),
                                   hold_score=None if hold is None else round(float(hold.score), 4),
                                   rushes=info.get("rushes"), p_none=info.get("p_none"),
                                   n_pass=sum(1 for e in d.evaluations if e.p1_ok),
                                   kinds_pass=sorted({e.candidate.kind for e in d.evaluations if e.p1_ok}))
                        outs = [o for o in (d.chosen.outcomes if d.chosen is not None else ())
                                if not o.error and o.branch.kind == "belief" and o.ours is not None]
                        if outs:
                            end = max(int(o.end_tick) for o in outs)
                            e_ours = sum(_econ(o.ours, int(r["round"]), gd) for o in outs) / len(outs)
                            e_pro = pro_e(p, end, int(r["round"]))
                            if e_pro:
                                row["econ_dist"] = round((e_ours - e_pro) / max(1.0, abs(e_pro)), 4)
                                row["econ"] = [round(e_ours, 1), round(e_pro, 1), end]
                    except Exception as e:  # noqa: BLE001
                        row["error"] = f"{type(e).__name__}: {e}"[:200]
                    res["rows"].append(row)
                    print(f"  {mid} t{t} r{row['round']} p{p}: pro {row['pro']} ours {row.get('ours')} "
                          f"({row.get('how')}) wall {row.get('wall_s')} s forks {row.get('forks')} "
                          f"trunc {row.get('n_trunc')} {row.get('flags')} "
                          f"{row.get('error', '')[:120]}")

            replay(rec, str(where[mid]), set(by) | mb.ticks(), on_state, gd)
        except Exception as e:  # noqa: BLE001
            import traceback

            res["error"] = f"{type(e).__name__}: {e} | {traceback.format_exc(limit=4)[-600:]}"
        res["wall_s"] = round(time.perf_counter() - t0, 2)
        print(f"{mid}: {res['points']} decisions in {res['wall_s']} s {res['error'][:200]}")
        results.append(res)
    return results, time.perf_counter() - t_all


def report_decisions(results: list[dict[str, Any]], meta: dict[str, Any]) -> tuple[str, dict[str, Any], bool]:
    rows = [r for res in results for r in res["rows"] if not r.get("error")]
    errs = [f"{res['match_id']}:{r['tick']}: {r['error']}" for res in results for r in res["rows"] if r.get("error")]
    agree = sum(1 for r in rows if r["ours"] == r["pro"])
    classes = ("hold", "economy", "defence", "attack")
    conf = {p: {o: 0 for o in classes} for p in classes}
    for r in rows:
        if r["pro"] in conf and r["ours"] in conf[r["pro"]]:
            conf[r["pro"]][r["ours"]] += 1
    walls = [r["wall_s"] for r in rows]
    by_r: dict[int, list[float]] = {}
    for r in rows:
        if r.get("econ_dist") is not None:
            by_r.setdefault(int(r["round"]), []).append(float(r["econ_dist"]))
    hows: dict[str, int] = {}
    for r in rows:
        hows[r["how"]] = hows.get(r["how"], 0) + 1
    stages = ("generate", "p1_rushes", "branches", "batch_submit", "batch_wait", "verdict", "root")
    split = {s: [float((r.get("wall_split") or {}).get(s, 0.0)) for r in rows] for s in stages}
    split_line = ", ".join(f"{s} p50 {pct(v, 0.5)} p95 {pct(v, 0.95)}" for s, v in split.items())
    L = ["# Proof 4: replay decisions (root.decide at the pro's positions)", "", _meta_line(meta), "",
         f"Budget: {meta.get('budget')}. Pro class = `next.class` within {HOLD_TICKS} ticks (eco_send -> economy), "
         "else hold. Economy pro-distance = (our chosen candidate's fork-end E - the pro's recorded E at that tick) / "
         "the pro's E (E without the uncollected / sell-back terms). No pass threshold.", "",
         f"* decisions: {len(rows)}, errors {len(errs)}" + (f" (first: {errs[0]})" if errs else ""),
         f"* agreement with the pro's action class: {share(agree, len(rows))}",
         f"* wall per decision: p50 {pct(walls, 0.5)} s, p95 {pct(walls, 0.95)} s, max {max(walls) if walls else None} s",
         f"* how: {hows}", f"* wall split (s): {split_line}",
         f"* chosen p_death_future (DEATH_COST term) p50 {pct([float(r.get('ch_pdf') or 0) for r in rows], 0.5)} "
         f"p90 {pct([float(r.get('ch_pdf') or 0) for r in rows], 0.9)}",
         "", "Confusion (rows = pro, columns = ours):", "",
         "| pro \\ ours | " + " | ".join(classes) + " |", "|---|" + "---|" * len(classes)]
    for p in classes:
        L.append(f"| {p} | " + " | ".join(str(conf[p][o]) for o in classes) + " |")
    L += ["", "| round | n | econ pro-distance p50 | p10 | p90 |", "|---|---|---|---|---|"]
    for rnd in sorted(by_r):
        xs = by_r[rnd]
        L.append(f"| {rnd} | {len(xs)} | {pct(xs, 0.5)} | {pct(xs, 0.1)} | {pct(xs, 0.9)} |")
    # D: the worst disagreements (the pro defended and we did not, then he attacked and we did not, then the rest;
    # within a class the hold's P1 death probability first)
    sev = {("defence", "hold"): 5, ("defence", "economy"): 5, ("defence", "attack"): 4, ("attack", "hold"): 3,
           ("attack", "economy"): 3, ("attack", "defence"): 2, ("economy", "defence"): 2, ("hold", "defence"): 2,
           ("hold", "attack"): 2}
    bad = sorted((r for res in results for r in res["rows"] if not r.get("error") and r["ours"] != r["pro"]),
                 key=lambda r: (-sev.get((r["pro"], r["ours"]), 1), -float(r.get("hold_pd") or 0.0)))
    L += ["", "Worst disagreements (first 10):", "",
          "| match | tick | round | lives | cash | pro (next) | ours (how) | hold pd | chosen pd | chosen p_kill | "
          "score ch / hold | P1-passing kinds | P1 rushes (p) | p_none |", "|---|" * 1 + "---|" * 13]
    mids = {id(r): res["match_id"] for res in results for r in res["rows"]}
    for r in bad[:10]:
        nx = r.get("pro_next") or {}
        L.append(f"| {mids.get(id(r))} | {r['tick']} | {r['round']} | {r.get('lives')} | {r.get('cash')} | "
                 f"{r['pro']} ({nx.get('type')} {nx.get('class')} @{nx.get('tick')}) | {r.get('chosen')} ({r['how']}) | "
                 f"{r.get('hold_pd')} | {r.get('ch_pd')} | {r.get('ch_pk')} | {r.get('ch_score')} / "
                 f"{r.get('hold_score')} | {r.get('kinds_pass')} | {r.get('rushes')} | {r.get('p_none')} |")
    line = (f"replay-decisions: agreement {agree}/{len(rows)}"
            f"{'' if not rows else f' = {agree / len(rows):.3f}'}, wall p50 {pct(walls, 0.5)} s p95 "
            f"{pct(walls, 0.95)} s, lethal {hows.get('lethal', 0)}, wall-flagged "
            f"{sum(1 for r in rows if 'wall' in (r.get('flags') or ()))} (reported, no threshold)")
    line += f" | split p95 {({s: pct(v, 0.95) for s, v in split.items()})}"
    return "\n".join(L) + "\n", {"n": len(rows), "agree": agree, "confusion": conf, "wall_p50": pct(walls, 0.5),
                                 "wall_p95": pct(walls, 0.95), "econ_by_round": {k: pct(v, 0.5) for k, v in
                                                                                 by_r.items()},
                                 "errors": errs[:50], "line": line}, True


# ------------------------------------------------------------------------------------------------------------------
# driver
# ------------------------------------------------------------------------------------------------------------------

def _select(ds: Path, pos: Path, a: Any, prefer: Callable[[dict[str, Any]], Any] | None = None) \
        -> tuple[list[dict[str, Any]], dict[str, Path], int]:
    from bloonsim.trace import positions as POS
    from bloonsim.trace import propos as PP

    recs, where = POS.load_records(ds)
    sel, _skipped = PP.select_records(recs, rooms="pro")
    built = set(POS.load_index(pos))
    sel = [r for r in sel if r["match_id"] in built]
    if a.matches:
        want = set(a.matches)
        sel = [r for r in recs if r["match_id"] in want]
    avail = len(sel)
    sel = sorted(sel, key=lambda r: r["match_id"])
    if prefer is not None:
        sel = sorted(sel, key=prefer)
    if a.limit:
        sel = sel[: a.limit]
    return sel, where, avail


def _run_pool(fn: Callable, jobs: list[tuple], workers: int) -> list[dict[str, Any]]:
    out = []
    t0 = time.time()
    if workers > 1 and len(jobs) > 1:
        import multiprocessing as mp

        with mp.get_context("spawn").Pool(min(workers, len(jobs)), maxtasksperchild=4) as pool:
            for res in pool.imap_unordered(fn, jobs):
                print(f"{res['match_id']}: {res['points']} points, {len(res['rows'])} rows in {res['wall_s']} s "
                      f"(elapsed {time.time() - t0:.0f} s) {res['error'][:300]}")
                out.append(res)
    else:
        for j in jobs:
            res = fn(j)
            print(f"{res['match_id']}: {res['points']} points in {res['wall_s']} s {res['error'][:300]}")
            out.append(res)
    return sorted(out, key=lambda r: r["match_id"])


def _projected(results: list[dict[str, Any]], workers: int, full_points: int, avail: int) -> float:
    """Full-run wall: (every match's replay + every point's forks) / workers, from this run's mean replay cost per
    match (the match wall minus its points' walls) and mean cost per point."""
    pts = [float(r.get("wall_s") or 0.0) for res in results for r in res["rows"] if r.get("wall_s") is not None]
    per_pt = sum(pts) / len(pts) if pts else 0.0
    replays = [max(0.0, float(res.get("wall_s") or 0.0) - sum(float(r.get("wall_s") or 0.0) for r in res["rows"]))
               for res in results]
    per_match = sum(replays) / len(replays) if replays else 0.0
    return (per_match * avail + per_pt * full_points) / max(1, workers)


def main(argv: list[str] | None = None) -> int:
    from bloonsim.trace import dataset as DS
    from bloonsim.trace import positions as POS

    ap = argparse.ArgumentParser(prog="tools/proof.py", description=__doc__.split("\n")[0])
    ap.add_argument("report", choices=REPORTS)
    ap.add_argument("--dataset", type=Path, default=None)
    ap.add_argument("--positions", type=Path, default=None)
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--matches", nargs="+", default=None)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--limit", type=int, default=None, help="matches")
    ap.add_argument("--per-match", type=int, default=None, help="points per match (spread)")
    ap.add_argument("--per-death", type=int, default=3, help="safety-truth: pre-death positions per death")
    ap.add_argument("--forks", type=int, default=40, help="replay-decisions: forks per decision")
    ap.add_argument("--wall", type=float, default=1.5, help="replay-decisions: wall s per decision")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--rounds", type=int, nargs=2, default=None, metavar=("LO", "HI"),
                    help="replay-decisions: only the positions of rounds LO..HI")
    ap.add_argument("--fit", action="store_true",
                    help="calibration: refit search/calibration.json on this run's type-sampled forks")
    ap.add_argument("--from-report", action="store_true",
                    help="calibration --fit: refit from the last report's forks (no new run)")
    ap.add_argument("--fit-kill-all", action="store_true",
                    help="calibration: fit only the rush-level kill_all table from the last calibration report's "
                         "forks (no new run) into search/calibration.json")
    a = ap.parse_args(argv)
    ds = (a.dataset or Path(DS.default_dataset_dir())).resolve()
    pos = (a.positions or ds / POS.POSITIONS_V6).resolve()
    out = (a.out or ds / "reports").resolve()
    out.mkdir(parents=True, exist_ok=True)
    started = time.strftime("%Y-%m-%dT%H:%M:%S")
    t0 = time.time()

    def died_first(r: dict[str, Any]) -> Any:
        return (0 if any(c.get("died") and c.get("kind") == "rush" and c.get("fidelity_ok")
                         for c in calib_rows(pos, r["match_id"])) else 1, r["match_id"])

    if a.report == "calibration" and a.fit_kill_all:
        prev = json.loads((out / "calibration.json").read_text(encoding="utf-8"))
        ka = fit_kill_all_from(prev["results"])
        print(kill_all_lines(ka))
        return 0
    if a.report == "calibration" and a.fit and a.from_report:
        prev = json.loads((out / "calibration.json").read_text(encoding="utf-8"))
        fd = fit_type_sampled(prev["results"], pos, out)
        print("refit from the last calibration report: " + "; ".join(
            f"{s} n {(fd['pooled'].get(s) or {}).get('n')} bias_cal {(fd['pooled'].get(s) or {}).get('bias_cal')} "
            f"cover80 {(fd['pooled'].get(s) or {}).get('cover80')}" for s in ("kill", "survive")))
        return 0
    prefer = died_first if a.report in ("kill-truth", "safety-truth", "overkill") else None
    sel, where, avail = _select(ds, pos, a, prefer)
    print(f"proof {a.report}: {len(sel)} of {avail} matches, per-match {a.per_match}, workers {a.workers}")
    if a.report == "replay-decisions":
        results, wall = run_decisions(sel, where, pos, a)
        full = sum(e.get("fidelity_ok_rows", 0) for e in POS.load_index(pos).values())
        proj = _projected(results, 1, full, avail)  # sequential replays, one decision at a time
        meta_extra = {"budget": f"forks {a.forks}, wall {a.wall} s, pool {a.workers} workers", "full_points": full}
        report_fn = report_decisions
    else:
        fn = {"calibration": job_calibration, "kill-truth": job_kill, "safety-truth": job_safety,
              "overkill": job_overkill}[a.report]
        jobs = []
        for r in sel:
            base = (r["match_id"], r, str(where[r["match_id"]]), str(pos), a.per_match, int(a.seed))
            jobs.append(base + ((int(a.per_death),) if a.report == "safety-truth" else ()))
        results = _run_pool(fn, jobs, int(a.workers))
        wall = time.time() - t0
        all_rush = sum(1 for e in POS.load_index(pos) for c in calib_rows(pos, e)
                       if c.get("kind") == "rush" and c.get("fidelity_ok") is True)
        proj = _projected(results, int(a.workers), all_rush, avail)
        meta_extra = {"full_points": all_rush}
        report_fn = {"calibration": report_calibration, "kill-truth": report_kill, "overkill": report_overkill,
                     "safety-truth": report_safety}[a.report]
    meta = {"started": started, "matches": len(results), "available": avail, "limit": a.limit,
            "per_match": a.per_match, "points": sum(r["points"] for r in results), "workers": a.workers,
            "wall_s": time.time() - t0, "projected_s": proj,
            "match_errors": [f"{r['match_id']}: {r['error'][:160]}" for r in results if r["error"]][:5], **meta_extra}
    md, doc, ok = report_fn(results, meta)
    if a.report == "calibration" and a.fit:
        fd = fit_type_sampled(results, pos, out)
        fit_lines = []
        for side in ("kill", "survive"):
            p = fd["pooled"].get(side) or {}
            fit_lines.append(f"* refit **{side}** (held-out 2-fold by match) n {p.get('n')}: raw bias {p.get('bias')}, "
                             f"MAE {p.get('mae')}; calibrated bias_cal {p.get('bias_cal')}, MAE_cal {p.get('mae_cal')}, "
                             f"cover80 {p.get('cover80')}")
        ke = fd.get("kill_excess") or {}
        if ke:
            fit_lines += ["", "P(real death | excess bin) (`kill_excess`, excess = fork leak - his lives, his lives "
                          "unbounded):", "", "| band | n | " + " | ".join(ke["labels"]) + " |",
                          "|---|---|" + "---|" * len(ke["labels"])]
            for b, row in [("pooled", ke["pooled"])] + sorted(ke["bands"].items(),
                                                               key=lambda kv: int(kv[0].split("-")[0])):
                fit_lines.append(f"| {b} | {row['n']} | " + " | ".join(
                    f"{p:.2f} ({k}/{n})" for p, k, n in zip(row["p"], row["k_bin"], row["n_bin"])) + " |")
            fd_ = ke.get("death_frac_diag") or {}
            if fd_:
                e = fd_["edges"]
                labs = [f"<{e[0]}"] + [f"{a}..{b}" for a, b in zip(e, e[1:])] + [f">={e[-1]}"]
                fit_lines += ["", "Diagnostic, fork kills only: P(real death | death fraction) = " + ", ".join(
                    f"{lb} {k}/{n}" for lb, k, n in zip(labs, fd_["k"], fd_["n"]))]
        md += "\n## Refit (search/calibration.json)\n\n" + "\n".join(fit_lines) + "\n"
        doc["refit"] = {s: fd["pooled"].get(s) for s in ("kill", "survive")}
        doc["line"] += " | refit " + "; ".join(
            f"{s} bias_cal {(fd['pooled'].get(s) or {}).get('bias_cal')} cover80 "
            f"{(fd['pooled'].get(s) or {}).get('cover80')}" for s in ("kill", "survive"))
    name = a.report
    (out / f"{name}.md").write_text(md, encoding="utf-8")
    (out / f"{name}.json").write_text(json.dumps({"meta": meta, **doc, "results": results}, default=str,
                                                 sort_keys=True), encoding="utf-8")
    print(f"report: {out / (name + '.md')}")
    print(f"wall {meta['wall_s']:.0f} s, projected full run ~{proj / 60:.0f} min")
    print(doc["line"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
