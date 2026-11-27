"""Replay a recorded game in the simulator and report the FIRST divergent tick, entity and field.

Usage (``python -m bloonsim.trace.diff``)::

    diff.py REAL.btrace [--map park] [--map-sides left,right] [--loadout0 DartMonkey,TackShooter,BombTower]
            [--loadout1 ...] [--powers0 ...] [--powers1 ...] [--mode Assault] [--ruleset ClassicRules] [--seed 0]
            [--actions inputs.json | --derive-only out.json] [--tick-offset auto|N] [--tol 1e-5]
            [--ignore 'bloons.*.popped' --ignore projectiles ...] [--coords auto|raw|rect] [--max-ticks N]
            [--show 20]
    diff.py REAL.btrace --info              # header, setup (map / mode / loadouts) and per-slot summary
    diff.py A.btrace --against B.btrace      # trace vs trace (e.g. two real runs, or real vs sim export)

How it works
0. Configuration: map, field sides, mode / ruleset and loadouts come from the trace's ``setup`` records (version 2,
   :mod:`bloonsim.trace.setup`); a version-1 trace gets its map fitted from bloon positions and its loadouts from
   the towers / powers seen. Every CLI flag overrides the recorded value.
1. Inputs: ``--actions`` (timed-actions JSON or a bloonsim replay, see :mod:`bloonsim.trace.inputs`), else derived
   from the trace itself (placements, upgrades, sells, targeting, sends, power uses).
2. Tick alignment: frame tick ``t`` of the trace corresponds to sim ``state.tick == t - offset + 1``. ``auto``
   aligns the first frame of round 1 with the sim's (both without actions).
3. The sim steps tick by tick; after each tick that has a recorded frame, both slots are exported with the same
   encoder as the game recorder and compared through :func:`bloonsim.trace.view.canonical` (positions, not ids).
   Tower RNG states are copied from the game when a tower first appears (``--no-sync-rng`` disables it): the
   initial tower seed is not modelled, so this isolates later RNG use.
4. The first frame with a difference is reported with every differing field of that frame (up to ``--show``),
   plus sim-rejected actions and unimplemented features reached before it (often the real cause).
5. Not compared by default: in Sandbox ``SANDBOX_IGNORE``; in a spectating trace (``match.spectating``, both fields
   mirrors) ``SPECTATOR_IGNORE`` (``player.global_cd``, ``timers``; ``--keep-spectator-fields`` compares them). Both
   are noted. [a0] Every report notes which Battles-layer paths were compared (:func:`battles_layer_note`: cash,
   income, income timer, lives, round, round-start ``timers``, power trackers, sent queue); the sim runs with
   ``UnknownsConfig.round_timer_list = "game"`` (the default since sim-a0-cpp) so its timer list is the game's
   (``match.rounds``).
6. [spectator] A spectating trace runs with ``MatchConfig.spectator`` (``--no-spectator`` turns it off): round
   starts, tower reseeds and lives are inputs derived from the trace (``HostStartRound``, ``HostRoundScheduled``,
   ``SetLives``; :func:`bloonsim.trace.inputs.derive_actions`) instead of the host scheduler, the round-start reseed
   and leaks. ``SPECTATOR_NOTE`` is printed. Mirror-only inputs (``SetCash``, ``CollectAt``, ``RemoveBloon``, aircraft
   ``SetCursor``) are derived too, ``late`` timed actions (Track powers) run after the tick's phases, and
   ``tracker_only`` power uses (a Tower / Bloon power the spectator's CheckPlayerHasPower refuses) only count on the
   tracker (:func:`use_power_tracker`).
6a. [rec-v4] A v4 trace records every aircraft: they are compared as the ``aircraft`` section and FollowPlayer
   ``SetCursor`` comes from their recorded movement targets (any trace; v1-v3 traces use the fire-sample solver
   plus ``heli_gap_plan`` instead); the report notes whether aircraft are compared (:func:`aircraft_note`).
7. ``--ignore-label 'LABELGLOB::PATHGLOB'`` drops a field only on entities whose label matches; ``--scan`` runs to the
   end and lists the first occurrence of every distinct (slot, field, entity types) difference.
8. [a0] ``--ignore 's1:player.*'`` (``s<N>:<glob>``) ignores a path on slot N only (:func:`split_ignore`), e.g. the CPU
   side of a Training/Practice trace, whose controller and rounds the sim does not model.
Exit code: 0 = no divergence, 1 = divergence, 2 = usage / input error.
"""

from __future__ import annotations

import argparse
import dataclasses
import fnmatch
import re
import sys
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Iterable, Iterator, Sequence

from bloonsim.trace import inputs as I
from bloonsim.trace.reader import Frame, Trace
from bloonsim.trace.view import Difference, Names, Xform, canonical, compare

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.config import MatchConfig
    from bloonsim.match.match import Match


# ------------------------------------------------------------------------------------------------------------------
def group_ticks(frames: Iterable[Frame], lag_limit: int = 600,
                slots: Sequence[int] = (0, 1)) -> Iterator[tuple[int, dict[int, Frame]]]:
    """(tick, {slot: frame}) in tick order. Slots may be interleaved unevenly (spectating runs each slot's ticks
    separately), so a tick is released once every expected slot has reached it; a slot more than ``lag_limit``
    ticks behind the others (never recorded, or stopped) is no longer waited for."""
    pending: dict[int, dict[int, Frame]] = {}
    latest: dict[int, int] = {s: -1 for s in slots}
    for fr in frames:
        pending.setdefault(fr.tick, {})[fr.slot] = fr
        latest[fr.slot] = fr.tick
        top = max(latest.values())
        for s in [s for s, v in latest.items() if top - v > lag_limit]:
            del latest[s]  # that slot stopped recording (e.g. its game ended)
        ready = min(latest.values())
        for t in sorted(k for k in pending if k <= ready):
            yield t, pending.pop(t)
    for t in sorted(pending):
        yield t, pending[t]


#: entity types in a difference label ("tower #0 (BananaFarm, ...)" -> BananaFarm), for the ``--scan`` keys
_TYPE_RE = re.compile(r"\(([A-Za-z0-9_?]+)")


@dataclass
class ScanEntry:
    """``--scan``: the first occurrence of one (slot, generic path, entity types) difference."""

    tick: int
    slot: int
    first: Difference
    count: int = 1
    last: int = 0

    def __post_init__(self) -> None:
        self.last = self.last or self.tick


@dataclass
class DiffReport:
    diverged: bool
    tick: int | None = None  # frame tick of the first divergence (trace numbering)
    sim_tick: int | None = None  # sim state.tick at that point
    slot: int | None = None
    differences: list[Difference] = field(default_factory=list)
    frames_compared: int = 0
    last_tick: int | None = None
    offset: int = 0
    rejected: list[str] = field(default_factory=list)
    unimplemented: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    #: ``--scan``: first occurrence per (slot, generic path, entity types), in discovery order
    scan: dict[tuple[int, str, tuple[str, ...]], ScanEntry] = field(default_factory=dict)

    @property
    def first(self) -> Difference | None:
        return self.differences[0] if self.differences else None

    def format(self, show: int = 20) -> str:
        L = [f"tick offset {self.offset}; frames compared: {self.frames_compared}"
             + (f" (up to trace tick {self.last_tick})" if self.last_tick is not None else "")]
        for n in self.notes:
            L.append(f"note: {n}")
        if not self.diverged:
            L.append("NO DIVERGENCE")
        else:
            f = self.first
            L.append(f"FIRST DIVERGENCE: trace tick {self.tick} (sim state.tick {self.sim_tick}), slot {self.slot}")
            if f is not None:
                L.append(f"  entity: {f.label or f.path.split('.')[0]}")
                L.append(f"  field:  {f.path}")
                L.append(f"  real={f.real!r}  sim={f.sim!r}")
            if len(self.differences) > 1:
                L.append(f"all differences in that frame ({len(self.differences)}):")
                for d in self.differences[:show]:
                    L.append(f"  {d}")
                if len(self.differences) > show:
                    L.append(f"  ... {len(self.differences) - show} more")
        if self.scan:
            L.append(f"scan: {len(self.scan)} distinct differences (first tick, slot, field, count, last tick):")
            for e in self.scan.values():
                d = e.first
                L.append(f"  {e.tick:6d} s{e.slot} {d.path}: real={d.real!r} sim={d.sim!r} [{d.label}] "
                         f"n={e.count} last={e.last}")
        if self.rejected:
            L.append(f"sim rejected {len(self.rejected)} action(s)" + (" (whole run):" if self.scan else
                                                                       " before that point:"))
            L.extend(f"  {r}" for r in self.rejected[:show])
        if self.unimplemented:
            L.append("sim reported unimplemented features: " + ", ".join(sorted(self.unimplemented)[:show]))
        return "\n".join(L)


