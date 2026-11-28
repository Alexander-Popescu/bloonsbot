"""Timed player inputs ``(tick, player, action)``: derived from a trace, or loaded from JSON / a replay.

This is the hand-off format shared with ``bloonsim/replay/`` (Battles TV replay converter)::

    {"format": "bloonsim-timed-actions", "version": 1,
     "tower_ref": "placement_ordinal",          # or "sim_id"
     "actions": [{"tick": 120, "player": 0, "type": "PlaceTower", "args": {"tower": "DartMonkey", "x": 60, "y": 90}},
                 {"tick": 300, "player": 0, "type": "UpgradeTower", "args": {"tower_id": -1, "path": 0}}, ...],
     "notes": ["..."]}

* ``tick`` is the sim stamp (``Match.submit(at_tick=tick)``): the action applies during the step that starts at
  ``state.tick == tick``, so its effect is first visible in the frame of tick ``tick`` (trace semantics).
* ``player`` is the acting player (= engine slot of their own field).
* With ``tower_ref = "placement_ordinal"``, tower ids in actions are ``-(k + 1)`` for the player's k-th placed
  tower (0-based, in PlaceTower order); the diff resolves them to sim tower ids as placements are accepted.
  ``"sim_id"`` means real sim tower ids (e.g. a bloonsim replay log).

:func:`derive_actions` recovers the inputs from consecutive frames of a trace (see its docstring for limits).
"""

from __future__ import annotations

import dataclasses
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Iterable

from bloonsim.constants import STATUS_FLAGS
from bloonsim.match import actions as A
from bloonsim.rng import minstd_next
from bloonsim.trace import format as F
from bloonsim.trace.reader import Frame
from bloonsim.trace.view import MODE_BY_FLAG, Names, bloon_name

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData

FORMAT = "bloonsim-timed-actions"
VERSION = 1
REF_ORDINAL = "placement_ordinal"
REF_SIM_ID = "sim_id"

_ACTIONS = {c.__name__: c for c in A.ACTION_TYPES}


@dataclass(frozen=True)
class TimedAction:
    tick: int
    player: int
    action: A.Action
    #: [spectator] applied after the tick's phases (``trace.diff`` runs it in END_CHECK) instead of at APPLY_ACTIONS:
    #: a mirror handles some network events after ``CGame::Process`` (:data:`MIRROR_LATE_POWER_CATEGORIES`)
    late: bool = False
    #: [spectator] an ``ActivatePower`` whose power does nothing on the mirror: ``trace.diff`` only counts the use on
    #: the power's tracker (uses + 1, elapsed 0) and fires no tasks (:data:`MIRROR_CHECKED_POWER_CATEGORIES`)
    tracker_only: bool = False
    #: [spectator] an ``UpgradeTower`` whose ``rng_state`` is the tower's RNG at the END of the tick (the tower also
    #: fired in that tick): ``trace.diff`` sets it again after the tick's phases, so the draws made after the upgrade are
    #: not applied twice (park trace 18777-19601). The upgrade itself stays at APPLY_ACTIONS (park 1463).
    rng_after: bool = False
    #: [recv-tick] a replay record's input that acts on the OTHER player's field (``SendBloons``, a cross-field
    #: ``ActivatePower``): its relay time read on the receiver's game clock (``replay.record`` v7); ``tick`` stays the
    #: sender's stamp. None: not a cross-field input, or an older record.
    tick_recv: int | None = None


def due_tick(ta: TimedAction, send_lag: int = 0, send_rtt: int | None = None) -> int:
    """[send-lag] / [recv-tick] The tick a replayed recorded input is played at: an input with ``tick_recv`` (a replay
    record's cross-field input, v7) at ``tick_recv + send_rtt`` when ``send_rtt`` is not None; otherwise a
    ``SendBloons`` at ``tick + send_lag``; everything else at ``tick``."""
    if send_rtt is not None and ta.tick_recv is not None:
        return int(ta.tick_recv) + int(send_rtt)
    if send_lag and isinstance(ta.action, A.SendBloons):
        return int(ta.tick) + int(send_lag)
    return int(ta.tick)


#: [draw] two frames whose wall_ns differ by less than this were written in one CApp::DrawView (a frame step is
#: 16.7 ms; such pairs are < 1 ms apart)
SAME_FRAME_NS = 4_000_000


#: [hold-cmd] A replay record's Dartling aims (event 26) and Heli Pilot movement targets (event 27) are played as
#: recorded, each held until the next one, as the game applies them: the receiver's
#: ``CNetworkGameController::HandleEvent<26>`` @0x10021d2a6 calls ``CTowerManager::SetManualTargetPositions``
#: @0x10016e1be (every ManualPassive tower: +0x264 / +0x268 = tower position + offset, facing set at once) and
#: ``HandleEvent<27>`` @0x10021d366 calls ``CAircraft::SetMovementTarget`` @0x10029fe76 (+0x380 = pad position +
#: offset); nothing moves the stored point until the next event. The sender sends the latest point on a timer when it
#: changed: event 26 from ``CTowerManager::Process`` @0x10016de4c (+0xd0 counts down from +0xcc =
#: ``settings.network.manual_targeting_sync_interval``, default 0.2 s), event 27 from ``CAircraft::NetworkTick``
#: @0x10029febc (the tower's 0.5 s timer, ``CBaseTower::Process`` @0x1002b2658 +0x104).


def ordinal_ref(k: int) -> int:
    """Tower reference for the player's k-th placement (0-based)."""
    return -(k + 1)


def ref_ordinal(tower_id: int) -> int | None:
    return -tower_id - 1 if OPP_REF_BASE < tower_id < 0 else None


#: [sub-ids] tower refs at or below this are sub-towers named by the recording's own id (``replay.mapping``: an
#: Engineer sentry's targeting), resolved by the player against its own sub-towers in creation order
SUBTOWER_REF_BASE = -(1 << 30)
#: [opp-ref] (replay records v8) a power's ``target_tower_id`` in (SUBTOWER_REF_BASE, OPP_REF_BASE] names the OPPONENT's
#: k-th placement (``OPP_REF_BASE - k``): a TargetTower power acting on the opponent (Knock Out) picks his tower
OPP_REF_BASE = -(1 << 29)


def opp_ordinal_ref(k: int) -> int:
    """[opp-ref] Tower reference for the OPPONENT's k-th placement (0-based)."""
    return OPP_REF_BASE - int(k)


def ref_opp_ordinal(tower_id: Any) -> int | None:
    """[opp-ref] The opponent's placement ordinal of an :func:`opp_ordinal_ref`, else None."""
    if isinstance(tower_id, int) and not isinstance(tower_id, bool) and SUBTOWER_REF_BASE < tower_id <= OPP_REF_BASE:
        return OPP_REF_BASE - tower_id
    return None


def subtower_ref(raw_id: int) -> int:
    """Tower reference for a sub-tower the recording names by its own (game) id ``raw_id`` >= 0."""
    return SUBTOWER_REF_BASE - int(raw_id)


def ref_subtower(tower_id: int) -> int | None:
    """The recorded sub-tower id of a :func:`subtower_ref`, else None."""
    return SUBTOWER_REF_BASE - tower_id if isinstance(tower_id, int) and tower_id <= SUBTOWER_REF_BASE else None


def to_json(actions: Iterable[TimedAction], tower_ref: str = REF_ORDINAL, notes: Iterable[str] = ()) -> dict:
    out = []
    for ta in actions:
        args = {f.name: _plain(getattr(ta.action, f.name)) for f in dataclasses.fields(ta.action)}
        e = {"tick": ta.tick, "player": ta.player, "type": type(ta.action).__name__, "args": args}
        if ta.tick_recv is not None:
            e["tick_recv"] = int(ta.tick_recv)
        if ta.late:
            e["late"] = True
        if ta.tracker_only:
            e["tracker_only"] = True
        if ta.rng_after:
            e["rng_after"] = True
        out.append(e)
    return {"format": FORMAT, "version": VERSION, "tower_ref": tower_ref, "actions": out, "notes": list(notes)}


def _plain(v: Any) -> Any:
    return list(v) if isinstance(v, tuple) else v


def from_json(d: dict) -> tuple[list[TimedAction], str]:
    if d.get("format") != FORMAT:
        raise ValueError("not a bloonsim timed-actions file")
    out = []
    for e in d["actions"]:
        cls = _ACTIONS.get(e["type"])
        if cls is None:
            raise ValueError(f"unknown action type {e['type']!r}")
        args = {k: tuple(v) if isinstance(v, list) else v for k, v in e.get("args", {}).items()}
        tr = e.get("tick_recv")
        out.append(TimedAction(int(e["tick"]), int(e["player"]), cls(**args), bool(e.get("late", False)),
                               bool(e.get("tracker_only", False)), bool(e.get("rng_after", False)),
                               None if tr is None else int(tr)))
    return out, str(d.get("tower_ref", REF_ORDINAL))


def save(path: str | Path, actions: Iterable[TimedAction], tower_ref: str = REF_ORDINAL,
         notes: Iterable[str] = ()) -> None:
    Path(path).write_text(json.dumps(to_json(actions, tower_ref, notes), indent=1), encoding="utf-8")


def load(path: str | Path) -> tuple[list[TimedAction], str]:
    """Timed-actions JSON, or a ``bloonsim-replay`` log (sim tower ids)."""
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    if d.get("format") == "bloonsim-replay":
        from bloonsim.players.replay import ReplayLog

        log = ReplayLog.from_json(d)
        return [TimedAction(sa.tick, sa.player, sa.action) for sa in log.actions], REF_SIM_ID
    return from_json(d)


# ------------------------------------------------------------------------------------------------------------------
@dataclass
class _TowerTrack:
    ref: int | None  # ordinal ref, None for towers not placed by the player (sub-towers, power towers)
    ul0: int
    ul1: int
    target_mode: int
    seq: list[int] = dataclasses.field(default_factory=list)  # upgrade purchase sequence (paths)
    rng: int | None = None  # tower RNG in the previous frame
    shots: dict[int, int] = dataclasses.field(default_factory=dict)  # non-manual weapon slot -> shot count
    aim: tuple[float, float] | None = None  # [tv2-mortar] target point the sim holds (game coordinates)
    balance: float | None = None  # [s-bank] the bank weapon's recorded balance in the previous frame (trace v5)
    hand: int = 0  # [hand-derive] the recorded hand (CBaseTower+0x33e: 0 right, the default; 1 left)


def _has_task(tasks: Iterable[Any], name: str) -> bool:
    for t in tasks or ():
        if getattr(t, "type", None) == name or _has_task(getattr(t, "children", ()), name):
            return True
    return False


def _sacrifices(gd: "GameData | None", tname: str, seq: list[int]) -> bool:
    """Whether the tower bought at ``seq`` has a Sacrifice task (Temple of the Monkey God: ``CSacrificeTask::FireAt``
    @0x100484556 removes the towers in range when the upgrade is bought; they vanish without a sale)."""
    if gd is None or tname not in gd.towers:
        return False
    try:
        rt = gd.resolved(tname, tuple(seq))
    except Exception:  # noqa: BLE001 - an illegal sequence: not a temple
        return False
    return any(w is not None and _has_task(w.tasks, "Sacrifice") for w in rt.weapons)


#: [every-send] relative interval tolerance of the (bloon, interval) fallback of :func:`_find_send`
SEND_INTERVAL_RTOL = 0.02


def _find_send(gd: "GameData | None", bloon: str, count: int, interval: float) -> str:
    """The BloonSetDef of a sent wave: (bloon, quantity == count), nearest interval. [every-send] A wave whose queue
    ``count`` already dropped (it starts spawning before the first frame that shows it: a subsampled trace,
    ``BTDB_TRACE_EVERY`` > 1; PinkGroup1, 3 Pinks 0.05 s apart, read as 2) falls back to (bloon, quantity > count,
    interval within :data:`SEND_INTERVAL_RTOL`): every interval is unique per bloon in ``gd.sends`` (6.24, all
    rulesets: tests/trace/test_subsampled_inputs.py). Else ``?{bloon}x{count}@{interval}``."""
    if gd is not None:
        best, err = None, 1e9
        sends = list(gd.sends.values() if isinstance(gd.sends, dict) else gd.sends)
        for s in sends:
            if s.bloon == bloon and int(s.quantity) == int(count):
                e = abs(float(s.interval) - float(interval))
                if e < err:
                    best, err = s.name, e
        if best is not None:
            return best
        for s in sends:
            if s.bloon == bloon and int(s.quantity) > int(count):
                e = abs(float(s.interval) - float(interval))
                if e <= SEND_INTERVAL_RTOL * max(float(s.interval), 1e-9) and e < err:
                    best, err = s.name, e
        if best is not None:
            return best
    return f"?{bloon}x{count}@{interval:g}"


#: [client-rc] thresholds of the host's round timers that follow a guest round-complete message:
#: ``NEXT_ROUND_AFTER_GUEST_COMPLETE_S`` (the message's own timer) and ``NEXT_ROUND_BOTH_COMPLETE_HOST_LAST_S`` (the
#: host completing after the guest's message arrived, whose own 4.0 s timer ``AddTimer`` may have dropped)
_RC_GUEST_S = 4.0
_RC_HOST_LAST_S = 2.0


def _opponent_completions(fr: Frame, seen: set[int], emit: Callable[[int, int], None]) -> None:
    """[client-rc] A host client's frame: a round timer added in this frame (``elapsed`` at most one tick) with the
    guest-complete threshold 4.0 s is the guest's ``SOpponentRoundComplete`` for round ``timer.round - 1`` arriving
    in this tick; a new 2.0 s timer (the host completing second) with no 4.0 s one seen for that round means the
    message arrived earlier and its timer was dropped by ``AddTimer`` (it would have been listed otherwise): the
    completion is emitted in this tick, before the host's own round-end check. Riverside trace 172851: (6, 4.0) at
    6350; (3, 2.0) at 2814."""
    from bloonsim.constants import DT

    for tm in fr.timers or ():
        try:
            r, thr, el = int(tm.get("round")), float(tm.get("threshold")), float(tm.get("elapsed"))
        except (TypeError, ValueError):
            continue
        if el > 1.5 * float(DT) or r - 1 in seen:
            continue
        if abs(thr - _RC_GUEST_S) < 1e-6 or abs(thr - _RC_HOST_LAST_S) < 1e-6:
            seen.add(r - 1)
            emit(int(fr.tick), r - 1)


class HeldFrames:
    """[held] Frames the game recorded without processing the match: after round 1 started, a frame of the reference
    slot (the recording client's own field; slot 0 when there is none) whose ``clock`` (the game time) equals its
    previous frame's (``CGame`` did not step: swan_lake trace 031458 t39724-, the match held with ``over1`` set and
    the clock at 662.0500 for every frame, while the trace tick runs on). ``feed`` returns the held frames so far (the
    reference frame of the tick included): frame ``t`` is sim tick ``t - offset + 1 - lag`` (``trace.diff.run_diff``)
    and an input seen in it is stamped ``t - tick_offset - lag`` (:func:`derive_actions`). Only the reference slot
    counts: a mirror's clock is not the local game's."""

    def __init__(self, ref_slot: int | None) -> None:
        self.ref = int(ref_slot) if ref_slot in (0, 1) else 0
        self.clock: float | None = None
        self.ticks: list[int] = []  # the held frame ticks, ascending

    @property
    def lag(self) -> int:
        return len(self.ticks)

    def feed(self, fr: Frame) -> int:
        if fr.slot == self.ref:
            c = fr.frame.get("clock")
            started = fr.round is not None and int(fr.round.get("round") or 0) >= 1
            if started and c is not None and self.clock == c:
                self.ticks.append(int(fr.tick))
            if c is not None:
                self.clock = c
        return self.lag

    def lag_at(self, tick: int) -> int:
        """The held frames at or before trace tick ``tick`` (an input derived after the frame pass keeps its tick's)."""
        import bisect

        return bisect.bisect_right(self.ticks, int(tick))

    def stamp_lag(self, tick: int) -> int:
        """What an input seen in frame ``tick`` subtracts from ``tick - tick_offset``: the held frames up to it; an
        input seen in a held frame (a network message handled while the match is held) acts before the next step,
        one less."""
        import bisect

        i = bisect.bisect_right(self.ticks, int(tick))
        return i - 1 if i and self.ticks[i - 1] == int(tick) else i


