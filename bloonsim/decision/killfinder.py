"""The kill finder: does any rush the attacker can afford right now knock the defender out, against the
defender's board as it is and the defender's plausible reactions? Exact: every verdict is a fork of the whole
match on the full-tick C++ engine (``bloonsim.fast.rollout.Rollout``, strict: a tick that would need the Python
engine raises ``NativeRequired`` and the plan is reported ``error``, never silently slow).

Fork conventions (``analysis._core.prepare_fork``): a private clone of the (belief) state, the attacker kept alive
(its own field is the vulnerability finder's question), the defender's lives optionally scaled by ``1 + margin``.
The attacker pays with its **real cash** (no fork cash bonus): purchases follow the plan's exact ticks
(:mod:`.rushes`), and a send the engine refuses is reported (``PlanVerdict.rejected``); a refusal for a full queue
is retried on the next tick, like ``analysis._core.run_fork``.

One fork per (plan, reaction set) on a clone of a per-decision base ``Rollout`` (clone: ~20 us): the plan's sends
are submitted at their purchase ticks, Bloon Boost at its tick, the reactions at theirs; the fork steps natively in
chunks between those events (stop conditions in C++: the defender's first leak, then its death) and checks "rush
gone" every ``CHECK_TICKS``. It ends at the first of:

* the defender's death -> **kill** (``death_tick``);
* rush gone: every send bought and spawned, nothing queued or in flight toward the defender, no sent bloon (or
  child) alive on its field -> **held**;
* the horizon (B1: the rush's last spawn + the slowest bloon's crossing time of the defender's sent route x 1.1 +
  2 s, at least ``sim_s``; ``analysis.coverage.rush_tail_s``) with rush bloons alive -> **unresolved** (not a kill,
  not evidence of a hold).

Reactions of the defender (B3; :data:`REACTIONS`), each only when its power has a use left (from the state's
trackers: the belief derives them from the activations seen; ``assume_ready`` makes unknown powers ready):

* ``tower_boost``: Tower Boost when the first rush bloon spawns (or when it comes off cooldown, if later);
* ``red_hot_spikes``: Red Hot Spikes on the defender's sent route at 85 % of its length, timed to meet the first
  leak of the no-reaction fork (lead = the leaker's travel time over the last 15 %);
* ``sell_buy``: at the first spawn the defender sells its eco towers (``ECO_TOWERS``) and spends that plus its cash
  (the belief's upper bound) on upgrades of its attack towers, cheapest legal upgrade first.

Search (:func:`find_kill`): plans in the given order (the cheap prior of :func:`.rushes.enumerate_sends`), one
no-reaction fork each; a kill there is re-checked against all reactions together (one fork); if it survives, the
kill is **robust** (the single reactions are not run: reactions are assumed to be jointly at least as strong as
each one alone); if not, each reaction alone is run while the budget lasts (which one saves them: trace data).
After the first robust kill the finder refines it downwards (cheaper siblings of the same family, binary search,
``refine_forks``) and stops (``stop_at_first_robust``).

Pruning, and what is sound:

* **cost pruning (sound for the objective)**: once a robust kill of cost C is known, a plan costing >= C is never
  forked; the finder wants the cheapest kill, and nothing is inferred about the skipped plan;
* **superset-of-a-failure pruning (a heuristic)**: if plan B was held or unresolved and took less than
  ``(1 - prune_margin)`` of the defender's lives, a plan A of the same family (same variants in the same order, the
  same spacing) with every count <= B's and no boost where B had none is skipped as ``pruned``. This assumes
  damage is monotone in the sends, which the exact simulator does not guarantee (shared targeting, pierce absorbed by
  other bloons, round timing moved by sends still on the field, RNG streams); the margin gate keeps it to plans that
  failed by far. ``prune_margin=None`` turns it off;
* **a superset of a kill is not pruned as "lethal"**: the extra sends can change round timing and targeting, so a
  more expensive plan is not assumed to kill (it is simply never needed, see cost pruning).
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Iterable, Mapping, Sequence

from bloonsim.analysis._core import BLOON_BOOST, TOWER_BOOST, prepare_fork, secs_to_ticks
from bloonsim.decision.rushes import RushPlan

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.state import MatchState

RED_HOT_SPIKES = "TrackPower_RedHotSpikes"
REACTIONS: tuple[str, ...] = ("tower_boost", "red_hot_spikes", "sell_buy")
#: tower types a defender sells for cash under pressure (those present in the game data)
ECO_TOWERS: tuple[str, ...] = ("BananaFarm", "MonkeyBank")
#: ticks between "rush gone" checks once every send is bought
CHECK_TICKS = 30
#: Red Hot Spikes placement: fraction of the defender's sent route
RHS_FRACTION = 0.85
#: retries of a reaction refused because its power is not ready yet (float32 cooldown edge)
_POWER_RETRIES = 3


# ------------------------------------------------------------------------------------------------------------------
# results
# ------------------------------------------------------------------------------------------------------------------

@dataclass(slots=True)
class PlanVerdict:
    """One plan's verdict. ``verdict``: "kill" | "held" | "unresolved" | "pruned" | "error"."""

    plan: RushPlan
    verdict: str
    lives_before: int = 0
    lives_taken: int = 0
    leak_tick: int | None = None  # absolute tick of the defender's first life lost in the fork
    death_tick: int | None = None
    end_tick: int = 0
    ticks: int = 0
    sends_bought: int = 0
    rejected: tuple[str, ...] = ()
    #: reaction set -> verdict ("all" = every available reaction together; single names when run alone;
    #: "kill*" = inferred from the combined fork)
    reactions: dict[str, str] = field(default_factory=dict)
    robust: bool | None = None  # None: not checked (not a kill, or robustness off)
    note: str = ""

    @property
    def cost(self) -> float:
        return self.plan.cost

    @property
    def kill(self) -> bool:
        return self.verdict == "kill"

    def as_dict(self) -> dict[str, Any]:
        return {"plan": self.plan.key, "cost": round(self.plan.cost, 2), "rbe": self.plan.rbe,
                "level": self.plan.level, "verdict": self.verdict, "lives_before": self.lives_before,
                "lives_taken": self.lives_taken, "leak_tick": self.leak_tick, "death_tick": self.death_tick,
                "ticks": self.ticks, "sends": self.plan.n_sends, "bought": self.sends_bought,
                "rejected": list(self.rejected), "reactions": dict(self.reactions), "robust": self.robust,
                "note": self.note}