# ------------------------------------------------------------------------------------------------------------------
class _RefResolver:
    """APPLY_ACTIONS override: resolves placement-ordinal tower refs to sim tower ids, then applies as usual.

    [s-late] ``late_uses``: the ``late`` ``ActivatePower`` inputs (a Track power's tasks are created after the tick's
    phases). Their button press (``CPowerButton::UsePower``: the checks, ``tracker.Use``, the global lock) still
    happens before the tick, so it is applied here (``match.powers.activate_power(stage="use")``) and only the
    ``FirePowerTasks`` part waits for END_CHECK (:class:`_LateActions`, ``stage="fire"``). Session P frame 9298: the
    Monkey Glue press shows the tracker used and ``global_cd`` = 4.0 - dt in its own frame."""

    def __init__(self, tower_ref: str, late_uses: Sequence[I.TimedAction] = ()) -> None:
        self.ordinal = tower_ref == I.REF_ORDINAL
        self.placed: list[list[int | None]] = [[], []]
        from bloonsim.match import actions as A

        self.late_uses = sorted((a for a in late_uses if not a.tracker_only and isinstance(a.action, A.ActivatePower)),
                                key=lambda a: a.tick)
        self.li = 0
        self.seq = 1 << 39  # after every submitted action's seq, before _LateActions'
        #: late uses accepted this tick, to fire in END_CHECK: (TimedAction, resolved action)
        self.to_fire: list[tuple[I.TimedAction, Any]] = []

    def resolve(self, ta: I.TimedAction, action: Any) -> Any:
        """``action`` with its placement-ordinal tower refs replaced by sim tower ids."""
        if not self.ordinal:
            return action
        for fld in ("tower_id", "target_tower_id"):
            tid = getattr(action, fld, None)
            k = I.ref_ordinal(tid) if isinstance(tid, int) else None
            ko = I.ref_opp_ordinal(tid)  # [opp-ref] v8: the opponent's placement (Knock Out)
            if ko is not None:
                lst = self.placed[1 - ta.player]
                action = dataclasses.replace(action, **{fld: lst[ko] if ko < len(lst) and lst[ko] is not None else 0})
                continue
            if k is not None:
                lst = self.placed[ta.player]
                real_id = lst[k] if k < len(lst) and lst[k] is not None else 0
                action = dataclasses.replace(action, **{fld: real_id})
        return action

    def __call__(self, ms: Any, gd: Any, ctx: Any) -> None:
        from bloonsim.match.match import apply_pending_actions

        self._run(ms, gd, ctx, apply_pending_actions)
        self._late_presses(ms, gd, ctx)

    def _late_presses(self, ms: Any, gd: Any, ctx: Any) -> None:
        """[s-late] the button presses of this tick's late power uses (after the tick's other actions)."""
        from bloonsim.match import actions as A
        from bloonsim.match.actions import StampedAction
        from bloonsim.match.match import apply_action
        from bloonsim.match.powers import activate_power

        while self.li < len(self.late_uses) and self.late_uses[self.li].tick <= ctx.tick:
            ta = self.late_uses[self.li]
            self.li += 1
            action = self.resolve(ta, ta.action)
            assert isinstance(action, A.ActivatePower)
            if ms.result is not None or ms.players[ta.player].game_over or action.power not in (
                    t.power for t in ms.players[ta.player].powers):
                sa = StampedAction(tick=ctx.tick, player=ta.player, seq=self.seq, action=action)
                self.seq += 1
                ms.action_results.append(apply_action(ms, gd, ctx, sa))  # the usual rejection
                continue
            res = activate_power(ms, gd, ctx, ta.player, action, self.seq, stage="use")
            self.seq += 1
            ms.action_results.append(res)
            if res.accepted:
                self.to_fire.append((ta, action))

    def _run(self, ms: Any, gd: Any, ctx: Any, apply: Callable[[Any, Any, Any], None]) -> None:
        # [same-tick-ref] an input on a tower placed earlier in the same tick (a placement and its upgrade in one frame:
        # interchange trace 231523 frame 12964, Cobra placed and upgraded to 1/0) refers to a placement this tick's
        # pass has not made yet: those inputs wait out of the pending list, the rest is applied, then they are
        # resolved against the new placements and applied in a second pass
        held = []
        if self.ordinal:
            keep = []
            for sa in ms.pending_actions:
                if sa.tick <= ctx.tick and self._unplaced_ref(sa):
                    held.append(sa)
                else:
                    keep.append(sa)
            ms.pending_actions[:] = keep
        self._run_pass(ms, gd, ctx, apply)
        if held:
            from bloonsim.match.match import _sa_key

            ms.pending_actions[:] = sorted(list(ms.pending_actions) + held, key=_sa_key)
            self._run_pass(ms, gd, ctx, apply)

    def _unplaced_ref(self, sa: Any) -> bool:
        lst = self.placed[sa.player]
        for field in ("tower_id", "target_tower_id"):
            tid = getattr(sa.action, field, None)
            k = I.ref_ordinal(tid) if isinstance(tid, int) else None
            if k is not None and k >= len(lst):
                return True
        return False

    def _run_pass(self, ms: Any, gd: Any, ctx: Any, apply: Callable[[Any, Any, Any], None]) -> None:
        from bloonsim.match import actions as A

        if self.ordinal:
            for i, sa in enumerate(ms.pending_actions):
                if sa.tick > ctx.tick:
                    break
                lst = self.placed[sa.player]
                for field in ("tower_id", "target_tower_id"):  # [seg-a] an Overclock pick's target too
                    tid = getattr(sa.action, field, None)
                    k = I.ref_ordinal(tid) if isinstance(tid, int) else None
                    ko = I.ref_opp_ordinal(tid)  # [opp-ref] v8: the opponent's placement (Knock Out)
                    if ko is not None:
                        lo = self.placed[1 - sa.player]
                        real_id = lo[ko] if ko < len(lo) and lo[ko] is not None else 0
                        sa = dataclasses.replace(sa, action=dataclasses.replace(sa.action, **{field: real_id}))
                        ms.pending_actions[i] = sa
                        continue
                    if k is not None:
                        real_id = lst[k] if k < len(lst) and lst[k] is not None else 0  # 0 -> NO_SUCH_TOWER
                        sa = dataclasses.replace(sa, action=dataclasses.replace(sa.action, **{field: real_id}))
                        ms.pending_actions[i] = sa
        n0 = len(ms.action_results)
        apply(ms, gd, ctx)
        for res in ms.action_results[n0:]:
            if isinstance(res.action, A.PlaceTower):
                self.placed[res.player].append(res.info.get("tower_id") if res.accepted else None)


