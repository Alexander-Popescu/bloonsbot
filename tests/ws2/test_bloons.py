"""WS2: the BLOONS phase (ES §2.1-2.2, §3)."""

from __future__ import annotations

import numpy as np
import pytest

from bloonsim.constants import DT, STATUS_FLAGS
from bloonsim.engine import bloons, status
from bloonsim.f32 import f32
from bloonsim.match.events import EventKind
from bloonsim.unknowns import UnknownsConfig

pytestmark = pytest.mark.needs_game_data


def ticks_until(threshold: float, inc: float = DT) -> int:
    t, n = f32(0.0), 0
    while not t >= f32(threshold):
        t, n = f32(t + inc), n + 1
    return n


def tick(h, n: int = 1, slot: int = 0) -> None:
    """Run only the BLOONS phase of one field (no round flow)."""
    for _ in range(n):
        bloons.process_bloons(h.ms, h.gd, h.ctx(slot))
        h.ms.tick += 1


def field(h, round_index: int = 1, slot: int = 0):
    side = h.ms.sides[slot]
    side.round.round = round_index
    return side


def add(h, name: str, *, slot: int = 0, sent: bool = True, camo: bool = False, regrow: bool = False) -> int:
    return bloons.add_bloon(h.ms.sides[slot], h.gd, h.ctx(slot), name, sent=sent, camo=camo, regrow=regrow)


def alive_types(h, slot: int = 0) -> list[str]:
    b = h.ms.sides[slot].bloons
    return [h.gd.bloon_order[t] for t, a in zip(b.type_idx[: b.n], b.alive[: b.n]) if a]


# ---------------------------------------------------------------------------------------------- speed


def test_bloon_speed_formula(wgd):
    r = wgd.rules
    for rnd in (1, 31, 36, 41, 60):
        ramp = max(1.0, 1 + (rnd - 31) * 0.2)
        expect = f32(70 * (1 + ramp * r.speed_modifier))
        assert bloons.bloon_speed(wgd, "Red", rnd) == pytest.approx(expect, rel=1e-6)
    assert bloons.bloon_speed(wgd, "ZOMG", 1) == pytest.approx(70 * (0.18 + r.speed_modifier), rel=1e-6)


@pytest.mark.conformance
def test_red_speed_73_5_with_medium_speed_modifier(wgd):
    """ARCHITECTURE §14.1: SpeedModifier 0.05 comes from Difficulty/Medium.mode (research/rounds.md says 0)."""
    assert wgd.rules.speed_modifier == pytest.approx(0.05)
    assert bloons.bloon_speed(wgd, "Red", 31) == f32(f32(70.0) * f32(1.0 + f32(0.05)))
    assert bloons.bloon_speed(wgd, "Red", 31) == pytest.approx(73.5, abs=1e-4)


def test_late_speed_factor():
    assert bloons.late_speed_factor(50) == 1.0
    assert bloons.late_speed_factor(102) == 1.0
    assert bloons.late_speed_factor(120) == pytest.approx(35 / 115 * 6.6, rel=1e-6)
    assert bloons.late_speed_factor(120) == pytest.approx(2.009, abs=1e-3)


def test_euler_move_float32(harness):
    h = harness()
    field(h, 1)
    bid = add(h, "Red")
    b = h.ms.sides[0].bloons
    s = bloons.bloon_speed(h.gd, "Red", 1)
    d = np.float32(0)
    for _ in range(5):
        tick(h)
        d = np.float32(d + np.float32(np.float32(np.float32(1.0) * np.float32(s)) * np.float32(DT)))
        assert b.distance[b.row_of(bid)] == d
    x, y = bloons.field_routes(h.ms.sides[0], h.gd, h.ctx(0))[1].position_at(float(d))
    assert (b.x[0], b.y[0]) == (np.float32(x), np.float32(y))


def test_zomg_speed_floor(harness, monkeypatch):
    h = harness()
    field(h, 1)
    zid, rid = add(h, "ZOMG"), add(h, "Red")
    b = h.ms.sides[0].bloons
    for bid in (zid, rid):
        b.statuses[bid] = {STATUS_FLAGS["Slow"]: object()}
    monkeypatch.setattr(status, "tick_statuses", lambda side, gd, ctx, row: status.StatusTick(speed_factor=0.25))
    tick(h)
    zb = bloons.bloon_speed(h.gd, "ZOMG", 1)
    rb = bloons.bloon_speed(h.gd, "Red", 1)
    assert b.distance[b.row_of(zid)] == pytest.approx(0.5 * zb * DT, rel=1e-5)
    assert b.distance[b.row_of(rid)] == pytest.approx(0.25 * rb * DT, rel=1e-5)
    monkeypatch.setattr(status, "tick_statuses", lambda side, gd, ctx, row: status.StatusTick(stop=True))
    d0 = b.distance.copy()
    tick(h)
    assert np.array_equal(b.distance, d0)


