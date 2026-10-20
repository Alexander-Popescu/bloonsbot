"""Audit recordings R1, R2, R3, R5, R6, R7, R8 and T8 from the Sandbox session S.  [sim-a-audit] PENDING session S

``docs/review/python_reference_audit_2026-10-18.md`` "Recordings and trace tests that would settle the open points";
the session is step-by-step in ``docs/ground_truth/PHASE_A_PLAN_2026-10-19.md`` §0 (Sandbox on park, about 25 min).
Every test skips through the registry key ``sandbox_park_S`` (``tests/trace_real/_traces.py``) until the trace exists.

Each test extracts its observation from the S trace (the frame pattern is in its docstring) and compares it with
``EXPECTED[item]``. ``EXPECTED`` holds no guessed values: an item is ``None`` until the commit that records its
verdict, and a ``None`` item fails with the observation, the binary's prediction and the Python one, so the first run
on the recorded trace produces the verdict to write into ``EXPECTED`` and into the audit doc's verdict column. A
verdict that confirms a "probably wrong" item comes with its engine fix, a trace regression test, its own golden
commit (H4) and a ``semantics-v1`` move (ROADMAP A14).

R4 (TowerLifetime while disabled) is not here: it needs an opponent's Knock Out / Team Tower Stun, which the target
rules (Assault, Boosts Only) never offer; see the audit doc.
"""

from __future__ import annotations

import math
from collections.abc import Iterator
from typing import Any

import pytest

from tests.trace_real._traces import needs, trace

KEY = "sandbox_park_S"
pytestmark = [needs(KEY), pytest.mark.slow]

#: the local Sandbox field (slot 1 in every Sandbox trace so far: traces 3-6 of the Phase A inventory)
LOCAL = 1
#: verdict observations, filled in the commit that records them (None: not recorded yet)
EXPECTED: dict[str, Any] = {"R1": None, "R2": None, "R3": None, "R5": None, "R6": None, "R7": None, "R8": None,
                            "T8": None}
PREDICTIONS = {
    "R1": "binary (CWeapon::Fire CanHitCamo): camo bloons lose health on the piles (camo_hits > 0); pre-fix Python: "
          "they pass untouched. The sim has the binary rule since fix-rhs (2026-10-18).",
    "R2": "binary (CBaseTower::Process 0x1002b2702 sets the remove flag and falls through to the weapons): an expiring "
          "sentry can shoot in its expiry tick (with_shot > 0 over enough expiries, about 1 in 40); Python: never.",
    "R3": "binary (HandleEvent(CTowerRemovedEvent) only flags +0x184): the sentry runs one more Process in the sale "
          "tick (possibly a last projectile); Python: removed with the Engineer, absent and silent in the sale frame.",
    "R5": "unverifiable statically: the first ChainTasks bolt keeps GetFirstBloon(pos, TargetRange) (sim) or gets no "
          "bloon (the Monkey Acid blobs record target 0); decide with trace.diff run both ways.",
    "R6": "heap garbage: the out-of-range shuffle slot's x is whatever the 16th float holds; the sim's knob "
          "screen_wipe_oob_slot_value is 0.0.",
    "R7": "binary (CMap::CanPlaceTower): a land tower is accepted on PATH pixels without BLOCK (mask 0xA); the sim "
          "agrees (data/mask.py).",
    "R8": "binary: SPursuitInfo::HandleEvent(CBloonUpgradedEvent) moves the pursuit to the regrown bloon (non-zero "
          "step in the change tick); Python (and every pop case in the v4 trace): drop and re-pick, zero step.",
    "T8": "libc++ introsort partitions above 23 elements (not stable): equal-y towers may come out in an order a "
          "stable sort (Python, C++ port) does not give.",
}


def _verdict(item: str, observation: Any) -> None:
    exp = EXPECTED[item]
    if exp is None:
        pytest.fail(f"{item}: no verdict recorded yet. Observed {observation!r}. Prediction: {PREDICTIONS[item]} "
                    f"Write the observation into EXPECTED[{item!r}] and the verdict into the audit doc.")
    assert observation == exp, item


def _trace():
    from bloonsim.trace.reader import Trace

    return Trace.open(trace(KEY))


def _frames(tr) -> Iterator[Any]:  # noqa: ANN001
    yield from tr.frames(LOCAL)


