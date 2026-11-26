"""A scripted arena opponent (``tools/league_lib/arena.py``): timed purchases and sends, executed blindly.

The spec (plain JSON; names are the game data's: ``gd.towers``, ``gd.sends``, ``gd.powers``)::

    {"kind": "script", "name": str, "loadout": [three tower names], "lottery": [tower names] (optional),
     "powers": [names] (default the bot's),
     "build": [item, ...], "sends": [item, ...], "eco": {...} or null, "max_round": R (the arena's round cap)}

``build``: played one item at a time in list order, each from the start of its ``round`` (default 0: at once) at
the first call the cash covers it (an item refused is issued again; one with no legal spot anywhere, or an upgrade
of a tower not standing, is skipped and counted in ``stats()["skipped"]``):

* ``{"round": R, "place": T}``: tower T at its first free book spot, else its best free coverage spot within its
  range on our side (``maps_ai.placement.placement_candidates``; one under the HUD, ``placement.under_hud``, is moved
  to the nearest legal spot outside it, ``nearest_legal``), else the legal spot outside the HUD nearest its best
  measured spot (``measured_spots``), else nearest the field's centre; an eco tower (a farm) at the legal spot nearest the map
  plan's n-th spot of its type (``plan.load``; n: the towers of the type standing, the last spot once they are used;
  no such spot: nearest the field's centre); with ``"spot": [x, y]`` at the legal spot nearest it
  (``nearest_legal``). T may be a list: its
  first tower of the loadout with a legal spot; ``"lottery"``: the spec's ``lottery_tower`` (the fourth tower
  ``league_lib.arena`` draws from the spec's ``"lottery": [towers]``);
* ``{"round": R, "upgrade": i, "path": p}``: one tier on path p (0 or 1) of the i-th tower this script placed (0:
  the first).

An item with ``"n": k`` is k items in a row.

``sends``: each item fired once, from ``at`` ticks (default 0) into its round:

* ``{"round": R, "send": S, "n": k, "camo": false, "regrow": false}``: k sends of set S;
* ``{"round": R, "boost": true}``: Bloon Boost (``react.bloon_boost``; none held: nothing) once the sends items
  before it are out and the engine takes the power;
* ``{"round": R, "all_in": true, "share": f, "camo": c, "regrow": g}``: a budget of the share f (default 1) of the
  cash then, spent as a mixed schedule over every set the game sells now (``match.sends.quote``: unlocked, the
  modifiers allowed, the price inside the budget; Lead and the MOAB class included) with camo c and regrow g (left
  out: false; camo and regrow raise a set's price, not its RBE): at every call, while the queue has room, the densest set the budget left and
  the cash pay (most dollars per queue-second: cost / (quantity x interval), the seconds its wave holds the queue's
  head, as the plan search's test rush), slower ones only when it does not pay; when the budget left pays no set,
  Bloon Boost (when that power is in the loadout and ready) and the all-in ends.

``eco``: ``{"send": S or "auto", "above": X, "from": R0, "to": R1}``, or a list of them (the first whose rounds hold
the current one counts): in rounds R0 (default 1) to R1 (default 99), while no ``sends`` item, no all-in and no build
item due is waiting, one send of S (``auto``: ``plan.eco_set``) at every call the queue has room and the cash after it
stays above X (default 0). With the spec's ``"eco_reserve": Y`` a build item waiting for cash does not stop it: then
the cash after the send stays above Y too. ``stats()`` notes every all-in (its budget and the sends it made).

``"defend": true``: the hand-written bot's reaction with the script's own towers. At a round's start and while a
bloon he sent is on our track, in our send queue or on its way to it, at most once per ``THINK_TICKS``, before the
build item: ``react.defend`` on the state with our actions on their way, the loadout's towers (no manual-aim one),
no plan, the lives budget from the round's start lives (``react.round_lives``), no deadline; its answer (a purchase,
a power, farm sales below half lives) is issued, and ``stats()["answers"]`` counts them. The bananas on our side are
collected at every call (the defence forks of ``react.run`` collect them too).

Sends go out as the queue takes them (its room counted with our sends on their way) and while the cash, less the
cost of our actions on their way, pays them, in order (a send the cash does not pay holds the ones after it); a
refused send is not issued again. ``stats()``: the sends items' sends scheduled and sent, and the latest delay in
ticks from a send's scheduled tick (its round's start plus ``at``) to its issue.
"""

from __future__ import annotations

from typing import Any, Mapping


