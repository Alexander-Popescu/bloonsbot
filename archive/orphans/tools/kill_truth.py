"""Kill truth harness (decision overhaul T1, ``docs/decision/OVERHAUL_PLAN_2026-11-05.md``).

For a logged kill order (a ``send_plan`` the live bot issued on a ``kill`` gate), re-fork the gate's plan on the real
position (``bloonsim.trace.position``: the importer-built fork base at the gate's tick) twice:

(a) **frozen**: the shipped fork (``KillFinder.run(plan, ())``: the defender's board as it stood, no reaction);
(b) **replay**: the same fork with the defender's recorded inputs (placements, upgrades, sales read from his field's
    frames, powers from the trace's derived actions) applied at their ticks, moved onto the fork's rush by the order's
    delay (``--align order``, default: first actual send of the order minus the plan's first purchase tick, the
    shift ``live.predict`` uses for kill rows) or at their recorded engine ticks (``--align absolute``).

The report lists, per order: both verdicts and lives taken, the recorded lives the order took (``live.predict``), the
first divergence (the first defender input applied and the first tick at which his lives differ between (a) and (b))
and the **saving input**: the shortest prefix of his inputs whose replay holds the rush; its last input is named
("Bloonchipper 2-2 -> 2-3"). A purchase the fork's cash cannot pay is topped up to the recorded cash of that frame
(``cash_topups``): the replay replays his decisions, not the fork's economy.

    python tools/kill_truth.py SESSION_DIR [--trace T.btrace] [--plan KEY] [--align order|absolute] [--out R.json]

SESSION_DIR holds ``dec.jsonl.gz`` and ``traces/validation/*.btrace`` (``game_data/live_sessions/<name>``).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Sequence

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

#: ticks between his-lives samples (first-divergence resolution) and between "rush gone" checks after the sends
CHECK_TICKS = 30
#: retries of a power the engine refused as not ready
_POWER_RETRIES = 600


@dataclass
class DefenderInput:
    """One recorded defender input: ``tick`` = the engine tick it is applied at in the fork, ``recorded_tick`` = the
    engine tick it was seen at in the match, ``kind`` place / upgrade / sell / power, ``gid`` the game's tower id."""

    tick: int
    recorded_tick: int
    kind: str
    label: str
    tower: str | None = None
    gid: int | None = None
    path: int | None = None
    x: float | None = None
    y: float | None = None
    power: str | None = None
    cash: float | None = None  # his recorded cash in that frame (the top-up target)


@dataclass
class ReplayResult:
    verdict: str  # kill / held / unresolved / error
    lives_before: int
    lives_taken: int
    leak_tick: int | None
    death_tick: int | None
    end_tick: int
    sends_bought: int
    sends_rejected: list[str] = field(default_factory=list)
    applied: list[str] = field(default_factory=list)  # "tick label"
    refused: list[str] = field(default_factory=list)
    cash_topups: list[str] = field(default_factory=list)
    lives: list[tuple[int, int]] = field(default_factory=list)  # (tick, his lives) every CHECK_TICKS
    note: str = ""


# ------------------------------------------------------------------------------------------------------------------
# the plan and the inputs
# ------------------------------------------------------------------------------------------------------------------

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


def _tiers(rec: dict[str, Any]) -> tuple[int, int]:
    return int(rec["ul0"]), int(rec["ul1"])