@dataclass(slots=True)
class KillResult:
    """``verdict``: "kill" (a robust kill: ``best``), "fragile" (kills only without some reaction: ``fragile``),
    "already" (the defender dies without a rush), "none"."""

    verdict: str
    best: PlanVerdict | None
    evaluated: list[PlanVerdict]
    tick: int
    side: int
    lives: int  # the defender's lives in the fork (after the margin)
    forks: int = 0
    ticks: int = 0
    wall_s: float = 0.0
    pruned: int = 0
    exhausted: bool = False  # the budget ran out before every plan was decided
    fragile: PlanVerdict | None = None
    unresolved: int = 0
    plans_total: int = 0

    @property
    def kill(self) -> bool:
        return self.verdict == "kill"

    def as_dict(self) -> dict[str, Any]:
        return {"tick": self.tick, "side": self.side, "verdict": self.verdict, "lives": self.lives,
                "best": self.best.plan.key if self.best else None,
                "best_cost": round(self.best.plan.cost, 2) if self.best else None,
                "fragile": self.fragile.plan.key if self.fragile else None, "forks": self.forks, "ticks": self.ticks,
                "wall_s": round(self.wall_s, 4), "pruned": self.pruned, "exhausted": self.exhausted,
                "unresolved": self.unresolved, "plans_total": self.plans_total,
                "evaluated": [v.as_dict() for v in self.evaluated]}


@dataclass(frozen=True, slots=True)
class KillBudget:
    """Work budget of one decision, in simulated forks (and optionally simulated ticks), never wall time."""

    max_forks: int = 32
    max_ticks: int | None = None
    refine_forks: int = 6
    robust: bool = True
    report_reactions: bool = True
    stop_at_first_robust: bool = True
    baseline: bool = True
    prune_margin: float | None = 0.25
    cost_prune: bool = True  # skip plans costing >= the best robust kill (off: exhaustive checks)


