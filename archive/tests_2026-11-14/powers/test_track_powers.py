"""Track powers (category Track): one scenario per power, values from the data files.  [pw-track]

Semantics: docs/simulator/powers/track.md and bloonsim/engine/tasks/powers_track.py. The scenarios run a Sandbox
match on the Default ruleset (no natural rounds, every power allowed) with bloons put at chosen path distances."""

from __future__ import annotations

import math

import numpy as np
import pytest

import bloonsim.engine.tasks as tasks
from bloonsim.constants import DT, FIELD_ORIGIN, STATUS_FLAGS
from bloonsim.f32 import f32
from bloonsim.match import powers as mp
from bloonsim.match.actions import RejectReason
from bloonsim.rng import minstd_next
from bloonsim.unknowns import UnknownsConfig

from .helpers import activate, alive, freeze_bloons, live, make_ready, put, route, row, sandbox_match, statuses

pytestmark = pytest.mark.needs_game_data

TRACK = ("TrackPower_RedHotSpikes", "TrackPower_BetterBundles", "TrackPower_EvenBetterBundles",
         "TrackPower_BestBundles", "TrackPower_SpikeStorm", "TrackPower_MonkeyGlue", "TrackPower_LotsOfGlue",
         "TrackPower_MonkeyAcid", "TrackPower_GlueStorm", "TrackPower_ExplodingMegaPineapples",
         "TrackPower_LightningBolts", "TrackPower_Juggerlanche", "TrackPower_Shield")
GLUE = STATUS_FLAGS["Glue"]


@pytest.fixture(scope="module")
def sgd(game_data_root):
    from bloonsim.data.gamedata import load_game_data

    return load_game_data(game_data_root, mode="Sandbox", ruleset="Default")


def weapon(gd, power):  # noqa: ANN001
    return mp.power_weapon(gd, gd.powers[power])


def projectiles(m, player=0):  # noqa: ANN001
    return live(m, player, "projectile")


def mid(m, frac=0.5, player=0):  # noqa: ANN001
    rt = route(m, player)
    return float(rt.length) * frac


def point(m, d, player=0):  # noqa: ANN001
    return route(m, player).position_at(d)


# ---------------------------------------------------------------------------------------------------------------
# registry, trackers, placement
# ---------------------------------------------------------------------------------------------------------------


def test_track_task_types_registered():
    from bloonsim.engine.tasks import powers_track

    for t in ("FireOverTime", "ScreenWipe", "CreateAtPathPoint"):
        assert tasks.HANDLERS[t].__module__ == powers_track.__name__
    for k in ("fireovertime", "screenwipe"):
        assert tasks.LIVE_PROCESSORS[k].__module__ == powers_track.__name__


def test_every_track_task_type_has_a_handler(sgd):
    def walk(ts):  # noqa: ANN001
        for t in ts:
            yield t.type
            yield from walk(t.children)

    for p in TRACK:
        for t in walk(weapon(sgd, p).tasks):
            assert t in tasks.HANDLERS or t in tasks.COSMETIC_TYPES, (p, t)


@pytest.mark.parametrize("power", TRACK)
def test_trackers_from_data(sgd, power):
    pd = sgd.powers[power]
    (t,) = mp.init_trackers(sgd, (power,))
    assert t.max_uses == pd.count and t.uses == 0
    cd = f32(max(float(pd.max_cooldown), float(pd.min_cooldown)))
    assert t.elapsed == (f32(cd * 0.5) if pd.has_initial_cooldown else cd)
    m = sandbox_match(sgd, power)
    assert mp.cooldown_of(m.state, sgd, 0, power) == cd


def test_shield_has_no_initial_cooldown_and_one_use(sgd):
    pd = sgd.powers["TrackPower_Shield"]
    assert pd.has_initial_cooldown is False and pd.count == 1
    m = sandbox_match(sgd, "TrackPower_Shield")
    assert activate(m, 0, "TrackPower_Shield").accepted  # usable at match start
    m.state.players[0].global_power_lock = 0.0
    r = activate(m, 0, "TrackPower_Shield")
    assert not r.accepted and r.reason is RejectReason.POWER_NO_USES


def test_initial_cooldown_blocks_instant_powers(sgd):
    m = sandbox_match(sgd, "TrackPower_Juggerlanche")
    r = activate(m, 0, "TrackPower_Juggerlanche")
    assert not r.accepted and r.reason is RejectReason.POWER_NOT_READY


