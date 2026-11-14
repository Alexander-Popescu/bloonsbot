"""Audit recordings R1, R2, R3, R5, R6, R7, R8 and T8 from the Sandbox session S.  [sim-a-audit] [sim-s-audit]

``docs/review/python_reference_audit_2026-10-18.md`` "Recordings and trace tests that would settle the open points";
the session is step-by-step in ``docs/ground_truth/PHASE_A_PLAN_2026-10-19.md`` §0 (Sandbox on park). Recorded
2026-10-21: registry key ``sandbox_park_S`` (``tests/trace_real/_traces.py``), recorder v5, 16 381 ticks, local slot 1.

Each test extracts its observation from the S trace (the frame pattern is in its docstring) and compares it with
``EXPECTED[item]``, recorded from the first run (commit sim-s-audit); an item whose pattern the recording never
produced (R2, R7, R8, T8) skips with the reason naming what a top-up recording must contain, so the test runs on
the top-up without a change. ``EXPECTED`` holds no guessed values: a ``None`` item fails with the observation, the
binary's prediction and the Python one.

What the trace holds (measured): two Red Hot Spikes piles (owners 609 at 4869, 611 at 7100), Lightning Bolts at
8690 and 9321, Glue Storm 9676, Juggerlanche 9838 and 10324, Exploding Mega Pineapples 10552, Lots of Glue 10754;
one Engineer (628, 11596-12485) with one sentry (10630, 12223-12486) sold with it; a Heli (631) in Pursuit from
13128; six Dart Monkeys from 15240; at most 7 towers at once. Sandbox keeps every power tracker's ``uses`` at 0, so
the uses are read from the frames (``bloonsim.trace.inputs.sandbox_power_uses``: the power tower's tasks and the
cooldown resets), the ``uses`` counter only on non-Sandbox traces.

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
#: the top-up sitting (same day, 11 969 ticks): an Engineer with five sentries, two expiring naturally (R2), three
#: alive at its sale (R3), one Red Hot Spikes pile among camo bloons (R1), 32 Dart Monkeys (T8)
KEY2 = "sandbox_park_S2"
pytestmark = [pytest.mark.slow]
S = pytest.param(KEY, marks=needs(KEY), id="S")
S2 = pytest.param(KEY2, marks=needs(KEY2), id="S2")

#: the local Sandbox field (slot 1 in every Sandbox trace so far: traces 3-6 of the Phase A inventory)
LOCAL = 1
#: verdict observations, recorded 2026-10-21 from the first run on the S and S2 traces (None: not recorded yet);
#: an item read from both traces is keyed (item, trace key)
EXPECTED: dict[Any, Any] = {
    # (piles, pierce drops, drops that coincide with a camo bloon losing health): S pile 611 (placed 7100 at
    # (307.8, 217.1)) took camo Blues 130 / 132 / 134 / 463 / 464 and camo Reds 129 / 131 / 133 / 465 (8052-9297);
    # S2 pile 618 (placed 4494 at (452.8, 142.8)) among camo bloons
    ("R1", KEY): (2, 39, 12),
    ("R1", KEY2): (1, 19, 19),
    # (sentry expiries, expiries with a sentry projectile born in the expiry frame, expiries whose sentry weapon
    # had a target or was cooling down in the frame before): S2 sentries 10607 (3076) and 10609 (3677) expired
    # with their gun IDLE and no bloon in range, so the last weapon pass had nothing to fire at (skip)
    ("R2", KEY2): None,
    # per sale: (sentry listed in the sale frame, its removed flag there, sentry projectiles born there, listed in
    # the next frame, born in the next frame): S Engineer 628 gone in 12486, sentry 10630 flagged there, gone 12487;
    # S2 Engineer 605 gone in 4176, sentries 10611 / 10613 / 10615 flagged there, gone 4177 (guns IDLE, no target);
    # one tuple per sale (the S2 sale's three sentries are summed into its tuple)
    ("R3", KEY): ((True, True, 0, False, 0),),
    ("R3", KEY2): ((True, True, 0, False, 0),),
    # per use: (bloons on the field, bloons hurt in the activation frame, target ids of the power's new tasks):
    # 8690 empty field; 9321 thirteen camo Reds 20-80 px from the drop point, first bolt hits nothing
    "R5": ((0, (), (0, 0, 0, 0)), (13, (), (0, 0, 0, 0))),
    # per use: (expected x missing from the 15 juggernauts, x present instead): the shuffle's out-of-range slot
    # replaces offset 2 (x 286) with x 256 = the start point + 0 in both uses (knob 0.0)
    "R6": (((286.0,), (256.0,)), ((286.0,), (256.0,))),
    "R7": None,  # no Dart on a PATH pixel (skip)
    "R8": None,  # no pursued bloon regrew (skip)
    # (most towers at once, placements checked with 24+ towers, placements whose recorded order differs from the
    # stable sort, placements with two live towers at exactly equal y): S2's 32 Darts, 9 placements at 24-32
    # towers all in the stable-sort order; no exact-y tie (grid drops differ by 0.02-0.6 px), so the libc++
    # partition's tie behaviour is still unobserved
    ("T8", KEY2): (32, 9, 0, 0),
}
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
#: what a top-up Sandbox recording (park, recorder v5) must contain for the items the S trace could not decide
TOP_UP = {
    "R2": "an Engineer 0/0 beside the track with a steady stream of Reds spawned from the Sandbox HUD for the whole "
          "25 s of each sentry, so that a sentry expires while its gun has a target (S: the only sentry was sold "
          "with its Engineer 4.4 s old; S2: the two expiring sentries had an IDLE gun and no bloon in range at "
          "their expiry frames 3076 / 3677)",
    "T8": "24 or more towers with two placed at EXACTLY the same y (place one, then drop the next on the same "
          "grid row without moving the mouse vertically) and a Dart Monkey plus a Tack Shooter at the same y (S2's "
          "32 Darts differ in y by 0.02-0.6 px: no tie)",
    "R7": "a Dart Monkey dropped with its centre on the park dirt path (a PATH pixel without BLOCK, e.g. local "
          "(119, 23) or (171, 72), 13-23 px from where the six S Darts stand); a refused drop leaves no record, so "
          "only an accepted one shows (the S Darts all stand on mask 0x0 land)",
    "R8": "a Heli Pilot 2/0 in Pursuit over regrow bloons that survive a layer pop for 3 s (regrow Blues / Greens "
          "spawned in numbers, or a 1/0 Heli): the S trace has one regrow event in 16 381 ticks and no pursued "
          "bloon regrew (every one of the 70 pursuit changes is a re-pick after a pop). CLOSED by session P "
          "(private_wattle_P1, frames 16809 and 17039: the pursuit follows the regrown bloon with a non-zero step; "
          "fixed [p-pursuit], tests/trace_real/test_private_park_powers.py, tests/verify/test_heli_pursuit_regrow.py)",
}


def _verdict(item: str, observation: Any, key: str | None = None) -> None:
    k = (item, key) if (item, key) in EXPECTED else item
    exp = EXPECTED[k]
    if exp is None:
        pytest.fail(f"{item}: no verdict recorded yet. Observed {observation!r}. Prediction: {PREDICTIONS[item]} "
                    f"Write the observation into EXPECTED[{k!r}] and the verdict into the audit doc.")
    assert observation == exp, item


def _skip_no_data(item: str, observation: Any, key: str = KEY) -> None:
    pytest.skip(f"{item}: no data in trace {key} (observed {observation!r}); a top-up recording needs "
                f"{TOP_UP[item]}")


def _trace(key: str = KEY):
    from bloonsim.trace.reader import Trace

    return Trace.open(trace(key))


def _frames(tr) -> Iterator[Any]:  # noqa: ANN001
    yield from tr.frames(LOCAL)


def _is_sandbox(tr) -> bool:  # noqa: ANN001
    su = tr.setup(LOCAL)
    return bool(su and su.get("game_mode_name") == "Sandbox")


def _power_uses(tr, power: str) -> dict[int, int]:  # noqa: ANN001
    """{activation tick: power tower id (0 when unknown)} of ``power`` on the local field. Sandbox never counts a
    tracker's ``uses``: the uses come from the power tower's tasks and the cooldown resets
    (``inputs.sandbox_power_uses``); elsewhere from the ``uses`` counter."""
    if _is_sandbox(tr):
        from bloonsim.data.gamedata import load_game_data
        from bloonsim.trace.inputs import sandbox_power_uses
        from bloonsim.trace.view import Names

        gd = load_game_data(None, "Sandbox", "Sandbox")
        return {t: owner for t, s, p, owner, _x, _y in
                sandbox_power_uses(tr.frames(), lambda: Names.of_trace(tr), gd, lambda: tr.classes, LOCAL)
                if p == power}
    out, prev = {}, None
    for fr in _frames(tr):
        uses = sum(int(w["uses"]) for w in fr.powers if tr.power_name(w["key"]) == power)
        if prev is not None and uses > prev:
            out[fr.tick] = 0
        prev = uses
    return out


def _task_key(k: dict) -> tuple:
    return (k["vtable"], k["id"], k["ptr"])


def _owned_by(fr, owners: set[int]) -> list[dict]:  # noqa: ANN001
    return [k for k in fr.tasks if k["owner_tower_id"] in owners]


@pytest.mark.parametrize("key", [S])
def test_power_uses_are_read_from_the_frames(key):
    """The S trace's uses (Sandbox: ``uses`` stays 0): what the extractor must find before the items can be read."""
    tr = _trace(key)
    uses = {p: sorted(_power_uses(tr, p)) for p in ("TrackPower_RedHotSpikes", "TrackPower_LightningBolts",
                                                     "TrackPower_Juggerlanche", "TrackPower_GlueStorm",
                                                     "TrackPower_ExplodingMegaPineapples", "TrackPower_LotsOfGlue",
                                                     "TrackPower_MonkeyGlue")}
    assert uses == {"TrackPower_RedHotSpikes": [4869, 7100], "TrackPower_LightningBolts": [8690, 9321],
                    "TrackPower_Juggerlanche": [9838, 10324], "TrackPower_GlueStorm": [9676],
                    "TrackPower_ExplodingMegaPineapples": [10552], "TrackPower_LotsOfGlue": [10754],
                    "TrackPower_MonkeyGlue": []}
    assert all(int(w["uses"]) == 0 for fr in _frames(tr) for w in fr.powers)