class ScriptPlayer:
    """The ``Player`` protocol (``bind_match``, ``reset``, ``act``) for a script spec (module docstring)."""

    name = "script"

    def __init__(self, gd: Any, spec: Mapping[str, Any]) -> None:
        self.gd, self.spec = gd, dict(spec)
        self.spec["build"] = [it for it in spec.get("build") or () for _ in range(int(it.get("n", 1)))]
        self.view: Any = None
        self.index = 0
        self.reset(None)

    def bind_match(self, view: Any, index: int) -> None:
        self.view, self.index = view, int(index)

    def reset(self, info: Any) -> None:
        self.i = 0  # the next build item
        self.wait: Any = None  # the build item's action on its way
        self.fired: set[int] = set()  # the sends items done
        self.stream: list[tuple[Any, int]] = []  # (send, its scheduled tick) of the sends items not out yet
        self.rush: dict[str, Any] | None = None  # the all-in under way
        self.flight: list[Any] = []  # our actions with no result yet
        self.placed: list[int] = []  # the ids of our placed towers, in build order
        self.notes: list[str] = []
        self.skipped = 0  # build items skipped (no legal spot, no such tower)
        self.scheduled = self.sent = self.late = 0  # the sends items' sends: scheduled, out, the latest delay (ticks)
        self.line: dict[str, Any] = {}  # react.round_lives' record of the round's start lives
        self.thought, self.think_round, self.answers, self.hush = -(10 ** 9), -1, 0, -1

    def stats(self) -> dict[str, Any]:
        return {"build_done": self.i, "build_planned": len(self.spec.get("build") or ()), "skipped": self.skipped,
                "placed": list(self.placed), "sends_fired": sorted(self.fired), "sends_scheduled": self.scheduled,
                "sends_sent": self.sent, "latest_delay_ticks": self.late, "stream_left": len(self.stream),
                "rush_left": None if self.rush is None else round(self.rush["left"]),
                "rush_sent": None if self.rush is None else dict(self.rush["sent"]), "answers": self.answers,
                "notes": self.notes[-20:]}

    def _defend(self, st: Any, me: int) -> list[Any]:
        """The ``"defend"`` think of this call (module docstring): the answer's actions, or none."""
        from bloonsim.decision_core import plan as P
        from bloonsim.decision_core import react as R
        from bloonsim.loadout.loadouts import MANUAL_AIM_TOWERS

        tick, rnd, sd = int(st.tick), P.clock(st)[0], st.sides[me]
        n = int(sd.bloons.n)
        his = bool(n and (sd.bloons.sent[:n] & sd.bloons.alive[:n]).any()) or bool(sd.spawner.send_queue) or any(
            m.kind == "sent_wave" and m.sender == 1 - me for m in st.network)
        if tick - self.thought < P.DEFAULT.THINK_TICKS or not (his or rnd != self.think_round):
            return []
        self.thought, self.think_round = tick, rnd
        towers = tuple(t for t in st.players[me].loadout.towers if t not in MANUAL_AIM_TOWERS)
        pend = [(a, tick + R.delay(a)) for a in self.flight]
        a = R.defend(st, me, self.gd, towers, P.Plan(), set(), [], pending=pend, hush=self.hush,
                     opening=R.round_lives(self.line, st))
        if a is None:
            return []
        self.answers += 1
        self.hush = rnd if a.sells else self.hush
        self.notes.append(f"r{rnd} defend: {a.label}")
        return list(a.actions)

    def _build(self, st: Any, me: int, it: Mapping[str, Any]) -> Any:
        from bloonsim.match.actions import UpgradeTower

        if "place" in it:  # a list: its first tower with a legal spot; "lottery": the rolled fourth tower
            ts = it["place"] if isinstance(it["place"], list) else [it["place"]]
            ts = [self.spec.get("lottery_tower") if t == "lottery" else t for t in ts]
            return next((a for t in ts if t in st.players[me].loadout.towers
                         for a in [place_action(st, self.gd, me, str(t), it.get("spot"))] if a is not None), None)
        k = int(it["upgrade"])
        if k >= len(self.placed) or self.placed[k] not in st.sides[me].towers:
            return None
        return UpgradeTower(self.placed[k], int(it.get("path", 0)))

    def act(self, obs: Any) -> list[Any]:
        from bloonsim.decision_core import plan as P
        from bloonsim.decision_core import react as R
        from bloonsim.lab.answers import power_refused_now
        from bloonsim.match.actions import ActivatePower, SendBloons

        st, me, gd = self.view.state, self.index, self.gd
        for r in getattr(obs, "action_results", None) or ():
            j = next((k for k, a in enumerate(self.flight) if a == r.action), None)
            if j is None:
                continue
            a = self.flight.pop(j)
            if self.wait is not None and a == self.wait:
                self.wait = None
                if r.accepted:
                    self.i += 1
                    if type(a).__name__ == "PlaceTower":
                        self.placed.append(int((r.info or {}).get("tower_id", -1)))
        rnd, out = P.clock(st)[0], []
        cost = lambda a: P.cost([a], st, me, gd)  # noqa: E731
        cash = float(st.players[me].cash) - sum(cost(a) for a in self.flight if cost(a) < float("inf"))
        room = P._room(st, me) - sum(type(a).__name__ == "SendBloons" for a in self.flight)
        clicks = []
        if self.spec.get("defend"):
            from bloonsim.match.actions import CollectAt

            clicks = [CollectAt(x, y) for x, y in R.bananas(st, me)]
            out = self._defend(st, me)
            cash -= sum(c for a in out for c in [cost(a)] if c < float("inf"))
        build = self.spec.get("build") or ()
        while self.wait is None and self.i < len(build) and rnd >= int(build[self.i].get("round", 0)):
            a = self._build(st, me, build[self.i])
            if a is None:
                self.notes.append(f"r{rnd} build item {self.i} {dict(build[self.i])}: no legal spot / no tower; skipped")
                self.i += 1
                self.skipped += 1
                continue
            if cost(a) <= cash:
                out.append(a)
                self.wait, cash = a, cash - cost(a)
            break
        for k, it in enumerate(self.spec.get("sends") or ()):
            if k in self.fired or (rnd, P.clock(st)[1]) < (int(it.get("round", 0)), int(it.get("at", 0))):
                continue
            if it.get("boost") and any(j not in self.fired for j in range(k)):  # after the items before it
                continue
            self.fired.add(k)
            if it.get("all_in"):
                budget = max(0.0, cash) * float(it.get("share", 1.0))
                self.rush = all_in(st, gd, me, budget, bool(it.get("camo")), bool(it.get("regrow")))
                b = R.bloon_boost(st, gd, me)
                self.rush["boost"] = ActivatePower(b) if b and power_refused_now(st, gd, me, b) is None else None
                if not self.rush["order"]:
                    self.notes.append(f"r{rnd} all-in: no rush row for ${budget:.0f}")
            elif it.get("boost"):  # Bloon Boost after the sends before it are out (none held: skipped)
                b = R.bloon_boost(st, gd, me)
                if b:
                    self.stream.append((ActivatePower(b), int(st.tick)))
            else:
                a = SendBloons(str(it["send"]), camo=bool(it.get("camo")), regrow=bool(it.get("regrow")))
                dt = P.clock(st)[1]
                at = int(st.tick) - (dt - int(it.get("at", 0)) if rnd == int(it.get("round", 0)) else 0)
                self.stream += [(a, at)] * int(it.get("n", 1))
                self.scheduled += int(it.get("n", 1))
        while self.stream:
            a, at = self.stream[0]
            if type(a).__name__ == "ActivatePower":  # issued when the engine takes it now
                if power_refused_now(st, gd, me, a.power) is not None:
                    break
                out.append(self.stream.pop(0)[0])
                self.notes.append(f"r{rnd} {a.power}")
                continue
            c = cost(a)
            if c > cash or room <= 0:
                break
            self.stream.pop(0)
            out.append(a)
            cash, room = cash - c, room - 1
            self.sent, self.late = self.sent + 1, max(self.late, int(st.tick) - at)
        rush = self.rush
        if rush is not None:
            acts, cash, room = rush_sends(rush, cost, cash, room)
            out += acts
        if rush is not None and all(cost(a) > rush["left"] for a in rush["order"]):  # the budget pays no set: done
            if rush["boost"] is not None:
                out.append(rush["boost"])
            self.notes.append(f"r{rush['round']} all-in ${rush['budget']:.0f}: "
                              + (", ".join(f"{n}x {k}" for k, n in rush["sent"].items()) or "no send")
                              + f", ${rush['budget'] - rush['left']:.0f} sent by r{rnd}"
                              + (", Bloon Boost" if rush["boost"] is not None else ""))
            self.rush = None
        ecos = self.spec.get("eco") or []
        eco = next((e for e in (ecos if isinstance(ecos, list) else [ecos])
                    if int(e.get("from", 1)) <= rnd <= int(e.get("to", 99))), None)
        due = self.i < len(build) and rnd >= int(build[self.i].get("round", 0))  # a build item waiting for cash
        keep = self.spec.get("eco_reserve")  # set: a waiting build item does not stop the eco, the cash keeps this
        if eco and not self.stream and self.rush is None and (keep is not None or not due) and room > 0:
            name = P.eco_set(st, me, gd) if eco.get("send", "auto") == "auto" else str(eco["send"])
            bar = max(float(eco.get("above", 0)), float(keep) if due else 0.0)
            if name is not None and cash - cost(SendBloons(name)) > bar:
                out.append(SendBloons(name))
        self.flight += out
        return clicks + out


