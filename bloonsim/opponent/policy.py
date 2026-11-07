"""A defender type as a fork policy (SPEC §2.2 ``policy.py``).

:class:`OpponentPolicy` runs in a forker's own side slot (``VulnForker.run_vuln`` / ``run_plan`` with ``policy``):
the duck protocol ``idle`` / ``fork_copy()`` / ``decide(ReactionView) -> list[Action]`` the vulnerability finder
consumes (``vulnfinder.py`` run_vuln's decision loop). It is side-agnostic (the forker's side is whoever it plays) and
plain data: its :class:`~.types.Menu` of actions is precomputed on the belief state by :func:`menu_for`, so it
pickles without a MatchState / GameData (``forkpool.dumps``).

Semantics of :meth:`OpponentPolicy.decide`: the trigger is the first ``view.started`` wave that is not a pure eco set
(``opponent.belief.eco_wave``) at tick ``t0`` (or ``rush_tick`` when the rush is already on the field at the fork
point); at the first decision tick ``>= t0 + latency_ticks`` it spends ``spend_fraction x (view.cash + sellable)``:
its free actions first (Tower Boost / abilities / spikes when the type has them), then purchases down its family
preference (upgrades covering first, new towers at the pro spot), funded by sells only as far as needed (plantations
first, never an x-3+ bank) when the type sells; one burst, then ``idle``; a refused action (``view.results``) is
retried once at the next decision."""

from __future__ import annotations

import copy
from typing import Any, Mapping, Sequence

from bloonsim.opponent.types import DefenderType, Menu, band_of

__all__ = ["Menu", "OpponentPolicy", "menu_for", "make_policy", "stream"]

TOWER_BOOST = "TowerPower_Boost"
RED_HOT_SPIKES = "TrackPower_RedHotSpikes"
#: successive upgrades a menu lists per tower (both paths interleaved, legal combos only)
MENU_TIERS_PER_TOWER = 3
#: an eco tower at this tier or above (factory / BIA / x-3 bank) is never sold for defence
NEVER_SELL_TIER = 3


def stream(seed: int, name: str) -> Any:
    """The seeded ``rng.Stream`` of SPEC §3 (``name`` e.g. ``"opponent.latency.<tick>"``)."""
    from bloonsim.rng import Stream, fnv1a64, splitmix64

    return Stream(state=splitmix64((int(seed) ^ fnv1a64(str(name))) & 0xFFFFFFFFFFFFFFFF))


def _eco_name(name: str) -> bool:
    from bloonsim.opponent.belief import eco_wave

    return bool(name) and eco_wave(name)