# ---------------------------------------------------------------------------------------------- health


@pytest.mark.conformance
def test_moab_class_health_scaling(wgd):
    assert bloons.initial_health(wgd, "MOAB", 40, sent=False, freeplay=False) == pytest.approx(920, abs=1e-3)
    assert bloons.initial_health(wgd, "ZOMG", 43, sent=False, freeplay=False) == pytest.approx(23200, abs=1e-2)
    assert bloons.initial_health(wgd, "MOAB", 31, sent=False, freeplay=False) == 200
    assert bloons.initial_health(wgd, "MOAB", 20, sent=True, freeplay=False) == 100
    assert bloons.initial_health(wgd, "MOAB", 30, sent=True, freeplay=False) == 200
    assert bloons.initial_health(wgd, "Ceramic", 44, sent=False, freeplay=True) == 38
    assert bloons.initial_health(wgd, "Ceramic", 44, sent=False, freeplay=False) == 10


def test_sent_bfb_children_have_full_health(harness):
    h = harness()
    side = field(h, 20)
    bid = add(h, "BFB", sent=True)
    b = side.bloons
    assert b.health[b.row_of(bid)] == 350
    tick(h, 3)
    bloons.mark_damage(side, b.row_of(bid), -1.0)
    tick(h)
    assert alive_types(h) == ["MOAB"] * 4
    assert [float(b.health[i]) for i in range(b.n) if b.alive[i]] == [200.0] * 4
    assert [bool(b.sent[i]) for i in range(b.n) if b.alive[i]] == [True] * 4


def test_sent_moab_at_round_20_has_100_hp(harness):
    h = harness()
    side = field(h, 20)
    bid = add(h, "MOAB", sent=True)
    assert side.bloons.health[side.bloons.row_of(bid)] == 100


def test_freeplay_ceramic(harness):
    h = harness()
    side = field(h, 44)
    bid = add(h, "Ceramic", sent=False)
    b = side.bloons
    r = b.row_of(bid)
    assert b.freeplay[r] and b.health[r] == 38 and b.max_health[r] == 38
    assert bloons.remaining_rbe(h.gd, side, r) == 38 + 47
    bloons.mark_damage(side, r, 0.0)
    tick(h)
    assert alive_types(h) == ["Rainbow"]
    assert side.round.natural_alive == 0


# ---------------------------------------------------------------------------------------------- pops


def test_pop_timing_and_children_do_not_move(harness):
    h = harness(unknowns=UnknownsConfig(child_spacing_px={"Ceramic": 6.5, "MOAB": 15.0}))
    side = field(h, 1)
    bid = add(h, "Ceramic")
    b = side.bloons
    tick(h, 10)
    # tick N: damage after the bloon moved -> still there, marked
    bloons.mark_damage(side, b.row_of(bid), 0.0)
    r = b.row_of(bid)
    assert b.alive[r] and b.popped[r]
    d_before = float(b.distance[r])
    step = float(f32(f32(bloons.bloon_speed(h.gd, "Ceramic", 1)) * DT))
    # tick N+1: it moves once, then pops into 2 Rainbows at {d - s, d}
    tick(h)
    d = f32(d_before + step)
    assert not b.alive[r]
    kids = [i for i in range(b.n) if b.alive[i]]
    assert [h.gd.bloon_order[b.type_idx[i]] for i in kids] == ["Rainbow", "Rainbow"]
    assert [float(b.distance[i]) for i in kids] == [f32(d - 6.5), d]
    assert all(b.id[i] > bid for i in kids)
    # children did not move in N+1; they move in N+2 (after compaction of the parent)
    tick(h)
    assert b.n == 2 and b.distance[1] > d


def test_moab_children_spacing(harness):
    h = harness(unknowns=UnknownsConfig(child_spacing_px={"MOAB": 15.0}))
    side = field(h, 1)
    bid = add(h, "MOAB")
    b = side.bloons
    tick(h, 30)
    bloons.mark_damage(side, b.row_of(bid), 0.0)
    tick(h)
    d = float(b.distance[b.row_of(bid)])
    kids = [i for i in range(b.n) if b.alive[i]]
    assert [float(b.distance[i]) for i in kids] == [f32(d - 30), f32(d - 15), d, f32(d + 15)]


def test_child_spacing_default_is_known(harness):
    # [RE-BLOONS] was a strict xfail (ES UNKNOWN 1); the spacing is now CONFIRMED statically (Ceramic: 15)
    h = harness()
    side = field(h, 1)
    bid = add(h, "Ceramic")
    tick(h, 5)
    b = side.bloons
    bloons.mark_damage(side, b.row_of(bid), 0.0)
    tick(h)
    kids = [i for i in range(b.n) if b.alive[i]]
    assert b.distance[kids[0]] < b.distance[kids[1]]
    assert abs(float(b.distance[kids[1]] - b.distance[kids[0]]) - 15.0) < 1e-3