class _LateActions:
    """[spectator] END_CHECK override: the ``late`` timed actions due this tick are applied after every other phase
    (a mirror handles some network events after ``CGame::Process``: ``inputs.MIRROR_LATE_POWER_CATEGORIES``; [s-late]
    a local Track power's tasks too), then the usual end-of-match check runs. A late ``ActivatePower`` whose press
    :class:`_RefResolver` already applied at tick start (``stage="use"``) only fires its tasks here
    (``stage="fire"``)."""

    def __init__(self, rr: _RefResolver, actions: Sequence[I.TimedAction],
                 rng_after: Sequence[I.TimedAction] = ()) -> None:
        self.rr = rr
        self.queue = sorted(actions, key=lambda a: a.tick)
        self.i = 0
        self.seq = 1 << 40  # after every submitted action's seq
        self.rng_queue = sorted(rng_after, key=lambda a: a.tick)
        self.ri = 0

    def _tower_id(self, ta: I.TimedAction, tid: int) -> int:
        ko = I.ref_opp_ordinal(tid) if self.rr.ordinal else None
        if ko is not None:  # [opp-ref] v8: the opponent's placement (Knock Out)
            lo = self.rr.placed[1 - ta.player]
            return lo[ko] if ko < len(lo) and lo[ko] is not None else 0
        k = I.ref_ordinal(tid) if self.rr.ordinal else None
        if k is None:
            return tid
        lst = self.rr.placed[ta.player]
        return lst[k] if k < len(lst) and lst[k] is not None else 0

    def _late_rng(self, ms: Any, tick: int) -> None:
        """[park] ``rng_after`` upgrades: the frame's tower RNG set again after the tick's phases (as
        ``engine.towers.apply_upgrade`` does for ``mirror_rng``: the tower and its non-subtower children)."""
        from bloonsim.constants import MINSTD_MODULUS

        while self.ri < len(self.rng_queue) and self.rng_queue[self.ri].tick <= tick:
            ta = self.rng_queue[self.ri]
            self.ri += 1
            rng = getattr(ta.action, "rng_state", None)
            if rng is None or ta.tick != tick:
                continue
            side = ms.sides[ta.player]
            tower = side.towers.get(self._tower_id(ta, int(ta.action.tower_id)))
            if tower is None:
                continue
            tower.rng_state = int(rng) % MINSTD_MODULUS or 1
            for cid in tower.children:
                c = side.towers.get(cid)
                if c is not None and c.kind != "subtower":
                    c.rng_state = tower.rng_state

    def __call__(self, ms: Any, gd: Any, ctx: Any) -> None:
        from bloonsim.match.actions import StampedAction
        from bloonsim.match.match import apply_action, check_match_end

        self._late_rng(ms, ctx.tick)
        self.rr.to_fire.clear()
        while self.i < len(self.queue) and self.queue[self.i].tick <= ctx.tick:
            ta = self.queue[self.i]
            self.i += 1
            if any(x is ta for x in self.rr.late_uses):
                continue  # a local press: its tasks were fired after the field's towers (_TowersThenPowers)
            action = self.rr.resolve(ta, ta.action)
            sa = StampedAction(tick=ctx.tick, player=ta.player, seq=self.seq, action=action)
            self.seq += 1
            ms.action_results.append(apply_action(ms, gd, ctx, sa))
        check_match_end(ms, gd, ctx)


class _TowersThenPowers:
    """[s-late] TOWERS override: the field's towers, then the tasks of this tick's local Track power presses
    (``stage="fire"``). The press places the InstantUse power tower before ``CGame::Process``; the tower is the newest
    in ``CTowerManager::Process``, so its weapon fires after every other tower and before the aircraft, and its tasks
    first move in the next tick. e10_match5 220549 t9879: the Monkey Glue (owner the power tower 624) is task 2424,
    the Ace's eight darts of the same frame 2426-2433."""

    def __init__(self, rr: _RefResolver) -> None:
        from bloonsim.engine import phases as P

        self.rr = rr
        impl = P.PHASE_IMPL[P.Phase.TOWERS]
        self.towers = P.resolve(impl) if isinstance(impl, str) else impl

    def __call__(self, ms: Any, gd: Any, ctx: Any) -> None:
        from bloonsim.match.powers import activate_power

        self.towers(ms, gd, ctx)
        keep = []
        for ta, action in self.rr.to_fire:
            if int(ta.player) != ctx.slot:
                keep.append((ta, action))
                continue
            activate_power(ms, gd, ctx, ta.player, action, self.rr.seq, stage="fire")
            self.rr.seq += 1
        self.rr.to_fire[:] = keep


def _resolved_tower_id(rr: _RefResolver, ta: I.TimedAction) -> int:
    """The sim id of an applied action's tower (an ordinal ref through the resolver's placements)."""
    tid = int(ta.action.tower_id)
    k = I.ref_ordinal(tid) if rr.ordinal else None
    if k is None:
        return tid
    lst = rr.placed[ta.player]
    return lst[k] if k < len(lst) and lst[k] is not None else 0


def _minstd_distance(a: int, b: int, limit: int = 64) -> int:
    """MINSTD steps from state ``a`` to ``b`` (0 when equal or not reached within ``limit``)."""
    from bloonsim.constants import MINSTD_MODULUS
    from bloonsim.rng import minstd_next

    s = int(a) % MINSTD_MODULUS or 1
    b = int(b)
    for n in range(1, limit + 1):
        s = minstd_next(s)
        if s == b:
            return n
    return 0


def _minstd_back(x: int, n: int) -> int:
    """The MINSTD state ``n`` steps before ``x`` (multiplier 48271 inverted modulo 2^31 - 1)."""
    from bloonsim.constants import MINSTD_MODULUS

    inv = pow(48271, -1, MINSTD_MODULUS)
    s = int(x) % MINSTD_MODULUS or 1
    for _ in range(int(n)):
        s = s * inv % MINSTD_MODULUS
    return s


def _new_match(config: "MatchConfig", gd: "GameData", tower_ref: str,
               late: Sequence[I.TimedAction] = (),
               rng_after: Sequence[I.TimedAction] = ()) -> tuple["Match", _RefResolver]:
    from bloonsim.engine.phases import Phase
    from bloonsim.match.match import Match
    from bloonsim.trace.sim_export import DeadTaskRecorder

    from bloonsim.match.client import is_mirror

    # [s-late] only a local button press (an authoritative field) is split into press-before-the-tick and tasks-after;
    # a mirror's late power is a network event handled after CGame::Process as a whole (spectator, client mirror)
    rr = _RefResolver(tower_ref, late_uses=[a for a in late if not is_mirror(config, int(a.player))])
    # DeadTaskRecorder: the frame lists the tasks that died this tick with dead = 1, like the game's recorder
    overrides: dict[Any, Any] = {Phase.APPLY_ACTIONS: rr, Phase.CLEAN_TARGETS: DeadTaskRecorder()}
    if late or rng_after:
        overrides[Phase.END_CHECK] = _LateActions(rr, late, rng_after)
    if rr.late_uses:
        overrides[Phase.TOWERS] = _TowersThenPowers(rr)
    return Match.new(config, gd, phase_overrides=overrides), rr


def sim_round_start_tick(config: "MatchConfig", gd: "GameData", limit: int = 60 * 600) -> int | None:
    """Frame tick at which round 1 is first visible in the sim (no actions)."""
    from bloonsim.match.match import Match

    m = Match.new(config, gd)
    while m.tick < limit and m.result is None:
        m.step()
        if m.state.sides[0].round.round >= 1:
            return m.tick - 1
    return None