class OpponentPolicy:
    """Runs in the forker's own side slot: conforms to the ReactionPolicy duck protocol VulnForker.run_vuln consumes
    (vulnfinder.py:652-663): attribute ``idle``, ``fork_copy()``, ``decide(view) -> list[Action]``. Plain data only
    (picklable without MatchState / GameData: forkpool.dumps)."""

    def __init__(self, dtype: DefenderType, menu: Menu, *, band: int, latency_ticks: int, spend_fraction: float,
                 cash_now: float, sellable: float, tick0: int, name: str, rush_tick: int | None = None) -> None:
        self.dtype = dtype
        self.menu = menu
        self.band = int(band)
        self.latency_ticks = max(0, int(latency_ticks))
        self.spend_fraction = max(0.0, min(1.0, float(spend_fraction)))
        self.cash_now = float(cash_now)
        self.sellable = max(0.0, float(sellable))
        self.tick0 = int(tick0)
        self.name = str(name)
        #: the trigger tick (None until his field shows a non-eco wave of the rush; ``rush_tick``: already on)
        self.trigger: int | None = None if rush_tick is None else int(rush_tick)
        self.fired = False
        self.retried = False
        self.issued: list[Any] = []
        self.log: list[tuple[int, str]] = []
        #: [overkill MODEL] the bursts after the first, the next one's tick, the menu items already bought
        self.bursts_done = 0
        self.next_burst: int | None = None
        self.used_up: frozenset[int] = frozenset()
        self.used_new: frozenset[int] = frozenset()
        #: new-tower types placed and waiting for their id (their chain follows), the ids already known
        self.pending_new: tuple[str, ...] = ()
        self.known_ids: frozenset[int] = frozenset(menu.base_ids)
        #: the RBE of the rush's non-eco waves seen on his field so far (the boost threshold reads it)
        self.rush_rbe = 0.0
        self.idle: bool = self._never_acts()

    @property
    def wants_towers(self) -> bool:
        """Whether the next view should carry the side's tower ids (a placed tower's chain waits for its id)."""
        return bool(self.pending_new)

    # ---- identity ----
    @property
    def key(self) -> str:
        """Type + draw: what a fork's ``set_key`` must carry (``ForkJob.key`` ignores the policy)."""
        return f"type:{self.dtype.name}@l{self.latency_ticks}s{self.spend_fraction:.3f}"

    def set_key(self, prefix: str = "") -> str:
        """``f"{prefix}|{key}"``: the ``set_key`` of a fork run with this policy (two draws never collide)."""
        return f"{prefix}|{self.key}" if prefix else self.key

    def _never_acts(self) -> bool:
        t = self.dtype
        if tuple(t.family)[:1] == ("none",):
            return True
        free = ((t.boosts or t.boost_rbe is not None) and self.menu.boost is not None) or (
            t.abilities and bool(self.menu.abilities)) or (
            t.spikes and self.menu.spikes is not None)
        return not free and self.spend_fraction <= 0.0

    def fork_copy(self) -> "OpponentPolicy":
        c = copy.copy(self)
        c.issued = list(self.issued)
        c.log = list(self.log)
        return c

    # ---- the protocol ----
    def decide(self, view: Any) -> list[Any]:
        if self.idle:
            return []
        now = int(view.tick)
        names = list(getattr(view, "names", ()) or ())
        for i, rbe in enumerate(getattr(view, "started", ()) or ()):
            if _eco_name(str(names[i]) if i < len(names) else ""):
                continue
            try:
                self.rush_rbe += float(rbe)
            except (TypeError, ValueError):
                pass
            if self.trigger is None:
                self.trigger = now
                self.log.append((now, "trigger"))
        if self.trigger is None:
            return []
        if not self.fired:
            if now < self.trigger + self.latency_ticks:
                return []
            acts = self._burst(view)
            self.fired = True
            self.issued = list(acts)
            self.log.append((now, f"burst {len(acts)}"))
            if int(self.dtype.rebursts) > 0:
                self.next_burst = now + max(1, int(self.dtype.reburst_ticks) or 180)
            if not acts and not self._more():
                self.idle = True
            return acts
        out: list[Any] = []
        if not self.retried:
            self.retried = True
            refused = [r[0] for r in (getattr(view, "results", ()) or ()) if len(r) >= 2 and not r[1]]
            again = [a for a in refused if any(a == b for b in self.issued)]
            if again:
                self.log.append((now, f"retry {len(again)}"))
            out += again
        cash = float(view.cash) if getattr(view, "cash", None) is not None else 0.0
        # [overkill MODEL] a new tower that stands gets its tiers (the human's place-then-upgrade); a refused
        # placement waits for nothing
        if self.pending_new:
            left = list(self.pending_new)
            for r in getattr(view, "results", ()) or ():
                a = r[0] if r else None
                if len(r) >= 2 and not r[1] and type(a).__name__ == "PlaceTower" and str(a.tower) in left:
                    left.remove(str(a.tower))
            self.pending_new = tuple(left)
        tw = getattr(view, "towers", None)
        if self.pending_new and tw is not None:
            fresh = sorted(int(i) for i in tw if int(i) not in self.known_ids)
            chains = dict(self.menu.new_chains)
            left = list(self.pending_new)
            for tid in fresh:
                if not left:
                    break
                typ = left.pop(0)
                self.known_ids = self.known_ids | {tid}
                spent = 0.0
                for price, path in chains.get(typ, ())[: max(0, int(self.dtype.new_tiers))]:
                    if spent + float(price) > max(0.0, cash) + 1e-6:
                        break
                    out.append(_upgrade(tid, path))
                    spent += float(price)
                cash -= spent
                self.log.append((now, f"chain {typ}#{tid} {len(out)}"))
            self.pending_new = tuple(left)
        # [overkill MODEL] the bursts after the first: the cash the rush window's income brings, spent again
        if self.next_burst is not None and self.bursts_done < int(self.dtype.rebursts) and now >= self.next_burst:
            acts = self._burst(view, first=False, cash=cash)
            self.bursts_done += 1
            self.next_burst = now + max(1, int(self.dtype.reburst_ticks) or 180)
            self.issued = list(acts)
            self.retried = False
            self.log.append((now, f"reburst {self.bursts_done} {len(acts)}"))
            out += acts
        if not self._more() and self.retried:
            self.idle = True
        return out

    def _more(self) -> bool:
        return bool(self.pending_new) or (self.next_burst is not None
                                          and self.bursts_done < int(self.dtype.rebursts))

    def _burst(self, view: Any, *, first: bool = True, cash: float | None = None) -> list[Any]:
        t, m = self.dtype, self.menu
        if cash is None:
            cash = float(view.cash) if getattr(view, "cash", None) is not None else self.cash_now
        sellable = self.sellable if first else 0.0
        budget = self.spend_fraction * (max(0.0, cash) + sellable)
        free: list[Any] = []
        if first:
            if m.boost is not None and t.fires_boost(self.rush_rbe):
                free.append(m.boost)
            if t.abilities:
                free.extend(m.abilities)
            if t.spikes and m.spikes is not None:
                free.append(m.spikes)
            if t.powers:
                free.extend(m.other_powers)
        spendable = budget if (t.sells and first) else min(budget, max(0.0, cash))
        order = [f for f in t.family if f in ("upgrade", "new_tower")] or ["upgrade", "new_tower"]
        chosen: list[Any] = []
        total = 0.0
        used_up, used_new = set(self.used_up), set(self.used_new)
        for fam in order:
            if fam == "upgrade":
                skipped: set[tuple[int, int]] = set()
                for i, (_rank, price, act) in enumerate(m.upgrades):
                    if i in used_up:
                        continue
                    k = (int(act.tower_id), int(act.path))
                    if k in skipped:
                        continue
                    if total + float(price) <= spendable + 1e-6:
                        chosen.append(act)
                        used_up.add(i)
                        total += float(price)
                    else:
                        skipped.add(k)  # a later tier of this path needs this one first
            elif fam == "new_tower":
                for i, (price, act) in enumerate(m.new_towers):
                    if i in used_new:
                        continue
                    if total + float(price) <= spendable + 1e-6:
                        chosen.append(act)
                        used_new.add(i)
                        total += float(price)
                        if int(t.new_tiers) > 0:
                            self.pending_new = self.pending_new + (str(act.tower),)
        self.used_up, self.used_new = frozenset(used_up), frozenset(used_new)
        sells: list[Any] = []
        deficit = total - max(0.0, cash)
        if t.sells and first:
            for v, act in m.sells:
                if deficit <= 1e-6:
                    break
                sells.append(act)
                deficit -= float(v)
        return free + sells + chosen