def defender_inputs(pos: Any, side: int, *, end: int, shift: int = 0, powers: Sequence[tuple[int, Any]] = ()) \
        -> list[DefenderInput]:
    """The defender's recorded inputs after the position: his field's frames (slot ``side``) from the imported tick
    on, diffed tower by tower against the importer's last frame (a new placed tower = place + its tiers, a tier up =
    one upgrade per tier, a placed tower gone = sell; sub-towers are made by their parents and left out), plus
    ``powers`` ((engine tick, ActivatePower) from ``trace.inputs.derive_actions``). Only inputs recorded at engine
    ticks up to ``end + shift`` are kept; each is applied at ``max(recorded - shift, fork start)``."""
    from bloonsim.trace.reader import Trace

    imp = pos.importer
    start = int(pos.imported_tick)
    names = imp.ctx.names
    prev_fr = imp.prev.get(side)
    # the towers the fork base holds (a frame tower the importer did not keep, e.g. one sold in that very tick, is
    # not his board: its disappearance is no input)
    held = {int(t.id) for t in pos.state.sides[side].towers.values()}
    ids = imp.tower_ids[side]
    prev = {int(t["id"]): t for t in (prev_fr.towers if prev_fr is not None else ())
            if not t["removed"] and ids.get(int(t["id"])) in held}
    out: list[DefenderInput] = []

    def at(t: int) -> int:
        return max(start, int(t) - int(shift))

    tr = Trace.open(pos.trace)
    for fr in tr.frames(side):
        T = imp.engine_tick(int(fr.tick))
        if T <= start:
            continue
        if T > end + shift:
            break
        cash = float(fr.player["cash"]) if fr.player is not None else None
        live = {int(t["id"]): t for t in fr.towers if not t["removed"]}
        for gid, rec in live.items():
            tname = names.tower(int(rec["type"]))
            if imp._is_subtower(tname, rec):
                continue
            old = prev.get(gid)
            if old is None:
                x, y = imp.ctx.xy(side, float(rec["x"]), float(rec["y"]))
                out.append(DefenderInput(at(T), T, "place", f"place {tname}", tower=tname, gid=gid, x=x, y=y,
                                         cash=cash))
                have = (0, 0)
            else:
                have = _tiers(old)
            want = _tiers(rec)
            cur = list(have)
            for p in (0, 1):
                while cur[p] < want[p]:
                    a0 = f"{cur[0]}-{cur[1]}"
                    cur[p] += 1
                    out.append(DefenderInput(at(T), T, "upgrade", f"{tname} {a0} -> {cur[0]}-{cur[1]}",
                                             tower=tname, gid=gid, path=p, cash=cash))
        for gid, rec in prev.items():
            if gid not in live:
                tname = names.tower(int(rec["type"]))
                if not imp._is_subtower(tname, rec):
                    out.append(DefenderInput(at(T), T, "sell", f"sell {tname} {rec['ul0']}-{rec['ul1']}",
                                             tower=tname, gid=gid, cash=cash))
        prev = live
    for t, act in powers:
        if start < int(t) <= end + shift:
            out.append(DefenderInput(at(t), int(t), "power", f"power {act.power}", power=act.power,
                                     x=getattr(act, "x", None), y=getattr(act, "y", None)))
    out.sort(key=lambda i: (i.tick, i.recorded_tick))
    return out


# ------------------------------------------------------------------------------------------------------------------
# the replay fork
# ------------------------------------------------------------------------------------------------------------------