#: [sandbox] paths not compared in a Sandbox diff (see ``MatchConfig.sandbox``). [a0] ``timers``: an offline Sandbox
#: game never calls StartGame (no ``CGameScreen`` round timers are recorded) while the sim's HUD start
#: (``match.rounds.sandbox_start_round``) and any recorded timer input would list one
SANDBOX_IGNORE: tuple[str, ...] = ("player.cash", "player.income", "powers", "timers")
#: paths not compared by default when the trace was recorded spectating (both fields are mirrors): a mirror never
#: sets the global power lock (profile+0x240/+0x248 is set by ``CPowerButton::UsePower`` on the user's own profile
#: only), so the real value stays 0.0 through every power use (Battles TV trace btdb_20261017_164552, tick 182).
#: [a0] ``timers``: a spectator's timers are the host's ``SHostStartingARound`` messages converted by latency
#: (``max(0.0001, hostTime - myGameTime)``, ES §2.4; mine trace: 22.525 for 22.675, 4.4 for 4.5), while the spectator
#: config has no scheduler (its ``HostStartRound`` adds a ``recorded`` timer that fires at once,
#: ``match.rounds.spectator_round_timer``)
SPECTATOR_IGNORE: tuple[str, ...] = ("player.global_cd", "timers")

#: [a0] ``UnknownsConfig.round_timer_list`` of the configs :func:`main` builds: the game's timer list
GAME_TIMER_LIST = "game"

#: [a0] the Battles-layer (economy and round flow) paths of the canonical view, as :func:`battles_layer_note` lists
#: them (ROADMAP A0: the diff says which of them it compared)
BATTLES_LAYER: tuple[str, ...] = ("player.cash", "player.income", "player.income_mult", "player.income_timer",
                                  "player.lives", "player.global_cd", "round.round", "round.active", "round.window",
                                  "timers", "powers", "sent_queue")

#: [a0] a slot-qualified ``--ignore`` pattern: ``s1:player.cash`` ignores ``player.cash`` on slot 1 only
_SLOT_PATTERN = re.compile(r"^s(\d+):(.+)$")


def split_ignore(ignore: Sequence[str]) -> tuple[list[str], dict[int, list[str]]]:
    """[a0] ``(global patterns, {slot: patterns})``: ``s<N>:<glob>`` applies to slot N only (``--ignore
    's1:player.*'`` for the CPU side of a Practice trace); every other pattern applies to both slots."""
    glob: list[str] = []
    per: dict[int, list[str]] = {}
    for p in ignore:
        m = _SLOT_PATTERN.match(p)
        if m:
            per.setdefault(int(m.group(1)), []).append(m.group(2))
        else:
            glob.append(p)
    return glob, per


def ignore_for_slot(ignore: Sequence[str], slot: int) -> list[str]:
    """[a0] The patterns that apply to ``slot``: the global ones plus its slot-qualified ones (prefix removed)."""
    glob, per = split_ignore(ignore)
    return glob + per.get(slot, [])


def battles_layer_note(ignore: Sequence[str]) -> str:
    """[a0] Which Battles-layer paths (:data:`BATTLES_LAYER`) a diff with ``ignore`` compares, e.g. ``battles layer
    compared: player.cash ... timers powers sent_queue; not compared: ...; slot 1 not compared: ...``. A path counts
    as not compared when an ignore pattern covers it or one of its parents (``trace.view.ignored``); a pattern on a
    sub-field (``timers.*.elapsed``) leaves the path listed as compared."""
    from bloonsim.trace.view import ignored

    glob, per = split_ignore(ignore)
    compared = [p for p in BATTLES_LAYER if not ignored(p, glob)]
    skipped = [p for p in BATTLES_LAYER if ignored(p, glob)]
    out = "battles layer compared: " + (" ".join(compared) if compared else "none")
    if skipped:
        out += "; not compared: " + " ".join(skipped)
    for s in sorted(per):
        only = [p for p in compared if ignored(p, per[s])]
        if only:
            out += f"; slot {s} not compared: " + " ".join(only)
    return out


#: [spectator] printed when a spectating trace runs with ``MatchConfig.spectator`` (the default for such traces)
SPECTATOR_NOTE = ("spectator mode (MatchConfig.spectator): both fields are mirrors; round starts (HostStartRound, from "
                  "the round records), tower reseeds (HostRoundScheduled, SHostStartingARound arrivals), lives "
                  "(SetLives, network event 9) and upgrade RNGs (UpgradeTower.rng_state, network event 17) come from "
                  "the trace instead of the host scheduler / leaks / the upgrade step; cash is synced from the "
                  "recording (SetCash) and never gates a purchase; sends skip the sender-side queue check; the "
                  "owner's collections (CollectAt), empty-region removals (RemoveBloon, mirror-only) and "
                  "FollowPlayer aircraft cursors (SetCursor: from the recorded movement targets in a v4 trace, "
                  "else solved from fire samples) are derived; Track powers apply after the tick; Tower / "
                  "Bloon powers missing from player 0's loadout only count on their tracker (--no-spectator turns it "
                  "off)")


def aircraft_note(tr: Trace, other: Trace | None = None) -> str:
    """Whether the ``aircraft`` section is compared: only when the trace (and ``other``, for ``--against``) records
    aircraft (format v4); v1-v3 traces carry none, so their aircraft are only seen through their shots."""
    missing = [t for t in (tr, other) if t is not None and not t.has_aircraft]
    if not missing:
        return ("aircraft: compared (trace v4 records every aircraft per tick: position, rotation, flight mode, "
                "movement target, weapons; --ignore aircraft skips them)")
    return ("aircraft: NOT compared (" + ", ".join(f"{t.path.name} is version {t.version}" for t in missing)
            + "; aircraft records start with format v4)")


def is_spectating(tr: Trace) -> bool:
    """Whether the trace's match record says it was recorded spectating (Battles TV)."""
    return bool((tr.match or {}).get("spectating"))


def client_local_slot(tr: Trace, sandbox: bool = False) -> int | None:
    """[client] The recording player's slot when the trace is one client's view of an online match
    (``MatchConfig.local_slot``): the match record says not spectating, ``local_slot`` 0 or 1, and the other slot is
    a mirror (``simtype<other>`` 1, ES §1.3; ``online_flag`` when a pre-v5 record has no simtypes). None for an
    offline (Training: both games local), Sandbox or spectating trace. Session P (``btdb_20261021_163615_wattle_resorts
    _Assault_m1``): local_slot 1, simtype0 1 / simtype1 0, online_flag 1 -> 1."""
    m = tr.match or {}
    if sandbox or m.get("spectating"):
        return None
    ls = m.get("local_slot")
    if ls not in (0, 1):
        return None
    st = m.get(f"simtype{1 - int(ls)}")
    if st is not None:
        return int(ls) if int(st) == 1 else None
    return int(ls) if int(m.get("online_flag", 0) or 0) else None


#: [client] paths not compared on the mirror field of a client trace by default (``s<mirror>:`` patterns): its cash
#: and income are the owner's 2 s ``CGameNetTickMessage`` copies (synced by ``SetCash`` at every change, debited by
#: the sim at the purchase and by the game only with the next copy), and a mirror never sets the global power lock
#: (``player.global_cd`` stays 0 while the sim's mirror player counts the opponent's use down)
CLIENT_MIRROR_IGNORE: tuple[str, ...] = ("player.cash", "player.income", "player.global_cd")


def client_ignore(local_slot: int) -> list[str]:
    """[client] :data:`CLIENT_MIRROR_IGNORE` as slot-qualified patterns for the mirror of ``local_slot``."""
    return [f"s{1 - int(local_slot)}:{p}" for p in CLIENT_MIRROR_IGNORE]


#: [client] printed when a client trace runs with ``MatchConfig.local_slot``
CLIENT_NOTE = ("client mode (MatchConfig.local_slot {ls}): field {ls} is the recording player's authoritative field "
               "(cash, income, income timer, lives, sends, powers computed and compared), field {ms} its mirror of the "
               "opponent (SetCash / SetLives / upgrade RNGs / collections / empty regions from the trace, purchases "
               "never cash-gated, leaks cost nothing); the local player's sends enter the mirror's queue in the "
               "purchase tick; {role}")
CLIENT_GUEST = ("guest client (the host is slot {host}): its own round-1 timer, then every round-start timer from the "
                "recorded SHostStartingARound messages (HostRoundScheduled with the converted threshold; AddTimer + "
                "ReSeedTowers), no fail-safe / scheduling of its own; the timers section is compared")
