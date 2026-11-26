"""The search's atoms: one action each, chains come from sequencing.

An :class:`AtomSource` is built once per search on the root state (an exported ``MatchState``): the spot list of
every placeable tower type, and price caches. Per node it reads only the node's native observation
(``Rollout.observe``: towers with ids / tiers / sell values, cash, send menu, powers) and returns the affordable
atoms. Prices and legality come from ``lab.answers.price_actions`` (None = not offered), evaluated on an export of
the node's state once per distinct board (cached by the board); the engine is the last word: an atom it refuses
is dropped by the search.

The seven groups:

1. place tower t at spot s: t over the loadout's non-manual-aim, non-eco towers; s over ``pro_spots(env, t)`` that
   pass ``can_place`` at the root and are not recording-derived (``placement.pro_provenance``, ``recorded``), and the top
   ``N_COVER`` coverage spots of the map side's planner
   (``placement._place_planner``; ``SpotPlanner.score("coverage", range, tower=t)`` masked by ``valid(t)``, walked
   in descending order, kept when ``is_free`` and ``can_place`` and ``COVER_SEP_PX`` from every kept spot); eco
   towers (farm): the planner's farm spots chained (``_farm_chain``), clear of the measured best defence spots
   (``FARM_KEEP_CLEAR``), until ``FARM_SPOTS`` farms fit without overlap or none is free. A spot whose footprint overlaps a standing tower of the node is not offered. The Apprentice's
   and the Chipper's spots are then ordered as ``placement.measured_spots`` (``_by_strength``).
2. upgrade: every legal next tier of every standing tower, eco towers included.
3. eco send: every send of the node's send menu that is unlocked, has an income change above 0 and costs no more
   than the cash; once, and (``ECO_MAX_ATOM``) as many as the cash and the queue take, submitted 1 tick apart.
4. sell: every tower, from round ``SELL_FROM_ROUND``.
5. free moves: targeting changes (``loadout.targeting.tower_options``), ready tower abilities
   (``TowerView.ability_ready``), defensive powers with a use left and ready (the categories of
   ``opponent.instant.DEFENSIVE_CATEGORIES``; a placed power at ``track_point(.., RHS_FRACTION)``, the point the
   answers and the opening use).
6. the pro in the seat's recorded actions of the round: his upgrades and sends are the same atoms as
   groups 2 / 3; his whole round is a forced line of the search (``search.py``).
7. the bot's own round: a forced line of the search (``search.py``).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence


@dataclass(frozen=True)
class Atom:
    """One candidate move: ``key`` (stable, for the line), ``actions`` (submitted in order; ``gaps`` ticks after the
    first), ``cost`` (cash now), ``kind`` (place / upgrade / send / sell / targeting / ability / power), ``defence``
    (counts as defence spend), ``power`` (uses one power)."""

    key: str
    actions: tuple[Any, ...]
    cost: float
    kind: str
    defence: bool = False
    power: bool = False
    gaps: tuple[int, ...] = ()

    @property
    def action(self) -> Any:
        return self.actions[0]


#: the farms the farm spots hold at least (``AtomSource._farm_chain``)
FARM_SPOTS = 8


#: the measured best spots of each defence type no farm spot may overlap, by level: the chain takes the first level
#: that holds ``FARM_MIN`` farms, else the last (``AtomSource._farm_chain``)
FARM_KEEP_CLEAR = ({"MonkeyApprentice": 3, "Bloonchipper": 2}, {"MonkeyApprentice": 2, "Bloonchipper": 1},
                   {"MonkeyApprentice": 1, "Bloonchipper": 1}, {})
FARM_MIN = 3


def _by_strength(gd: Any, map_name: str, side: str, t: str, spots: list) -> list:
    """``spots`` of a measured type in the order of ``placement.measured_spots``, spots it does not hold in the
    table's order after; other types, and a map side not measured yet (``spot_facts.py spots`` measures it from
    this table), as given."""
    from bloonsim.maps_ai.placement import STRENGTH, measured_spots

    if t not in STRENGTH:
        return spots
    try:
        ms = measured_spots(gd, map_name, side, t)
    except ValueError:
        return spots
    rank = {(round(x, 1), round(y, 1)): k for k, (x, y) in enumerate(ms)}
    return sorted(spots, key=lambda s: rank.get((round(s[0], 1), round(s[1], 1)), 1 << 30))


def _sep_ok(p: tuple[float, float], kept: Iterable[tuple[float, float]], sep: float) -> bool:
    return all(math.hypot(p[0] - q[0], p[1] - q[1]) >= sep for q in kept)


@dataclass
class AtomSource:
    """Spots and prices of one search (module docstring)."""

    gd: Any
    me: int
    loadout: tuple[str, ...]
    params: Any
    rnd: int
    map_name: str
    map_side: str
    spots: dict[str, list[tuple[float, float, str]]] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    eco: frozenset = frozenset()
    place_types: tuple[str, ...] = ()
    _planner: Any = None
    _board_prices: dict = field(default_factory=dict)
    _modes: dict = field(default_factory=dict)
    _farm_rate: dict = field(default_factory=dict)
    exports: int = 0

    # ---- construction on the root ----
    @classmethod
    def build(cls, state: Any, me: int, gd: Any, loadout: Sequence[str], rnd: int, params: Any) -> "AtomSource":
        from bloonsim.economy.sells import ECO_TOWERS
        from bloonsim.lab.answers import _spot_env
        from bloonsim.loadout.loadouts import MANUAL_AIM_TOWERS
        from bloonsim.maps_ai import placement as PL

        sd = state.sides[int(me)]
        lt = tuple(str(t) for t in loadout)
        src = cls(gd=gd, me=int(me), loadout=lt, params=params, rnd=int(rnd), map_name=str(sd.map_name),
                  map_side=str(sd.map_side))
        src.eco = frozenset(t for t in ECO_TOWERS if t in gd.towers)
        src.place_types = tuple(t for t in dict.fromkeys(lt) if t in gd.towers and t not in MANUAL_AIM_TOWERS)
        env = _spot_env(state, me, gd, lt)
        types = tuple(sorted(set(src.place_types)))
        try:
            src._planner = PL._place_planner(gd, src.map_name, src.map_side, types, float(params.COVER_GRID_PX))
        except Exception as e:  # noqa: BLE001
            src.notes.append(f"planner: {type(e).__name__}: {e}")
        for t in src.place_types:
            out: list[tuple[float, float, str]] = []

            def add(x: float, y: float, why: str) -> None:
                if not _sep_ok((x, y), [(a, b) for a, b, _w in out], 4.0):
                    return
                if not PL.can_place(env, t, float(x), float(y)):
                    return
                out.append((float(x), float(y), why))

            # a defence type takes no recording-derived spot (the plan search uses no recording); a farm takes the
            # farm chain's spots only
            if t not in src.eco:
                prov = PL.pro_provenance(gd, src.map_name, src.map_side)
                try:
                    for x, y in PL.pro_spots(env, t):
                        if not PL.recorded(prov.get((t, round(x), round(y)), "")):
                            add(x, y, "pro_book")
                except Exception as e:  # noqa: BLE001
                    src.notes.append(f"pro_spots {t}: {type(e).__name__}: {e}")
            if t in src.eco and src._planner is not None:
                try:
                    src._farm_chain(env, t, out, add)
                except Exception as e:  # noqa: BLE001
                    src.notes.append(f"farm chain {t}: {type(e).__name__}: {e}")
            if t not in src.eco and src._planner is not None:
                n0 = len(out)
                try:
                    for x, y in src._coverage(env, t):
                        add(x, y, "coverage")
                        if len(out) - n0 >= int(params.N_COVER):
                            break
                except Exception as e:  # noqa: BLE001
                    src.notes.append(f"coverage {t}: {type(e).__name__}: {e}")
            src.spots[t] = _by_strength(gd, src.map_name, src.map_side, t, out)
        return src

    def _farm_chain(self, env: Any, t: str, out: list, add: Any) -> None:
        """``out`` (the farm spots so far) extended by the planner's "farm" spot (``SpotPlanner.choose``: clear of
        the path, near the anchor) anchored on the last spot of ``out``, free of the root board, of the measured
        best defence spots (a ``FARM_KEEP_CLEAR`` level, ``placement.measured_spots``) and of the held spots, until
        ``FARM_SPOTS`` are held or none is free; ``out`` is rebuilt at the next level while fewer than ``FARM_MIN`` are
        held. Held: ``out``'s spots taken in order, each that overlaps none taken before (the farms a plan can stand,
        ``search.children``)."""
        from types import SimpleNamespace

        from bloonsim.maps_ai import placement as PL

        sp = self._planner
        fp = sp.geom.footprints.get(t)

        def held() -> list[tuple[float, float]]:
            stand: list[Any] = []
            for x, y, _w in out:
                if not self._overlaps(t, (x, y), stand):
                    stand.append(SimpleNamespace(type_name=t, x=x, y=y))
            return [(s.x, s.y) for s in stand]

        for k, keep in enumerate(FARM_KEEP_CLEAR):
            out.clear()
            clear = [(sp.geom.footprints.get(d), q) for d, n in keep.items() if d in self.place_types
                     for q in PL.measured_spots(self.gd, self.map_name, self.map_side, d)[:n]]
            while len(h := held()) < FARM_SPOTS:
                occ = PL._occupied(env, sp) + clear + [(fp, q) for q in h]
                p = sp.choose(t, "farm", 0.0, occ, (), anchor=(out[-1][0], out[-1][1]) if out else None)
                n = len(out)
                if p is not None:
                    add(p[0], p[1], "farm_spot")
                if len(out) == n:
                    self.notes.append(f"farm chain {t} keep-clear level {k}: {len(h)} farms, then " + (
                        f"no free spot ({int(sp.valid(t).sum())} mask-valid cells)" if p is None else f"({p[0]:.0f},{p[1]:.0f}) refused"))
                    break
            if len(held()) >= FARM_MIN:
                return

    def _coverage(self, env: Any, t: str) -> Iterable[tuple[float, float]]:
        """The planner's grid points by descending coverage score for ``t``, mask-valid, free on the root board,
        ``COVER_SEP_PX`` apart (``can_place`` is checked by the caller)."""
        import numpy as np

        from bloonsim.maps_ai import placement as PL

        sp = self._planner
        valid = sp.valid(t)
        score = sp.score("coverage", PL._tower_range(self.gd, t), None, t)
        occupied = PL._occupied(env, sp)
        kept: list[tuple[float, float]] = []
        for i in np.argsort(-score, kind="stable"):
            if not valid[i] or not score[i] > 0.0:
                continue
            p = (float(sp.cand[i, 0]), float(sp.cand[i, 1]))
            if not sp.is_free(t, p, occupied) or not _sep_ok(p, kept, float(self.params.COVER_SEP_PX)):
                continue
            kept.append(p)
            yield p

    # ---- per node ----
    def _fp(self, t: str) -> Any:
        from bloonsim.maps_ai import placement as PL

        sp = self._planner
        fp = sp.geom.footprints.get(t) if sp is not None else None
        return fp if fp is not None else PL.footprint_for(self.gd, t)

    def _overlaps(self, t: str, p: tuple[float, float], towers: Sequence[Any]) -> bool:
        sp = self._planner
        if sp is None:
            return any(math.hypot(p[0] - float(o.x), p[1] - float(o.y)) < 8.0 for o in towers)
        fp = self._fp(t)
        if fp is None:
            return False
        for o in towers:
            ofp = self._fp(str(o.type_name))
            if ofp is not None and sp.geom.overlaps(fp, p, ofp, (float(o.x), float(o.y))):
                return True
        return False

    @staticmethod
    def board_key(obs: Any) -> tuple:
        return tuple(sorted((int(t.id), str(t.type_name), int(t.p1), int(t.p2), round(float(t.x), 1),
                             round(float(t.y), 1)) for t in _towers(obs)))

    def _prices(self, obs: Any, rollout: Any) -> dict[str, Any]:
        """Per board (cached): ``place`` {(t, x, y): price}, ``up`` {(tid, path): price or None}, ``modes``
        {tid: modes}; one export of the node's state on a miss."""
        bk = self.board_key(obs)
        hit = self._board_prices.get(bk)
        if hit is not None:
            return hit
        from bloonsim.lab.answers import price_actions
        from bloonsim.match.actions import PlaceTower, UpgradeTower

        ms = rollout.state
        self.exports += 1
        place: dict[tuple, float | None] = {}
        for t, sps in self.spots.items():
            for x, y, _w in sps:
                place[(t, x, y)] = price_actions(ms, self.me, self.gd, (PlaceTower(t, x, y),))
        up: dict[tuple, float | None] = {}
        modes: dict[int, tuple[str, ...]] = {}
        for tv in _towers(obs):
            tid = int(tv.id)
            for path in (0, 1):
                up[(tid, path)] = price_actions(ms, self.me, self.gd, (UpgradeTower(tid, path),))
            if self.params.TARGETING_ATOMS and str(tv.type_name) not in self.eco:
                try:
                    from bloonsim.loadout.targeting import NO_TARGET_TYPES, tower_options

                    if str(tv.type_name) not in NO_TARGET_TYPES:
                        modes[tid] = tuple(str(m) for m in tower_options(ms, self.gd, tid)[0])
                except Exception:  # noqa: BLE001 - a tower without a targeting say
                    pass
        out = {"place": place, "up": up, "modes": modes}
        self._board_prices[bk] = out
        return out

    def farm_rate(self, obs: Any) -> float:
        from bloonsim.economy.ledger import farm_rate

        key = tuple(sorted((str(t.type_name), int(t.p1), int(t.p2)) for t in _towers(obs)
                           if str(t.type_name) in self.eco))
        v = self._farm_rate.get(key)
        if v is None:
            try:
                v = float(farm_rate(self.gd, list(key))) if key else 0.0
            except Exception:  # noqa: BLE001
                v = 0.0
            self._farm_rate[key] = v
        return v

    def atoms_for(self, obs: Any, rollout: Any, rnd: int | None = None,
                  targeting_ids: Any = None) -> list[Atom]:
        """The affordable atoms of a node (module docstring), cheapest first within a group. ``targeting_ids``: the
        towers a targeting change may be offered for (None: every tower; ``TARGETING_ON_CHANGE``)."""
        from bloonsim.match.actions import PlaceTower, SellTower, SendBloons, SetTargeting, UpgradeTower, UseAbility

        p = self.params
        rnd = int(obs.round if rnd is None else rnd)
        cash = float(obs.me.cash or 0.0)
        towers = list(_towers(obs))
        pr = self._prices(obs, rollout)
        out: list[Atom] = []
        # 1. places
        for t, sps in self.spots.items():
            eco = t in self.eco
            for x, y, why in sps:
                c = pr["place"].get((t, x, y))
                if c is None or c > cash + 1e-6:
                    continue
                if self._overlaps(t, (x, y), towers):
                    continue
                out.append(Atom(f"place:{t}@{x:.0f},{y:.0f}", (PlaceTower(t, x, y),), float(c), "place",
                                defence=not eco))
        # 2. upgrades
        for tv in towers:
            for path in (0, 1):
                c = pr["up"].get((int(tv.id), path))
                if c is None or c > cash + 1e-6:
                    continue
                a = [int(tv.p1), int(tv.p2)]
                a[path] += 1
                out.append(Atom(f"up:{tv.type_name}#{tv.id}->{a[0]}{a[1]}", (UpgradeTower(int(tv.id), path),),
                                float(c), "upgrade", defence=str(tv.type_name) not in self.eco))
        # 3. eco sends
        for so in getattr(obs, "send_menu", None) or ():
            if not so.unlocked or not float(so.income_change) > 0.0:
                continue
            c = float(so.cost)
            if c <= 0.0 or c > cash + 1e-6:
                continue
            a = SendBloons(str(so.bloonset))
            out.append(Atom(f"send:{so.bloonset}", (a,), c, "send"))
            if p.ECO_MAX_ATOM:
                n = min(int(cash // c), int(p.SEND_QUEUE_LIMIT))
                if n >= 2:
                    out.append(Atom(f"send:{so.bloonset}x{n}", tuple(a for _ in range(n)), c * n, "send",
                                    gaps=tuple(range(n))))
        # 4. sells
        if rnd >= int(p.SELL_FROM_ROUND):
            for tv in towers:
                v = float(tv.sell_value or 0.0)
                if v > 0.0:
                    out.append(Atom(f"sell:{tv.type_name}#{tv.id}", (SellTower(int(tv.id)),), -v, "sell"))
        # 5. free moves
        if p.TARGETING_ATOMS:
            for tv in towers:
                if targeting_ids is not None and int(tv.id) not in targeting_ids:
                    continue
                for m in pr["modes"].get(int(tv.id), ()):
                    if tv.targeting is not None and m == str(tv.targeting):
                        continue
                    out.append(Atom(f"tgt:{tv.type_name}#{tv.id}->{m}", (SetTargeting(int(tv.id), m),), 0.0,
                                    "targeting"))
        if p.ABILITY_ATOMS:
            for tv in towers:
                for slot, left in tv.ability_ready or ():
                    if float(left) <= 0.0:
                        out.append(Atom(f"ability:{tv.type_name}#{tv.id}.{slot}", (UseAbility(int(tv.id), int(slot)),),
                                        0.0, "ability"))
        if p.POWER_ATOMS:
            for pw in getattr(obs.me, "powers", None) or ():
                a = self._power_action(str(pw.power))
                if a is None or int(pw.uses_left) <= 0 or float(pw.ready_in) > 0.0:
                    continue
                out.append(Atom(f"power:{str(pw.power).split('_', 1)[-1]}", (a,), 0.0, "power", power=True))
        return out

    def _power_action(self, name: str) -> Any | None:
        """The action of a defensive power (module docstring), None for any other."""
        hit = self._modes.get(("power", name), False)
        if hit is not False:
            return hit
        from bloonsim.fast.powers import native_power
        from bloonsim.match.actions import ActivatePower
        from bloonsim.opponent.instant import DEFENSIVE_CATEGORIES, RHS_FRACTION, track_point

        act = None
        pd = self.gd.powers.get(name)
        if pd is not None and pd.category in DEFENSIVE_CATEGORIES and pd.targeting_side in ("Self", "") \
                and native_power(self.gd, name):
            if pd.placement_mode == "Tower":
                pt = track_point(self.gd, self.map_name, self.map_side, name, RHS_FRACTION)
                if pt is not None:
                    act = ActivatePower(name, x=float(pt[0]), y=float(pt[1]))
            elif pd.placement_mode in ("InstantUse", ""):
                act = ActivatePower(name)
        self._modes[("power", name)] = act
        return act

    def spot_table(self) -> dict[str, list[list[Any]]]:
        return {t: [[round(x, 1), round(y, 1), w] for x, y, w in v] for t, v in self.spots.items()}


def _towers(obs: Any) -> list[Any]:
    return [t for t in (getattr(obs.my_board, "towers", None) or ()) if str(getattr(t, "kind", "tower")) == "tower"]


def atoms(state: Any, me: int, gd: Any, loadout: Sequence[str], rnd: int, params: Any) -> list[Atom]:
    """The one-shot form: the atoms of ``me`` on an exported ``state`` (a Rollout is made of it for the
    observation and the price export)."""
    from bloonsim.fast import Rollout

    r = Rollout(state, gd, require_native=False)
    src = AtomSource.build(state, me, gd, loadout, rnd, params)
    obs = r.observe(int(me), since_tick=int(r.tick))
    return src.atoms_for(obs, r, rnd)


__all__ = ["Atom", "AtomSource", "atoms"]
