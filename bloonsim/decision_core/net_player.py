"""The network's live player (``docs/PLAN_2026-11-26_GENERATE.md`` stage 5): :class:`NetLivePlayer`.

A :class:`~bloonsim.decision_core.player.PlanPlayer` whose decision is the network's: every call collects bananas and
keeps the plan player's bookkeeping (``_begin``: the results of our actions, ``not_enacted``, the actions on their way
in ``_pending``, the plan's buy steps followed on the board); every :data:`~net_lib.env.DECIDE_TICKS` (at once on an
urgent call; ``URGENT_TICKS`` after the last on the plan bot's danger trigger, ``danger.in_danger``) a decision; a
decision whose orders hold the defence answer cancels the running transaction (``tx_cancel``, as the plan bot's):

1. our actions on their way (``_pending``: issued, no result yet or not yet seen on the board) are the
   observation's actions on their way (``net_lib.env.Env.note``);
2. the defence check (``checks``): ``react.defend`` under its deadline (``defend_s``); when it finds the position
   not holding and has an answer, the answer is issued first and counted as on its way; when the position holds and
   nothing of ours is on its way, the kill check (``PlanPlayer._kill_live``: the kill job's search and its
   ``react.kill_holds`` re-check on the job's thread); when the position does not hold and no answer holds, the kill
   check too; a kill it passes is played (its sales and sends, ``PlanPlayer._send``, at each decision until it is
   out or he is dead; the network picks nothing meanwhile), instead of the answer when none holds;
3. up to :data:`~net_lib.env.MAX_PICKS` picks of the network on ``Env.obs`` / ``Env.mask`` (the greedy move;
   weights None: a move drawn uniformly from the unmasked ones), each move's actions ``Env.act``'s, counted as on
   their way before the next pick, until "wait". A pick is dropped and the next one taken (the move masked for this
   decision) when it is an all-in and the kill check did not pass at this decision (``checks``), a farm sale, a
   placement on a
   plan buy step dropped (refused :data:`~.player.PLACE_TRIES` times) or with no legal spot clear of its refused spots,
   or an action refused twice in a row less than ``RETRY_TICKS`` ago (``PlanPlayer._wait``).

A placement goes to ``Env.spot`` (the plan's next spot of the type; past the plan's spots of a tower type,
``league.script.place_action``'s book / coverage spot), moved to ``maps_ai.placement.nearest_legal`` when
``maps_ai.placement.legal`` refuses it (the HUD rectangles included); when that spot is an open plan buy step's, the
placement is that step's (its refusals,
retries at the legal spot nearest clear of the refused spots and the drop after :data:`~.player.PLACE_TRIES` are the
plan player's, ``enact_results``). A match whose loadout lacks one of ``league.game.BOT_TOWERS`` is played by the
plan bot (:meth:`PlanPlayer._act`), noted once.
"""

from __future__ import annotations

import math
import random
import sys
import time
from pathlib import Path
from typing import Any, Sequence

import numpy as np

from bloonsim.decision_core import plan as P
from bloonsim.decision_core import react as R
from bloonsim.decision_core.player import PlanPlayer

_TOOLS = str(Path(__file__).resolve().parents[2] / "tools")
if _TOOLS not in sys.path:  # net_lib lives in tools/ (league.game.make_player's "net" kind reads it there too)
    sys.path.append(_TOOLS)

#: the landing tick of an action on its way in the observation: it stays on its way until its result says otherwise
ON_ITS_WAY = 1 << 40