CLIENT_HOST = "host client: the sim's own round scheduler (its timers are the recorded ones)"


def sandbox_offset(frames: Iterable[Frame]) -> int:
    """Tick offset for a trace without rounds: the first frame's income timer counts the ticks run so far
    (``CPlayerGameController::FixedProcess`` adds dt every tick from match start), and the sim's frame after
    ``n`` ticks has ``state.tick == n``, so ``offset = t - n + 1``. Falls back to 1 (trace tick 1 = first tick)."""
    from bloonsim.constants import DT

    for fr in frames:
        it = (fr.player or {}).get("income_timer")
        if it is None or it != it:  # NaN: not recorded for this slot
            continue
        return int(fr.tick - round(float(it) / float(DT)) + 1)
    return 1


def trace_round_start_tick(frames: Iterable[Frame]) -> int | None:
    for fr in frames:
        if fr.round is not None and fr.round["round"] >= 1:
            return fr.tick
    return None


def recorded_tracker_powers(tr: Trace) -> dict[int, list[str]]:
    """[s-powers] The power trackers each slot's first frame records, in tracker order. In Sandbox the profile
    holds every track power (13 trackers in the session S trace), not the three the lobby setup names, so these
    are the sim's Sandbox loadout."""
    out: dict[int, list[str]] = {}
    for fr in tr.frames():
        if fr.slot in (0, 1) and fr.slot not in out:
            out[fr.slot] = [tr.power_name(w["key"]) for w in fr.powers]
        if len(out) == 2:
            break
    return out


def use_power_tracker(ms: Any, ta: I.TimedAction) -> None:
    """[spec-check] A ``tracker_only`` power use (``inputs.MIRROR_CHECKED_POWER_CATEGORIES``): the tracker counts it
    (``tracker.Use``: uses + 1, elapsed 0, as ``match.powers.activate_power``) and nothing fires. Applied before the
    stamped tick's step, so the step's tracker update adds dt as after a real use. No global lock: a mirror never sets
    it (``SPECTATOR_IGNORE``)."""
    from bloonsim.match.powers import tracker

    t = tracker(ms, ta.player, getattr(ta.action, "power", ""))
    if t is not None:
        t.uses += 1
        t.elapsed = 0.0


def underground_test(gd: "GameData", map_name: str, sides: Sequence[str]) -> Callable[[int, int, float], bool]:
    """[spec-heli] ``fn(slot, path_index, distance)``: whether a bloon of that field is underground (default
    UnknownsConfig routes; the record's ``path_index`` is the route's start node, as the sim exports it). Unknown
    routes are above ground."""
    from bloonsim.engine.paths import side_routes
    from bloonsim.unknowns import UnknownsConfig

    unk = UnknownsConfig()
    routes = [side_routes(gd, map_name, sd, unk.link_flag_underground_bit, underground_span=unk.underground_span)
              for sd in sides]

    def fn(slot: int, path_index: int, distance: float) -> bool:
        r = routes[slot].get(int(path_index)) if 0 <= slot < len(routes) else None
        if r is None:
            return False
        return any((lo < distance <= hi) if r.underground_left_open else (lo <= distance < hi)
                   for lo, hi in r.underground)

    return fn


def listed_sim_towers(side: Any) -> list[Any]:
    """The sim towers a frame lists, in order: everything in ``side.towers`` but aircraft (the recorder writes
    CTowerManager's towers only; ``sim_export`` skips aircraft the same way). [fix-tool2] The RNG sync indexes the real
    frame's towers with this list: walking ``side.towers`` itself matched a tower placed after a Heli against the wrong
    entry (mine trace 13411: BananaFarm 950 behind the HeliPilotAircraft at index 4 was never synced)."""
    return [t for t in side.towers.values() if getattr(t, "kind", "tower") != "aircraft"]


def run_diff(frames: Iterable[Frame], names: Callable[[], Names], gd: "GameData", config: "MatchConfig",
             actions: Sequence[I.TimedAction], *, tower_ref: str = I.REF_ORDINAL, offset: int = 0,
             tol: float = 0.0, ignore: Sequence[str] = (), sync_rng: bool = True, max_ticks: int | None = None,
             xform: Xform | None = None, notes: Sequence[str] = (),
             sim_xform: Xform | None = None, label_ignore: Sequence[tuple[str, str]] = (),
             scan: bool = False, round_seed: int | None = None,
             observe: Callable[[int, int, dict[str, Any], dict[str, Any]], None] | None = None) -> DiffReport:
    """Step the sim alongside ``frames`` and stop at the first frame with a difference. ``xform`` maps the real
    frame's coordinates, ``sim_xform`` the sim's (``main`` uses the latter: sim local -> game coordinates).
    ``label_ignore``: (label glob, generic path glob) pairs; a difference is dropped when both match (``--ignore-label``).
    ``scan``: keep comparing to the end and collect the first occurrence of every (slot, generic path, entity types)
    difference in ``DiffReport.scan`` (``--scan``); the first divergence is still reported as usual. ``observe``:
    called with (trace tick, slot, real view, sim view) for every compared frame (``tools/exact_own_field.py``)."""
    from bloonsim.trace.sim_export import SimExporter, sim_frames

    from bloonsim.engine.phases import Phase

    # [mirror-rng] the mirror upgrade RNG is placed by the two-pass step below (step_tick), not reset after the tick
    match, rr = _new_match(config, gd, tower_ref, [a for a in actions if a.late], [])
    ms = match.state
    if round_seed is not None:
        ms.round.round_seed = int(round_seed)  # [trace-seed] kept by the "constant" round-seed model
    ex = SimExporter(gd, dead=match.phase_overrides[Phase.CLEAN_TARGETS])
    rep = DiffReport(diverged=False, offset=offset, notes=list(notes) + [battles_layer_note(ignore)])
    slot_ignore = {s: ignore_for_slot(ignore, s) for s in (0, 1)}  # [a0] ``s<N>:`` patterns apply to slot N only
    queue = sorted((a for a in actions if not a.late), key=lambda a: a.tick)
    qi = 0
    seen_towers: list[set[int]] = [set(), set()]

    def submit_due() -> None:
        nonlocal qi
        while qi < len(queue) and queue[qi].tick <= ms.tick:
            ta = queue[qi]
            if ta.tick < ms.tick:
                rep.notes.append(f"action stamped {ta.tick} submitted late at {ms.tick}: {ta.action}")
            if ta.tracker_only:
                use_power_tracker(ms, ta)
            else:
                match.submit(ta.player, [ta.action], at_tick=ms.tick)
            qi += 1

    def step_tick() -> None:
        """One sim tick. [mirror-rng] A mirror's upgrade sets the tower RNG to the owner's value from the event-17
        message (SOpponentUpgradedATower) at the start of the tick; the trace records only the frame's RNG, i.e. that
        value advanced by every draw the tower made later in the same tick (a Bloonchipper release's spit-out: glacier
        224338 s1 chipper 605 at 5316, 2 draws; a shot: park 170603 18777-19601). The tick runs once with the frame
        value, counts the tower's draws n after it, and when n > 0 runs again from a copy with the value n MINSTD
        steps back, so the in-tick draws read the owner's numbers and the frame RNG comes out exact."""
        nonlocal match, rr, ms, ex, qi
        idx = [j for j in range(qi, len(queue)) if queue[j].tick <= ms.tick
               and getattr(queue[j].action, "rng_state", None) is not None]
        if not idx:
            submit_due()
            match.step()
            return
        import copy

        saved = copy.deepcopy((match, rr, ex), memo={id(gd): gd})
        saved_qi = qi
        submit_due()
        match.step()
        fix: dict[int, int] = {}
        for j in idx:
            ta = queue[j]
            tw = ms.sides[ta.player].towers.get(_resolved_tower_id(rr, ta))
            if tw is None:
                continue
            n = _minstd_distance(int(ta.action.rng_state), int(tw.rng_state))
            if n:
                fix[j] = n
        if not fix:
            return
        match, rr, ex = saved
        ms = match.state
        qi = saved_qi
        for j, n in fix.items():
            ta = queue[j]
            queue[j] = dataclasses.replace(ta, action=dataclasses.replace(
                ta.action, rng_state=_minstd_back(int(ta.action.rng_state), n)))
        submit_due()
        match.step()

    held = I.HeldFrames(config.local_slot)  # [held] frames the game recorded without stepping: the sim holds too
    for t, by_slot in group_ticks(frames):
        target = t - offset + 1 - max(held.feed(fr) for fr in sorted(by_slot.values(), key=lambda f: f.slot))
        if target < 1:
            continue
        if max_ticks is not None and target > max_ticks:
            break
        while ms.tick < target and ms.result is None:
            step_tick()
        if ms.tick != target:
            rep.notes.append(f"sim ended at tick {ms.tick} (result {ms.result}) before trace tick {t}")
            break
        nm = names()
        if sync_rng:
            for s, fr in by_slot.items():
                real_towers = [tw for tw in fr.towers if not tw["removed"]]
                for i, st in enumerate(listed_sim_towers(ms.sides[s])):
                    if st.id in seen_towers[s]:
                        continue
                    seen_towers[s].add(st.id)
                    if i < len(real_towers) and nm.tower(real_towers[i]["type"]) == st.type_name:
                        st.rng_state = int(real_towers[i]["rng"])
        sims = {fr.slot: fr for fr in sim_frames(ex, ms, tuple(sorted(by_slot)))}
        simnames = Names(ex.tower_names, ex.power_names, 0, 1)
        rep.last_tick = t
        for s in sorted(by_slot):
            real_v = canonical(by_slot[s], nm, xform)
            sim_v = canonical(sims[s], simnames, sim_xform)
            rep.frames_compared += 1
            if observe is not None:
                observe(t, s, real_v, sim_v)
            if s not in slot_ignore:
                slot_ignore[s] = ignore_for_slot(ignore, s)
            diffs = [d for d in compare(real_v, sim_v, tol=tol, ignore=slot_ignore[s])
                     if not any(fnmatch.fnmatchcase(d.label or "", lg) and fnmatch.fnmatchcase(d.generic, pg)
                                for lg, pg in label_ignore)]
            if diffs and not rep.diverged:
                rep.diverged, rep.tick, rep.sim_tick, rep.slot, rep.differences = True, t, ms.tick, s, diffs
                if not scan:
                    break
            if scan:
                for d in diffs:
                    types = tuple(_TYPE_RE.findall(d.label or "")) if not d.generic.endswith(".length") else ()
                    key = (s, d.generic, types)
                    e = rep.scan.get(key)
                    if e is None:
                        rep.scan[key] = ScanEntry(t, s, d)
                    else:
                        e.count += 1
                        e.last = t
        if rep.diverged and not scan:
            break
    for res in ms.action_results:
        if not res.accepted:
            rep.rejected.append(f"tick {res.tick} player {res.player} {res.action}: {res.reason.value if res.reason else '?'}"
                                + (f" {res.info}" if res.info else ""))
    rep.unimplemented = sorted(ms.reported.get("unimplemented", set()))
    return rep