# ------------------------------------------------------------------------------------------------------------------
# the fork machinery
# ------------------------------------------------------------------------------------------------------------------

_RHS_POINTS: dict[tuple[str, str, int], tuple[float, float] | None] = {}


def rhs_point(gd: "GameData", map_name: str, map_side: str, fraction: float = RHS_FRACTION
              ) -> tuple[float, float] | None:
    """A valid Red Hot Spikes spot on ``map_side``'s sent route near ``fraction`` of its length (cached)."""
    key = (map_name, map_side, int(round(fraction * 1000)))
    if key not in _RHS_POINTS:
        from bloonsim.players.scripted import FieldGeometry, SpotPlanner

        pd = gd.powers.get(RED_HOT_SPIKES)
        if pd is None:
            _RHS_POINTS[key] = None
        else:
            geom = FieldGeometry.from_game_data(gd, map_name, map_side, (), pd.tower_type)
            _RHS_POINTS[key] = SpotPlanner(geom, 8.0).route_point(fraction, geom.on_path)
    return _RHS_POINTS[key]


@dataclass(slots=True)
class _Fork:
    verdict: str
    lives_before: int
    lives_taken: int
    leak_tick: int | None
    death_tick: int | None
    end_tick: int
    ticks: int
    bought: int
    rejected: tuple[str, ...]
    note: str = ""


