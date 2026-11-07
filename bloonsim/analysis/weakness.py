"""The coverage check pointed at the other board (doc removed 2026-11-06): the cheapest rush that kills, or the most
damaging one, within the attacker's cash-and-income horizon, with its timing.

:func:`search_cheapest` is the shared search (also used by ``eco.latest_safe_buy`` with ``criterion="leak"``):

1. Plan the largest homogeneous rush of every dominant send variant purchasable within ``horizon_s``
   (``analysis.sends.affordable_rushes``; "burst" timing = bank, then send back to back; the plan carries the
   first purchase tick, i.e. "send now" or "bank until t").
2. Fork all of them in parallel against the defender's board (attacker kept alive, the defender's Tower Boost
   fires when the rush lands if ``react``).
3. For every variant whose largest rush succeeds, search the smallest count that still succeeds: a k-ary search
   that splits the worker budget over the open variants (one parallel batch per round; k = 1 is a binary
   search), with branch and bound on the best success so far. Success is assumed monotone in the count.
4. Pick the cheapest success (``order="cheapest"``) or the earliest first purchase (``order="earliest"``).

:func:`find_weakness` adds the max-damage fallback when nothing is lethal.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Sequence

from bloonsim.analysis._core import BatchStats, ForkJob, ForkResult, as_state, get_gd, run_jobs, secs_to_ticks
from bloonsim.analysis.coverage import rush_job
from bloonsim.analysis.sends import (RushOption, SendVariant, _option, affordable_rushes, catalogue,
                                     dominant_variants, find_variant, plan_homogeneous, sender_view)

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.state import MatchState


@dataclass(slots=True)
class Probe:
    option: RushOption
    result: ForkResult
    success: bool
    defender: int

    @property
    def lives_lost(self) -> int:
        return self.result.lives_lost[self.defender]

    @property
    def kill_tick(self) -> int | None:
        return self.result.death_tick[self.defender]

    @property
    def send_at_s(self) -> float:
        return self.option.rush.start_s

    @property
    def timing_advice(self) -> str:
        s = self.option.rush.start_s
        return "send now" if s <= 1e-9 else f"bank until +{s:.2f}s"


@dataclass(slots=True)
class SearchResult:
    best: Probe | None
    probes: list[Probe]
    stats: BatchStats
    latency_s: float
    #: the smallest successful rush of every variant (and boost flag) that succeeded at all
    winners: list[Probe] = field(default_factory=list)


def _success(criterion: str, r: ForkResult, defender: int, tolerance: int) -> bool:
    if criterion == "lethal":
        return r.dead[defender]
    if criterion == "leak":
        return r.dead[defender] or r.lives_lost[defender] > tolerance
    raise ValueError(f"criterion must be 'lethal' or 'leak', got {criterion!r}")


def search_cheapest(state: "MatchState", attacker: int, *, criterion: str = "lethal", horizon_s: float = 60.0,
                    sim_s: float = 30.0, gd: "GameData | None" = None, timing: str = "burst", react: bool = True,
                    tolerance: int = 0, workers: int | None = None, cash: float | None = None,
                    income: float | None = None, max_sends: int = 60, order: str = "cheapest",
                    variants: Sequence[SendVariant] | None = None, boosted_top: int = 3,
                    refine: bool = True, max_variants: int | None = 12) -> SearchResult:
    t0 = time.perf_counter()
    ms = as_state(state)
    gd = get_gd(gd)
    defender = 1 - attacker
    stop = "first_leak" if criterion == "leak" else "death"
    st = BatchStats()
    vs = (list(variants) if variants is not None
          else list(dominant_variants(catalogue(ms, attacker, gd), max_variants)))
    opts = affordable_rushes(ms, attacker, horizon_s, gd, cash=cash, income=income, timing=timing,
                             dominant=False, variants=vs, max_sends=max_sends, boosted_top=boosted_top)

    def evaluate(options: list[RushOption]) -> list[Probe]:
        jobs = [rush_job(o, defender, gd, sim_s=sim_s, stop=stop, tolerance=tolerance, react=react, state=ms)
                for o in options]
        res = run_jobs(ms, gd, jobs, workers=workers, stats=st)
        return [Probe(o, r, _success(criterion, r, defender, tolerance), defender) for o, r in zip(options, res)]

    probes = evaluate(opts)
    winners = [p for p in probes if p.success]
    if refine and winners:
        from bloonsim.analysis._core import default_workers

        view = sender_view(ms, attacker, gd, cash=cash, income=income)
        hz = view.tick + secs_to_ticks(horizon_s)
        budget = default_workers(1 << 16) if workers is None else max(1, workers)
        # per (variant, boost): search for the smallest successful count
        state_lohi: dict[tuple[str, bool], list[Any]] = {}
        for p in winners:
            k = (p.option.variant, p.option.rush.boost)
            state_lohi[k] = [1, p.option.count, p]
        def value(o: RushOption) -> tuple:
            first = o.purchase_ticks[0] if o.purchase_ticks else 0
            return (first, o.cost) if order == "earliest" else (o.cost, first)

        while True:
            # branch and bound: a variant whose smallest untested count cannot beat the best success stops
            best_val = min(value(b.option) for _, _, b in state_lohi.values())
            for k, entry in state_lohi.items():
                lo, hi, _b = entry
                if lo < hi:
                    v = find_variant(vs, k[0])
                    if order != "earliest" and (v.cost * lo, 0) >= best_val:
                        entry[0] = hi
                    elif order == "earliest":
                        plan = plan_homogeneous(view, v, lo, hz, timing)
                        if plan is not None and plan.purchase_ticks and (plan.purchase_ticks[0], 0.0) > best_val:
                            entry[0] = hi
            # k-ary search: split the worker budget over the variants still open (one batch per round)
            active = [k for k, (lo, hi, _b) in state_lohi.items() if lo < hi]
            if not active:
                break
            m = max(1, budget // len(active))
            batch: list[tuple[tuple[str, bool], RushOption]] = []
            for k in active:
                lo, hi, _b = state_lohi[k]
                v = find_variant(vs, k[0])
                for c in sorted({lo + ((hi - lo) * (i + 1)) // (m + 1) for i in range(m)}):
                    plan = plan_homogeneous(view, v, c, hz, timing)
                    if plan is not None:  # (smaller rushes are always purchasable when a larger one is)
                        batch.append((k, _option(view, v, c, plan, timing, k[1])))
            if not batch:
                break
            got = evaluate([o for _, o in batch])
            probes.extend(got)
            for (k, o), pr in zip(batch, got):
                entry = state_lohi[k]
                if pr.success and o.count < entry[1]:
                    entry[1], entry[2] = o.count, pr
            for (k, o), pr in zip(batch, got):
                entry = state_lohi[k]
                if not pr.success and o.count < entry[1]:
                    entry[0] = max(entry[0], o.count + 1)
        winners = [best for _, _, best in state_lohi.values()]
    best = None
    if winners:
        if order == "earliest":
            key = lambda p: (p.option.purchase_ticks[0] if p.option.purchase_ticks else 0, p.option.cost,
                             p.option.key)
        else:
            key = lambda p: (p.option.cost, p.option.purchase_ticks[0] if p.option.purchase_ticks else 0,
                             p.option.key)
        best = min(winners, key=key)
    return SearchResult(best=best, probes=probes, stats=st, latency_s=time.perf_counter() - t0, winners=winners)


@dataclass(slots=True)
class WeaknessReport:
    attacker: int
    lethal: bool
    best: Probe | None  # cheapest lethal rush, else the most damaging one
    max_damage: Probe | None
    probes: list[Probe]
    stats: BatchStats
    latency_s: float

    @property
    def timing_advice(self) -> str | None:
        return self.best.timing_advice if self.best is not None else None

    def summary(self) -> dict[str, Any]:
        b = self.best
        return {"lethal": self.lethal, "rush": b.option.key if b else None, "cost": b.option.cost if b else None,
                "send_at_s": b.send_at_s if b else None, "advice": self.timing_advice,
                "lives_lost": b.lives_lost if b else None, "probes": len(self.probes),
                "latency_s": round(self.latency_s, 3), **{f"pool_{k}": v for k, v in self.stats.as_dict().items()}}


def find_weakness(state: "MatchState", attacker: int, *, horizon_s: float = 60.0, sim_s: float = 30.0,
                  gd: "GameData | None" = None, timing: str = "burst", react: bool = True,
                  workers: int | None = None, max_sends: int = 60, boosted_top: int = 3,
                  cash: float | None = None, income: float | None = None) -> WeaknessReport:
    """Cheapest lethal rush ``attacker`` can buy within ``horizon_s`` against the other board, with its timing;
    if none is lethal, the rush that removes the most lives (ties: cheaper)."""
    t0 = time.perf_counter()
    res = search_cheapest(state, attacker, criterion="lethal", horizon_s=horizon_s, sim_s=sim_s, gd=gd,
                          timing=timing, react=react, workers=workers, max_sends=max_sends, boosted_top=boosted_top,
                          cash=cash, income=income)
    defender = 1 - attacker
    md = None
    if res.probes:
        md = max(res.probes, key=lambda p: (p.lives_lost, -p.option.cost))
    return WeaknessReport(attacker=attacker, lethal=res.best is not None, best=res.best or md, max_damage=md,
                          probes=res.probes, stats=res.stats, latency_s=time.perf_counter() - t0)
