"""Search v2's monotone core and the defence frontier (``docs/league/SEARCH_V2.md`` §8, brief S5).

``min_cost(items, test, budget, params)``: best-first by cost over sets of items, each set generated once (an item
is added only when its index is above the set's largest, and an item that ``requires`` another only when that one
is in the set), where ``test(S)`` is a number monotone non-increasing in S (A-D2) and 0 is the target:

* a set whose test is 0 is a zero set: no superset of it is generated (it costs more and cannot test lower);
* a set dearer than ``budget`` is not generated;
* ``MONO_CHECK`` of the supersets so pruned (one item added to a zero set) are run; one that tests above 0 is a
  counterexample of A-D2: it is listed and superset pruning is switched off for the rest of the search (the result
  then costs more tests and is still right);
* an added item that does not lower the test against its parent is counted (``no_effect``, statistics only).

Result: every set tested with its cost and test value; the staircase (the sets not dominated on (cost, test)); per
test level the sets within ``FRONTIER_SLACK`` of the cheapest.

``defence_frontier``: the items are the defence places at the search's kept spots and, per placed spot, the tiers
of each path up to ``FRONTIER_MAX_TIER`` (tier t of a path requires tier t - 1, tier 1 requires the place); prices
from ``lab.answers.price_actions`` on the root (a new tower's tiers at its spot). ``test(S)`` = the lives lost over
the window (round j) when all of S is bought at the root tick on a clone of the root whose cash is raised by
``GRANT_CASH`` (the device of ``fork.vulnfinder._granted``: the exported state's cash raised, a native Rollout made
of it): the places submitted at the root tick, the tiers ``LAND_TICKS`` apart in tier order, the opponent's logged
rows as on the root. ``needed_defence[l]`` = the cheapest test-``<= l`` set's cost.
"""

from __future__ import annotations

import heapq
import time
import zlib
from dataclasses import dataclass, field
from typing import Any, Callable, Sequence

#: cash added to the exported root for the ideal-timing runs
GRANT_CASH = 1_000_000.0


@dataclass(frozen=True)
class MItem:
    key: str
    cost: float
    requires: str | None = None
    data: Any = None
    #: round 5 item 8: the item's net cash against the budget when it differs from ``cost`` (a sale: negative, its
    #: sell value; its ``cost`` is what the sale gives up). Items with a negative cash must come before every other
    #: item (index order), so a set over the budget is never brought back under it by a later item
    cash: float | None = None

    @property
    def net_cash(self) -> float:
        return float(self.cost if self.cash is None else self.cash)


@dataclass
class Staircase:
    tested: list[tuple[float, float, tuple[str, ...]]] = field(default_factory=list)
    staircase: list[tuple[float, float, tuple[str, ...]]] = field(default_factory=list)
    slack_sets: dict[str, list[tuple[float, tuple[str, ...]]]] = field(default_factory=dict)
    counts: dict[str, Any] = field(default_factory=dict)
    mono_check: dict[str, Any] = field(default_factory=dict)

    #: the cost of the cheapest set not yet expanded when the search was capped (None: not capped). Every set
    #: cheaper than it was tested (a set is tested when its parent, which is cheaper, is expanded), so a level's
    #: cheapest cost is exact up to it and at least it beyond
    capped_at: float | None = None
    budget: float | None = None

    def dmin(self) -> list[tuple[int, float]]:
        """(test level, cheapest cost with test <= level), level ascending, cost non-increasing. Capped: each cost
        clipped to ``capped_at``, and a level 0 at ``capped_at`` when no zero set was found."""
        levels = sorted({int(round(t)) for _c, t, _s in self.tested})
        out = []
        cap = self.capped_at
        for lv in levels:
            c = min((c for c, t, _s in self.tested if t <= lv + 1e-9), default=None)
            if c is not None and cap is not None:
                c = min(float(c), float(cap))
            if c is not None and (not out or c < out[-1][1] - 1e-9):
                out.append((lv, float(c)))
        # no zero set: one would cost more than the cap's cost or the budget (sets dearer were not generated)
        lim = min([float(x) for x in (cap, self.budget) if x is not None], default=None)
        if lim is not None and (not out or out[0][0] > 0):
            out.insert(0, (0, lim))
            out = [x for k, x in enumerate(out) if k == 0 or x[1] < out[0][1] - 1e-9]
        return out

    def to_dict(self) -> dict[str, Any]:
        return {"staircase": [{"cost": round(c, 1), "leak": t, "set": list(s)} for c, t, s in self.staircase],
                "slack_sets": {k: [{"cost": round(c, 1), "set": list(s)} for c, s in v]
                               for k, v in self.slack_sets.items()},
                "needed_defence": {str(l): round(c, 1) for l, c in self.dmin()},
                "counts": self.counts, "mono_check": self.mono_check, "tested": len(self.tested)}


