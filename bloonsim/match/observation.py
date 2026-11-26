"""Observations: only what a real player can see.  [types: WS0 contract; builder: WS5]

Everything is copied into frozen dataclasses, so players can never reach into ``MatchState``. Hidden values are
``None``. ``NET_SYNCED`` values come from ``PlayerState.synced_opponent_*``. The opponent's board is read from
their authoritative field (``UnknownsConfig.observe_opponent_field``; the real client shows a lagging mirror). The
UI renders from the human's Observation, so it shows no more than the game would (ARCHITECTURE §10).
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING, Any

from bloonsim.match.actions import ActionResult
from bloonsim.match.events import Event

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.config import VisibilityConfig
    from bloonsim.match.state import MatchState


@dataclass(frozen=True, slots=True)
class TowerView:
    id: int
    type_name: str
    x: float
    y: float
    p1: int
    p2: int
    kind: str
    targeting: str | None  # None when hidden
    ability_ready: tuple[tuple[int, float], ...] | None  # (slot, seconds left); None when hidden
    sell_value: int | None  # own towers only
    #: [fix-air] facing in degrees, 0 = up, clockwise (the sprite rotation ``ui.render.blit_sprite`` takes).
    #: Aircraft: the game's own CBaseTower+0xbc (``engine.aircraft``: 90 at placement, ``UpdateRotationToTarget``
    #: / path flight / ``RotateToFaceTarget`` after), kept exactly; towers: the simulator heading. Both are
    #: ``TowerState.flags["rotation_deg"]`` (mod 360 here).
    angle: float = 0.0
    #: the plane's flight path (``CAircraft+0x360`` path_index, live from the trace's v4 aircraft record via the
    #: importer's ``restore_flight``) of a FollowPath aircraft, or of a tower's first such plane (the Ace); else None
    flight_path: int | None = None


def flight_path_of(side: Any, t: Any) -> int | None:
    """``t``'s (or its first child plane's) path index when it flies a FollowPath unit path, else None."""
    from bloonsim.engine import aircraft as air

    cands = [t] if getattr(t, "kind", None) == "aircraft" else [side.towers.get(c) for c in getattr(t, "children", ())]
    for c in cands:
        st = air.state(c) if c is not None else None
        if (st is not None and st.mode == air.FOLLOW_PATH and st.custom_path is None and not st.use_target_path
                and st.has_path):
            return int(st.path_index)
    return None


@dataclass(frozen=True, slots=True)
class BloonView:
    id: int
    type_name: str
    camo: bool
    regrow: bool
    x: float
    y: float
    route: int
    distance: float
    route_length: float
    health: float | None  # None when VisibilityConfig.bloon_health is HIDDEN


@dataclass(frozen=True, slots=True)
class CollectableView:
    id: int
    x: float
    y: float
    value: float
    expires_in: float
    #: [collects] the tower that dropped it (sim id; 0 = none)
    owner_tower: int = 0


@dataclass(frozen=True, slots=True)
class PowerView:
    power: str
    uses_left: int
    ready_in: float  # seconds (0 = ready)


@dataclass(frozen=True, slots=True)
class SendView:
    bloonset: str
    camo: bool
    regrow: bool
    queued_tick: int


@dataclass(frozen=True, slots=True)
class SendOption:
    """One entry of the send menu for the observer (price/unlock right now)."""

    bloonset: str
    cost: float
    camo_cost: float | None
    regrow_cost: float | None
    income_change: float
    unlocked: bool


@dataclass(frozen=True, slots=True)
class BoardView:
    side: int
    map_side: str
    towers: tuple[TowerView, ...] | None  # None when hidden
    bloons: tuple[BloonView, ...] | None
    collectables: tuple[CollectableView, ...] | None
    incoming_sends: tuple[SendView, ...] | None  # queue waiting to spawn on this side


@dataclass(frozen=True, slots=True)
class PlayerView:
    index: int
    cash: float | None
    income: float | None
    lives: int | None
    powers: tuple[PowerView, ...] | None
    loadout_towers: tuple[str, ...] | None
    #: [limited] (tower, placements left) per LimitedAmount loadout tower (PlayerState.limited; the count the tower
    #: button shows, CTowerSelectionButtons::Process @0x100310e28); the opponent's under ``opponent_loadout``
    limited_towers: tuple[tuple[str, int], ...] | None = ()


@dataclass(frozen=True, slots=True)
class Observation:
    player: int
    tick: int
    time: float
    round: int
    round_phase: str
    next_round_in: float | None  # seconds, when known (PRE_GAME / BETWEEN)
    next_income_in: float  # own income timer
    me: PlayerView
    opponent: PlayerView
    my_board: BoardView
    opponent_board: BoardView
    send_menu: tuple[SendOption, ...]
    events: tuple[Event, ...]  # since the previous observation, visibility-filtered
    action_results: tuple[ActionResult, ...]  # own results since the previous observation
    match_over: bool
    winner: int | None
    #: the opponent's sends seen on my own track (always visible, every VisibilityConfig): one entry
    #: ``(first_tick, bloonset, bloon, spawned, quantity, new)`` per wave that put its first bloon on my track since the
    #: previous observation (``new`` True) and for the wave spawning now (the queue head, once its first bloon is out;
    #: ``new`` False when it was already listed). See :func:`own_field_sends` and docs/decision/DESIGN.md "Observation".
    own_field_sends: tuple[tuple[int, str, str, int, int, bool], ...] = ()


def build_observation(ms: "MatchState", gd: "GameData", player: int, visibility: "VisibilityConfig",
                      since_tick: int) -> Observation:
    """Builder (WS5). Conventions beyond ARCHITECTURE §10:

    * ``NET_SYNCED`` for cash/income/lives reads ``PlayerState.synced_opponent_*`` (2 s net tick / lives event 9);
      for board items (towers, bloons, ...) the mirror differs only by the latency, so it is treated as ``EXACT``.
    * ``my_board.incoming_sends`` (what the opponent queued against me) is gated by ``opponent_send_queue``;
      ``opponent_board.incoming_sends`` lists my own sends (queued on their field or still in flight), which the
      sender always knows.
    * ``bloon_health`` gates the health of every bloon, own ones included (the game draws damage states only).
    * Events: the observer's own and match-level events are visible; the opponent's are gated per kind
      (:data:`OPPONENT_EVENT_VISIBILITY`). Events and results are deep copies.
    * Values another workstream has not implemented yet (route lengths, sell values, ability timers) read as 0.0,
      ``None`` and ``()`` respectively.
    """
    from bloonsim.match.config import Visibility
    from bloonsim.match.sends import quote

    opp = 1 - player
    me_p, op_p = ms.players[player], ms.players[opp]

    def gate(v: Visibility, exact: object, synced: object = _SAME) -> object:
        if v is Visibility.HIDDEN:
            return None
        if v is Visibility.NET_SYNCED and synced is not _SAME:
            return synced
        return exact

    me = PlayerView(index=player, cash=me_p.cash, income=me_p.income, lives=me_p.lives,
                    powers=_power_views(ms, gd, player), loadout_towers=tuple(me_p.loadout.towers),
                    limited_towers=tuple(me_p.limited.items()))
    opponent = PlayerView(
        index=opp,
        cash=gate(visibility.opponent_cash, op_p.cash, me_p.synced_opponent_cash),  # type: ignore[arg-type]
        income=gate(visibility.opponent_income, op_p.income, me_p.synced_opponent_income),  # type: ignore[arg-type]
        lives=gate(visibility.opponent_lives, op_p.lives, me_p.synced_opponent_lives),  # type: ignore[arg-type]
        powers=gate(visibility.opponent_power_state, _power_views(ms, gd, opp)),  # type: ignore[arg-type]
        loadout_towers=gate(visibility.opponent_loadout, tuple(op_p.loadout.towers)),  # type: ignore[arg-type]
        limited_towers=gate(visibility.opponent_loadout, tuple(op_p.limited.items())))  # type: ignore[arg-type]

    show_health = visibility.bloon_health is not Visibility.HIDDEN
    my_board = BoardView(
        side=player, map_side=ms.sides[player].map_side,
        towers=_tower_views(ms, gd, player, own=True, show_targeting=True),
        bloons=_bloon_views(ms, gd, player, show_health),
        collectables=_collectable_views(ms, player),
        incoming_sends=gate(visibility.opponent_send_queue, _queue_views(ms, player)))  # type: ignore[arg-type]
    opp_board = BoardView(
        side=opp, map_side=ms.sides[opp].map_side,
        towers=gate(visibility.opponent_towers, _tower_views(  # type: ignore[arg-type]
            ms, gd, opp, own=False, show_targeting=visibility.opponent_tower_targeting is not Visibility.HIDDEN)),
        bloons=gate(visibility.opponent_bloons, _bloon_views(ms, gd, opp, show_health)),  # type: ignore[arg-type]
        collectables=gate(visibility.opponent_collectables, _collectable_views(ms, opp)),  # type: ignore[arg-type]
        incoming_sends=_queue_views(ms, opp) + _in_flight_views(ms, player))

    from bloonsim.match.sends import is_moab_class

    menu = []
    for d in gd.sends:
        q = quote(ms, gd, player, d.name, False, False)
        qc = quote(ms, gd, player, d.name, True, False)
        qr = quote(ms, gd, player, d.name, False, True)
        # [fix-sends] a MOAB-class send accepts the camo/regrow toggles but they change nothing (price, statuses):
        # the menu lists no camo/regrow price for it
        moab = is_moab_class(gd, d.bloon)
        menu.append(SendOption(bloonset=d.name, cost=q.cost,
                               camo_cost=qc.cost if qc.modifiers_allowed and not moab else None,
                               regrow_cost=qr.cost if qr.modifiers_allowed and not moab else None,
                               income_change=q.income_change, unlocked=q.unlocked))

    rs = ms.round
    pending = [t.threshold - t.elapsed for t in rs.timers if t.round > rs.current]
    if ms.result is not None:
        phase = "OVER"
    elif rs.current == 0:
        phase = "PRE_GAME"
    elif ms.sides[player].round.active and ms.sides[player].round.completed_at is None:
        # [fix-farm] round.active (CRoundManager+0x40) stays set after a non-Sandbox round end: completed_at decides
        phase = "ROUND"
    else:
        phase = "BETWEEN"

    return Observation(
        player=player, tick=ms.tick, time=me_p.game_time, round=rs.current, round_phase=phase,
        next_round_in=max(0.0, min(pending)) if pending else None,
        next_income_in=max(0.0, float(gd.rules.give_cash_timer) - me_p.income_timer),
        me=me, opponent=opponent, my_board=my_board, opponent_board=opp_board, send_menu=tuple(menu),
        events=_visible_events(ms, player, visibility, since_tick),
        action_results=tuple(_copy_result(r) for r in ms.action_results if r.player == player
                             and r.tick >= since_tick),
        match_over=ms.result is not None, winner=ms.result.winner if ms.result is not None else None,
        own_field_sends=_own_field_sends(ms, gd, player, since_tick))


_SAME = object()


# ------------------------------------------------------------------------------------------------------------------
# own_field_sends: the opponent's waves seen on my track (fs_obs.cpp ``own_field_sends`` mirrors this exactly)
# ------------------------------------------------------------------------------------------------------------------

#: SEND_STARTED events this many ticks before ``since_tick`` are scanned: at least the longest first-spawn delay of any
#: send plus one (719 + 1 in the game data: ZOMGSpaced1; tests/search/test_decision.py checks the bound)
OWN_SEND_LOOKBACK_TICKS = 1800


@lru_cache(maxsize=None)
def sent_first_delay(step: float, start: float | None = None) -> int:
    """Ticks from a fresh sent wave's first tick as head (offset 0) to its first spawn: ``timer = start`` (the raw
    ``f32(-Interval)``, [p-wave]; ``f32(-step)`` when not given), then ``timer = f32(timer + DT)`` each tick until
    ``timer >= step`` (``engine.spawning.tick_wave`` without interval modifiers)."""
    from bloonsim.constants import DT
    from bloonsim.f32 import f32

    t = f32(-step) if start is None else f32(start)
    for k in range(1_000_000):
        t = f32(t + DT)
        if t >= step:
            return k
    return 0


def sent_step(quantity: int, interval: float) -> float:
    """``sent_wave_runtime``: ``step = f32(f32(q x f32(Interval)) / q)``."""
    from bloonsim.f32 import f32

    iv = f32(interval)
    dur = f32(float(quantity) * iv)
    return f32(dur / float(quantity)) if quantity > 0 else 0.0


def sent_start(interval: float) -> float:
    """[p-wave] ``sent_wave_runtime``'s starting timer: the raw ``f32(-f32(Interval))`` (not ``-step``)."""
    from bloonsim.f32 import f32

    return float(f32(-f32(interval)))