class KillFinder:
    """Per-decision fork machinery for attacks on field ``side`` (the defender; the attacker is ``1 - side``)."""

    def __init__(self, state: "MatchState", side: int, gd: "GameData", *, sim_s: float = 30.0,
                 lives_margin: float = 0.0, reactions: Iterable[str] = REACTIONS, assume_ready: bool = False,
                 strip_attacker: bool = False, require_native: bool = True,
                 attacker_cash: float | None = None) -> None:
        from bloonsim.fast.rollout import Rollout

        self.gd = gd
        self.side = d = int(side)
        self.attacker = a = 1 - d
        self.sim_s = float(sim_s)
        self.tick0 = int(state.tick)
        ms = prepare_fork(state, keep_alive=[a])
        if attacker_cash is not None:  # the cash the plans were built for (e.g. the belief's bound for the opponent)
            ms.players[a].cash = float(attacker_cash)
        pl = ms.players[d]
        if lives_margin and not pl.game_over:
            pl.lives = max(1, int(math.ceil(pl.lives * (1.0 + float(lives_margin)))))
        if assume_ready:
            from bloonsim.match import powers as mp

            for t in pl.powers:
                if t.uses < t.max_uses:
                    t.elapsed = max(float(t.elapsed), float(mp.cooldown_of(ms, gd, d, t.power)))
        if strip_attacker:
            from bloonsim.engine import towers as etowers
            from bloonsim.engine.phases import StepContext

            ctx = StepContext(ms=ms, gd=gd, tick=ms.tick)
            sd = ms.sides[a]
            for tid in [t.id for t in sd.towers.values() if t.kind == "tower"]:
                if tid in sd.towers:
                    etowers.remove_tower(sd, ctx, tid)
        self.lives0 = int(pl.lives)
        self._ms = ms  # read-only template: the base Rollout adopts it but is never stepped (only cloned)
        self.base = Rollout(ms, gd, copy=False, require_native=require_native)
        self.reactions = tuple(r for r in reactions if r in REACTIONS and self._available(ms, r))
        self.forks = 0
        self.ticks = 0
        self._route_len: float | None = None

    # ---- reaction availability and actions ----
    def _available(self, ms: "MatchState", reaction: str) -> bool:
        from bloonsim.match import powers as mp

        d = self.side
        if reaction == "tower_boost":
            t = mp.tracker(ms, d, TOWER_BOOST)
            return t is not None and t.uses < t.max_uses
        if reaction == "red_hot_spikes":
            t = mp.tracker(ms, d, RED_HOT_SPIKES)
            sd = ms.sides[d]
            return t is not None and t.uses < t.max_uses and rhs_point(self.gd, sd.map_name, sd.map_side) is not None
        if reaction == "sell_buy":
            return bool(self._sell_buy_actions(ms)[1])
        return False

    def _ready_tick(self, power: str) -> int:
        """First tick the defender's ``power`` is ready (its tracker accumulates float32 dt every tick)."""
        from bloonsim.constants import DT
        from bloonsim.match import powers as mp

        t = mp.tracker(self._ms, self.side, power)
        if t is None:
            return self.tick0
        cd = float(mp.cooldown_of(self._ms, self.gd, self.side, power))
        return self.tick0 + max(0, int(math.ceil((cd - float(t.elapsed)) / float(DT))))

    def _sell_buy_actions(self, ms: "MatchState") -> tuple[list[Any], list[Any]]:
        """(sells, upgrades): the eco towers' SellTower actions and the upgrades the defender can then afford,
        cheapest legal upgrade first (repeatedly, over every attack tower)."""
        from bloonsim.data.upgrades import is_legal_combo, tiers_of
        from bloonsim.engine.towers import sell_value
        from bloonsim.match.actions import SellTower, UpgradeTower

        gd, d = self.gd, self.side
        sd = ms.sides[d]
        cash = float(ms.players[d].cash)
        eco = {t for t in ECO_TOWERS if t in gd.towers}
        sells = []
        towers = sorted((t for t in sd.towers.values() if t.kind == "tower" and t.type_name in gd.towers),
                        key=lambda t: t.id)
        for t in towers:
            if t.type_name in eco:
                sells.append(SellTower(t.id))
                cash += float(sell_value(t, gd, int(sd.round.round), unknowns=ms.config.unknowns))
        pm = float(gd.rules.price_modifier)
        tiers = {t.id: list(tiers_of(tuple(t.upgrade_seq))) for t in towers if t.type_name not in eco}
        types = {t.id: t.type_name for t in towers}
        ups = []
        while True:
            best = None
            for tid, (p1, p2) in tiers.items():
                td = gd.towers[types[tid]]
                for path, (n1, n2) in ((0, (p1 + 1, p2)), (1, (p1, p2 + 1))):
                    tier = (p1, p2)[path]
                    prices = td.upgrade_prices[path] if path < len(td.upgrade_prices) else ()
                    if tier >= len(prices) or not is_legal_combo(gd, types[tid], n1, n2):
                        continue
                    c = float(prices[tier]) * pm
                    if c <= cash and (best is None or (c, tid, path) < best[:3]):
                        best = (c, tid, path)
            if best is None:
                break
            c, tid, path = best
            cash -= c
            tiers[tid][path] += 1
            ups.append(UpgradeTower(tid, path))
        return sells, ups

    def _leak_lead_ticks(self, plan: RushPlan) -> int:
        """Ticks the plan's fastest top-layer bloon needs for the last ``1 - RHS_FRACTION`` of the sent route."""
        from bloonsim.analysis.coverage import cross_s, sent_route_length

        if self._route_len is None:
            self._route_len = sent_route_length(self.gd, self._ms, self.side)
        rnd = int(self._ms.sides[self.side].round.round)
        bloons = {self.gd.send(s.bloonset).bloon for s in plan.sends}
        dist = self._route_len * (1.0 - RHS_FRACTION)
        t = min((cross_s(self.gd, b, dist, rnd, plan.boost != "none") for b in bloons), default=0.0)
        return secs_to_ticks(t) if math.isfinite(t) else 0

    def horizon_end(self, plan: RushPlan | None) -> int:
        """B1 horizon: the plan's last spawn + ``analysis.coverage.rush_tail_s`` (or ``sim_s`` without a plan)."""
        if plan is None or not plan.sends:
            return self.tick0 + secs_to_ticks(self.sim_s)
        from bloonsim.analysis.coverage import rush_tail_s

        tail = rush_tail_s(plan.rush, self.gd, sim_s=self.sim_s, state=self._ms, defender=self.side)
        return max(plan.last_pop_tick, plan.purchase_ticks[-1]) + secs_to_ticks(tail)

    # ---- one fork ----
    def run(self, plan: RushPlan | None, reactions: Sequence[str] = (), *, leak_hint: int | None = None) -> _Fork:
        """Fork the base state, play ``plan`` (None = no rush) with the defender's ``reactions``, and judge it."""
        from bloonsim.fast import NativeRequired
        from bloonsim.fast.rollout import StopWhen
        from bloonsim.match.actions import ActivatePower, SendBloons

        d, a = self.side, self.attacker
        r = self.base.clone()
        start = r.tick
        lives0 = r.lives(d)
        end = self.horizon_end(plan)
        # events: (tick, order, player, action, kind) -- kind "send" (index) / "power" / "react"
        ev: list[tuple[int, int, int, Any, Any]] = []
        k = 0
        if plan is not None:
            for i, (so, t) in enumerate(zip(plan.sends, plan.purchase_ticks)):
                ev.append((t, k, a, SendBloons(so.bloonset, camo=so.camo, regrow=so.regrow), ("send", i)))
                k += 1
            if plan.boost_tick is not None:
                ev.append((plan.boost_tick, k, a, ActivatePower(BLOON_BOOST), ("boost", 0)))
                k += 1
            first = max(plan.first_spawn_tick, start)
            for name in reactions:
                if name == "tower_boost":
                    ev.append((max(first, self._ready_tick(TOWER_BOOST)), k, d, ActivatePower(TOWER_BOOST),
                               ("react", _POWER_RETRIES)))
                elif name == "red_hot_spikes":
                    sd = self._ms.sides[d]
                    pt = rhs_point(self.gd, sd.map_name, sd.map_side)
                    if pt is not None:
                        lead = self._leak_lead_ticks(plan)
                        t = max(first, (leak_hint - lead) if leak_hint is not None else first)
                        ev.append((t, k, d, ActivatePower(RED_HOT_SPIKES, x=pt[0], y=pt[1]),
                                   ("react", _POWER_RETRIES)))
                elif name == "sell_buy":
                    sells, ups = self._sell_buy_actions(self._ms)
                    for s in sells:
                        ev.append((first, k, d, s, ("react", 0)))
                        k += 1
                    for u in ups:
                        ev.append((first + 1, k, d, u, ("react", 0)))
                        k += 1
                k += 1
        ev.sort(key=lambda e: (e[0], e[1]))
        sent_total = len(plan.sends) if plan is not None else 0
        out_seq: dict[int, tuple[int, int, Any, Any]] = {}  # seq -> (order, player, action, kind)
        bought = 0
        rejected: list[str] = []
        leak = death = None
        stop: Any = StopWhen(lives_below=(None, lives0) if d == 1 else (lives0, None))
        verdict = "unresolved"
        note = ""
        ei = 0

        def sends_in() -> bool:  # every send bought or refused for good (none waiting, none unanswered)
            return bought + len(rejected) >= sent_total and not any(kd[0] == "send" for _, _, _, kd in out_seq.values())

        def gone() -> bool:  # nothing queued or in flight toward the defender, no sent bloon alive on its field
            return r.queue_len(d) == 0 and r.inflight_sends(a) == 0 and not r.sent_alive(d)

        try:
            while True:
                if r.over:
                    break
                now = r.tick
                if now >= end:
                    break
                while ei < len(ev) and ev[ei][0] <= now:
                    _, order, p, act, kind = ev[ei]
                    sa = r.submit(p, act)
                    out_seq[sa.seq] = (order, p, act, kind)
                    ei += 1
                nxt = ev[ei][0] if ei < len(ev) else end
                all_in = sends_in()
                n = min(nxt, end) - now
                if all_in:
                    n = min(n, CHECK_TICKS)
                n = max(1, n)
                r.step(n, stop=stop)
                if out_seq:
                    for seq, ok, why in r.poll_results():
                        item = out_seq.pop(seq, None)
                        if item is None:
                            continue
                        order, p, act, kind = item
                        if kind[0] == "send":
                            if ok:
                                bought += 1
                            elif why == "queue_full":  # a queue race: retry on the next tick, first in line
                                ev.insert(ei, (r.tick, order, p, act, kind))
                            else:
                                rejected.append(f"{act.bloonset}:{why}")
                        elif kind[0] == "react" and not ok and why == "power_not_ready" and kind[1] > 0:
                            ev.insert(ei, (r.tick, order, p, act, ("react", kind[1] - 1)))
                        elif not ok and kind[0] == "boost":
                            note = f"boost refused: {why}"
                if r.stopped is not None and r.stopped.startswith("lives") and leak is None:
                    leak = r.tick - 1
                    stop = None
                if r.over or r.game_over(d):
                    death = r.tick - 1
                    verdict = "kill"
                    break
                if plan is not None and sends_in() and gone():
                    verdict = "held"
                    break
            if verdict == "unresolved" and (plan is None or (sends_in() and gone())):
                verdict = "held"  # no rush, or the rush is gone exactly at the horizon
        except NativeRequired as e:
            verdict, note = "error", f"NativeRequired: {e}"
        lives_end = r.lives(d)
        self.forks += 1
        self.ticks += r.tick - start
        return _Fork(verdict=verdict, lives_before=lives0, lives_taken=max(0, lives0 - lives_end), leak_tick=leak,
                     death_tick=death, end_tick=r.tick, ticks=r.tick - start, bought=bought,
                     rejected=tuple(rejected), note=note)