def diff_traces(a: Trace, b: Trace, *, offset: int = 0, tol: float = 0.0, ignore: Sequence[str] = (),
                xform: Xform | None = None) -> DiffReport:
    """Trace vs trace: frame tick t of ``a`` against tick ``t - offset`` of ``b``."""
    rep = DiffReport(diverged=False, offset=offset, notes=[aircraft_note(a, b), battles_layer_note(ignore)])
    bi = group_ticks(b.frames())
    buf: dict[int, dict[int, Frame]] = {}
    for t, by_slot in group_ticks(a.frames()):
        want = t - offset
        while want not in buf:
            nxt = next(bi, None)
            if nxt is None:
                break
            if nxt[0] <= want:
                buf[nxt[0]] = nxt[1]
            else:
                buf[nxt[0]] = nxt[1]
                break
        other = buf.get(want)
        for k in [k for k in buf if k < want]:
            del buf[k]
        if other is None:
            continue
        rep.last_tick = t
        for s in sorted(set(by_slot) & set(other)):
            diffs = list(compare(canonical(by_slot[s], Names.of_trace(a), xform),
                                 canonical(other[s], Names.of_trace(b)), tol=tol, ignore=ignore_for_slot(ignore, s)))
            rep.frames_compared += 1
            if diffs:
                rep.diverged, rep.tick, rep.sim_tick, rep.slot, rep.differences = True, t, want, s, diffs
                return rep
    return rep


# ------------------------------------------------------------------------------------------------------------------
def _rects(match_rec: dict[str, Any]) -> list[tuple[float, float, float, float]]:
    return [tuple(float(match_rec.get(f"rect{s}_{c}", float("nan"))) for c in "abcd") for s in (0, 1)]


def rect_usable(match_rec: dict[str, Any] | None) -> bool:
    """Both CMap rects are proper boxes (x0 < x1, y0 < y1)."""
    if not match_rec:
        return False
    return all(b > a and d > c for a, b, c, d in _rects(match_rec))


def rect_xform(match_rec: dict[str, Any]) -> Xform:
    """Map game (screen) coordinates to the sim's side-local 240x320 through the CMap rect of each field.

    The rect (CMap+0x68, ``rect{slot}_{a,b,c,d}``) is ``(x0, x1, y0, y1)``: a real 512x384 trace records
    (16, 256, 0, 320) and (256, 496, 0, 320), two 240x320 fields, and the bloon-path fit (``bloonsim.trace.setup``)
    finds the game - map offset of the right field to be exactly ``(rect1_a, rect1_c) = (256, 0)`` (99.7 % of the
    samples within 1 px). Identity when the rect is degenerate."""
    rects = _rects(match_rec)

    def xf(slot: int, x: float, y: float) -> tuple[float, float]:
        a, b, c, d = rects[slot]
        if not (b > a and d > c):
            return x, y
        return (x - a) * 240.0 / (b - a), (y - c) * 320.0 / (d - c)

    return xf


def rect_inverse_xform(match_rec: dict[str, Any]) -> Xform:
    """The inverse of :func:`rect_xform`, rounded to float32: sim side-local -> game (screen) coordinates.

    The game keeps positions in screen coordinates (the right field's path points are offset by 256), so a recorded
    x near 257 carries float32 resolution 3e-5 while the same point in local units (~1) would carry 1e-7. Comparing
    in the game's coordinates (sim mapped forward) makes the relative tolerance act on the magnitude the game
    actually computes with. Identity when the rect is degenerate."""
    from bloonsim.f32 import f32

    rects = _rects(match_rec)

    def xf(slot: int, x: float, y: float) -> tuple[float, float]:
        a, b, c, d = rects[slot]
        if not (b > a and d > c):
            return x, y
        return f32(f32(x * f32((b - a) / 240.0)) + f32(a)), f32(f32(y * f32((d - c) / 320.0)) + f32(c))

    return xf


