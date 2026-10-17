"""Differential tests: the C++ core (``core="cpp"``) against the Python reference (``core="py"``).  [perf]

Whole matches and scenarios must produce identical state digests at every checkpoint, and the ported kernels must
return identical arrays / targets on the same state. See docs/simulator/PERFORMANCE.md.
"""

from __future__ import annotations

import math
import random

import numpy as np
import pytest

from bloonsim import core
from bloonsim.match.match import Match

from .helpers import scripted_match, step_digests, zoo_state, zoo_towers

# ---------------------------------------------------------------------------------------------------------------
# core selection
# ---------------------------------------------------------------------------------------------------------------


def test_resolve_and_env(monkeypatch):
    monkeypatch.setenv("BLOONSIM_CORE", "py")
    assert core.default_core() == "py" and core.resolve(None) == "py"
    monkeypatch.setenv("BLOONSIM_CORE", "cpp")
    assert core.resolve(None) == ("cpp" if core.available() else "py")
    monkeypatch.delenv("BLOONSIM_CORE")
    assert core.resolve(None) == ("cpp" if core.available() else "py")
    assert core.resolve("py") == "py"
    with pytest.raises(ValueError):
        core.resolve("fortran")


def test_core_is_not_part_of_the_digest(gd):
    from bloonsim.match.config import Loadout, MatchConfig

    lo = Loadout(("DartMonkey", "BananaFarm", "MonkeyVillage"))
    a = Match.new(MatchConfig(map_name="park", loadouts=(lo, lo), seed=3, core="py"), gd)
    b = Match.new(MatchConfig(map_name="park", loadouts=(lo, lo), seed=3, core="cpp"), gd)
    assert a.state.config == b.state.config  # compare=False
    assert a.digest() == b.digest()


# ---------------------------------------------------------------------------------------------------------------
# pure helpers: f32 rounding and row_of
# ---------------------------------------------------------------------------------------------------------------


def _f32_values() -> list:
    import struct

    rnd = random.Random(7)
    vals: list = [0.0, -0.0, 1.0, -1.0, 1 / 3, 0.1, 2.0 ** -149, 2.0 ** -150, 2.0 ** -151, 1.5 * 2.0 ** -149,
                  3.4028234663852886e38, 3.4028235677973366e38, 3.4028235677973362e38, 1e39, -1e39, 1e300,
                  float("inf"), float("-inf"), float("nan"), 7, -3, True, np.float32(0.3), np.float64(0.7),
                  np.int64(5), 16777217.0, 16777219.0, -16777217.0]
    for _ in range(20000):
        e = rnd.randint(-160, 130)
        vals.append(rnd.uniform(-1.0, 1.0) * 2.0 ** e)
    for _ in range(5000):  # exact ties between two float32 neighbours (round-half-even)
        f = struct.unpack("<f", struct.pack("<I", rnd.getrandbits(31)))[0]
        if math.isfinite(f):
            g = struct.unpack("<f", struct.pack("<I", struct.unpack("<I", struct.pack("<f", f))[0] + 1))[0]
            if math.isfinite(g):
                vals.append((f + g) / 2)
    return vals


def test_c_f32_matches_struct(cpp):
    from bloonsim.f32 import f32_reference

    for v in _f32_values():
        try:
            want = ("ok", f32_reference(v))
        except (OverflowError, TypeError) as e:
            want = ("err", type(e))
        try:
            got = ("ok", cpp.f32(v))
        except (OverflowError, TypeError) as e:
            got = ("err", type(e))
        if want[0] == "ok" and got[0] == "ok" and math.isnan(want[1]):
            assert math.isnan(got[1])
        else:
            assert got == want and (got[0] != "ok" or math.copysign(1, got[1]) == math.copysign(1, want[1])), v