# ------------------------------------------------------------------------------------------------------------------
# the menu and the factory
# ------------------------------------------------------------------------------------------------------------------

#: [overkill MODEL] tiers a new tower's chain lists (the type's ``new_tiers`` takes its first ones)
MENU_NEW_TIERS = 4


def _upgrade(tid: int, path: int) -> Any:
    from bloonsim.match.actions import UpgradeTower

    return UpgradeTower(int(tid), int(path))


def _new_chain(gd: Any, typ: str, steps: int = MENU_NEW_TIERS) -> tuple[tuple[float, int], ...]:
    """((price, path), ...) of a bare ``typ``'s next tiers, the dearest legal native path per step (the
    :func:`_upgrade_menu` rule)."""
    from bloonsim.data.upgrades import is_legal_combo
    from bloonsim.fast.bridge import upgrade_native

    td = gd.towers.get(typ)
    if td is None:
        return ()
    pm = float(gd.rules.price_modifier)
    p, seq, out = [0, 0], (), []
    for _ in range(int(steps)):
        best = None
        for path in (0, 1):
            prices = td.upgrade_prices[path] if path < len(td.upgrade_prices) else ()
            n = [p[0], p[1]]
            n[path] += 1
            if p[path] >= len(prices) or not is_legal_combo(gd, typ, n[0], n[1]):
                continue
            if not upgrade_native(gd, typ, seq, path):
                continue
            c = float(prices[p[path]]) * pm
            if best is None or (-c, path) < (-best[0], best[1]):
                best = (c, path)
        if best is None:
            break
        out.append((round(best[0], 2), int(best[1])))
        p[best[1]] += 1
        seq = seq + (best[1],)
    return tuple(out)