def derive_actions(frames: Iterable[Frame], names: Names | Any, gd: "GameData | None" = None, *,
                   tick_offset: int = 0, send_latency_ticks: int = 1,
                   loadouts: tuple[tuple[str, ...], tuple[str, ...]] | None = None,
                   sandbox: bool = False, xform: Any = None,
                   classes: Any = None, local_slot: int | None = None,
                   spectator: bool = False, underground: Any = None, client: bool = False,
                   host_slot: int = 0) -> tuple[list[TimedAction], list[str]]:
    """Recover player inputs from a trace. Returns (actions sorted by (tick, player), notes).

    ``names`` is a :class:`Names` or a callable returning one (a Trace's names grow while it is read, so
    pass ``lambda: Names.of_trace(tr)``). Effects seen first in frame ``t`` of field ``s`` become:

    * new tower (TypeName in the loadout / ``gd.towers``) -> ``PlaceTower`` by player s at ``t``;
      a new tower whose TypeName is a power -> ``ActivatePower(power, x, y)``;
    * ``ul0`` / ``ul1`` increments -> ``UpgradeTower(path 0 / 1)``; target-mode change -> ``SetTargeting``;
    * a placed tower that disappears -> ``SellTower`` (unless a Temple upgrade, which sacrifices the towers in its
      range, was bought on that field within :data:`SACRIFICE_WINDOW` frames; in spectator mode the sell is still
      emitted, because a mirror removes a sacrificed tower only through the owner's sold event);
    * a new wave object in field s's sent queue -> ``SendBloons`` by player ``1 - s`` at ``t - send_latency_ticks``
      (the sim delivers the network message after ``network_latency_s``; 1 tick by default);
    * a power tracker ``uses`` increment without a power tower -> ``ActivatePower(power)`` (no target: tower
      boosts that need a target are reported in the notes). [rhs] For a Track power (Red Hot Spikes), whose power
      tower fires and is destroyed in its placement tick and so is never listed, the position is the spike pile:
      the live projectile first seen in that frame whose owner is not a listed tower (full pierce 20 first).
    * ``sandbox``: a new bloon whose distance is exactly one tick of its base speed from the start
      (Sandbox HUD bloons are added before the tick's bloon phase, so they move in their first frame; children and
      regrows never move in theirs) -> ``SandboxSpawn(type, camo, regen)`` by player s at ``t``.
    * ``sandbox``: the first frame of an active round (round record ``active`` 0 -> 1 or a new round number) ->
      ``SandboxStartRound(round)`` by player s at ``t`` (a Sandbox game never starts a round by itself).
    * [s-powers] ``sandbox``: Sandbox never counts a tracker's ``uses`` (session S trace: nine activations, every
      tracker's ``uses`` 0 throughout), so a power use is read from the frame itself: tasks first seen in frame ``t``
      whose ``owner_tower_id`` is no tower / aircraft ever listed on the field are the power tower's (FirePowerTasks
      adds it with +0x33c and removes it after its weapon fired, so it is never listed); the power is the tracker
      whose ``elapsed`` was reset in that frame, or, for a MaxCooldown 0 power (the piles, the glues, Pineapples:
      their tracker never moves), the one whose root task classes and pile pierce match the new tasks
      (:class:`_SandboxPowers`) -> ``ActivatePower(power[, x, y])`` by player s at ``t`` (the drop point = the first
      positioned new task of that owner for a PlacementMode Tower power).
    * [s-bank] a bank weapon's recorded ``balance`` (trace v5) dropping from above 0 to 0 while the tower stays
      listed -> ``WithdrawBank(tower)`` by player s at ``t`` (the bank click, ``CWeapon::GivePlayerBankedMoney``
      @0x10036e23c; session S trace tick 6328: balance 2162 -> 0, cash +2162). A sale or a round start never zeroes
      the balance, so the drop is the click.
    * a ManuallyFired weapon whose shot count goes up -> ``UseAbility(tower, slot)`` at ``t`` (the sim applies it at
      APPLY_ACTIONS as the button's BeginFiring and TOWERS fires it: frame ``t`` already shows the weapon in cooldown
      with timer 0 and the new tasks unmoved). [every-ab] A ManuallyFired weapon first seen on a tower already listed
      counts from 0 shots (bought since the previous frame), so a use between two frames of a subsampled trace counts.
    * [sim-chinook-ability] a new ``CCollectableTask`` owned by the aircraft of a placed tower without abilities of its
      own (v1-v3: owner = parent id + 1; v4: the aircraft record's ``parent_id``) whose aircraft has a crate ability
      (:func:`aircraft_crate_slot`, the Heli x/4 Vital Supplies slot 8) -> ``UseAbility(parent, slot)`` at ``t`` (the
      aircraft route of ``engine.abilities.use_ability``; docs/simulator/CHINOOK_ABILITY_2026-10-23.md). Needs ``gd``
      and the class map.
    * [tv2-mortar] a ManualActive tower (Mortar) whose weapon fires -> ``SetAimPoint`` at ``t`` when the target its
      shot implies (explosion - RandomFire offset, :data:`AIM_DERIVERS`) moved; needs ``gd``. ``classes`` (the
      trace's vtable -> class name map, or a callable returning it) picks the explosion task (CAreaOfEffectTask);
      without it the first new positioned non-projectile task of the tower is used.
    * [tv2-farm] a new live ``CCollectCollectableTask`` (needs ``names.classes``) -> ``HoverCollect(x, y)`` by player
      s at ``t``, (x, y) = its position = the cursor when ``CGameHudScreen::CollectableInput`` made it (only the
      tasks that claimed a pickup are ever seen, dead already when the pull ended in the same tick; the cursor
      between samples is not recorded); when such a pull ends, one more ``HoverCollect`` at the collected pickup's
      final position (= the cursor at that moment).
    * [tv2-dartling] a ManualPassive tower (Dartling) the same way, from the direction of its new projectiles at its
      launch point (``tower + 100 * direction``: only the direction is known; Ray of Doom shots leave no position, so
      the last aim stays).
    * [recaim] when the trace records the target point (version 3, :func:`recorded_aim`), a manual-aim tower's
      ``SetAimPoint`` comes from it directly at the first frame showing a new point (AIM_DERIVERS is skipped).
    * [seg-a] an ability weapon going IDLE -> COOLDOWN with no new shot (an Overclock pick on the TowerTargetScreen)
      -> ``UseAbility(tower, slot, target_tower_id=<the tower at its new tasks' position>)`` at ``t``; the tap that
      opened the screen is the shot-count ``UseAbility`` without a target. Towers made by a ``CreateTower`` task
      (Engineer sentries) are not placements (:func:`_created_by_tower`).
    * [verify2] the local slot's recorded cursor (version 3 ``player.cursor_x/y``, ``local_slot`` given) ->
      ``SetCursor(x, y)`` whenever it changes (FollowPlayer aircraft follow it, ``match.apply_cursor``).
    * [spectator] ``spectator`` (the trace was recorded spectating; the sim runs with ``MatchConfig.spectator``):
      the first frame of a new round on field s (the same round-record rule as the Sandbox start) ->
      ``HostStartRound(round)`` by player s at ``t``; every ``SHostStartingARound`` arrival found by
      :class:`SpectatorMessageScan` -> ``HostRoundScheduled(round)`` by player 0 at ``t`` (tower reseed); a change
      of the recorded lives of field s -> ``SetLives(lives)`` by player s at ``t`` (network event 9); every
      ``UpgradeTower`` carries the frame's tower RNG as ``rng_state`` (the owner's RNG from the event-17 message;
      off by the draws when the tower also draws after the upgrade in that tick).
      Further mirror inputs (all ``spectator`` only, see RUNBOOK §4):

      - [spec-cash] a change of the recorded (cash, income) of field s in frame ``t`` (and the first frame) ->
        ``SetCash(cash, income)`` by player s at ``t + 1`` (the mirror's values entering the next tick; the sim's own
        debits / payouts of tick ``t`` stay visible in frame ``t``). Purchases are not cash-gated in spectator mode
        (``match.economy.cash_gated``).
      - [spec-collect] a pickup (``CCollectableTask``) of field s that is gone in frame ``t`` while a new
        ``CTextEffectTask`` stands within :data:`MIRROR_COLLECT_TOL` of its last position, with no
        ``CCollectCollectableTask`` in this or the previous frame -> ``CollectAt(pickup)`` by player s at ``t``: the
        owner's collection arriving over the network (a mirror never runs the hover pull).
      - [spec-power] a power of a category in :data:`MIRROR_LATE_POWER_CATEGORIES` -> its ``ActivatePower`` is
        ``late`` (applied after the tick's phases: the mirror handles the power event after ``CGame::Process``, so
        e.g. a Monkey Acid blob is listed in frame ``t`` but first collides in ``t + 1``).
      - [spec-check] a Tower / Bloon power (:data:`MIRROR_CHECKED_POWER_CATEGORIES`) that is not among player 0's
        trackers -> its ``ActivatePower`` is ``tracker_only`` (the spectator's CheckPlayerHasPower refuses it: the
        tracker counts the use, nothing fires). Other Tower / Bloon uses apply at tick start, in the tracker's frame.
      - [spec-empty] a bloon of field s listed in frame ``t - 1`` and absent from frame ``t`` that was not popped
        (popped byte clear, health > 0), left no child (no new bloon is nearest to its predicted distance, last
        distance + last step, within :data:`EMPTY_CHILD_DIST`; ties within :data:`EMPTY_CHILD_TIE` for stacked
        parents), if a Red: was near no task that hit something this tick (:data:`EMPTY_HIT_RADIUS`; hits explained by
        bloons seen newly popped nearby and pickup / text / hover tasks do not count, ``_MirrorDeriver._hitters``) and
        did not leak (distance below the largest distance recorded on its route minus :data:`EMPTY_LEAK_MARGIN`), in a
        frame where at least one such bloon cannot have died of damage over time (not a Red, or a Red with no status
        but Regen / Camo) -> ``RemoveBloon(type, distance at t - 1)`` by player s at ``t``
        (``CGame::HandleDeclaredEmptyRegions``, mirror-only). In such a sync frame a popped non-Red bloon that
        vanished with no new bloon within :data:`EMPTY_POPPED_CHILD_DIST` is removed too (the region took it before its
        children spawned). A frame with only statused Reds counts when it lies 1-2 declaration periods
        (:data:`EMPTY_SYNC_PERIOD` ± :data:`EMPTY_SYNC_TOL`) from the neighbouring sync frames of its field.
      - [spec-heli] a FollowPlayer aircraft (the first entry of its parent's ``AircraftList``, InitialFlightMode
        FollowPlayer; the aircraft's id is its parent tower's id + 1) has no recorded cursor: its position is only
        sampled where it fires (a new positioned non-projectile task it owns, e.g. ``CMultiFireTask``: the position
        at the start of that tick, weapons run before ``UpdateMotion``). Between two samples a constant cursor is
        solved (:func:`follow_player_cursor`) so that the FollowPlayer flight model reaches the next sample exactly
        -> ``SetCursor`` by the owner at the first sample's tick. Only for traces without aircraft records (v1-v3).
    * [rec-v4] a frame with aircraft records (trace v4, any field, spectating or not): the movement target of the
      field's first FollowPlayer aircraft (CAircraft+0x380) -> ``SetCursor`` whenever it changes (:class:`_AircraftCursor`;
      one tick later on a non-local field when the recorded step still flew toward the old target). Replaces the v3
      local cursor and the [spec-heli] solver for that field.
    * [fix-air] the same records' flight state -> ``TowerCommand`` (:class:`_AircraftCommands`): a new flight mode ->
      ``flight_mode`` at ``t``; a new LockInPlace movement target (the AircraftPathScreen click) -> ``move_target``;
      new Patrol points -> ``patrol``; a new FollowPath path index -> ``flight_path``.
    * [client] ``client`` (an online player's recording, ``MatchConfig.local_slot`` = ``local_slot``: the local field
      is authoritative, field ``1 - local_slot`` is its mirror of the opponent): the mirror field gets the
      spectator's mirror inputs (``SetLives``, ``SetCash``, ``UpgradeTower.rng_state``, ``CollectAt``,
      ``RemoveBloon``), the local field none of them; a wave first seen on the mirror's queue is the local player's
      purchase **in that frame** (``SendBloons`` at ``t``, not ``t - send_latency_ticks``: the local client puts it
      on its mirror in the purchase tick, session P frame 1551), a wave on the local field is the opponent's send
      delivered at ``t`` (stamped ``t - send_latency_ticks``). When ``local_slot != host_slot`` the client is the
      guest: every ``SHostStartingARound`` found by :class:`SpectatorMessageScan` becomes
      ``HostRoundScheduled(round, threshold)`` with the recorded timer's threshold (``AddTimer`` + ReSeedTowers on
      the sim), and no ``HostStartRound`` is derived: the rounds start when those timers fire. A host client
      (``local_slot == host_slot``) keeps the sim's own scheduler (its timers are its own).
    [spec-waves] Sent waves are told apart by their wave ``id`` (the game reuses a finished wave's memory, so the
    pointer is not an identity: Battles TV trace btdb_20261017_163720 tick 3021, wave 109 at wave 103's address).
    Not derived (the final note): click collection on an authoritative field, bank withdrawal before trace v5, tower
    commands other than the v4 aircraft flight state (later aircraft of a tower and the Chinook redeploy never),
    targets of powers that place no power tower.
    The sim stamp is ``t - tick_offset``. With subsampled traces (``every > 1``) stamps are only accurate to the
    sampling period.
    """
    get_names = names if callable(names) else (lambda: names)
    out: list[tuple[int, int, int, TimedAction]] = []
    notes: list[str] = []
    seq = 0
    bloons_seen: list[set[int]] = [set(), set()]
    first_step: dict[str, float] = {}
    towers: list[dict[int, _TowerTrack]] = [{}, {}]
    placed = [0, 0]
    waves_seen: list[set[Any]] = [set(), set()]
    uses: list[dict[int, int]] = [{}, {}]
    every = 1

    held = HeldFrames(local_slot if client else None)  # the run_diff reference: MatchConfig.local_slot

    def add(tick: int, player: int, action: A.Action, late: bool = False, tracker_only: bool = False,
            rng_after: bool = False) -> None:
        nonlocal seq
        st = tick - tick_offset - held.stamp_lag(tick)
        out.append((st, player, seq, TimedAction(st, player, action, late, tracker_only, rng_after)))
        seq += 1

    def late_power(pname: str) -> bool:
        """[spec-power] a mirror applies this power's network event after CGame::Process; [s-late] the local button
        too: in the session S Sandbox trace Lightning Bolts' live task first ticks the frame after the use (bolts at
        8690, 8721, 8751, ...: timer 0.5 reached 31 frames after the use, not 30) and Juggerlanche's first
        juggernaut leaves one frame after its use (9838 -> 9839, 10324 -> 10325), so a Track power's tasks are
        created after the tick's phases on every field (LATE_POWER_CATEGORIES)"""
        pd = gd.powers.get(pname) if gd is not None else None
        return pd is not None and pd.category in LATE_POWER_CATEGORIES

    powers_of: list[set[str]] = [set(), set()]  # [spec-check] power names of each field's trackers

    def unchecked_power(pname: str) -> bool:
        """[spec-check] a mirror's CheckPlayerHasPower refuses this power (it is not in player 0's loadout)"""
        pd = gd.powers.get(pname) if (spectator and gd is not None) else None
        listed = powers_of[MIRROR_POWER_LIST_SLOT]
        return pd is not None and pd.category in MIRROR_CHECKED_POWER_CATEGORIES and bool(listed) and pname not in listed

    cash_seen: list[tuple[float, float] | None] = [None, None]
    sacrifice_until = [-1, -1]  # [spec-temple] last frame in which a vanished tower counts as sacrificed
    # [client] the one mirror field of a player's recording; a spectator's fields are both mirrors
    client = bool(client) and local_slot in (0, 1) and not spectator and not sandbox
    mirror_of = (1 - int(local_slot)) if client else None
    guest = client and int(local_slot) != int(host_slot)

    def is_mirror_field(s: int) -> bool:
        return spectator or s == mirror_of

    mirror = _MirrorDeriver(gd, xform, add, local_slot, underground) if (spectator or client) else None
    sandbox_powers = _SandboxPowers(gd, xform, add, notes, late_power) if (sandbox and gd is not None) else None
    air = _AircraftCursor(xform, add, local_slot)
    air_cmd = _AircraftCommands(xform, add, local_slot)

    manual_shots: list[dict[tuple[int, int], int]] = [{}, {}]
    manual_state: list[dict[tuple[int, int], int]] = [{}, {}]
    round_seen: list[tuple[int, bool] | None] = [None, None]
    cursor_seen: list[tuple[float, float] | None] = [None, None]
    prev_ptrs: list[set[Any]] = [set(), set()]  # pointers of the live tasks of the field's previous frame
    prev_crates: list[set[tuple[Any, int]]] = [set(), set()]  # [sim-chinook-ability] (pointer, owner) of its crates
    get_classes = classes if callable(classes) else (lambda: classes)

    def cls_of(vt: int) -> str | None:
        c = get_classes()
        return c.get(vt) if c else None

    hover_seen: list[dict[int, bool]] = [{}, {}]  # CCollectCollectableTask pointer -> dead, previous frame
    pick_seen: list[dict[int, bool]] = [{}, {}]  # CCollectableTask pointer -> dead, previous frame
    pick_pos: list[dict[int, tuple[float, float]]] = [{}, {}]  # CCollectableTask pointer -> (x, y), previous frame
    from bloonsim.constants import DT

    hover_full_step = 600.0 * float(DT)  # [p-hover] a cursor pull's step per tick (HOVER_PULL_SPEED)
    msg_scan = SpectatorMessageScan() if (spectator or guest) else None
    # [client-rc] a host client: the guest's round completions from the recorded timer list
    host_client = client and not guest
    rc_seen: set[int] = set()
    lives_seen: list[int | None] = [None, None]
    target_wait: list[tuple[int, int, str]] = []  # (tick, player, power): TargetTower uses whose target is not seen yet
    over_seen = False  # [client] the local field's over2 was seen
    wall_prev: int | None = None  # [draw] wall_ns of the reference slot's previous frame

    for fr in frames:
        s = fr.slot
        if s not in (0, 1):
            continue
        held.feed(fr)
        if msg_scan is not None:
            msg_scan.feed(fr)
        if host_client and s == local_slot:
            _opponent_completions(fr, rc_seen, lambda t_, r_: add(t_, int(mirror_of), A.OpponentRoundComplete(r_)))
        if client and s == local_slot and not over_seen and fr.frame.get("over2"):
            # [client] the game over set on our field (over2) with our lives left: the opponent's message ended the
            # match (actions.GameOver); with none left our own lives end it in the sim
            over_seen = True
            if int(fr.player.get("lives", 0) or 0) > 0:
                add(fr.tick, int(mirror_of), A.GameOver())
        if s == (local_slot if local_slot in (0, 1) else 0):
            # [draw] a frame written within SAME_FRAME_NS of the previous one ran in the same CApp::DrawView (the
            # frame's accumulator held two steps): no CWeapon::Draw before this tick (actions.SameFrame). e10_match5
            # 220549 t8807 / t8808: 0.239 ms apart, acc 0.0367 at t8807
            w = fr.frame.get("wall_ns")
            if w is not None and wall_prev is not None and int(w) - wall_prev < SAME_FRAME_NS:
                add(fr.tick, s, A.SameFrame())
            wall_prev = int(w) if w is not None else None
        every = max(every, int(fr.frame.get("recorded_every", 1) or 1))
        nm = get_names()
        t = fr.tick
        cur_towers = {tw["id"]: tw for tw in fr.towers if not tw["removed"]}
        power_towers_now: set[str] = set()
        sacrifice = False  # a Temple upgrade bought in this frame on field s
        for tid, tw in cur_towers.items():
            tr = towers[s].get(tid)
            tname = nm.tower(tw["type"])
            tracked = tr is not None  # [every-ab] the tower was listed in an earlier frame of this field
            if tr is None:
                ref = None
                if gd is not None and tname in gd.powers:
                    px, py = _xy(xform, s, tw)
                    add(t, s, A.ActivatePower(tname, px, py), late_power(tname))
                    power_towers_now.add(tname)
                elif _placeable(tname, s, gd, loadouts) and not _created_by_tower(tname, tw, gd):
                    ref = ordinal_ref(placed[s])
                    placed[s] += 1
                    px, py = _xy(xform, s, tw)
                    add(t, s, A.PlaceTower(tname, px, py))
                tr = _TowerTrack(ref, 0, 0, tw["target_mode"])  # the initial mode comes with the tower
                tr.aim = default_aim(MODE_BY_FLAG.get(tw["target_mode"]), float(tw["x"]), float(tw["y"]))
                towers[s][tid] = tr
            if tr.ref is not None:
                n_bought = max(0, int(tw["ul0"]) - tr.ul0) + max(0, int(tw["ul1"]) - tr.ul1)
                bought = False
                # [spectator] a mirror's upgrade takes the owner's tower RNG from the SOpponentUpgradedATower message
                # (event 17 @0x10021ce6c): the frame's RNG is that value, assuming nothing draws after the upgrade in
                # the same tick (A.UpgradeTower.rng_state); [client] the mirror field only
                mirror_field = is_mirror_field(s)
                up_rng = int(tw["rng"]) if mirror_field else None
                # [park] the tower also fired in this frame: its frame RNG is past the draws made after the upgrade
                fired = mirror_field and any(
                    (p := (manual_shots[s].get((tid, int(wp["slot"]))) if wp.get("manual")
                           else tr.shots.get(int(wp["slot"])))) is not None and int(wp["shots"]) > p
                    for wp in tw.get("weapons") or ())
                for path, key in ((0, "ul0"), (1, "ul1")):
                    have = tr.ul0 if path == 0 else tr.ul1
                    for _ in range(max(0, int(tw[key]) - have)):
                        add(t, s, A.UpgradeTower(tr.ref, path, rng_state=up_rng), rng_after=fired)
                        tr.seq.append(path)
                        bought = True
                tr.ul0, tr.ul1 = int(tw["ul0"]), int(tw["ul1"])
                if bought and _sacrifices(gd, tname, tr.seq):
                    sacrifice = True
                # [verify1] a ManuallyFired weapon (ability) whose shot count goes up was used this tick
                for wp in tw.get("weapons") or ():
                    if not wp.get("manual"):
                        continue
                    key = (tid, int(wp["slot"]))
                    prev_shots = manual_shots[s].get(key)
                    prev_state = manual_state[s].get(key)
                    if prev_shots is None and tracked:
                        # [every-ab] an ability weapon first seen on a tower listed before was bought since the
                        # previous frame and starts from 0 shots: with a subsampled trace (BTDB_TRACE_EVERY > 1) a
                        # use between the purchase and this frame is a shot already counted (dreadbloon 230343: the
                        # Technological Terror tier bought at 61540, fired at 61542, sold at 61544; at N = 6 the frame
                        # 61542 shows it first, already fired; at N = 1 a Village bought and used in one tick, 57419)
                        prev_shots = 0
                    manual_shots[s][key] = int(wp["shots"])
                    manual_state[s][key] = int(wp["state"])
                    if prev_shots is not None and int(wp["shots"]) > prev_shots:
                        for _ in range(int(wp["shots"]) - prev_shots):
                            add(t, s, A.UseAbility(tr.ref, int(wp["slot"])))
                    elif prev_state == 2 and int(wp["state"]) == 1 and prev_shots == int(wp["shots"]):
                        # [seg-a] an Overclock pick: CTowerTargetScreen::Input @0x1004a1c40 marks the task picked
                        # (+0x1d8 @0x1004a1d83) and calls CWeapon::EnterCooldown @0x1004a1dc0 with no Fire (no shot);
                        # COverclockTowerTask::Process @0x10038cc7a fires the modifiers at the picked tower's position
                        # (TargetIsWeaponTaskOrigin) -> the target is the tower standing at the new tasks' point
                        pick = _picked_tower(fr, tid, prev_ptrs[s], cur_towers)
                        ptr = towers[s].get(pick) if pick is not None else None
                        if ptr is not None and ptr.ref is not None:
                            add(t, s, A.UseAbility(tr.ref, int(wp["slot"]), target_tower_id=ptr.ref))
                        else:
                            notes.append(f"tick {t}: ability of tower {tid} slot {wp['slot']} restarted its cooldown "
                                         f"without a shot; no picked tower found")
                if tw["target_mode"] != tr.target_mode:
                    mode = MODE_BY_FLAG.get(tw["target_mode"])
                    if mode is None:
                        notes.append(f"tick {t}: unknown target mode flag {tw['target_mode']:#x}")
                    else:
                        add(t, s, A.SetTargeting(tr.ref, mode))
                    tr.target_mode = tw["target_mode"]
                # [hand-derive] the tower record's hand (+0x33e): a change is the owner's SwitchHand (replay event 65;
                # a mirror gets it from the owner's message), so it is an input on any field. Trace sprinkler 204846
                # field 0: Boomerang 605 listed with the left hand, its first throw (1395) from the mirrored point
                hd = tw.get("hand")
                if hd is not None and int(hd) != tr.hand:
                    add(t, s, A.TowerCommand(tr.ref, "switch_hand", (int(hd),)))
                    tr.hand = int(hd)
                # [tv2-mortar] aim points of manual-aim towers, from their shots (AIM_DERIVERS)
                deriver = AIM_DERIVERS.get(MODE_BY_FLAG.get(tw["target_mode"], ""))
                rec = recorded_aim(tw)  # [recaim] trace v3 records the point itself: exact, every change
                if deriver is not None and rec is not None:
                    deriver = None
                    if tr.aim != rec:
                        ax, ay = xform(s, rec[0], rec[1]) if xform is not None else rec
                        add(t, s, A.SetAimPoint(tr.ref, float(ax), float(ay)))
                        tr.aim = rec
                for wp in tw.get("weapons") or ():
                    if wp.get("manual"):
                        continue
                    sl, n = int(wp["slot"]), int(wp["shots"])
                    prev_n = tr.shots.get(sl)
                    tr.shots[sl] = n
                    if deriver is None or gd is None or prev_n is None or n != prev_n + 1 or tr.rng is None:
                        continue
                    rng_before = tr.rng
                    for _ in range(n_bought):  # upgrades are applied before the weapons fire
                        rng_before = minstd_next(rng_before)
                    pts = _new_task_points(fr, tid, prev_ptrs[s], cls_of)
                    aim = deriver(AimShot(gd, tname, tuple(tr.seq), sl, rng_before, pts,
                                          (float(tw["x"]), float(tw["y"])),
                                          _new_launch_points(fr, tid, prev_ptrs[s])))
                    if aim is None:
                        continue
                    if tr.aim is None or math.hypot(aim[0] - tr.aim[0], aim[1] - tr.aim[1]) > AIM_SAME_TOL:
                        ax, ay = xform(s, aim[0], aim[1]) if xform is not None else aim
                        add(t, s, A.SetAimPoint(tr.ref, float(ax), float(ay)))
                        tr.aim = aim
                # [s-bank] the bank click: the recorded balance (trace v5) drops to 0 while the tower stays
                bal = _recorded_balance(tw)
                if bal is not None:
                    if tr.balance is not None and tr.balance > 0.0 and bal == 0.0:
                        add(t, s, A.WithdrawBank(tr.ref))
                    tr.balance = bal
            tr.rng = int(tw["rng"])
        if sacrifice:
            sacrifice_until[s] = t + SACRIFICE_WINDOW
        for tid in [k for k in towers[s] if k not in cur_towers]:
            tr = towers[s].pop(tid)
            if tr.ref is not None:
                # [verify1] taken by the Temple bought this frame (real trace tick 5955), not sold; [spec-temple] or a
                # few frames later (Battles TV trace 164552: SuperMonkey 924's tier 4 at 12249, 926 gone at 12250).
                # On an authoritative field the sim's own Sacrifice removes the victim, so no input is needed. On a
                # mirror the victim leaves only with the owner's SOpponentSoldATower (event 16; CSacrificeTask::FireAt
                # flags +0x184 on the local player's field only, 0x1004847b9-0x1004847cb; [fix-place] ES §6.1e), which
                # the SellTower input reproduces, so in spectator mode the sell IS the removal.
                if t <= sacrifice_until[s]:
                    if not is_mirror_field(s):
                        notes.append(f"tick {t}: tower {tid} on field {s} sacrificed (not a sale)")
                        continue
                    notes.append(f"tick {t}: tower {tid} on field {s} sacrificed; the owner's sold event removes it "
                                 f"from the mirror (SellTower)")
                add(t, s, A.SellTower(tr.ref))
        if fr.aircraft is not None:
            # [rec-v4] the trace records every aircraft's movement target (+0x380): the cursor FollowPlayer aircraft
            # actually fly to, on both fields (a mirror gets it from the owner's event 27); it replaces the local
            # cursor (v3) and the fire-sample solver ([spec-heli])
            air.feed(fr, s, t)
            air_cmd.feed(fr, s, t, towers[s])  # [fix-air] flight mode / lock point / patrol / path commands
            cur = None
        else:
            cur = recorded_cursor(fr.player) if local_slot is not None and s == local_slot else None
        if cur is not None and cur != cursor_seen[s]:
            # [verify2] trace v3 records the local cursor: CAircraftManager::Input @0x100101ebc reads it every frame
            # before the step (FollowPlayer aircraft fly to it), so the frame's value applies from tick t on
            cx, cy = xform(s, cur[0], cur[1]) if xform is not None else cur
            add(t, s, A.SetCursor(float(cx), float(cy)))
            cursor_seen[s] = cur
        if (sandbox or spectator) and fr.round is not None:
            # [verify2] a Sandbox game never starts rounds by itself (CGameScreen::Process skips StartGame, a round
            # end schedules nothing): every round start is the HUD button, seen in the first frame of the round.
            # [spectator] a spectator's rounds start on its own timers, added by the host's messages: the same rule
            rk = (int(fr.round.get("round", 0)), bool(fr.round.get("active")))
            pr = round_seen[s]
            if rk[1] and (pr is None or not pr[1] or pr[0] != rk[0]):
                add(t, s, A.SandboxStartRound(rk[0]) if sandbox else A.HostStartRound(rk[0]))
            round_seen[s] = rk
        if is_mirror_field(s) and fr.player is not None and fr.player.get("lives") is not None:
            lv = int(fr.player["lives"])
            if lives_seen[s] is not None and lv != lives_seen[s]:
                add(t, s, A.SetLives(lv))  # [spectator] network event 9 (the owner's ApplyPlayerDamage)
            lives_seen[s] = lv
        if is_mirror_field(s) and fr.player is not None and fr.player.get("cash") is not None:
            # [spec-cash] the mirror's cash / income entering tick t + 1
            ck = (float(fr.player["cash"]), float(fr.player.get("income", 0.0)))
            if ck != cash_seen[s]:
                add(t + 1, s, A.SetCash(ck[0], ck[1] if fr.player.get("income") is not None else None))
            cash_seen[s] = ck
        if mirror is not None:
            mirror.feed(fr, nm, getattr(nm, "classes", None) or get_classes() or {}, towers[s])
        if sandbox:
            for b in fr.bloons:
                if b["id"] in bloons_seen[s]:
                    continue
                bloons_seen[s].add(b["id"])
                if b["removed"]:
                    continue
                spawn = _sandbox_spawn(b, gd, first_step)
                if spawn is not None:
                    add(t, s, spawn)
        classes = getattr(nm, "classes", None)
        if classes:
            cur_hover: dict[int, bool] = {}
            cur_pick: dict[int, bool] = {}
            cur_pos: dict[int, tuple[float, float]] = {}
            ended = 0
            cursor_pull = False
            for k in fr.tasks:
                cname = classes.get(k["vtable"], "")
                if cname.endswith("CCollectCollectableTask"):
                    cur_hover[k["ptr"]] = bool(k["dead"])
                    cursor_pull = cursor_pull or (not k.get("owner_tower_id"))
                    # (a pull that reaches its cursor in its first tick is first seen dead: trace 030424 t21163)
                    if k["ptr"] not in hover_seen[s]:
                        add(t, s, A.HoverCollect(*_xy(xform, s, k)))
                    if k["dead"] and not hover_seen[s].get(k["ptr"], False):
                        ended += 1
                elif cname.endswith("CCollectableTask"):
                    cur_pick[k["ptr"]] = bool(k["dead"])
                    cur_pos[k["ptr"]] = _xy(xform, s, k)
            # [p-hover] A pickup pulled a full step (600 px/s * dt, MoveTarget 0x1003b7bbe) by a cursor pull went toward
            # the cursor of this tick's Process, which is not the sample that made the task and is not recorded
            # (session P 9355: the task's sample (428.95, 35.73), the step direction (0.994, -0.109); 9356: the cursor
            # moved on, direction (0.119, -0.993); collected at 9357). One more cursor sample on the step's ray, two
            # steps out: the same step, not arrived. It claims like a HUD sample (e10_match14 145045 t32222: a pickup 6 px
            # from the ray point is collected with no new pull listed); the pull-end sample below claims nothing
            # (``claim=False``: bottomless_pit 014307 t10200, a claiming pull-end sample took a second banana).
            if cursor_pull:
                full = hover_full_step
                for ptr, (nx, ny) in cur_pos.items():
                    if cur_pick.get(ptr) or ptr not in pick_pos[s] or pick_seen[s].get(ptr):
                        continue
                    px0, py0 = pick_pos[s][ptr]
                    dx, dy = nx - px0, ny - py0
                    ln = math.hypot(dx, dy)
                    if ln <= 0.0 or abs(ln - full) > 0.05:
                        continue
                    add(t, s, A.HoverCollect(px0 + dx * 2.0, py0 + dy * 2.0))
            # A pull that ended this tick left its pickup at the cursor of that moment (MoveTarget 0x1003b7cda): one
            # more cursor sample there, so the running pull aims where the game's cursor was (it moves between the
            # HUD sample that made the task and the task's Process; trace 030424 t21163: 12.4 from the first sample,
            # 11.5 from the second -> collected in the same tick)
            if ended:
                spots = []
                for k in fr.tasks:
                    if (k["dead"] and classes.get(k["vtable"], "").endswith("CCollectableTask")
                            and pick_seen[s].get(k["ptr"]) is False):
                        xy = _xy(xform, s, k)
                        if xy not in spots:
                            spots.append(xy)
                for hx, hy in spots[:ended]:
                    add(t, s, A.HoverCollect(hx, hy, claim=False))
            hover_seen[s] = cur_hover
            pick_seen[s] = cur_pick
            pick_pos[s] = cur_pos
        for w in fr.waves:
            # [spec-waves] the wave id, not the reused heap pointer (pointer only for records without an id)
            wkey = ("id", w["id"]) if w.get("id") else ("ptr", w.get("ptr"))
            if w["queue"] != 0 or wkey in waves_seen[s]:
                continue
            waves_seen[s].add(wkey)
            bname = bloon_name(w["bloon_type"])
            send = _find_send(gd, bname, w["count"], w["raw_interval"])
            if send.startswith("?"):
                notes.append(f"tick {t}: no BloonSetDef for sent wave {bname} x{w['count']} "
                             f"interval {w['raw_interval']:g} on field {s}")
            # [client] a wave on the local player's mirror of the opponent is its own purchase in this frame
            lag = 0 if (client and s == mirror_of) else send_latency_ticks
            add(t - lag, 1 - s, A.SendBloons(send, bool(w["camo"]), bool(w["regen"])))
        for w8 in [w8 for w8 in target_wait if w8[1] != s]:
            # [exact] a TargetTower power on the opponent (Knock Out) shows on the target's field as a new
            # CApplyTowerModifierTask of an unlisted owner (the power tower) at the target tower's position, one frame
            # after the use (e10_match19 cards trace: use t2459 field 0, task t2460 field 1 at the Ace)
            mods = [k for k in fr.tasks if (cls_of(k.get("vtable")) or "").endswith("CApplyTowerModifierTask")
                    and k.get("ptr") not in prev_ptrs[s] and int(k["owner_tower_id"]) not in cur_towers]
            refs = {tid: towers[s][tid].ref for tid in cur_towers if towers[s][tid].ref is not None}
            if not mods or not refs:
                continue
            k = mods[0]
            tid = min(refs, key=lambda i: (float(cur_towers[i]["x"]) - float(k["x"])) ** 2
                      + (float(cur_towers[i]["y"]) - float(k["y"])) ** 2)
            target_wait.remove(w8)
            tu, su, pname = w8
            # its message reaches the target's field before the step of the frame the task shows (transit_ticks >= 1:
            # a use seen in that same frame is stamped one tick earlier)
            add(min(tu, t - 1), su, A.ActivatePower(pname, target_tower_id=opp_ordinal_ref(ref_ordinal(refs[tid])),
                                                    transit_ticks=max(1, t - tu)), late_power(pname))
        piles: list[tuple[float, float]] | None = None
        for pw in fr.powers:
            powers_of[s].add(nm.power(pw["key"]))
        for pw in fr.powers:
            prev = uses[s].get(pw["key"])
            uses[s][pw["key"]] = pw["uses"]
            if prev is None or pw["uses"] <= prev:
                continue
            pname = nm.power(pw["key"])
            for _ in range(pw["uses"] - prev):
                if pname in power_towers_now:
                    power_towers_now.discard(pname)
                    continue
                if unchecked_power(pname):
                    # [spec-check] CheckPlayerHasPower @0x1004d3d3c on a spectator tests one fixed power list (player
                    # 0's): ActivateTowerBoost / ActivateBloonBoost assert and return, only the tracker counts the use
                    add(t, s, A.ActivatePower(pname), tracker_only=True)
                    notes.append(f"tick {t}: power {pname} used by player {s} is not in player "
                                 f"{MIRROR_POWER_LIST_SLOT}'s loadout: no effect on the mirror (tracker only)")
                    continue
                if _is_track_power(gd, pname):
                    # [rhs] the power tower fires once and is destroyed in its placement tick (FireWeaponAndDestroy),
                    # so it is never listed; its spike pile is: the frame's new owner-less projectile
                    if piles is None:
                        piles = _new_track_power_piles(fr, prev_ptrs[s])
                    if piles:
                        gx, gy = piles.pop(0)
                        px, py = _xy(xform, s, {"x": gx, "y": gy})
                        add(t, s, A.ActivatePower(pname, px, py), late_power(pname))
                        continue
                    notes.append(f"tick {t}: power {pname} used by player {s}; no spike pile found")
                    add(t, s, A.ActivatePower(pname), late_power(pname))
                    continue
                pd = gd.powers.get(pname) if gd is not None else None
                if pd is not None and pd.placement_mode == "TargetTower" and pd.targeting_side == "Opponent":
                    target_wait.append((t, s, pname))
                    continue
                add(t, s, A.ActivatePower(pname), late_power(pname))
                notes.append(f"tick {t}: power {pname} used by player {s}; target/position not derived")
        if sandbox_powers is not None:
            sandbox_powers.feed(fr, s, t, nm, cls_of, prev_ptrs[s])  # [s-powers] uses without a tracker count
        if gd is not None and get_classes():
            # [sim-chinook-ability] an aircraft's ability (Heli x/4 Vital Supplies): v1-v3 traces record no aircraft
            # weapons, so the use is read from its crate, the new CCollectableTask its aircraft owns (owner = the
            # parent's id + 1 in v1-v3, the aircraft record's parent_id in v4) -> UseAbility(parent, aircraft slot)
            air_parent = ({int(a["id"]): int(a["parent_id"]) for a in fr.aircraft if a.get("parent_id") is not None}
                          if fr.aircraft is not None else None)
            used_now: set[tuple[int, int]] = set()
            crates_now: set[tuple[Any, int]] = set()
            for k in fr.tasks:
                if not (cls_of(k.get("vtable")) or "").endswith("CCollectableTask"):
                    continue
                own = int(k.get("owner_tower_id", -1))
                # keyed by (pointer, owner): a freed task's memory is reused (swamp 8393: the new crate of aircraft
                # 952 sits at the address of aircraft 943's CEffectTask of frame 8392)
                crates_now.add((k.get("ptr"), own))
                if (k.get("ptr"), own) in prev_crates[s] or k.get("dead"):
                    continue
                if own in cur_towers:
                    continue
                pid = air_parent.get(own) if air_parent is not None else own - 1
                ptw, ptk = cur_towers.get(pid), towers[s].get(pid)
                if ptw is None or ptk is None or ptk.ref is None:
                    continue
                aslot = aircraft_crate_slot(gd, nm.tower(ptw["type"]), ptk.seq)
                if aslot is None or (pid, aslot) in used_now:
                    continue
                used_now.add((pid, aslot))
                add(t, s, A.UseAbility(ptk.ref, aslot))
            prev_crates[s] = crates_now
        # a task listed dead is freed after its frame and its pointer can come back as a new task (mine 035532 t34041:
        # the Monkey Glue pile 15860 at the pointer of projectile 15849, dead in t34040)
        prev_ptrs[s] = {k.get("ptr") for k in fr.tasks if not k["dead"]}
    for tu, su, pname in target_wait:
        add(tu, su, A.ActivatePower(pname), late_power(pname))
        notes.append(f"tick {tu}: power {pname} used by player {su}; no target tower seen")
    if msg_scan is not None:
        msgs = msg_scan.result()
        for t, r, _how, thr in msgs:
            # a tower first listed in frame t with a reseed value and no draw was placed before the message in that
            # tick: the reseed walked it, so the message is the tick's last input (player 1, added after the frame
            # inputs); else player 0
            prv = msg_scan.rngs.get(t - 1)
            old = {(k[0], k[2]) for k in prv or ()}
            p = 1 if prv is not None and any((k[0], k[2]) not in old and msg_scan.table.get(v, (0, -1))[1] == 0
                                             for k, v in msg_scan.rngs.get(t, {}).items()) else 0
            if guest:
                # [client] the guest adds the message's timer (its recorded threshold) and reseeds; its rounds start
                # when those timers fire (no HostStartRound)
                add(t, p, A.HostRoundScheduled(r, thr))
            else:
                add(t, p, A.HostRoundScheduled(r))
        n_dropped = sum(1 for m in msgs if m[2] == "reseed")
        who = "guest client" if guest else "spectator"
        notes.append(f"{who}: {len(msgs)} SHostStartingARound arrivals (tower reseeds"
                     + (" + the recorded timers" if guest else "") + ") from timer records / tower "
                     f"RNG resets ({n_dropped} seen by the reseed only: their timer was dropped by AddTimer)")
    air.finish(notes)
    air_cmd.finish(notes)
    if mirror is not None:
        mirror.finish(notes)
        n_late = sum(1 for e in out if e[3].late)
        notes.append(f"{'client' if client else 'spectator'}: {n_late} late power uses (applied after the tick's "
                     "phases)")
    if client:
        notes.append(f"client: field {local_slot} authoritative (the recording player), field {mirror_of} its "
                     f"mirror of the opponent (SetCash / SetLives / upgrade RNGs / collections / empty regions from "
                     f"the trace); {'guest' if guest else 'host'} client: round-start timers "
                     f"{'from the recorded SHostStartingARound messages' if guest else 'by the sim scheduler'}")
    if sandbox_powers is not None:
        sandbox_powers.finish()
    if every > 1:
        notes.append(f"trace recorded every {every} ticks: action stamps are accurate to {every} ticks only")
    notes.append("not derived: a click collection on an authoritative field outside a client trace (hover pulls are "
                 "HoverCollect; a mirror's collections and a client's own taps CollectAt), bank withdrawal before trace "
                 "v5 (v5: WithdrawBank from the recorded balance), tower commands other than the aircraft flight state of v4 aircraft records (none before "
                 "v4; a tower's later aircraft and the Chinook redeploy never), targets of powers that place no power "
                 "tower (positions only from a listed power tower, a Track power's spike pile or a Sandbox "
                 "PlacementMode Tower power's first task)")
    # [sell-first] a tower sold and a tower placed by one player in the same frame: the sale came first (the frame shows
    # only the result, and the new tower may stand where the sold one stood). Battles TV trace btdb_20261027_230748
    # field 1 tick 2691: the 0/4 Heli 1920 vanishes and Heli 1922 appears at the same point (467.03, 110.87); placed
    # first, the placement was refused for overlap and the field's later Heli inputs found no tower.
    places = {(e[0], e[1]) for e in out if isinstance(e[3].action, A.PlaceTower)}
    out.sort(key=lambda e: (e[0], e[1], 0 if (isinstance(e[3].action, A.SellTower) and (e[0], e[1]) in places) else 1,
                            e[2]))
    return [e[3] for e in out], notes