def test_child_spacing_fallback_reports_unknown(harness):
    # [RE-BLOONS] the default (None) is the CONFIRMED rule now; only a per-type override without the parent's type
    # still falls back to 0 and reports UNKNOWN
    h = harness(unknowns=UnknownsConfig(child_spacing_px={"Zebra": 6.0}))
    side = field(h, 1)
    bid = add(h, "Black")
    bloons.mark_damage(side, side.bloons.row_of(bid), 0.0)
    tick(h)
    ev = [e for e in h.ms.events.events if e.kind is EventKind.UNKNOWN_FALLBACK]
    assert ev and ev[0].data["knob"] == "child_spacing_px"


def test_marked_bloon_at_path_end_leaks(harness):
    h = harness()
    side = field(h, 1)
    bid = add(h, "Ceramic", sent=False)
    b = side.bloons
    r = b.row_of(bid)
    route = bloons.field_routes(side, h.gd, h.ctx(0))[int(b.route[r])]
    b.distance[r] = np.float32(route.length)
    bloons.mark_damage(side, r, 0.0)
    tick(h)
    assert h.ms.players[0].lives == 150 - 104
    assert b.n == 1 and not b.alive[0]  # no children
    assert side.round.natural_alive == 0
    leak = [e for e in h.ms.events.events if e.kind is EventKind.BLOON_LEAKED]
    assert leak[0].data["rbe"] == 104 and leak[0].data["natural"]


def test_overkill_discarded_by_default(harness):
    h = harness()
    side = field(h, 1)
    bid = add(h, "Ceramic")
    bloons.mark_damage(side, side.bloons.row_of(bid), -50.0)
    tick(h)
    b = side.bloons
    assert alive_types(h) == ["Rainbow", "Rainbow"]
    assert [float(b.health[i]) for i in range(b.n) if b.alive[i]] == [1.0, 1.0]


def test_hit_memory_inheritance(harness):
    h = harness()
    side = field(h, 1)
    b = side.bloons
    mid = add(h, "MOAB")
    b.hit_ring[mid] = [99]
    bloons.mark_damage(side, b.row_of(mid), 0.0)
    tick(h)
    kids = [int(b.id[i]) for i in range(b.n) if b.alive[i]]
    assert len(kids) == 4
    for k in kids:
        assert b.hit_ring[k] == [99] and b.moab_ancestors[k] == [mid]
    # a Once projectile (id 7) hit the first Ceramic; its Rainbows inherit both rings
    b.hit_ring[kids[0]].append(7)
    bloons.mark_damage(side, b.row_of(kids[0]), 0.0)
    tick(h)
    rainbows = [int(b.id[i]) for i in range(b.n) if b.alive[i] and h.gd.bloon_order[b.type_idx[i]] == "Rainbow"]
    assert len(rainbows) == 2
    for k in rainbows:
        assert b.hit_ring[k] == [99, 7] and b.moab_ancestors[k] == [mid]


def test_natural_list_and_children(harness):
    h = harness()
    side = field(h, 1)
    bid = add(h, "Blue", sent=False)
    assert side.round.natural_alive == 1
    bloons.mark_damage(side, side.bloons.row_of(bid), 0.0)
    tick(h)
    b = side.bloons
    assert side.round.natural_alive == 0 and alive_types(h) == ["Red"]
    assert not b.natural[: b.n].any()


def test_camo_regrow_columns_copied_to_children(harness):
    h = harness()
    side = field(h, 1)
    bid = add(h, "Zebra", camo=True, regrow=True)
    b = side.bloons
    bloons.mark_damage(side, b.row_of(bid), 0.0)
    tick(h)
    kids = [i for i in range(b.n) if b.alive[i]]
    assert [h.gd.bloon_order[b.type_idx[i]] for i in kids] == ["Black", "White"]
    zebra = h.gd.bloon_order.index("Zebra")
    for i in kids:
        assert b.camo[i] and b.regrow[i] and b.spawned_type_idx[i] == zebra


def test_compact_and_row_of(harness):
    h = harness()
    field(h, 1)
    ids = [add(h, "Red") for _ in range(4)]
    side = h.ms.sides[0]
    b = side.bloons
    bloons.remove_bloon(side, b.row_of(ids[1]), counts_as_popped=True)
    b.hit_ring[ids[1]] = [1]
    tick(h)
    assert b.n == 3 and list(b.id[: b.n]) == [ids[0], ids[2], ids[3]]
    assert b.row_of(ids[3]) == 2 and ids[1] not in b.hit_ring
    with pytest.raises(KeyError):
        b.row_of(ids[1])
    assert len(b.x) == b.n