def replay(kf: Any, plan: Any, inputs: Sequence[DefenderInput], *, end: int, gid_map: dict[int, int],
           top_up: bool = True) -> ReplayResult:
    """Fork ``kf``'s base, play ``plan`` (the attacker's sends and boost at the plan's ticks, as ``KillFinder.run``)
    and the defender's ``inputs`` at their ticks, until the rush is gone, the defender dies or ``end``.
    ``gid_map``: game tower id -> engine tower id of the defender's towers on the base (placed towers join it)."""
    from bloonsim.decision.killfinder import _KillRun
    from bloonsim.fast import NativeRequired
    from bloonsim.fast.rollout import StopWhen
    from bloonsim.match.actions import ActivatePower, PlaceTower, SellTower, SendBloons, UpgradeTower

    d, a = kf.side, kf.attacker
    r = kf.base.clone()
    start = r.tick
    lives0 = r.lives(d)
    gids = dict(gid_map)
    ev: list[tuple[int, int, int, Any, Any]] = []
    k = 0
    for i, (so, t) in enumerate(zip(plan.sends, plan.purchase_ticks)):
        ev.append((int(t), k, a, SendBloons(so.bloonset, camo=so.camo, regrow=so.regrow), ("send", i)))
        k += 1
    if plan.boost_tick is not None:
        ev.append((int(plan.boost_tick), k, a, ActivatePower(kf.boost_power), ("boost", 0)))
        k += 1
    for j, inp in enumerate(inputs):
        ev.append((int(inp.tick), k, d, inp, ("input", j)))
        k += 1
    ev.sort(key=lambda e: (e[0], e[1]))
    st = _KillRun(r=r, ev=ev, sent_total=len(plan.sends), lives0=lives0,
                  stop=StopWhen(lives_below=(None, lives0) if d == 1 else (lives0, None)))
    res = ReplayResult(verdict="unresolved", lives_before=lives0, lives_taken=0, leak_tick=None, death_tick=None,
                       end_tick=start, sends_bought=0)
    pending: dict[int, tuple[Any, ...]] = {}  # seq -> (order, player, action, kind, input, towers before)
    retry: dict[int, int] = {}

    def action_of(inp: DefenderInput) -> Any:
        if inp.kind == "place":
            return PlaceTower(inp.tower, inp.x, inp.y)
        if inp.kind == "power":
            return ActivatePower(inp.power, x=inp.x, y=inp.y)
        tid = gids.get(int(inp.gid))
        if tid is None:
            return None
        return UpgradeTower(tid, inp.path) if inp.kind == "upgrade" else SellTower(tid)

    def towers_of() -> set[int]:
        return {int(t.id) for t in r.state.sides[d].towers.values() if t.kind == "tower"}

    try:
        while True:
            if r.over:
                break
            now = r.tick
            if now >= end:
                break
            while st.ei < len(ev) and ev[st.ei][0] <= now:
                _, order, p, act, kind = ev[st.ei]
                st.ei += 1
                inp = None
                before = None
                if kind[0] == "input":
                    inp = act
                    act = action_of(inp)
                    if act is None and any(it[4] is not None and it[4].kind == "place"
                                           and int(it[4].gid) == int(inp.gid) for it in pending.values()):
                        # [kill-truth-order] his tower's place is submitted but its result not polled yet (the
                        # shift folds recorded inputs onto one tick: e10_match9b place t38536 + sell t38624 both
                        # at 38485): wait a tick for its engine id instead of refusing it. Before, the sell was
                        # refused, the Sniper stayed, and his next two Snipers at that spot were invalid_placement
                        ev.insert(st.ei, (now + 1, order, p, inp, kind))
                        break
                    if inp.kind == "place" and any(it[4] is not None and it[4].kind == "sell"
                                                   for it in pending.values()):
                        # a place waits for his pending sell (he sold the Sniper and placed the next one on its
                        # spot: t38624 sell, t38777 place, both folded onto the gate tick)
                        ev.insert(st.ei, (now + 1, order, p, inp, kind))
                        break
                    if act is None:
                        res.refused.append(f"{now} {inp.label}: tower not in the fork")
                        continue
                    if inp.kind == "place":
                        before = towers_of()
                sa = r.submit(p, act)
                pending[sa.seq] = (order, p, act, kind, inp, before)
            nxt = ev[st.ei][0] if st.ei < len(ev) else end
            n = max(1, min(nxt, end, now + CHECK_TICKS) - now)
            r.step(n, stop=st.stop)
            res.lives.append((int(r.tick), int(r.lives(d))))
            for seq, ok, why in r.poll_results():
                item = pending.pop(seq, None)
                if item is None:
                    continue
                order, p, act, kind, inp, before = item
                if kind[0] == "send":
                    if ok:
                        st.bought += 1
                    elif why == "queue_full":
                        ev.insert(st.ei, (r.tick, order, p, act, kind))
                    else:
                        st.rejected.append(f"{act.bloonset}:{why}")
                elif kind[0] == "boost":
                    if not ok:
                        res.note = f"boost refused: {why}"
                elif kind[0] == "input":
                    if ok:
                        res.applied.append(f"{int(r.tick) - 1} {inp.label}")
                        if inp.kind == "place":
                            new = sorted(towers_of() - (before or set()))
                            if new:
                                gids[int(inp.gid)] = new[-1]
                        elif inp.kind == "sell":
                            gids.pop(int(inp.gid), None)
                    elif why == "insufficient_cash" and top_up and inp.cash is not None \
                            and retry.get(kind[1], 0) == 0:
                        retry[kind[1]] = 1
                        ms = r.state
                        have = float(ms.players[d].cash)
                        ms.players[d].cash = max(have, float(inp.cash))
                        r.invalidate()
                        res.cash_topups.append(f"{int(r.tick)} {inp.label}: {have:.0f} -> {float(inp.cash):.0f}")
                        ev.insert(st.ei, (r.tick, order, p, inp, kind))
                    elif why == "power_not_ready" and inp.kind == "power" and retry.get(kind[1], 0) < _POWER_RETRIES:
                        retry[kind[1]] = retry.get(kind[1], 0) + 1
                        ev.insert(st.ei, (r.tick + 1, order, p, inp, kind))
                    else:
                        res.refused.append(f"{int(r.tick) - 1} {inp.label}: {why}")
            if r.stopped is not None and r.stopped.startswith("lives") and st.leak is None:
                st.leak = r.tick - 1
                st.stop = None
            if r.over or r.game_over(d):
                st.death = r.tick - 1
                st.verdict = "kill"
                break
            if st.sends_in() and not any(x[3][0] == "send" for x in pending.values()) and st.gone(d, a):
                st.verdict = "held"
                break
    except NativeRequired as e:
        st.verdict, res.note = "error", f"NativeRequired: {e}"
    res.verdict = st.verdict
    res.lives_taken = max(0, lives0 - r.lives(d))
    res.leak_tick, res.death_tick, res.end_tick = st.leak, st.death, int(r.tick)
    res.sends_bought, res.sends_rejected = st.bought, list(st.rejected)
    return res