@lru_cache(maxsize=256)
def _head_ticks(step: float, quantity: int, start: float | None = None) -> dict[tuple[int, float], int]:
    """(remaining_count, timer) -> ticks the wave has been head, for every state of a fresh sent wave between its first
    and last spawn (the float32 recurrence of ``tick_wave`` without interval modifiers, from ``start`` = the raw
    ``f32(-Interval)``, [p-wave]; ``f32(-step)`` when not given)."""
    from bloonsim.constants import DT
    from bloonsim.f32 import f32

    out: dict[tuple[int, float], int] = {}
    t, rem, n = (f32(-step) if start is None else f32(start)), int(quantity), 0
    while rem > 0 and n < 10_000_000:
        n += 1
        t = f32(t + DT)
        if t >= step:
            t = f32(t - step)
            rem -= 1
        if rem <= 0:
            break
        if rem < quantity:
            out.setdefault((rem, t), n)
    return out


def own_field_sends(gd: "GameData", tick: int, since_tick: int, starts: list[tuple[int, str]],
                    head: tuple[str, int, float, float] | None) -> tuple[tuple[int, str, str, int, int, bool], ...]:
    """``Observation.own_field_sends`` from its inputs (shared by the builder and the tests):

    * ``starts``: ``(starts_tick, bloonset)`` of the SEND_STARTED events on my field from the opponent with event tick
      ``>= since_tick - OWN_SEND_LOOKBACK_TICKS``, in log order, **without** the current head's own event (the last
      one when the head is the opponent's): each is a wave that finished spawning; it is listed (``new``) when its
      first spawn ``starts_tick + sent_first_delay(step)`` is in ``[since_tick, tick)``, with ``spawned = quantity``;
    * ``head``: the queue head ``(bloonset, remaining_count, interval, timer)`` when it is the opponent's: listed once
      its first bloon is out (``spawned = quantity - remaining_count >= 1``); its first tick is ``tick - n +
      sent_first_delay(interval)`` with ``n`` the ticks it has been head (looked up from ``(remaining_count, timer)``
      on the fresh-wave recurrence; ``-1`` when not found, i.e. under an interval spawn modifier, which Boosts Only
      does not have but Arena does: Crowded Bloons / Jam Packed; such a head is never ``new`` here, the decision
      readers resolve it with ``opponent.instant.IntervalHeads``, M6), ``new`` when that tick is ``>= since_tick``.
    """
    out: list[tuple[int, str, str, int, int, bool]] = []
    for s, bs in starts:
        try:
            d = gd.send(bs)
        except KeyError:
            continue
        q = int(d.quantity)
        f = int(s) + sent_first_delay(sent_step(q, float(d.interval)), sent_start(float(d.interval)))
        if since_tick <= f < tick:
            out.append((f, bs, str(d.bloon), q, q, True))
    if head is not None:
        bs, rem, step, timer = head
        try:
            d = gd.send(bs)
        except KeyError:
            d = None
        if d is not None:
            q = int(d.quantity)
            spawned = q - int(rem)
            if spawned >= 1:
                st0 = sent_start(float(d.interval))
                n = _head_ticks(float(step), q, st0).get((int(rem), float(timer)))
                f = int(tick) - n + sent_first_delay(float(step), st0) if n is not None else -1
                out.append((f, bs, str(d.bloon), spawned, q, f >= since_tick and f >= 0))
    return tuple(out)