#: [spec-temple] a placed tower that vanishes up to this many frames after a Temple (Sacrifice) upgrade on its field
#: was sacrificed, not sold (the game removes the sacrificed towers in the next tick)
SACRIFICE_WINDOW = 2
#: [spec-power] power categories whose use a mirror applies after ``CGame::Process`` (the event arrives between
#: frames, after the field's step): Battles TV trace btdb_20261017_170603 tick 1965, the Monkey Acid blob listed in
#: its first frame first collides one tick later (pierce 35 vs 26 and 10 glues when applied before the step).
#: [s-late] The local power button behaves the same (session S Sandbox trace: Lightning Bolts' FireOverTime timer
#: and Juggerlanche's ScreenWipe first tick the frame after the use), so these uses are ``late`` on every field.
LATE_POWER_CATEGORIES: frozenset[str] = frozenset({"Track"})
MIRROR_LATE_POWER_CATEGORIES = LATE_POWER_CATEGORIES
#: [spec-check] power categories whose activation a spectator gates with ``CGameScreen::CheckPlayerHasPower``
#: @0x1004d3d3c (called first by ActivateTowerBoost @0x1004d44d9 and ActivateBloonBoost @0x1004d4ecc; on failure both
#: _NKAssert and return, so no task is fired while the tracker already counted the use). For a non-local player the
#: check ignores the player argument and looks the power up in ONE player's list (``CGameScreen+0xa60 + i*0x330``,
#: ``i = (+0x308 == 0)``), on a spectator player 0's (:data:`MIRROR_POWER_LIST_SLOT`). Mine trace
#: btdb_20261017_163720: player 0's Tower Boosts (10817, 18570; not in player 1's loadout) fire a
#: ``CApplyTowerModifierTask`` in the tracker's frame; player 1's Range Boost at 21218 (not in player 0's loadout)
#: fires nothing through the end of the trace (21249): the Tack keeps cooldown 1.51 and range 55.
MIRROR_CHECKED_POWER_CATEGORIES: frozenset[str] = frozenset({"Tower", "Bloon"})
#: [spec-check] the player whose power list a spectator's CheckPlayerHasPower reads (see above)
MIRROR_POWER_LIST_SLOT = 0
#: [spec-collect] largest |text effect - pickup| (game px) for a mirror collection
MIRROR_COLLECT_TOL = 3.0
#: [spec-empty] a new bloon within this track distance of a vanished one is its child (a pop or a regrow)
EMPTY_CHILD_DIST = 6.0
#: [park] new bloons whose distance is within this of the nearest predicted parent distance are children of every such
#: parent (stacked parents)
EMPTY_CHILD_TIE = 0.5
#: [park] a popped parent with no new bloon within this track distance left no children: removed by the region
EMPTY_POPPED_CHILD_DIST = 12.0
#: [spec-empty] a task that hit something within this radius (game px) of a vanished bloon may have popped it
EMPTY_HIT_RADIUS = 60.0
#: [park] task classes that never damage a bloon (no hitter veto)
EMPTY_NON_DAMAGE_TASKS: tuple[str, ...] = ("CCollectCollectableTask", "CCollectableTask", "CTextEffectTask")
#: [park] statuses that cannot kill a bloon over time (Regen, Camo): a bloon with only these counts as status-free
EMPTY_BENIGN_STATUSES = STATUS_FLAGS["Regen"] | STATUS_FLAGS["Camo"]
#: [park] empty-region declaration period (ticks) and tolerance of the cadence rule (_MirrorDeriver._cadence)
EMPTY_SYNC_PERIOD = 121
EMPTY_SYNC_TOL = 2
#: [spec-empty] a vanished bloon this close to the largest distance recorded on its route (field, path_index) leaked
EMPTY_LEAK_MARGIN = 15.0