def print_info(tr: Trace, gd: "GameData | None" = None) -> int:
    """Header, match record, notes, frame counts / tick ranges per slot, rounds and entity maxima."""
    per: dict[int, dict[str, Any]] = {}
    for fr in tr.frames():
        d = per.setdefault(fr.slot, {"frames": 0, "first": fr.tick, "last": fr.tick, "round": 0, "bloons": 0,
                                     "towers": 0, "tasks": 0, "aircraft": 0})
        d["frames"] += 1
        d["aircraft"] = max(d["aircraft"], len(fr.aircraft or ()))
        d["last"] = fr.tick
        d["round"] = max(d["round"], fr.round["round"] if fr.round else 0)
        d["bloons"] = max(d["bloons"], len(fr.bloons))
        d["towers"] = max(d["towers"], len(fr.towers))
        d["tasks"] = max(d["tasks"], len(fr.tasks))
    h = {k: v for k, v in tr.header.items() if k != "records"}
    print("header:", h)
    print("match record:", tr.match)
    for n in tr.notes:
        print("note:", n)
    nm = Names.of_trace(tr)
    print(f"tower names: {len(nm.towers)} (mode {nm.tower_mode}); power names: {len(nm.powers)} "
          f"(mode {nm.power_mode}); classes: {len(tr.classes)}")
    for s, d in sorted(per.items()):
        print(f"slot {s}: {d['frames']} frames, ticks {d['first']}..{d['last']}, max round {d['round']}, "
              f"max bloons {d['bloons']}, towers {d['towers']}, tasks {d['tasks']}"
              + (f", aircraft {d['aircraft']}" if tr.has_aircraft else ""))
    print(aircraft_note(tr))
    from bloonsim.trace.setup import describe, setup_dict, trace_setup

    for s in (0, 1):
        r = tr.setup(s)
        print(f"setup record slot {s}:", setup_dict(r) if r else "none (trace version 1)")
    if gd is not None:
        for line in describe(trace_setup(tr, gd)):
            print("setup:", line)
    return 0


def _rules_powers(powers: list[str], gd: "GameData", slot: int, notes: list[str]) -> list[str]:
    """Recorded / inferred powers made legal for the composed rules (forced powers win; banned, unknown and surplus
    powers are dropped, with a note). CLI ``--powersN`` values are passed through unchanged."""
    r = gd.rules
    if r.forced_powers:
        if powers and set(powers) != set(r.forced_powers):
            notes.append(f"slot {slot}: powers {powers} replaced by the forced powers of {r.ruleset}")
        return list(r.forced_powers) if powers else []
    out = [p for p in powers if p in gd.powers and p not in r.banned_powers]
    if r.maximum_powers > 0 and len(out) > r.maximum_powers:
        out = out[: r.maximum_powers]
    if out != powers:
        notes.append(f"slot {slot}: powers {powers} -> {out} (rules of {r.mode}/{r.ruleset})")
    return out


def _split(s: str | None) -> list[str] | None:
    return None if s is None else [x for x in s.split(",") if x]


def main(argv: Sequence[str] | None = None) -> int:
    """The command line (module docstring). Exit code 0 = no divergence, 1 = divergence, 2 = usage / input error."""
    return _main(argv)[0]


def run(argv: Sequence[str]) -> DiffReport:
    """[a0] :func:`main` for tests: the same arguments, the report printed as by the command line and returned
    (``--info`` / ``--derive-only`` / usage errors raise ``ValueError``)."""
    code, rep = _main(argv)
    if rep is None:
        raise ValueError(f"bloonsim.trace.diff {list(argv)!r}: no report (exit code {code})")
    return rep