def own_send_starts(events: list[Event], player: int, since_tick: int) -> list[tuple[int, str]]:
    """``(starts_tick, bloonset)`` of the opponent's SEND_STARTED events on ``player``'s field in ``events`` (a log in
    tick order) with tick ``>= since_tick - OWN_SEND_LOOKBACK_TICKS``, in log order."""
    from bloonsim.match.events import EventKind

    lo = since_tick - OWN_SEND_LOOKBACK_TICKS
    i = len(events)
    while i > 0 and events[i - 1].tick >= lo:
        i -= 1
    opp = 1 - player
    return [(int(e.data.get("starts_tick", e.tick)), str(e.data.get("bloonset", "")))
            for e in events[i:] if e.kind is EventKind.SEND_STARTED and e.side == player and e.player == opp]


def _own_field_sends(ms: "MatchState", gd: "GameData", player: int,
                     since_tick: int) -> tuple[tuple[int, str, str, int, int, bool], ...]:
    starts = own_send_starts(ms.events.events, player, since_tick)
    q = ms.sides[player].spawner.send_queue
    head = None
    if q and q[0].sender == 1 - player:
        w = q[0]
        head = (w.bloonset, int(w.remaining_count), float(w.interval), float(w.timer))
        if starts:
            starts.pop()  # the head's own SEND_STARTED (the latest one on this field)
    return own_field_sends(gd, int(ms.tick), int(since_tick), starts, head)