def recorded_air_cursor(aircraft: Iterable[dict[str, Any]]) -> tuple[dict[str, Any], tuple[float, float], bool] | None:
    """[rec-v4] The field's cursor as its FollowPlayer aircraft fly to it: (leader, its movement target ``target_x/y``
    (CAircraft+0x380, game coordinates), whether every FollowPlayer aircraft of the field has the same target). The
    leader is the first FollowPlayer aircraft in manager order. None without a FollowPlayer aircraft (or a NaN
    target)."""
    fol = [a for a in aircraft if int(a.get("mode", 0)) == F.FLIGHT_FOLLOW_PLAYER and not a.get("removed")]
    if not fol:
        return None
    lead = fol[0]
    tx, ty = float(lead["target_x"]), float(lead["target_y"])
    if math.isnan(tx) or math.isnan(ty):
        return None
    agree = all((float(a["target_x"]), float(a["target_y"])) == (tx, ty) for a in fol[1:])
    return lead, (tx, ty), agree


def target_lag(prev: dict[str, Any], cur: dict[str, Any], old: tuple[float, float],
               new: tuple[float, float]) -> int:
    """[rec-v4] Ticks between the frame that first shows a new movement target and the first motion flown toward it:
    0 when the step ``prev -> cur`` (one FollowPlayer step, :func:`_follow_step` at the recorded ``speed``) fits the
    new target better than the old one, else 1 (the target arrived after the tick's motion, e.g. a mirror's event 27
    handled after ``CGame::Process``). AvoidOtherAircraft pushes are not modelled; ties give 0."""
    from bloonsim.constants import DT
    from bloonsim.f32 import f32

    spd = float(cur.get("speed", math.nan))
    if not spd > 0.0:
        spd = float(prev.get("speed", math.nan))
    if not spd > 0.0:
        return 0
    px, py = float(prev["x"]), float(prev["y"])
    cx, cy = float(cur["x"]), float(cur["y"])
    big = (-1e9, 1e9, -1e9, 1e9)
    errs = []
    for tx, ty in (new, old):
        nx, ny = _follow_step(px, py, tx, ty, f32(spd), f32(DT), big)
        errs.append(math.hypot(nx - cx, ny - cy))
    return 1 if errs[1] < errs[0] else 0


class _AircraftCursor:
    """[rec-v4] ``SetCursor`` from the recorded movement targets (trace v4 ``aircraft`` records), per field.

    ``CAircraftManager::Input`` @0x100101ebc gives every FollowPlayer aircraft (+0x340 == 4) of the local player the
    cursor (``SetMovementTarget``, +0x380); ``NetworkTick`` @0x10029febc sends it (relative to the user tower) as event
    27 and the mirror's ``HandleEvent<27>`` @0x10021d366 sets it on that aircraft. So the recorded target of a field's
    FollowPlayer aircraft is the cursor the sim needs: whenever the leader's target (:func:`recorded_air_cursor`)
    changes in frame ``t`` -> ``SetCursor(target)`` by that field's player at ``t`` (the local player's Input runs
    before the tick), or at ``t + 1`` on another field when the step into frame ``t`` was still flown toward the old
    target (:func:`target_lag`)."""

    def __init__(self, xform: Any, add: Any, local_slot: int | None) -> None:
        self.xform, self.add, self.local_slot = xform, add, local_slot
        self.last: list[tuple[float, float] | None] = [None, None]
        self.prev: list[dict[int, dict[str, Any]]] = [{}, {}]
        self.seen = [False, False]
        self.n = [0, 0]
        self.n_lag = 0
        self.n_disagree = 0

    def feed(self, fr: Frame, s: int, t: int) -> None:
        self.seen[s] = True
        aircraft = fr.aircraft or []
        got = recorded_air_cursor(aircraft)
        if got is not None:
            lead, tgt, agree = got
            if not agree:
                self.n_disagree += 1
            if tgt != self.last[s]:
                lag = 0
                p = self.prev[s].get(lead["id"])
                if (p is not None and (self.local_slot is None or s != self.local_slot)
                        and int(p.get("mode", 0)) == F.FLIGHT_FOLLOW_PLAYER):
                    old = (float(p["target_x"]), float(p["target_y"]))
                    if old != tgt:
                        lag = target_lag(p, lead, old, tgt)
                cx, cy = _xy(self.xform, s, {"x": tgt[0], "y": tgt[1]})
                self.add(t + lag, s, A.SetCursor(float(cx), float(cy)))
                self.last[s] = tgt
                self.n[s] += 1
                self.n_lag += lag
        self.prev[s] = {a["id"]: a for a in aircraft}

    def finish(self, notes: list[str]) -> None:
        if not any(self.seen):
            return
        notes.append(f"aircraft (trace v4): {self.n[0]} / {self.n[1]} SetCursor on field 0 / 1 from the recorded "
                     f"movement targets of FollowPlayer aircraft ({self.n_lag} one tick later: the step into the frame "
                     f"still flew toward the old target); the fire-sample cursor solver is not used")
        if self.n_disagree:
            notes.append(f"aircraft: {self.n_disagree} frames where the FollowPlayer aircraft of one field had "
                         "different movement targets (the cursor over a user tower's placement rect is skipped per "
                         "aircraft); the sim drives them all with the leader's cursor")