@pytest.mark.parametrize("key", [S, S2])
def test_r1_red_hot_spikes_hit_camo_bloons(key):
    """R1 (E1). Pattern: Red Hot Spikes piles (the projectiles of the power tower's id, first seen in the use frame)
    on the track ahead of camo Reds / Blues with no tower in reach (plan §0 S step 2). In every later frame: a pile
    whose ``pierce`` drops (or ``hits`` rises) while a camo bloon within 20 px of it loses health or vanishes.
    Observation: (piles, pile pierce drops, drops that coincide with a camo bloon losing health). S: two piles, the
    second among camo bloons; S2: one pile (618 at 4494)."""
    from bloonsim.constants import STATUS_FLAGS

    tr = _trace(key)
    uses = _power_uses(tr, "TrackPower_RedHotSpikes")
    camo = STATUS_FLAGS["Camo"]
    piles: dict[tuple, dict] = {}
    drops = camo_hits = 0
    prev = None
    for fr in _frames(tr):
        tasks = {_task_key(k): k for k in fr.tasks}
        if fr.tick in uses:
            owner = uses[fr.tick]
            for tk, k in tasks.items():
                if k["is_projectile"] and (k["owner_tower_id"] == owner if owner else k["owner_tower_id"] == 0) \
                        and (prev is None or tk not in prev[0]):
                    piles[tk] = k
        if prev is not None:
            ptasks, pbloons = prev
            for tk in piles:
                k, pk = tasks.get(tk), ptasks.get(tk)
                if k is None or pk is None or (k["pierce"] >= pk["pierce"] and k["hits"] <= pk["hits"]):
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
    _verdict("R1", (len(piles), drops, camo_hits), key)