def _power_use_ticks(tr, power: str) -> set[int]:  # noqa: ANN001
    """Ticks where the tracker of ``power`` counts one more use."""
    out, prev = set(), None
    for fr in _frames(tr):
        uses = sum(int(w["uses"]) for w in fr.powers if tr.power_name(w["key"]) == power)
        if prev is not None and uses > prev:
            out.add(fr.tick)
        prev = uses
    return out


def _task_key(k: dict) -> tuple:
    return (k["vtable"], k["id"], k["ptr"])


def test_r1_red_hot_spikes_hit_camo_bloons():
    """R1 (E1). Pattern: Red Hot Spikes piles (tower-less tasks, owner 0, first seen in a TrackPower_RedHotSpikes use
    frame) on the track ahead of camo Reds / Blues with no tower in reach (plan §0 S step 2). In every later frame: a
    pile whose ``pierce`` drops (or ``hits`` rises) while a camo bloon within 20 px of it loses health or vanishes.
    Observation: (piles, pile pierce drops, drops that coincide with a camo bloon losing health)."""
    from bloonsim.constants import STATUS_FLAGS

    tr = _trace()
    uses = _power_use_ticks(tr, "TrackPower_RedHotSpikes")
    camo = STATUS_FLAGS["Camo"]
    piles: dict[tuple, dict] = {}
    drops = camo_hits = 0
    prev = None
    for fr in _frames(tr):
        tasks = {_task_key(k): k for k in fr.tasks}
        if fr.tick in uses:
            for key, k in tasks.items():
                if k["owner_tower_id"] == 0 and (prev is None or key not in prev[0]):
                    piles[key] = k
        if prev is not None:
            ptasks, pbloons = prev
            for key in piles:
                k, pk = tasks.get(key), ptasks.get(key)
                if k is None or pk is None or k["pierce"] >= pk["pierce"]:
                    continue
                drops += 1
                for bid, pb in pbloons.items():
                    if not pb["status_mask"] & camo or math.hypot(pb["x"] - k["x"], pb["y"] - k["y"]) > 20.0:
                        continue
                    b = next((x for x in fr.bloons if x["id"] == bid and not x["removed"]), None)
                    if b is None or b["health"] < pb["health"]:
                        camo_hits += 1
                        break
        prev = (tasks, {b["id"]: b for b in fr.bloons if not b["removed"]})
    _verdict("R1", (len(piles), drops, camo_hits))


def _sentry_ids(tr, fr) -> set[int]:  # noqa: ANN001
    return {t["id"] for t in fr.towers if not t["removed"] and tr.tower_name(t["type"]).startswith(
        "MonkeyEngineerSentry")}


def _engineer_ids(tr, fr) -> set[int]:  # noqa: ANN001
    return {t["id"] for t in fr.towers if not t["removed"] and tr.tower_name(t["type"]) == "MonkeyEngineer"}


def _new_projectiles_by_owner(tr, fr, prev_keys: set) -> dict[int, int]:  # noqa: ANN001
    out: dict[int, int] = {}
    for k in fr.tasks:
        if tr.classes.get(k["vtable"]) == "11CProjectile" and _task_key(k) not in prev_keys:
            out[k["owner_tower_id"]] = out.get(k["owner_tower_id"], 0) + 1
    return out


def test_r2_expiring_sentry_last_weapon_pass():
    """R2 (N1). Pattern: an Engineer 0/0 with a steady stream of Reds (plan §0 S step 4); a sentry expires after 25 s
    while its Engineer stands. Expiry frame = the first frame without the sentry record (or with its removed flag)
    while an Engineer is present. The question: is a projectile owned by that sentry born in the expiry frame
    (``CBaseTower::Process`` runs the weapons after setting the remove flag), or never (Python removes first)?
    Observation: (sentry expiries, expiries with a sentry projectile born in the expiry frame)."""
    tr = _trace()
    expiries = with_shot = 0
    prev_sentries: set[int] = set()
    prev_keys: set = set()
    for fr in _frames(tr):
        sentries, engineers = _sentry_ids(tr, fr), _engineer_ids(tr, fr)
        gone = prev_sentries - sentries
        if gone and engineers:
            born = _new_projectiles_by_owner(tr, fr, prev_keys)
            for sid in gone:
                expiries += 1
                with_shot += born.get(sid, 0) > 0
        prev_sentries, prev_keys = sentries, {_task_key(k) for k in fr.tasks}
    _verdict("R2", (expiries, with_shot))