def test_c_row_of(cpp):
    rnd = random.Random(3)
    for _ in range(300):
        ids = np.array(sorted(rnd.sample(range(1, 500), rnd.randint(0, 60))), dtype=np.int64)
        n = rnd.randint(0, len(ids))
        for bid in (rnd.randint(-2, 510) for _ in range(20)):
            i = int(np.searchsorted(ids[:n], bid))
            want = i if (n and i < n and int(ids[i]) == bid) else None
            assert cpp.row_of(ids, n, bid) == want


def test_c_route_point_matches_numpy(gd, cpp):
    """RuntimeRoute.point_at (C) against positions_at/underground_mask (numpy) on every route of every map side."""
    from bloonsim.engine.paths import _pack, side_routes
    from bloonsim.unknowns import UnknownsConfig

    rnd = random.Random(11)
    bit = UnknownsConfig().link_flag_underground_bit
    maps = sorted({row[0] for row in gd.map_list})
    checked = ug_seen = 0
    for name in maps:
        for side in ("left", "right"):
            try:
                routes = side_routes(gd, name, side, bit)
            except Exception:  # noqa: BLE001 - maps the data layer cannot route are not this test's business
                continue
            for r in routes.values():
                L = float(r.length)
                ds = [0.0, -0.0, -5.0, L, L + 3.0, float(np.nextafter(np.float32(L), np.float32(0)))]
                ds += [float(c) for c in r.cum[: min(len(r.cum), 40)]]
                ds += [float(np.float32(rnd.uniform(-10, L + 10))) for _ in range(60)]
                for lo, hi in r.underground:
                    ds += [lo, hi, float(np.nextafter(np.float32(hi), np.float32(0))), (lo + hi) / 2]
                arr = np.array(ds, dtype=np.float32)
                xs, ys = r.positions_at(arr)
                ug = r.underground_mask(arr)
                for k, d in enumerate(ds):
                    x, y, u = cpp.route_point(_pack(r), 0, d)
                    assert (np.float32(x), np.float32(y), u) == (xs[k], ys[k], bool(ug[k])), (name, side, d)
                    assert r.point_at(d) == (float(xs[k]), float(ys[k]), bool(ug[k]))
                    checked += 1
                    ug_seen += bool(ug[k])
    assert checked > 1000


# ---------------------------------------------------------------------------------------------------------------
# whole matches: scripted players, digests every 60 ticks
# ---------------------------------------------------------------------------------------------------------------

MATCHES = [
    ("park", "meta", "meta", 5),
    ("hydro_dam", "meta", "meta", 5),
    ("park", "easy", "meta_v0", 5),
]
SLOW_MATCHES = [
    ("park", "meta", "meta", 15),
    ("hydro_dam", "meta", "meta", 15),
    ("park", "early_rush", "eco_rush", 12),
    ("hydro_dam", "greedy_farm", "easy", 12),
    ("mine", "meta", "meta", 12),  # underground links
    ("interchange", "early_rush", "eco_rush", 10),
]


def _diff(a: dict, b: dict) -> list:
    return [k for k in sorted(set(a) | set(b)) if a.get(k) != b.get(k)]


@pytest.mark.parametrize("map_name,s0,s1,rounds", MATCHES)
def test_scripted_match_identical(gd, cpp, map_name, s0, s1, rounds):
    py = scripted_match(gd, "py", map_name, s0, s1, rounds)
    cc = scripted_match(gd, "cpp", map_name, s0, s1, rounds)
    assert py.tick == cc.tick and len(py.digests) > 20
    assert _diff(py.digests, cc.digests) == []
    assert py.digest() == cc.digest()


@pytest.mark.slow
@pytest.mark.parametrize("map_name,s0,s1,rounds", SLOW_MATCHES)
def test_scripted_match_identical_long(gd, cpp, map_name, s0, s1, rounds):
    py = scripted_match(gd, "py", map_name, s0, s1, rounds)
    cc = scripted_match(gd, "cpp", map_name, s0, s1, rounds)
    assert _diff(py.digests, cc.digests) == []
    assert py.digest() == cc.digest()