@pytest.mark.parametrize("power", ["TrackPower_BetterBundles", "TrackPower_MonkeyGlue", "TrackPower_LotsOfGlue",
                                   "TrackPower_MonkeyAcid"])
def test_path_only_placement(sgd, power):
    assert sgd.towers[power].can_be_placed_on_path and not sgd.towers[power].can_be_placed_on_land
    m = sandbox_match(sgd, power)
    r = activate(m, 0, power, 120.0, 160.0)  # park grass
    assert not r.accepted and r.reason is RejectReason.POWER_INVALID_TARGET
    x, y = point(m, mid(m))
    assert activate(m, 0, power, x, y).accepted


@pytest.mark.parametrize("power", ["TrackPower_ExplodingMegaPineapples", "TrackPower_LightningBolts"])
def test_anywhere_placement(sgd, power):
    assert sgd.towers[power].can_be_placed_anywhere
    m = sandbox_match(sgd, power)
    make_ready(m, 0, power)
    assert activate(m, 0, power, 120.0, 160.0).accepted


def test_instant_use_tower_positions(sgd, monkeypatch):
    """FirePower (512 - 512 * slot, 192) screen point; Spike Storm's PlacementPosition = the centre of either field."""
    from bloonsim.engine.tasks.powers_track import instant_use_position

    seen = []
    orig = tasks.HANDLERS["AreaOfEffect"]
    monkeypatch.setitem(tasks.HANDLERS, "AreaOfEffect",
                        lambda task, tctx: (seen.append((tctx.side.index, tctx.origin, tctx.tower)), orig(task, tctx)))
    m = sandbox_match(sgd, "TrackPower_GlueStorm")
    for p in (0, 1):
        make_ready(m, p, "TrackPower_GlueStorm")
        assert activate(m, p, "TrackPower_GlueStorm").accepted
    want = {p: (f32(512.0 * (1 - p) - FIELD_ORIGIN[m.state.sides[p].map_side][0]), 192.0) for p in (0, 1)}
    assert [(s, o) for s, o, _ in seen] == [(0, want[0]), (1, want[1])]
    assert all(t is not None and t.kind == "power" and t.rng_state == minstd_next(1) for _, _, t in seen)
    pd = sgd.powers["TrackPower_SpikeStorm"]
    assert pd.placement_position == (120.0, 160.0)
    for p in (0, 1):
        assert instant_use_position(m.state, sgd, p, pd) == (120.0, 160.0)


# ---------------------------------------------------------------------------------------------------------------
# spikes
# ---------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("power", ["TrackPower_BetterBundles", "TrackPower_EvenBetterBundles", "TrackPower_BestBundles"])
def test_bundles_pile(sgd, power, monkeypatch):
    task = weapon(sgd, power).tasks[0]
    freeze_bloons(monkeypatch)
    m = sandbox_match(sgd, power, core="py")
    x, y = point(m, mid(m))
    assert activate(m, 0, power, x, y).accepted
    (p,) = projectiles(m)
    assert p.pierce_left == task.params["NumPersists"] and p.private["collision"] == 2  # Continual
    assert p.private["lifetime"] is None and not p.private["remove_on_round_end"]
    assert p.can_hit_camo  # CWeapon::Fire: the tower's CanTargetCamo
    assert p.task_ref[0] == ("weapon", power, f"{power}.weapon")
    # a (frozen) ceramic sitting on the pile spends one pierce per tick (no hit memory) until it pops
    bid = put(m, 0, "Ceramic", mid(m) - 3)
    m.step()
    spent = []
    while alive(m, 0, bid):
        before = p.pierce_left
        m.step()
        spent.append(before - p.pierce_left)
    assert len(spent) >= 5 and set(spent[:-1]) == {1}


def test_red_hot_spikes_hits_camo(sgd, monkeypatch):
    """RHS gets the full power context like the bundles (CWeapon::Fire: the tower's CanTargetCamo; audit E1): a camo
    bloon on the pile is popped and costs pierce."""
    power = "TrackPower_RedHotSpikes"
    freeze_bloons(monkeypatch)
    m = sandbox_match(sgd, power, core="py")
    x, y = point(m, mid(m))
    assert activate(m, 0, power, x, y).accepted
    (p,) = projectiles(m)
    assert p.pierce_left == 20 and p.can_hit_camo and p.task_ref[0] == ("weapon", power, f"{power}.weapon")
    bid = put(m, 0, "Red", mid(m) - 3, camo=True)
    m.step(2)
    assert not alive(m, 0, bid) and p.pierce_left == 19


