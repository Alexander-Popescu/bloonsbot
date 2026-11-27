"""Rollout: a fast match stepper for lookahead search.  [perf]

A :class:`Rollout` holds a private copy of a ``MatchState``. While the state is supported by the full-tick C++
engine the live state is the C++ one (``bloonsim._cfull.Sim``): ``step`` runs ticks without touching Python
objects, ``clone`` copies flat arrays, and the accessors (``lives``, ``cash``, ``queued_against`` ...) read C++
fields. SendBloons, Bloon-category ActivatePower and [C3] the tower actions (PlaceTower, UpgradeTower, SellTower,
SetTargeting, SetAimPoint, UseAbility, TowerCommand, CollectAt, HoverCollect, WithdrawBank;
bloonsim/cpp/full/fs_actions.cpp) are applied natively; any other
action (or a state the C++ engine does not model) makes the Rollout export its state and run those ticks on the
Python engine, then go back to C++ as soon as the state is supported again. Results are bit-identical to
``Match.step`` with ``core="py"``.

    r = Rollout(match.state, gd)       # private copy
    r.submit(1, SendBloons("CeramicGroup1"))
    r.step(600)
    r.step(3600, stop=StopWhen(lives_below=(150, None), round_reached=20))  # [C3] native stop conditions
    r.stopped                          # "lives0" / "lives1" / "round" / "queue" / None (budget or match end)
    r2 = r.clone()
    obs = r.observe(0, since_tick=0)   # [D] build_observation natively (no export while native)
    r.outcome()                        # [D] lives / cash / income / round / result without an export
    ms = r.state                       # exported MatchState (read it; call invalidate() after editing it)

Fallback accounting [C2/C5]: every tick run on Python is counted in ``fallback_counts`` (``FallbackReason`` -> ticks;
also ``bloonsim.fast.FALLBACK_TICKS`` by kind, process-wide). ``require_native=True`` (default:
``BLOONSIM_REQUIRE_NATIVE``) raises :class:`~bloonsim.fast.NativeRequired` instead of running such a tick (the state
is left exported and consistent at the tick that would have run on Python).

Shadow attacker field (``PERFORMANCE.md`` §10.17): a fork
that reads only the defender's field need not step the attacker's. The no-rush baseline of a base records a
reference, every other fork of the same base may then run with the attacker's field frozen::

    b = base.clone(); b.record_reference(a)      # the two-field baseline (its record is unchanged)
    ...; ref = b.reference()                     # ShadowRef (picklable; covers ticks [ref.t0, ref.t_end))
    r = base.clone(); r.shadow(a, ref)           # ShadowRefused (a ValueError) when the guards fail: run it two-field
    ...; r.step(n)                               # r.stopped == "shadow:<REASON>": discard the fork, re-run it two-field

While no reason was set, everything the fork loops read of the defender (lives, cash, income, queue, in-flight sends,
sent bloons, action results, the exported side and player) equals the two-field fork's, up to a relabelling of the ids
created inside the fork (an action naming such a tower id sets NEW_ID). A shadow Rollout's ``digest``, ``state_hash``,
``observe`` and ``invalidate`` raise RuntimeError (its attacker side is stale by design); a ``step`` after the one that
reported the reason raises :class:`ShadowInvalid`; ``clone`` keeps the shadow.
"""

from __future__ import annotations

from bisect import insort
from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, NamedTuple

import numpy as np

from bloonsim.fast import FALLBACK_TICKS, FallbackReason, NativeRequired, Unsupported, available, bridge
from bloonsim.fast import extension_problem, strict_default

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.actions import Action, ActionResult, StampedAction
    from bloonsim.match.state import MatchState


def _sa_key(sa: "StampedAction") -> tuple[int, int, int]:
    return (sa.tick, sa.player, sa.seq)


#: [C10-7] the head wave of a send queue: (bloonset, remaining_count, quantity, timer, interval, any_interval_modifier)
QueueHead = tuple  # tuple[str | None, int, int | None, float, float, bool]