def place_action(st: Any, gd: Any, me: int, t: str, spot: Any = None) -> Any:
    """A ``build`` item's ``place`` of tower ``t`` (module docstring) as a ``PlaceTower``; None: no legal spot."""
    from bloonsim import constants as C
    from bloonsim.decision_core import plan as P
    from bloonsim.economy.sells import ECO_TOWERS
    from bloonsim.maps_ai.placement import measured_spots, nearest_legal, placement_candidates, under_hud
    from bloonsim.match.actions import PlaceTower

    sd = st.sides[me]
    if spot is None and t in ECO_TOWERS:  # the map plan's spots of the type, the next not yet used
        spots = [s.spot for s in P.load(str(sd.map_name), str(sd.map_side)).all if s.kind == "buy" and s.tower == t]
        n = sum(x.type_name == t for x in sd.towers.values())
        spot = spots[min(n, len(spots) - 1)] if spots else None
    if spot is None:
        pc = placement_candidates(st, gd, me, (t,))
        if pc and not under_hud(sd.map_side, float(pc[0][1].x), float(pc[0][1].y)):  # legal and free already
            return pc[0][1]
        if pc:
            spot = (pc[0][1].x, pc[0][1].y)
        else:  # no book / coverage spot: the type's best measured spot, else the field's centre
            try:
                ms = measured_spots(gd, str(sd.map_name), str(sd.map_side), t)
            except ValueError:  # a map side with no measured spots
                ms = []
            spot = ms[0] if ms else (C.SIDE_WIDTH / 2.0, C.SIDE_HEIGHT / 2.0)
    q = nearest_legal(sd, gd, t, float(spot[0]), float(spot[1]))  # every spot: legal and not under the HUD
    return None if q is None else PlaceTower(t, *q)