def test_r3_sentry_on_engineer_sale():
    """R3 (item 11). Pattern: the Engineer sold while a sentry fires at the stream (plan §0 S step 4). In the sale
    frame (the Engineer record gone or flagged removed) and the next: is the sentry still present in the sale frame,
    and is a sentry projectile born in it? Binary: one more sentry Process after the sale tick's flag; Python: the
    sentry leaves with the Engineer inside the sale action. Observation: per sale, (sentry present in the sale frame,
    sentry projectiles born in the sale frame, sentry present in the next frame)."""
    tr = _trace()
    out = []
    prev_eng: set[int] = set()
    prev_sentries: set[int] = set()
    prev_keys: set = set()
    pending_next: list[tuple] = []
    for fr in _frames(tr):
        sentries, engineers = _sentry_ids(tr, fr), _engineer_ids(tr, fr)
        for sids, present, born in pending_next:
            out.append((present, born, bool(sids & sentries)))
        pending_next = []
        if prev_eng - engineers and prev_sentries:
            born = _new_projectiles_by_owner(tr, fr, prev_keys)
            pending_next.append((prev_sentries, bool(prev_sentries & sentries),
                                 sum(born.get(s, 0) for s in prev_sentries)))
        prev_eng, prev_sentries, prev_keys = engineers, sentries, {_task_key(k) for k in fr.tasks}
    _verdict("R3", tuple(out))


def test_r5_lightning_bolts_first_bolt_target():
    """R5 (E2). Pattern: Lightning Bolts used twice on a dozen bloons (plan §0 S step 3). In each activation frame:
    the bloons that lose health (the first ChainTasks bolt's target among them) and the targets recorded by the
    tower-less tasks born in that frame. Then (by hand, audit R5) run ``bloonsim.trace.diff`` on the window twice,
    with the current context and with the first bolt given no bloon, and keep the one that matches. Observation:
    per use, (damaged bloon ids, sorted; target ids of the new tower-less tasks, sorted)."""
    tr = _trace()
    uses = _power_use_ticks(tr, "TrackPower_LightningBolts")
    out = []
    prev = None
    for fr in _frames(tr):
        if prev is not None and fr.tick in uses:
            ph = {b["id"]: b["health"] for b in prev[1]}
            hurt = sorted(b["id"] for b in fr.bloons if not b["removed"] and b["id"] in ph and b["health"] < ph[b["id"]])
            hurt += sorted(i for i in ph if not any(b["id"] == i and not b["removed"] for b in fr.bloons))
            targets = sorted(k["target_id"] for k in fr.tasks if k["owner_tower_id"] == 0
                             and _task_key(k) not in prev[0])
            out.append((tuple(hurt), tuple(targets)))
        prev = ({_task_key(k) for k in fr.tasks}, [b for b in fr.bloons if not b["removed"]])
    _verdict("R5", tuple(out))


def test_r6_juggerlanche_out_of_range_slot():
    """R6 (E6). Pattern: Juggerlanche used three times (plan §0 S step 3): the 15 projectiles born in each use frame
    (tower-less) sit at x = start + i * step except the one that took the never-written 16th offset of the shuffled
    vector (``CScreenWipeTask::FireAt`` @0x10060c4c6, shuffle @0x10060c842). Observation: per use, the creation-frame
    x of the projectiles off the arithmetic progression (rounded to 1e-3), to compare with
    ``screen_wipe_oob_slot_value``."""
    tr = _trace()
    uses = _power_use_ticks(tr, "TrackPower_Juggerlanche")
    out = []
    prev_keys: set = set()
    for fr in _frames(tr):
        if fr.tick in uses:
            xs = sorted(k["x"] for k in fr.tasks if k["owner_tower_id"] == 0 and k["is_projectile"]
                        and _task_key(k) not in prev_keys)
            steps = [round(b - a, 3) for a, b in zip(xs, xs[1:])]
            step = max(set(steps), key=steps.count) if steps else 0.0
            on = {round(xs[0] + i * step, 3) for i in range(len(xs))} if xs else set()
            out.append(tuple(round(x, 3) for x in xs if round(x, 3) not in on))
        prev_keys = {_task_key(k) for k in fr.tasks}
    _verdict("R6", tuple(out))