def _sentry_ids(tr, fr, flagged: bool = False) -> set[int]:  # noqa: ANN001
    return {t["id"] for t in fr.towers if (flagged or not t["removed"]) and tr.tower_name(t["type"]).startswith(
        "MonkeyEngineerSentry")}


def _engineer_ids(tr, fr) -> set[int]:  # noqa: ANN001
    return {t["id"] for t in fr.towers if not t["removed"] and tr.tower_name(t["type"]) == "MonkeyEngineer"}


def _new_projectiles_by_owner(tr, fr, prev_keys: set) -> dict[int, int]:  # noqa: ANN001
    out: dict[int, int] = {}
    for k in fr.tasks:
        if tr.classes.get(k["vtable"]) == "11CProjectile" and _task_key(k) not in prev_keys:
            out[k["owner_tower_id"]] = out.get(k["owner_tower_id"], 0) + 1
    return out


@pytest.mark.parametrize("key", [S2])
def test_r2_expiring_sentry_last_weapon_pass(key):
    """R2 (N1). Pattern: an Engineer 0/0 with a steady stream of Reds (plan §0 S step 4); a sentry expires after 25 s
    while its Engineer stands. Expiry frame = the first frame without the sentry record (or with its removed flag)
    while an Engineer is present. The question: is a projectile owned by that sentry born in the expiry frame
    (``CBaseTower::Process`` runs the weapons after setting the remove flag), or never (Python removes first)?
    Observation: (sentry expiries, expiries with a sentry projectile born in the expiry frame, expiries whose gun
    had a target or was cooling down in the frame before, i.e. could have fired). S has no expiry (its one sentry
    was sold with its Engineer at 4.4 s); S2's two natural expiries (10607 at 3076, 10609 at 3677) found the gun
    IDLE with no bloon in range, so the question is still open: skipped until a top-up with a stream in range."""
    tr = _trace(key)
    expiries = with_shot = could_fire = 0
    prev_sentries: dict[int, dict] = {}
    prev_keys: set = set()
    for fr in _frames(tr):
        sentries = {t["id"]: t for t in fr.towers if not t["removed"]
                    and tr.tower_name(t["type"]).startswith("MonkeyEngineerSentry")}
        engineers = _engineer_ids(tr, fr)
        gone = set(prev_sentries) - set(sentries)
        if gone and engineers:
            born = _new_projectiles_by_owner(tr, fr, prev_keys)
            for sid in gone:
                expiries += 1
                with_shot += born.get(sid, 0) > 0
                gun = prev_sentries[sid]["weapons"][0] if prev_sentries[sid]["weapons"] else {}
                could_fire += bool(gun.get("target_id")) or int(gun.get("state", 2)) != 2
        prev_sentries, prev_keys = sentries, {_task_key(k) for k in fr.tasks}
    if could_fire == 0:
        _skip_no_data("R2", (expiries, with_shot, could_fire), key)
    _verdict("R2", (expiries, with_shot, could_fire), key)