#: Opponent-owned event kinds -> the VisibilityConfig field that gates them. Kinds not listed stay hidden.
OPPONENT_EVENT_VISIBILITY: dict[str, str] = {
    "tower_placed": "opponent_towers", "tower_upgraded": "opponent_towers", "tower_sold": "opponent_towers",
    "ability_used": "opponent_towers", "targeting_changed": "opponent_tower_targeting",
    "power_activated": "opponent_power_activations", "power_expired": "opponent_power_activations",
    "bloon_leaked": "opponent_lives", "lives_lost": "opponent_lives",
    "income_paid": "opponent_cash", "cash_changed": "opponent_cash", "income_changed": "opponent_income",
    "send_purchased": "opponent_send_queue", "send_queued": "opponent_send_queue",
    "send_started": "opponent_send_queue", "collected": "opponent_collectables",
}


def _power_views(ms: "MatchState", gd: "GameData", player: int) -> tuple[PowerView, ...]:
    from bloonsim.f32 import f32
    from bloonsim.match import powers

    out = []
    for t in ms.players[player].powers:
        try:
            cd = float(powers.cooldown_of(ms, gd, player, t.power))
        except NotImplementedError:  # WS4 not merged: raw MaxCooldown, as the PROFILE seam default
            cd = f32(gd.powers[t.power].max_cooldown)
        out.append(PowerView(power=t.power, uses_left=max(0, t.max_uses - t.uses),
                             ready_in=max(0.0, cd - t.elapsed)))
    return tuple(out)