def queue_head_of(ms: "MatchState", side: int, gd: "GameData") -> "QueueHead | None":
    """[C10-7] :meth:`Rollout.queue_head` read from a ``MatchState`` (the Python engine's state or an export).
    ``quantity``: ``gd.send(bloonset).quantity`` (None when the bloonset is not a send); ``any_interval_modifier``: a
    wave modifier or one of the side's spawn modifiers has ``interval_multiplier != 1.0``. ``Sim.queue_head``
    (fullsim.cpp) returns the same tuple from the native state."""
    sd = ms.sides[side]
    q = sd.spawner.send_queue
    if not q:
        return None
    w = q[0]
    try:
        qty: int | None = int(gd.send(w.bloonset).quantity)
    except KeyError:
        qty = None
    mod = any(float(m.interval_multiplier) != 1.0 for m in w.modifiers) or \
        any(float(m.interval_multiplier) != 1.0 for m in sd.spawn_modifiers)
    return (w.bloonset, int(w.remaining_count), qty, float(w.timer), float(w.interval), bool(mod))


@dataclass(frozen=True, slots=True)
class StopWhen:
    """[C3] Stop conditions of :meth:`Rollout.step` (checked before every tick, the first one included; the tick
    budget is ``step``'s ``n``). Evaluated natively in ``Sim.step`` and identically on Python fallback ticks.

    * ``lives_below[p]``: player ``p``'s lives < N (``lives_below=(None, 1)`` = player 1 dies; a dead player also ends
      the match, which stops ``step`` anyway);
    * ``round_reached``: ``state.round.current >= R``;
    * ``queue_empty``: field S has an empty send queue and no sent wave in flight toward it (``inflight_sends(1 - S)``
      is 0), i.e. every send against it has started spawning."""

    lives_below: tuple[int | None, int | None] = (None, None)
    round_reached: int | None = None
    queue_empty: int | None = None

    def pack(self) -> tuple:
        return (self.lives_below[0], self.lives_below[1], self.round_reached, self.queue_empty)

    def hit(self, ms: "MatchState") -> str | None:
        """Which condition holds for ``ms`` ("lives0", "lives1", "round", "queue"), None = none."""
        for p in (0, 1):
            n = self.lives_below[p]
            if n is not None and ms.players[p].lives < n:
                return f"lives{p}"
        if self.round_reached is not None and ms.round.current >= self.round_reached:
            return "round"
        s = self.queue_empty
        if s is not None and not ms.sides[s].spawner.send_queue and \
                not any(m.kind == "sent_wave" and m.sender == 1 - s for m in ms.network):
            return "queue"
        return None


class ShadowRef(NamedTuple):
    """[C10-1] ``Sim.reference()``: what a two-field fork recorded about the attacker ``slot`` from its base (state
    hash ``base_hash`` at tick ``t0``) to tick ``t_end`` (exclusive): every round start ``(round, tick)``, every round
    completion of the attacker ``(round, tick)`` and the attacker's reseed draw count per start. A tuple of ints;
    ``taint`` is None, or why the recording fork's attacker field is not every fork's (``S_ACTION``: an action of the
    attacker other than a purchase; ``L_SEND`` / ``L_BOOST``: a send or Bloon Boost of the defender): such a
    reference is refused by :meth:`Rollout.shadow` (``REF``)."""

    version: int
    slot: int
    base_hash: int
    t0: int
    t_end: int
    starts: tuple[tuple[int, int], ...]
    completions: tuple[tuple[int, int], ...]
    draws: tuple[int, ...]
    taint: str | None


