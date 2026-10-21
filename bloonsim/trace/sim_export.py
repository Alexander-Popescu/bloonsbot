"""Export simulator state as trace records (same schema as the game recorder).

``SimExporter(gd)`` turns ``(MatchState, slot)`` into the record list of one frame. :func:`export_match` writes a
whole sim run to a ``.btrace`` file, so real and simulated runs are read and compared by the same code.
Fields the sim does not model are written as NaN (floats) or 0; :mod:`bloonsim.trace.view` skips NaN.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from bloonsim.constants import BLOON_TYPE_FLAGS, DT, STATUS_FLAGS, TARGET_MODE_FLAGS
from bloonsim.trace import format as F
from bloonsim.trace.reader import Frame, FrameAssembler, decode_record
from bloonsim.trace.writer import TraceWriter, encode_record

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.match import Match
    from bloonsim.match.state import MatchState

NAN = math.nan
Records = list[tuple[int, dict[str, Any]]]


class DeadTaskRecorder:
    """``Phase.CLEAN_TARGETS`` override for exports and diffs (sim behaviour unchanged): remembers the tasks that
    ``engine.tasks.clean_targets`` drops (they died in this tick) and the task order before the drop.

    The game recorder lists a projectile for one more frame with ``dead = 1`` after it dies (it is still in the
    CWeaponTaskManager vector when the frame is written); the sim removes it in the same tick. With a recorder,
    :meth:`SimExporter.frame_records` puts those tasks back, in their vector position, with ``dead = 1`` and their
    final state, so the exported frame matches the game's."""

    def __init__(self, inner: Callable[..., None] | None = None) -> None:
        self.inner = inner
        #: slot -> (tick, task ids in vector order before the drop, {id: dropped task})
        self.dropped: dict[int, tuple[int, list[int], dict[int, Any]]] = {}

    def __call__(self, ms: "MatchState", gd: "GameData", ctx: Any) -> None:
        side = ms.sides[ctx.slot]
        dead = {tid: t for tid, t in side.tasks.items() if not getattr(t, "alive", True)}
        self.dropped[ctx.slot] = (ctx.tick, list(side.tasks), dead)
        if self.inner is not None:
            self.inner(ms, gd, ctx)
        else:
            from bloonsim.engine.tasks import clean_targets

            clean_targets(ms, gd, ctx)

    def tasks(self, ms: "MatchState", slot: int) -> list[Any]:
        """The field's task list as the game's frame lists it: the live vector plus this tick's dropped tasks."""
        side = ms.sides[slot]
        rec = self.dropped.get(slot)
        if rec is None or rec[0] != ms.tick - 1 or not rec[2]:
            return list(side.tasks.values())
        _, order, dead = rec
        out, seen = [], set()
        for tid in order:
            t = dead.get(tid)
            if t is None:
                t = side.tasks.get(tid)
            if t is not None:
                out.append(t)
                seen.add(tid)
        out.extend(t for tid, t in side.tasks.items() if tid not in seen)
        return out


def install_dead_task_recorder(match: "Match") -> DeadTaskRecorder:
    """Install a :class:`DeadTaskRecorder` on an existing Match (chained with any CLEAN_TARGETS override)."""
    from bloonsim.engine import phases as P
    from bloonsim.match import match as M

    prev = match.phase_overrides.get(P.Phase.CLEAN_TARGETS)
    if isinstance(prev, DeadTaskRecorder):
        return prev
    if isinstance(prev, str):
        prev = P.resolve(prev)
    rec = DeadTaskRecorder(prev)
    match.phase_overrides[P.Phase.CLEAN_TARGETS] = rec
    match._slot = M._bind(P.SLOT_PHASE_ORDER, match.phase_overrides)
    return rec