def test_underground_column_on_tunnel_map(harness):
    h = harness("mine")
    side = field(h, 1)
    msd = h.gd.map("mine").sides["left"]
    route = bloons.field_routes(side, h.gd, h.ctx(0))[msd.bloon_send_path]
    lo, hi = route.underground[0]
    ids = [add(h, "Red"), add(h, "MOAB")]
    b = side.bloons
    for bid in ids:
        b.distance[b.row_of(bid)] = np.float32((lo + hi) / 2)
    tick(h)
    assert b.underground[b.row_of(ids[0])] and not b.underground[b.row_of(ids[1])]  # MOAB-class never underground


# ---------------------------------------------------------------------------------------------- regrow


def _regrow_child(h, *, spawned: str = "Yellow"):
    side = field(h, 1)
    bid = add(h, spawned, regrow=True)
    b = side.bloons
    bloons.mark_damage(side, b.row_of(bid), 0.0)
    tick(h)  # pop tick P: the child is created (timer 0) and does not tick yet
    kid = [int(b.id[i]) for i in range(b.n) if b.alive[i]][0]
    return side, kid


def _st(name: str, **kw):
    kw.setdefault("remaining", f32(100.0))
    kw.setdefault("layers_left", -1)
    return status.StatusInstance(bit=STATUS_FLAGS[name], **kw)


def _ticks_to_regrow(h, side, start_types, limit=2000) -> int:
    for k in range(1, limit):
        tick(h)
        if alive_types(h) != start_types:
            return k
    raise AssertionError("no regrow")


def _ticks_from(start: float, inc: float = DT, threshold: float = 3.0) -> int:
    t, n = f32(start), 0
    while not t >= f32(threshold):
        t, n = f32(t + inc), n + 1
    return n


# [RE-BLOONS] expectations updated for the CONFIRMED regen timer (CRegenStatusEffect::Process): it also runs at the
# spawned type and while the bloon is marked popped, so the popped Yellow ticked once (DT) in the pop tick and its
# first child inherits that; the regrown bloon restarts at 0 (GetCopy) and keeps cycling at the top type.


def test_regrow_after_181_ticks(harness):
    h = harness()
    side, kid = _regrow_child(h)
    assert alive_types(h) == ["Green"]
    b = side.bloons
    r = b.row_of(kid)
    assert b.regrow[r] and b.regrow_timer[r] == f32(DT) and h.gd.bloon_order[b.spawned_type_idx[r]] == "Yellow"
    k = _ticks_to_regrow(h, side, ["Green"])
    assert k == _ticks_from(DT) == 180
    assert alive_types(h) == ["Yellow"]
    r = b.row_of(int(b.id[b.n - 1]))
    assert b.health[r] == 1.0 and b.regrow[r] and int(b.id[r]) > kid
    # never above the spawned type; the timer restarts at 0 and keeps running (a one-type history does nothing)
    assert b.regrow_timer[b.n - 1] == 0
    tick(h, 60)
    assert alive_types(h) == ["Yellow"]
    assert b.regrow_timer[b.n - 1] > 0
    assert h.ms.sides[0].stats["regrows"] == 1


def test_regrow_glued_takes_twice_as_long(harness, monkeypatch):
    h = harness()
    side, kid = _regrow_child(h)
    side.bloons.statuses[kid] = {STATUS_FLAGS["Glue"]: _st("Glue")}  # copied on the regrow (status.on_regrow)
    monkeypatch.setattr(status, "tick_statuses", lambda *a: status.NO_EFFECT)
    monkeypatch.setattr(status, "regrow_rate", lambda side, row: 0.5)
    k = _ticks_to_regrow(h, side, ["Green"])
    assert k == _ticks_from(DT, f32(f32(0.5) * DT))
    assert 357 <= k <= 361


def test_regrow_frozen_pauses(harness, monkeypatch):
    h = harness()
    side, kid = _regrow_child(h)
    side.bloons.statuses[kid] = {STATUS_FLAGS["Ice"]: _st("Ice")}
    monkeypatch.setattr(status, "tick_statuses", lambda *a: status.StatusTick(stop=True))
    monkeypatch.setattr(status, "regrow_rate", lambda side, row: 0.0)
    tick(h, 500)
    assert alive_types(h) == ["Green"]
    b = side.bloons
    assert b.regrow_timer[b.row_of(kid)] == f32(DT)  # inherited, then paused
    monkeypatch.setattr(status, "tick_statuses", lambda *a: status.NO_EFFECT)
    monkeypatch.setattr(status, "regrow_rate", lambda side, row: 1.0)
    assert _ticks_to_regrow(h, side, ["Green"]) == 180