def _poly_dist(rt, x, y):  # noqa: ANN001, ANN202
    ax, ay = rt.xs[:-1].astype(np.float64), rt.ys[:-1].astype(np.float64)
    dx, dy = rt.xs[1:] - ax, rt.ys[1:] - ay
    ll = dx * dx + dy * dy
    t = np.clip(np.where(ll > 0, ((x - ax) * dx + (y - ay) * dy) / np.where(ll > 0, ll, 1.0), 0.0), 0.0, 1.0)
    return float(np.min(np.hypot(ax + t * dx - x, ay + t * dy - y)))


def test_spike_storm(sgd):
    power = "TrackPower_SpikeStorm"
    mf = weapon(sgd, power).tasks[1]
    proj = mf.children[0].children[0]
    m = sandbox_match(sgd, power)
    make_ready(m, 0, power)
    assert activate(m, 0, power).accepted
    piles = projectiles(m)
    assert len(piles) == mf.params["FireCount"]
    assert all(p.pierce_left == proj.params["NumPersists"] and p.private["lifetime"] == f32(proj.params[
        "LimitedDuration"]) and p.private["only_past_cutoff"] for p in piles)
    assert all((p.x, p.y) == (120.0, 160.0) for p in piles)  # launched from the field centre
    m.step(240)  # MotionCurve at 125 px/s after up to 0.5 s random delay: every pile has landed
    rts = list(route(m, 0, n) for n in (0, 1))
    for p in piles:
        assert p.landed
        # FindNearestPath picks a point on the track; the curve's 300-sample end lands within float32 noise of it
        assert min(_poly_dist(rt, p.x, p.y) for rt in rts) < 0.1
    # 7.5 s lifetime (strict >): all gone by 452 ticks after the activation
    m.step(452 - 241)
    assert not projectiles(m)


def test_spike_storm_pile_bounces_off_lead(sgd, monkeypatch):
    """CProjectile::OnCollision runs TaskCanDamageBloon for every Damage sub-task (ES §5.4): the pile's MOABMauler
    damage is in Lead's immunity, so the first Lead it touches sets its pierce to 0."""
    power = "TrackPower_SpikeStorm"
    assert "MOABMauler" in sgd.bloons["Lead"].damage_immunity
    freeze_bloons(monkeypatch)
    m = sandbox_match(sgd, power, core="py")
    make_ready(m, 0, power)
    assert activate(m, 0, power).accepted
    m.step(240)
    piles = projectiles(m)
    assert all(p.landed and p.pierce_left == 3 for p in piles)
    rt = route(m)
    # a Lead on the track next to a pile (frozen bloons keep their path position)
    d = min((float(dd) for dd in np.arange(0.0, float(rt.length), 2.0)),
            key=lambda dd: min((rt.position_at(dd)[0] - p.x) ** 2 + (rt.position_at(dd)[1] - p.y) ** 2
                               for p in piles[:20]))
    lead = put(m, 0, "Lead", d)
    m.step()
    changed = [p for p in piles if p.pierce_left != 3]
    assert changed and all(p.pierce_left == 0 and not p.alive for p in changed)
    assert not alive(m, 0, lead)


def test_spike_storm_is_deterministic(sgd):
    def run():  # noqa: ANN202
        m = sandbox_match(sgd, "TrackPower_SpikeStorm")
        make_ready(m, 1, "TrackPower_SpikeStorm")
        assert activate(m, 1, "TrackPower_SpikeStorm").accepted
        m.step(60)
        return [(p.x, p.y) for p in projectiles(m, 1)]

    a = run()
    assert a == run() and len(set(a)) > 100