class SimExporter:
    """Stateful per run: tower/power names are sent once; wave identities are stable serials. ``dead``: a
    :class:`DeadTaskRecorder` installed on the Match (frames then list the tasks that died this tick, as the game)."""

    def __init__(self, gd: "GameData", dead: DeadTaskRecorder | None = None) -> None:
        self.gd = gd
        self.dead = dead
        self.tower_names = list(gd.towers)
        self.power_names = list(gd.powers)
        self._tower_flag = {n: 1 << i for i, n in enumerate(self.tower_names)}
        self._power_flag = {n: i for i, n in enumerate(self.power_names)}  # index mode (more than 64 powers)
        self._names_sent = False
        self._wave_ids: dict[int, tuple[Any, int]] = {}  # id(obj) -> (obj kept alive, serial)

    def tower_flag(self, name: str) -> int:
        if name not in self._tower_flag:  # sub-towers / power towers not in gd.towers
            self.tower_names.append(name)
            self._tower_flag[name] = 1 << (len(self.tower_names) - 1)
            self._names_sent = False
        return self._tower_flag[name]

    def _wave_serial(self, w: Any) -> int:
        k = id(w)
        e = self._wave_ids.get(k)
        if e is None or e[0] is not w:
            e = (w, len(self._wave_ids) + 1)
            self._wave_ids[k] = e
        return e[1]

    def header_records(self, ms: "MatchState") -> Records:
        return [(F.R_MATCH, {"match_index": 0, "local_slot": 0, "skip_connection": 1, "step": DT,
                             **{f"rect{s}_{c}": NAN for s in (0, 1) for c in "abcd"}}),
                (F.R_NOTE, {"text": f"bloonsim export: map={ms.config.map_name} seed={ms.config.seed}"})]

    def frame_records(self, ms: "MatchState", slot: int) -> Records:
        gd = self.gd
        p = ms.players[slot]
        side = ms.sides[slot]
        out: Records = []
        bloon_rows = self._bloon_rows(side)
        tasks = self.dead.tasks(ms, slot) if self.dead is not None else list(side.tasks.values())
        # tower names first (types may grow with sub-towers)
        for t in side.towers.values():
            self.tower_flag(t.type_name)
        if not self._names_sent:
            out.append((F.R_TYPENAMES, {"category": F.CAT_TOWERS, "mode": 0, "names": self.tower_names}))
            out.append((F.R_TYPENAMES, {"category": F.CAT_POWERS, "mode": 1, "names": self.power_names}))
            self._names_sent = True
        rs = side.round
        # v6: round_end = CGame+0xe17 (set by the round-end event, cleared by the next round start) = the engine's
        # completed_at (match.rounds.process_round_end_check); wall_ns 0 = no wall clock in a sim export
        out.append((F.R_FRAME, {"slot": slot, "over1": int(p.game_over), "recorded_every": 1, "tick": ms.tick - 1,
                                "clock": p.game_time, "step": DT, "acc": NAN, "speed": 1.0, "procmul": 1.0,
                                "n_bloons": len(bloon_rows), "n_towers": len(side.towers), "n_tasks": len(tasks),
                                "round_end": int(rs.completed_at is not None), "wall_ns": 0}))
        out.append((F.R_PLAYER, {"cash": p.cash, "income": p.income, "income_mult": p.income_multiplier,
                                 "lives": p.lives, "income_timer": p.income_timer, "net_income_timer": NAN,
                                 "global_cd": p.global_power_lock, "clock_started": 1}))
        out.append((F.R_ROUND, {"round": rs.round, "active": int(rs.active), "window": rs.spawn_window, "rbe": 0,
                                "rf_round": ms.round.current, "rf_rng": ms.round.round_rng.state & 0xFFFFFFFF,
                                "cell_w": NAN, "cell_h": NAN, "n_sent": len(side.spawner.send_queue)}))
        if slot == 0:
            for tm in ms.round.timers:
                out.append((F.R_TIMER, {"threshold": tm.threshold, "elapsed": tm.elapsed, "round": tm.round}))
        for tr in p.powers:
            out.append((F.R_POWER, {"key": self._power_flag.get(tr.power, 0), "elapsed": tr.elapsed,
                                    "uses": tr.uses}))
        for i, w in enumerate(side.spawner.send_queue):
            out.append((F.R_WAVE, {"queue": 0, "camo": int(w.camo), "regen": int(w.regrow), "sent": int(w.sent),
                                   "index": i, "bloon_type": BLOON_TYPE_FLAGS.get(w.bloon, 0),
                                   "count": w.remaining_count, "raw_interval": w.interval, "duration": NAN,
                                   "id": 0, "interval": w.interval, "timer": w.timer, "n_mods": len(w.modifiers),
                                   "ptr": self._wave_serial(w)}))
        bt = side.bloons
        order = gd.bloon_order
        for i in bloon_rows:
            bid = int(bt.id[i])
            sts = bt.statuses.get(bid) or {}
            mask = 0
            for bit in sts:
                mask |= int(bit)
            # Camo and Regen are columns in the sim, statuses in the game (engine.bloons notes): export their bits
            if bool(bt.camo[i]):
                mask |= STATUS_FLAGS["Camo"]
            if bool(bt.regrow[i]):
                mask |= STATUS_FLAGS["Regen"]
            flags = bytearray(8)
            flags[F.BLOON_FLAG_POPPED_BYTE] = 1 if bool(bt.popped[i]) else 0
            out.append((F.R_BLOON, {"id": bid, "type": BLOON_TYPE_FLAGS.get(order[int(bt.type_idx[i])], 0),
                                    "x": float(bt.x[i]), "y": float(bt.y[i]), "distance": float(bt.distance[i]),
                                    "health": float(bt.health[i]), "max_health": float(bt.max_health[i]),
                                    "flags": bytes(flags), "removed": 0, "n_status": len(sts), "status_mask": mask,
                                    "path_index": int(bt.route[i])}))
            for bit in sorted(sts):
                s = sts[bit]
                out.append((F.R_STATUS, {"bloon_id": bid, "type": int(bit),
                                         "duration": float(getattr(s, "duration", NAN)),
                                         "remaining": float(getattr(s, "remaining", NAN)),
                                         "layers": int(getattr(s, "layers_left", 0))}))
        for t in side.towers.values():
            if getattr(t, "kind", "tower") == "aircraft":
                continue  # tower records: CTowerManager's towers only (aircraft live in CAircraftManager, below)
            ul0 = sum(1 for x in t.upgrade_seq if x == 0)
            # [s-sentry] flags["sold"] is the game's remove flag +0x184 (the recorder's `removed`): a tower flagged
            # after its Process this tick (a sentry whose Engineer left, a sacrifice victim) is listed with it set
            # and leaves after its next Process, as in the game's vector (session S trace frame 12486)
            out.append((F.R_TOWER, {"id": t.id, "type": self.tower_flag(t.type_name), "x": t.x, "y": t.y,
                                    "ul0": ul0, "ul1": len(t.upgrade_seq) - ul0,
                                    "spent": int(round(t.total_spent)),
                                    "target_mode": TARGET_MODE_FLAGS.get(t.targeting, 0),
                                    "rng": t.rng_state & 0xFFFFFFFF, "removed": 1 if t.flags.get("sold") else 0,
                                    "n_slots": len(t.weapons), "n_children": len(t.children)}))
            out.extend(self._weapon_rows(t))
        # v4: aircraft (CAircraftManager order = the sim's insertion order), each followed by its weapons
        for a in side.towers.values():
            if getattr(a, "kind", "tower") != "aircraft":
                continue
            out.append((F.R_AIRCRAFT, self._aircraft_row(side, a)))
            out.extend(self._weapon_rows(a))
        for k in tasks:
            proj = getattr(k, "kind", "") == "projectile"
            priv = getattr(k, "private", None) or {}
            detached = bool(priv.get("weapon_detached"))  # engine.towers._detach_tasks
            src = priv.get("wse_src")
            if src is not None and src[1] not in (side.bloons.statuses.get(src[0]) or {}):
                detached = True  # [tv2-ice] fired by a weapon status effect that no longer exists (weapons.fire_from_bloon)
            rec: dict[str, Any] = {"owner_tower_id": 0 if detached else int(getattr(k, "owner_tower", 0) or 0),
                                   "dead": int(not getattr(k, "alive", True)), "is_projectile": int(proj),
                                   "ptr": int(getattr(k, "id", 0))}
            if proj:
                rec.update({"id": k.id, "x": k.x, "y": k.y, "px": k.prev_x, "py": k.prev_y, "pierce": k.pierce_left,
                            "hits": len(k.hit_moabs), "target_id": k.target_bloon or 0, "elapsed": k.elapsed,
                            "lifetime": NAN})
            else:
                rec.update({"x": float(getattr(k, "x", NAN)), "y": float(getattr(k, "y", NAN))})
            out.append((F.R_TASK, rec))
        out.append((F.R_FRAME_END, {"slot": slot, "tick": ms.tick - 1}))
        return out

    def _weapon_rows(self, t: Any) -> Records:
        bank_slots = self._bank_slots(t)
        bal = float(t.bank.balance) if getattr(t, "bank", None) is not None else 0.0
        return [(F.R_WEAPON, {"tower_id": t.id, "slot": w.slot, "slot_enabled": 1,
                              "enabled": int(w.enabled), "state": int(w.phase), "timer": w.timer,
                              "target_id": w.target or 0, "fire_delay": NAN,
                              "cooldown": NAN if w.cooldown_override is None else w.cooldown_override,
                              "range": NAN, "ammo_cap": -1,
                              "ammo_left": -1 if w.ammo is None else w.ammo,
                              "shots": w.shots_this_round,
                              "balance": bal if w.slot in bank_slots else NAN})
                for w in t.weapons if w is not None]

    def _bank_slots(self, t: Any) -> frozenset[int]:
        """v5 ``balance``: weapon slots whose resolved params carry a non-zero ``MaxMoney`` (the recorder writes NaN
        when CWeapon+0x16c is 0). The sim keeps one balance per tower (``TowerState.bank``,
        ``engine.collectables.BankState``; None until the first deposit or interest step = the game's ctor 0)."""
        from bloonsim.engine.towers import spec as tower_spec

        try:
            rt = tower_spec(self.gd, t)
        except Exception:  # noqa: BLE001 - test doubles of GameData / TowerState
            return frozenset()
        return frozenset(i for i, w in enumerate(rt.weapons)
                         if w is not None and float(w.params.get("MaxMoney", 0) or 0) > 0)

    def _aircraft_row(self, side: Any, a: Any) -> dict[str, Any]:
        """The ``aircraft`` record of a sim aircraft (``engine.aircraft.AirState``; fields the sim does not keep stay
        NaN / 0). Coordinates are side-local like every other sim record."""
        from bloonsim.engine import aircraft as air

        parent = side.towers.get(a.parent_id) if getattr(a, "parent_id", None) is not None else None
        children = list(getattr(parent, "children", ()) or ()) if parent is not None else []
        rot = a.flags.get("rotation_deg") if isinstance(getattr(a, "flags", None), dict) else None
        rec: dict[str, Any] = {
            "id": a.id, "parent_id": parent.id if parent is not None else 0,
            "child_index": children.index(a.id) if a.id in children else -1,
            "type": self.tower_flag(a.type_name), "x": a.x, "y": a.y,
            "angle": NAN if rot is None else float(rot),
            "rotates_to_target": int(bool(a.flags.get("rotates_to_target"))) if isinstance(a.flags, dict) else 0,
            "n_slots": len(a.weapons), "rng": a.rng_state & 0xFFFFFFFF, "ptr": a.id,
        }
        st = air.state(a)
        if st is None:
            return rec
        try:
            radius, speed = air.radius(self.gd, a), air.speed(self.gd, a)
        except Exception:  # noqa: BLE001 - test doubles of GameData
            radius = speed = NAN
        (pax, pay), (pbx, pby) = st.patrol
        rec.update({
            "mode": st.mode, "prev_mode": st.prev_mode, "target_x": st.move_target[0], "target_y": st.move_target[1],
            "on_path": int(st.on_path), "use_target_path": int(st.use_target_path), "removed": int(st.remove),
            "has_path": int(st.has_path), "path_index": st.path_index, "dist": st.dist,
            "vel_x": st.vel[0], "vel_y": st.vel[1], "centre_x": st.centre[0], "centre_y": st.centre[1],
            "radius": radius, "speed": speed, "patrol_ax": pax, "patrol_ay": pay, "patrol_bx": pbx, "patrol_by": pby,
            "patrol_idx": st.patrol_idx, "pursuit_id": st.pursuit or 0, "curve_idx": st.curve_idx,
            "curve_target_id": st.curve_target or 0, "join_x": st.join_t[0], "join_y": st.join_t[1],
            "join_dx": st.join_d[0], "join_dy": st.join_d[1],
        })
        return rec

    @staticmethod
    def _bloon_rows(side: Any) -> list[int]:
        bt = side.bloons
        return [i for i in range(bt.n) if bool(bt.alive[i])]