# ---------------------------------------------------------------------------------------------------------------
# tower zoo: every loadout tower (two upgrade paths) on a dense late round, digests every 30 ticks
# ---------------------------------------------------------------------------------------------------------------


def _groups(gd) -> list[tuple[str, str, str]]:
    names = zoo_towers(gd)
    out = [tuple(names[i:i + 3]) for i in range(0, len(names), 3)]
    out[-1] = tuple((list(out[-1]) + names)[:3])
    return out


@pytest.mark.parametrize("group", range(8))
def test_tower_zoo_identical(gd, cpp, group):
    groups = _groups(gd)
    if group >= len(groups):
        pytest.skip("fewer tower groups")
    towers = groups[group]
    res = {}
    for c in ("py", "cpp"):
        m = Match.from_state(zoo_state(gd, c, towers), gd)
        res[c] = step_digests(m, 300, 30)
    assert _diff(res["py"], res["cpp"]) == [], towers


@pytest.mark.slow
@pytest.mark.parametrize("group", range(8))
@pytest.mark.parametrize("round_index,map_name", [(32, "park"), (20, "hydro_dam")])
def test_tower_zoo_identical_long(gd, cpp, group, round_index, map_name):
    groups = _groups(gd)
    if group >= len(groups):
        pytest.skip("fewer tower groups")
    res = {}
    for c in ("py", "cpp"):
        m = Match.from_state(zoo_state(gd, c, groups[group], round_index=round_index, map_name=map_name), gd)
        res[c] = step_digests(m, 1200, 60)
    assert _diff(res["py"], res["cpp"]) == []


# ---------------------------------------------------------------------------------------------------------------
# newer engine behaviours: tier-4 upgrades (Bloon Trap, MOAB Assassin, Spectre, Apache, Tempest Tornado, ...),
# underground maps, aircraft, homing (Target movement), Cobra Bloon Adjustment, multi-status speed chains
# ---------------------------------------------------------------------------------------------------------------


class _Probe:
    """Counts what a run exercised: underground bloons, bloons with 2+ speed statuses (StatusTick.scale_speed),
    aircraft sub-towers, homing projectiles."""

    def __init__(self, monkeypatch):
        from bloonsim.engine import status as S

        self.underground = self.chains = self.aircraft = self.homing = 0
        orig = S.tick_statuses

        def tick(side, gd_, ctx, row):
            st = orig(side, gd_, ctx, row)
            self.chains += len(st.speed_scales) > 1
            return st

        monkeypatch.setattr(S, "tick_statuses", tick)

    def look(self, m) -> None:
        for side in m.state.sides:
            b = side.bloons
            self.underground += int(b.underground[: b.n][b.alive[: b.n]].sum())
            self.homing += sum(len(v) for v in side.homing.values())
            self.aircraft += sum(1 for t in side.towers.values() if t.kind == "aircraft")


def _zoo_both(gd, monkeypatch, towers, ticks, every, boost=False, **kw):
    """py and cpp digests of one zoo scenario, plus the py run's probe."""
    from bloonsim.match.actions import ActivatePower

    from .helpers import BLOON_BOOST

    res, probe = {}, None
    for c in ("py", "cpp"):
        pr = _Probe(monkeypatch)
        m = Match.from_state(zoo_state(gd, c, towers, boost_ready=boost, **kw), gd)
        if boost:
            for pl in (0, 1):
                m.submit(pl, [ActivatePower(BLOON_BOOST)])
        out = {}
        for k in range(ticks):
            if m.result is not None:
                break
            m.step()
            if (k + 1) % every == 0:
                out[m.tick] = m.digest()
                pr.look(m)
        out[m.tick] = m.digest()
        res[c] = out
        probe = probe or pr
        monkeypatch.undo()
    return res, probe


