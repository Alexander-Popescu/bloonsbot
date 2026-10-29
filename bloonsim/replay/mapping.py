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


def _local(x: float, y: float) -> tuple[float, float]:
    cx, cy = F.FIELD_CENTRE
    return float(x) + cx, float(y) + cy


def map_actions(msgs: Iterable[DecodedMessage]) -> list[ReplayAction]:
    """Decoded messages -> sim actions, sorted by (tick, player, message index)."""
    states = {0: _PlayerState(), 1: _PlayerState()}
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
            i = add(m, A.PlaceTower(name, x, y), tid)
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
            if tw is None:
                st.towers[tid] = _Tower("?", 0.0, 0.0, old, -1)
        elif t == ET.OpponentTowerTargetModeChanged:
            mode = F.target_mode_name(f["mode_flag"])
            if mode is not None:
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
        elif t == ET.OpponentFlightPathChanged:
            add(m, A.TowerCommand(tid, "flight_path", (int(f["path"]),)), tid, ref)
        elif t == ET.OpponentMovementPositionChanged:
            add(m, A.TowerCommand(tid, "movement_position", (float(f["x"]), float(f["y"]))), tid, ref)
        elif t == ET.OpponentPatrolPositionChanged:
            add(m, A.TowerCommand(tid, "patrol", (float(f["x1"]), float(f["y1"]), float(f["x2"]),
                                                   float(f["y2"]))), tid, ref)
        elif t == ET.OpponentRedeploy:
            add(m, A.TowerCommand(tid, "redeploy", (f["u10"], f["u14"], f["u18"])), tid, ref)
        elif t == ET.OpponentOverclock:
            add(m, A.TowerCommand(tid, "overclock", (int(f["target_tower_id"]),)), tid, ref)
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
    """Rewrite game tower ids to sim ids (``id_map[game_id] = sim_id``); also ``ActivatePower.target_tower_id``."""
    if isinstance(action, _TOWER_ID_ACTIONS) and action.tower_id in id_map:
        return dataclasses.replace(action, tower_id=id_map[action.tower_id])
    if isinstance(action, A.ActivatePower) and action.target_tower_id in id_map:
        return dataclasses.replace(action, target_tower_id=id_map[action.target_tower_id])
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