class _AircraftCommands:
    """[fix-air] ``TowerCommand`` inputs from the recorded aircraft state (trace v4), per aircraft (by id).

    * a new flight mode (+0x340) in frame ``t`` -> ``TowerCommand(parent, "flight_mode", (name,))`` at ``t``: the
      upgrade panel's button, ``CTowerUpgradeScreen_Tablet::ChangeFlightMode`` @0x1006cc6a4 (the next entry of
      +0x460 AvailableFlightModes), sets the patrol points to the aircraft's position (+0x3b0..+0x3bc, idx +0x3c0 = 0)
      and ``SetFlightMode(mode, true)`` @0x10029dd86 before the tick's motion (real trace btdb_20261017_213437:
      LockInPlace at 3041 and Pursuit at 3478, both with patrol = the position at the end of the previous frame);
      the movement target +0x380 is kept.
    * LockInPlace: a new movement target in frame ``t`` -> ``TowerCommand(parent, "move_target", (x, y))`` at ``t``
      (``t + 1`` on a mirror field when the step into ``t`` still flew toward the old target, :func:`target_lag`).
      For LockInPlace (and Patrol) ChangeFlightMode opens the ``AircraftPathScreen``; its ``Input`` @0x1004ada4e
      calls ``UpdatePoint(GetPosition(0, 3), true)`` @0x1004ad7b6 on the mouse release (touch state 8), which (state
      2 = LockInPlace) calls ``SetMovementTarget(point)`` @0x10029fe76 and closes the screen. The release point
      (eTouchType 3) is not recorded, the target is (trace: 3169, target (391.14548, 164.69545), the step of 3169
      already flies to it).
    * Patrol: new patrol points (+0x3b0 / +0x3b8) other than the ChangeFlightMode reset -> ``TowerCommand(parent,
      "patrol", (ax, ay, bx, by))`` at ``t`` (``UpdatePoint`` state 1: ``SetFlightMode(2)``, both points, idx 0).
      UNVERIFIED: no Patrol in a v4 trace yet.
    * FollowPath (Ace): a new ``path_index`` -> ``TowerCommand(parent, "flight_path", (delta,))`` (ChangeFlightMode
      mode 1: ``SwitchToPath((path + delta) mod 3, false)``). UNVERIFIED in a v4 trace.

    The parent is the aircraft's ``parent_id`` tower (its placement ordinal); the command acts on the tower's first
    aircraft, so only ``child_index`` 0 is derived (others are counted in a note), and RedeployTower transitions
    (the Chinook pick-up and its automatic return) are not commands. FollowPlayer targets stay
    :class:`_AircraftCursor`'s (``SetCursor``). UNVERIFIED: the order of a switch back to FollowPlayer and that frame's
    cursor (no such switch in a v4 trace yet)."""

    def __init__(self, xform: Any, add: Any, local_slot: int | None) -> None:
        self.xform, self.add, self.local_slot = xform, add, local_slot
        self.prev: list[dict[int, dict[str, Any]]] = [{}, {}]
        self.n: dict[str, int] = {}
        self.n_skipped = 0
        self.n_lag = 0

    def _cmd(self, t: int, s: int, ref: Any, name: str, args: tuple[Any, ...]) -> None:
        self.add(t, s, A.TowerCommand(ref, name, args))
        self.n[name] = self.n.get(name, 0) + 1

    def _pt(self, s: int, x: float, y: float) -> tuple[float, float]:
        px, py = _xy(self.xform, s, {"x": x, "y": y})
        return float(px), float(py)

    def feed(self, fr: Frame, s: int, t: int, towers: dict[int, "_TowerTrack"]) -> None:
        cur: dict[int, dict[str, Any]] = {}
        for a in fr.aircraft or []:
            if a.get("removed"):
                continue
            cur[a["id"]] = a
            p = self.prev[s].get(a["id"])
            if p is None:
                continue  # placement / launch: the initial state comes with the aircraft
            mode, pmode = int(a.get("mode", 0)), int(p.get("mode", 0))
            tgt = (float(a.get("target_x", 0.0)), float(a.get("target_y", 0.0)))
            ptgt = (float(p.get("target_x", 0.0)), float(p.get("target_y", 0.0)))
            pk = ("patrol_ax", "patrol_ay", "patrol_bx", "patrol_by")
            pat = tuple(float(a.get(k, 0.0)) for k in pk)
            ppat = tuple(float(p.get(k, 0.0)) for k in pk)
            path, ppath = int(a.get("path_index", 0)), int(p.get("path_index", 0))
            changed = (mode != pmode or (mode == F.FLIGHT_LOCK_IN_PLACE and tgt != ptgt)
                       or (mode == F.FLIGHT_PATROL and pat != ppat)
                       or (mode == F.FLIGHT_FOLLOW_PATH and path != ppath and not a.get("use_target_path")))
            if not changed:
                continue
            tr = towers.get(int(a.get("parent_id", 0)))
            if tr is None or tr.ref is None or int(a.get("child_index", 0)) != 0:
                self.n_skipped += 1
                continue
            ref = tr.ref
            if mode != pmode:
                name = F.FLIGHT_MODES.get(mode)
                # RedeployTower (0x10) is the Chinook's pick-up flight (its own UI path, not a flight-mode button);
                # UpdateMotion 0x10029e865 / 0x10029ec08 restores +0x344 by itself afterwards: neither is a command
                if name is None or F.FLIGHT_REDEPLOY in (mode, pmode):
                    self.n_skipped += 1
                    continue
                self._cmd(t, s, ref, "flight_mode", (name,))
                reset = (float(p["x"]), float(p["y"])) * 2
                if mode == F.FLIGHT_PATROL and pat != reset:
                    ax, ay = self._pt(s, pat[0], pat[1])
                    bx, by = self._pt(s, pat[2], pat[3])
                    self._cmd(t, s, ref, "patrol", (ax, ay, bx, by))
                if mode == F.FLIGHT_LOCK_IN_PLACE and tgt != ptgt:
                    self._cmd(t, s, ref, "move_target", self._pt(s, *tgt))
                continue
            if mode == F.FLIGHT_LOCK_IN_PLACE:
                lag = 0
                if self.local_slot is None or s != self.local_slot:
                    lag = target_lag(p, a, ptgt, tgt)
                self.n_lag += lag
                self._cmd(t + lag, s, ref, "move_target", self._pt(s, *tgt))
            elif mode == F.FLIGHT_PATROL:
                ax, ay = self._pt(s, pat[0], pat[1])
                bx, by = self._pt(s, pat[2], pat[3])
                self._cmd(t, s, ref, "patrol", (ax, ay, bx, by))
            else:
                self._cmd(t, s, ref, "flight_path", ((path - ppath) % 3,))
        self.prev[s] = cur

    def finish(self, notes: list[str]) -> None:
        if not self.n and not self.n_skipped:
            return
        parts = ", ".join(f"{v} {k}" for k, v in sorted(self.n.items())) or "none"
        notes.append(f"aircraft (trace v4): TowerCommand from the recorded flight state: {parts}"
                     + (f" ({self.n_lag} one tick later on a mirror)" if self.n_lag else "")
                     + (f"; {self.n_skipped} changes not derived (not the tower's first aircraft / unknown mode)"
                        if self.n_skipped else ""))