def _tower_views(ms: "MatchState", gd: "GameData", side_idx: int, *, own: bool,
                 show_targeting: bool) -> tuple[TowerView, ...]:
    from bloonsim.engine import abilities, towers

    rnd = ms.sides[side_idx].round.round
    status_fn = getattr(abilities, "ability_status", None)
    out = []
    for t in ms.sides[side_idx].towers.values():
        sell: int | None = None
        ready: tuple[tuple[int, float], ...] | None = None
        if own:
            if t.kind == "tower":
                try:
                    sell = int(towers.sell_value(t, gd, rnd))
                except NotImplementedError:
                    sell = None
            ready = ()
            if status_fn is not None:
                try:
                    ready = tuple((int(s), float(v)) for s, v in status_fn(ms, gd, t))
                except NotImplementedError:
                    ready = ()
        out.append(TowerView(id=t.id, type_name=t.type_name, x=t.x, y=t.y, p1=t.p1, p2=t.p2, kind=t.kind,
                             targeting=t.targeting if show_targeting else None, ability_ready=ready,
                             sell_value=sell, angle=float(t.flags.get("rotation_deg", 0.0) or 0.0) % 360.0))
    return tuple(out)


def with_flight_paths(obs: Observation, ms: "MatchState") -> Observation:
    """``obs`` with ``my_board.towers[].flight_path`` read from ``ms`` (:func:`flight_path_of`). The builders leave the
    field None, as the native observation does (``cpp/full/fs_obs.cpp``: a Python-side read); the live path (the
    importer's state, its restored ``AirState``) applies this after building, where the enactor reads the path."""
    import dataclasses

    side = ms.sides[int(obs.player)]
    towers = tuple(dataclasses.replace(tv, flight_path=flight_path_of(side, side.towers[tv.id]))
                   if tv.id in side.towers else tv for tv in obs.my_board.towers)
    return dataclasses.replace(obs, my_board=dataclasses.replace(obs.my_board, towers=towers))