def _sample(share: float, *parts: Any) -> bool:
    if share <= 0:
        return False
    h = zlib.crc32("|".join(str(p) for p in parts).encode("utf-8")) & 0xFFFFFFFF
    return (h % 100000) < int(round(share * 100000))


def min_cost(items: Sequence[MItem], test: Callable[[tuple[MItem, ...]], float], budget: float, params: Any,
             cap_s: float = 600.0, max_sets: int = 20000, max_neg: int | None = None,
             max_pos: int | None = None) -> Staircase:
    """(module docstring). Round 5 item 8: the budget bounds a set's net cash (``MItem.net_cash``: a sale's is
    negative); a set of sales only is not tested (it buys nothing: its test is its parent's) and at most ``max_neg``
    sales are in a set (None: no limit). Round 7 item 7: sets of equal cost are expanded in order of their net cash
    (an eco send's cost can be 0: its price breaks the tie), and at most ``max_pos`` non-sale items are in a set (the
    kill drill's queue rule; None: no limit)."""
    t0 = time.perf_counter()
    its = list(items)
    keys = {it.key: i for i, it in enumerate(its)}
    seen_pos = False
    for it in its:  # the order the over-budget cut needs (MItem.cash)
        if it.net_cash < 0 and seen_pos:
            raise ValueError(f"min_cost: item {it.key} has a negative cash after an item that has not")
        seen_pos = seen_pos or it.net_cash >= 0
    res = Staircase()
    res.budget = float(budget)
    mc ={"tried": 0, "violated": 0, "violations": [], "superset_pruning": True}
    res.mono_check = mc
    cnt = {"tests": 0, "zero_sets": 0, "pruned_supersets": 0, "no_effect": 0, "over_budget": 0, "over_queue": 0,
           "capped": False}
    res.counts = cnt
    prune = True
    heap: list[tuple[float, float, tuple[int, ...], float]] = []
    v0 = float(test(()))
    cnt["tests"] += 1
    res.tested.append((0.0, v0, ()))
    heap.append((0.0, 0.0, (), v0))
    while heap:
        if time.perf_counter() - t0 > cap_s or cnt["tests"] >= max_sets:
            cnt["capped"] = True
            res.capped_at = float(heap[0][0])
            cnt["capped_at"] = round(res.capped_at, 1)
            break
        cost, _cash, S, v = heapq.heappop(heap)
        have = {its[i].key for i in S}
        start = (max(S) + 1) if S else 0
        for i in range(start, len(its)):
            it = its[i]
            if it.requires is not None and it.requires not in have:
                continue
            c2 = cost + float(it.cost)
            S2 = S + (i,)
            cash2 = sum(its[k].net_cash for k in S2)
            if cash2 > budget + 1e-6:
                cnt["over_budget"] += 1
                continue
            if max_pos is not None and it.net_cash >= 0 and \
                    sum(1 for k in S2 if its[k].net_cash >= 0) > int(max_pos):
                cnt["over_queue"] += 1
                continue
            if it.net_cash < 0:  # a sale: no test of a set of sales only; at most max_neg of them
                if v <= 1e-9 or max_neg is not None and sum(1 for k in S2 if its[k].net_cash < 0) > int(max_neg):
                    continue
                heapq.heappush(heap, (c2, cash2, S2, v))
                continue
            if v <= 1e-9 and prune:
                cnt["pruned_supersets"] += 1
                if _sample(float(params.MONO_CHECK), "mono", S2):
                    mc["tried"] += 1
                    v2 = float(test(tuple(its[k] for k in S2)))
                    cnt["tests"] += 1
                    if v2 > v + 1e-9:
                        mc["violated"] += 1
                        mc["violations"].append({"set": [its[k].key for k in S], "added": it.key, "test": v2})
                        prune = False
                        mc["superset_pruning"] = False
                continue
            v2 = float(test(tuple(its[k] for k in S2)))
            cnt["tests"] += 1
            if v2 >= v - 1e-9:
                cnt["no_effect"] += 1
            res.tested.append((c2, v2, tuple(its[k].key for k in S2)))
            if v2 <= 1e-9:
                cnt["zero_sets"] += 1
            heapq.heappush(heap, (c2, cash2, S2, v2))
    # the staircase: not dominated on (cost, test)
    tested = sorted(res.tested, key=lambda x: (x[0], x[1]))
    best = float("inf")
    for c, t, s in tested:
        if t < best - 1e-9:
            res.staircase.append((c, t, s))
            best = t
    slack = float(params.FRONTIER_SLACK)
    for c, t, s in res.staircase:
        lv = str(int(round(t)))
        res.slack_sets[lv] = sorted([(c2, s2) for c2, t2, s2 in res.tested if t2 <= t + 1e-9 and c2 <= c * slack + 1e-6],
                                    key=lambda x: x[0])[:20]
    cnt["wall_s"] = round(time.perf_counter() - t0, 1)
    _ = keys
    return res