class NetLivePlayer(PlanPlayer):
    """Module docstring. ``weights``: an ``.npz`` of ``net_lib.mlp.MLP`` (loaded once; refused when its signature is
    not ``Env.sig``), None: random moves. ``checks`` False: the network's picks only."""

    name = "net"

    def __init__(self, gd: Any = None, *, weights: str | None = None, checks: bool = True, **kw: Any) -> None:
        from net_lib.env import Env
        from net_lib.mlp import MLP

        if gd is None:
            from bloonsim.data.gamedata import load_game_data

            gd = load_game_data()
        self.env = Env(gd)
        self.weights, self.checks, self.uniform = weights, bool(checks), weights is None
        #: a guaranteed kill found while our side holds is started (False: it only lets the network's all-in through)
        self.kill_when_holding = True
        #: the network's "wait" with our side holding and nothing on its way plays the plan bot's farm step
        self.farm_idle_cash = False
        self.net = MLP.random(self.env.n_obs, len(self.env.moves), 1) if weights is None else \
            MLP.load(weights, self.env.sig)
        super().__init__(gd, **kw)

    def _reset_match(self) -> None:
        super()._reset_match()
        self.env.reset()
        self.rng = random.Random(self.seed)
        self.fallback: str | None = None  # why the plan bot plays this match ("" : the network does)
        self._next = 0
        self.decisions = self.picks = self.moved = self.farm_steps = 0  # moved: placements off Env.spot's illegal spot
        self.t_forward = 0.0
        self.think_s: list[float] = []
        self.chosen: dict[str, int] = {}
        self.vetoed: dict[str, int] = {}

    # ---- one call ----
    def _act(self, obs: Any, urgent: bool = False) -> Sequence[Any]:
        from bloonsim.league.game import BOT_TOWERS
        from net_lib.env import DECIDE_TICKS

        st = self._fork_state()
        if self.fallback is None and st is not None:
            towers = tuple(st.config.loadouts[int(getattr(obs, "player", self.index or 0))].towers)
            miss = [t for t in BOT_TOWERS if t not in towers]
            self.fallback = (f"the loadout {list(towers)} lacks {miss}: the plan bot plays this match" if miss else "")
            if miss:
                self._note(f"net: {self.fallback}")
                if self.echo is not None:
                    self.echo(f"net: {self.fallback}")
        if self.fallback:
            return super()._act(obs, urgent)
        self.transaction = self.tx_cancel = None
        out: list[Any] = self._bananas(obs)
        if st is None or bool(getattr(obs, "match_over", False)):
            return out
        from bloonsim.decision_core.danger import in_danger, obs_deep_rbe

        tick, me = int(obs.tick), int(getattr(obs, "player", self.index or 0))
        self._begin(obs, st, tick, me)
        # the plan bot's danger trigger (a leak, or sent bloons deep on our side): the next decision URGENT_TICKS
        # after the last
        lives = int(st.players[me].lives)
        leak, self._lives = self._lives is not None and lives < self._lives, lives
        danger = in_danger(obs_deep_rbe(obs, self.pr.REACT_PROGRESS), leak, self.pr.REACT_PROGRESS_RBE)
        if not urgent and tick < self._next and not (danger and tick >= self._last_think + self.pr.URGENT_TICKS):
            return out
        self._next = tick + DECIDE_TICKS
        self._of, self._answer = {}, []
        acts = self._decide(st, me, tick)
        self._issue(st, me, tick, acts)
        self._show(st, me, tick, acts)
        return out + acts

    def _decide(self, st: Any, me: int, tick: int) -> list[Any]:
        """One decision (module docstring): the defence answer first, then the network's picks."""
        t0 = time.perf_counter()
        self.decisions += 1
        self.n_thinks += 1
        self._last_think = tick
        env = self.env
        env.flight = []
        env.note(st, me, ON_ITS_WAY, [x[0] for x in self._pending])
        acts, kill = [], False
        if self._stream and R._his(st, me, self.his_extra_lives) <= 0:
            self._stream, self._sales = [], []  # he is dead: the kill has succeeded
        if self._stream:  # a kill under way (``_checks``): its next sends, nothing else
            acts = self._send(st, me)
        elif self.checks:
            acts, kill = self._checks(st, me, tick, t0)
            env.note(st, me, ON_ITS_WAY, acts)
        picks = [] if self._stream else self._picks(st, me, tick, kill)
        for _mv, a in picks:
            acts += a
        if self.farm_idle_cash and self.checks and not (picks or acts or self._stream or self._pending):
            acts = self._farm_step(st, me, tick)
        dt = time.perf_counter() - t0
        self.think_s.append(dt)
        self.slowest_think_s = max(self.slowest_think_s, dt)
        return acts

    def _checks(self, st: Any, me: int, tick: int, t0: float) -> tuple[list[Any], bool]:
        """(the defence answer's actions, whether the kill check passed at this decision)."""
        from bloonsim.loadout.loadouts import MANUAL_AIM_TOWERS

        towers = tuple(t for t in self.cfg.towers if t not in MANUAL_AIM_TOWERS)
        pend = [(x[0], x[1] + R.delay(x[0])) for x in self._pending]
        rows: list = []
        ans = R.defend(st, me, self.gd, towers, self.steps, self.dropped, rows, pending=pend, hush=self.hush,
                       memo=self._defend_memo, deadline=None if self.defend_s is None else t0 + self.defend_s,
                       opening=self.opening, hold=R.next_end(st, self.gd, self.pr) if self._past_plan(st, me) else None,
                       pr=self.pr)
        acts = [self._own(st, me, a) for a in ans.actions if all(a != x[0] for x in self._pending)] if ans else []
        self._answer = list(acts)
        self._short = not R.held(rows)
        self.reactions += bool(acts)
        self._kill_rows = []
        k = None
        # no answer holds (our side does not hold as it is and no answer's fork holds): no recourse but a kill
        stuck = not R.held(rows) and not any(r.get("kind") == "answer" and r.get("state") == "holds" for r in rows)
        if (len(rows) == 1 and not self._pending) or stuck:  # our side holds as it is, nothing of ours on its way
            k = self._kill(st, me, tick, self._kill_rows) if self.kill_job is None else self._kill_live(st, me, tick)
        self.kills += k is not None
        if k is not None and (stuck or self.kill_when_holding):  # its own sales and sends are played
            self._sales, self._stream = list(k[0]), list(k[1])
            self._note(f"t{tick}: kill started ({'no answer holds' if stuck else 'guaranteed'}): {len(k[1])} actions, "
                       f"{len(k[0])} sales, our lives {int(st.players[me].lives)}, his "
                       f"{R._his(st, me, self.his_extra_lives)}")
            acts = self._answer = self._send(st, me)
        self.weighing = rows + self._kill_rows
        return acts, k is not None

    def _picks(self, st: Any, me: int, tick: int, kill: bool) -> list[tuple[str, list[Any]]]:
        """The network's picks of this decision: (move name, its actions) each (module docstring)."""
        from net_lib.env import MAX_PICKS

        env, out, veto = self.env, [], []
        while len(out) < MAX_PICKS:
            x, m = env.obs(st, me), env.mask(st, me)
            m[veto] = False
            t0 = time.perf_counter()
            p, _v = self.net.forward(x, m)
            ok = np.flatnonzero(m)
            j = int(ok[self.rng.randrange(len(ok))]) if self.uniform else int(p.argmax())
            self.t_forward += time.perf_counter() - t0
            mv, name = env.moves[j], env.name(j)
            if not j:
                break
            why = None
            if mv[0] == "all_in" and self.checks and not kill:
                why = "no kill"
            if mv[0] == "sell_farm":  # the network's own farm sale is never played (the kill's and answers' are)
                why = "own farm sale"
            place = self._placement(st, me, tick, mv[1]) if mv[0] == "place" else None
            if mv[0] == "place" and place is None:
                why = "placement"
            if why is None:
                acts = env.act(st, me, j)
                if place is not None:
                    acts = [place if type(a).__name__ == "PlaceTower" else a for a in acts]
                if mv[0] not in ("place", "all_in") and any(self._wait(a, tick) for a in acts[-1:]):
                    acts, why = acts[:-1], "refused lately"
                env.note(st, me, ON_ITS_WAY, acts)
            if why is not None:
                veto.append(j)
                self.vetoed[f"{name}: {why}"] = self.vetoed.get(f"{name}: {why}", 0) + 1
                if why == "refused lately" and acts:  # the all-in's sends Env.act put first still go
                    out.append(("all_in sends", acts))
                continue
            self.picks += 1
            self.chosen[name] = self.chosen.get(name, 0) + 1
            out.append((name, acts))
        return out

    def _farm_step(self, st: Any, me: int, tick: int) -> list[Any]:
        """``farm_idle_cash``: the plan bot's farm step (``PlanPlayer._more``, its ``react.licensed`` test) in place
        of the network's "wait"; a plan with no farm buy step: over the network's farm moves the mask allows."""
        from bloonsim.economy.sells import ECO_TOWERS

        env = self.env

        def more() -> list[tuple]:
            m, out = env.mask(st, me), []
            for j, mv in enumerate(env.moves):
                if m[j] and mv[0] in ("place", "up") and mv[1] in ECO_TOWERS:
                    a = self._placement(st, me, tick, mv[1]) if mv[0] == "place" else \
                        next(iter(env.act(st, me, j)[-1:]), None)
                    out += [] if a is None else [(a,)]
            return out

        acts = self._more(st, me, tick, True, more)
        if acts:
            self.farm_steps += 1
            self._note(f"t{tick}: farm step (idle cash): {acts}, cash {float(st.players[me].cash):.0f}")
            env.note(st, me, ON_ITS_WAY, acts)
        return acts

    def _placement(self, st: Any, me: int, tick: int, t: str) -> Any:
        """The ``PlaceTower`` of the network's "place ``t``" (module docstring), None: dropped."""
        from bloonsim.maps_ai.placement import legal, nearest_legal
        from bloonsim.match.actions import PlaceTower

        a = self.env.spot(st, me, t)
        if a is None:
            return None
        q = (float(a.x), float(a.y))
        near = [i for i, s in enumerate(self.steps.all) if s.kind == "buy" and s.tower == t
                and math.dist(s.spot, q) <= P.SPOT_PX]
        i = next((i for i in near if not P.done(self.steps, i, st, me, self.dropped)), None)
        if i is None and any(k in self.dropped for k in near):
            return None  # the step refused for good
        if self._wait(a if i is None else i, tick):
            return None
        if i is not None and i in self._refused:
            a = self._place(st, me, i)
            if a is None:
                return None
        sd = st.sides[me]
        if not legal(sd, self.gd, t, float(a.x), float(a.y)):  # Env.spot's spot past the plan's: under the HUD
            q = nearest_legal(sd, self.gd, t, float(a.x), float(a.y))
            if q is None:
                return None
            a = PlaceTower(t, *q)
            self.moved += 1
        if any(type(x[0]).__name__ == "PlaceTower" and x[0].tower == t
               and math.dist((float(x[0].x), float(x[0].y)), (float(a.x), float(a.y))) <= P.SPOT_PX
               for x in self._pending):
            return None  # that placement is on its way
        if i is not None:
            self._issued[i] = self._respot(i, (float(a.x), float(a.y)))
            self._of[id(a)] = i
        return a

    def report(self) -> dict[str, Any]:
        th = sorted(self.think_s)
        return {**super().report(), "net": {
            "weights": self.weights, "checks": self.checks, "fallback": self.fallback, "decisions": self.decisions,
            "picks": self.picks, "farm_steps": self.farm_steps, "moved_spots": self.moved, "forward_s": round(self.t_forward, 4), "think_s_max": round(th[-1], 3) if th else None,
            "think_s_p95": round(th[int(0.95 * (len(th) - 1))], 3) if th else None,
            "chosen": dict(sorted(self.chosen.items(), key=lambda kv: -kv[1])), "vetoed": dict(self.vetoed)}}


__all__ = ["NetLivePlayer"]
