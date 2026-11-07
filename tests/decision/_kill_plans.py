"""Kill plans rebuilt from the decision log, for the ``KillFinder`` tests on recorded positions. Copied verbatim from
``tools/kill_truth.py`` at bbeff39a (the tool is archived: archive/orphans/tools/kill_truth.py; ``tools/proof.py
kill-truth`` is the report now)."""

from __future__ import annotations

from typing import Any


def plan_from_dict(pl: dict[str, Any]) -> Any:
    """A ``RushPlan`` from a fork record's ``question.plan`` (``queries.plan_dict``): the sends from the composition,
    the logged purchase / boost / first-spawn ticks (wave starts / pops are not logged: the horizon is the fork's)."""
    from bloonsim.analysis._core import SendOrder
    from bloonsim.decision.rushes import RushPlan

    sends = []
    for key, n in pl.get("composition") or ():
        base, *mods = str(key).split("+")
        sends += [SendOrder(base, camo="c" in mods, regrow="r" in mods)] * int(n)
    pts = tuple(int(t) for t in pl.get("purchase_ticks") or ())
    if len(pts) != len(sends):
        raise ValueError(f"plan {pl.get('key')}: {len(sends)} sends, {len(pts)} purchase ticks")
    key = str(pl.get("key") or "")
    parts = key.split("|")
    bt = pl.get("boost_tick")
    return RushPlan(sends=tuple(sends), purchase_ticks=pts, wave_starts=(), wave_pops=(),
                    first_spawn_tick=int(pl.get("first_spawn_tick") or (pts[0] if pts else 0)),
                    boost_tick=None if bt is None else int(bt),
                    composition=tuple((str(k), int(n)) for k, n in pl.get("composition") or ()),
                    spacing=str(pl.get("spacing") or (parts[1] if len(parts) > 1 else "")),
                    boost=str(pl.get("boost") or "none"), fraction=float(pl.get("fraction") or 1.0),
                    level=int(pl.get("level") or 0), cost=float(pl.get("cost") or 0.0),
                    eco=float(pl.get("eco") or 0.0), rbe=int(pl.get("rbe") or 0),
                    prior=float(pl.get("prior") or 0.0), tick0=int(pl.get("tick0") or (pts[0] if pts else 0)))


def best_plan_at(log: dict[str, Any], tick: int) -> tuple[dict[str, Any], dict[str, Any]]:
    """[--best] (kill_scan row, plan dict) of the kill scan's best candidate at decision ``tick`` (the last decision
    at or before it): the plan as its think forked it (the ``kill@<think>`` fork record of that key), its ticks moved
    from the think's tick onto the decision's (sent at the decision, as an order of that decision would be)."""
    best_d = None
    for d in log["decisions"]:
        t = int(str((d.ids or {}).get("decision_id", "t-1"))[1:])
        if t <= int(tick) and (getattr(d, "kill_scan", None) or {}).get("best"):
            if best_d is None or t > best_d[0]:
                best_d = (t, d)
    if best_d is None:
        raise ValueError(f"no kill_scan best at or before t{tick}")
    dt, d = best_d
    ks = dict(d.kill_scan)
    key, think = str(ks["best"]), ks.get("think")
    q = f"kill@{think}" if think is not None else None
    plan = None
    for f in log["forks"]:
        p = (f.question or {}).get("plan") or {}
        if p.get("key") == key and (q is None or f.ids.get("query_id") == q):
            plan = dict(p)
            break
    if plan is None:
        raise ValueError(f"t{dt}: no fork record of {key} in think {think}")
    delta = dt - int(plan.get("tick0") or dt)
    plan["purchase_ticks"] = [int(t) + delta for t in plan.get("purchase_ticks") or ()]
    for k in ("boost_tick", "first_spawn_tick", "tick0"):
        if plan.get(k) is not None:
            plan[k] = int(plan[k]) + delta
    ks["decision_tick"] = dt
    return ks, plan