@pytest.mark.parametrize("group", range(8))
def test_tower_zoo_tier4_identical(gd, cpp, monkeypatch, group):
    """Every loadout tower with its tier-4 upgrade (4/2 and 2/4)."""
    groups = _groups(gd)
    if group >= len(groups):
        pytest.skip("fewer tower groups")
    res, _ = _zoo_both(gd, monkeypatch, groups[group], 300, 30, tiers=6)
    assert _diff(res["py"], res["cpp"]) == [], groups[group]


#: aircraft + homing, Bloonchipper/Engineer (Bloon Trap)/Ninja (seeking shuriken), Cobra (Bloon Adjustment) + slows
SPECIAL_GROUPS = [("HeliPilot", "MonkeyAce", "MonkeySub"), ("Bloonchipper", "MonkeyEngineer", "NinjaMonkey"),
                  ("CobraMonkey", "GlueGunner", "IceTower")]


@pytest.mark.parametrize("towers", SPECIAL_GROUPS)
@pytest.mark.parametrize("map_name", ["mine", "interchange"])
def test_tower_zoo_underground_identical(gd, cpp, monkeypatch, towers, map_name):
    """Maps with underground links (node_only span ``(lo, hi]``), with the special towers at tier 4."""
    # 810 ticks (was 360): BaseSpeed x9/14 at load (CBloonFactory::Create 0x100082bb3) -- bloons reach the
    # underground links later (interchange + aircraft: first underground bloon at tick ~786)
    res, probe = _zoo_both(gd, monkeypatch, towers, 810, 30, tiers=6, map_name=map_name, round_index=20)
    assert _diff(res["py"], res["cpp"]) == [], towers
    assert probe.underground > 0
    if towers == SPECIAL_GROUPS[0]:
        assert probe.aircraft > 0 and probe.homing > 0


def test_speed_chain_identical(gd, cpp, monkeypatch):
    """Bloon Boost (BloonSpeedBoost) on glued / slowed bloons: rows with 2+ speed statuses take the float32 chain."""
    res, probe = _zoo_both(gd, monkeypatch, SPECIAL_GROUPS[2], 600, 30, boost=True, tiers=6)
    assert _diff(res["py"], res["cpp"]) == []
    assert probe.chains > 0


def test_analysis_exclusions_identical(gd, cpp):
    """The analysis hooks ``target_exclude_types`` / ``damage_exclude_types`` (C++ targeting routes such a field to
    the Python scan, ``core.use_cpp_targeting``)."""
    res = {}
    for c in ("py", "cpp"):
        ms = zoo_state(gd, c, ("DartMonkey", "BombTower", "NinjaMonkey"))
        for side in ms.sides:
            side.target_exclude_types = ("Ceramic", "Zebra")
            side.damage_exclude_types = ("Lead",)
        res[c] = step_digests(Match.from_state(ms, gd), 300, 30)
    assert _diff(res["py"], res["cpp"]) == []


@pytest.mark.slow
@pytest.mark.parametrize("group", range(8))
@pytest.mark.parametrize("round_index,map_name", [(30, "mine"), (25, "interchange"), (35, "park")])
def test_tower_zoo_tier4_identical_long(gd, cpp, monkeypatch, group, round_index, map_name):
    groups = _groups(gd)
    if group >= len(groups):
        pytest.skip("fewer tower groups")
    res, _ = _zoo_both(gd, monkeypatch, groups[group], 1200, 60, boost=True, tiers=6, round_index=round_index,
                       map_name=map_name)
    assert _diff(res["py"], res["cpp"]) == []


# ---------------------------------------------------------------------------------------------------------------
# kernels on one state: grid, target selection (every mode, filters), range rows, collision rows
# ---------------------------------------------------------------------------------------------------------------

