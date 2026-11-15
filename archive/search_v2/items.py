"""Search v2's items (``docs/league/SEARCH_V2.md`` §4.1, brief S1 item 1): one purchasable thing each, keyed by the
tower's **spot**, never by its engine id, so the same board reached in another order has the same keys.

    place:<type>@<x>,<y>            a tower placed at a kept spot
    up:<type>@<x>,<y>-><p1><p2>     the next tier of the tower standing at that spot (the tiers after the upgrade)
    sell:<type>@<x>,<y>             from round ``SELL_FROM_ROUND`` (S3 adds rule (s))

Spots and prices come from :class:`ladder_lib.atoms.AtomSource` (v1's spot lists in S1; S2's coverage classes
when ``SPOTS_V2``). No targeting, ability, power or send items: those are the policies of §7 (S3).

Canonical index = (kind order place, up, eco, sell, power; then key). A decision submits its set in canonical
order (:func:`submit_order`). Prices are cached by the board by spots (:meth:`ItemSource.prices`).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Sequence

KIND_ORDER = {"place": 0, "up": 1, "eco": 2, "sell": 3, "power": 4}
#: a standing tower belongs to the kept spot of its type within this many pixels (else its own rounded position)
SPOT_SNAP_PX = 6.0


@dataclass(frozen=True)
class Item:
    """One purchasable thing (module docstring). ``acts``: the actions, submitted in order at the decision tick;
    ``tid`` the engine id of the tower an ``up`` / ``sell`` acts on (looked up by spot on the node's observation);
    ``spot`` (type, x, y) of a place, or of the tower acted on."""

    key: str
    kind: str
    cost: float
    acts: tuple[Any, ...]
    defence: bool
    index: tuple
    spot: tuple[str, float, float]
    tid: int | None = None
    #: never put to sleep (S3: eco modes and wave-tick items, whose value depends on when they are taken)
    nosleep: bool = False
    #: S3: an eco mode this item sets (the search keeps it on the node), or the power it uses
    mode: Any = None
    power: bool = False
    #: S3: the targeting a placed tower is set to after it lands (TARGET_BRANCH)
    tgt: str | None = None

    def actions(self, obs: Any = None) -> tuple[Any, ...]:
        return self.acts


def spot_id(x: float, y: float) -> str:
    return f"{float(x):.0f},{float(y):.0f}"


class ItemSource:
    """Wraps :class:`ladder_lib.atoms.AtomSource` (built on the root): ``items_for(obs, rollout)`` -> every item of
    the node with its price (affordable or not; the search filters by cash), in canonical order."""

    def __init__(self, atom_source: Any, params2: Any, extra_spots: dict[str, list] | None = None) -> None:
        self.src = atom_source
        self.p = params2
        self.notes: list[str] = []
        self._spot_prices: dict[tuple, dict] = {}
        self.price_hits = self.price_misses = 0
        #: S3: callables (obs, rollout, rnd) -> list[Item] of the policy items (eco modes, branched free moves)
        self.extra: list[Any] = []
        if extra_spots:
            for t, sps in extra_spots.items():
                have = self.src.spots.setdefault(t, [])
                for x, y, why in sps:
                    if all(math.hypot(x - a, y - b) >= 4.0 for a, b, _w in have):
                        have.append((float(x), float(y), why))

    @property
    def eco(self) -> frozenset:
        return self.src.eco

    def spot_of(self, tv: Any) -> tuple[str, float, float]:
        """The kept spot (type, x, y) a standing tower belongs to (module constant ``SPOT_SNAP_PX``)."""
        t = str(tv.type_name)
        x, y = float(tv.x), float(tv.y)
        best = None
        bd = SPOT_SNAP_PX
        for sx, sy, _w in self.src.spots.get(t, ()):
            d = math.hypot(sx - x, sy - y)
            if d <= bd:
                best, bd = (sx, sy), d
        if best is None:
            return (t, round(x), round(y))
        return (t, best[0], best[1])

    def board_key(self, obs: Any) -> tuple:
        """The board by spots: sorted (type, p1, p2, spot id, targeting) (the canonical key of §4.3)."""
        rows = []
        for tv in _towers(obs):
            t, x, y = self.spot_of(tv)
            rows.append((t, int(tv.p1), int(tv.p2), spot_id(x, y), None if tv.targeting is None else str(tv.targeting)))
        return tuple(sorted(rows))

    def prices(self, obs: Any, rollout: Any) -> dict[str, Any]:
        """Prices by spot (A4): ``place`` {(t, x, y): price}, ``up`` {(spot, path): price}, cached by the board as
        sorted (type, p1, p2, spot id) (v1's cache is keyed by tower ids, so every line had its own; a miss exports
        the node's state once through :meth:`AtomSource._prices`)."""
        towers = _towers(obs)
        sk = tuple(sorted((str(tv.type_name), int(tv.p1), int(tv.p2), spot_id(*self.spot_of(tv)[1:]))
                          for tv in towers))
        hit = self._spot_prices.get(sk)
        if hit is not None:
            self.price_hits += 1
            return hit
        pr = self.src._prices(obs, rollout)
        self.src._board_prices.clear()  # the id-keyed cache is not reused
        up = {}
        for tv in towers:
            sp = self.spot_of(tv)
            for path in (0, 1):
                up[(sp, path)] = pr["up"].get((int(tv.id), path))
        out = {"place": pr["place"], "up": up}
        self._spot_prices[sk] = out
        self.price_misses += 1
        return out

    def items_for(self, obs: Any, rollout: Any, rnd: int | None = None) -> list[Item]:
        from bloonsim.match.actions import PlaceTower, SellTower, UpgradeTower

        rnd = int(obs.round if rnd is None else rnd)
        towers = _towers(obs)
        sells = rnd >= int(self.p.SELL_FROM_ROUND)
        ck = (rnd if sells else min(rnd, int(self.p.SELL_FROM_ROUND)),
              tuple(sorted((int(tv.id), str(tv.type_name), int(tv.p1), int(tv.p2), round(float(tv.x), 1),
                            round(float(tv.y), 1), float(tv.sell_value or 0.0) if sells else 0.0) for tv in towers)))
        cache = getattr(self, "_items_cache", None)
        if cache is None:
            cache = self._items_cache = {}
        hit = cache.get(ck)
        if hit is not None and not self.extra:
            self.items_hits = getattr(self, "items_hits", 0) + 1
            return list(hit)
        pr = self.prices(obs, rollout)
        out: list[Item] = []
        groups = getattr(self.src, "spot_classes", None)
        for t, sps in self.src.spots.items():
            eco = t in self.src.eco
            if groups is not None and t in groups:  # S2: one item per class, its first free member
                used: set[str] = set()
                for g in groups[t]:
                    for x, y in g:
                        c = pr["place"].get((t, x, y))
                        key = f"place:{t}@{spot_id(x, y)}"
                        if c is None or key in used or self.src._overlaps(t, (x, y), towers):
                            continue
                        used.add(key)
                        out.append(Item(key, "place", float(c), (PlaceTower(t, x, y),), not eco,
                                        (KIND_ORDER["place"], key), (t, x, y)))
                        break
                continue
            for x, y, _why in sps:
                c = pr["place"].get((t, x, y))
                if c is None:
                    continue
                if self.src._overlaps(t, (x, y), towers):
                    continue
                key = f"place:{t}@{spot_id(x, y)}"
                out.append(Item(key, "place", float(c), (PlaceTower(t, x, y),), not eco,
                                (KIND_ORDER["place"], key), (t, x, y)))
        for tv in towers:
            sp = self.spot_of(tv)
            sid = spot_id(sp[1], sp[2])
            eco = str(tv.type_name) in self.src.eco
            for path in (0, 1):
                c = pr["up"].get((sp, path))
                if c is None:
                    continue
                a = [int(tv.p1), int(tv.p2)]
                a[path] += 1
                key = f"up:{tv.type_name}@{sid}->{a[0]}{a[1]}"
                out.append(Item(key, "up", float(c), (UpgradeTower(int(tv.id), path),), not eco,
                                (KIND_ORDER["up"], key), sp, int(tv.id)))
        if rnd >= int(self.p.SELL_FROM_ROUND):
            for tv in towers:
                v = float(tv.sell_value or 0.0)
                if v <= 0.0:
                    continue
                sp = self.spot_of(tv)
                key = f"sell:{tv.type_name}@{spot_id(sp[1], sp[2])}"
                out.append(Item(key, "sell", -v, (SellTower(int(tv.id)),), False, (KIND_ORDER["sell"], key), sp,
                                int(tv.id)))
        for fn in self.extra:
            out.extend(fn(obs, rollout, rnd))
        out.sort(key=lambda i: i.index)
        if not self.extra:
            if len(cache) > 200000:
                cache.clear()
            cache[ck] = tuple(out)
        return out

    def compatible(self, items: Sequence[Item]) -> bool:
        """No two places overlapping, one action per tower (v1's ``Search._compatible`` rules)."""
        places: list[tuple[str, float, float]] = []
        tids: set[int] = set()
        ecos = 0
        send_sets: set[str] = set()
        for it in items:
            if it.kind == "eco":
                if str(it.key).startswith("send:"):
                    # round 8: discrete sends: one count item per bloonset (several sets may be sent in one step)
                    bs = str(it.key)[5:].rsplit("x", 1)[0]
                    if bs in send_sets:
                        return False
                    send_sets.add(bs)
                    continue
                ecos += 1  # one stream mode change (or eco:off) a set
                if ecos > 1:
                    return False
                continue
            if it.kind == "power" and it.tid is None:
                continue
            if it.kind == "place":
                t, x, y = it.spot
                for pt, px, py in places:
                    if self.src._overlaps(t, (x, y), [_Fake(pt, px, py)]):
                        return False
                places.append((t, x, y))
            elif it.tid is not None:
                if it.tid in tids:
                    return False
                tids.add(it.tid)
        return True

    def spot_table(self) -> dict[str, list[list[Any]]]:
        return self.src.spot_table()


def submit_order(items: Sequence[Item]) -> list[Item]:
    """The submission order of a set: the canonical index (§4.1: place, up, eco, sell, power; then key). A
    purchase funded by a sell in the same set is submitted before the sell and may be refused for cash (the
    design's order, decided 2026-11-13); the refusal drops that child (counted in ``refused_by``)."""
    return sorted(items, key=lambda i: i.index)


class _Fake:
    def __init__(self, t: str, x: float, y: float) -> None:
        self.type_name, self.x, self.y = t, x, y


def _towers(obs: Any) -> list[Any]:
    return [t for t in (getattr(obs.my_board, "towers", None) or ()) if str(getattr(t, "kind", "tower")) == "tower"]


__all__ = ["Item", "ItemSource", "KIND_ORDER", "spot_id", "submit_order"]