@pytest.mark.parametrize("key", [S, S2])
def test_r3_sentry_on_engineer_sale(key):
    """R3 (item 11). Pattern: the Engineer sold while a sentry stands (plan §0 S step 4). Sale frame = the first
    frame without the Engineer record (or with its removed flag). Per sale: (the sentry listed in the sale frame,
    its ``removed`` flag there (+0x184 set by HandleEvent(CTowerRemovedEvent)), sentry projectiles born in the sale
    frame, the sentry listed in the next frame, sentry projectiles born in the next frame). Binary: the flagged
    sentry runs one more Process and leaves after it (listed with the flag in the sale frame when it precedes the
    Engineer in the vector, gone the frame after); pre-fix Python: removed inside the sale action, absent from the
    sale frame. The four sentries (S 10630; S2 10611 / 10613 / 10615) had no target at the sale (gun IDLE), so a
    last shot is unobserved; the flag-then-one-more-Process order is what the frames show."""
    tr = _trace(key)
    out = []
    prev_eng: set[int] = set()
    prev_sentries: set[int] = set()
    prev_keys: set = set()
    pending_next: list[tuple] = []
    for fr in _frames(tr):
        listed, engineers = _sentry_ids(tr, fr, flagged=True), _engineer_ids(tr, fr)
        flagged = {t["id"] for t in fr.towers if t["removed"]}
        born = None
        for sids, present, flag, shots in pending_next:
            born = born if born is not None else _new_projectiles_by_owner(tr, fr, prev_keys)
            out.append((present, flag, shots, bool(sids & listed), sum(born.get(s, 0) for s in sids)))
        pending_next = []
        if prev_eng - engineers and prev_sentries:
            born = born if born is not None else _new_projectiles_by_owner(tr, fr, prev_keys)
            pending_next.append((prev_sentries, bool(prev_sentries & listed), bool(prev_sentries & flagged),
                                 sum(born.get(s, 0) for s in prev_sentries)))
        prev_eng, prev_sentries, prev_keys = engineers, _sentry_ids(tr, fr), {_task_key(k) for k in fr.tasks}
    _verdict("R3", tuple(out), key)