def test_regrow_copies_statuses_like_a_pop(harness, monkeypatch):
    """[fix-regrow] CBloonManager::UpgradeBloon @0x10010bd22: ClearStatusEffects(true) on the old bloon (a finite
    layer count loses one; at 0 the effect is dropped), then GetCopy + AddStatusEffect for every survivor. Glue's
    copy restarts its DoT timer at 0 (CGlueStatusEffect::GetCopy @0x1001d894e); Napalm (@0x1001e9f82) and
    DamageOverTime (@0x100090058) keep theirs; Slow gets its full duration back (CModifySpeedStatusEffect::GetCopy
    @0x1001e1d05); BloonSpeedBoost too (@0x1001e1c90)."""
    h = harness()
    side, kid = _regrow_child(h)
    b = side.bloons
    b.statuses[kid] = {
        STATUS_FLAGS["Glue"]: _st("Glue", speed_scale=f32(0.5), damage_rate=f32(2.1), dot_timer=f32(1.5),
                                  duration=f32(120.0)),
        STATUS_FLAGS["Napalm"]: _st("Napalm", damage_rate=f32(1.0), dot_timer=f32(0.75)),
        STATUS_FLAGS["DamageOverTime"]: _st("DamageOverTime", damage_rate=f32(2.0), dot_timer=f32(0.4)),
        STATUS_FLAGS["Slow"]: _st("Slow", remaining=f32(5.0), duration=f32(9.0), layers_left=3, speed_scale=f32(0.5)),
        STATUS_FLAGS["BloonSpeedBoost"]: _st("BloonSpeedBoost", remaining=f32(4.0), duration=f32(12.0),
                                             speed_scale=f32(1.5)),
        STATUS_FLAGS["Stun"]: _st("Stun", layers_left=1),  # its last layer: dropped
    }
    monkeypatch.setattr(status, "tick_statuses", lambda *a: status.NO_EFFECT)  # the statuses stand still
    monkeypatch.setattr(status, "regrow_rate", lambda side, row: 1.0)
    _ticks_to_regrow(h, side, ["Green"])
    assert alive_types(h) == ["Yellow"]
    new = int(b.id[b.n - 1])
    assert kid not in b.statuses
    sts = b.statuses[new]
    assert sorted(sts) == sorted(STATUS_FLAGS[n] for n in ("Glue", "Napalm", "DamageOverTime", "Slow",
                                                           "BloonSpeedBoost"))
    g = sts[STATUS_FLAGS["Glue"]]
    assert (g.dot_timer, g.remaining, g.damage_rate, g.layers_left) == (0.0, f32(100.0), f32(2.1), -1)
    assert sts[STATUS_FLAGS["Napalm"]].dot_timer == f32(0.75)
    assert sts[STATUS_FLAGS["DamageOverTime"]].dot_timer == f32(0.4)
    s = sts[STATUS_FLAGS["Slow"]]
    assert (s.remaining, s.layers_left) == (f32(9.0), 2)
    assert sts[STATUS_FLAGS["BloonSpeedBoost"]].remaining == f32(12.0)


def test_regrow_status_copy_honours_immunity_not_the_filter(harness, monkeypatch):
    """AddStatusEffect tests the new bloon's StatusImmunity (+0x298); UpgradeBloon has no TargetingFilter test
    (PopBloon's is @0x10010b7bb)."""
    h = harness()
    side, kid = _regrow_child(h)
    b = side.bloons
    immune = sorted(h.gd.bloons["Yellow"].status_immunity)
    flt = {"Status": "Glue", "TargetingFilter": {"Type": ["Red"]}}
    b.statuses[kid] = {STATUS_FLAGS["Glue"]: _st("Glue", params=flt)}
    for n in immune:
        b.statuses[kid][STATUS_FLAGS[n]] = _st(n)
    monkeypatch.setattr(status, "tick_statuses", lambda *a: status.NO_EFFECT)
    monkeypatch.setattr(status, "regrow_rate", lambda side, row: 1.0)
    _ticks_to_regrow(h, side, ["Green"])
    assert sorted(b.statuses[int(b.id[b.n - 1])]) == [STATUS_FLAGS["Glue"]]


# ---------------------------------------------------------------------------------------------- status Remove on a pop
# [fix-popremove] CBloon::ClearStatusEffects(bool) @0x10017270c runs Remove (vtable +0x28) on the effects it drops:
# PopBloon's ClearStatusEffects(true) @0x10010b2a5 (children only) before the status copies, DeleteBloon's
# ClearStatusEffects(false) @0x10010af68 on every remaining effect after them. No 6.24 weapon uses a firing Remove mode,
# so these use a hand-made IceShards weapon status (CWeaponStatusEffect::Remove @0x1001f9108).


def _shards(modes: list[str], layers: int):
    return status._new_weapon_status(STATUS_FLAGS["IceShards"], {"FireMode": modes, "NumPersists": layers}, None, 0)


def _log_fires_and_adds(h, side, monkeypatch) -> list[tuple[str, str, int]]:
    log: list[tuple[str, str, int]] = []
    b = side.bloons
    real_add = status._add_instance

    def name(bid: int) -> str:
        return h.gd.bloon_order[int(b.type_idx[b.row_of(bid)])]

    def fire(side_, gd, ctx, row, st):
        bid = int(b.id[row])
        log.append(("fire", name(bid), bid))

    def add_instance(side_, bid, inst, **kw):
        ok = real_add(side_, bid, inst, **kw)
        if ok and inst.bit == STATUS_FLAGS["IceShards"]:
            log.append(("add", name(bid), bid))
        return ok

    monkeypatch.setattr(status, "_wse_fire", fire)
    monkeypatch.setattr(status, "_add_instance", add_instance)
    monkeypatch.setattr(status, "tick_statuses", lambda *a: status.NO_EFFECT)
    return log


