"""The continuation policy ``pi`` of a line fork (``docs/league/DECISION_DESIGN_2026-11-13.md`` §1.4, M1; grown from
B1's ``OpeningLinePolicy``): our side's policy inside a fork of the natural rounds (the ``plan_free`` path of
``VulnForker.run_plan``).

1. **The line's own steps**, in order, each issued at the first decision tick the cash covers it (the cash is held for
   them: nothing else is bought before the last step landed). A step refused for the cash or a cooldown is retried;
   any other refusal ends the steps (the line is what it could buy). An upgrade step names its tower by (type, k-th
   of the type on the board by id), so a step can tier a tower an earlier step of the same line placed (read from the
   board's ids at the next decision, ``wants_towers``).
2. **Economy**: then, at each decision, the best next eco step by its closed-form gain (a farm tier of a farm on the
   fork's board, or a new farm at the next of the farm spots bound on the root): farm income added per round x
   ``rounds`` (the value's income tail) - its price x (1 - the sell modifier); only a gain above 0; it waits for the
   best one's cash. A defence purchase has a negative gain on that measure (its lives are what the fork prices), so
   the continuation never buys one.

3. **The reaction** (M3, ``react``): the self policy (a fork copy of the lab's ``ReactionPolicy``: the monotone
   catalogue of the root board, powers, abilities, eco-tower sales while a rush is on the field, its trigger the
   line's ``pi_react_rbe``) decides first at every decision and reads the fork's own cash; while it issues actions
   the line waits (its results are still read).
4. **His stream** (M3, ``his_stream``): his sends of the last window replayed in the fork (``run_vuln``).

``stop_round``: the fork ends when this round starts (the horizon of the line, ``StopWhen(round_reached=...)``; read
by ``VulnForker.run_vuln`` / ``run_plan``); None: the fork's tick horizon only. Plain data: pickled to the fork
workers.
"""

from __future__ import annotations

import copy
from typing import Any, Sequence

#: the reject reasons after which the fork's policy tries the same step again (the cash, a cooldown)
RETRY = frozenset({"insufficient_cash", "power_not_ready", "power_locked", "ability_not_ready"})
#: an issued step whose result has not come back after this many ticks is issued again
PENDING_MAX_TICKS = 120


def step_tuple(kind: str, tower: str = "", nth: int = 0, path: int = 0, tier: int = 0,
               xy: tuple[float, float] | None = None, price: float = 0.0, power: str = "") -> tuple:
    """One line step as plain data: (kind "place" / "upgrade" / "power", tower type, k-th of the type, path, the
    tier it reaches, the (x, y) of a placement or a power, its price, the power's name)."""
    return (str(kind), str(tower), int(nth), int(path), int(tier),
            None if xy is None else (float(xy[0]), float(xy[1])), float(price), str(power))


def act_step(action: Any, price: float = 0.0) -> tuple:
    """M4: one step that is an action as it stands (an ANSWER row's: a sale, a targeting / flight-path command, an
    ability, a power, a placement or a tier; ``lab.answers.NEW_TOWER`` = the tower this line placed), its price."""
    return ("act", action, float(price))