FILTERS = [
    None,
    {"Include": {"BloonType": ["Ceramic", "MOAB", "Lead"]}},
    {"Exclude": {"StatusEffect": ["Glue", "Camo"]}},
    {"Include": {"StatusEffect": ["Regen", "Ice", "Glue", "ShredBloon"]}, "Exclude": {"BloonType": ["Red"]}},
    {"Include": {"BloonType": []}},
    {"Exclude": {"BloonType": ["Ceramic"], "StatusEffect": ["BloonChipperSuck", "NoSuchStatus"]}},
]
MODES = ["First", "Last", "Close", "AnyInRange", "Strong", "Any", "ManualActive", "Arc", "None"]


def _ctx(ms, gd, flag: bool):
    from bloonsim.engine.phases import StepContext

    ctx = StepContext(ms=ms, gd=gd, tick=ms.tick)
    ctx.scratch["core.cpp"] = flag
    return ctx


@pytest.fixture(scope="module")
def busy_state(gd):
    """A zoo field after 150 ticks: many bloons, glue/ice statuses, Bloonchipper engine flags, camo/regrow."""
    ms = zoo_state(gd, "py", ("GlueGunner", "IceTower", "Bloonchipper"), round_index=30,
                   sends=("CeramicGroup1", "RainbowGroup1", "ZebraGroup1", "MOABSpaced1", "LeadGroup1"))
    m = Match.from_state(ms, gd)
    m.step(150)
    return m.state


def test_grid_identical(gd, cpp, busy_state):
    from bloonsim.engine import targeting as T

    for side in busy_state.sides:
        assert side.bloons.n > 10
        gp = T.build_grid(side, gd, _ctx(busy_state, gd, False))
        gc = T.build_grid(side, gd, _ctx(busy_state, gd, True))
        assert gp.n == gc.n and gp.x_major == gc.x_major
        assert np.array_equal(gp.rows, gc.rows) and np.array_equal(gp.keys, gc.keys)
        assert gc.rows.dtype == gp.rows.dtype and gc.keys.dtype == gp.keys.dtype


def test_targeting_identical(gd, cpp, busy_state):
    from bloonsim.engine import targeting as T

    rnd = random.Random(1234)
    statuses = sum(len(s.bloons.statuses) for s in busy_state.sides)
    assert statuses > 0  # the filters on statuses are exercised
    n = 0
    for side in busy_state.sides:
        cp, cc = _ctx(busy_state, gd, False), _ctx(busy_state, gd, True)
        for _ in range(400):
            x, y = np.float32(rnd.uniform(-20, 260)), np.float32(rnd.uniform(-20, 340))
            r = rnd.choice([0.0, 25.5, 60.0, 112.0, 1000.0, float("inf")])
            kw = dict(camo_ok=rnd.random() < 0.5, underground_ok=rnd.random() < 0.3)
            flt = rnd.choice(FILTERS)
            mode = rnd.choice(MODES)
            fac, arc = rnd.uniform(-3, 3), rnd.uniform(0, 3)
            a = T.select_target(side, gd, cp, float(x), float(y), r, targeting_filter=flt, mode=mode,
                                origin=(float(x), float(y)), facing=fac, arc=arc, **kw)
            b = T.select_target(side, gd, cc, float(x), float(y), r, targeting_filter=flt, mode=mode,
                                origin=(float(x), float(y)), facing=fac, arc=arc, **kw)
            assert a == b, (mode, flt, r, x, y, kw)
            ra = T.rows_in_range(side, gd, cp, float(x), float(y), r, **kw)
            rb = T.rows_in_range(side, gd, cc, float(x), float(y), r, **kw)
            assert np.array_equal(ra, rb) and ra.dtype == rb.dtype
            n += a is not None
    assert n > 50  # targets were found