def first_divergence(a: ReplayResult, b: ReplayResult) -> int | None:
    """The first sampled tick at which his lives differ between two runs (None: never, over the shorter run)."""
    la = dict(a.lives)
    for t, v in b.lives:
        if t in la and la[t] != v:
            return t
    return None


# ------------------------------------------------------------------------------------------------------------------
# one order
# ------------------------------------------------------------------------------------------------------------------

@dataclass
class TruthRow:
    plan: str
    gate_tick: int
    order_start: int | None
    shift: int
    attacker_cash: float | None
    logged: dict[str, Any]
    recorded_lives_taken: int | None
    frozen_shipped: dict[str, Any]
    frozen: ReplayResult
    replayed: ReplayResult
    inputs: list[DefenderInput]
    first_input: str | None
    first_divergence: int | None
    saving_input: str | None
    saving_prefix: int | None
    wall_s: float

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        return d

    def line(self) -> str:
        f, rp = self.frozen, self.replayed
        return (f"{self.plan} @t{self.gate_tick} (shift {self.shift}): frozen {self.frozen_shipped['verdict']} "
                f"{self.frozen_shipped['lives_taken']}/{f.lives_before} (own loop {f.verdict} {f.lives_taken}); "
                f"replay {rp.verdict} {rp.lives_taken}/{rp.lives_before} with {len(self.inputs)} inputs; recorded "
                f"{self.recorded_lives_taken}; first input {self.first_input}; first divergence t{self.first_divergence}; "
                f"saving input {self.saving_input} (prefix {self.saving_prefix}); {self.wall_s:.1f} s")


