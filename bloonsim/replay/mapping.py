"""Map decoded replay events to ``bloonsim.match.actions`` (REPLAY_FORMAT.md §5).

Each client stream holds the messages that player sent, so every action belongs to the stream's client. Positions on
the wire are relative to the centre of the sender's side (:data:`bloonsim.replay.format.FIELD_CENTRE`); positions in
event 26 (manual target) are relative to the tower. Tower ids are the **game's** ids (``CBaseTower+0x110``), which
differ from sim ids: :func:`remap_tower_ids` rewrites them once the diff tool knows which sim tower each placement
created (``ActionResult.info["tower_id"]``).

Events that are ground truth but not player commands (net ticks, lives, rounds, leaks, eco data) are not actions;
read them with ``ParsedReplay.events(...)``.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

from bloonsim.match import actions as A
from bloonsim.replay import format as F
from bloonsim.replay.parser import DecodedMessage

ET = F.EventType


@dataclass(frozen=True, slots=True)
class ReplayAction:
    tick: int
    player: int
    action: A.Action
    time: float  # recording clock (s)
    game_time: float  # sender's match clock estimate (s)
    event_type: int
    message_index: int
    #: game tower id the action refers to (PlaceTower: the id the game assigned)
    game_tower_id: int | None = None
    #: index (in ParsedReplay.actions) of the PlaceTower that created the referenced tower, if seen
    place_ref: int | None = None
    note: str | None = None


@dataclass(slots=True)
class _Tower:
    name: str
    x: float
    y: float
    tiers: list[int]
    place_ref: int
    sold: bool = False


@dataclass(slots=True)
class _PlayerState:
    towers: dict[int, _Tower] = field(default_factory=dict)
    sub_to_parent: dict[int, int] = field(default_factory=dict)
    #: [overclock] tower id -> the ability index of its latest event 25 (the tap before an Overclock pick)
    last_ability: dict[int, int] = field(default_factory=dict)
    #: [ace-path] FollowPath tower id -> its aircraft's path index after the latest event 24 (DefaultFlightPath 0)
    air_path: dict[int, int] = field(default_factory=dict)
    #: [sacrifice] tick of the client's latest Temple Of The Monkey God upgrade (None: none yet)
    temple_tick: int | None = None


#: [air-cmd] flight-mode bit -> the sim's ``flight_mode`` name (engine.aircraft.MODE_BITS)
AIR_MODE_NAMES: dict[int, str] = {1: "FollowPath", 2: "Patrol", 4: "FollowPlayer", 8: "LockInPlace",
                                  0x10: "RedeployTower", 0x20: "Pursuit"}
#: [ace-path] towers whose aircraft fly FollowPath with no flight-mode buttons (``AcePlane.tower``: no
#: AvailableFlightModes, InitialFlightMode FollowPath, DefaultFlightPath 0): their event 24 carries the new path
#: index, not a mode bit
FOLLOW_PATH_TOWERS = frozenset({"MonkeyAce"})
#: [ace-path] FollowPath unit paths (engine.aircraft.unit_paths: vertical figure-8, horizontal figure-8, circle)
N_FLIGHT_PATHS = 3
#: [overclock] largest |dx| + |dy| (px) between an Overclock's picked point and a standing tower
OVERCLOCK_PICK_TOL = 1.0
#: [sub-ids] towers whose sub-towers (``CreateTower``: Engineer sentries) the player can retarget; the sentries are
#: never in a 15 message, so their ids are the client's own (10600-13400 over the 310 replays)
SUBTOWER_PARENTS = frozenset({"MonkeyEngineer"})
#: [sub-ids] ``map_actions(dropped=...)`` keys: engine-side event 27s that are not player inputs
DROP_ECHO = "move_target_echo"
DROP_LAUNCHED = "move_target_launched"
#: [sub-ids] counted, kept as before: an aircraft event 24 / 28 on an id the stream never listed
KEPT_UNRESOLVED = "aircraft_unresolved"
#: [sub-ids] counted: event 23 on an Engineer sentry -> a sub-tower ref (``trace.inputs.subtower_ref``)
MAPPED_SENTRY = "sentry_targeting"
#: [overclock-echo] counted, left out: an event 30 on a tower id of the OTHER client's stream (the receiver's echo of
#: the opponent's Overclock pick: DUEKDTO 52262 in the Engineer owner's stream, 52291 in the other's, 38 of them)
DROP_OVERCLOCK_ECHO = "overclock_echo"
#: [sacrifice] counted, left out: the 16 messages of the towers a Temple Of The Monkey God upgrade sacrifices (the
#: game removes each sacrificed tower with one: DUDLYPA 91630 temple, 5 sells 91631-91638; DUEKDTO 51105 temple, 13
#: sells 51168-51186, the very towers the simulator's sacrifice takes; 13 sells in 18 ticks are not a player's clicks)
DROP_SACRIFICE = "sacrifice_sell"
#: [sacrifice] the sells within this many ticks after a temple upgrade of the same client are its sacrifices
SACRIFICE_ECHO_TICKS = 120
#: [sacrifice] the upgrade that sacrifices: Super Monkey path 0 (Laser Blasts line) tier 4
SACRIFICE_TOWER, SACRIFICE_PATH, SACRIFICE_TIER = "SuperMonkey", 0, 4


def _u32_f32(u: Any) -> float:
    """The f32 whose bits are the u32 ``u`` (event 30's fields)."""
    import struct

    return float(struct.unpack("<f", struct.pack("<I", int(u) & 0xFFFFFFFF))[0])


def _local(x: float, y: float) -> tuple[float, float]:
    cx, cy = F.FIELD_CENTRE
    return float(x) + cx, float(y) + cy


def map_actions(msgs: Iterable[DecodedMessage], dropped: dict[str, int] | None = None) -> list[ReplayAction]:
    """Decoded messages -> sim actions, sorted by (tick, player, message index). ``dropped`` (updated in place)
    counts the events left out or rewritten by [sub-ids] (:data:`DROP_ECHO`, :data:`DROP_LAUNCHED`,
    :data:`KEPT_UNRESOLVED`, :data:`MAPPED_SENTRY`)."""
    from bloonsim.trace.inputs import subtower_ref

    states = {0: _PlayerState(), 1: _PlayerState()}
    counts: dict[str, int] = dropped if dropped is not None else {}

    def count(key: str) -> None:
        counts[key] = counts.get(key, 0) + 1
    out: list[ReplayAction] = []

    def add(m: DecodedMessage, act: A.Action, tid: int | None = None, ref: int | None = None,
            note: str | None = None) -> int:
        out.append(ReplayAction(m.tick, m.client, act, m.time, m.game_time, int(m.event_type or -1), m.index,
                                tid, ref, note))
        return len(out) - 1

    for m in msgs:
        if m.kind != "event" or m.event is None or not m.event.ok or m.client not in states:
            continue
        st = states[m.client]
        f = m.event.fields
        t = m.event.type
        tid = f.get("tower_id")
        tw = st.towers.get(tid) if tid is not None else None
        ref = tw.place_ref if tw is not None else None
        if t == ET.OpponentBuiltATower:
            name = F.tower_name(f["tower_flag"])
            if name is None:
                continue
            x, y = _local(f["x"], f["y"])
            # [seeds] extractor v6: the owner's tower RNG (``seed`` -> tower+0x330 on the mirror)
            seed = f.get("seed")
            i = add(m, A.PlaceTower(name, x, y, rng_state=None if seed is None else int(seed)), tid)
            tiers = [0, 0]
            st.towers[tid] = _Tower(name, x, y, tiers, i)
            for sub in f.get("subtower_ids", []):
                st.sub_to_parent[sub] = tid
            for path, target in ((0, f["tier_p1"]), (1, f["tier_p2"])):  # pre-upgraded builds (rare)
                while tiers[path] < target:
                    tiers[path] += 1
                    add(m, A.UpgradeTower(tid, path), tid, i, note="tier carried by build event")
        elif t == ET.OpponentSoldATower:
            # [sell-dedupe] one 16 message per tower object the game removes, not per player sale:
            # * a sold tower's sub-towers (a Heli Pilot's aircraft, ``subtower_ids`` of its 15 message) each get their
            #   own message right after the parent's (2026-10-29 DUAHLFW: 28 of 70);
            # * a power or boost is a temporary tower object the game creates from the 51 / 32 message itself (never
            #   in a 15 message) and removes with a 16 message one tick later (TrackPower_BestBundles,
            #   EconomyPower_GeneticallyEnhancedCrops, TowerBoost: 6 of 70);
            # * a second message for a tower already sold.
            # None of them is a player's SellTower (the trace deriver sees one sale per placed tower).
            if tid in st.sub_to_parent or tw is None or tw.sold:
                continue
            if st.temple_tick is not None and 0 <= m.tick - st.temple_tick <= SACRIFICE_ECHO_TICKS:
                # [sacrifice] a tower the temple took (the simulator's upgrade sacrifices it itself)
                count(DROP_SACRIFICE)
                tw.sold = True
                continue
            add(m, A.SellTower(tid), tid, ref)
            tw.sold = True
        elif t == ET.OpponentUpgradedATower:
            new = [int(f["tier_p1"]), int(f["tier_p2"])]
            old = tw.tiers if tw is not None else [0, 0]
            note = None if tw is not None else "upgrade of a tower not seen being built"
            for path in (0, 1):
                while old[path] < new[path]:
                    old[path] += 1
                    add(m, A.UpgradeTower(tid, path), tid, ref, note)
                    if tw is not None and tw.name == SACRIFICE_TOWER and path == SACRIFICE_PATH \
                            and old[path] == SACRIFICE_TIER:
                        st.temple_tick = int(m.tick)  # [sacrifice]
            if tw is None:
                st.towers[tid] = _Tower("?", 0.0, 0.0, old, -1)
        elif t == ET.OpponentTowerTargetModeChanged:
            mode = F.target_mode_name(f["mode_flag"])
            if mode is None:
                continue
            if tw is None and tid not in st.sub_to_parent and any(o.name in SUBTOWER_PARENTS
                                                                   for o in st.towers.values()):
                # [sub-ids] an Engineer sentry (CreateTower: never in a 15 message, its id is the client's own; 137
                # event 23s over the 310 replays, each from an Engineer owner's stream, 1-4 taps per sentry right
                # after it spawns). The replay holds no creation event for it, and its ids skip (10885 / 10888 /
                # 10890, 10931 / 10933 / 10937: the counter is shared with other local objects), so neither its
                # parent nor its creation ordinal is on the wire; only the id order is (a counter: creation order).
                # -> a sub-tower ref the player binds to its own sentries in that order (players.pro [sub-ids]).
                count(MAPPED_SENTRY)
                add(m, A.SetTargeting(subtower_ref(int(tid)), mode), tid, None, note="engineer sentry (raw id)")
                continue
            add(m, A.SetTargeting(tid, mode), tid, ref)
        elif t == ET.OpponentTargetPositionChanged:
            # handler @0x10021d2a6: SetManualTargetPosition(net + tower position)
            known = tw is not None and tw.place_ref >= 0
            bx, by = (tw.x, tw.y) if known else F.FIELD_CENTRE
            add(m, A.SetAimPoint(tid, bx + float(f["x"]), by + float(f["y"])), tid, ref,
                None if known else "tower position unknown: aim point relative to field centre")
        elif t == ET.OpponentUsedAbility:
            parent = st.sub_to_parent.get(tid, tid) if f.get("aircraft") else tid
            pref = st.towers[parent].place_ref if parent in st.towers else None
            add(m, A.UseAbility(parent, int(f["ability_index"])), parent, pref)
            st.last_ability[parent] = int(f["ability_index"])
        elif t in (ET.OpponentFlightPathChanged, ET.OpponentMovementPositionChanged,
                   ET.OpponentPatrolPositionChanged):
            # [air-ref] the aircraft commands name the aircraft (a sub-tower id of the 15 message, never built
            # itself: DUSFVMK 2295 of 2314 TowerCommands, all refused as no_such_tower before); the sim's
            # TowerCommand takes the placed tower and acts on its first aircraft (engine.subtowers.tower_command)
            if tid not in st.towers and tid not in st.sub_to_parent:
                other = states[1 - m.client]
                if t == ET.OpponentMovementPositionChanged:
                    # [sub-ids] an event 27 on an aircraft id the stream never built or listed is the engine's
                    # SetMovementTarget at the plane's creation, sent by both clients, not a player input (310
                    # replays: 4415 of 4436 such ids get exactly one, the rest two):
                    # * on the other stream's 15-message sub-tower: the build-time (0, -15) of the opponent's Ace /
                    #   Heli Pilot echoed (544 of 561 are (0, -15); the owner's own copy maps to the placed tower);
                    # * else a launched plane (Aircraft Carrier, Phoenix, Supply Drop: CLaunchAircraftTask), one per
                    #   plane in each stream in that client's own ids, at the same tower-relative point on both
                    #   (DUEFRCU: 925 / 691 at (-237.5, -272.6) / (-227.5, -272.6)); the sim's launch sets the same
                    #   target itself (engine.aircraft.launch: move_target).
                    count(DROP_ECHO if tid in other.sub_to_parent else DROP_LAUNCHED)
                    continue
                count(KEPT_UNRESOLVED)  # none in the 310 replays: kept as the replay names it
            parent = st.sub_to_parent.get(tid, tid)
            ptw = st.towers.get(parent)
            pref = ptw.place_ref if ptw is not None and ptw.place_ref >= 0 else None
            known = pref is not None
            note = None if known else "aircraft of a tower not seen being built"
            bx, by = (ptw.x, ptw.y) if known else F.FIELD_CENTRE
            v = int(f["path"]) if t == ET.OpponentFlightPathChanged else -1
            if t == ET.OpponentFlightPathChanged and ptw is not None and ptw.name in FOLLOW_PATH_TOWERS \
                    and 0 <= v < N_FLIGHT_PATHS:
                # [ace-path] an Ace's event 24 is the path button (ChangeFlightMode(delta) on a FollowPath plane:
                # SwitchToPath((idx + delta) mod 3, false)) and its u32 is the NEW path index: over the 310 replays
                # the Ace's values are only 0 / 1 / 2 (0 is no mode bit), the first one of each plane is 1 or 2 (from
                # DefaultFlightPath 0), and each one is the previous +1 (3431) or -1 (2592), never a repeat; only the
                # owner's stream sends them. Read as mode bits they were flight_mode FollowPath / Patrol (refused:
                # the Ace has no AvailableFlightModes) and flight_path 0. The sim's command takes the delta.
                cur = st.air_path.get(parent, 0)
                st.air_path[parent] = v
                cmd = A.TowerCommand(parent, "flight_path", ((v - cur) % N_FLIGHT_PATHS,))
            elif t == ET.OpponentFlightPathChanged:
                # [air-cmd] event 24's u32 is the flight-mode bit (engine.aircraft.MODE_BITS: DUSFVMK's Heli Pilots
                # send 8 LockInPlace, 32 Pursuit, 2 Patrol, 4 FollowPlayer) -> the sim's ``flight_mode <name>``
                mode = AIR_MODE_NAMES.get(v)
                cmd = (A.TowerCommand(parent, "flight_mode", (mode,)) if mode is not None
                       else A.TowerCommand(parent, "flight_path", (v,)))
            elif t == ET.OpponentMovementPositionChanged:
                # [air-cmd] event 27 = the movement target (FollowPlayer cursor / LockInPlace point) relative to the
                # tower: every Heli Pilot's first message is (0, -15), its build-time target (tower + (0,
                # MOVE_TARGET_OFFSET_Y), engine.aircraft) -> ``move_target x y`` in field coordinates
                cmd = A.TowerCommand(parent, "move_target", (bx + float(f["x"]), by + float(f["y"])))
            else:
                # [air-cmd] event 28: the two patrol points, taken as tower-relative like event 27 (not verified
                # against a trace: no traced match patrols)
                cmd = A.TowerCommand(parent, "patrol", (bx + float(f["x1"]), by + float(f["y1"]),
                                                        bx + float(f["x2"]), by + float(f["y2"])))
            add(m, cmd, parent, pref, note)
        elif t == ET.OpponentRedeploy:
            # [redeploy] event 29 (sent by CInGameTowerSelectionScreen::Input @0x1004e2b5e, played by
            # CNetworkGameController::HandleEvent<29> @0x10021d55e): the aircraft's id, the carried tower's id (u10)
            # and the drop point minus the aircraft's pad (+0x428, the placed tower) position (u14 / u18: f32 bits)
            # -> TowerCommand(placed tower, "redeploy", (x, y), target_tower_id=carried tower). Not in any replay of
            # the pool (none has an event 29); the carried tower's stored position takes the drop point at once (the
            # game moves it at the drop, after the flight)
            parent = st.sub_to_parent.get(tid, tid)
            ptw = st.towers.get(parent)
            pref = ptw.place_ref if ptw is not None and ptw.place_ref >= 0 else None
            bx, by = (ptw.x, ptw.y) if pref is not None else F.FIELD_CENTRE
            x, y = bx + _u32_f32(f["u14"]), by + _u32_f32(f["u18"])
            carried = int(f["u10"])
            ctw = st.towers.get(carried)
            if ctw is not None:
                ctw.x, ctw.y = x, y
            add(m, A.TowerCommand(parent, "redeploy", (x, y), target_tower_id=carried), parent, pref,
                None if pref is not None else "aircraft of a tower not seen being built")
        elif t == ET.OpponentOverclock:
            # [overclock] event 30 is (tower id, f32 dx, f32 dy): the picked tower's position relative to the
            # Engineer (DUSFVMK: each of the 10 picks lands exactly, 0.0 px, on one of the player's standing towers;
            # read as u32 the two fields were float bits). It is the pick after the button tap (event 25 of the
            # same tower, its ability index): -> ``UseAbility(engineer, slot, target_tower_id)``, the trace
            # deriver's [seg-a] form.
            if tw is None and tid in states[1 - m.client].towers:
                count(DROP_OVERCLOCK_ECHO)  # [overclock-echo] the opponent's pick, echoed by this client
                continue
            dx, dy = _u32_f32(f["target_tower_id"]), _u32_f32(f["u14"])
            target = None
            if tw is not None and tw.place_ref >= 0:
                px, py = tw.x + dx, tw.y + dy
                best = min(((abs(o.x - px) + abs(o.y - py), oid) for oid, o in st.towers.items()
                            if oid != tid and not o.sold and o.place_ref >= 0), default=None)
                if best is not None and best[0] <= OVERCLOCK_PICK_TOL:
                    target = best[1]
            slot = st.last_ability.get(tid)
            if target is None or slot is None:
                add(m, A.TowerCommand(tid, "overclock", (dx, dy)), tid, ref,
                    note="overclock pick: no standing tower at the picked point or no ability tap before it")
            else:
                add(m, A.UseAbility(tid, slot, target_tower_id=target), tid, ref,
                    note=f"overclock pick of tower {target}")
        elif t == ET.OpponentTowerSwitchedHand:
            add(m, A.TowerCommand(tid, "switch_hand", (int(f["hand"]),)), tid, ref)
        elif t == ET.OpponentSentBloonWave:
            name = F.bloonset_name(f["bloonset_flag"])
            if name is not None:
                add(m, A.SendBloons(name, bool(f["camo"]), bool(f["regen"])))
        elif t == ET.OpponentActivatedTowerBoost:
            add(m, A.ActivatePower("TowerPower_Boost"))
        elif t == ET.OpponentActivatedBloonBoost:
            add(m, A.ActivatePower("BloonPower_Boost"))
        elif t == ET.OpponentActivatedTowerMegaBoost:
            add(m, A.ActivatePower("TowerPower_MegaBoost"), note=f"raw b0c={f['b0c']} u10={f['u10']}")
        elif t == ET.OpponentPlayedAPower:
            name = F.power_name(int(f["power_index"]))
            if name is None:
                continue
            x, y = _local(f["x"], f["y"])
            target = int(f["target_tower_id"])
            add(m, A.ActivatePower(name, x, y, target if target not in (0, 0xFFFFFFFF) else None),
                note=f"target_player={f['target_player']}")
    out_sorted = sorted(range(len(out)), key=lambda i: (out[i].tick, out[i].player, out[i].message_index, i))
    new_index = {old: new for new, old in enumerate(out_sorted)}
    return [dataclasses.replace(out[i], place_ref=new_index.get(out[i].place_ref) if out[i].place_ref is not None
                                and out[i].place_ref >= 0 else None) for i in out_sorted]


_TOWER_ID_ACTIONS = (A.UpgradeTower, A.SellTower, A.SetTargeting, A.SetAimPoint, A.UseAbility, A.TowerCommand)


def remap_tower_ids(action: A.Action, id_map: Mapping[int, int]) -> A.Action:
    """Rewrite game tower ids to sim ids (``id_map[game_id] = sim_id``); also the ``target_tower_id`` of
    ``ActivatePower``, ([overclock]) of ``UseAbility`` and ([redeploy]) of ``TowerCommand``."""
    if isinstance(action, _TOWER_ID_ACTIONS) and action.tower_id in id_map:
        action = dataclasses.replace(action, tower_id=id_map[action.tower_id])
    if isinstance(action, (A.ActivatePower, A.UseAbility, A.TowerCommand)) \
            and getattr(action, "target_tower_id", None) in id_map:
        action = dataclasses.replace(action, target_tower_id=id_map[action.target_tower_id])
    return action


def action_summary(a: ReplayAction) -> dict[str, Any]:
    """Flat JSON-friendly row (dataset builder)."""
    act = a.action
    row: dict[str, Any] = {"tick": a.tick, "player": a.player, "time": round(a.time, 4),
                           "game_time": round(a.game_time, 4), "type": type(act).__name__,
                           "game_tower_id": a.game_tower_id}
    for fld in dataclasses.fields(act):
        v = getattr(act, fld.name)
        row[fld.name] = list(v) if isinstance(v, tuple) else v
    return row