def test_pop_runs_remove_of_a_dropped_status_before_the_copies(harness, monkeypatch):
    """A 1-layer weapon status with FireOnRemove fires once, from ClearStatusEffects(true), and is not copied; a
    surviving effect (ViralFrost, -1 layers, FireNormal: its Remove does nothing) is."""
    h = harness()
    side = field(h, 1)
    b = side.bloons
    log = _log_fires_and_adds(h, side, monkeypatch)
    bid = add(h, "Ceramic")
    b.statuses[bid] = {STATUS_FLAGS["IceShards"]: _shards(["FireOnRemove"], 1)}
    tick(h)
    bloons.mark_damage(side, b.row_of(bid), 0.0)
    tick(h)
    assert log == [("fire", "Ceramic", bid)]  # dropped: nothing left to copy
    # with a surviving effect: the one fire, the copy, nothing at the parent's delete
    bid = add(h, "Ceramic")
    vir = status._new_weapon_status(STATUS_FLAGS["ViralFrost"], {"Duration": 1.0, "ViralDepth": 0}, None, 0)
    b.statuses[bid] = {STATUS_FLAGS["IceShards"]: _shards(["FireOnRemove"], 1), STATUS_FLAGS["ViralFrost"]: vir}
    log.clear()
    tick(h)
    bloons.mark_damage(side, b.row_of(bid), 0.0)
    tick(h)
    assert log == [("fire", "Ceramic", bid)]
    kids = [int(b.id[i]) for i in range(b.n) if b.alive[i]][-2:]
    assert all(STATUS_FLAGS["ViralFrost"] in b.statuses[k] for k in kids)
    assert all(STATUS_FLAGS["IceShards"] not in b.statuses.get(k, {}) for k in kids)
    assert bid not in b.statuses


def test_pop_runs_remove_of_the_survivors_at_delete(harness, monkeypatch):
    """A 2-layer weapon status survives PopBloon (copied with 1 layer to both children), then DeleteBloon's
    ClearStatusEffects(false) takes the parent's last layer and runs Remove: FireOnLastPop (popped, +0x6c == 0) and
    FireOnRemove each fire once, after the copies."""
    h = harness()
    side = field(h, 1)
    b = side.bloons
    log = _log_fires_and_adds(h, side, monkeypatch)
    bid = add(h, "Ceramic")
    b.statuses[bid] = {STATUS_FLAGS["IceShards"]: _shards(["FireOnLastPop", "FireOnRemove"], 2)}
    tick(h)
    bloons.mark_damage(side, b.row_of(bid), 0.0)
    tick(h)
    kids = [int(b.id[i]) for i in range(b.n) if b.alive[i]]
    assert log == [("add", "Rainbow", kids[0]), ("add", "Rainbow", kids[1]), ("fire", "Ceramic", bid),
                   ("fire", "Ceramic", bid)]
    assert [b.statuses[k][STATUS_FLAGS["IceShards"]].layers_left for k in kids] == [1, 1]
    assert bid not in b.statuses


def test_pop_without_children_runs_remove_at_delete(harness, monkeypatch):
    """No children: PopBloon returns before ClearStatusEffects(true) (0x10010b297); DeleteBloon still runs Remove on
    every effect (FireOnPop: popped, not popped at Apply)."""
    h = harness()
    side = field(h, 1)
    b = side.bloons
    log = _log_fires_and_adds(h, side, monkeypatch)
    bid = add(h, "Red")
    b.statuses[bid] = {STATUS_FLAGS["IceShards"]: _shards(["FireOnPop"], -1)}
    tick(h)
    bloons.mark_damage(side, b.row_of(bid), 0.0)
    tick(h)
    assert log == [("fire", "Red", bid)]
    assert bid not in b.statuses


def test_top_level_delete_comes_after_the_recursive_pops(harness, monkeypatch):
    """CBloonManager::Process deletes the top-level bloon after PopBloon + RecursivePop (0x10010bc08); RecursivePop
    deletes each popped child right after its own PopBloon (0x10010b05b). The overkill pops both Rainbows: their
    1-layer copies fire from their own PopBloon, the Ceramic's last layer at its DeleteBloon, last."""
    h = harness()
    side = field(h, 1)
    b = side.bloons
    log = _log_fires_and_adds(h, side, monkeypatch)
    bid = add(h, "Ceramic")
    tick(h)
    mld = status.StatusInstance(bit=STATUS_FLAGS["MultiLayerDamage"], remaining=-1, layers_left=-1)
    b.statuses[bid] = {STATUS_FLAGS["IceShards"]: _shards(["FireOnRemove"], 2), STATUS_FLAGS["MultiLayerDamage"]: mld}
    b.last_damage_type[bid] = "Plasma"
    bloons.mark_damage(side, b.row_of(bid), -50.0)
    tick(h)
    fires = [(n, i) for k, n, i in log if k == "fire"]
    assert [n for n, _i in fires] == ["Rainbow", "Rainbow", "Ceramic"]
    assert fires[-1][1] == bid
    assert [n for k, n, _i in log[:2]] == ["Rainbow", "Rainbow"] and log[0][0] == log[1][0] == "add"


