"""Search v2's free-move policies and eco streams (``docs/league/SEARCH_V2.md`` §7, §4.4, §3.4; brief S3).

Each policy runs inside a node at every poll (:meth:`Policy.on_poll`); each has a switch that turns it into a branch
(items the search decides on, :meth:`Policy.items`):

| move | policy | switch |
|---|---|---|
| targeting | set once after the placement lands, to ``TARGET_DEFAULT[type]`` (default First, the engine's) | ``TARGET_BRANCH``: the place item of those types once per mode of ``TARGET_SET`` |
| abilities | fired at the first poll the ability is ready and a bloon of our field is within the tower's base range (``ABILITY_RULE = "in_range"``; ``"never"``) | ``ABILITY_BRANCH``: ``ability:<type>@<spot>.<slot>`` items of cost 0 at wave ticks only |
| powers | never used | ``POWER_BRANCH``: each defensive power with a use left (``AtomSource._power_action``) an item of cost 0 at wave ticks only |
| sells | items from ``SELL_FROM_ROUND`` | ``SELLS``: rule (s), the tick the field became clear is a decision point |
| eco | the node's eco mode: off, or (bloonset, protect) | ``ECO_COUNTS``: ``send:<set>x1/x2/x4`` items |

**Eco modes** (§4.4). The bloonsets offered: unlocked sends of the node's menu with an income change above 0 not
dominated on (income change / cost, income change per second of queue time = quantity x interval), at most
``ECO_SETS``. Protect options: none, and the ``ECO_PROTECT`` cheapest awake unaffordable items y. Item
``eco:<set>/<protect key or none>`` (kind ``eco``, cost one send's: sleep applies to it), ``eco:off`` when on (cost 0,
never asleep). While on, at every poll: a send is submitted while the queue of our sends against him
(``queued_against``) is below ``SEND_QUEUE_LIMIT`` and ``cash - cost >= 0``, and with a protected y also
``cash - cost + income x (payouts before y's crossing tick, fixed when the mode was set) >= price(y)``. Each send
is a purchase event for the sleep rule (sleepers dearer than the cash left wake).

**Wave ticks** (§3.4): the round starts in the window, the ticks of the opponent's logged sends, and ``LEAK_LEAD``
ticks before the first leak of the node's own wait line (a clone stepped to its first lost life). They are decision
points when ``WAVE_POINTS`` (purchases; sleep off), ``POWER_BRANCH`` or ``ABILITY_BRANCH`` is on; the power and
ability items are offered there only.
"""

from __future__ import annotations

import math
from typing import Any, Sequence

from ladder_lib.items import KIND_ORDER, Item, spot_id