def kill_truth(pos: Any, plan_dict: dict[str, Any], *, attacker_cash: float | None = None, shift: int = 0,
               powers: Sequence[tuple[int, Any]] = (), reaction_delay: int = 72, sim_s: float = 60.0,
               logged: dict[str, Any] | None = None, recorded: int | None = None,
               order_start: int | None = None, top_up: bool = True) -> TruthRow:
    """(a) and (b) of the module docstring for one plan on ``pos`` (a ``trace.position.Position``; the defender is
    the opponent of ``pos.player``)."""
    from bloonsim.decision.killfinder import KillFinder

    t0 = time.perf_counter()
    gd = pos.gd
    him = pos.opponent
    plan = plan_from_dict(plan_dict)
    kf = KillFinder(pos.fork(), him, gd, sim_s=sim_s, reactions=(), attacker_cash=attacker_cash,
                    reaction_delay=reaction_delay, robust_mode="single")
    shipped = kf.run(plan, ())
    end = max(int(kf.horizon_end(plan)), int(shipped.end_tick)) + 60 * 30  # room for a held verdict
    inputs = defender_inputs(pos, him, end=end, shift=shift, powers=powers)
    gid_map = dict(pos.importer.tower_ids[him])
    frozen = replay(kf, plan, (), end=end, gid_map=gid_map, top_up=top_up)
    full = replay(kf, plan, inputs, end=end, gid_map=gid_map, top_up=top_up)
    saving, k_save = None, None
    if frozen.verdict == "kill" and full.verdict == "held":
        for k in range(1, len(inputs) + 1):
            rk = replay(kf, plan, inputs[:k], end=end, gid_map=gid_map, top_up=top_up)
            if rk.verdict == "held":
                saving, k_save = inputs[k - 1].label, k
                break
    kf.close()
    return TruthRow(plan=plan.key, gate_tick=int(plan.tick0), order_start=order_start, shift=int(shift),
                    attacker_cash=attacker_cash, logged=dict(logged or {}), recorded_lives_taken=recorded,
                    frozen_shipped={"verdict": shipped.verdict, "lives_taken": shipped.lives_taken,
                                    "leak_tick": shipped.leak_tick, "death_tick": shipped.death_tick,
                                    "end_tick": shipped.end_tick},
                    frozen=frozen, replayed=full, inputs=list(inputs),
                    first_input=(f"t{inputs[0].tick} {inputs[0].label}" if inputs else None),
                    first_divergence=first_divergence(frozen, full), saving_input=saving, saving_prefix=k_save,
                    wall_s=time.perf_counter() - t0)


def _powers_of(rec: Any, side: int) -> list[tuple[int, Any]]:
    return [(int(ta.tick), ta.action) for ta in rec.actions
            if int(ta.player) == side and type(ta.action).__name__ == "ActivatePower"]


def session_truth(session: str | Path, *, trace: str | Path | None = None, plan: str | None = None,
                  align: str = "order", top_up: bool = True) -> list[TruthRow]:
    """Every issued kill order of a session (``live.predict`` kill rows), re-forked on its gate position."""
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.decision.declog import read_log, typed
    from bloonsim.live.predict import Recorded, _kill_rows
    from bloonsim.trace.position import positions_at

    session = Path(session)
    declog = session / "dec.jsonl.gz"
    if trace is None:
        found = sorted((session / "traces" / "validation").glob("*.btrace"))
        if not found:
            raise FileNotFoundError(f"{session}: no traces/validation/*.btrace")
        trace = found[0]
    log = typed(read_log(declog))
    side = ((log["header"] or {}).get("match") or {}).get("side")
    rec = Recorded(trace, load_game_data(), me=None if side is None else int(side))
    rows = [r for r in _kill_rows(rec, log["decisions"], log["forks"])
            if r.detail.get("gate_plan") and (plan is None or r.plan == plan)]
    if not rows:
        return []
    ticks = [int(r.detail["gate_plan"]["tick0"]) for r in rows]
    poss = positions_at(trace, ticks)
    out = []
    for r, t in zip(rows, ticks):
        pos = poss[t]
        sh = int(r.detail.get("shift") or 0) if align == "order" else 0
        out.append(kill_truth(pos, r.detail["gate_plan"], attacker_cash=r.detail.get("attacker_cash"), shift=sh,
                              powers=_powers_of(rec, pos.opponent),
                              logged={"verdict": r.detail.get("verdict"), "lives_taken": r.predicted,
                                      "reactions": r.detail.get("gate_reactions"),
                                      "robust": r.detail.get("gate_robust")},
                              recorded=r.recorded, order_start=r.detail.get("order_start"), top_up=top_up))
    return out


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