def test_regrow_runs_remove_of_the_survivors_on_the_old_bloon(harness, monkeypatch):
    """UpgradeBloon copies the survivors, then CBloonManager::Process deletes the old (not popped) bloon
    (0x10010bbdb -> 0x10010bc08): FireOnRemove fires once there, FireOnPop does not."""
    h = harness()
    side, kid = _regrow_child(h)
    b = side.bloons
    log = _log_fires_and_adds(h, side, monkeypatch)
    b.statuses[kid] = {STATUS_FLAGS["IceShards"]: _shards(["FireOnPop", "FireOnRemove"], -1)}
    monkeypatch.setattr(status, "regrow_rate", lambda side, row: 1.0)
    _ticks_to_regrow(h, side, ["Green"])
    new = int(b.id[b.n - 1])
    assert log == [("add", "Yellow", new), ("fire", "Green", kid)]
    assert kid not in b.statuses


def test_regrow_climbs_one_layer_at_a_time(harness):
    h = harness()
    side, _kid = _regrow_child(h, spawned="Ceramic")
    assert alive_types(h) == ["Rainbow", "Rainbow"]
    k = _ticks_to_regrow(h, side, ["Rainbow", "Rainbow"])
    assert k == 180  # first child inherited the parent's timer (DT); the second starts at 0
    tick(h)
    assert sorted(alive_types(h)) == ["Ceramic", "Ceramic"]
    b = side.bloons
    assert all(b.health[i] == 10 for i in range(b.n) if b.alive[i])


def test_regrow_due_in_the_pop_tick_shortens_the_childrens_history(harness):
    """[fix-regen] CRegenStatusEffect::Process @0x1001eaba2 -> UpgradeBloon @0x1001eac20 pops the history back in
    CBloon::Process; CBloonManager::Process then pops the marked bloon (@0x10010baad) instead of upgrading it, and
    PopBloon's GetCopy hands the shortened history to the child, whose Apply pushes its own type. Real lineage (mine
    Arena trace, slot 0): Yellow -> Green popped in its due tick -> Blue -> Red, which regrows Blue, then Yellow."""
    h = harness()
    side, green = _regrow_child(h)  # Yellow popped: Green, history (Yellow, Green)
    b = side.bloons
    ix = {n: h.gd.bloon_order.index(n) for n in ("Red", "Blue", "Green", "Yellow")}
    assert b.regrow_history[green] == (ix["Yellow"], ix["Green"])
    r = b.row_of(green)
    b.regrow_timer[r] = f32(2.995)  # due in the next tick
    bloons.mark_damage(side, r, 0.0)
    tick(h)
    assert alive_types(h) == ["Blue"]
    blue = int(b.id[b.n - 1])
    assert b.regrow_history[blue] == (ix["Yellow"], ix["Blue"])  # not (Yellow, Green, Blue)
    assert b.regrow_timer[b.row_of(blue)] == f32(f32(f32(2.995) + f32(DT)) - f32(3.0))  # the remainder
    bloons.mark_damage(side, b.row_of(blue), 0.0)
    tick(h)
    red = int(b.id[b.n - 1])
    assert alive_types(h) == ["Red"] and b.regrow_history[red] == (ix["Yellow"], ix["Blue"], ix["Red"])
    _ticks_to_regrow(h, side, ["Red"])
    assert alive_types(h) == ["Blue"]
    _ticks_to_regrow(h, side, ["Blue"])
    assert alive_types(h) == ["Yellow"]  # skips Green


def test_regrow_due_in_the_pop_tick_with_one_entry_keeps_it(harness):
    """A one-entry history is left alone (UpgradeBloon @0x1001eac37: size < 2 returns)."""
    h = harness()
    side = field(h, 1)
    b = side.bloons
    bid = add(h, "Yellow", regrow=True)
    r = b.row_of(bid)
    b.regrow_timer[r] = f32(2.995)
    bloons.mark_damage(side, r, 0.0)
    tick(h)
    kid = int(b.id[b.n - 1])
    ix = {n: h.gd.bloon_order.index(n) for n in ("Green", "Yellow")}
    assert alive_types(h) == ["Green"] and b.regrow_history[kid] == (ix["Yellow"], ix["Green"])