def all_in(st: Any, gd: Any, me: int, budget: float, camo: bool, regrow: bool) -> dict[str, Any]:
    """An all-in of ``budget`` (module docstring): ``{"round", "budget", "left", "order", "sent"}``, ``order`` every
    set the game sells now with these modifiers and the budget pays, densest first (cost / (quantity x interval))."""
    from bloonsim.decision_core import plan as P
    from bloonsim.match.actions import SendBloons
    from bloonsim.match.sends import quote

    dens = []
    for s in gd.sends:
        q = quote(st, gd, me, s.name, camo, regrow)
        if q.unlocked and q.modifiers_allowed and 0 < float(q.cost) <= budget:
            dens.append((float(q.cost) / max(1e-9, int(s.quantity) * float(s.interval)),
                         SendBloons(s.name, camo=camo, regrow=regrow)))
    return {"round": P.clock(st)[0], "budget": budget, "left": budget,
            "order": [a for _d, a in sorted(dens, key=lambda v: -v[0])], "sent": {}}


def rush_sends(rush: dict[str, Any], cost: Any, cash: float, room: int) -> tuple[list[Any], float, int]:
    """The all-in's sends of one call: while the queue has room, the densest set the budget left and the cash pay;
    (the sends, the cash left, the room left). ``rush`` is updated (``left``, ``sent``)."""
    out = []
    while room > 0:
        a = next((a for a in rush["order"] if cost(a) <= min(rush["left"], cash)), None)
        if a is None:
            break
        c = cost(a)
        out.append(a)
        cash, room, rush["left"] = cash - c, room - 1, rush["left"] - c
        k = f"{a.bloonset}{' camo' * a.camo}{' regrow' * a.regrow}"
        rush["sent"][k] = rush["sent"].get(k, 0) + 1
    return out, cash, room


__all__ = ["ScriptPlayer", "all_in", "place_action", "rush_sends"]