# ------------------------------------------------------------------------------------------------------------------
# the defence frontier
# ------------------------------------------------------------------------------------------------------------------
def defence_items(isrc: Any, state: Any, me: int, gd: Any, params: Any) -> list[MItem]:
    """The defence items of the frontier (module docstring), places first, then their tiers in order."""
    from bloonsim.lab.answers import NEW_TOWER, price_actions
    from bloonsim.match.actions import PlaceTower, UpgradeTower

    from ladder_lib.items import spot_id

    src = isrc.src
    places: list[MItem] = []
    ups: list[MItem] = []
    groups = getattr(src, "spot_classes", None)
    for t, sps in src.spots.items():
        if t in src.eco:
            continue
        reps = [g[0] for g in groups[t]] if groups is not None and t in groups and groups[t] else \
            [(x, y) for x, y, _w in sps]
        for x, y in reps:
            sid = spot_id(x, y)
            pk = f"place:{t}@{sid}"
            c0 = price_actions(state, me, gd, (PlaceTower(t, x, y),))
            if c0 is None:
                continue
            places.append(MItem(pk, float(c0), None, ("place", t, x, y)))
            for path in (0, 1):
                prev_key, prev_cost = pk, float(c0)
                seq = [PlaceTower(t, x, y)]
                for tier in range(1, int(params.FRONTIER_MAX_TIER) + 1):
                    seq = seq + [UpgradeTower(NEW_TOWER, path)]
                    c = price_actions(state, me, gd, tuple(seq))
                    if c is None:
                        break
                    k = f"up:{t}@{sid}/p{path}t{tier}"
                    ups.append(MItem(k, float(c) - prev_cost, prev_key, ("up", t, x, y, path, tier)))
                    prev_key, prev_cost = k, float(c)
    return places + sorted(ups, key=lambda m: (m.data[5], m.key))