class _MirrorDeriver:
    """[spectator] The mirror-only inputs of :func:`derive_actions` ([spec-collect], [spec-empty], [spec-heli])."""

    def __init__(self, gd: "GameData | None", xform: Any, add: Any, local_slot: int | None,
                 underground: Any = None) -> None:
        self.gd, self.xform, self.add, self.local_slot = gd, xform, add, local_slot
        self.underground = underground  # [spec-heli] fn(slot, path_index, distance) -> bool, or None
        self.texts: list[set[Any]] = [set(), set()]
        self.picks: list[dict[Any, tuple[float, float]]] = [{}, {}]
        self.hover: list[bool] = [False, False]
        self.bloons: list[dict[int, dict[str, Any]]] = [{}, {}]
        self.tasks: list[dict[Any, tuple[Any, bool, int, int]]] = [{}, {}]  # ptr -> _task_key, previous frame
        self.live: list[dict[Any, Any]] = [{}, {}]  # ptr -> vtable of the previous frame's live tasks
        self.max_dist: list[dict[int, float]] = [{}, {}]  # route (path_index) -> largest recorded distance
        self.empty: list[tuple[int, int, str, float, int]] = []  # (tick, slot, bloon, distance, route)
        self.pp: list[dict[int, float]] = [{}, {}]  # bloon id -> distance two frames back (its last step)
        #: [spec-empty] per frame with vanished bloons: (tick, slot, [(candidate, "sync" | "plain" | "popped")])
        self.frames_empty: list[tuple[int, int, list[tuple[tuple[int, int, str, float, int], str]]]] = []
        self.sync_ticks: list[list[int]] = [[], []]  # [park] frames with a removal that cannot be a DoT death
        self.pending: list[tuple[int, int, list[tuple[int, int, str, float, int]]]] = []  # statused-Red-only frames
        self.air: dict[tuple[int, int], list[tuple[int, float, float, float]]] = {}
        self.air_range: dict[tuple[int, int], float | None] = {}  # (slot, aircraft id) -> TargetRange (game px)
        self.bxy: list[dict[int, Any]] = [{}, {}]  # [spec-heli] tick -> (n, 2) float32 live unpopped bloon positions
        self.n_gap = 0
        self.n_collect = 0
        self._air_kind: dict[tuple[str, tuple[int, ...]], float | None] = {}

    # ---- per frame ----
    def feed(self, fr: Frame, nm: Any, cmap: dict[int, str], towers: dict[int, _TowerTrack]) -> None:
        s, t = fr.slot, fr.tick
        if self.local_slot is not None and s == self.local_slot:
            # [client] the local field is authoritative: no mirror inputs (a spectator's local_slot is -1), but
            # [click-collect] the local player's tap on a pickup leaves the same picture as a mirror's collection (the
            # pickup turns into a text effect with no hover pull): glacier 224338 field 0 frame 1799, +60 with no
            # input derived before
            self._collect(fr, s, t, cmap)
            return
        self._collect(fr, s, t, cmap)
        self._empty(fr, s, t, cmap)
        # v1-v3 frames only: the fire-sample solver ([spec-heli], follow_player_cursor) plus heli_gap_plan for long
        # fire gaps; a v4 frame (fr.aircraft recorded, Trace.has_aircraft) gets its cursor from _AircraftCursor only
        if self.gd is not None and fr.aircraft is None and (self.local_slot is None or s != self.local_slot):
            self._aircraft(fr, s, t, nm, cmap, towers)
            if any(k[0] == s for k in self.air):  # [spec-heli] the field's bloons, for the no-fire constraint
                import numpy as np

                ug = self.underground
                self.bxy[s][t] = np.array([(float(b["x"]), float(b["y"])) for b in fr.bloons
                                           if not b.get("removed") and not _popped(b)
                                           and not (ug is not None and ug(s, int(b.get("path_index", 0) or 0),
                                                                          float(b["distance"])))],
                                          dtype=np.float32).reshape(-1, 2)
        self.tasks[s] = {k.get("ptr"): _task_key(k) for k in fr.tasks}
        self.live[s] = {k.get("ptr"): k.get("vtable") for k in fr.tasks if not k["dead"]}

    def _collect(self, fr: Frame, s: int, t: int, cmap: dict[int, str]) -> None:
        """[spec-collect] the owner's collection seen on its mirror: the pickup turns into a text effect."""
        hover = False
        picks: dict[Any, tuple[float, float]] = {}
        texts: set[Any] = set()
        new_texts: list[tuple[float, float]] = []
        for k in fr.tasks:
            c = cmap.get(k.get("vtable"), "") if cmap else ""
            if c.endswith("CCollectCollectableTask"):
                hover = True
            elif c.endswith("CCollectableTask"):
                if not k["dead"]:
                    picks[k.get("ptr")] = (float(k["x"]), float(k["y"]))
            elif c.endswith("CTextEffectTask"):
                texts.add(k.get("ptr"))
                if k.get("ptr") not in self.texts[s]:
                    new_texts.append((float(k["x"]), float(k["y"])))
        if new_texts and not hover and not self.hover[s]:
            gone = {p: xy for p, xy in self.picks[s].items() if p not in picks}
            taken: list[tuple[float, float]] = []
            for tx, ty in new_texts:
                for p, (px, py) in list(gone.items()):
                    if abs(px - tx) < MIRROR_COLLECT_TOL and abs(py - ty) < MIRROR_COLLECT_TOL:
                        taken.append((px, py))
                        del gone[p]
                        break
            for px, py in _tap_points(taken, list(picks.values())):
                lx, ly = _xy(self.xform, s, {"x": px, "y": py})
                self.add(t, s, A.CollectAt(lx, ly))
                self.n_collect += 1
        self.picks[s], self.texts[s], self.hover[s] = picks, texts, hover

    def _hitters(self, fr: Frame, s: int, cmap: dict[int, str], newly: list[tuple[float, float]]
                 ) -> list[tuple[float, float]]:
        """[spec-empty] positions of the tasks that hit something this tick and whose hits are not explained by the
        bloons seen newly popped within :data:`EMPTY_HIT_RADIUS` (a hit shows as the popped byte one frame before the
        bloon goes). The hit count of a task is its hits increase / pierce drop / death this tick (a new task: its
        hits, or 1 when born dead). Pickups, text effects and hover pulls never hit ([park] 7990: three Blues kept by
        such tasks gave 68 differences)."""
        old = self.tasks[s]
        r2 = EMPTY_HIT_RADIUS * EMPTY_HIT_RADIUS
        out = []
        for k in fr.tasks:
            if cmap and cmap.get(k.get("vtable"), "").endswith(EMPTY_NON_DAMAGE_TASKS):
                continue
            o = old.get(k.get("ptr"))
            hits, pierce, dead = int(k.get("hits", 0)), int(k.get("pierce", 0)), bool(k.get("dead"))
            if o is None or o[0] != k.get("vtable") or o[1]:
                drop = hits if hits > 0 else (1 if dead else 0)
            else:
                drop = max(hits - o[2], o[3] - pierce, 1 if dead else 0)
            if drop <= 0:
                continue
            kx, ky = float(k["x"]), float(k["y"])
            if sum(1 for px, py in newly if (px - kx) ** 2 + (py - ky) ** 2 < r2) >= drop:
                continue
            out.append((kx, ky))
        return out

    def _empty(self, fr: Frame, s: int, t: int, cmap: dict[int, str] | None = None) -> None:
        """[spec-empty] bloons that vanished without a pop, a child or a leak (rules: :func:`derive_actions`)."""
        cur = {b["id"]: b for b in fr.bloons}
        prev = self.bloons[s]
        if prev:
            new_d = [float(b["distance"]) for b in fr.bloons if b["id"] not in prev]
            # [park] each new bloon is the child of ONE vanished bloon: the one whose predicted distance (last distance
            # + its last step: a DoT pop spawns the child at the moved position in the same frame, 15856) is nearest;
            # stacked parents (ties within EMPTY_CHILD_TIE) all count
            pred = {bid: float(b["distance"]) * 2.0 - self.pp[s].get(bid, float(b["distance"]))
                    for bid, b in prev.items() if bid not in cur}
            parents: set[int] = set()
            for nd in new_d:
                if not pred:
                    break
                best = min(abs(v - nd) for v in pred.values())
                parents.update(vid for vid, v in pred.items()
                               if abs(v - nd) < EMPTY_CHILD_DIST and abs(v - nd) <= best + EMPTY_CHILD_TIE)
            newly = [(float(b["x"]), float(b["y"])) for bid, b in cur.items()
                     if _popped(b) and not (bid in prev and _popped(prev[bid]))]
            hitters = self._hitters(fr, s, cmap or {}, newly)
            r2 = EMPTY_HIT_RADIUS * EMPTY_HIT_RADIUS
            items: list[tuple[tuple[int, int, str, float, int], str]] = []
            for bid, b in prev.items():
                if bid in cur:
                    continue
                cand = (t, s, bloon_name(b["type"]), float(b["distance"]), int(b.get("path_index", 0) or 0))
                red = cand[2] == "Red"
                if _popped(b):
                    # [park] a popped parent (children due next tick) deleted by the region at a sync tick before its
                    # children spawn (12106, 23116): vanished with no new bloon within EMPTY_POPPED_CHILD_DIST
                    if not red and not any(abs(nd - cand[3]) < EMPTY_POPPED_CHILD_DIST for nd in new_d):
                        items.append((cand, "popped"))
                    continue
                if b.get("removed") or float(b.get("health", 1.0)) <= 0.0 or bid in parents:
                    continue
                bx, by = float(b["x"]), float(b["y"])
                # a pop of a bloon with children leaves children (checked above): the hitter veto guards childless Reds
                if red and any((hx - bx) ** 2 + (hy - by) ** 2 < r2 for hx, hy in hitters):
                    continue
                # a bloon with a status may have died of damage over time (glue), but only a childless Red: a DoT death
                # of a bloon with children leaves children (12830, 15370). Regen and Camo cannot kill (11015).
                dot_free = not red or not (int(b.get("status_mask") or 0) & ~EMPTY_BENIGN_STATUSES)
                items.append((cand, "sync" if dot_free else "plain"))
            if items:
                self.frames_empty.append((t, s, items))
        md = self.max_dist[s]
        for b in fr.bloons:
            r = int(b.get("path_index", 0) or 0)
            md[r] = max(md.get(r, 0.0), float(b["distance"]))
        self.pp[s] = {bid: float(b["distance"]) for bid, b in prev.items()}
        self.bloons[s] = cur

    def _leaked(self, cand: tuple[int, int, str, float, int]) -> bool:
        """Within :data:`EMPTY_LEAK_MARGIN` of the largest distance recorded on the bloon's route: a leak.
        [fix-tool2] Against the bloon's own route: mine field 1 route 1 ends at 1497.82, route 0 at 1581.45, and its
        route-1 leaks (21205-21245) were derived as removals with the field-wide largest distance."""
        _t, s, _b, dist, route = cand
        return dist >= self.max_dist[s].get(route, 0.0) - EMPTY_LEAK_MARGIN

    def _sync_frames(self) -> None:
        """[spec-empty] Leaks out first (a leaking bloon also vanishes childless: it must not make a sync frame, mine
        12222), then a frame's removals count when one of them cannot be a DoT death (the sync tick; park trace: 2657,
        2777, 2899, ...); a frame with only statused Reds may still be one by the cadence (:meth:`_cadence`)."""
        for t, s, items in self.frames_empty:
            kept = [(c, k) for c, k in items if not self._leaked(c)]
            if any(k == "sync" for _c, k in kept):
                self.empty.extend(c for c, _k in kept)
                self.sync_ticks[s].append(t)
            elif any(k == "plain" for _c, k in kept):
                self.pending.append((t, s, [c for c, _k in kept]))

    def _cadence(self) -> int:
        """[park] the owner declares empty regions every ~:data:`EMPTY_SYNC_PERIOD` ticks (gaps 118-123 over 93 sync
        ticks): a frame with only statused Reds vanishing 1 or 2 periods (± :data:`EMPTY_SYNC_TOL`) from the
        neighbouring sync ticks of its field is a sync tick too (14523 and 17 similar frames). Returns the count."""
        n = 0
        for t, s, cands in self.pending:
            ticks = self.sync_ticks[s]
            before = [S for S in ticks if S < t]
            after = [S for S in ticks if S > t]
            near = ([before[-1]] if before else []) + ([after[0]] if after else [])
            if any(abs(abs(t - S) - k * EMPTY_SYNC_PERIOD) <= EMPTY_SYNC_TOL for S in near for k in (1, 2)):
                self.empty.extend(cands)
                n += 1
        return n

    def _follow_player_speed(self, parent: str, seq: tuple[int, ...]) -> float | None:
        """AircraftSpeed of the parent's first aircraft when it starts in FollowPlayer, else None."""
        key = (parent, seq)
        if key not in self._air_kind:
            gd = self.gd
            td = gd.towers.get(parent) if gd is not None else None
            lst = (getattr(td, "raw", None) or {}).get("AircraftList") or ()
            spd = None
            if lst:
                aname = str(lst[0]).removesuffix(".tower")
                ad = gd.towers.get(aname)
                raw = (getattr(ad, "raw", None) or {}) if ad is not None else {}
                if raw.get("InitialFlightMode") == "FollowPlayer":
                    spd = float(raw.get("AircraftSpeed", 0.0))
                    try:  # TowerUpgrade AircraftSpeed (Bigger Jets) on the resolved aircraft
                        rt = gd.resolved(parent, seq).aircraft
                        if rt is not None and "AircraftSpeed" in rt.tower_fields:
                            spd = float(rt.tower_fields["AircraftSpeed"])
                    except Exception:  # noqa: BLE001 - an illegal sequence: base speed
                        pass
            self._air_kind[key] = spd
        return self._air_kind[key]

    def _aircraft(self, fr: Frame, s: int, t: int, nm: Any, cmap: dict[int, str],
                  towers: dict[int, _TowerTrack]) -> None:
        """[spec-heli] position samples of FollowPlayer aircraft: the new ``CMultiFireTask`` they own (any new
        positioned non-projectile task when the trace has no class map)."""
        listed = {tw["id"]: tw for tw in fr.towers if not tw["removed"]}
        old = self.live[s]
        done: set[int] = set()
        for k in fr.tasks:
            aid = k["owner_tower_id"]
            # new: not the same live task in the previous frame (the game reuses task memory: trace 163720 t10896,
            # a new MultiFire at the address of a task that died in 10895)
            if (k["is_projectile"] or aid in listed or aid in done or k["dead"]
                    or old.get(k.get("ptr")) == k.get("vtable")):
                continue
            if cmap and not cmap.get(k.get("vtable"), "").endswith("CMultiFireTask"):
                continue
            x, y = float(k["x"]), float(k["y"])
            if x == 0.0 and y == 0.0:
                continue
            parent = listed.get(aid - 1)
            tr = towers.get(aid - 1)
            if parent is None or tr is None:
                continue
            spd = self._follow_player_speed(nm.tower(parent["type"]), tuple(tr.seq))
            if spd is None or spd <= 0.0:
                continue
            done.add(aid)
            self.air.setdefault((s, aid), []).append((t, x, y, spd))
            if (s, aid) not in self.air_range:
                self.air_range[(s, aid)] = self._aircraft_range(nm.tower(parent["type"]), tuple(tr.seq))

    def _aircraft_range(self, parent: str, seq: tuple[int, ...]) -> float | None:
        """[spec-heli] TargetRange of the parent's aircraft weapon (slot 0; game px as loaded, ``weapons.weapon_range``),
        None if unknown. Range powers and modifiers are not applied."""
        try:
            rt = self.gd.resolved(parent, seq).aircraft
            w = rt.weapons[0] if rt is not None and rt.weapons else None
            r = float(w.params.get("TargetRange")) if w is not None else None
        except Exception:  # noqa: BLE001 - unknown data / illegal sequence
            return None
        return r if r and r > 0 else None

    # ---- end of the trace ----
    def finish(self, notes: list[str]) -> None:
        self._sync_frames()
        n_cadence = self._cadence()
        n_empty = 0
        for t, s, bname, dist, _route in self.empty:
            self.add(t, s, A.RemoveBloon(bname, dist))
            n_empty += 1
        n_cur, worst, n_used = 0, 0.0, 0
        by_slot: dict[int, list[list[tuple[int, float, float, float]]]] = {}
        for (s, _aid), samples in sorted(self.air.items()):
            by_slot.setdefault(s, []).append(samples)
        for s, seqs in sorted(by_slot.items()):
            origin = (0.0, 0.0)
            if self.xform is not None:
                lx, ly = self.xform(s, 0.0, 0.0)
                origin = (-float(lx), -float(ly))
            # one cursor drives every FollowPlayer aircraft of the player: it is solved from one leader at a time
            # (the earliest-placed aircraft still being sampled; the next one takes over after its last sample)
            covered = -1
            overlap = False
            for samples in sorted(seqs, key=lambda q: q[0][0]):
                use = [p for p in samples if p[0] > covered]
                overlap = overlap or len(use) < len(samples)
                if len(use) < 2:
                    continue
                n_used += 1
                aid = next(k[1] for k, v in self.air.items() if v is samples)
                gaps = [b[0] - a[0] for a, b in zip(samples, samples[1:]) if b[0] > a[0]]
                cd = min(gaps) if gaps else 1  # the weapon's shortest observed fire interval
                pos = (use[0][1], use[0][2])
                for i, ((t0, _x0, _y0, spd), (t1, x1, y1, _s1)) in enumerate(zip(use, use[1:])):
                    plan = None
                    if t1 - t0 >= HELI_GAP_TICKS and i + 3 < len(use):
                        plan = heli_gap_plan(pos, t0, [(p[0], p[1], p[2]) for p in use[i + 1:i + 4]], spd, origin,
                                             self.bxy[s].get, self.air_range.get((s, aid)), cd)
                    if plan is not None:
                        cursors, pos, err = plan
                        self.n_gap += 1
                    else:
                        cx, cy, pos, err = follow_player_cursor(pos, (x1, y1), t1 - t0, spd, origin)
                        cursors = [(t0, cx, cy)]
                    for tc, cx, cy in cursors:
                        lx, ly = _xy(self.xform, s, {"x": cx, "y": cy})
                        self.add(tc, s, A.SetCursor(lx, ly))
                        n_cur += 1
                    worst = max(worst, err)
                covered = use[-1][0]
            if overlap:
                notes.append(f"spectator: several FollowPlayer aircraft at once on field {s}: the cursor follows one "
                             "leader at a time; avoidance between aircraft (AvoidOtherAircraft) is not inverted")
        if self.air:
            notes.append(f"spectator: {n_cur} SetCursor from the position samples of {n_used} of {len(self.air)} "
                         f"FollowPlayer aircraft (largest error at a sample {worst:.3g} px; {self.n_gap} fire gaps "
                         f"filled from the approach law and the no-fire constraint, heli_gap_plan)")
        notes.append(f"spectator: {self.n_collect} mirror collections (CollectAt), {n_empty} empty-region removals "
                     f"(RemoveBloon, mirror-only; {n_cadence} sync frames found by the declaration cadence)")


def _popped(b: dict[str, Any]) -> bool:
    """The bloon record's popped byte (CBloon +0x2fc)."""
    flags = b.get("flags") or b""
    return len(flags) > 4 and bool(flags[4])


def _task_key(k: dict[str, Any]) -> tuple[Any, bool, int, int]:
    return k.get("vtable"), bool(k.get("dead")), int(k.get("hits", 0)), int(k.get("pierce", 0))


def _follow_step(px: float, py: float, cx: float, cy: float, spd: float, dt: float,
                 rect: tuple[float, float, float, float]) -> tuple[float, float]:
    """One FollowPlayer step in game (world) coordinates, as ``engine.aircraft._generic_move`` (float32):
    ``v = cursor - pos``, ``step = min(|v|^2, speed) * (dt * v/|v|)``, rounded in world units, clamped to the field."""
    from bloonsim.f32 import f32

    vx, vy = f32(cx - px), f32(cy - py)
    len2 = f32(f32(vx * vx) + f32(vy * vy))
    s = len2 if len2 < spd else spd
    ln = f32(math.sqrt(len2))
    dx, dy = (vx, vy) if ln == 0.0 else (f32(vx / ln), f32(vy / ln))
    nx = f32(px + f32(s * f32(dt * dx)))
    ny = f32(py + f32(s * f32(dt * dy)))
    return min(max(nx, rect[0]), rect[1]), min(max(ny, rect[2]), rect[3])


def follow_player_cursor(start: tuple[float, float], end: tuple[float, float], n: int, speed: float,
                         origin: tuple[float, float] = (0.0, 0.0)) -> tuple[float, float, tuple[float, float], float]:
    """[spec-heli] A constant cursor (game coordinates, float32) that takes a FollowPlayer aircraft from ``start`` to
    ``end`` in ``n`` ticks (``engine.aircraft``: no other aircraft nearby, no map clamp hit). Returns
    ``(cx, cy, reached, error)``.

    The flight goes straight at the cursor and never overshoots it (``step <= |v|`` while ``|v| * dt < 1``, and the
    speed cap 85-120 px/s keeps the step below 2 px), so the cursor lies on the ray start -> end at a distance ``L``
    and the distance covered in ``n`` ticks grows with ``L``: ``L`` is found by bisection. Past full speed
    (``|v|^2 >= speed`` throughout) every far cursor gives the same flight; the cursor is then put 100 px beyond
    ``end`` (a far cursor also turns a RotatesToTarget aircraft, ``|v|^2 >= 7000``). Ambiguity left: the real cursor
    moved between the samples and the path in between is not recorded; only the sample positions are matched."""
    from bloonsim.constants import DT
    from bloonsim.f32 import f32

    dt = f32(DT)
    spd = f32(speed)
    sx, sy = float(f32(start[0])), float(f32(start[1]))
    ex, ey = float(f32(end[0])), float(f32(end[1]))
    rect = (origin[0], origin[0] + 240.0, origin[1], origin[1] + 320.0)
    dist = math.hypot(ex - sx, ey - sy)
    if n <= 0 or dist == 0.0:
        return sx, sy, (sx, sy), dist
    ux, uy = (ex - sx) / dist, (ey - sy) / dist

    def fly(length: float) -> tuple[float, float, float, float]:
        cx, cy = float(f32(sx + ux * length)), float(f32(sy + uy * length))
        px, py = sx, sy
        for _ in range(n):
            px, py = _follow_step(px, py, cx, cy, spd, dt, rect)
        return cx, cy, px, py

    def covered(px: float, py: float) -> float:
        return (px - sx) * ux + (py - sy) * uy

    far = dist + 100.0
    best = fly(far)
    if covered(best[2], best[3]) < dist:  # out of reach even at full speed: keep flying at it
        return best[0], best[1], (best[2], best[3]), math.hypot(best[2] - ex, best[3] - ey)
    lo, hi = dist, far
    best_err = math.hypot(best[2] - ex, best[3] - ey)
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        r = fly(mid)
        e = math.hypot(r[2] - ex, r[3] - ey)
        if e < best_err:
            best, best_err = r, e
        if covered(r[2], r[3]) < dist:
            lo = mid
        else:
            hi = mid
        if hi - lo < 1e-6:
            break
    return best[0], best[1], (best[2], best[3]), best_err


#: [spec-heli] a fire gap (ticks between two position samples) at least this long is filled by :func:`heli_gap_plan`
HELI_GAP_TICKS = 60
#: [spec-heli] largest miss (game px) of the fitted approach cursor at the sample before the fit's two samples
HELI_FIT_TOL = 0.05
#: [spec-heli] the gap needs no plan when the direction from its first sample to the next one and the fitted arrival
#: direction agree to this cosine (the aircraft came straight from the first sample)
HELI_PLAIN_COS = 0.995
#: [spec-heli] candidate start points along the arrival ray are tried every this many ticks of the final leg
HELI_CAND_STRIDE = 3
#: [spec-heli] a step covering at least this fraction of ``speed * dt`` per tick was flown at full speed
HELI_FULL_SPEED_FRAC = 0.99