# ---------------------------------------------------------------------------------------------------------------
# glue
# ---------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("power", ["TrackPower_MonkeyGlue", "TrackPower_LotsOfGlue", "TrackPower_MonkeyAcid"])
def test_glue_blob(sgd, power):
    task = weapon(sgd, power).tasks[1]
    glue = task.children[0].params
    m = sandbox_match(sgd, power)
    d0 = mid(m)
    ids = [put(m, 0, "Red", d0 + 2 * k) for k in range(6)]
    x, y = point(m, d0 + 5)
    assert activate(m, 0, power, x, y).accepted
    (p,) = projectiles(m)
    m.step(5)
    glued = [b for b in ids if GLUE in statuses(m, 0, b)]
    assert len(glued) == 6
    # one pierce per bloon: glued bloons are ignored afterwards (IgnoreStatusEffect Glue)
    assert p.pierce_left == task.params["NumPersists"] - 6
    st = statuses(m, 0, glued[0])[GLUE]
    assert st.damage_rate == f32(glue["DamageRate"]) and st.duration == f32(glue["Duration"])
    assert st.speed_scale == f32(glue["SpeedScale"])
    assert p.private["lifetime"] is None  # HasLimitedDuration false: the 70 s limit is off


@pytest.mark.parametrize("power", ["TrackPower_MonkeyAcid", "TrackPower_MonkeyGlue", "TrackPower_BestBundles"])
def test_root_projectile_has_no_target(sgd, power, monkeypatch):
    """[fix-manual] The power weapon's GetFirstBloon finds a bloon next to the drop point, but the root projectile is
    fired with none (park trace: every Monkey Acid blob has CProjectile+0x2e8 = 0 at creation with bloons in range;
    powers_track.root_task_context)."""
    from bloonsim.engine.tasks import powers_track as PT

    seen = []
    orig = PT.root_task_context

    def spy(task, tctx):  # noqa: ANN001, ANN202
        out = orig(task, tctx)
        seen.append((task.type, tctx.target_bloon, out.target_bloon))
        return out

    monkeypatch.setattr(PT, "root_task_context", spy)
    freeze_bloons(monkeypatch)
    m = sandbox_match(sgd, power, core="py")
    d0 = mid(m)
    bid = put(m, 0, "Red", d0 + 2)
    m.step()
    x, y = point(m, d0)
    assert activate(m, 0, power, x, y).accepted
    (p,) = projectiles(m)
    assert p.target_bloon is None
    assert ("Projectile", bid, None) in seen  # the weapon target existed and was dropped for the projectile
    m.step(3)  # the blob / pile still collides as before
    task = next(t for t in weapon(sgd, power).tasks if t.type == "Projectile")
    assert p.target_bloon is None and p.pierce_left < task.params["NumPersists"]


def test_acid_on_moab_spends_pierce_every_tick(sgd, monkeypatch):
    """MOAB-class bloons are immune to Glue, so the blob never ignores them: Continual collision costs a pierce every
    tick the MOAB overlaps it."""
    assert "Glue" in sgd.bloons["MOAB"].status_immunity
    power = "TrackPower_MonkeyAcid"
    freeze_bloons(monkeypatch)
    m = sandbox_match(sgd, power, core="py")
    d0 = mid(m)
    bid = put(m, 0, "MOAB", d0)
    x, y = point(m, d0 + 4)
    assert activate(m, 0, power, x, y).accepted
    (p,) = projectiles(m)
    n0 = p.pierce_left
    m.step(10)
    assert GLUE not in statuses(m, 0, bid)
    assert n0 - p.pierce_left == 10


@pytest.mark.parametrize("delay_ticks, glued", [(150, True), (186, False)])
def test_glue_storm(sgd, delay_ticks, glued):
    power = "TrackPower_GlueStorm"
    aoe = weapon(sgd, power).tasks[1]
    st_params = aoe.children[0].params
    m = sandbox_match(sgd, power)
    d0 = mid(m)
    red = put(m, 0, "Red", d0)
    camo = put(m, 0, "Red", d0 + 50, camo=True)
    moab = put(m, 0, "MOAB", d0 - 60)
    make_ready(m, 0, power)
    assert activate(m, 0, power).accepted
    (st,) = live(m, 0, "aoe")
    assert st.underground_ok and st.can_hit_camo and st.duration == f32(aoe.params["Duration"])
    assert GLUE in statuses(m, 0, red) and GLUE in statuses(m, 0, camo) and GLUE not in statuses(m, 0, moab)
    s = statuses(m, 0, red)[GLUE]
    assert s.duration == f32(st_params["Duration"]) and s.damage_rate == f32(st_params["DamageRate"])
    m.step(delay_ticks)
    late = put(m, 0, "Ceramic", 30.0)
    m.step(2)
    assert (GLUE in statuses(m, 0, late)) is glued