@pytest.mark.parametrize("key", [S])
def test_r5_lightning_bolts_first_bolt_target(key):
    """R5 (E2). Pattern: Lightning Bolts used twice (plan §0 S step 3). In each activation frame: the bloons on the
    field, the bloons that lose health (the first ChainTasks bolt's target among them) and the target ids recorded
    by the power tower's tasks born in that frame. Observation per use: (bloons on the field, hurt bloon ids sorted,
    new task target ids sorted). The game's first bolt hit nothing in both uses (8690: empty field; 9321: 13 camo Reds
    in range, chain target 0, no damage task), the live task's second bolt (9352) pops Red 457: the first bolt gets no
    bloon (audit E2 closed: `powers_track.NO_TARGET_ROOT_TYPES` has FireOverTime since sim-s-audit)."""
    tr = _trace(key)
    uses = _power_uses(tr, "TrackPower_LightningBolts")
    out = []
    prev = None
    for fr in _frames(tr):
        if prev is not None and fr.tick in uses:
            ph = {b["id"]: b["health"] for b in prev[1]}
            hurt = sorted(b["id"] for b in fr.bloons if not b["removed"] and b["id"] in ph and b["health"] < ph[b["id"]])
            hurt += sorted(i for i in ph if not any(b["id"] == i and not b["removed"] for b in fr.bloons))
            owner = uses[fr.tick]
            targets = sorted(k["target_id"] for k in fr.tasks if k["owner_tower_id"] == owner
                             and _task_key(k) not in prev[0])
            out.append((len([b for b in fr.bloons if not b["removed"]]), tuple(hurt), tuple(targets)))
        prev = ({_task_key(k) for k in fr.tasks}, [b for b in fr.bloons if not b["removed"]])
    _verdict("R5", tuple(out))