def _upgrade_menu(state: Any, side: int, gd: Any) -> tuple[tuple[int, float, Any], ...]:
    from bloonsim.data.upgrades import is_legal_combo, tiers_of
    from bloonsim.economy.sells import ECO_TOWERS
    from bloonsim.fast.bridge import upgrade_native
    from bloonsim.match.actions import UpgradeTower

    pm = float(gd.rules.price_modifier)
    towers = [t for t in state.sides[side].towers.values()
              if t.kind == "tower" and t.type_name in gd.towers and t.type_name not in ECO_TOWERS]
    # covers-leak rank: the most invested towers first (the pros' "upgrade the tower that holds the line")
    towers.sort(key=lambda t: (-sum(tiers_of(tuple(t.upgrade_seq))), int(t.id)))
    out: list[tuple[int, int, float, Any]] = []
    for rank, t in enumerate(towers):
        td = gd.towers[t.type_name]
        p = list(tiers_of(tuple(t.upgrade_seq)))
        seq = tuple(t.upgrade_seq)
        for step in range(MENU_TIERS_PER_TOWER):
            best = None
            for path in (0, 1):
                prices = td.upgrade_prices[path] if path < len(td.upgrade_prices) else ()
                n = [p[0], p[1]]
                n[path] += 1
                if p[path] >= len(prices) or not is_legal_combo(gd, t.type_name, n[0], n[1]):
                    continue
                if not upgrade_native(gd, t.type_name, seq, path):
                    continue
                c = float(prices[p[path]]) * pm
                if best is None or (-c, path) < (-best[0], best[1]):
                    best = (c, path)  # dearest first
            if best is None:
                break
            c, path = best
            out.append((rank, step, c, UpgradeTower(int(t.id), path)))
            p[path] += 1
            seq = seq + (path,)
    out.sort(key=lambda r: (r[0], r[1]))
    return tuple((r, c, a) for r, _s, c, a in out)


def _sell_menu(state: Any, side: int, gd: Any) -> tuple[tuple[float, Any], ...]:
    from bloonsim.data.upgrades import tiers_of
    from bloonsim.economy.sells import ECO_TOWERS, sell_values
    from bloonsim.match.actions import SellTower

    towers = state.sides[side].towers
    rows = []
    for tid, v in sell_values(state, gd, side, ECO_TOWERS):
        t = towers[tid]
        if max(tiers_of(tuple(t.upgrade_seq)) or (0,)) >= NEVER_SELL_TIER:
            continue
        rows.append((0 if t.type_name == "BananaFarm" else 1, float(v), int(tid)))
    rows.sort()
    return tuple((v, SellTower(tid)) for _k, v, tid in rows)