def test_glue_storm_refires_with_can_target_underground(sgd, monkeypatch):
    import bloonsim.engine.targeting as T

    m = sandbox_match(sgd, "TrackPower_GlueStorm")
    make_ready(m, 0, "TrackPower_GlueStorm")
    assert activate(m, 0, "TrackPower_GlueStorm").accepted
    seen = []
    orig = T.rows_in_range
    monkeypatch.setattr(T, "rows_in_range", lambda *a, **k: (seen.append(k.get("underground_ok")), orig(*a, **k))[1])
    m.step(3)
    assert seen and all(seen)


# ---------------------------------------------------------------------------------------------------------------
# pineapple, lightning
# ---------------------------------------------------------------------------------------------------------------


def _pineapple(sgd, monkeypatch):  # noqa: ANN001, ANN202
    power = "TrackPower_ExplodingMegaPineapples"
    timer = weapon(sgd, power).tasks[0]
    freeze_bloons(monkeypatch)
    m = sandbox_match(sgd, power, core="py")
    ticks, rem = 0, f32(timer.params["TimeDelay"])
    while not 0.0 >= rem:  # CTimerFireTask countdown (FireAt runs Process(0) at once)
        rem, ticks = f32(rem - DT), ticks + 1
    return power, timer, timer.children[0], m, ticks


def test_exploding_mega_pineapple_max_targets_and_fuse(sgd, monkeypatch):
    power, timer, aoe, m, ticks = _pineapple(sgd, monkeypatch)
    dmg = aoe.children[0].params["Amount"]
    d0 = mid(m)
    x, y = point(m, d0)
    near = [put(m, 0, "Ceramic", d0 + 0.01 * k) for k in range(aoe.params["MaxTargets"] + 5)]
    far = put(m, 0, "Ceramic", d0 + float(aoe.params["Range"]) + 40)  # Range in world units (file 100 x 0.625)
    assert activate(m, 0, power, x, y).accepted
    b = m.state.sides[0].bloons
    m.step(ticks - 2)
    assert all(float(b.health[row(m, 0, i)]) == 10.0 for i in near)
    m.step(2)
    hit = [i for i in near if float(b.health[row(m, 0, i)]) == 10.0 - dmg]
    assert len(hit) == aoe.params["MaxTargets"]
    assert float(b.health[row(m, 0, far)]) == 10.0
    assert not live(m, 0, "timerfire")


def test_exploding_mega_pineapple_black_is_immune(sgd, monkeypatch):
    power, timer, aoe, m, ticks = _pineapple(sgd, monkeypatch)
    assert aoe.children[0].params["DamageType"] in sgd.bloons["Black"].damage_immunity
    d0 = mid(m)
    x, y = point(m, d0)
    black = put(m, 0, "Black", d0)
    cer = put(m, 0, "Ceramic", d0 + 1)
    assert activate(m, 0, power, x, y).accepted
    m.step(ticks + 1)
    b = m.state.sides[0].bloons
    assert alive(m, 0, black) and float(b.health[row(m, 0, black)]) == 1.0
    assert float(b.health[row(m, 0, cer)]) == 10.0 - aoe.children[0].params["Amount"]


def test_lightning_bolts(sgd, monkeypatch):
    power = "TrackPower_LightningBolts"
    fot = weapon(sgd, power).tasks[0]
    shots = []
    orig = tasks.HANDLERS["ChainTasks"]

    def chain(task, tctx):  # noqa: ANN001
        shots.append(tctx.target_bloon)
        orig(task, tctx)

    monkeypatch.setitem(tasks.HANDLERS, "ChainTasks", chain)
    freeze_bloons(monkeypatch)
    m = sandbox_match(sgd, power, core="py")
    L = float(route(m).length)
    first = put(m, 0, "MOAB", L * 0.9)  # first on the path
    near = put(m, 0, "MOAB", L * 0.3)  # closest to the tower
    x, y = point(m, L * 0.3 + 10)
    make_ready(m, 0, power)
    b = m.state.sides[0].bloons
    hp = float(b.health[row(m, 0, first)])
    hp_near = float(b.health[row(m, 0, near)])
    assert activate(m, 0, power, x, y).accepted
    # [s-bolt] the first bolt gets no bloon (session S trace 9321: 13 camo Reds in range, chain target 0, nothing
    # hurt; the park Monkey Acid blobs record target 0 too): neither MOAB is hurt at activation
    assert float(b.health[row(m, 0, first)]) == hp and float(b.health[row(m, 0, near)]) == hp_near
    m.step(500)
    # expected bolts: FireAt + every Tick while elapsed < Duration (CFireOverTimeTask::Process, float32)
    timer = elapsed = f32(0.0)
    n, dur, tick = 1, f32(fot.params["Duration"]), f32(fot.params["Tick"])
    while True:
        while timer >= tick:
            n, timer = n + 1, f32(timer - tick)
        if elapsed >= dur:
            break
        timer, elapsed = f32(timer + DT), f32(elapsed + DT)
    assert len(shots) == n == 15
    assert shots[0] is None  # [s-bolt] FirePowerTasks' GetFirstBloon pick is not passed to the first bolt
    assert set(shots[1:]) == {near}  # then GetClosestBloon from the tower
    assert not live(m, 0, "fireovertime")