def _route_lengths(ms: "MatchState", gd: "GameData", side_idx: int) -> dict[int, float]:
    from bloonsim.engine import paths

    side = ms.sides[side_idx]
    try:
        routes = paths.side_routes(gd, side.map_name, side.map_side, ms.config.unknowns.link_flag_underground_bit)
    except NotImplementedError:
        return {}
    return {k: float(r.length) for k, r in routes.items()}


def _bloon_views(ms: "MatchState", gd: "GameData", side_idx: int, show_health: bool) -> tuple[BloonView, ...]:
    b = ms.sides[side_idx].bloons
    if b.n == 0:
        return ()
    lengths = _route_lengths(ms, gd, side_idx)
    names = gd.bloon_order
    cols = (b.id[:b.n].tolist(), b.alive[:b.n].tolist(), b.type_idx[:b.n].tolist(), b.camo[:b.n].tolist(),
            b.regrow[:b.n].tolist(), b.x[:b.n].tolist(), b.y[:b.n].tolist(), b.route[:b.n].tolist(),
            b.distance[:b.n].tolist(), b.health[:b.n].tolist())
    out = []
    for bid, alive, ti, camo, regrow, x, y, route, dist, hp in zip(*cols):
        if not alive:
            continue
        out.append(BloonView(id=int(bid), type_name=names[ti], camo=bool(camo), regrow=bool(regrow), x=x, y=y,
                             route=int(route), distance=dist, route_length=lengths.get(int(route), 0.0),
                             health=hp if show_health else None))
    return tuple(out)


def _collectable_views(ms: "MatchState", side_idx: int) -> tuple[CollectableView, ...]:
    out = []
    for task in ms.sides[side_idx].tasks.values():
        if getattr(task, "kind", None) != "collectable" or not task.alive:
            continue
        out.append(CollectableView(id=task.id, x=float(task.x), y=float(task.y), value=float(task.value),
                                   expires_in=max(0.0, float(task.duration) - float(task.elapsed)),
                                   owner_tower=int(getattr(task, "owner_tower", 0) or 0)))
    return tuple(out)


def _queue_views(ms: "MatchState", side_idx: int) -> tuple[SendView, ...]:
    return tuple(SendView(bloonset=w.bloonset, camo=bool(w.camo), regrow=bool(w.regrow),
                          queued_tick=int(getattr(w, "queued_tick", -1)))
                 for w in ms.sides[side_idx].spawner.send_queue)


def _in_flight_views(ms: "MatchState", sender: int) -> tuple[SendView, ...]:
    return tuple(SendView(bloonset=m.payload["bloonset"], camo=bool(m.payload["camo"]),
                          regrow=bool(m.payload["regrow"]), queued_tick=m.posted_tick)
                 for m in ms.network if m.kind == "sent_wave" and m.sender == sender)


def _visible_events(ms: "MatchState", player: int, visibility: "VisibilityConfig",
                    since_tick: int) -> tuple[Event, ...]:
    import copy

    from bloonsim.match.config import Visibility

    out = []
    for e in ms.events.since(since_tick):
        owner = e.player if e.player is not None else e.side
        if owner is not None and owner != player:
            field_name = OPPONENT_EVENT_VISIBILITY.get(e.kind.value)
            if field_name is None:
                continue
            v = getattr(visibility, field_name)
            if v is Visibility.HIDDEN:
                continue
            if v is Visibility.NET_SYNCED and field_name in ("opponent_cash", "opponent_income", "opponent_lives"):
                continue  # the mirror only gets periodic totals, not the individual changes
        out.append(Event(kind=e.kind, tick=e.tick, player=e.player, side=e.side, data=copy.deepcopy(e.data)))
    return tuple(out)


def _copy_result(r: ActionResult) -> ActionResult:
    import copy

    return ActionResult(tick=r.tick, player=r.player, seq=r.seq, action=r.action, accepted=r.accepted,
                        reason=r.reason, info=copy.deepcopy(r.info))