def _main(argv: Sequence[str] | None = None) -> tuple[int, DiffReport | None]:
    ap = argparse.ArgumentParser(prog="bloonsim.trace.diff", description=__doc__.split("\n")[0])
    ap.add_argument("trace")
    ap.add_argument("--against", help="compare with a second trace instead of the simulator")
    ap.add_argument("--map", help="map name (LevelDefinitions directory, e.g. park; default: recorded in the trace, "
                                  "or fitted from bloon positions for version-1 traces)")
    ap.add_argument("--map-sides", default=None, help="field side of slot 0,1 (default: recorded / fitted, else "
                                                      "left,right)")
    ap.add_argument("--mode", default=None, help="default: recorded game mode")
    ap.add_argument("--ruleset", default=None, help="default: the ruleset matching the recorded rule names")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--round-seed", default="auto",
                    help="the round-factory seed (not in a trace): 'auto' solves it from the Cobra bloon adjustments "
                         "when a loadout has a Cobra (trace.round_seed), 'sim' keeps the simulator's draw, or a number")
    for i in (0, 1):
        ap.add_argument(f"--loadout{i}", help="comma-separated tower TypeNames (default: recorded, else inferred)")
        ap.add_argument(f"--powers{i}", help="comma-separated power TypeNames (default: recorded, else inferred)")
    ap.add_argument("--actions", help="timed-actions JSON or bloonsim replay (default: derived from the trace)")
    ap.add_argument("--derive-only", metavar="OUT_JSON", help="write the derived actions and exit")
    ap.add_argument("--send-latency-ticks", type=int, default=1)
    ap.add_argument("--tick-offset", default="auto")
    ap.add_argument("--tol", type=float, default=1e-5, help="relative tolerance for floats (0 = exact)")
    ap.add_argument("--ignore", action="append", default=[],
                    help="glob on generic paths, e.g. 'bloons.*.popped'; 's1:player.cash' = slot 1 only")
    ap.add_argument("--ignore-label", action="append", default=[], metavar="LABELGLOB::PATHGLOB",
                    help="ignore a field only on entities whose label matches, e.g. "
                         "'tower #* (BananaFarm*::towers.*.rng'")
    ap.add_argument("--scan", action="store_true",
                    help="do not stop at the first divergence: run to the end and list the first occurrence of every "
                         "distinct (slot, field, entity types) difference")
    ap.add_argument("--pos-tol", type=float, default=None,
                    help="absolute tolerance floor for x/y/px/py (default: view.POS_ABS_TOL, 4 float32 ulps of 512)")
    ap.add_argument("--coords", choices=("auto", "raw", "rect"), default="auto",
                    help="auto (default): rect when the trace has both field rects, else raw")
    ap.add_argument("--no-sync-rng", action="store_true")
    ap.add_argument("--keep-spectator-fields", action="store_true",
                    help="compare SPECTATOR_IGNORE (player.global_cd, timers) even in a spectating trace")
    ap.add_argument("--no-spectator", action="store_true",
                    help="run a spectating trace with authoritative fields (the sim's own round scheduler, reseeds "
                         "and lives) instead of MatchConfig.spectator")
    ap.add_argument("--max-ticks", type=int)
    ap.add_argument("--show", type=int, default=20)
    ap.add_argument("--info", action="store_true", help="print a summary of the trace and exit")
    a = ap.parse_args(argv)

    tr = Trace.open(a.trace)
    if a.pos_tol is not None:
        from bloonsim.trace import view as _view

        _view.POS_ABS_TOL = float(a.pos_tol)
    if a.info:
        from bloonsim.data.gamedata import load_game_data

        try:
            gd_info = load_game_data()
        except Exception as e:  # game data missing: print what the trace itself says
            print(f"(game data not loaded: {e})")
            gd_info = None
        return print_info(tr, gd_info), None
    first = next(iter(tr.records()), None)
    if first is None:
        print("empty trace")
        return 2, None
    use_rect = a.coords == "rect" or (a.coords == "auto" and rect_usable(tr.match))
    xform = rect_xform(tr.match) if (use_rect and tr.match) else None
    if a.against:
        off = 0 if a.tick_offset == "auto" else int(a.tick_offset)
        rep = diff_traces(tr, Trace.open(a.against), offset=off, tol=a.tol, ignore=a.ignore, xform=xform)
        print(rep.format(a.show))
        return (1 if rep.diverged else 0), rep

    from bloonsim.constants import DEFAULT_MODE, DEFAULT_RULESET
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.trace.setup import describe, trace_setup

    st = trace_setup(tr, load_game_data(), fit_map=not a.map)
    map_name = a.map or st.map_name
    if not map_name:
        print("no map recorded and none could be fitted from bloon positions: pass --map")
        for line in describe(st):
            print("setup:", line)
        return 2, None
    mode = a.mode or st.mode or DEFAULT_MODE
    ruleset = a.ruleset or st.ruleset or DEFAULT_RULESET
    gd = load_game_data(None, mode, ruleset)
    loadouts = []
    adapt_notes: list[str] = []
    sandbox = mode == "Sandbox"
    tracked = recorded_tracker_powers(tr) if sandbox else {}
    for i in (0, 1):
        t = _split(getattr(a, f"loadout{i}")) or st.towers[i] or ["DartMonkey"]
        p = _split(getattr(a, f"powers{i}"))
        if p is None and tracked.get(i):
            # [s-powers] the Sandbox profile's trackers (every track power), not the lobby's three: the sim needs
            # them in the loadout to accept the uses derived from the frames (inputs._SandboxPowers)
            p = [x for x in tracked[i] if x in gd.powers]
            adapt_notes.append(f"slot {i}: Sandbox powers = the {len(p)} recorded trackers (setup named "
                               f"{list(st.powers[i])})")
        elif p is None:
            p = _rules_powers(list(st.powers[i]), gd, i, adapt_notes)
        loadouts.append(Loadout(tuple(t), tuple(p)))
    sides = tuple(a.map_sides.split(",")) if a.map_sides else st.map_sides
    # the lobby's random-roll 4th tower: from the recorded setup (trace.setup.lottery_from_loadouts); a CLI loadout
    # longer than SelectableTowerCount asks for it too (validate_config rejects it unless CanRollLottery)
    lottery = st.lottery_tower if not (a.loadout0 or a.loadout1) else any(
        len(lo.towers) > gd.rules.selectable_tower_count for lo in loadouts)
    spectator = st.spectating and not a.no_spectator
    client_slot = client_local_slot(tr, sandbox) if not spectator else None  # [client]
    from bloonsim.unknowns import UnknownsConfig

    # [a0] the game's round-start timer list (AddTimer drop, erase in the next pass): the trace's timers are compared
    config = MatchConfig(map_name=map_name, loadouts=(loadouts[0], loadouts[1]), seed=a.seed,
                         map_sides=sides, mode=mode, ruleset=ruleset, sandbox=sandbox, lottery_tower=lottery,
                         spectator=spectator, local_slot=client_slot, hand_aim="off",  # [dec-aim] recorded aims only
                         unknowns=UnknownsConfig(round_timer_list=GAME_TIMER_LIST),
                         # [client-rc] a host client: the guest's completions come from the recorded timers
                         recorded_opponent_rounds=(client_slot is not None
                                                   and int(client_slot) == int(UnknownsConfig().host_slot)))
    ignore = list(a.ignore)
    if sandbox:
        # [sandbox] MatchConfig.sandbox does not model the Sandbox HUD's cash top-up (CSandboxHud::Process
        # @0x10035a266: +300000 whenever cash < 300000) nor the Sandbox power trackers: not compared
        ignore += [p for p in SANDBOX_IGNORE if p not in ignore]
    if client_slot is not None and not a.keep_spectator_fields:
        ignore += [p for p in client_ignore(client_slot) if p not in ignore]
    notes = [f"setup: {line}" for line in describe(st)]
    notes.append(f"using map {map_name} sides {','.join(sides)}, mode {mode}, ruleset {ruleset}, coords "
                 f"{'rect' if xform else 'raw'}")
    notes.append(f"loadouts: {loadouts[0]} | {loadouts[1]}")
    notes += adapt_notes
    if sandbox:
        notes.append(f"sandbox: not compared {', '.join(SANDBOX_IGNORE)}")
    if is_spectating(tr) and not a.keep_spectator_fields:
        ignore += [p for p in SPECTATOR_IGNORE if p not in ignore]
        notes.append(f"spectating trace (both fields are mirrors): not compared {', '.join(SPECTATOR_IGNORE)} "
                     "(a mirror never sets the global power lock; its round-start timers are the host's messages "
                     "converted by latency; --keep-spectator-fields compares them)")
    notes.append(aircraft_note(tr))
    if spectator:
        notes.append(SPECTATOR_NOTE)
    elif st.spectating:
        notes.append("spectating trace run with authoritative fields (--no-spectator): the sim's own round scheduler, "
                     "tower reseeds and lives")
    if client_slot is not None:
        host = int(config.unknowns.host_slot)
        notes.append(CLIENT_NOTE.format(ls=client_slot, ms=1 - client_slot,
                                        role=CLIENT_GUEST.format(host=host) if client_slot != host else CLIENT_HOST))
        if not a.keep_spectator_fields:
            notes.append(f"client mirror (slot {1 - client_slot}): not compared {', '.join(CLIENT_MIRROR_IGNORE)} "
                         "(the owner's net-tick copies and a lock a mirror never sets; --keep-spectator-fields "
                         "compares them)")
    if a.tick_offset == "auto" and sandbox:
        offset = sandbox_offset(tr.frames())
        notes.append(f"auto offset (sandbox, no rounds): from the first frame's income timer -> {offset}")
    elif a.tick_offset == "auto":
        rt = trace_round_start_tick(tr.frames(0))
        # [spectator] a spectator's round 1 is its own StartGame timer (InitialRoundDelay), as on an authoritative
        # client: align on the scheduler's round 1 (the spectator config has no scheduler); [client] a guest's too
        sst = sim_round_start_tick(dataclasses.replace(config, spectator=False, local_slot=None), gd)
        offset = (rt - sst) if (rt is not None and sst is not None) else 0
        notes.append(f"auto offset: trace round 1 at frame {rt}, sim at frame {sst}")
    else:
        offset = int(a.tick_offset)
    if a.actions:
        actions, ref = I.load(a.actions)
    else:
        actions, dnotes = I.derive_actions(tr.frames(), lambda: Names.of_trace(tr), gd, tick_offset=offset,
                                           send_latency_ticks=a.send_latency_ticks,
                                           loadouts=(loadouts[0].towers, loadouts[1].towers), sandbox=sandbox,
                                           xform=xform, classes=lambda: tr.classes,
                                           local_slot=(tr.match or {}).get("local_slot"), spectator=spectator,
                                           underground=underground_test(gd, map_name, sides) if spectator else None,
                                           client=client_slot is not None, host_slot=int(config.unknowns.host_slot))
        ref = I.REF_ORDINAL
        notes += dnotes
        if a.derive_only:
            I.save(a.derive_only, actions, ref, dnotes)
            print(f"wrote {len(actions)} actions to {a.derive_only}")
            return 0, None
    notes.append(f"{len(actions)} input actions ({ref})")
    label_ignore = []
    for spec in a.ignore_label:
        if "::" not in spec:
            print(f"--ignore-label {spec!r}: expected LABELGLOB::PATHGLOB")
            return 2, None
        lg, pg = spec.split("::", 1)
        label_ignore.append((lg, pg))
    round_seed: int | None = None
    if a.round_seed == "auto":
        # [trace-seed] a trace does not hold the round-factory seed; a Cobra's bloon adjustments read it
        if any("CobraMonkey" in lo.towers for lo in loadouts):
            from bloonsim.trace.round_seed import solve_from_trace

            round_seed, seed_note = solve_from_trace(config, gd, actions, tr.frames, offset=offset, tower_ref=ref,
                                                     max_ticks=a.max_ticks)
            notes.append(seed_note)
    elif a.round_seed != "sim":
        round_seed = int(a.round_seed)
        notes.append(f"round seed {round_seed} (--round-seed)")
    rep = run_diff(tr.frames(), lambda: Names.of_trace(tr), gd, config, actions, tower_ref=ref, offset=offset,
                   tol=a.tol, ignore=ignore, sync_rng=not a.no_sync_rng, max_ticks=a.max_ticks, xform=None,
                   notes=notes, sim_xform=rect_inverse_xform(tr.match) if xform else None,
                   label_ignore=label_ignore, scan=a.scan, round_seed=round_seed)
    print(rep.format(a.show))
    return (1 if rep.diverged else 0), rep


if __name__ == "__main__":
    sys.exit(main())