def test_collision_rows_identical(gd, cpp, busy_state, monkeypatch):
    """projectiles._collide's candidate rows: call the loop with both cores and record what it receives."""
    from bloonsim.engine import projectiles as PJ

    seen: list = []
    monkeypatch.setattr(PJ, "_collide_loop", lambda side, gd_, ctx, p, task, rows: seen.append(np.array(rows)))
    rnd = random.Random(99)

    class P:  # the ProjectileState fields _collide reads
        def __init__(self, x, y, px, py, radius, ug, camo):
            self.x, self.y, self.prev_x, self.prev_y = x, y, px, py
            self.alive, self.pierce_left, self.can_hit_camo = True, 3, camo
            self.private = {"collision": PJ.ONCE, "radius": radius, "underground_ok": ug}

    checked = 0
    for side in busy_state.sides:
        cp, cc = _ctx(busy_state, gd, False), _ctx(busy_state, gd, True)
        for _ in range(500):
            x, y = float(np.float32(rnd.uniform(0, 240))), float(np.float32(rnd.uniform(0, 320)))
            stay = rnd.random() < 0.2
            px = x if stay else float(np.float32(x + rnd.uniform(-30, 30)))
            py = y if stay else float(np.float32(y + rnd.uniform(-30, 30)))
            p = P(x, y, px, py, rnd.choice([0.0, 2.0, 5.5, 14.0, 40.0]), rnd.random() < 0.3, rnd.random() < 0.5)
            seen.clear()
            PJ._collide(side, gd, cp, p, None)
            PJ._collide(side, gd, cc, p, None)
            if not seen:
                continue  # both returned early (no candidates)
            assert len(seen) == 2 or (len(seen) == 1 and seen[0].size == 0)
            if len(seen) == 2:
                assert np.array_equal(seen[0], seen[1]), (x, y, px, py)
                checked += seen[0].size > 0
    assert checked > 50


# ---------------------------------------------------------------------------------------------------------------
# fork with the C++ core, and the golden digests under both cores
# ---------------------------------------------------------------------------------------------------------------


def test_fast_clone_equals_pickle_clone(gd):
    from bloonsim.match.snapshot import clone_state, clone_state_pickle, state_digest

    m = scripted_match(gd, "py", "park", "meta", "meta", 2, digest_every=0)
    ms = m.state
    assert len(ms.events.events) > 10 and ms.action_results
    a, b = clone_state(ms), clone_state_pickle(ms)
    assert state_digest(a) == state_digest(b) == state_digest(ms)
    assert a.events is not ms.events and a.events.events is not ms.events.events
    assert a.action_results is not ms.action_results and a.config is ms.config
    n0, r0 = len(ms.events.events), len(ms.action_results)
    ma, mb = Match.from_state(a, gd), Match.from_state(b, gd)
    for _ in range(4):
        ma.step(150)
        mb.step(150)
        assert ma.digest() == mb.digest()
    assert len(ms.events.events) == n0 and len(ms.action_results) == r0  # the original is untouched
    assert state_digest(ms) == state_digest(clone_state_pickle(ms))


def test_fork_lockstep_cpp(gd, cpp):
    m = scripted_match(gd, "cpp", "park", "meta", "meta", 3, digest_every=0)
    f = m.fork()
    assert f.digest() == m.digest()
    for _ in range(5):
        m.step(60)
        f.step(60)
        assert f.digest() == m.digest()


@pytest.mark.parametrize("name", ["meta_vs_idle", "easy_vs_meta", "meta_vs_meta"])
def test_golden_digests_both_cores(gd, cpp, monkeypatch, name):
    from tests.conformance.test_determinism import _load_golden, run_golden

    out = {}
    for c in ("py", "cpp"):
        monkeypatch.setenv("BLOONSIM_CORE", c)
        out[c] = run_golden(gd, name)
    assert out["py"] == out["cpp"]
    digests, unimpl = out["cpp"]
    key = f"{name}|{gd.fingerprint}|{'+'.join(unimpl) or 'complete'}"
    data = _load_golden()
    if key not in data:
        pytest.skip(f"no stored golden for {key!r}")
    assert digests == data[key]