def sim_frames(ex: SimExporter, ms: "MatchState", slots: tuple[int, ...] = (0, 1)) -> list[Frame]:
    """The current sim state as decoded frames (records go through the binary encoding, so values are rounded
    exactly like a written trace)."""
    out = []
    for slot in slots:
        fa = FrameAssembler()
        for t, v in ex.frame_records(ms, slot):
            fr = fa.feed(t, decode_record(t, encode_record(t, v)[8:]))
            if fr is not None:
                out.append(fr)
    return out


def export_match(match: "Match", path: str | Path, ticks: int, *,
                 before_step: Callable[["Match"], None] | None = None) -> Path:
    """Run ``match`` for ``ticks`` ticks, writing both slots after every tick (slot 0 then slot 1). Tasks that die
    in a tick are listed in that tick's frame with ``dead = 1`` (:class:`DeadTaskRecorder`), as the game records."""
    ex = SimExporter(match.gd, dead=install_dead_task_recorder(match))
    with TraceWriter(path, header_extra={"match": {"index": 0, "local_slot": 0, "spectating": False,
                                                   "live_online": False, "source": "bloonsim"},
                                         "config": {"map": match.state.config.map_name,
                                                    "seed": match.state.config.seed}}) as w:
        w.records(ex.header_records(match.state))
        for _ in range(ticks):
            if match.result is not None:
                break
            if before_step is not None:
                before_step(match)
            match.step()
            for slot in (0, 1):
                w.records(ex.frame_records(match.state, slot))
    return Path(path)