# ---------------------------------------------------------------------------------------------------------------
# juggerlanche
# ---------------------------------------------------------------------------------------------------------------


def _expected_wipe(task, slot, oob):  # noqa: ANN001, ANN202
    """Independent replay of CScreenWipeTask::FireAt (offsets, multipliers, TowerRNG shuffle with the a[n] slot)."""
    p = task.params
    n = p["Count"]
    lo, hi = (f32(v) for v in p["SpeedMultiplierRange"])
    s = minstd_next(1)  # InstantUse power tower, seed 0
    step = f32(f32(240.0) / f32(float(n + 1)))
    offs, mults = [], []
    for i in range(1, n + 1):
        v = f32(f32(float(i)) * step)
        offs.append(-v if slot == 0 else v)
        s = minstd_next(s)
        mults.append(f32(f32(f32(hi - lo) * f32(f32(float(s)) * f32(4.656612873077393e-10))) + lo))
    arr, d = offs + [oob], n
    for k in range(n - 1):
        s = minstd_next(s)
        j = s % d
        arr[k], arr[k + 1 + j] = arr[k + 1 + j], arr[k]
        d -= 1
    return arr[:n], mults


@pytest.mark.parametrize("slot", [0, 1])
def test_juggerlanche(sgd, slot):
    power = "TrackPower_Juggerlanche"
    wipe = weapon(sgd, power).tasks[0]
    jug = wipe.children[0]
    m = sandbox_match(sgd, power)
    make_ready(m, slot, power)
    assert activate(m, slot, power).accepted
    spawned = []
    for _ in range(wipe.params["Count"] + 2):
        for p in projectiles(m, slot):
            if p.id not in {q.id for q in spawned}:
                spawned.append(p)
        m.step()
    offs, mults = _expected_wipe(wipe, slot, 0.0)
    start = 240.0 if slot == 0 else 0.0
    assert [p.x for p in spawned[: len(offs)]] == [f32(start + v) for v in offs]
    assert len(spawned) == wipe.params["Count"]
    base = f32(jug.params["Movement"]["Speed"])
    assert [p.speed for p in spawned] == [f32(f32(base * mu) + 0.0) for mu in mults]
    assert all(p.pierce_left == jug.params["NumPersists"] and p.private["collision"] == 1 for p in spawned)
    assert all(p.private["mv"]["fdir"][:2] == (0.0, 1.0) for p in spawned)


def test_juggerlanche_oob_knob(sgd):
    m = sandbox_match(sgd, "TrackPower_Juggerlanche", unknowns=UnknownsConfig(screen_wipe_oob_slot_value=-1000.0))
    make_ready(m, 0, "TrackPower_Juggerlanche")
    assert activate(m, 0, "TrackPower_Juggerlanche").accepted
    (st,) = live(m, 0, "screenwipe")
    offs, _ = _expected_wipe(weapon(sgd, "TrackPower_Juggerlanche").tasks[0], 0, -1000.0)
    assert st.offsets == offs[1:]  # the first was fired in the activation tick