@pytest.mark.parametrize("key", [S])
def test_r6_juggerlanche_out_of_range_slot(key):
    """R6 (E6). Pattern: Juggerlanche used twice (plan §0 S step 3): the 15 projectiles of the power tower born in
    the use frame and the 14 after it (one per tick) enter at the top edge at x = start + i * step, i = 1..15 (slot
    1: start = the field's left edge x0 = 256, step = 240 / 16 = 15), except the one that took the never-written 16th
    offset of the shuffled vector (``CScreenWipeTask::FireAt`` @0x10060c4c6, shuffle @0x10060c842). Observation per
    use: (expected x values missing, x values present instead), to compare with ``screen_wipe_oob_slot_value``: x =
    start + value. Both uses: offset 2 (x 286) replaced by x 256 = start + 0.0 (the knob's default)."""
    tr = _trace(key)
    uses = _power_uses(tr, "TrackPower_Juggerlanche")
    su = tr.setup(LOCAL)
    m = tr.match or {}
    x0 = float(m["rect1_a"] if int(su["side"]) else m["rect0_a"])
    x1 = float(m["rect1_b"] if int(su["side"]) else m["rect0_b"])
    out = []
    prev_keys: set = set()
    pending: dict[int, list[float]] = {}
    for fr in _frames(tr):
        if fr.tick in uses:
            pending[uses[fr.tick]] = []
        for owner, xs in list(pending.items()):
            xs += [float(k["x"]) for k in fr.tasks if k["owner_tower_id"] == owner and k["is_projectile"]
                   and _task_key(k) not in prev_keys]
            if len(xs) >= 15:
                step = (x1 - x0) / 16.0
                expected = {round(x0 + i * step, 3) for i in range(1, 16)}
                got = {round(x, 3) for x in xs}
                out.append((tuple(sorted(expected - got)), tuple(sorted(got - expected))))
                del pending[owner]
        prev_keys = {_task_key(k) for k in fr.tasks}
    _verdict("R6", tuple(out))


@pytest.mark.parametrize("key", [S, S2])
def test_r7_dart_placed_on_park_track_pixels(key):
    """R7 (E7). Pattern: Dart Monkeys placed with their centre on the park dirt path (plan §0 S step 6). For every
    Dart Monkey record that appears, the park mask value at its centre (side-local = world - field origin, truncated):
    a PATH pixel without BLOCK (0xA region) accepted by the game confirms ``CMap::CanPlaceTower``'s rule.
    Observation: (Dart placements, of which centred on PATH-without-BLOCK pixels). The six S Darts all stand on mask
    0x0 land 13-23 px from the nearest PATH pixel (a refused drop is not recorded): skipped until a top-up."""
    from bloonsim import constants as C
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.data.mask import BLOCK, PATH

    tr = _trace(key)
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
    if on_path == 0:
        _skip_no_data("R7", (len(seen), on_path), key)
    _verdict("R7", (len(seen), on_path), key)