def _power_menu(state: Any, side: int, gd: Any) -> tuple[Any, Any, tuple[Any, ...]]:
    from bloonsim.decision.reactions import DEFENSIVE_CATEGORIES, ReactionConfig, rhs_point, track_point
    from bloonsim.fast.powers import native_power
    from bloonsim.match.actions import ActivatePower

    sd = state.sides[side]
    boost = spikes = None
    other: list[Any] = []
    frac = float(ReactionConfig().track_fraction)
    for t in state.players[side].powers:
        if t.uses >= t.max_uses:
            continue
        pd = gd.powers.get(t.power)
        if pd is None:
            continue
        if t.power == TOWER_BOOST:
            boost = ActivatePower(TOWER_BOOST)
            continue
        if t.power == RED_HOT_SPIKES:
            pt = rhs_point(gd, sd.map_name, sd.map_side)
            if pt is not None:
                spikes = ActivatePower(RED_HOT_SPIKES, x=pt[0], y=pt[1])
            continue
        if pd.category not in DEFENSIVE_CATEGORIES or pd.targeting_side not in ("Self", ""):
            continue
        if not native_power(gd, t.power):
            continue
        if pd.placement_mode == "Tower":
            pt = track_point(gd, sd.map_name, sd.map_side, t.power, frac)
            if pt is not None:
                other.append(ActivatePower(t.power, x=pt[0], y=pt[1]))
        elif pd.placement_mode in ("InstantUse", ""):
            other.append(ActivatePower(t.power))
    return boost, spikes, tuple(other)


def menu_for(state: Any, side: int, gd: Any, *, loadout: tuple[str, ...], priors: Any = None) -> Menu:
    """The :class:`Menu` of ``side`` on ``state``: the next tiers of its non-eco towers (most invested first, up to
    :data:`MENU_TIERS_PER_TOWER` each, legal and native), a new tower of each loadout type at its first free pro book
    spot (``priors``: a mapping with ``"book"``, a loaded book for ``reactions.placement_candidates``; else the
    shipped book / coverage spot), its eco sells (farms first, cheapest first, never tier 3+), its ready abilities,
    Tower Boost, Red Hot Spikes and other defensive powers with a use left."""
    from bloonsim.decision.killfinder import _ability_actions
    from bloonsim.decision.reactions import placement_candidates
    from bloonsim.economy.sells import ECO_TOWERS

    side = int(side)
    book = priors.get("book") if isinstance(priors, Mapping) else None
    news: list[tuple[float, Any]] = []
    for typ in dict.fromkeys(loadout):
        if typ in ECO_TOWERS or typ not in gd.towers:
            continue
        c = placement_candidates(state, gd, side, (typ,), book=book)
        if c:
            news.append((float(c[0][0]), c[0][1]))
    news.sort(key=lambda r: r[0])
    boost, spikes, other = _power_menu(state, side, gd)
    chains = tuple((str(a.tower), _new_chain(gd, str(a.tower))) for _p, a in news)
    return Menu(upgrades=_upgrade_menu(state, side, gd), new_towers=tuple(news), sells=_sell_menu(state, side, gd),
                abilities=tuple(_ability_actions(state, gd, side, ready_only=True)), boost=boost, spikes=spikes,
                other_powers=other, new_chains=chains,
                base_ids=frozenset(int(i) for i in state.sides[side].towers))


def make_policy(dtype: DefenderType, state: Any, side: int, gd: Any, *, band: int | None = None, cls: str | None = None,
                u_latency: float, u_spend: float, tick0: int | None = None, loadout: Sequence[str] = (),
                priors: Any = None, rush_tick: int | None = None, menu: Menu | None = None) -> OpponentPolicy:
    """The policy of ``dtype`` for ``side`` on ``state`` with the draws ``u_latency`` / ``u_spend`` in [0, 1)
    (:func:`stream`); ``band`` default the state's round band; ``menu`` reuses a menu built on the same state."""
    side = int(side)
    if band is None:
        band = band_of(int(state.sides[side].round.round))
    m = menu if menu is not None else menu_for(state, side, gd, loadout=tuple(loadout), priors=priors)
    lat = dtype.latency_draw(int(band), cls, float(u_latency))
    spend = dtype.spend_draw(float(u_spend))
    return OpponentPolicy(dtype, m, band=int(band), latency_ticks=lat, spend_fraction=spend,
                          cash_now=float(state.players[side].cash), sellable=m.sellable,
                          tick0=int(state.tick if tick0 is None else tick0), name=f"{dtype.name}@{lat}",
                          rush_tick=rush_tick)