def test_juggerlanche_damage(sgd, monkeypatch):
    """Plasma 1 + Juggernaut 4 per hit: a Ceramic (not immune to Juggernaut) loses 5, a Red only the Plasma 1."""
    import bloonsim.engine.damage as dmg

    jug = weapon(sgd, "TrackPower_Juggerlanche").tasks[0].children[0]
    amounts = {c.params["DamageType"]: c.params["Amount"] for c in jug.children}
    assert "Juggernaut" not in sgd.bloons["Ceramic"].damage_immunity
    assert "Juggernaut" in sgd.bloons["Red"].damage_immunity
    freeze_bloons(monkeypatch)
    m = sandbox_match(sgd, "TrackPower_Juggerlanche", core="py")
    cer = put(m, 0, "Ceramic", 400.0)
    red = put(m, 0, "Red", 700.0)
    b = m.state.sides[0].bloons
    log = []
    orig = dmg.apply_damage

    def spy(side_, gd, ctx, r, amount, dtype, **kw):  # noqa: ANN001
        log.append((int(side_.bloons.id[r]), float(side_.bloons.health[r])))
        return orig(side_, gd, ctx, r, amount, dtype, **kw)

    monkeypatch.setattr(dmg, "apply_damage", spy)
    make_ready(m, 0, "TrackPower_Juggerlanche")
    assert activate(m, 0, "TrackPower_Juggerlanche").accepted
    m.step(80)
    assert any(i == cer for i, _ in log) and not alive(m, 0, red)
    first_hit = [k for k, (i, _) in enumerate(log) if i == cer][0]
    assert log[first_hit][1] == 10.0
    after = [h for i, h in log[first_hit + 1:] if i == cer]
    assert after and after[0] == 10.0 - amounts["Plasma"]  # Juggernaut task next on the same hit
    assert not alive(m, 0, cer) or float(b.health[row(m, 0, cer)]) <= 10.0 - sum(amounts.values())


# ---------------------------------------------------------------------------------------------------------------
# shield
# ---------------------------------------------------------------------------------------------------------------


def test_shield_points_park_and_farmyard(sgd):
    from bloonsim.engine.tasks.powers_track import SHIELD_DISTANCE_DEFAULT, shield_points

    from .helpers import ctx_of

    m = sandbox_match(sgd, "TrackPower_Shield")
    side = m.state.sides[0]
    pts = shield_points(side, sgd, ctx_of(m))
    want = [route(m, 0, n).position_at(float(f32(f32(route(m, 0, n).length) - SHIELD_DISTANCE_DEFAULT)))
            for n in sgd.map("park").sides["left"].spawn_nodes]
    assert pts == [(float(x), float(y)) for x, y in want] and len(pts) == 2
    fm = sandbox_match(sgd, "TrackPower_Shield", map_name="farmyard")
    raw = sgd.map("farmyard").sides["left"].raw_map
    fs = fm.state.sides[0]
    msd = sgd.map("farmyard").sides["left"]
    assert msd.bloon_send_path == 1 and raw["PathPointDistanceFromEnd"] != raw["SentPathPointDistanceFromEnd"]
    got = shield_points(fs, sgd, ctx_of(fm))
    r0, r1 = route(fm, 0, 0), route(fm, 0, 1)
    exp = [r0.position_at(float(f32(f32(r0.length) - f32(raw["PathPointDistanceFromEnd"])))),
           r1.position_at(float(f32(f32(r1.length) - f32(raw["SentPathPointDistanceFromEnd"]))))]
    assert got == [(float(x), float(y)) for x, y in exp]


def test_shield_absorbs_max_rbe(sgd):
    power = "TrackPower_Shield"
    rbe = weapon(sgd, power).tasks[0].children[2]
    max_rbe = rbe.params["MaxRBE"]
    m = sandbox_match(sgd, power)
    rt = route(m)
    L = float(rt.length)
    n = max_rbe + 40
    for k in range(n):  # past MinRequiredPathTraversal, before the shield (80 before the end)
        put(m, 0, "Red", L * 0.82 + 0.4 * k)
    assert L * 0.82 + 0.4 * n < L - 80
    lives0 = m.state.players[0].lives
    assert activate(m, 0, power).accepted
    shields = projectiles(m)
    assert len(shields) == 2 and all(p.private["rbe_max"] == max_rbe for p in shields)
    m.step(900)
    assert lives0 - m.state.players[0].lives == n - max_rbe
    assert len(projectiles(m)) == 1  # the natural-path shield broke, the send-path one is untouched


# ---------------------------------------------------------------------------------------------------------------
# engine plumbing
# ---------------------------------------------------------------------------------------------------------------


