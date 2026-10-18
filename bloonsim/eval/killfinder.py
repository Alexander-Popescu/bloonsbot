"""Kill-finder interface of the best-response opponent (:class:`bloonsim.eval.players.BestResponsePlayer`).

A kill finder answers, at a decision of the opponent, "is there a rush I can afford now (or at this checkpoint)
that kills the evaluated bot?" and returns the rush as a :class:`RushPlan` (or None). The best-response player
executes the plan through the decision player's kill-order machinery (sends in order, Bloon Boost with the first
one, eco and builds held until the rush is out) and records it as an *attempt*.

Implementations
---------------

* ``br`` / ``br:killfinder`` (default) -- the exact kill finder of :mod:`bloonsim.decision.killfinder` (the rush
  lattice of :mod:`bloonsim.decision.rushes`, native forks, the defender's reactions; a kill must be robust) run by
  ``SearchPlayer`` with ``attack=True, defence=False`` every ``kill_period_s``; "kill found" is its lethal verdict.
  It does not go through this protocol: the decision player executes its own kill orders.
* ``br:legacy`` -- the same player with the legacy homogeneous kill check (``search.kill_check``).
* :class:`GreedyKillFinder` -- **fallback STUB** (``br:greedy``), kept for runs without forks and as a weak
  reference opponent. No simulation: at checkpoint rounds it dumps its saved cash into the strongest affordable
  send (highest unit cost it can buy ``min_count`` times), with Bloon Boost; its "kill found" is realised, not
  predicted (an attempt after which the bot died within the kill window).
* ``br:external`` -- a finder from ``bloonsim.decision.killfinder.make_eval_finder(**params) -> KillFinder`` (this
  module's protocol) when such a function exists, else the exact finder.

The protocol is deliberately small so other finders (a vulnerability-aware exploiter, a learned policy) plug in
without touching the harness: ``reset(info)``, ``find(obs, player) -> RushPlan | None``, ``saving(obs, player) ->
bool`` (pause eco to bank for a planned rush), ``name``, ``verified`` (True when ``find`` predicts lethality by
simulation).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from bloonsim.match.observation import Observation
    from bloonsim.players.base import MatchInfo


@dataclass(frozen=True, slots=True)
class RushPlan:
    """A rush to send now: ``sends`` = ``(bloonset, camo, regrow)`` in order; ``boost``: Bloon Boost with the first
    send; ``family``: the label the exploitability summary groups by; ``lethal``: the finder's prediction (None =
    no prediction, a heuristic)."""

    sends: tuple[tuple[str, bool, bool], ...]
    boost: bool
    cost: float
    family: str
    label: str = ""
    lethal: bool | None = None
    expires_s: float = 20.0


class KillFinder(Protocol):
    name: str
    verified: bool

    def reset(self, info: "MatchInfo") -> None: ...

    def find(self, obs: "Observation", player: Any) -> RushPlan | None: ...

    def saving(self, obs: "Observation", player: Any) -> bool: ...


_DIGITS = re.compile(r"\d+$")


def family_of(bloonset: str, camo: bool = False, regrow: bool = False, boost: bool = False) -> str:
    """Group label of a homogeneous rush: the send name without its trailing variant number, plus modifiers
    (``"ZebraGroup regrow +boost"``)."""
    s = _DIGITS.sub("", bloonset)
    if camo:
        s += " camo"
    if regrow:
        s += " regrow"
    if boost:
        s += " +boost"
    return s


class GreedyKillFinder:
    """**Fallback STUB** best-response finder (the exact one is ``br:killfinder``): no simulation.

    Checkpoint rounds ``from_round, from_round + every, ...``: during the ``save_rounds`` rounds before a checkpoint
    and the checkpoint round until it fires, eco is paused (the player banks; its build order still buys defence);
    ``delay_s`` into the checkpoint round it sends
    the strongest affordable send -- the highest unit cost it can buy at least ``min_count`` times with its cash --
    as many times as the cash allows (at most ``max_count``), camo / regrow variants when ``camo`` / ``regrow`` and
    the menu offers them, with Bloon Boost when ``boost``. Unit cost stands in for strength (send prices scale with
    RBE in the Battles menu)."""

    verified = False

    def __init__(self, *, from_round: int = 6, every: int = 3, delay_s: float = 1.0, min_cash: float = 500.0,
                 min_count: int = 3, max_count: int = 40, camo: bool = False, regrow: bool = False,
                 boost: bool = True, save_rounds: int = 1) -> None:
        self.save_rounds = max(0, int(save_rounds))
        self.from_round = int(from_round)
        self.every = max(1, int(every))
        self.delay_s = float(delay_s)
        self.min_cash = float(min_cash)
        self.min_count = max(1, int(min_count))
        self.max_count = max(1, int(max_count))
        self.camo = bool(camo)
        self.regrow = bool(regrow)
        self.boost = bool(boost)
        self.name = "greedy"
        self._fired: set[int] = set()
        #: (round, tick, cash) at every checkpoint (fired or not)
        self.checkpoints: list[tuple[int, int, float]] = []

    def reset(self, info: "MatchInfo") -> None:
        self._fired = set()
        self.checkpoints = []

    def is_checkpoint(self, rnd: int) -> bool:
        return rnd >= self.from_round and (rnd - self.from_round) % self.every == 0

    def saving(self, obs: "Observation", player: Any) -> bool:
        r = obs.round
        if self.is_checkpoint(r) and r not in self._fired:
            return True
        return any(self.is_checkpoint(r + k) for k in range(1, self.save_rounds + 1))

    def find(self, obs: "Observation", player: Any) -> RushPlan | None:
        r = obs.round
        if not self.is_checkpoint(r) or r in self._fired or player._between_rounds(obs):
            return None
        if player._ticks_into_round(obs) * player._dt() < self.delay_s:
            return None
        self._fired.add(r)
        cash = float(obs.me.cash or 0.0) - sum(p.cost for p in player._pending)
        self.checkpoints.append((r, obs.tick, round(cash, 1)))
        if cash < self.min_cash:
            return None
        best: tuple[float, str, bool, bool] | None = None
        for o in obs.send_menu:
            if not o.unlocked or o.cost <= 0:
                continue
            cost, camo, regrow = player._send_cost(o, self.camo, self.regrow)
            if cost is None or cost <= 0 or cost * self.min_count > cash:
                continue
            key = (float(cost), o.bloonset, camo, regrow)
            if best is None or key > best:
                best = key
        if best is None:
            return None
        cost, name, camo, regrow = best
        n = min(self.max_count, int(cash // cost))
        fam = family_of(name, camo, regrow, self.boost)
        return RushPlan(sends=((name, camo, regrow),) * n, boost=self.boost, cost=n * cost, family=fam,
                        label=f"{name}x{n}" + (" camo" if camo else "") + (" regrow" if regrow else ""),
                        lethal=None)


def external_finder(params: dict[str, Any]) -> KillFinder | None:
    """The dec-kill finder when ``bloonsim.decision.killfinder.make_eval_finder`` exists, else None."""
    try:
        from bloonsim.decision import killfinder as kf  # type: ignore[attr-defined]
    except ImportError:
        return None
    make = getattr(kf, "make_eval_finder", None)
    return make(**params) if make is not None else None