def _verdict(plan: RushPlan, f: _Fork) -> PlanVerdict:
    return PlanVerdict(plan=plan, verdict=f.verdict, lives_before=f.lives_before, lives_taken=f.lives_taken,
                       leak_tick=f.leak_tick, death_tick=f.death_tick, end_tick=f.end_tick, ticks=f.ticks,
                       sends_bought=f.bought, rejected=f.rejected, note=f.note)


# ------------------------------------------------------------------------------------------------------------------
# the search
# ------------------------------------------------------------------------------------------------------------------

def _boost_le(a: RushPlan, b: RushPlan) -> bool:
    return a.boost == b.boost or a.boost == "none"


def find_kill(state: "MatchState", side: int, plans: Sequence[RushPlan], budget: KillBudget | int | None = None,
              *, gd: "GameData | None" = None, sim_s: float = 30.0, lives_margin: float = 0.0,
              reactions: Iterable[str] = REACTIONS, assume_ready: bool = False, strip_attacker: bool = False,
              require_native: bool = True, attacker_cash: float | None = None,
              expand: Callable[[RushPlan], Sequence[RushPlan]] | None = None,
              finder: KillFinder | None = None) -> KillResult:
    """Search ``plans`` (attacker ``1 - side`` sends them at field ``side``) for the cheapest robust kill within
    ``budget`` forks. ``attacker_cash``: the attacker's cash in the forks (default: the state's). ``expand``: finer
    plans of a plan's family for the refinement (``rushes.Lattice.siblings``), besides the cheaper family members
    in ``plans``. See the module docstring for the order, the reactions and the pruning rules."""
    from bloonsim.analysis._core import get_gd

    t_start = time.perf_counter()
    gd = get_gd(gd)
    bud = budget if isinstance(budget, KillBudget) else KillBudget(max_forks=int(budget) if budget else 32)
    kf = finder or KillFinder(state, side, gd, sim_s=sim_s, lives_margin=lives_margin, reactions=reactions,
                              assume_ready=assume_ready, strip_attacker=strip_attacker,
                              require_native=require_native, attacker_cash=attacker_cash)
    res = KillResult(verdict="none", best=None, evaluated=[], tick=int(state.tick), side=int(side), lives=kf.lives0,
                     plans_total=len(plans))

    def left(extra: int = 0) -> bool:
        if kf.forks + extra >= bud.max_forks:
            return False
        return bud.max_ticks is None or kf.ticks < bud.max_ticks

    def finish(verdict: str) -> KillResult:
        res.verdict = verdict
        res.forks, res.ticks = kf.forks, kf.ticks
        res.unresolved = sum(1 for v in res.evaluated if v.verdict == "unresolved")
        res.wall_s = time.perf_counter() - t_start
        return res

    if bud.baseline and left():
        b = kf.run(None)
        if b.verdict == "kill":
            return finish("already")

    #: (plan, lives taken, how): forks that did not kill (held / unresolved), for the subset pruning; "how" is
    #: "" for the no-reaction fork and "reactions" for a kill that the combined reactions held
    failures: list[tuple[RushPlan, int, str]] = []
    reported: set[tuple] = set()  # compositions whose single reactions were already reported
    done: set[str] = set()

    def pruned(p: RushPlan) -> str:
        if bud.cost_prune and res.best is not None and p.cost >= res.best.plan.cost:
            return "cost"
        if bud.prune_margin is not None:
            gate = (1.0 - float(bud.prune_margin)) * kf.lives0
            for q, taken, how in failures:
                if (q.family[:1] == p.family[:1] and q.spacing == p.spacing and _boost_le(p, q)
                        and p.counts_le(q) and taken < gate):
                    return f"subset of {q.key}" + (f" ({how})" if how else "")
        return ""

    def robust(v: PlanVerdict) -> bool:
        """Re-check a kill against the reactions; sets ``v.robust`` / ``v.reactions``."""
        if not bud.robust or not kf.reactions:
            v.robust = True if bud.robust else None
            return True
        f = kf.run(v.plan, kf.reactions, leak_hint=v.leak_tick)
        v.reactions["all"] = f.verdict
        if f.verdict == "kill":
            for r in kf.reactions:
                v.reactions[r] = "kill*"
            v.robust = True
            return True
        v.robust = False
        v.note = (v.note + "; " if v.note else "") + f"reactions: {f.lives_taken} lives taken"
        if f.verdict in ("held", "unresolved"):  # what a reacting defender survives: prune its subsets too
            failures.append((v.plan, f.lives_taken, "reactions"))
        if bud.report_reactions and v.plan.composition not in reported:
            reported.add(v.plan.composition)
            for r in kf.reactions:
                if not left():
                    break
                v.reactions[r] = kf.run(v.plan, (r,), leak_hint=v.leak_tick).verdict
        return False

    def evaluate(p: RushPlan) -> PlanVerdict:
        v = _verdict(p, kf.run(p))
        done.add(p.key)
        res.evaluated.append(v)
        if v.kill:
            ok = robust(v)
            if ok and (res.best is None or p.cost < res.best.plan.cost):
                res.best = v
            elif not ok and (res.fragile is None or p.cost < res.fragile.plan.cost):
                res.fragile = v
        elif v.verdict in ("held", "unresolved"):
            failures.append((p, v.lives_taken, ""))
        return v

    def refine(v: PlanVerdict) -> None:
        """Binary search for the cheapest robust kill among the cheaper siblings of ``v``'s family."""
        cand = {p.key: p for p in plans if p.family == v.plan.family and p.cost < v.plan.cost}
        if expand is not None:
            for p in expand(v.plan):
                if p.cost < v.plan.cost:
                    cand.setdefault(p.key, p)
        sib = sorted((p for p in cand.values() if p.key not in done), key=lambda p: (p.cost, p.key))
        lo, hi = 0, len(sib) - 1
        spent0 = kf.forks
        while lo <= hi and kf.forks - spent0 < bud.refine_forks and left():
            mid = (lo + hi) // 2
            w = evaluate(sib[mid])
            if w.kill and w.robust is not False:
                hi = mid - 1
            else:
                lo = mid + 1

    for p in plans:
        if p.key in done:
            continue
        if not left():
            res.exhausted = True
            break
        why = pruned(p)
        if why:
            res.pruned += 1
            if why != "cost":
                res.evaluated.append(PlanVerdict(plan=p, verdict="pruned", note=why))
            done.add(p.key)
            continue
        v = evaluate(p)
        if v.kill and v.robust is not False and res.best is v:
            refine(v)
            if bud.stop_at_first_robust:
                break
    if res.best is not None:
        return finish("kill")
    if res.fragile is not None:
        return finish("fragile")
    return finish("none")


def finder_stats(results: Sequence[KillResult]) -> Mapping[str, float]:
    """Aggregate forks/s and plans/s over finder runs (wall time of the whole search, planning excluded)."""
    wall = sum(r.wall_s for r in results)
    forks = sum(r.forks for r in results)
    plans = sum(sum(1 for v in r.evaluated if v.verdict != "pruned") for r in results)
    ticks = sum(r.ticks for r in results)
    return {"forks": forks, "plans": plans, "ticks": ticks, "wall_s": wall,
            "forks_per_s": forks / wall if wall > 0 else 0.0, "plans_per_s": plans / wall if wall > 0 else 0.0,
            "ticks_per_s": ticks / wall if wall > 0 else 0.0}
