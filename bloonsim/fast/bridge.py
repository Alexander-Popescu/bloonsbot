"""MatchState <-> the full-tick C++ state (``bloonsim._cfull.Sim``).  [perf]

* :func:`check_supported` refuses, with a reason, a state the C++ engine does not simulate yet. The check is done up
  front on the whole state: the C++ engine never meets an unknown entity, task or status mid-run.
* :func:`to_sim` packs a ``MatchState`` (plain tuples, numpy buffers) and builds a ``Sim``.
* :func:`export_into` writes a ``Sim`` back into an existing ``MatchState`` **in place** (the same PlayerState /
  SideState objects; new lists, arrays and records inside), so callers holding references keep seeing the live
  state. New events and action results are appended to the existing logs.

The pack formats mirror bloonsim/cpp/full/fs_io.cpp (keep them in sync). Every exported value keeps the Python type
of the reference (int / float / bool / None / str, float32 numpy arrays), so ``state_digest`` is identical.
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING, Any

import numpy as np

from bloonsim.constants import STATUS_FLAGS
from bloonsim.fast import Unsupported, lib_or_raise
from bloonsim.fast.static import data_for, ensure_map

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.state import MatchState

_ARR = (("id", np.int64), ("alive", np.bool_), ("popped", np.bool_), ("type_idx", np.int64),
        ("spawned_type_idx", np.int64), ("health", np.float32), ("max_health", np.float32), ("route", np.int64),
        ("distance", np.float32), ("x", np.float32), ("y", np.float32), ("camo", np.bool_), ("regrow", np.bool_),
        ("regrow_timer", np.float32), ("sent", np.bool_), ("natural", np.bool_), ("underground", np.bool_),
        ("spawn_round", np.int64), ("freeplay", np.bool_))

_SPEED_BOOST = STATUS_FLAGS["BloonSpeedBoost"]
_NET_KINDS = frozenset({"sent_wave", "bloon_boost", "round_complete", "host_start_round", "net_tick", "lives"})
_BOOST_PARAM_KEYS = frozenset({"source", "modifier_id"})


# ------------------------------------------------------------------------------------------------------------------
# support check
# ------------------------------------------------------------------------------------------------------------------

_UNK_MEMO: list[Any] = [None, False]  # (last UnknownsConfig checked, its verdict)


def _default_unknowns(unk: Any) -> bool:
    if _UNK_MEMO[0] is unk:
        return _UNK_MEMO[1]
    from bloonsim.unknowns import UnknownsConfig

    ok = dataclasses.replace(unk, network_latency_s=0.0) == UnknownsConfig()
    _UNK_MEMO[0], _UNK_MEMO[1] = unk, ok
    return ok


def check_supported(ms: "MatchState", gd: "GameData") -> str | None:
    """None when the C++ engine simulates ``ms`` exactly, else the reason it cannot (yet)."""
    for side in ms.sides:
        if side.towers:
            return "towers"
        if side.tasks or side.pending_tasks:
            return "live tasks"
        if side.homing:
            return "homing"
    if not _default_unknowns(ms.config.unknowns):
        return "non-default UnknownsConfig"
    if ms.config.mode != gd.rules.mode or ms.config.ruleset != gd.rules.ruleset:
        return "config mode/ruleset differs from GameData"
    for side in ms.sides:
        b = side.bloons
        if b.engine_flags:
            return "engine flags"
        for bid, sts in b.statuses.items():
            for bit, st in sts.items():
                if bit != _SPEED_BOOST or st.bit != bit:
                    return f"status {bit:#x}"
                if not set(st.params) <= _BOOST_PARAM_KEYS:
                    return "status params"
                for v in (st.remaining, st.speed_scale, st.damage_rate, st.dot_timer, st.duration):
                    if type(v) is not float:
                        return "status field type"
                if st.damage_rate > 0 or st.source_tower is not None:
                    return "status DoT/source tower"
        for v in b.overflow.values():
            if type(v) is not float:
                return "overflow type"
        r = _stats_ok(side.stats)
        if r:
            return r
    for p in ms.players:
        r = _stats_ok(p.stats)
        if r:
            return r
    for m in ms.network:
        if m.kind not in _NET_KINDS:
            return f"net message {m.kind}"
        if m.kind == "bloon_boost":
            pd = gd.powers.get(m.payload.get("power"))
            if pd is None or pd.category != "Bloon" or "x" in m.payload or "y" in m.payload:
                return "bloon_boost payload"
    if ms.round.round_seed and not isinstance(ms.round.round_seed, int):
        return "round seed type"
    return None


def _stats_ok(st: dict) -> str | None:
    for k, v in st.items():
        if not isinstance(k, str):
            return "stats key"
        if type(v) in (int, float):
            continue
        if type(v) is dict:
            for kk, vv in v.items():
                if type(kk) is not int or type(vv) not in (int, float):
                    return "stats map"
            continue
        if type(v) is list:
            if not all(type(x) is int for x in v):
                return "stats list"
            continue
        return f"stats value {k}"
    return None


# ------------------------------------------------------------------------------------------------------------------
# import
# ------------------------------------------------------------------------------------------------------------------

def _stats_pack(st: dict) -> list:
    out = []
    for k, v in st.items():
        if type(v) is dict:
            out.append((k, 1, list(v.items())))
        elif type(v) is list:
            out.append((k, 2, list(v)))
        else:
            out.append((k, 0, v))
    return out


def _wave_pack(w: Any) -> tuple:
    return (w.bloon, int(w.remaining_count), w.interval, w.timer, bool(w.camo), bool(w.regrow), bool(w.sent),
            [(m.modifier_id, m.interval_multiplier, m.remaining) for m in w.modifiers], w.bloonset, w.sender,
            int(w.queued_tick))


def _status_pack(st: Any) -> tuple:
    return (st.bit, st.remaining, st.layers_left, st.speed_scale, st.damage_rate, st.dot_timer, st.source_tower,
            st.source_player, st.params, bool(st.permanent), st.duration)


def _bloons_pack(b: Any) -> tuple:
    n = int(b.n)
    arrs = []
    for name, dt in _ARR:
        a = getattr(b, name)
        if a.dtype != dt or a.ndim != 1 or a.shape[0] != n:
            raise Unsupported(f"bloon column {name}")
        arrs.append(np.ascontiguousarray(a))
    return (n, *arrs,
            [(bid, [_status_pack(st) for st in sts.values()]) for bid, sts in b.statuses.items()],
            list(b.hit_ring.items()), list(b.moab_ancestors.items()), list(b.overflow.items()),
            list(b.last_damage_type.items()), list(b.engine_flags.items()), list(b.regrow_history.items()))


def _side_pack(side: Any) -> tuple:
    sp = side.spawner
    r = side.round
    return (side.index, side.map_name, side.map_side, _bloons_pack(side.bloons),
            ([_wave_pack(w) for w in sp.natural_waves], [_wave_pack(w) for w in sp.send_queue],
             bool(sp.head_starts_next_tick), int(sp.spawn_counter)),
            [(m.id, m.source, m.owner_player, m.remaining, m.affects, m.speed_multiplier, m.interval_multiplier,
              m.health_multiplier, bool(m.affects_children), m.persists, m.params) for m in side.spawn_modifiers],
            (r.round, bool(r.active), r.natural_alive, r.completed_at, r.spawn_window, r.pattern_round, r.pattern_pos),
            _stats_pack(side.stats), side.target_exclude_types, side.damage_exclude_types)


def _player_pack(p: Any) -> tuple:
    return (p.index, p.loadout, p.cash, p.income, p.lives, p.income_timer, p.income_multiplier, p.game_time,
            [(t.power, t.max_uses, t.uses, t.elapsed) for t in p.powers], p.global_power_lock,
            p.send_unlock_reducers, bool(p.game_over), p.synced_opponent_cash, p.synced_opponent_income,
            _stats_pack(p.stats), p.net_tick_timer, p.synced_opponent_lives)


def pending_pack(sa: Any) -> tuple:
    from bloonsim.match.actions import ActivatePower, SendBloons

    a = sa.action
    if type(a) is SendBloons:
        return (sa, sa.tick, sa.player, sa.seq, 1, a.bloonset, bool(a.camo), bool(a.regrow), None)
    if type(a) is ActivatePower:
        return (sa, sa.tick, sa.player, sa.seq, 2, None, False, False, a.power)
    return (sa, sa.tick, sa.player, sa.seq, 0, None, False, False, None)


def state_pack(ms: "MatchState") -> tuple:
    rs = ms.round
    cfg = ms.config
    return (ms.tick, ms.ids.next_id, ms.action_seq, ms.net_seq, ms.rng.seed,
            [(k, s.state) for k, s in ms.rng.streams.items()],
            (rs.current, [(t.threshold, t.elapsed, t.round, t.reason) for t in rs.timers], int(rs.round_seed),
             int(rs.round_rng.state), rs.host_completed_at, rs.guest_completed_at, rs.round_started_at),
            [_player_pack(p) for p in ms.players], [_side_pack(s) for s in ms.sides],
            [pending_pack(sa) for sa in ms.pending_actions],
            [(m.deliver_at, m.seq, m.sender, m.kind, m.payload, m.posted_tick) for m in ms.network],
            None if ms.result is None else (ms.result.winner, ms.result.reason, ms.result.tick, ms.result.round),
            [(k, sorted(v)) for k, v in ms.reported.items()],
            (cfg.max_round, cfg.max_ticks, float(cfg.unknowns.network_latency_s), int(cfg.unknowns.host_slot)),
            None)


def to_sim(ms: "MatchState", gd: "GameData", *, check: bool = True) -> Any:
    """A ``Sim`` holding ``ms`` (raises :class:`Unsupported` when the C++ engine cannot simulate it)."""
    if check:
        why = check_supported(ms, gd)
        if why is not None:
            raise Unsupported(why)
    lib = lib_or_raise()
    data = data_for(gd)
    for side in ms.sides:
        ensure_map(gd, data, side.map_name, side.map_side, ms.config.unknowns)
    try:
        return lib.Sim(data, state_pack(ms))
    except (LookupError, ValueError, TypeError) as e:
        raise Unsupported(f"import: {e}") from e


# ------------------------------------------------------------------------------------------------------------------
# export (in place)
# ------------------------------------------------------------------------------------------------------------------

def _stats_unpack(packed: list) -> dict:
    out: dict = {}
    for k, kind, v in packed:
        if kind == 0:
            out[k] = v
        elif kind == 1:
            out[k] = dict(v)
        else:
            out[k] = list(v)
    return out


def _wave_unpack(t: tuple) -> Any:
    from bloonsim.engine.spawning import WaveModifier, WaveRuntime

    return WaveRuntime(bloon=t[0], remaining_count=t[1], interval=t[2], timer=t[3], camo=t[4], regrow=t[5], sent=t[6],
                       modifiers=[WaveModifier(modifier_id=a, interval_multiplier=b, remaining=c) for a, b, c in t[7]],
                       bloonset=t[8], sender=t[9], queued_tick=t[10])


def _status_unpack(t: tuple) -> Any:
    from bloonsim.engine.status import StatusInstance

    return StatusInstance(bit=t[0], remaining=t[1], layers_left=t[2], speed_scale=t[3], damage_rate=t[4],
                          dot_timer=t[5], source_tower=t[6], source_player=t[7], params=t[8], permanent=t[9],
                          duration=t[10])


def _bloons_unpack(b: Any, t: tuple) -> None:
    n = t[0]
    b.n = n
    for k, (name, dt) in enumerate(_ARR):
        setattr(b, name, np.frombuffer(t[1 + k], dtype=dt).copy())
    b.statuses = {bid: {st[0]: _status_unpack(st) for st in sts} for bid, sts in t[20]}
    b.hit_ring = dict(t[21])
    b.moab_ancestors = dict(t[22])
    b.overflow = dict(t[23])
    b.last_damage_type = dict(t[24])
    b.engine_flags = dict(t[25])
    b.regrow_history = dict(t[26])


def _side_unpack(side: Any, t: tuple) -> None:
    from bloonsim.engine.state import SpawnModifierInstance

    _bloons_unpack(side.bloons, t[3])
    nw, sq, head, counter = t[4]
    sp = side.spawner
    sp.natural_waves = [_wave_unpack(w) for w in nw]
    sp.send_queue = [_wave_unpack(w) for w in sq]
    sp.head_starts_next_tick = head
    sp.spawn_counter = counter
    side.spawn_modifiers = [SpawnModifierInstance(id=m[0], source=m[1], owner_player=m[2], remaining=m[3], affects=m[4],
                                                  speed_multiplier=m[5], interval_multiplier=m[6],
                                                  health_multiplier=m[7], affects_children=m[8], persists=m[9],
                                                  params=m[10]) for m in t[5]]
    r = side.round
    (r.round, r.active, r.natural_alive, r.completed_at, r.spawn_window, r.pattern_round, r.pattern_pos) = t[6]
    side.stats = _stats_unpack(t[7])


def _player_unpack(p: Any, t: tuple) -> None:
    from bloonsim.match.state import PowerTrackerState

    (_, _, p.cash, p.income, p.lives, p.income_timer, p.income_multiplier, p.game_time) = t[:8]
    trackers = []
    for i, (name, mx, uses, el) in enumerate(t[8]):
        cur = p.powers[i] if i < len(p.powers) and p.powers[i].power == name else None
        if cur is None:
            cur = PowerTrackerState(power=name, max_uses=mx)
        cur.max_uses, cur.uses, cur.elapsed = mx, uses, el
        trackers.append(cur)
    p.powers = trackers
    (p.global_power_lock, p.send_unlock_reducers, p.game_over, p.synced_opponent_cash,
     p.synced_opponent_income) = t[9:14]
    p.stats = _stats_unpack(t[14])
    p.net_tick_timer = t[15]
    p.synced_opponent_lives = t[16]


def template_like(ms: "MatchState") -> "MatchState":
    """A fresh MatchState to export a cloned Sim into: the fields no export writes (config, identities of the
    players / sides, the logs as of now, fingerprint) copied from ``ms``; everything else default (overwritten)."""
    from bloonsim.engine.state import SideState
    from bloonsim.match.events import EventLog
    from bloonsim.match.state import MatchState, PlayerState
    from bloonsim.rng import RngStreams

    return MatchState(
        config=ms.config,
        players=[PlayerState(index=p.index, loadout=p.loadout, cash=0.0, income=0.0, lives=0) for p in ms.players],
        sides=[SideState(index=s.index, map_name=s.map_name, map_side=s.map_side,
                         target_exclude_types=s.target_exclude_types, damage_exclude_types=s.damage_exclude_types)
               for s in ms.sides],
        rng=RngStreams(seed=ms.rng.seed), action_results=list(ms.action_results),
        events=EventLog(events=list(ms.events.events), keep_all=ms.events.keep_all),
        data_fingerprint=ms.data_fingerprint)


def export_into(sim: Any, ms: "MatchState") -> None:
    """Write ``sim`` into ``ms`` in place and append its new events / action results to the logs (the caller then
    calls ``sim.clear_log()`` if the Sim keeps running)."""
    from bloonsim.match.actions import ActionResult, RejectReason
    from bloonsim.match.events import Event, EventKind
    from bloonsim.match.state import MatchResult, NetMessage, RoundTimer
    from bloonsim.rng import MinStdRand, Stream

    d = sim.dump()
    (tick, next_id, action_seq, net_seq, _seed, streams, rnd, players, sides, pending, net, result, reported, events,
     results) = d
    ms.tick = tick
    ms.ids.next_id = next_id
    ms.action_seq = action_seq
    ms.net_seq = net_seq
    old = ms.rng.streams
    ms.rng.streams = {}
    for k, st in streams:
        s = old.get(k)
        if s is None:
            s = Stream(state=st)
        else:
            s.state = st
        ms.rng.streams[k] = s
    rs = ms.round
    rs.current = rnd[0]
    rs.timers = [RoundTimer(threshold=a, elapsed=b, round=c, reason=r) for a, b, c, r in rnd[1]]
    rs.round_seed = rnd[2]
    rs.round_rng = MinStdRand(state=rnd[3])
    rs.host_completed_at, rs.guest_completed_at, rs.round_started_at = rnd[4], rnd[5], rnd[6]
    for p, t in zip(ms.players, players):
        _player_unpack(p, t)
    for s, t in zip(ms.sides, sides):
        _side_unpack(s, t)
    ms.pending_actions = list(pending)
    ms.network = [NetMessage(deliver_at=a, seq=b, sender=c, kind=k, payload=pl, posted_tick=pt)
                  for a, b, c, k, pl, pt in net]
    ms.result = None if result is None else MatchResult(winner=result[0], reason=result[1], tick=result[2],
                                                        round=result[3])
    ms.reported = {k: set(v) for k, v in reported}
    ev = ms.events
    for kind, etick, player, side, data in events:
        ev.append(Event(kind=EventKind(kind), tick=etick, player=player, side=side, data=data))
    for rtick, player, seq, action, accepted, reason, info in results:
        ms.action_results.append(ActionResult(tick=rtick, player=player, seq=seq, action=action, accepted=accepted,
                                              reason=RejectReason(reason) if reason is not None else None, info=info))