class LinePolicy:
    """``pi`` of one line (module docstring). ``steps``: the line's steps (:func:`step_tuple`; () = the wait line);
    ``board``: type -> [[tower id, tier on path 0, tier on path 1], ...] of the root (by id); ``known``: the root's
    tower ids; ``cont``: the economy continuation's tables (``options.eco_tables`` and the farm spots), None = none."""

    plan_free = True
    #: round 6 item 2: the fork collects bananas every this many ticks (``VulnForker.run_vuln``), as the live player
    #: does; 0: never (the lab sets it from ``RuleCoreV2.line_collect_ticks``)
    collect_ticks = 0
    #: round 8 item 1: the continuation buys no eco while a send of his is on its way or on our field
    #: (``RuleCoreV2.line_cont_hold_rush``; ``rush_on`` set by ``run_vuln`` at each decision)
    cont_hold_rush = False
    rush_on = False
    #: 2026-11-14: the actions the reaction (``react``) issued in this fork (the line row's ``react_acts``)
    react_acts = 0

    def __init__(self, steps: Sequence[tuple] = (), board: dict | None = None, known: Sequence[int] = (),
                 cont: dict | None = None, stop_round: int | None = None, react: Any = None,
                 his_stream: Sequence[tuple[int, str]] | None = None, his_stream_retry: int = 10,
                 his_stream_cash: float = 0.0) -> None:
        #: M3 (design §1.4 item 2): the self policy (``opponent.instant.ReactionPolicy``, a fork copy) answering his
        #: rush / our leaks inside the fork, ahead of the line's own steps; None: no reaction (M1 / M2)
        self.react = react
        #: M9 (design §11): his side's policy in this line's forks (``decision_core.his_policy.HisSidePolicy``,
        #: driven by ``VulnForker.run_vuln`` on his field); None: his board is static
        self.his_policy: Any = None
        #: M3 (design §1.3 item 1): his stream every fork of this line plays (absolute purchase tick, bloonset;
        #: ``lab.defence.his_stream_rows``), read by ``VulnForker.run_vuln`` in place of the forker's own; a full
        #: queue retried ``his_stream_retry`` ticks later; ``his_stream_cash`` (his plain price of it) is added to his
        #: cash at the fork's clone (``run_plan``). None: the forker's stream (none on the lab's root forker)
        self.his_stream = None if his_stream is None else tuple((int(t), str(b)) for t, b in his_stream)
        self.his_stream_retry = max(1, int(his_stream_retry))
        self.his_stream_cash = float(his_stream_cash)
        self.steps = [tuple(s) for s in steps]
        self.step_i = 0
        self.board = {k: [list(x) for x in v] for k, v in (board or {}).items()}
        self.known = set(int(t) for t in known)
        self.cont = None if cont is None else dict(cont)
        self.stop_round = None if stop_round is None else int(stop_round)
        self.spot_i = 0
        self.pending: tuple[Any, Any] | None = None  # (what, action)
        self.pending_at = 0
        self.awaiting: str | None = None
        self.awaiting_step = False
        #: M4: the id of the tower this line's own placement got (an answer's ``NEW_TOWER`` tiers bind to it)
        self.new_tid: int | None = None
        self.issued: list[tuple[int, str]] = []
        #: follow-up item 5 (design §1.4 item 2): the reaction is re-armed on the fork's own board at the tick it may
        #: fire (his bloons start on our field or our lives fall) when the line changed the board since its last arming
        #: (``see_state``): ``{"me", "candidates", "kinds"}`` (the root's new-tower buys, the catalogue's kinds); None:
        #: the root's arming is kept
        self.rearm: dict | None = None
        self.rearm_sig: int = 0
        self.rearms: int = 0
        self._last_lives: int | None = None

    # ---- the ReactionPolicy surface run_vuln reads ----
    @property
    def steps_done(self) -> bool:
        return self.step_i >= len(self.steps)

    @property
    def wants_towers(self) -> bool:
        return self.awaiting is not None

    @property
    def idle(self) -> bool:
        mine = self.steps_done and self.cont is None and self.pending is None and self.awaiting is None
        return mine and (self.react is None or bool(getattr(self.react, "idle", True)))

    @property
    def wants_state(self) -> bool:
        """Item 5: ``VulnForker.run_vuln`` passes the fork's state (as a thunk) to :meth:`see_state` before a decision
        while the reaction has not fired and may need its arming on the fork's board."""
        r = self.react
        return (self.rearm is not None and r is not None and getattr(r, "triggered_at", 0) is None
                and len(self.issued) != self.rearm_sig)

    def see_state(self, state_fn: Any, view: Any) -> None:
        """Item 5: at a decision where the reaction may fire (sent bloons started on our field, or our lives fell)
        and the line issued purchases since the last arming, the reaction's catalogue is rebuilt on the fork's board
        (``opponent.instant.reaction_catalogue`` of the root's kinds, the root's new-tower buys) and armed from this
        tick with the root's trigger; the line's own new towers are then the reaction's to upgrade."""
        r = self.react
        lives = int(getattr(view, "lives", 0) or 0)
        fell = self._last_lives is not None and lives < self._last_lives
        self._last_lives = lives
        if r is None or self.rearm is None or not (list(getattr(view, "started", ()) or ()) or fell):
            return
        try:
            from bloonsim.opponent.instant import reaction_catalogue

            st = state_fn()
            me = int(self.rearm["me"])
            kinds = frozenset(self.rearm.get("kinds") or ())
            cat = reaction_catalogue(st, r.gd, me, r.cfg, candidates=tuple(self.rearm.get("candidates") or ()))
            joint = tuple(x for x in cat if not kinds or x.kind in kinds)
            if joint:
                nxt = getattr(r, "_next_arm", None)  # the fork copy's pending arming: its trigger, then it is ours
                gate = nxt[2] if nxt is not None and nxt[2] is not None else r.trigger
                r.arm(joint, from_tick=int(getattr(view, "tick", 0) or 0), gate_rbe=gate)
                r._next_arm = None
                self.rearms += 1
        except Exception:  # noqa: BLE001 - the root's arming stands (a stand-in state)
            pass
        self.rearm_sig = len(self.issued)

    def fork_copy(self, *_a: Any, **_k: Any) -> "LinePolicy":
        react, self.react = self.react, None
        hp, self.his_policy = getattr(self, "his_policy", None), None
        try:
            out = copy.deepcopy(self)
        finally:
            self.react = react
            self.his_policy = hp
        out.react = None if react is None else react.fork_copy()  # its own copy (it holds the game data)
        out.his_policy = None if hp is None else hp.fork_copy()  # M9: his side's policy, its own copy
        return out

    # ---- the steps ----
    def _step_now(self) -> tuple[Any, float] | None:
        """The current step's action and price; None when it cannot be bound (its tower is not on the board)."""
        from bloonsim.match.actions import ActivatePower, PlaceTower, UpgradeTower

        st = self.steps[self.step_i]
        if st[0] == "act":  # M4: an answer's action; its new tower is the one this line placed
            from dataclasses import replace

            from bloonsim.lab.answers import NEW_TOWER

            a = st[1]
            if getattr(a, "tower_id", None) == NEW_TOWER:
                if getattr(self, "new_tid", None) is None:
                    return None
                a = replace(a, tower_id=int(self.new_tid))
            return a, float(st[2])
        kind, typ, nth, path, _tier, xy, price, power = st
        if kind == "place":
            return PlaceTower(typ, float(xy[0]), float(xy[1])), float(price)
        if kind == "power":
            if xy is None:
                return ActivatePower(power), float(price)
            return ActivatePower(power, x=float(xy[0]), y=float(xy[1])), float(price)
        have = self.board.get(typ) or []
        if len(have) < nth:
            return None
        return UpgradeTower(int(have[nth - 1][0]), int(path)), float(price)

    def _best_eco(self) -> tuple[str, Any, float, float] | None:
        """(what, action, price, gain) of the best continuation step, None when none has a gain above 0. Round 3
        item 4 (the profile: 1.34 M calls, 5.9 s of a 170 s game, the same answer at every fork decision): kept until
        the line's board, its next farm spot or its continuation changes (``_board_v``)."""
        key = (getattr(self, "_board_v", 0), self.spot_i, id(self.cont))
        memo = getattr(self, "_eco_memo", None)
        if memo is not None and memo[0] == key:
            return memo[1]
        out = self._best_eco_now()
        self._eco_memo = (key, out)
        return out

    def _best_eco_now(self) -> tuple[str, Any, float, float] | None:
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
        if self.react is not None:
            # M3: the reaction first (it reads every result; the line's own results are matched below); while it
            # acts, the line waits a decision
            try:
                out = list(self.react.decide(view) or ())
            except Exception:  # noqa: BLE001 - a reaction that fails ends the reaction, not the fork
                self.react, out = None, []
            if out:
                self.react_acts = int(getattr(self, "react_acts", 0)) + len(out)  # the row's ``react_acts``
                self._line_decide(view, issue=False)  # the line's results are still read
                return out
        return self._line_decide(view)

    def _line_decide(self, view: Any, issue: bool = True) -> list[Any]:
        now = int(getattr(view, "tick", 0) or 0)
        for res in getattr(view, "results", ()) or ():
            act, ok, why = res[0], bool(res[1]), (res[2] if len(res) > 2 else None)
            if self.pending is None or not (act is self.pending[1] or act == self.pending[1]):
                continue
            what = self.pending[0]
            self.pending = None
            why = str(getattr(why, "value", why))
            if ok:
                self._board_v = getattr(self, "_board_v", 0) + 1  # the best eco step is read again (``_best_eco``)
                if type(act).__name__ == "PlaceTower":
                    self.awaiting = str(act.tower)
                    self.awaiting_step = what == "step"
                elif type(act).__name__ == "SellTower":  # M4: a sold tower leaves the board
                    for rows in self.board.values():
                        rows[:] = [r for r in rows if int(r[0]) != int(act.tower_id)]
                elif type(act).__name__ == "UpgradeTower":
                    for row in self.board.get(self._type_of(int(act.tower_id))) or ():
                        if int(row[0]) == int(act.tower_id):
                            row[1 + int(act.path)] += 1
                if what == "step":
                    self.step_i += 1
            elif why in RETRY:
                if what == "farm":
                    self.spot_i = max(0, self.spot_i - 1)  # the same spot again
            else:
                if what == "step":
                    self.step_i = len(self.steps)  # a step refused for good: the line ends there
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
                self._board_v = getattr(self, "_board_v", 0) + 1
                if getattr(self, "awaiting_step", False):
                    self.new_tid = int(new[0])  # M4: the tower of the line's own placement (NEW_TOWER)
            self.awaiting = None
        if self.pending is not None or not issue:
            return []
        cash = getattr(view, "cash", None)
        if not self.steps_done:
            sa = self._step_now()
            if sa is None:
                self.step_i = len(self.steps)  # its tower never stood: the line ends
            else:
                act, price = sa
                if cash is not None and float(cash) + 1e-6 < price:
                    return []  # the cash is held for the step
                self.pending, self.pending_at = ("step", act), now
                self.issued.append((now, f"step{self.step_i}"))
                return [act]
        if self.cont_hold_rush and self.rush_on:
            # round 8 item 1: no eco purchase while a send of his is queued / in flight toward us or alive on our
            # field (``run_vuln`` sets ``rush_on``): the live bot sees it coming and would not buy a farm its reaction
            # then sells back at the sell rule's loss (t16602: the fork bought two farms and three tiers, then its
            # reaction sold them for defence: wait read 7,400 below the root 18 ticks earlier)
            self.cont_held = int(getattr(self, "cont_held", 0)) + 1
            return []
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


#: B1's name (the pre-M1 opening rows, ``lines_decide`` False): a line of one step
OpeningLinePolicy = LinePolicy

__all__ = ["LinePolicy", "OpeningLinePolicy", "PENDING_MAX_TICKS", "RETRY", "act_step", "step_tuple"]