def test_r7_dart_placed_on_park_track_pixels():
    """R7 (E7). Pattern: Dart Monkeys placed with their centre on the park dirt path (plan §0 S step 6). For every
    Dart Monkey record that appears, the park mask value at its centre (side-local = world - field origin, truncated):
    a PATH pixel without BLOCK (0xA region) accepted by the game confirms ``CMap::CanPlaceTower``'s rule.
    Observation: (Dart placements, of which centred on PATH-without-BLOCK pixels)."""
    from bloonsim import constants as C
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.data.mask import BLOCK, PATH

    tr = _trace()
    su = tr.setup(LOCAL)
    side = "left" if int(su["side"]) == 0 else "right"
    ox, oy = C.FIELD_ORIGIN[side]
    mask = load_game_data(None).map("park").sides[side].mask
    seen: set[int] = set()
    on_path = 0
    for fr in _frames(tr):
        for t in fr.towers:
            if t["removed"] or t["id"] in seen or tr.tower_name(t["type"]) != "DartMonkey":
                continue
            seen.add(t["id"])
            v = mask.at(int(t["x"] - ox), int(t["y"] - oy))
            on_path += bool(v & PATH) and not v & BLOCK
    _verdict("R7", (len(seen), on_path))


def test_r8_heli_pursuit_of_a_regrown_bloon():
    """R8 (item 1, regrow). Pattern: a Heli Pilot in Pursuit chasing regrow Reds / Blues (plan §0 S step 5), aircraft
    recorded every tick (v4: ``pursuit_id``, position). A pursuit change whose new target is a bloon born in that tick
    at the old target's distance, one layer up (the regrow of the pursued bloon): the position step of that tick is
    non-zero if ``CBloonUpgradedEvent`` redirected the pursuit (binary), zero for Python's drop and re-pick.
    Observation: (pursuit changes to a regrown target, of which with a non-zero step)."""
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.trace.format import BLOON_REF_NOT_LIVE
    from bloonsim.trace.view import bloon_name

    children = {n: set(d.children) for n, d in load_game_data(None).bloons.items()}
    tr = _trace()
    changes = moved = 0
    prev_air: dict[int, dict] = {}
    prev_b: dict[int, dict] = {}
    for fr in _frames(tr):
        cur_b = {b["id"]: b for b in fr.bloons if not b["removed"]}
        for a in fr.aircraft or []:
            pa = prev_air.get(a["id"])
            old, new = (pa or {}).get("pursuit_id"), a["pursuit_id"]
            if pa is None or new == old or new in (0, BLOON_REF_NOT_LIVE) or old in (0, BLOON_REF_NOT_LIVE, None):
                continue
            ob, nb = prev_b.get(old), cur_b.get(new)
            if ob is None or nb is None or new in prev_b or old in cur_b:
                continue
            if (nb["path_index"] == ob["path_index"] and abs(nb["distance"] - ob["distance"]) < 1e-3
                    and bloon_name(ob["type"]) in children[bloon_name(nb["type"])]):  # one layer up: a regrow
                changes += 1
                moved += math.hypot(a["x"] - pa["x"], a["y"] - pa["y"]) > 0.0
        prev_air = {a["id"]: a for a in fr.aircraft or []}
        prev_b = cur_b
    _verdict("R8", (changes, moved))


def test_t8_tower_order_at_24_and_more_towers():
    """T8 (N3). Pattern: 24 or more towers on the field, among them two Dart Monkeys at exactly the same y and a Dart
    Monkey plus a Tack Shooter at the same y (plan §0 S step 7). After every placement (a new tower id), the recorded
    tower vector (frame order, aircraft excluded) against Python's ``draw_sort_towers`` (stable sort of the previous
    order with the new tower appended). Observation: (placements checked with 24+ towers, placements whose recorded
    order differs from the stable sort)."""
    from types import SimpleNamespace

    from bloonsim.data.gamedata import load_game_data
    from bloonsim.engine.towers import TowerState, draw_sort_towers

    gd = load_game_data(None)
    tr = _trace()
    checked = differ = 0
    prev_order: list[int] = []
    for fr in _frames(tr):
        live = [t for t in fr.towers if not t["removed"]]
        order = [t["id"] for t in live]
        new = [i for i in order if i not in prev_order]
        if new and len(order) >= 24:
            recs = {t["id"]: t for t in live}
            start = [i for i in prev_order if i in recs] + sorted(new)
            side = SimpleNamespace(towers={i: TowerState(id=i, type_name=tr.tower_name(recs[i]["type"]),
                                                         x=recs[i]["x"], y=recs[i]["y"]) for i in start})
            draw_sort_towers(side, gd)
            checked += 1
            differ += list(side.towers) != order
        prev_order = order
    _verdict("T8", (checked, differ))