class ShadowRefused(ValueError):
    """[C10-1] :meth:`Rollout.shadow` refused (``reason``: STATE, REF, HASH, ALIVE, POWER, ECO, STATIC): run the fork
    on both fields."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


class ShadowInvalid(RuntimeError):
    """[C10-1] :meth:`Rollout.step` on a shadow fork that already reported ``stopped == "shadow:<reason>"``."""


#: [C10-1] the reasons a shadow fork stops (``Rollout.stopped == "shadow:" + reason``; fs.h ShadowBad)
SHADOW_REASONS = ("CASH", "L_SEND", "S_ACTION", "ROUND", "REF_END", "NEW_ID", "RESEED", "L_BOOST", "L_FOREIGN",
                  "PYTHON")


@dataclass(frozen=True, slots=True)
class RolloutOutcome:
    """[D] :meth:`Rollout.outcome`: what a learner reads at the end of a match (or at any tick), without an export.
    ``rejected`` counts the action results not accepted so far (all players); ``winner`` / ``reason`` are those of
    ``state.result`` (None while ``over`` is False)."""

    tick: int
    round: int
    over: bool
    winner: int | None
    reason: str | None
    lives: tuple[int, int]
    cash: tuple[float, float]
    income: tuple[float, float]
    rejected: int


class Rollout:
    """See the module docstring. ``copy=False`` adopts ``state`` (it then belongs to the Rollout)."""

    __slots__ = ("gd", "_ms_v", "_tmpl", "_sim", "_dirty", "_match", "python_ticks", "native", "options", "_py_i",
                 "_sim_i", "require_native", "fallback_counts", "_why", "stopped", "_stop", "_stop_pack",
                 "obs_fallbacks", "_shadow", "_shadow_hit", "_light")

    # [C4a] a native clone's Python mirror is built on first use: ``_tmpl`` holds bridge.template_spec (the logs as of
    # the clone) until then, so a clone that is only stepped and read through the Sim accessors never builds it
    @property
    def _ms(self) -> "MatchState":
        ms = self._ms_v
        if ms is None:
            ms = self._ms_v = bridge.template_from_spec(self._tmpl)
            self._tmpl = None
        return ms

    @_ms.setter
    def _ms(self, value: "MatchState") -> None:
        self._ms_v = value
        self._tmpl = None

    def __init__(self, state: "MatchState", gd: "GameData", *, copy: bool = True, native: bool = True,
                 options: dict[str, Any] | None = None, require_native: bool | None = None) -> None:
        from bloonsim.match.snapshot import clone_state

        self.gd = gd
        self._ms = clone_state(state) if copy else state
        self._sim: Any = None
        self._dirty = False  # the Sim is ahead of _ms
        self._light = False  # _ms holds a light export (its bloons are behind the Sim)
        self._match: Any = None
        #: ticks run on the Python engine (fallback) so far
        self.python_ticks = 0
        #: FallbackReason -> ticks run on Python for it (this Rollout only; a clone starts empty)
        self.fallback_counts: Counter[FallbackReason] = Counter()
        #: [D] FallbackReason -> observations built by the Python builder (``observe`` with the native path on)
        self.obs_fallbacks: Counter[FallbackReason] = Counter()
        #: Match options of the Python fallback ticks (``Match.options()``); phase overrides disable the C++ engine
        self.options = dict(options or {})
        #: True: a tick that would run on Python raises NativeRequired (None = BLOONSIM_REQUIRE_NATIVE)
        self.require_native = strict_default() if require_native is None else bool(require_native)
        #: why the C++ engine is off for this Rollout (None = it may run)
        self._why: FallbackReason | None = None
        #: [C3] the StopWhen condition that ended the last ``step`` ("lives0", "lives1", "round", "queue"), else None
        self.stopped: str | None = None
        self._stop: StopWhen | None = None  # [C5] the last StopWhen and its packed tuple (reused while identical)
        self._stop_pack: tuple | None = None
        #: [C10-1] (attacker slot, Sim.shadow_id0) of a shadow fork, else None; the reason it stopped (then None)
        self._shadow: tuple[int, int] | None = None
        self._shadow_hit: str | None = None
        if not native:
            self._why = FallbackReason("disabled", "Rollout(native=False)")
        elif not available():
            self._why = extension_problem()
        elif self.options.get("phase_overrides"):
            self._why = FallbackReason("disabled", "phase overrides force the Python engine")
        #: False: never use the C++ engine (a pure-Python Rollout, e.g. for comparisons)
        self.native = self._why is None
        self._py_i = len(self._ms.action_results)  # poll_results cursors
        self._sim_i = 0
        self._attach()

    # ---- C++ <-> Python ----
    def _attach(self) -> bool:
        if self._sim is None and self.native:
            why = bridge.check_supported(self._ms, self.gd)
            if why is None:
                try:
                    self._sim = bridge.to_sim(self._ms, self.gd, check=False)
                    self._dirty = False
                except Unsupported as e:
                    self._sim = None
                    why = e.reason
            self._why = why
        return self._sim is not None

    @property
    def fallback_reason(self) -> FallbackReason | None:
        """Why the live state is on Python (None while native)."""
        return None if self._sim is not None else self._why

    def _python_tick(self, why: FallbackReason | None) -> None:
        """Run one tick on the Python engine for ``why`` (or raise when strict)."""
        if why is None:
            why = FallbackReason("disabled", "Python engine")
        if self.require_native:
            raise NativeRequired(why, tick=self._ms.tick)
        self._py_match()._step_one()
        self.python_ticks += 1
        self.fallback_counts[why.counted()] += 1
        FALLBACK_TICKS[why.kind] += 1

    def _sync(self, light: bool = False) -> None:
        if self._sim is not None and (self._dirty or (self._light and not light)):
            before = len(self._ms.action_results)
            bridge.export_into(self._sim, self._ms, light)
            self._sim.clear_log()
            self._dirty, self._light = False, light
            if self._sim_i:  # poll_results drains the Python list first, so _py_i == before here
                self._py_i = before + self._sim_i
                self._sim_i = 0

    def _detach(self) -> None:
        self._sync()
        self._sim = None

    def invalidate(self) -> None:
        """Call after editing :attr:`state` in place: the C++ copy is rebuilt from it."""
        self._no_shadow("invalidate")
        self._sync()
        self._sim = None
        self._attach()

    @property
    def is_native(self) -> bool:
        """True while the live state is the C++ one."""
        return self._sim is not None

    @property
    def state(self) -> "MatchState":
        """The current state as a ``MatchState`` (exported on demand)."""
        self._sync()
        return self._ms

    @property
    def light_state(self) -> "MatchState":
        """:attr:`state` without each side's bloons (stale until the next :attr:`state`): for readers of
        everything but the bloons."""
        self._sync(True)
        return self._ms

    def _py_match(self) -> Any:
        from bloonsim.match.match import Match

        if self._match is None or self._match.state is not self._ms:
            self._match = Match(self._ms, self.gd, **self.options)
        return self._match

    # ---- copying ----
    def clone(self) -> "Rollout":
        """Independent copy (a C++ copy while native, else ``clone_state``)."""
        from bloonsim.match.snapshot import clone_state

        r = Rollout.__new__(Rollout)
        r.gd = self.gd
        r.native = self.native
        r.options = self.options
        r.python_ticks = 0
        r.fallback_counts = Counter()
        r.obs_fallbacks = Counter()
        r.require_native = self.require_native
        r._why = self._why
        r.stopped = None
        r._stop = self._stop
        r._stop_pack = self._stop_pack
        r._match = None
        r._py_i = self._py_i
        r._sim_i = self._sim_i
        r._shadow = self._shadow  # [C10-1] the Sim copy keeps the shadow (and its reference)
        r._shadow_hit = self._shadow_hit
        r._light = False  # a native clone exports whole (dirty); a Python one copies _ms, never light
        if self._sim is not None:
            # the Python mirror is only a template for exports (every simulated field is overwritten by the next
            # export; the logs are copied as of the last export, the Sim holds the rest)
            r._sim = self._sim.clone()
            r._dirty = True
            if self._ms_v is None:  # this Rollout's own template is still pending: copy its spec (fresh log lists)
                cfg, pl, sd, seed, res, ev, keep, fp = self._tmpl
                r._ms_v, r._tmpl = None, (cfg, pl, sd, seed, list(res), list(ev), keep, fp)
            else:
                r._ms_v, r._tmpl = None, bridge.template_spec(self._ms_v)
        else:
            r._ms = clone_state(self._ms)
            r._sim = None
            r._dirty = False
            r._attach()
        return r

    # ---- actions ----
    def submit(self, player: int, action: "Action", at_tick: int | None = None) -> "StampedAction":
        """Stamp ``action`` for ``at_tick`` (default: the next tick), like ``Match.submit``."""
        from bloonsim.match.actions import ACTION_TYPES, StampedAction

        if player not in (0, 1):
            raise ValueError(f"player must be 0 or 1, got {player!r}")
        if not isinstance(action, ACTION_TYPES):
            raise TypeError(f"not an Action: {action!r}")
        tick = self.tick if at_tick is None else int(at_tick)
        if tick < self.tick:
            raise ValueError(f"cannot stamp an action for past tick {tick} (next tick is {self.tick})")
        sim = self._sim
        if sim is not None:
            sa = StampedAction(tick=tick, player=player, seq=sim.action_seq, action=action)
            sim.submit(*bridge.pending_pack(sa, self.gd))
            sim.action_seq = sa.seq + 1
            self._dirty = True
            sh = self._shadow
            if sh is not None and player != sh[0]:  # [C10-1] NEW_ID at the stamp (an action applied too late counts)
                for name in ("tower_id", "target_tower_id"):
                    v = getattr(action, name, None)
                    if v is not None and int(v) >= sh[1]:
                        sim.shadow_mark("NEW_ID")
            return sa
        ms = self._ms
        sa = StampedAction(tick=tick, player=player, seq=ms.action_seq, action=action)
        ms.action_seq += 1
        insort(ms.pending_actions, sa, key=_sa_key)
        return sa

    # ---- stepping ----
    def step(self, n: int = 1, *, stop: StopWhen | None = None) -> int:
        """Run up to ``n`` ticks (stops when the match ends, or [C3] when a ``stop`` condition holds before a tick:
        :attr:`stopped` then names it); returns the ticks run. [C10-1] A shadow fork that became invalid stops after
        that tick with ``stopped == "shadow:<reason>"``; stepping it again raises :class:`ShadowInvalid`."""
        if self._shadow_hit is not None:
            raise ShadowInvalid(f"shadow fork invalid ({self._shadow_hit}): re-run it on both fields")
        self.stopped = None
        if stop is None:
            sp = None
        elif stop is self._stop:
            sp = self._stop_pack
        else:
            sp = self._stop_pack = stop.pack()
            self._stop = stop
        sim = self._sim
        done = 0
        if sim is not None and n > 0:  # [C5] the common case in one native call
            done, code = sim.step(n, False, sp)
            if done:
                self._dirty = True
            if code == 0 or code == 1:
                return done
            if code == 3:
                self.stopped = self._hit_native(stop) if stop is not None else None
                return done
            if code == 4:  # [C10-1]
                self._shadow_hit = sim.shadow_reason
                self.stopped = "shadow:" + self._shadow_hit
                return done
            # code 2 (a due action needs the Python engine): the loop below runs that tick
        while done < n:
            if self._sim is None and not self._attach():
                if self._ms.result is not None:
                    break
                if stop is not None:
                    self.stopped = stop.hit(self._ms)
                    if self.stopped is not None:
                        break
                self._python_tick(self._why)
                done += 1
                continue
            ran, code = self._sim.step(n - done, False, sp)
            done += ran
            if ran:
                self._dirty = True
            if code == 1:
                break
            if code == 3:  # a stop condition holds (native check)
                self.stopped = self._hit_native(stop) if stop is not None else None
                break
            if code == 4:  # [C10-1] (a shadow Sim never asks for Python: its code-2 cases are code 4)
                self._shadow_hit = self._sim.shadow_reason
                self.stopped = "shadow:" + self._shadow_hit
                break
            if code == 2:  # a due action needs the Python engine: run that tick there
                self._detach()
                if self._ms.result is not None:
                    break
                if stop is not None:
                    self.stopped = stop.hit(self._ms)
                    if self.stopped is not None:
                        break
                self._python_tick(bridge.due_action_reason(self._ms, self.gd))
                done += 1
        return done

    def _hit_native(self, stop: StopWhen) -> str | None:
        """:meth:`StopWhen.hit` on the live Sim (no export)."""
        sim = self._sim
        for p in (0, 1):
            n = stop.lives_below[p]
            if n is not None and sim.lives(p) < n:
                return f"lives{p}"
        if stop.round_reached is not None and sim.round >= stop.round_reached:
            return "round"
        s = stop.queue_empty
        if s is not None and sim.queue_len(s) == 0 and sim.inflight_sends(1 - s) == 0:
            return "queue"
        return None

    # ---- [C10-1] the shadow attacker field (module docstring) ----
    def record_reference(self, slot: int) -> None:
        """Record attacker ``slot``'s round flow on this (two-field, native) fork from now on: call it on a fresh
        clone of the base, then :meth:`reference` when the fork is done. Passive: the fork's record is unchanged."""
        if self._sim is None:
            raise RuntimeError("record_reference needs a native Rollout")
        self._sim.record_reference(int(slot))

    def reference(self) -> ShadowRef | None:
        """The reference recorded since :meth:`record_reference` (it covers the ticks up to the current one,
        exclusive); None when there is none (never recorded, or the fork ran a tick on Python meanwhile: its Sim was
        rebuilt)."""
        sim = self._sim
        if sim is None:
            return None
        try:
            return ShadowRef(*sim.reference())
        except RuntimeError:
            return None

    def shadow(self, slot: int, ref: ShadowRef | tuple) -> None:
        """Make this fresh clone of the reference's base a shadow fork of attacker ``slot`` (before any submit).
        Raises :class:`ShadowRefused` (``.reason``) when the base differs or a guard fails; then fork on both fields."""
        if self._sim is None:
            raise ShadowRefused("STATE", "STATE: shadow needs a native Rollout")
        try:
            self._sim.set_shadow(int(slot), tuple(ref))
        except ValueError as e:
            msg = str(e)
            raise ShadowRefused(msg.split(":", 1)[0], msg) from None
        self._shadow = (int(slot), int(self._sim.shadow_id0))
        self._shadow_hit = None

    @property
    def shadow_slot(self) -> int | None:
        """The shadowed attacker slot (None: both fields are stepped)."""
        return self._shadow[0] if self._shadow is not None else None

    def _no_shadow(self, what: str) -> None:
        if self._shadow is not None:
            raise RuntimeError(f"{what} of a shadow fork (its attacker field is not stepped)")

    # ---- accessors ----
    @property
    def tick(self) -> int:
        return self._sim.tick if self._sim is not None else self._ms.tick

    @property
    def round(self) -> int:
        return self._sim.round if self._sim is not None else self._ms.round.current

    @property
    def result(self) -> Any:
        if self._sim is None:
            return self._ms.result
        if self._sim.result() is None:
            return None
        return self.state.result

    @property
    def over(self) -> bool:
        return (self._sim.result() is not None) if self._sim is not None else self._ms.result is not None

    def lives(self, p: int) -> int:
        return self._sim.lives(p) if self._sim is not None else self._ms.players[p].lives

    def game_over(self, p: int) -> bool:
        return self._sim.game_over(p) if self._sim is not None else self._ms.players[p].game_over

    def cash(self, p: int) -> float:
        return self._sim.cash(p) if self._sim is not None else self._ms.players[p].cash

    def income(self, p: int) -> float:
        return self._sim.income(p) if self._sim is not None else self._ms.players[p].income

    def queued_against(self, sender: int) -> int:
        """``match.sends.queued_against``: the sender's mirror of the receiver's queue."""
        if self._sim is not None:
            return self._sim.queued_against(sender)
        from bloonsim.match.sends import queued_against

        return queued_against(self._ms, sender, self.gd)

    def queue_len(self, side: int) -> int:
        return self._sim.queue_len(side) if self._sim is not None else len(self._ms.sides[side].spawner.send_queue)

    def queue_head(self, side: int) -> "QueueHead | None":
        """[C10-7] ``(bloonset, remaining_count, quantity, timer, interval, any_interval_modifier)`` of the head wave
        of ``side``'s send queue, or None when the queue is empty (:func:`queue_head_of`); read natively without an
        export while native, else from the Python state."""
        if self._sim is not None:
            return self._sim.queue_head(side)
        return queue_head_of(self._ms, side, self.gd)

    def inflight_sends(self, sender: int) -> int:
        if self._sim is not None:
            return self._sim.inflight_sends(sender)
        return sum(1 for m in self._ms.network if m.kind == "sent_wave" and m.sender == sender)

    def sent_alive(self, side: int) -> bool:
        """Whether a sent bloon is alive on ``side``."""
        if self._sim is not None:
            return self._sim.sent_alive(side)
        b = self._ms.sides[side].bloons
        n = int(b.n)
        return bool(n and (b.sent[:n] & b.alive[:n]).any())

    def sent_leaked(self, side: int) -> int:
        """The lives ``side`` has lost to sent bloons (its stats' ``leaked_sent_rbe``, ``engine.bloons._leak``)."""
        if self._sim is not None:
            return int(self._sim.sent_leaked(side))
        return int(self._ms.sides[side].stats.get("leaked_sent_rbe", 0))

    def alive_bloons(self, side: int) -> tuple:
        """(type_idx, route, distance, camo, regrow) arrays of ``side``'s alive bloons in row order: from the Sim
        while native (no export), else from the state."""
        sim = self._sim
        if sim is not None:
            return tuple(np.frombuffer(c, dtype=d) for c, d in
                         zip(sim.alive_bloons(int(side)), (np.int64, np.int64, np.float32, np.bool_, np.bool_)))
        b = self._ms.sides[int(side)].bloons
        n = int(b.n)
        al = b.alive[:n]
        return tuple(getattr(b, k)[:n][al] for k in ("type_idx", "route", "distance", "camo", "regrow"))

    def results_since(self, index: int) -> list["ActionResult"]:
        """Action results from position ``index`` of ``state.action_results`` on (exports while native)."""
        return self.state.action_results[index:]

    def poll_results(self) -> list[tuple[int, bool, str | None]]:
        """``(seq, accepted, reject reason value)`` of the action results recorded since the previous poll (or
        since the Rollout was made), without exporting the state."""
        ar = self._ms.action_results
        out = [(r.seq, r.accepted, r.reason.value if r.reason is not None else None) for r in ar[self._py_i:]]
        self._py_i = len(ar)
        sim = self._sim
        if sim is not None and sim.n_results > self._sim_i:
            out.extend((seq, acc, reason) for _t, _p, seq, acc, reason in sim.results_since(self._sim_i))
            self._sim_i = sim.n_results
        return out

    # ---- [D] observations and outcome without an export ----
    @property
    def config(self) -> Any:
        """``state.config`` (read without building a pending clone template)."""
        ms = self._ms_v
        return ms.config if ms is not None else self._tmpl[0]

    def _mirror_logs(self) -> tuple[list, list]:
        """(events, action results) of the Python mirror: what the exports so far wrote (the Sim holds the rest)."""
        ms = self._ms_v
        if ms is None:
            return self._tmpl[5], self._tmpl[4]
        return ms.events.events, ms.action_results

    def observe(self, player: int, visibility: Any = None, since_tick: int = 0, *,
                native: bool | None = None) -> Any:
        """``build_observation(state, gd, player, visibility, since_tick)`` (``visibility`` defaults to
        ``config.visibility[player]``). While the Rollout is native it is built by ``Sim.observation`` (fs_obs.cpp)
        without exporting the state; otherwise, or when a field is not native, by the Python builder on the exported
        state, counting the :class:`FallbackReason` in :attr:`obs_fallbacks` (a ``require_native`` Rollout raises
        :class:`NativeRequired` instead). ``native``: None = ``bloonsim.fast.obs.NATIVE_OBSERVATION``; False always
        uses the Python builder (no fallback is counted)."""
        from bloonsim.fast import obs

        self._no_shadow("observe")  # [C10-1] either player's observation reads the attacker's stale side / player
        vis = visibility if visibility is not None else self.config.visibility[player]
        if obs.NATIVE_OBSERVATION if native is None else native:
            sim = self._sim
            if sim is not None:
                why = obs.ensure_registered()
                if why is None:
                    ev, res = self._mirror_logs()
                    pe, pr = obs.mirror_parts(ev, res, player, vis, since_tick) if (ev or res) else (None, None)
                    o = sim.observation(player, obs.vis_pack(vis), since_tick, pe, pr,
                                        obs.mirror_sends(ev, player, since_tick))
                    if not isinstance(o, str):
                        return o
                    why = FallbackReason("observation", o)
            else:
                why = self._why or FallbackReason("disabled", "the Rollout runs on the Python engine")
            if self.require_native:
                raise NativeRequired(why, tick=self.tick)
            self.obs_fallbacks[why.counted()] += 1
        from bloonsim.match.observation import build_observation

        return build_observation(self.state, self.gd, player, vis, since_tick)

    def outcome(self) -> RolloutOutcome:
        """[D] Lives, cash, income, round, result and the rejected-action count, read from the Sim while native (no
        export, no digest), else from the Python state."""
        sim = self._sim
        if sim is not None:
            tick, rnd, res, lives, cash, income, rejected = sim.outcome()
            rejected += sum(1 for a in self._mirror_logs()[1] if not a.accepted)
            return RolloutOutcome(tick=tick, round=rnd, over=res is not None, winner=res[0] if res else None,
                                  reason=res[1] if res else None, lives=lives, cash=cash, income=income,
                                  rejected=rejected)
        ms = self._ms
        p0, p1 = ms.players
        r = ms.result
        return RolloutOutcome(tick=ms.tick, round=ms.round.current, over=r is not None,
                              winner=r.winner if r is not None else None, reason=r.reason if r is not None else None,
                              lives=(p0.lives, p1.lives), cash=(p0.cash, p1.cash), income=(p0.income, p1.income),
                              rejected=sum(1 for a in ms.action_results if not a.accepted))

    def digest(self, **kw: Any) -> str:
        from bloonsim.match.snapshot import state_digest

        self._no_shadow("digest")
        return state_digest(self.state, **kw)

    def state_hash(self, *, logs: bool = False) -> int:
        """[C5] ``Sim.state_hash``: a 64-bit hash of the C++ state computed natively (no export, ~30 µs), for
        sampling checks. Not the Python ``state_digest``; stable across runs and processes, equal across clones. On a
        Rollout running on Python the state is imported into a temporary Sim (:func:`bloonsim.fast.state_hash`)."""
        self._no_shadow("state_hash")
        if self._sim is not None:
            return self._sim.state_hash(logs=logs)
        from bloonsim.fast import state_hash

        return state_hash(self._ms, self.gd, logs=logs)