class Policy:
    def __init__(self, search: Any, gd: Any, p2: Any, opp_send_ticks: Sequence[int]) -> None:
        self.s = search
        self.gd = gd
        self.p = p2
        self.send_ticks = sorted(set(int(t) for t in opp_send_ticks))
        self.sets = {str(d.name): d for d in getattr(gd, "sends", ()) or ()}
        self.tgt_default = {str(a): str(b) for a, b in (p2.TARGET_DEFAULT or ())}
        self.refused_power: dict[str, int] = {}
        self.counts = {"sends": 0, "abilities": 0, "targeting_set": 0, "wave_points": 0, "leak_probes": 0}
        self._ranges: dict[str, float] = {}
        self.eco_unlocked_seen = False
        #: power -> the ActivatePower a logged line of this seat used (the bot's, else the pro's): its spot was
        #: accepted by the engine, so the branch uses it before atoms' track point (refused on the pinned engine)
        self.known_power: dict[str, Any] = {}
        #: round 7 item 3: [(from tick, to tick)] of his Power Lock on us (set by search2_round from his rows)
        self.power_lock_windows: list[tuple[int, int]] = []

    # ---- items (the branches) ----
    def items(self, n: Any, obs: Any) -> list[Item]:
        from bloonsim.match.actions import PlaceTower, SendBloons, UseAbility

        p = self.p
        out: list[Item] = []
        cash = float(obs.me.cash or 0.0)
        # eco modes
        offered = self._eco_sets(obs)
        if offered:
            self.eco_unlocked_seen = True
            awake_unaff = sorted((i for i in self.s._last_base if i.cost > cash + 1e-6 and i.key not in n.sleep
                                  and i.kind in ("place", "up")), key=lambda i: (i.cost, i.key))
            protects: list[Any] = [None] + awake_unaff[:int(p.ECO_PROTECT)]
            for so in offered:
                for y in protects:
                    key = f"eco:{so.bloonset}/{'none' if y is None else y.key}"
                    if n.eco is not None and n.eco[0] == str(so.bloonset) and n.eco[1] == (None if y is None else y.key):
                        continue
                    mode = (str(so.bloonset), None if y is None else y.key, 0.0 if y is None else float(y.cost))
                    out.append(Item(key, "eco", float(so.cost), (), False, (KIND_ORDER["eco"], key),
                                    ("", 0.0, 0.0), None, False, mode))
        if p.ECO_COUNTS:
            # round 8 (the coordinator's decision): sends are discrete as well as streams. Every unlocked send of the
            # menu is a purchase of n copies, n from 1 to the queue's free places (SEND_QUEUE_SIZE waiting + the head
            # spawning, less our waves queued against him now) and to the cash
            free = self.queue_free(n)
            for so in getattr(obs, "send_menu", None) or ():
                c = float(so.cost or 0.0)
                if not so.unlocked or c <= 0.0:
                    continue
                for k in range(1, free + 1):
                    if c * k > cash + 1e-6:
                        break
                    key = f"send:{so.bloonset}x{k}"
                    out.append(Item(key, "eco", c * k, tuple(SendBloons(str(so.bloonset)) for _ in range(k)), False,
                                    (KIND_ORDER["eco"], key), ("", 0.0, 0.0)))
                    self._cnt("send_count_items")
        if n.eco is not None:
            out.append(Item("eco:off", "eco", 0.0, (), False, (KIND_ORDER["eco"], "eco:off"), ("", 0.0, 0.0), None,
                            True, "off"))
        # targeting branches: the place items of TARGET_BRANCH types once per mode
        if p.TARGET_BRANCH:
            br = set(str(t) for t in p.TARGET_BRANCH)
            allb = "all" in br
            for it in list(self.s._last_base):
                if it.kind != "place" or not (allb or it.spot[0] in br) or it.spot[0] in self.s.isrc.eco:
                    continue
                for m in self._modes(it.spot[0]):
                    if m == self.tgt_default.get(it.spot[0], "First"):
                        continue
                    key = f"{it.key}/{m}"
                    out.append(Item(key, "place", it.cost, it.acts, it.defence, (KIND_ORDER["place"], key), it.spot,
                                    None, False, None, False, m))
        # item 7: targeting changes of standing towers at the field points (a bloon class appeared on our field):
        # the other modes of TARGET_SET for a tower with a bloon in its range whose next target differs from the
        # current mode's (round 4 item 2: a mode that picks the same bloon is no choice now)
        if p.TARGET_CHANGES and getattr(n, "at_field", False):
            from bloonsim.match.actions import SetTargeting

            bl = getattr(obs.my_board, "bloons", None) or ()
            self._cnt("tgt_field_calls")
            for tv in _towers(obs):
                t = str(tv.type_name)
                if t in self.s.isrc.eco or tv.targeting is None:
                    self._cnt("tgt_skip_eco_or_hidden")
                    continue
                pk = self.picks(tv, bl)
                if not pk:
                    self._cnt("tgt_skip_out_of_range")
                    continue
                cur = pk.get(str(tv.targeting))
                sp = self.s.isrc.spot_of(tv)
                for m in self._modes(t):
                    if m == str(tv.targeting):
                        continue
                    if cur is not None and pk.get(m) == cur:
                        self._cnt("tgt_skip_same_target")
                        continue
                    key = f"tgt:{t}@{spot_id(sp[1], sp[2])}/{m}"
                    out.append(Item(key, "power", 0.0, (SetTargeting(int(tv.id), m),), True,
                                    (KIND_ORDER["power"], key), sp, int(tv.id), True))
                    self.counts["targeting_items"] = self.counts.get("targeting_items", 0) + 1
        # round 6 decision 1: the economy and sabotage powers of the loadout are items at every decision point (cost
        # 0, never asleep: when to use one is the choice); the spot of a logged use of this seat (the bot's, else the
        # pro's) when the power needs one, else an instant use
        if getattr(p, "ECO_POWER_ITEMS", False) and self.power_usable(n):
            from bloonsim.match.actions import ActivatePower

            for pw in getattr(obs.me, "powers", None) or ():
                name = str(pw.power)
                if not name.startswith(("EconomyPower_", "SabotagePower_")):
                    continue
                if int(pw.uses_left) <= 0 or float(pw.ready_in) > 0.0:
                    continue
                a = self.known_power.get(name)
                if a is None:
                    pd = (getattr(self.gd, "powers", {}) or {}).get(name)
                    if pd is None or getattr(pd, "placement_mode", "") not in ("InstantUse", ""):
                        self._cnt("eco_power_no_spot")
                        continue
                    a = ActivatePower(name)
                key = f"power:{name.split('_', 1)[-1]}"
                out.append(Item(key, "power", 0.0, (a,), False, (KIND_ORDER["power"], key), ("", 0.0, 0.0),
                                None, True, None, True))
                self._cnt("eco_power_items")
        # wave-tick items
        if getattr(n, "at_wave", False):
            if p.POWER_BRANCH and self.power_usable(n):
                for pw in getattr(obs.me, "powers", None) or ():
                    a = (self.known_power.get(str(pw.power)) if p.POWER_KNOWN_SPOT else None) or \
                        self.s.isrc.src._power_action(str(pw.power))
                    if a is None or int(pw.uses_left) <= 0 or float(pw.ready_in) > 0.0:
                        continue
                    key = f"power:{str(pw.power).split('_', 1)[-1]}"
                    # a refusal (e.g. power_invalid_target: the track spot taken on that line) belongs to its line:
                    # counted in refused_power, the item is still offered on other lines
                    out.append(Item(key, "power", 0.0, (a,), True, (KIND_ORDER["power"], key), ("", 0.0, 0.0),
                                    None, True, None, True))
            if p.ABILITY_BRANCH:
                for tv in _towers(obs):
                    for slot, left in tv.ability_ready or ():
                        if float(left) <= 0.0:
                            sp = self.s.isrc.spot_of(tv)
                            key = f"ability:{tv.type_name}@{spot_id(sp[1], sp[2])}.{slot}"
                            out.append(Item(key, "power", 0.0, (UseAbility(int(tv.id), int(slot)),), True,
                                            (KIND_ORDER["power"], key), sp, int(tv.id), True))
        _ = PlaceTower
        return out

    def queue_free(self, n: Any) -> int:
        """Round 8: the sends the queue accepts now: SEND_QUEUE_SIZE less our waves queued against him
        (``queued_against``)."""
        try:
            from bloonsim.constants import SEND_QUEUE_SIZE
        except Exception:  # noqa: BLE001
            SEND_QUEUE_SIZE = 6
        try:
            q = int(n.r.queued_against(self.s.me))
        except Exception:  # noqa: BLE001
            q = 0
        try:  # the receiver's own queue and our waves in flight to it (the other form of the engine's test)
            q2 = int(n.r.queue_len(self.s.opp)) + int(n.r.inflight_sends(self.s.me))
        except Exception:  # noqa: BLE001
            q2 = 0
        # SEND_QUEUE_SIZE less the larger count: the "+ 1" for the spawning head over-offered (r8a: 1.79M
        # queue_full refusals on DUAATBU r3; r8pw with SEND_QUEUE_SIZE - queued_against: 0.94M)
        return max(0, int(SEND_QUEUE_SIZE) - max(q, q2))

    #: SabotagePower_PowerLock: "Opponent can't use any Battle Powers for 10 seconds" (PowerDefinitions)
    POWER_LOCK_S = 10.0

    def power_usable(self, n: Any) -> bool:
        """Round 7 item 3: a power is accepted by the engine (``match.powers``) only outside the global power lock
        (``rules.power_global_cooldown`` seconds after any power of ours: ``power_locked``) and outside his Power Lock
        (his logged ``SabotagePower_PowerLock`` uses, ``POWER_LOCK_S`` each); the per-power cooldown and uses are read
        from the observation by the caller."""
        tick = int(n.r.tick)
        gcd = int(math.ceil(float(getattr(getattr(self.gd, "rules", None), "power_global_cooldown", 0.0) or 0.0)
                            * 60.0))
        last = None
        for st in getattr(n, "line", None) or ():
            if any(str(k).startswith(("power:", "HOLE power")) for k in st[1]):
                last = int(st[0])
        if last is not None and tick < last + gcd:
            self._cnt("power_skip_global_lock")
            return False
        for a, b in self.power_lock_windows:
            if a <= tick < b:
                self._cnt("power_skip_his_power_lock")
                return False
        return True

    def picks(self, tv: Any, bl: Any) -> dict[str, int]:
        """The bloon each mode of TARGET_SET would shoot next among the bloons in ``tv``'s range (the engine's
        comparators, ``engine.targeting.find_target``: First = least distance to the end, ties more RBE; Last = the
        most, ties less RBE; Strong = most RBE, ties least distance to the end; Close = nearest). Empty when no bloon
        is in range. Camo / lead visibility is not tested (an approximation: a mode may look different on bloons the
        tower cannot shoot)."""
        rng = self._range(str(tv.type_name))
        r2 = rng * rng
        camo = self._sees_camo(tv)
        # round 5 item 7: a camo bloon is no candidate of a tower without camo detection (engine.weapons.weapon_camo,
        # at its tiers; a village's or an ability's grant is not read). Lead is no filter: the engine's targeting
        # takes a lead bloon as any (engine.targeting: is_lead is used by the damage only)
        c = [b for b in bl if (b.x - tv.x) ** 2 + (b.y - tv.y) ** 2 <= r2 and (camo or not bool(b.camo))]
        if not c:
            return {}
        rbe = self._rbe

        def d2e(b: Any) -> float:
            return float(b.route_length) - float(b.distance)

        out = {"First": min(c, key=lambda b: (d2e(b), -rbe(b))).id,
               "Last": min(c, key=lambda b: (-d2e(b), rbe(b))).id,
               "Strong": min(c, key=lambda b: (-rbe(b), d2e(b))).id,
               "Close": min(c, key=lambda b: (b.x - tv.x) ** 2 + (b.y - tv.y) ** 2).id}
        return {m: int(v) for m, v in out.items()}

    def _sees_camo(self, tv: Any) -> bool:
        key = (str(tv.type_name), int(tv.p1), int(tv.p2))
        cache = self.__dict__.setdefault("_camo_cache", {})
        if key in cache:
            return cache[key]
        ok = False
        try:
            t = key[0]
            seq = tuple([0] * key[1] + [1] * key[2])
            rt = self.gd.resolved(t, seq)
            ok = bool((getattr(rt, "tower_fields", {}) or {}).get("CanTargetCamo",
                                                                   (self.gd.towers[t].raw or {}).get("CanTargetCamo",
                                                                                                     False)))
            for w in getattr(rt, "weapons", ()) or ():
                if w is not None and bool((getattr(w, "params", {}) or {}).get("CanSelfTargetCamo", False)):
                    ok = True
        except Exception:  # noqa: BLE001 - unknown: counted as seeing (the old behaviour)
            ok = True
        cache[key] = ok
        return ok

    def _rbe(self, b: Any) -> int:
        d = self.gd.bloons.get(str(b.type_name)) if hasattr(self.gd.bloons, "get") else None
        return int(getattr(d, "rbe", 0) or 0)

    def choice_matters(self, tv: Any, bl: Any) -> bool:
        """Some mode of TARGET_SET picks another bloon than the tower's current mode."""
        pk = self.picks(tv, bl)
        if not pk:
            return False
        cur = pk.get(str(tv.targeting))
        return any(pk.get(m) != cur for m in self._modes(str(tv.type_name)) if m != str(tv.targeting))

    def _cnt(self, k: str) -> None:
        self.counts[k] = self.counts.get(k, 0) + 1

    def _modes(self, t: str) -> list[str]:
        try:
            from bloonsim.loadout.targeting import NO_TARGET_TYPES

            if t in NO_TARGET_TYPES:
                return []
        except Exception:  # noqa: BLE001
            pass
        return [str(m) for m in self.p.TARGET_SET]

    def _eco_sets(self, obs: Any) -> list[Any]:
        cands = []
        for so in getattr(obs, "send_menu", None) or ():
            if not so.unlocked or not float(so.income_change) > 0.0 or not float(so.cost) > 0.0:
                continue
            d = self.sets.get(str(so.bloonset))
            qt = float(d.quantity) * float(d.interval) if d is not None else 0.0
            per_cost = float(so.income_change) / float(so.cost)
            per_q = float(so.income_change) / qt if qt > 0 else float("inf")
            cands.append((per_cost, per_q, so))
        keep = [c for c in cands if not self.p.ECO_DOMINANCE or
                not any(o[0] >= c[0] and o[1] >= c[1] and (o[0] > c[0] or o[1] > c[1]) for o in cands)]
        keep.sort(key=lambda c: (-c[0], -c[1], str(c[2].bloonset)))
        return [c[2] for c in keep[:int(self.p.ECO_SETS)]]

    # ---- at every poll ----
    def on_poll(self, s: Any, n: Any) -> None:
        from bloonsim.match.actions import SendBloons, SetTargeting, UseAbility

        o = n.obs
        r = n.r
        tick = int(r.tick)
        # targeting at placement
        want = getattr(n, "tgt", None) or {}
        if want or self.tgt_default:
            for tv in _towers(o):
                sp = s.isrc.spot_of(tv)
                m = want.get((sp[0], spot_id(sp[1], sp[2]))) or self.tgt_default.get(str(tv.type_name))
                if m and tv.targeting is not None and str(tv.targeting) != m and \
                        (sp[0], spot_id(sp[1], sp[2])) not in n.tgt_done:
                    r.submit(s.me, SetTargeting(int(tv.id), m), at_tick=tick)
                    n.tgt_done = n.tgt_done | {(sp[0], spot_id(sp[1], sp[2]))}
                    self.counts["targeting_set"] += 1
        # abilities by rule
        if self.p.ABILITY_RULE == "in_range" and not self.p.ABILITY_BRANCH:
            bl = getattr(o.my_board, "bloons", None) or ()
            for tv in _towers(o):
                for slot, left in tv.ability_ready or ():
                    if float(left) > 0.0 or not bl:
                        continue
                    rng = self._range(str(tv.type_name))
                    if any((b.x - tv.x) ** 2 + (b.y - tv.y) ** 2 <= rng * rng for b in bl):
                        r.submit(s.me, UseAbility(int(tv.id), int(slot)), at_tick=tick)
                        self.counts["abilities"] += 1
        # eco stream
        if n.eco is not None:
            b, ykey, yprice = n.eco[0], n.eco[1], n.eco[2]
            ycross = n.eco[3] if len(n.eco) > 3 else None
            so = next((x for x in (o.send_menu or ()) if str(x.bloonset) == b), None)
            if so is None or not so.unlocked:
                return
            cost = float(so.cost)
            cash = float(o.me.cash or 0.0)
            inc = float(o.me.income or 0.0)
            q = int(r.queued_against(s.me))
            sent = 0
            while q + sent < int(self.p.SEND_QUEUE_LIMIT) and cash - cost >= -1e-6:
                if ykey is not None and ycross is not None:
                    left_pay = max(0, s.payouts_between(n, tick, int(ycross)))
                    if cash - cost + inc * left_pay < float(yprice) - 1e-6:
                        break
                r.submit(s.me, SendBloons(b), at_tick=tick)
                cash -= cost
                sent += 1
            if sent:
                self.counts["sends"] += sent
                n.spend += cost * sent
                woke = [k for k, v in n.sleep.items() if v > cash + 1e-6]
                for k in woke:
                    del n.sleep[k]
                if woke:
                    n.seen = frozenset(k for k in n.seen if k not in woke)
                    s.c["woken"] += len(woke)

    def _range(self, t: str) -> float:
        v = self._ranges.get(t)
        if v is None:
            from bloonsim.maps_ai import placement as PL

            try:
                v = float(PL._tower_range(self.gd, t))
            except Exception:  # noqa: BLE001
                v = 0.0
            self._ranges[t] = v
        return v

    # ---- wave ticks ----
    def wave_ticks(self, s: Any, n: Any) -> list[int]:
        """The wave ticks of a node from its tick on (module docstring); the leak probe only with a branch on."""
        p = self.p
        if not (p.WAVE_POINTS or p.POWER_BRANCH or p.ABILITY_BRANCH):
            return []
        t0 = int(n.r.tick)
        out = set(t for t in self.send_ticks if t >= t0)
        for rr, tt in s.T_main.items():
            if rr == s.j and int(tt) >= t0:
                out.add(int(tt) + 1)
        lt = self._first_leak(s, n)
        if lt is not None and lt - int(p.LEAK_LEAD) >= t0:
            out.add(lt - int(p.LEAK_LEAD))
        return sorted(out)

    def _first_leak(self, s: Any, n: Any) -> int | None:
        from bloonsim.fast.rollout import StopWhen

        self.counts["leak_probes"] += 1
        c = n.r.clone()
        lives = int(c.lives(s.me))
        lb: list[int | None] = [None, None]
        lb[s.me] = lives
        stop = StopWhen(lives_below=(lb[0], lb[1]), round_reached=s.j + 1)
        s0 = s.c["step_ticks"]
        s.c["step_ticks"] += int(c.step(40000, stop=stop))
        s._move_ticks(s0, "check_ticks")
        if c.stopped and str(c.stopped).startswith("lives"):
            return int(c.tick)
        return None


def _towers(obs: Any) -> list[Any]:
    return [t for t in (getattr(obs.my_board, "towers", None) or ()) if str(getattr(t, "kind", "tower")) == "tower"]


__all__ = ["Policy"]