def heli_gap_plan(pos0: tuple[float, float], t0: int, after: list[tuple[int, float, float]], speed: float,
                  origin: tuple[float, float], bloons: Any = None, target_range: float | None = None,
                  cooldown: int = 1) -> tuple[list[tuple[int, float, float]], tuple[float, float], float] | None:
    """[spec-heli] Cursors for a fire gap of a FollowPlayer aircraft: the aircraft is at ``pos0`` at ``t0`` (game
    coordinates) and fires next at ``after[0]`` (tick, x, y), then at ``after[1]``, ``after[2]``. Returns
    ``([(tick, cx, cy), ...], position reached at after[0], error)`` or None (no plan: use :func:`follow_player_cursor`).

    (b) Approach law. When the samples after the gap are near-stationary they lie on the slow approach to a fixed
    cursor (``|v|^2 < speed``: ``step = |v|^2 * dt`` toward it), which fixes that cursor ``C``
    (``follow_player_cursor`` from ``after[1]`` to ``after[2]``, checked from ``after[0]``) and the arrival direction
    ``u``. Under a constant ``C`` the aircraft came along the ray ``C - u*s``, so the cursor became ``C`` when the
    aircraft stood at some point ``Q`` of that ray, ``T(Q)`` ticks (full speed, then the slow approach; simulated with
    the flight model) before ``after[0]``: the cursor change is back-dated to ``t_c = after[0] - T(Q)``. Between ``t0``
    and ``t_c`` the cursor is ``Q`` (the aircraft flies from ``pos0`` to the start of its final leg). When the samples
    after the gap are flown at full speed instead (step ``speed * dt`` per tick, :data:`HELI_FULL_SPEED_FRAC`), the
    aircraft arrived at ``after[0]`` at full speed along ``after[0] -> after[1]`` and ``C`` is that segment's cursor
    (mine 12012-12638). No plan when the aircraft arrived straight from ``pos0`` (:data:`HELI_PLAIN_COS`: the plain
    solver's constant cursor is right), or when neither fit holds (:data:`HELI_FIT_TOL`).

    (a) Not firing is information: at every tick of the gap at which the weapon is ready (``cooldown`` ticks after
    ``t0``) the aircraft was more than ``target_range`` from every bloon of the previous frame (``bloons(tick)`` ->
    (n, 2) array or None). ``Q`` is chosen among the ray points (every :data:`HELI_CAND_STRIDE` ticks of the final
    leg) with the fewest such violations, then the farthest from ``C``. Limits: underground and camo bloons are not
    told apart (they count as targets), range modifiers are ignored, the holding pattern is a straight flight to ``Q``,
    and other aircraft (AvoidOtherAircraft) are not modelled. Mine trace 11000-11363: the arrival comes from the left
    field edge while the gap's first sample is below the target, so the plain solver kept the Heli over the bloons and
    the sim fired at 11074."""
    import numpy as np

    from bloonsim.constants import DT
    from bloonsim.f32 import f32

    if len(after) < 3:
        return None
    (t1, x1, y1), (t2, x2, y2), (t3, x3, y3) = after[:3]
    if not (t0 < t1 < t2 < t3):
        return None
    dt, spd = f32(DT), f32(speed)
    rect = (origin[0], origin[0] + 240.0, origin[1], origin[1] + 320.0)

    def fly(p: tuple[float, float], cur: tuple[float, float], n: int, out: list | None = None) -> tuple[float, float]:
        px, py = p
        for _ in range(n):
            px, py = _follow_step(px, py, cur[0], cur[1], spd, dt, rect)
            if out is not None:
                out.append((px, py))
        return px, py

    cx, cy, _r, err = follow_player_cursor((x2, y2), (x3, y3), t3 - t2, speed, origin)
    slow = err <= 1e-3 and math.hypot(cx - x3, cy - y3) < math.sqrt(float(spd))
    if slow:  # the slow approach to a fixed cursor: it must also explain the step after[0] -> after[1]
        q = fly((x1, y1), (cx, cy), t2 - t1)
        if math.hypot(q[0] - x2, q[1] - y2) > HELI_FIT_TOL:
            return None
    else:
        # full speed through after[0] -> after[1] (|v|^2 >= speed: the step is speed * dt per tick): the aircraft
        # arrived at after[0] at full speed along that direction; the cursor is the next segment's
        if math.hypot(x2 - x1, y2 - y1) < HELI_FULL_SPEED_FRAC * (t2 - t1) * float(spd) * float(dt):
            return None
        cx, cy, _r, err = follow_player_cursor((x1, y1), (x2, y2), t2 - t1, speed, origin)
        if err > 1e-3:
            return None
    d1 = math.hypot(cx - x1, cy - y1)
    dp = math.hypot(x1 - pos0[0], y1 - pos0[1])
    if d1 <= 0.0 or dp <= 0.0:
        return None
    ux, uy = (cx - x1) / d1, (cy - y1) / d1
    if ((x1 - pos0[0]) * ux + (y1 - pos0[1]) * uy) / dp > HELI_PLAIN_COS:
        return None  # it arrived straight from pos0: a constant cursor from t0 explains the gap
    # farthest start of the final leg inside the field along -u
    smax = 1e9
    for comp, lo, hi, c in ((ux, rect[0], rect[1], cx), (uy, rect[2], rect[3], cy)):
        if comp > 1e-9:
            smax = min(smax, (c - lo) / comp)
        elif comp < -1e-9:
            smax = min(smax, (c - hi) / comp)
    smax = max(0.0, min(smax, 1000.0))
    traj = [(float(f32(cx - ux * smax)), float(f32(cy - uy * smax)))]
    cap = (t1 - t0) + 2000
    while math.hypot(traj[-1][0] - cx, traj[-1][1] - cy) > d1 and len(traj) <= cap:
        traj.append(fly(traj[-1], (cx, cy), 1))
    n_leg = len(traj) - 1
    if math.hypot(traj[-1][0] - cx, traj[-1][1] - cy) > d1 + 1e-3:
        return None
    ready = range(t0 + max(1, cooldown), t1)

    def violations(path: list[tuple[float, float]]) -> int:
        """path[i] = position at the start of tick t0 + 1 + i"""
        if target_range is None or bloons is None:
            return 0
        n = 0
        r2 = target_range * target_range
        for t in ready:
            b = bloons(t - 1)
            if b is None or not len(b):
                continue
            px, py = path[t - t0 - 1]
            if float(np.min((b[:, 0] - px) ** 2 + (b[:, 1] - py) ** 2)) <= r2:
                n += 1
        return n

    best = None
    for k in list(range(0, n_leg + 1, HELI_CAND_STRIDE)) + [n_leg]:
        tc = t1 - (n_leg - k)
        if tc < t0:
            continue
        qk = traj[k]
        path: list[tuple[float, float]] = []
        p = fly(pos0, qk, tc - t0, path)
        fly(p, (cx, cy), t1 - tc, path)
        key = (violations(path), -math.hypot(qk[0] - cx, qk[1] - cy), tc)
        if best is None or key < best[0]:
            best = (key, k, tc, qk)
    if best is None:
        return None
    _key, _k, tc, qk = best
    p = fly(pos0, qk, tc - t0)
    fx, fy, reached, err = follow_player_cursor(p, (x1, y1), t1 - tc, speed, origin)
    if tc == t0:
        return [(t0, fx, fy)], reached, err
    return [(t0, qk[0], qk[1]), (tc, fx, fy)], reached, err


class SpectatorMessageScan:
    """[spectator] Ticks at which a spectator received an ``SHostStartingARound`` (network event 13), from a trace.

    ``HandleHostStartingARound`` @0x1004dbd36 reseeds every tower on arrival (ReSeedTowers @0x1004dbe0f, both fields,
    one Lehmer-16807 sequence from 1, ES §7.2), then ``AddTimer`` @0x1004d2ade adds the round timer unless a timer
    for that round fires earlier (0x1004d2b3e-0x1004d2b4c: dropped when its remaining time is larger). Two signals:

    * timer: a ``timer`` record first seen with ``elapsed == dt`` (AddTimer sets 0, the same tick's
      UpdateRoundStartTimer adds dt) that is not in the trace's first frame (the local StartGame round-1 timer);
    * reseed: a tower RNG reset to the reseed sequence. Every tower listed in both this and the previous tick's frames
      (both fields) holds a reseed value ``x_j`` advanced by at most ``max_draws`` MINSTD draws, the indices ``j``
      run strictly upwards in reseed order (slot 0's towers, then slot 1's, each in vector order: one sequence over
      the whole of both fields), and at least one of them went back in that sequence (``(j, k)`` not reachable from
      its previous ``(j, k')`` by draws only, or it was not a reseed value before). A message whose timer was dropped
      is seen this way only (park trace t2777).
      [fix-tool2] A tower upgraded in that frame does not take part: a mirror's upgrade sets the owner's tower RNG
      (event 17), which can itself be a reseed value plus a draw (mine trace t11925: Tack 813645569 = ``x_6`` + one
      MINSTD draw, read as a reseed, shifted every tower's RNG).

    A message that changes nothing (no towers, or no tower drew since the last reseed and no timer was kept) is not
    seen, and has no effect to reproduce."""

    def __init__(self, max_draws: int = 16, max_index: int = 400) -> None:
        from bloonsim.constants import DT
        from bloonsim.f32 import f32
        from bloonsim.rng import lehmer16807_next

        self.dt = f32(DT)
        self.table: dict[int, tuple[int, int]] = {}
        x = 1
        for j in range(1, max_index + 1):
            x = lehmer16807_next(x)
            if x < 2:
                x = 1
            v = x
            for k in range(max_draws + 1):
                self.table.setdefault(v, (j, k))
                v = minstd_next(v)
        #: tick -> (slot, vector index, tower id) -> rng (the key orders the towers as ReSeedTowers walks them)
        self.rngs: dict[int, dict[tuple[int, int, int], int]] = {}
        #: tick -> (round, threshold) of each newly added timer, in round order ([client] the threshold is the guest's
        #: converted ``hostTime - myGameTime``)
        self.timer_ticks: dict[int, list[tuple[int, float]]] = {}
        self.first_tick: int | None = None
        self.levels: dict[tuple[int, int], tuple[int, int]] = {}  # (slot, tower id) -> (ul0, ul1), last frame
        self.upgraded: dict[int, set[tuple[int, int]]] = {}  # tick -> (slot, tower id) upgraded in that frame
        self.prev_timers: dict[int, set[tuple[int, float]]] = {}  # slot -> (round, threshold) of its last frame

    def feed(self, fr: Frame) -> None:
        if self.first_tick is None:
            self.first_tick = fr.tick
        d = self.rngs.setdefault(fr.tick, {})
        i = 0
        for tw in fr.towers:
            if tw["removed"]:
                continue
            d[(fr.slot, i, tw["id"])] = int(tw["rng"])
            i += 1
            key = (fr.slot, tw["id"])
            lv = (int(tw.get("ul0", 0)), int(tw.get("ul1", 0)))
            if key in self.levels and self.levels[key] != lv:
                self.upgraded.setdefault(fr.tick, set()).add(key)
            self.levels[key] = lv
        prev = self.prev_timers.get(fr.slot, set())
        cur = {(int(tm["round"]), float(tm["threshold"])) for tm in fr.timers}
        self.prev_timers[fr.slot] = cur
        if fr.tick != self.first_tick:
            for tm in fr.timers:
                key = (int(tm["round"]), float(tm["threshold"]))
                # [held] a message handled while the match is held (``HeldFrames``) adds its timer with elapsed 0 and
                # no update runs: swan_lake 031458, (30, 0.0001) and (31, 56.80) added during the hold t39724-40055
                if key not in prev and float(tm["elapsed"]) in (self.dt, 0.0):
                    self.timer_ticks.setdefault(fr.tick, []).append(key)

    def _reset(self, prev: dict[tuple[int, int, int], int], cur: dict[tuple[int, int, int], int],
               skip: set[tuple[int, int]] = frozenset()) -> bool:
        """Whether ``cur`` (this tick) shows a reseed relative to ``prev``; towers in ``skip`` (slot, id: upgraded in
        this frame) do not count."""
        old = {(k[0], k[2]): v for k, v in prev.items()}
        both = sorted(k for k in cur if (k[0], k[2]) in old and (k[0], k[2]) not in skip)
        if not both:
            return False
        evidence = False
        last_j = 0
        for k in both:
            jk = self.table.get(cur[k])
            if jk is None or jk[0] <= last_j:  # not on the sequence, or not one sequence across the fields
                return False
            last_j = jk[0]
            pv = old[(k[0], k[2])]
            pjk = self.table.get(pv)
            if cur[k] != pv and not (pjk is not None and pjk[0] == jk[0] and pjk[1] <= jk[1]):
                evidence = True
        return evidence

    def result(self) -> list[tuple[int, int, str, float | None]]:
        """(tick, round or 0, "timer" | "reseed" | "timer+reseed", the timer's threshold or None) in tick order, one
        entry per new timer (several messages handled in one frame: a held match)."""
        out = []
        ticks = sorted(self.rngs)
        reseed = {t for a, t in zip(ticks, ticks[1:])
                  if t == a + 1 and self._reset(self.rngs[a], self.rngs[t], self.upgraded.get(t, set()))}
        for t in sorted(reseed | set(self.timer_ticks)):
            how = "+".join(w for w, ok in (("timer", t in self.timer_ticks), ("reseed", t in reseed)) if ok)
            for r, thr in sorted(self.timer_ticks.get(t) or [(0, None)]):
                out.append((t, r, how, thr))
        return out


#: [rhs] NumPersists of the Red Hot Spikes projectile (TrackPower_RedHotSpikes.weapon, ES §9.4): a pile is first seen
#: with its full pierce
TRACK_PILE_PIERCE = 20


def _is_track_power(gd: "GameData | None", pname: str) -> bool:
    """A power placed on the track as a tower that fires once (Red Hot Spikes: Category "Track")."""
    p = gd.powers.get(pname) if gd is not None else None
    return p is not None and p.category == "Track"


def _new_track_power_piles(fr: Frame, old: set[Any]) -> list[tuple[float, float]]:
    """[rhs] Game positions of the live projectiles first seen in ``fr`` whose owner is not a listed tower or aircraft
    (the power tower is already destroyed) or that hold the pile's full pierce: owner-less full-pierce ones first, then
    full-pierce ones of a listed owner, then the other owner-less ones. [rhs-mirror] A mirror's power tower can carry
    the id of a listed tower: e10_match13 swamp trace, opponent field, the Red Hot Spikes uses of frames 3723 and
    22662 leave one new pierce-20 projectile each, owned by the BananaFarm ids 611 / 626, and no owner-less one."""
    tids = {tw["id"] for tw in (*fr.towers, *(fr.aircraft or ()))}
    cands = [(k["owner_tower_id"] in tids, int(k.get("pierce", 0)) != TRACK_PILE_PIERCE, k) for k in fr.tasks
             if k["is_projectile"] and not k["dead"] and k.get("ptr") not in old]
    cands = sorted((c for c in cands if not (c[0] and c[1])), key=lambda c: (c[1], c[0]))
    return [(float(k["x"]), float(k["y"])) for _, _, k in cands]