class LeakTest:
    """``test(S)``: lives lost over round j with all of S bought at the root tick on the cash-granted root."""

    def __init__(self, search: Any, root: Any, gd: Any, me: int, j: int, land: int) -> None:
        from bloonsim.fast import Rollout
        from bloonsim.fast.rollout import StopWhen
        from bloonsim.match.snapshot import clone_state

        st = clone_state(root.state, drop_events=True)
        st.players[int(me)].cash = float(st.players[int(me)].cash) + GRANT_CASH
        from ladder_lib.clock import clock_like

        self.rich = clock_like(root, Rollout(st, gd, require_native=False))  # round 5: the root's round clock
        self.s, self.me, self.j, self.land = search, int(me), int(j), int(land)
        lb: list[int | None] = [None, None]
        lb[self.me] = 1
        self.stop = StopWhen(lives_below=(lb[0], lb[1]), round_reached=self.j + 1)
        self.ticks = 0
        self.runs = 0

    def __call__(self, S: Sequence[MItem]) -> float:
        from bloonsim.match.actions import PlaceTower, UpgradeTower

        self.runs += 1
        c = self.rich.clone()
        lives0 = int(c.lives(self.me))
        t = int(c.tick)
        for m in S:
            if m.data[0] == "place":
                _k, ty, x, y = m.data
                c.submit(self.me, PlaceTower(ty, x, y), at_tick=t)
        ups = sorted((m for m in S if m.data[0] == "up"), key=lambda m: (m.data[5], m.data[4]))
        if ups:
            self.ticks += int(c.step(self.land, stop=self.stop))
            for tier in sorted({m.data[5] for m in ups}):
                o = c.observe(self.me, since_tick=int(c.tick))
                ids = {}
                for tv in o.my_board.towers or ():
                    if str(getattr(tv, "kind", "tower")) == "tower":
                        ids[(str(tv.type_name), round(float(tv.x)), round(float(tv.y)))] = int(tv.id)
                for m in ups:
                    if m.data[5] != tier:
                        continue
                    _k, ty, x, y, path, _tr = m.data
                    tid = ids.get((ty, round(float(x)), round(float(y))))
                    if tid is not None:
                        c.submit(self.me, UpgradeTower(tid, int(path)), at_tick=int(c.tick))
                self.ticks += int(c.step(self.land, stop=self.stop))
        abil = any(m.data[0] == "up" and int(m.data[5]) >= 3 for m in S) and \
            getattr(getattr(self.s, "policy", None), "p", None) is not None and \
            self.s.policy.p.ABILITY_RULE == "in_range"
        if not abil:
            self.ticks += int(c.step(40000, stop=self.stop))
        else:  # item 8: a tier with an ability fires it by the search's rule (ready, a bloon in range)
            from bloonsim.match.actions import UseAbility

            pol = self.s.policy
            while True:
                ran = int(c.step(30, stop=self.stop))
                self.ticks += ran
                if ran <= 0 or c.stopped:
                    break
                o = c.observe(self.me, since_tick=int(c.tick))
                bl = getattr(o.my_board, "bloons", None) or ()
                for tv in o.my_board.towers or ():
                    for slot, left in getattr(tv, "ability_ready", None) or ():
                        if float(left) > 0.0 or not bl:
                            continue
                        rng = pol._range(str(tv.type_name))
                        if any((b.x - tv.x) ** 2 + (b.y - tv.y) ** 2 <= rng * rng for b in bl):
                            c.submit(self.me, UseAbility(int(tv.id), int(slot)), at_tick=int(c.tick))
        return float(max(0, lives0 - max(0, int(c.lives(self.me)))))


def defence_frontier(search: Any, root: Any, isrc: Any, gd: Any, me: int, j: int, params: Any, budget: float,
                     cap_s: float = 600.0) -> tuple[Staircase, LeakTest, list[MItem]]:
    items = defence_items(isrc, root.state, me, gd, params)
    test = LeakTest(search, root, gd, me, j, int(params.LAND_TICKS))
    sc = min_cost(items, test, budget, params, cap_s=cap_s, max_sets=int(params.FRONTIER_MAX_SETS))
    sc.counts["test_ticks"] = test.ticks
    sc.counts["items"] = len(items)
    return sc, test, items


__all__ = ["GRANT_CASH", "LeakTest", "MItem", "Staircase", "defence_frontier", "defence_items", "min_cost"]