def best_truth(session: str | Path, ticks: Sequence[int], *, trace: str | Path | None = None,
               top_up: bool = True) -> list[TruthRow]:
    """[--best] The kill scan's best candidate at each decision tick (sent or not: the r8-r13 "fragile" kills of
    e10_match11 were never sent, so ``session_truth`` had nothing to replay), re-forked on the real position at that
    tick: (a) frozen and (b) with his recorded inputs at their recorded ticks (the plan starts at the decision)."""
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.decision.declog import read_log, typed
    from bloonsim.live.predict import Recorded
    from bloonsim.trace.position import positions_at

    session = Path(session)
    if trace is None:
        found = sorted((session / "traces" / "validation").glob("*.btrace"))
        if not found:
            raise FileNotFoundError(f"{session}: no traces/validation/*.btrace")
        trace = found[0]
    log = typed(read_log(session / "dec.jsonl.gz"))
    side = ((log["header"] or {}).get("match") or {}).get("side")
    rec = Recorded(trace, load_game_data(), me=None if side is None else int(side))
    picks = [best_plan_at(log, int(t)) for t in ticks]
    poss = positions_at(trace, [int(p["tick0"]) for _, p in picks])
    out = []
    for ks, plan in picks:
        pos = poss[int(plan["tick0"])]
        out.append(kill_truth(pos, plan, shift=0, powers=_powers_of(rec, pos.opponent),
                              logged={"verdict": ks.get("verdict"), "plan_verdict": ks.get("plan_verdict"),
                                      "lives_taken": ks.get("lives_taken"), "reactions": ks.get("reactions"),
                                      "cash": ks.get("cash"), "opp_cash": ks.get("opp_cash"),
                                      "think": ks.get("think"), "decision_tick": ks.get("decision_tick")},
                              top_up=top_up))
    return out


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="kill_truth", description=__doc__.split("\n")[0])
    ap.add_argument("session", help="live session folder (dec.jsonl.gz, traces/validation/*.btrace)")
    ap.add_argument("--trace", help="the trace (default: the session's first traces/validation/*.btrace)")
    ap.add_argument("--plan", help="only this plan key")
    ap.add_argument("--align", choices=("order", "absolute"), default="order")
    ap.add_argument("--no-top-up", action="store_true", help="refuse his purchases the fork's cash cannot pay")
    ap.add_argument("--best", type=int, nargs="+", metavar="TICK",
                    help="replay the kill scan's best candidate (sent or not) at these decision ticks instead")
    ap.add_argument("--out", help="JSON report")
    a = ap.parse_args(argv)
    if a.best:
        rows = best_truth(a.session, a.best, trace=a.trace, top_up=not a.no_top_up)
    else:
        rows = session_truth(a.session, trace=a.trace, plan=a.plan, align=a.align, top_up=not a.no_top_up)
    if not rows:
        print("no issued kill order with a gate fork in this session")
    for r in rows:
        print(r.line() + (f"; scan {r.logged.get('verdict')} reactions {r.logged.get('reactions')}"
                          if a.best else ""))
    if a.out:
        Path(a.out).write_text(json.dumps([r.to_dict() for r in rows], indent=1, default=repr) + "\n",
                               encoding="utf-8")
        print(f"report -> {a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