@pytest.mark.parametrize("key", [S])
def test_r8_heli_pursuit_of_a_regrown_bloon(key):
    """R8 (item 1, regrow). Pattern: a Heli Pilot in Pursuit chasing regrow Reds / Blues (plan §0 S step 5), aircraft
    recorded every tick (v4: ``pursuit_id``, position). A pursuit change whose new target is a bloon born in that tick
    at the old target's distance, one layer up (the regrow of the pursued bloon): the position step of that tick is
    non-zero if ``CBloonUpgradedEvent`` redirected the pursuit (binary), zero for Python's drop and re-pick.
    Observation: (regrow events on the field, pursuit changes to a regrown target, of which with a non-zero step).
    The S trace: one regrow event, no pursued bloon regrew (70 pursuit changes, all re-picks after a pop): skipped
    until a top-up."""
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.trace.format import BLOON_REF_NOT_LIVE
    from bloonsim.trace.view import bloon_name

    children = {n: set(d.children) for n, d in load_game_data(None).bloons.items()}
    tr = _trace(key)
    regrows = changes = moved = 0
    prev_air: dict[int, dict] = {}
    prev_b: dict[int, dict] = {}
    for fr in _frames(tr):
        cur_b = {b["id"]: b for b in fr.bloons if not b["removed"]}
        for bid, nb in cur_b.items():
            if bid in prev_b:
                continue
            for oid, ob in prev_b.items():
                if oid not in cur_b and nb["path_index"] == ob["path_index"] and \
                        abs(nb["distance"] - ob["distance"]) < 1e-3 and \
                        bloon_name(ob["type"]) in children[bloon_name(nb["type"])]:
                    regrows += 1
                    break
        for a in fr.aircraft or []:
            pa = prev_air.get(a["id"])
            old, new = (pa or {}).get("pursuit_id"), a["pursuit_id"]
            if pa is None or new == old or new in (0, BLOON_REF_NOT_LIVE) or old in (0, BLOON_REF_NOT_LIVE, None):
                continue
            ob, nb = prev_b.get(old), cur_b.get(new)
            if ob is None or nb is None or new in prev_b or old in cur_b:
                continue
            # (session P: the regrown bloon holds the old one's distance after its move of that tick, so the new
            # record is up to one tick of speed ahead of the old one's previous frame)
            if (nb["path_index"] == ob["path_index"] and 0.0 <= nb["distance"] - ob["distance"] <= 3.0
                    and bloon_name(ob["type"]) in children[bloon_name(nb["type"])]):  # one layer up: a regrow
                changes += 1
                moved += math.hypot(a["x"] - pa["x"], a["y"] - pa["y"]) > 0.0
        prev_air = {a["id"]: a for a in fr.aircraft or []}
        prev_b = cur_b
    if changes == 0:
        _skip_no_data("R8", (regrows, changes, moved))
    _verdict("R8", (regrows, changes, moved))


@pytest.mark.parametrize("key", [S2])
def test_t8_tower_order_at_24_and_more_towers(key):
    """T8 (N3). Pattern: 24 or more towers on the field, among them two Dart Monkeys at exactly the same y and a Dart
    Monkey plus a Tack Shooter at the same y (plan §0 S step 7). After every placement (a new tower id), the recorded
    tower vector (frame order, aircraft excluded) against Python's ``draw_sort_towers`` (stable sort of the previous
    order with the new tower appended). Observation: (most towers at once, placements checked with 24+ towers,
    placements whose recorded order differs from the stable sort, placements with two live towers at exactly equal
    y). S never holds more than 7 towers; S2 holds up to 32 Darts: every order at 24+ towers equals the stable sort,
    but no two Darts share an exact y (the grid drops differ by 0.02-0.6 px), so the introsort's tie behaviour
    (what N3 asks) is still unobserved: the equal-order verdict stands, the tie needs a top-up."""
    from types import SimpleNamespace

    from bloonsim.data.gamedata import load_game_data
    from bloonsim.engine.towers import TowerState, draw_sort_towers

    gd = load_game_data(None)
    tr = _trace(key)
    checked = differ = most = ties = 0
    prev_order: list[int] = []
    for fr in _frames(tr):
        live = [t for t in fr.towers if not t["removed"]]
        order = [t["id"] for t in live]
        most = max(most, len(order))
        new = [i for i in order if i not in prev_order]
        if new and len(order) >= 24:
            recs = {t["id"]: t for t in live}
            start = [i for i in prev_order if i in recs] + sorted(new)
            side = SimpleNamespace(towers={i: TowerState(id=i, type_name=tr.tower_name(recs[i]["type"]),
                                                         x=recs[i]["x"], y=recs[i]["y"]) for i in start})
            draw_sort_towers(side, gd)
            checked += 1
            differ += list(side.towers) != order
            ties += len({float(t["y"]) for t in live}) < len(live)
        prev_order = order
    if checked == 0:
        _skip_no_data("T8", (most, checked, differ, ties), key)
    _verdict("T8", (most, checked, differ, ties), key)
