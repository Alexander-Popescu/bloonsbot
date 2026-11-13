"""B1 of ``docs/league/ROUND1_READING.md`` §7 (``RuleCoreV2.opening_by_fork``): the opening's next purchase chosen by
fork among candidates GENERATED from the live position (the owner, 2026-11-13: "learn optimal strategies per round but
its still reactive, shouldnt just be hardcoded": no table of stored moves is read; ``opening_lines.json`` and
``tools/build_opening_lines.py`` only check this generator).

**Candidates** (:func:`generate`): every first purchase the loadout and the cash allow now or within the wait R0
tolerates (``cash + income x the payouts in opening_wait_ticks``): a placement of each tower type of the loadout (the
lottery and manual-aim towers aside) at each spot class of the lab's spot list for it, one row per (type, spot class):
an eco tower at its "farm" spot (``maps_ai.placement.farm_spot``), any other type at its "pro" spot (``pro_spot``) and
its "coverage" spot (``best_spot``), a class whose spot equals an earlier class's left out; and each next tier of a
tower on our board, one row per (tower, path). Ordered by cost descending (key ascending on ties), at most ``max_rows``.
"open:stop" (no purchase at all) is the lab's extra row.

**In the fork** (:class:`OpeningLinePolicy`): the candidate's purchase, issued as soon as the cash covers it, then a
simple continuation to the horizon: at each decision the best next eco step by the same value, greedily (a farm tier of
a farm on the fork's board, or a new farm at the next of the farm spots bound on the root, by its value delta: farm
income added per round x ``value_rounds`` - its price x (1 - the sell modifier)); only a step whose delta is above 0;
it waits for the best one's cash. A defence purchase has a negative delta on that value (its lives are what the fork
prices), so the continuation never buys one.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any, Sequence

from bloonsim.decision_core.opening import OpeningStep, _farm_type, _main_loadout

#: the reject reasons after which the fork's policy tries the same step again (the cash, a cooldown)
RETRY = frozenset({"insufficient_cash", "power_not_ready", "power_locked", "ability_not_ready"})
#: an issued step whose result has not come back after this many ticks is issued again
PENDING_MAX_TICKS = 120
#: farm spots bound on the root for the continuation's new farms
CONT_FARM_SPOTS = 3


@dataclass(frozen=True)
class Candidate:
    """One generated first purchase: ``key`` (its row key), ``cls`` (``place:<type>`` / ``up:<type>``), ``spot`` (the
    spot class of a placement, else ""), the step, its action and cash cost on the state it was generated on."""

    key: str
    cls: str
    spot: str
    step: OpeningStep
    action: Any
    cost: float

    @property
    def label(self) -> str:
        s = self.step
        if s.kind == "place":
            return f"place {s.tower}#{s.nth}@{self.spot}"
        return f"up {s.tower}#{s.nth}.{s.path}->{s.tier}"


def _types(gd: Any, loadout: Sequence[str]) -> list[str]:
    from bloonsim.loadout.loadouts import MANUAL_AIM_TOWERS

    return [t for t in dict.fromkeys(_main_loadout(loadout)) if t in gd.towers and t not in MANUAL_AIM_TOWERS]


def place_spot(state: Any, me: int, gd: Any, loadout: Sequence[str], typ: str, cls: str,
               bad_spots: Sequence[Any] = ()) -> tuple[float, float] | None:
    """The spot of spot class ``cls`` ("farm" / "pro" / "coverage") for ``typ`` on ``state`` (the lab's spot list:
    ``lab.answers._spot``'s functions), None when it gives none or the engine refuses it."""
    from bloonsim.lab.answers import _spot_env
    from bloonsim.maps_ai.placement import best_spot, can_place, farm_spot, pro_spot

    env = _spot_env(state, me, gd, loadout, bad_spots)
    try:
        p = (farm_spot(env, typ) if cls == "farm" else pro_spot(env, typ) if cls == "pro" else best_spot(env, typ))
    except Exception:  # noqa: BLE001 - no spot this state
        p = None
    if p is None or not can_place(env, typ, float(p[0]), float(p[1])):
        return None
    return float(p[0]), float(p[1])


def _towers(state: Any, me: int) -> list[Any]:
    sd = state.sides[int(me)]
    return [t for _i, t in sorted(sd.towers.items()) if getattr(t, "kind", "tower") == "tower"]


def generate(state: Any, me: int, gd: Any, loadout: Sequence[str], limit: float, *, max_rows: int = 6,
             bad_spots: Sequence[Any] = (), skip_types: Sequence[str] = ()) -> list[Candidate]:
    """The candidates of ``state`` (module docstring) whose cash cost is at most ``limit``; ``skip_types``: no new
    tower of these types (B4 (b): R2 sold one this match)."""
    from bloonsim.economy.sells import ECO_TOWERS
    from bloonsim.lab.answers import price_actions
    from bloonsim.match.actions import PlaceTower, UpgradeTower

    me = int(me)
    skip = {str(t) for t in skip_types}
    towers = _towers(state, me)
    out: list[Candidate] = []
    for typ in _types(gd, loadout):
        if typ in skip:
            continue
        nth = sum(1 for t in towers if t.type_name == typ) + 1
        seen: list[tuple[float, float]] = []
        for cls in (("farm",) if typ in ECO_TOWERS else ("pro", "coverage")):
            p = place_spot(state, me, gd, loadout, typ, cls, bad_spots)
            if p is None or any(abs(p[0] - a) < 0.5 and abs(p[1] - b) < 0.5 for a, b in seen):
                continue
            seen.append(p)
            act = PlaceTower(typ, p[0], p[1])
            c = price_actions(state, me, gd, (act,))
            if c is None or float(c) > float(limit) + 1e-6:
                continue
            out.append(Candidate(key=f"open:place:{typ}:{cls}", cls=f"place:{typ}", spot=cls,
                                 step=OpeningStep(kind="place", tower=typ, nth=nth, x=p[0], y=p[1]),
                                 action=act, cost=float(c)))
    per: dict[str, int] = {}
    for t in towers:
        typ = str(t.type_name)
        per[typ] = per.get(typ, 0) + 1
        if typ not in gd.towers:
            continue
        for path in (0, 1):
            act = UpgradeTower(int(t.id), path)
            c = price_actions(state, me, gd, (act,))
            if c is None or float(c) > float(limit) + 1e-6:
                continue
            tier = int(t.upgrade_seq.count(path)) + 1
            out.append(Candidate(key=f"open:up:{typ}#{per[typ]}.{path}", cls=f"up:{typ}", spot="",
                                 step=OpeningStep(kind="upgrade", tower=typ, nth=per[typ], path=path, tier=tier),
                                 action=act, cost=float(c)))
    out.sort(key=lambda c: (-c.cost, c.key))
    return out[:max(0, int(max_rows))]


def _with_placed(state: Any, me: int, gd: Any, act: Any) -> Any | None:
    """A clone of ``state`` with the placement ``act`` on our board (the engine's action path; the clone's cash
    raised so the price never refuses it), so that a later placement is bound around it. None: refused."""
    from bloonsim.fast.rollout import Rollout

    try:
        r = Rollout(state, gd, require_native=False)
        ms = r.state
        before = {int(t) for t in ms.sides[int(me)].towers}
        ms.players[int(me)].cash = float(ms.players[int(me)].cash) + 1.0e6
        r.invalidate()
        r.submit(int(me), act, at_tick=int(r.tick))
        r.step(2)
        out = r.state
        if not any(int(t) not in before for t in out.sides[int(me)].towers):
            return None
        return out
    except Exception:  # noqa: BLE001 - no clone: the root's board
        return None


def _price(gd: Any, base: float) -> float:
    pm = float(getattr(gd.rules, "price_modifier", 1.0) or 1.0)
    return round(float(base) * pm / 5.0) * 5.0


def eco_tables(gd: Any, farm: str) -> tuple[dict, dict, float]:
    """(farm income per round by (p1, p2), the next tier's list price by (p1, p2, path), the placement price) of the
    eco tower ``farm`` (``economy.ledger.farm_rate``; the legal combos of its tier data)."""
    from bloonsim.economy import ledger as econ

    td = gd.towers[farm]
    combos = {tuple(int(x) for x in c) for c in (td.legal_combos or ())} | {(0, 0)}
    rate = {c: float(econ.farm_rate(gd, [(farm, c[0], c[1])])) for c in combos}
    nxt: dict[tuple[int, int, int], float] = {}
    for a, b in combos:
        for path in (0, 1):
            cur = (a, b)[path]
            n = (a + 1, b) if path == 0 else (a, b + 1)
            prices = td.upgrade_prices[path] if path < len(td.upgrade_prices) else ()
            if n in combos and cur < len(prices):
                nxt[(a, b, path)] = _price(gd, float(prices[cur]))
    return ({f"{k[0]},{k[1]}": v for k, v in rate.items()}, {f"{k[0]},{k[1]},{k[2]}": v for k, v in nxt.items()},
            _price(gd, float(td.base_cost)))


def make_policy(c: Candidate | None, state: Any, me: int, gd: Any, loadout: Sequence[str], *, value_rounds: float,
                sell_mod: float, farm_spots: Sequence[tuple[float, float]] = (),
                skip_types: Sequence[str] = ()) -> "OpeningLinePolicy":
    """The fork policy of candidate ``c`` (None: "open:stop", no purchase at all) on ``state``: its first purchase, then
    the greedy eco continuation (module docstring) with the farm spots ``farm_spots`` bound on the root."""
    sd = state.sides[int(me)]
    board: dict[str, list[list[int]]] = {}
    for t in _towers(state, me):
        board.setdefault(str(t.type_name), []).append(
            [int(t.id), int(t.upgrade_seq.count(0)), int(t.upgrade_seq.count(1))])
    known = sorted(int(t) for t in sd.towers)
    if c is None:
        return OpeningLinePolicy(first=None, board=board, known=known)
    s = c.step
    first = (s.kind, s.tower, int(s.nth), int(s.path), int(s.tier),
             None if s.kind != "place" else (float(s.x), float(s.y)), float(c.cost))
    farm = _farm_type(_main_loadout(loadout))
    cont = None
    if farm is not None and farm in gd.towers:
        rate, nxt, place = eco_tables(gd, farm)
        spots = [p for p in farm_spots if farm not in {str(t) for t in skip_types}]
        cont = {"farm": farm, "rate": rate, "next": nxt, "place": place, "spots": [list(p) for p in spots],
                "rounds": float(value_rounds), "sell_mod": float(sell_mod)}
    return OpeningLinePolicy(first=first, board=board, known=known, cont=cont)


def continuation_farm_spots(state: Any, me: int, gd: Any, loadout: Sequence[str], n: int = CONT_FARM_SPOTS,
                            bad_spots: Sequence[Any] = ()) -> list[tuple[float, float]]:
    """``n`` farm spots bound one after another on the root (each around the previous ones, on a clone), for the
    continuation's new farms."""
    from bloonsim.match.actions import PlaceTower

    farm = _farm_type(_main_loadout(loadout))
    if farm is None or farm not in gd.towers:
        return []
    cur, out = state, []
    for _i in range(max(0, int(n))):
        p = place_spot(cur, me, gd, loadout, farm, "farm", bad_spots)
        if p is None:
            break
        out.append(p)
        nxt = _with_placed(cur, me, gd, PlaceTower(farm, p[0], p[1]))
        if nxt is None:
            break
        cur = nxt
    return out


class OpeningLinePolicy:
    """Our side's policy inside an opening fork (the ``plan_free`` path of ``VulnForker.run_plan``): the candidate's
    purchase when the cash covers it (a refusal for the cash is retried, any other ends it), then the greedy eco
    continuation (module docstring). A placement's tower id is read from the board's ids at the next decision
    (``wants_towers``). Plain data: pickled to the fork workers."""

    plan_free = True

    def __init__(self, first: tuple | None, board: dict, known: Sequence[int], cont: dict | None = None) -> None:
        self.first = None if first is None else tuple(first)
        self.first_done = first is None
        self.board = {k: [list(x) for x in v] for k, v in board.items()}
        self.known = set(int(t) for t in known)
        self.cont = None if cont is None else dict(cont)
        self.spot_i = 0
        self.pending: tuple[Any, Any] | None = None  # (what, action)
        self.pending_at = 0
        self.awaiting: str | None = None
        self.issued: list[tuple[int, str]] = []

    # ---- the ReactionPolicy surface run_vuln reads ----
    @property
    def wants_towers(self) -> bool:
        return self.awaiting is not None

    @property
    def idle(self) -> bool:
        return self.first_done and self.cont is None and self.pending is None and self.awaiting is None

    def fork_copy(self, *_a: Any, **_k: Any) -> "OpeningLinePolicy":
        return copy.deepcopy(self)

    # ---- the steps ----
    def _first_now(self) -> tuple[Any, float] | None:
        from bloonsim.match.actions import PlaceTower, UpgradeTower

        kind, typ, nth, path, _tier, xy, price = self.first
        if kind == "place":
            return PlaceTower(typ, float(xy[0]), float(xy[1])), float(price)
        have = self.board.get(typ) or []
        if len(have) < nth:
            return None
        return UpgradeTower(int(have[nth - 1][0]), int(path)), float(price)

    def _best_eco(self) -> tuple[str, Any, float, float] | None:
        """(what, action, price, delta) of the best continuation step, None when none has a delta above 0."""
        from bloonsim.match.actions import PlaceTower, UpgradeTower

        c = self.cont
        if c is None:
            return None
        farm, rate, nxt, k = c["farm"], c["rate"], c["next"], float(c["rounds"])
        loss = 1.0 - float(c["sell_mod"])
        best = None
        for tid, a, b in self.board.get(farm) or ():
            for path in (0, 1):
                price = nxt.get(f"{a},{b},{path}")
                if price is None:
                    continue
                n = (a + 1, b) if path == 0 else (a, b + 1)
                d = (float(rate.get(f"{n[0]},{n[1]}", 0.0)) - float(rate.get(f"{a},{b}", 0.0))) * k - price * loss
                if best is None or d > best[3]:
                    best = ("tier", UpgradeTower(int(tid), path), float(price), float(d))
        if self.spot_i < len(c["spots"]):
            x, y = c["spots"][self.spot_i]
            price = float(c["place"])
            d = float(rate.get("0,0", 0.0)) * k - price * loss
            if best is None or d > best[3]:
                best = ("farm", PlaceTower(farm, float(x), float(y)), price, float(d))
        return best if best is not None and best[3] > 0.0 else None

    def decide(self, view: Any) -> list[Any]:
        now = int(getattr(view, "tick", 0) or 0)
        for res in getattr(view, "results", ()) or ():
            act, ok, why = res[0], bool(res[1]), (res[2] if len(res) > 2 else None)
            if self.pending is None or not (act is self.pending[1] or act == self.pending[1]):
                continue
            what = self.pending[0]
            self.pending = None
            why = str(getattr(why, "value", why))
            if ok:
                if type(act).__name__ == "PlaceTower":
                    self.awaiting = str(act.tower)
                else:
                    for row in self.board.get(self._type_of(int(act.tower_id))) or ():
                        if int(row[0]) == int(act.tower_id):
                            row[1 + int(act.path)] += 1
                if what == "first":
                    self.first_done = True
            elif why in RETRY:
                if what == "farm":
                    self.spot_i = max(0, self.spot_i - 1)  # the same spot again
            else:
                if what == "first":
                    self.first_done = True
                elif what == "farm":
                    pass  # that spot is taken (its index moved on at the issue): the next one
                else:
                    self.cont = None  # a refused tier: the continuation ends
        if self.pending is not None and now - int(self.pending_at) > PENDING_MAX_TICKS:
            self.pending = None
        if self.awaiting is not None:
            tw = getattr(view, "towers", None)
            if tw is None:
                return []
            new = sorted(int(t) for t in tw if int(t) not in self.known)
            self.known |= set(int(t) for t in tw)
            if new:
                self.board.setdefault(self.awaiting, []).append([new[0], 0, 0])
            self.awaiting = None
        if self.pending is not None:
            return []
        cash = getattr(view, "cash", None)
        if not self.first_done:
            fa = self._first_now()
            if fa is None:
                self.first_done = True
            else:
                act, price = fa
                if cash is not None and float(cash) + 1e-6 < price:
                    return []
                self.pending, self.pending_at = ("first", act), now
                self.issued.append((now, "first"))
                return [act]
        b = self._best_eco()
        if b is None:
            return []
        what, act, price, _d = b
        if cash is not None and float(cash) + 1e-6 < price:
            return []
        if what == "farm":
            self.spot_i += 1
        self.pending, self.pending_at = (what, act), now
        self.issued.append((now, what))
        return [act]

    def _type_of(self, tid: int) -> str:
        for typ, rows in self.board.items():
            if any(int(r[0]) == tid for r in rows):
                return typ
        return ""


__all__ = ["Candidate", "OpeningLinePolicy", "continuation_farm_spots", "eco_tables", "generate", "make_policy",
           "place_spot"]