def test_new_live_tasks_route_to_python(sgd, monkeypatch):
    import bloonsim.fast.bridge as bridge

    monkeypatch.setattr(bridge, "NATIVE_TOWERS", True)
    for power, kind in (("TrackPower_LightningBolts", "fireovertime"), ("TrackPower_Juggerlanche", "screenwipe"),
                        ("TrackPower_MonkeyAcid", "projectile")):
        m = sandbox_match(sgd, power)
        make_ready(m, 0, power)
        x, y = point(m, mid(m))
        assert activate(m, 0, power, x, y).accepted
        assert live(m, 0, kind)
        assert bridge.check_supported(m.state, sgd) is not None


def test_snapshot_roundtrip_with_track_tasks(sgd):
    from bloonsim.match.snapshot import from_bytes, state_digest, to_bytes

    m = sandbox_match(sgd, "TrackPower_LightningBolts", "TrackPower_Juggerlanche")
    put(m, 0, "Ceramic", mid(m))
    for p in ("TrackPower_LightningBolts", "TrackPower_Juggerlanche"):
        make_ready(m, 0, p)
    x, y = point(m, mid(m))
    assert activate(m, 0, "TrackPower_LightningBolts", x, y).accepted
    m.state.players[0].global_power_lock = 0.0
    assert activate(m, 0, "TrackPower_Juggerlanche").accepted
    s = m.state
    assert live(m, 0, "fireovertime") and live(m, 0, "screenwipe")
    assert state_digest(from_bytes(to_bytes(s))) == state_digest(s)


def test_monkey_acid_matches_real_trace(sgd):
    """Battles TV trace (park, slot 0; Monkey Acid used at ticks 1965, 4423, 16968): the blob appears with NumPersists
    35 and Continual collision at the drop point; in its first collision tick it glues exactly the not-yet-glued
    bloons within (glue_splat_green radius + bloon Radius), one pierce each (10, 1 and 3 bloons)."""
    from bloonsim.data.sprite_sizes import default_projectile_radius
    from bloonsim.trace.reader import Trace
    from bloonsim.trace.view import bloon_name, status_names
    from tests.conftest import require_trace, trace_path

    path = require_trace(trace_path("battles_tv/btdb_20261017_170603_park_Arena_m1.btrace"))
    task = weapon(sgd, "TrackPower_MonkeyAcid").tasks[1]
    rp = default_projectile_radius(task.params["GraphicName"])
    uses = {1965: 10, 4423: 1, 16968: 3}
    frames = {}
    for fr in Trace.open(path).frames(0):
        if fr.tick in uses or fr.tick - 1 in uses:
            frames[fr.tick] = fr
        if fr.tick > max(uses) + 1:
            break
    for t, n in uses.items():
        a, b = frames[t], frames[t + 1]
        (blob,) = [k for k in a.tasks if k["is_projectile"] and k["pierce"] == task.params["NumPersists"]]
        after = [k for k in b.tasks if k["id"] == blob["id"]][0]
        before = {x["id"] for x in a.bloons if "Glue" in status_names(x["status_mask"])}
        glued, inside = set(), set()
        for x in b.bloons:
            if x["removed"] or x["id"] in before:
                continue
            r = rp + sgd.bloons[bloon_name(x["type"])].radius
            if "Glue" in status_names(x["status_mask"]):
                glued.add(x["id"])
            if (x["x"] - blob["x"]) ** 2 + (x["y"] - blob["y"]) ** 2 <= r * r:
                inside.add(x["id"])
        assert glued == inside and len(glued) == task.params["NumPersists"] - after["pierce"] == n
        assert (after["x"], after["y"]) == (blob["x"], blob["y"]) and after["collision"] == 2


@pytest.mark.parametrize("ttype", ["FireOverTime", "ScreenWipe", "CreateAtPathPoint"])
def test_bare_context_does_not_crash(sgd, ttype):
    """A task fired without a power tower or task reference (e.g. a future data file) runs and ends cleanly."""
    from bloonsim.data.towers import TaskSpec
    from bloonsim.engine.tasks import TaskContext, run_task

    from .helpers import ctx_of

    m = sandbox_match(sgd, "TrackPower_Shield")
    run_task(TaskSpec(type=ttype, params={}), TaskContext(side=m.state.sides[0], gd=sgd, ctx=ctx_of(m),
                                                          owner_player=0))
    m.step(3)
    assert not live(m, 0, "fireovertime") or ttype == "FireOverTime"
    assert not live(m, 0, "screenwipe")
    assert math.isclose(float(DT), 1 / 60, rel_tol=1e-6)