def test_regrow_target_choice(wgd):
    t = bloons.tables(wgd)
    ix = t.index
    assert bloons.regrow_target(t, ix["Black"], ix["Rainbow"], "lowest_flag") == ix["Zebra"]
    assert bloons.regrow_target(t, ix["Pink"], ix["Zebra"], "lowest_flag") == ix["Black"]
    assert bloons.regrow_target(t, ix["Pink"], ix["Zebra"], "highest_flag") == ix["White"]
    assert bloons.regrow_target(t, ix["Red"], ix["Yellow"], "lowest_flag") == ix["Blue"]
    assert bloons.regrow_target(t, ix["Yellow"], ix["Yellow"], "lowest_flag") is None


# ---------------------------------------------------------------------------------------------- overkill


def _patch_status_seams(monkeypatch):
    monkeypatch.setattr(status, "tick_statuses", lambda *a: status.NO_EFFECT)
    monkeypatch.setattr(status, "on_pop", lambda side, pid, kids: None)


def test_multilayer_damage_recursive_pop(harness, monkeypatch):
    from bloonsim.engine import damage

    _patch_status_seams(monkeypatch)
    calls = []

    def apply_damage(side, gd, ctx, row, amount, damage_type, **kw):
        calls.append((int(side.bloons.id[row]), amount, damage_type))
        bloons.mark_damage(side, row, float(side.bloons.health[row]) - amount)

    monkeypatch.setattr(damage, "apply_damage", apply_damage)
    h = harness()
    side = field(h, 1)
    bid = add(h, "Ceramic")
    b = side.bloons
    b.statuses[bid] = {STATUS_FLAGS["MultiLayerDamage"]: status.StatusInstance(bit=0x1000, remaining=-1,
                                                                              layers_left=-1)}
    b.last_damage_type[bid] = "Plasma"
    bloons.mark_damage(side, b.row_of(bid), -50.0)
    tick(h)
    assert [(a, t) for _i, a, t in calls] == [(50.0, "Plasma"), (50.0, "Plasma")]
    assert alive_types(h) == ["Zebra"] * 4  # both Rainbows died at once; their Zebras appended
    # flag 0x74: overflow above the children's RBE (94) -> no children at all
    bid2 = add(h, "Ceramic")
    b.statuses[bid2] = {0x1000: status.StatusInstance(bit=0x1000, remaining=-1, layers_left=-1,
                                                      params={"flag_0x74": True})}
    bloons.mark_damage(side, b.row_of(bid2), -95.0)
    n_before = len(alive_types(h))
    tick(h)
    assert len(alive_types(h)) == n_before - 1 and "Ceramic" not in alive_types(h)


def test_rbe_damage_pool(harness, monkeypatch):
    _patch_status_seams(monkeypatch)
    h = harness()
    side = field(h, 1)
    b = side.bloons
    bit = STATUS_FLAGS["RBEDamage"]
    big = add(h, "Ceramic")
    b.statuses[big] = {bit: object()}
    bloons.mark_damage(side, b.row_of(big), -94.0)  # >= children RBE (2 x 47): no children
    tick(h)
    assert alive_types(h) == []
    small = add(h, "Ceramic")
    b.statuses[small] = {bit: object()}
    # [RE-BLOONS] CONFIRMED pool (PopBloon @0x10010b69f): both Rainbows are created; Rainbow 1 takes 50 and pops
    # (pool 50 - TrueRBE 47 = 3), Rainbow 2 takes 3 and pops; both pop in the same tick (RecursivePop) into Zebras
    # (the old WS2 guess skipped the consumed Rainbow and left the second one marked)
    bloons.mark_damage(side, b.row_of(small), -50.0)
    tick(h)
    assert alive_types(h) == ["Zebra"] * 4
    assert not any(b.popped[i] for i in range(b.n) if b.alive[i])


# ---------------------------------------------------------------------------------------------- spawn modifiers


def test_bloon_boost_spawn_modifier_on_sent_only(harness):
    from bloonsim.engine.state import SpawnModifierInstance

    h = harness()
    side = field(h, 3)
    side.spawn_modifiers.append(SpawnModifierInstance(id=500, source="BloonPower_Boost", owner_player=1,
                                                      remaining=f32(2.0), affects=4, speed_multiplier=1.2))
    sent = add(h, "Red", sent=True)
    nat = add(h, "Red", sent=False)
    b = side.bloons
    st = b.statuses[sent][STATUS_FLAGS["BloonSpeedBoost"]]
    assert st.speed_scale == pytest.approx(1.2) and st.remaining == f32(2.0) and st.layers_left == -1
    assert nat not in b.statuses
    # upkeep: lives one tick past zero
    side.spawn_modifiers[0].remaining = f32(DT)
    b.statuses.clear()
    tick(h)
    assert len(side.spawn_modifiers) == 1 and side.spawn_modifiers[0].remaining <= 0
    tick(h)
    assert not side.spawn_modifiers