def _tap_points(taken: list[tuple[float, float]], left: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """[exact] Tap points that collect exactly the pickups ``taken`` in one frame and none of ``left`` (still listed):
    a tap collects every pickup within CLICK_COLLECT_RADIUS (``collectables.collect_at``). A tap at each taken pickup
    when no left one is in range of those; else the one point (1 px grid) farthest inside that bound (sprinkler
    trace 042118 t13382: three pickups gone, a fourth 24.5 from one of them stays: one tap between the three)."""
    from bloonsim.engine.collectables import CLICK_COLLECT_RADIUS as R

    def d(a: tuple[float, float], b: tuple[float, float]) -> float:
        return math.hypot(a[0] - b[0], a[1] - b[1])

    if not taken or not any(d(a, b) <= R for a in taken for b in left):
        return taken
    best, at = 0.0, None
    x0, x1 = int(min(a[0] for a in taken) - R), int(max(a[0] for a in taken) + R)
    y0, y1 = int(min(a[1] for a in taken) - R), int(max(a[1] for a in taken) + R)
    for x in range(x0, x1 + 1):
        for y in range(y0, y1 + 1):
            p = (float(x), float(y))
            m = min(R - max(d(p, a) for a in taken), min((d(p, b) - R for b in left), default=R))
            if m > best:
                best, at = m, p
    return [at] if at is not None else taken


def _xy(xform: Any, slot: int, tw: dict[str, Any]) -> tuple[float, float]:
    """A recorded tower position in the sim's side-local coordinates (``xform``: game -> local, see
    ``trace.diff.rect_xform``; None = the trace already holds local coordinates)."""
    x, y = float(tw["x"]), float(tw["y"])
    if xform is not None:
        x, y = xform(slot, x, y)
    return float(x), float(y)


def _recorded_balance(tw: dict[str, Any]) -> float | None:
    """[s-bank] The tower's bank balance from its weapon records (trace v5 ``balance``; NaN = not a bank), or None
    when no weapon records one."""
    for w in tw.get("weapons") or ():
        b = w.get("balance")
        if b is not None and not math.isnan(float(b)):
            return float(b)
    return None


#: [s-powers] task ``Type`` of a track power's root task -> the C++ class the recorder names for it (``classes``)
TRACK_TASK_CLASSES: dict[str, str] = {
    "Projectile": "CProjectile", "Effect": "CEffectTask", "TimerFire": "CTimerFireTask",
    "FireOverTime": "CFireOverTimeTask", "ScreenWipe": "CScreenWipeTask", "AreaOfEffect": "CAreaOfEffectTask",
    "MultiFire": "CMultiFireTask", "CreateAtPathPoint": "CCreateAtPathPointTask",
}


def track_power_signature(gd: "GameData", pname: str) -> tuple[frozenset[str], int | None] | None:
    """[s-powers] (root task classes, root pile pierce) of a track power: what its first frame of tasks shows.
    None for a power without a weapon or outside the Track category."""
    pd = gd.powers.get(pname)
    if pd is None or pd.category != "Track":
        return None
    from bloonsim.match.powers import power_weapon

    w = power_weapon(gd, pd)
    if w is None:
        return None
    classes = set()
    pierce = None
    for task in w.tasks:
        c = TRACK_TASK_CLASSES.get(getattr(task, "type", ""))
        if c:
            classes.add(c)
        if getattr(task, "type", "") == "Projectile":
            pierce = int(task.params.get("NumPersists", 0) or 0)
    return frozenset(classes), pierce


def sandbox_power_uses(frames: Iterable[Frame], names: Names | Any, gd: "GameData", classes: Any,
                       slot: int | None = None) -> list[tuple[int, int, str, int, float | None, float | None]]:
    """[s-powers] The power uses of a Sandbox trace as ``(tick, slot, power, owner id, x, y)`` in game coordinates
    (x, y None for an InstantUse power): :class:`_SandboxPowers` over the frames, without the other inputs."""
    out: list[tuple[int, int, str, int, float | None, float | None]] = []
    get_names = names if callable(names) else (lambda: names)
    get_classes = classes if callable(classes) else (lambda: classes)

    def add(tick: int, player: int, action: A.Action, late: bool = False, **_: Any) -> None:
        a = action
        out.append((tick, player, a.power, sp.last_owner, a.x, a.y))

    sp = _SandboxPowers(gd, None, add, [])
    prev: list[set[Any]] = [set(), set()]
    for fr in frames:
        s = fr.slot
        if s not in (0, 1) or (slot is not None and s != slot):
            continue
        c = get_classes() or {}
        sp.feed(fr, s, fr.tick, get_names(), lambda vt: c.get(vt), prev[s])
        prev[s] = {k.get("ptr") for k in fr.tasks}
    return out


class _SandboxPowers:
    """[s-powers] Power uses of a Sandbox field, read from the frames (the trackers' ``uses`` never move there:
    session S trace, nine activations at 0). A use is the first frame listing tasks of an owner id that is no tower
    or aircraft ever listed on the field and no earlier power owner (the power tower: added with +0x33c by
    FirePowerTasks and removed after its weapon fired, never recorded). The power: the tracker whose ``elapsed``
    was reset in that frame (Lightning Bolts 4 s, Juggerlanche 8 s, Glue Storm 20 s, ...), else the MaxCooldown 0
    power (Red Hot Spikes, the bundles, the glues, Monkey Acid, Pineapples: their tracker stays at 0) whose root
    task classes are all among the new tasks and whose pile pierce (NumPersists) matches, the largest such root set
    first (Monkey Glue = Effect + Projectile 40 over Even Better Bundles = Projectile 40). The drop point of a
    PlacementMode Tower power is the first positioned new task of the owner (the pile / blob / Pineapple timer /
    Lightning Bolts' effect at the launch position); InstantUse powers take no position."""

    def __init__(self, gd: "GameData", xform: Any, add: Any, notes: list[str], late: Any = None) -> None:
        self.gd = gd
        self.xform = xform
        self.add = add
        self.notes = notes
        self.late = late or (lambda pname: False)
        self.known: list[set[int]] = [set(), set()]
        self.owners: list[set[int]] = [set(), set()]
        self.elapsed: list[dict[int, float]] = [{}, {}]
        self.sigs: dict[str, tuple[frozenset[str], int | None]] = {}
        self.count = 0
        self.last_owner = 0

    def _sig(self, pname: str) -> tuple[frozenset[str], int | None] | None:
        if pname not in self.sigs:
            s = track_power_signature(self.gd, pname)
            if s is None:
                return None
            self.sigs[pname] = s
        return self.sigs[pname]

    def feed(self, fr: Frame, s: int, t: int, nm: Any, cls_of: Any, prev_ptrs: set[Any]) -> None:
        known = self.known[s]
        known.update(tw["id"] for tw in fr.towers)
        known.update(a["id"] for a in fr.aircraft or ())
        new: dict[int, list[dict[str, Any]]] = {}
        for k in fr.tasks:
            o = int(k["owner_tower_id"])
            if o == 0 or o in known or o in self.owners[s] or k.get("ptr") in prev_ptrs:
                continue
            new.setdefault(o, []).append(k)
        resets: list[str] = []
        el = self.elapsed[s]
        for pw in fr.powers:
            prev = el.get(pw["key"])
            cur = float(pw["elapsed"])
            if prev is not None and cur < prev - 1e-6:
                resets.append(nm.power(pw["key"]))
            el[pw["key"]] = cur
        if not new:
            return
        tracked = [nm.power(pw["key"]) for pw in fr.powers]
        for o in sorted(new):
            tasks = new[o]
            classes = {(cls_of(k["vtable"]) or "") for k in tasks}
            pierces = {int(k.get("pierce", 0)) for k in tasks if k.get("is_projectile")}
            cands = []
            for pname in tracked:
                sig = self._sig(pname)
                if sig is None:
                    continue
                roots, pierce = sig
                if not all(any(c.endswith(r) for c in classes) for r in roots):
                    continue
                if pierce is not None and pierce not in pierces:
                    continue
                cands.append((pname in resets, len(roots), pname))
            if cands:
                cands.sort(key=lambda c: (c[0], c[1]), reverse=True)
                pname = cands[0][2]
            elif len(resets) == 1:
                pname = resets[0]
            else:
                self.notes.append(f"tick {t}: tasks of unknown owner {o} on field {s} match no track power "
                                  f"({sorted(classes)}, pierce {sorted(pierces)}); no use derived")
                continue
            if pname in resets:
                resets.remove(pname)
            self.owners[s].add(o)
            self.last_owner = o
            self.count += 1
            pd = self.gd.powers[pname]
            if pd.placement_mode == "Tower":
                pos = next((k for k in tasks if float(k["x"]) != 0.0 or float(k["y"]) != 0.0), None)
                if pos is None:
                    self.notes.append(f"tick {t}: power {pname} (owner {o}) on field {s} has no positioned task; "
                                      "no drop point derived")
                    self.add(t, s, A.ActivatePower(pname), self.late(pname))
                    continue
                px, py = _xy(self.xform, s, pos)
                self.add(t, s, A.ActivatePower(pname, px, py), self.late(pname))
            else:
                self.add(t, s, A.ActivatePower(pname), self.late(pname))

    def finish(self) -> None:
        self.notes.append(f"sandbox: {self.count} power uses derived from the power towers' tasks (the Sandbox "
                          "trackers never count uses)")


def sandbox_first_step(gd: "GameData", bloon: str) -> float:
    """Distance a bloon added at distance 0 has after its first BLOONS phase at round 0 (no statuses): the float32
    ``late * speed * dt`` step of ``engine.bloons.process_bloons``."""
    from bloonsim.constants import DT
    from bloonsim.engine.bloons import bloon_speed, late_speed_factor
    from bloonsim.f32 import f32

    return f32(f32(f32(late_speed_factor(0)) * bloon_speed(gd, bloon, 0)) * f32(DT))


def _sandbox_spawn(b: dict[str, Any], gd: "GameData | None", cache: dict[str, float]) -> A.SandboxSpawn | None:
    from bloonsim.constants import STATUS_FLAGS

    name = bloon_name(b["type"])
    # (no full-health test: a spawn can be hit, even popped, in its first tick; real trace tick 6411)
    if gd is None or name not in gd.bloons:
        return None
    step = cache.get(name)
    if step is None:
        step = cache[name] = sandbox_first_step(gd, name)
    if abs(float(b["distance"]) - step) > 1e-5 * max(1.0, step):
        return None
    mask = int(b["status_mask"])
    return A.SandboxSpawn(name, bool(mask & STATUS_FLAGS["Camo"]), bool(mask & STATUS_FLAGS["Regen"]))


# ------------------------------------------------------------------------------------------------------------------
# [tv2-mortar] aim points. The trace has no record of a manual tower's target point (CBaseTower +0x264), so it is
# derived from what a shot leaves behind. Extension point: AIM_DERIVERS maps a target mode name to
# ``fn(ctx: AimShot) -> (x, y) | None`` (game coordinates); derive_actions calls it on every frame where a non-manual
# weapon of a player tower in that mode fired, and emits SetAimPoint at that tick (before the step, so the shot of
# that tick already uses it) whenever the result moves away from the point the sim holds. ManualPassive (Dartling):
# [tv2-dartling] the direction of its new projectiles' launch points (_aim_launch_direction).

#: two derived points closer than this are the same target (float32 noise of the inverse computation)
AIM_SAME_TOL = 1e-3


@dataclass
class AimShot:
    """One shot of a manual-aim tower, as seen in the trace."""

    gd: "GameData"
    tower: str  # TypeName
    seq: tuple[int, ...]  # upgrade purchase order at the shot
    slot: int  # weapon slot that fired
    rng_before: int  # tower RNG before the shot (previous frame, stepped once per upgrade bought this frame)
    points: list[tuple[float, float]]  # positions of the tower's new non-projectile tasks this frame (game coords)
    tower_xy: tuple[float, float] = (0.0, 0.0)  # [tv2-dartling] tower position (game coords)
    #: [tv2-dartling] the tower's new projectiles this frame that have not moved yet (still at their spawn point)
    launch_points: list[tuple[float, float]] = dataclasses.field(default_factory=list)


def default_aim(mode: str | None, x: float, y: float) -> tuple[float, float] | None:
    """The point a placed tower aims at (``tower_placement::set_tower_position`` @0x10053b5d0; engine.towers
    ``_default_manual_target``)."""
    from bloonsim.f32 import f32

    if mode == "ManualActive":
        return float(f32(x)), float(f32(f32(y) + f32(-1.0)))
    if mode == "ManualPassive":
        return float(f32(f32(x) + f32(1.0))), float(f32(y))
    return None


def _picked_tower(fr: Frame, tid: int, old: set[Any], cur_towers: dict[int, Any]) -> int | None:
    """[seg-a] The tower standing exactly where tower ``tid``'s new positioned non-projectile tasks are (an Overclock's
    TowerModifiers / Effect start at the picked tower's position)."""
    for k in fr.tasks:
        if k["owner_tower_id"] != tid or k["is_projectile"] or k.get("ptr") in old:
            continue
        x, y = float(k["x"]), float(k["y"])
        if x == 0.0 and y == 0.0:
            continue
        for oid, tw in cur_towers.items():
            if float(tw["x"]) == x and float(tw["y"]) == y:
                return oid
    return None


def _new_task_points(fr: Frame, tid: int, old: set[Any], cls_of: Any) -> list[tuple[float, float]]:
    """Positions of tower ``tid``'s non-projectile tasks that are new in this frame, explosions
    (CAreaOfEffectTask) first when the class map is known; RandomFire / ApplyDamage records carry (0, 0)."""
    aoe, other = [], []
    for k in fr.tasks:
        if k["owner_tower_id"] != tid or k["is_projectile"] or k.get("ptr") in old:
            continue
        if float(k["x"]) == 0.0 and float(k["y"]) == 0.0:
            continue
        name = cls_of(k["vtable"]) if "vtable" in k else None
        (aoe if name is not None and "AreaOfEffect" in name else other).append((float(k["x"]), float(k["y"])))
    return aoe or other


def _find_random_fire(tasks: Iterable[Any]) -> Any:
    for t in tasks or ():
        if getattr(t, "type", None) == "RandomFire":
            return t
    return None


def _aim_random_fire(sh: AimShot) -> tuple[float, float] | None:
    """Mortar: the shot's ``CRandomFireTask`` (TargetIsWeaponTaskOrigin) explodes at target + offset, the offset drawn
    from a Lehmer generator seeded by one MINSTD step of the tower RNG (engine.tasks.core.random_fire /
    _random_point). Target = explosion - offset. Delayed (WaitTimeRange), path-only and placement-only variants are
    not inverted (None)."""
    from bloonsim.engine.tasks.core import F32, _lehmer_u, _lerp, _random_point
    from bloonsim.rng import minstd_next

    if not sh.points:
        return None
    try:
        rt = sh.gd.resolved(sh.tower, sh.seq)
    except Exception:  # noqa: BLE001 - an unknown tower / illegal sequence
        return None
    w = rt.weapons[sh.slot] if sh.slot < len(rt.weapons) else None
    task = _find_random_fire(w.tasks) if w is not None else None
    if task is None:
        return None
    p = task.params
    if not p.get("TargetIsWeaponTaskOrigin") or p.get("OnlyTargetPathLocations") or p.get(
            "OnlyTargetPlacementLocations") or p.get("UseRangeModifier"):
        return None
    seed = minstd_next(sh.rng_before)
    rf = {"lehmer": seed + (1 if seed < 1 else 0), "full_range": bool(p.get("FireFullRange", False))}
    wr = p.get("WaitTimeRange") or (0.0, 0.0)
    if F32(0.0) < _lerp(float(wr[0]), float(wr[1]) if len(wr) > 1 else 0.0, _lehmer_u(rf)):
        return None
    off = _random_point(rf, F32(F32(float(p.get("Range", 10.0))) + F32(-15.0)), p)
    x, y = sh.points[0]
    return float(F32(F32(x) - off[0])), float(F32(F32(y) - off[1]))


def _new_launch_points(fr: Frame, tid: int, old: set[Any]) -> list[tuple[float, float]]:
    """[tv2-dartling] Positions of tower ``tid``'s projectiles new in this frame that are still where they were
    spawned (position == previous position)."""
    return [(float(k["x"]), float(k["y"])) for k in fr.tasks
            if k["owner_tower_id"] == tid and k["is_projectile"] and k.get("ptr") not in old
            and k["x"] == k.get("px") and k["y"] == k.get("py")]


#: [tv2-dartling] distance of a derived ManualPassive aim point from its tower (only the direction is known)
AIM_PASSIVE_R = 100.0


def _aim_launch_direction(sh: AimShot) -> tuple[float, float] | None:
    """Dartling (ManualPassive): ``CBaseTower::SetManualTargetPosition`` @0x1002b2430 turns the tower to the aim
    point, so a shot's launch point (tower + sprite FirePosition rotated by that angle, CBaseTower::GetLaunchPosition)
    lies on the tower -> aim ray, and CWeapon::Fire (0x10036e0df) fires along aim - tower. The mouse distance is not
    recorded: the point ``AIM_PASSIVE_R`` along that direction is returned. None when no new projectile sits at a
    launch point (Ray of Doom: RayIntersect leaves no position)."""
    tx, ty = sh.tower_xy
    for x, y in sh.launch_points:
        dx, dy = x - tx, y - ty
        d = math.hypot(dx, dy)
        if 0.5 < d < 80.0:
            return tx + AIM_PASSIVE_R * dx / d, ty + AIM_PASSIVE_R * dy / d
    return None


AIM_DERIVERS: dict[str, Any] = {"ManualActive": _aim_random_fire, "ManualPassive": _aim_launch_direction}


def recorded_cursor(player: dict[str, Any] | None) -> tuple[float, float] | None:
    """[verify2] The local cursor of a version-3 frame (player record ``cursor_x/y``, CInput GetPosition type 1),
    else None (older traces / NaN = not recorded). derive_actions emits ``SetCursor`` whenever it changes."""
    if not player:
        return None
    x, y = player.get("cursor_x"), player.get("cursor_y")
    if x is None or y is None or not (math.isfinite(x) and math.isfinite(y)):
        return None
    return float(x), float(y)


def recorded_aim(tw: dict[str, Any]) -> tuple[float, float] | None:
    """[recaim] The tower's manual target point when the trace records it (version 3: ``manual_x/y`` =
    CBaseTower+0x264/+0x268, written by SetManualTargetPosition @0x1002b2430), else None (older traces, NaN =
    not recorded). derive_actions then emits ``SetAimPoint`` whenever it changes instead of using AIM_DERIVERS."""
    x, y = tw.get("manual_x"), tw.get("manual_y")
    if x is None or y is None or not (math.isfinite(x) and math.isfinite(y)):
        return None
    return float(x), float(y)


_SUBTOWER_TYPES: dict[int, frozenset[str]] = {}


def _subtower_types(gd: "GameData") -> frozenset[str]:
    """TowerTypes of every ``CreateTower`` task in the game's weapons (Engineer sentries, Ninja shadow double)."""
    key = id(gd)
    if key not in _SUBTOWER_TYPES:
        out: set[str] = set()
        stack = [tk for w in gd.weapons.values() for tk in w.tasks]
        while stack:
            tk = stack.pop()
            if tk.type == "CreateTower" and tk.params.get("TowerType"):
                out.add(str(tk.params["TowerType"]))
            stack.extend(getattr(tk, "children", ()) or ())
        _SUBTOWER_TYPES[key] = frozenset(out)
    return _SUBTOWER_TYPES[key]


def _created_by_tower(name: str, tw: dict[str, Any], gd: "GameData | None") -> bool:
    """[seg-a] A new tower made by a ``CreateTower`` task, not by the player: its type is a CreateTower target and it
    cannot be bought (``BaseCost`` 0: the sentries) or it already has upgrades in its first frame (a placed tower
    always starts 0/0; CCreateTowerTask::FireAt @0x1003b8b46-0x1003b8bf0 applies the parent's tiers before the tower
    joins the vector, UseParentTowerUpgradeLevel). Trace btdb_20261017_030424: Engineer 648's sentry 10650 appears
    at 4/2 on tick 30067 and was derived as a PlaceTower + 6 upgrades (a second sentry in the sim)."""
    if gd is None or name not in _subtower_types(gd):
        return False
    td = gd.towers.get(name)
    return (td is not None and float(getattr(td, "base_cost", 1.0) or 0.0) == 0.0) or \
        int(tw.get("ul0", 0)) + int(tw.get("ul1", 0)) > 0


#: Towers a player places without a loadout slot: the lobby-declared inventory towers, Monkey Farmer and Robo Farmer
#: (LobbyRules.ShouldAllowMonkeyFarmer, ``match.match.INVENTORY_TOWERS`` / ``farmer_refusal``); trace
#: btdb_20261017_164552 tick 250, field 1
LOBBY_TOWERS: frozenset[str] = frozenset({"MonkeyFarmer", "RoboFarmer"})


def aircraft_crate_slot(gd: "GameData", tower: str, seq: Iterable[int]) -> int | None:
    """[sim-chinook-ability] The aircraft ability slot whose use drops a crate (a ManuallyFired weapon with a
    ``Collectable`` root task: Heli x/4 Vital Supplies, slot 8) of a tower with no ability of its own, else None
    (the tower's own abilities are derived from its recorded shot counts)."""
    from bloonsim.engine.abilities import _ability_slots_of, _redeploy

    try:
        rt = gd.resolved(tower, tuple(seq))
    except Exception:  # noqa: BLE001  (an unknown type / sequence: nothing to derive)
        return None
    if _ability_slots_of(rt.weapons) or rt.aircraft is None:
        return None
    for i, w in enumerate(rt.aircraft.weapons):
        if (w is not None and w.params.get("ManuallyFired") and not _redeploy(w)
                and any(tk.type == "Collectable" for tk in w.tasks)):
            return i
    return None


def _placeable(name: str, slot: int, gd: "GameData | None",
               loadouts: tuple[tuple[str, ...], tuple[str, ...]] | None) -> bool:
    if name in LOBBY_TOWERS:
        return True
    if loadouts is not None:
        return name in loadouts[slot]
    if gd is not None:
        return name in gd.towers
    return not name.startswith("?")
