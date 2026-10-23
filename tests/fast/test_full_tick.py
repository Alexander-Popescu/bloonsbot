"""Differential tests of the full-tick C++ engine (``bloonsim._cfull``, ``MatchConfig.core="cpp_full"``,
``bloonsim.fast.Rollout``) against the Python reference: state digests every N ticks.  [perf]

Stage 1 runs natively: bloons, spawning (natural rounds, freeplay, sends), rounds, cash / income, network, sends and
Bloon Boost. Anything else (towers, tasks ...) must fall back to Python, tick for tick, with identical digests.
"""

from __future__ import annotations

import pytest

from bloonsim.match.match import Match

from .helpers import BLOON_BOOST, scripted_match

MAPS = ("park", "the_rift", "offside", "shipwreck", "hydro_dam", "mine", "interchange")


@pytest.fixture(scope="session")
def cfull():
    from bloonsim import fast

    if not fast.available():
        pytest.skip("bloonsim._cfull is not built (python tools/build_core.py)")
    return fast.lib


def _diff(a: dict, b: dict) -> list:
    return [k for k in sorted(set(a) | set(b)) if a.get(k) != b.get(k)]


def _sends_plan(gd, n_sends: int = 400, spacing: int = 97, boosts=(400, 1200, 2500, 9000, 9001, 20000, 33333)):
    """tick -> [(player, action)]: sends of every unlock tier over time (many rejected early: locked, queue full,
    cash) and Bloon Boosts (some not ready)."""
    from bloonsim.match.actions import ActivatePower, SendBloons

    names = [s.name for s in sorted(gd.sends, key=lambda s: (s.unlock_round_file, s.name))]
    plan: dict[int, list] = {}
    for k in range(n_sends):
        frac = min(k / n_sends * 1.3, 0.999)
        nm = names[int(frac * len(names)) - (k % 3)]
        plan.setdefault(30 + k * spacing + (k % 2), []).append(
            (k % 2, SendBloons(nm, camo=(k % 5 == 0), regrow=(k % 7 == 0))))
    for t in boosts:
        plan.setdefault(t, []).append((t % 2, ActivatePower(BLOON_BOOST)))
    return plan


def _idle_match(gd, core: str, map_name: str, *, rich: bool = True, max_round: int | None = 40,
                digest_every: int = 60) -> Match:
    from bloonsim.match.config import Loadout, MatchConfig

    lo = Loadout(("DartMonkey", "TackTower", "BombTower"))
    m = Match.new(MatchConfig(map_name=map_name, loadouts=(lo, lo), seed=7, max_round=max_round, core=core), gd,
                  digest_every=digest_every)
    for p in m.state.players:
        p.lives = 10 ** 6
        if rich:
            p.cash = 100000.0
            for t in p.powers:
                t.elapsed = 1000.0
    return m


def _run_plan(m: Match, plan: dict, ticks: int, chunk: int = 1) -> None:
    """Submit the plan's actions at their ticks; step in chunks of up to ``chunk`` ticks between actions."""
    keys = sorted(plan)
    end = m.tick + ticks
    while m.tick < end and m.result is None:
        for p, a in plan.get(m.tick, []):
            m.submit(p, [a])
        nxt = next((k for k in keys if k > m.tick), end)
        m.step(max(1, min(chunk, nxt - m.tick, end - m.tick)))


def _both(gd, map_name: str, ticks: int, chunk: int, **kw) -> tuple[Match, Match]:
    plan = _sends_plan(gd)
    out = []
    for c in ("py", "cpp_full"):
        m = _idle_match(gd, c, map_name, **kw)
        _run_plan(m, plan, ticks, chunk if c == "cpp_full" else 1)
        out.append(m)
    return out[0], out[1]


# ---------------------------------------------------------------------------------------------------------------
# core selection and support detection
# ---------------------------------------------------------------------------------------------------------------


def test_cpp_full_core_value(cfull):
    from bloonsim import core

    assert core.resolve("cpp_full") == ("cpp" if core.available() else "py")
    assert core.full_tick("cpp_full") and not core.full_tick("cpp") and not core.full_tick("py")


def test_unsupported_states_are_detected(gd, cfull, monkeypatch):
    from bloonsim.fast import Unsupported, bridge

    from .helpers import refuse_tiers, zoo_state

    # (Ninja is native since package 7, the Ice Tower since package 1+, every Cobra tier since sim-cobra: the Cobra 3/1
    # and 1/3 are refused synthetically, helpers.refuse_tiers)
    refuse_tiers(monkeypatch)
    ms = zoo_state(gd, "py", ("DartMonkey", "BombTower", "CobraMonkey"))
    why = bridge.check_supported(ms, gd)
    # towers are routed to Python while bridge.NATIVE_TOWERS is off (C++ towers predate the 2026-10-17 trace fixes)
    assert why is not None and why.startswith(("BombTower", "CobraMonkey") if bridge.NATIVE_TOWERS
                                              else (bridge._TOWERS_ROUTED,))
    with pytest.raises(Unsupported):
        bridge.to_sim(ms, gd)
    m = _idle_match(gd, "py", "park")
    assert bridge.check_supported(m.state, gd) is None


def test_import_export_roundtrip(gd, cfull):
    """A supported state exported right after import is digest-identical (all Python types preserved)."""
    from bloonsim.fast import bridge
    from bloonsim.match.snapshot import clone_state, state_digest

    m = _idle_match(gd, "py", "hydro_dam")
    _run_plan(m, _sends_plan(gd), 6000)
    ms = clone_state(m.state)
    sim = bridge.to_sim(ms, gd)
    bridge.export_into(sim, ms)
    assert state_digest(ms) == state_digest(m.state)


# ---------------------------------------------------------------------------------------------------------------
# Match(core="cpp_full") against core="py"
# ---------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("map_name", ["park", "mine"])
def test_idle_sends_boost_identical(gd, cfull, map_name):
    py, cf = _both(gd, map_name, 12000, chunk=50)
    assert py.tick == cf.tick and len(py.digests) > 100
    assert _diff(py.digests, cf.digests) == []
    assert py.digest() == cf.digest()
    assert sum(r.accepted for r in py.state.action_results) > 20


@pytest.mark.slow
@pytest.mark.parametrize("map_name", MAPS)
def test_idle_sends_boost_identical_long(gd, cfull, map_name):
    py, cf = _both(gd, map_name, 45000, chunk=1000)
    assert _diff(py.digests, cf.digests) == []
    assert py.digest() == cf.digest()


@pytest.mark.slow
def test_freeplay_identical(gd, cfull):
    """Past the last file round (generated freeplay rounds): no round limit, idle fields."""
    out = []
    for c in ("py", "cpp_full"):
        m = _idle_match(gd, c, "park", rich=False, max_round=None, digest_every=600)
        m.step(len(gd.rounds) * 2400 + 20000)
        out.append(m)
    assert out[0].state.round.current > len(gd.rounds)
    assert _diff(out[0].digests, out[1].digests) == []
    assert out[0].digest() == out[1].digest()


@pytest.mark.parametrize("map_name,s0,s1,rounds", [("park", "meta", "meta", 4), ("hydro_dam", "easy", "meta_v0", 4)])
def test_scripted_match_fallback_identical(gd, cfull, map_name, s0, s1, rounds):
    """Scripted players place towers: the C++ engine runs until the first tower, Python afterwards."""
    py = scripted_match(gd, "py", map_name, s0, s1, rounds)
    cf = scripted_match(gd, "cpp_full", map_name, s0, s1, rounds)
    assert py.tick == cf.tick and len(py.digests) > 20
    assert _diff(py.digests, cf.digests) == []
    assert py.digest() == cf.digest()


@pytest.mark.slow
@pytest.mark.parametrize("map_name", MAPS)
def test_scripted_match_fallback_identical_long(gd, cfull, map_name):
    py = scripted_match(gd, "py", map_name, "meta", "meta", 8)
    cf = scripted_match(gd, "cpp_full", map_name, "meta", "meta", 8)
    assert _diff(py.digests, cf.digests) == []
    assert py.digest() == cf.digest()


def test_cpp_full_game_over_identical(gd, cfull):
    """Idle players lose all their lives: same last tick, result and digest."""
    from bloonsim.match.config import Loadout, MatchConfig

    lo = Loadout(("DartMonkey", "TackTower", "BombTower"))
    out = []
    for c in ("py", "cpp_full"):
        m = Match.new(MatchConfig(map_name="the_rift", loadouts=(lo, lo), seed=11, core=c), gd, digest_every=30)
        m.step(20000)
        out.append(m)
    assert out[0].result is not None and out[0].result == out[1].result
    assert _diff(out[0].digests, out[1].digests) == []


# ---------------------------------------------------------------------------------------------------------------
# stage 2: towers on the C++ engine (supported towers only: the run must stay native)
# ---------------------------------------------------------------------------------------------------------------

#: groups of towers the C++ engine runs (wave 1: Dart Monkey, Tack Tower, Dartling Gun, Super Monkey, Buccaneer;
#: Forward darts, Damage, MultiFire, AoE, launch points, TargetsIndependently, manual fire). Tier 4 picks 3/1 and 1/3
#: crosspaths (Super Monkey 1/3: the Robo Monkey arms with their own sprite FirePosition)
NATIVE_ZOOS = [
    (("DartMonkey", "TackTower", "SuperMonkey"), 2, 25, "park"),
    (("DartlingGun", "MonkeyBuccaneer", "DartMonkey"), 2, 20, "the_rift"),
    (("DartMonkey", "TackTower", "SuperMonkey"), 3, 32, "hydro_dam"),
    (("TackTower", "SuperMonkey", "DartlingGun"), 3, 28, "mine"),
    (("DartMonkey", "TackTower", "SuperMonkey"), 4, 30, "interchange"),
    (("DartlingGun", "SuperMonkey", "DartMonkey"), 4, 22, "mine"),
    (("MonkeyBuccaneer", "DartlingGun", "TackTower"), 2, 26, "park"),  # Buccaneer x/3: aura TowerModifier
]


@pytest.fixture
def wave1(monkeypatch):
    """The wave-1 native tower set, whatever the environment says."""
    from bloonsim.fast import bridge, static

    monkeypatch.delenv(bridge.NATIVE_TOWERS_ENV, raising=False)
    monkeypatch.setattr(bridge, "NATIVE_TOWER_TYPES", static.WAVE1_TOWER_TYPES)
    return bridge


def _native_zoo(gd, towers, tiers, rnd, map_name, ticks, every, boost=False, sends=True):
    from bloonsim.fast import Rollout
    from bloonsim.match.actions import ActivatePower

    from .helpers import zoo_state

    kw = {} if sends else {"sends": ()}
    ms = zoo_state(gd, "py", towers, tiers=tiers, round_index=rnd, map_name=map_name, boost_ready=boost, **kw)
    m = Match.from_state(ms, gd)
    r = Rollout(ms, gd, require_native=True)  # a Python tick raises NativeRequired
    assert r.is_native, (towers, r.fallback_reason)
    if boost:
        for p in (0, 1):
            m.submit(p, [ActivatePower(BLOON_BOOST)])
            r.submit(p, ActivatePower(BLOON_BOOST))
    for _ in range(ticks // every):
        m.step(every)
        r.step(every)
        assert r.digest() == m.digest(), (towers, m.tick)
    assert r.python_ticks == 0
    assert sum(len(s.tasks) for s in m.state.sides) or any(s.stats.get("damage_by_tower") for s in m.state.sides)
    return m, r


def _native_towers() -> bool:
    from bloonsim.fast import bridge

    return bool(bridge.native_tower_types() is None or bridge.native_tower_types())


@pytest.mark.parametrize("towers,tiers,rnd,map_name", NATIVE_ZOOS[:2] + NATIVE_ZOOS[4:6])
def test_native_tower_zoo(gd, cfull, wave1, towers, tiers, rnd, map_name):
    _native_zoo(gd, towers, tiers, rnd, map_name, 600, 10)


@pytest.mark.slow
@pytest.mark.parametrize("towers,tiers,rnd,map_name", NATIVE_ZOOS)
def test_native_tower_zoo_long(gd, cfull, wave1, towers, tiers, rnd, map_name):
    """Digest-equal every tick for 3600 ticks with Bloon Boost (round ends / starts, reseeds included)."""
    _native_zoo(gd, towers, tiers, rnd, map_name, 3600, 1, boost=True)


def _seqs(tdef) -> list[tuple[int, ...]]:
    import itertools

    out = []
    for a, b in tdef.legal_combos or [(0, 0)]:
        for pos in itertools.combinations(range(a + b), b):
            out.append(tuple(1 if i in pos else 0 for i in range(a + b)))
    return out


@pytest.mark.slow
@pytest.mark.parametrize("tower", ["DartMonkey", "DartlingGun", "MonkeyBuccaneer", "SuperMonkey", "TackTower"])
def test_native_every_upgrade_sequence(gd, cfull, wave1, tower):
    """Every upgrade sequence of a wave-1 tower whose spec compiles runs natively (never falls back) and stays
    digest-equal: six sequences per field, rounds 18+ with sends and Bloon Boost, 1200 ticks, digests every 20."""
    from bloonsim.fast import Rollout, static
    from bloonsim.match.actions import ActivatePower
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state
    from bloonsim.engine.paths import side_routes
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.unknowns import UnknownsConfig

    ok = []
    for s in _seqs(gd.towers[tower]):
        try:
            static.compile_spec(gd, tower, s)
            ok.append(s)
        except static.SpecUnsupported:
            pass
    assert len(ok) >= 14
    maps = ("park", "mine", "interchange", "the_rift", "hydro_dam")
    for ci in range(0, len(ok), 6):
        chunk, map_name, rnd = ok[ci:ci + 6], maps[(ci // 6) % 5], 18 + (ci // 6) % 15
        cfg = MatchConfig(map_name=map_name, loadouts=(Loadout((tower,)),) * 2, seed=5, core="py")
        specs = []
        for side in cfg.map_sides:
            r = side_routes(gd, map_name, side, UnknownsConfig().link_flag_underground_bit)
            r = r[min(r)]
            n = len(r.xs)
            out = []
            for k, seq in enumerate(chunk):
                j = int((k + 1) * (n - 1) / (len(chunk) + 1))
                j2 = min(j + 1, n - 1)
                dx, dy = float(r.xs[j2] - r.xs[j]), float(r.ys[j2] - r.ys[j])
                norm = max((dx * dx + dy * dy) ** 0.5, 1e-6)
                off = 22.0 if k % 2 == 0 else -22.0
                out.append(TowerSpec(tower, min(max(float(r.xs[j]) - dy / norm * off, 5.0), 235.0),
                                     min(max(float(r.ys[j]) + dx / norm * off, 5.0), 315.0), seq))
            specs.append(tuple(out))
        sends = ("CeramicGroup1", "RainbowGroup1", "MOABSpaced1", "ZebraGroup1", "LeadGroup1")
        ms = build_state(Scenario(config=cfg, round=rnd, time_into_round=0.0, players=tuple(
            PlayerSpec(cash=0.0, income=250.0, lives=10**6, towers=specs[i], power_elapsed={BLOON_BOOST: 1000.0})
            for i in (0, 1)), incoming_sends=(sends, sends), trust_positions=True), gd)
        m = Match.from_state(ms, gd)
        ro = Rollout(ms, gd, require_native=True)
        for p in (0, 1):
            m.submit(p, [ActivatePower(BLOON_BOOST)])
            ro.submit(p, ActivatePower(BLOON_BOOST))
        for _ in range(60):
            m.step(20)
            ro.step(20)
            assert ro.digest() == m.digest(), (tower, chunk, map_name, m.tick)
        assert ro.python_ticks == 0


def test_native_tower_actions_identical(gd, cfull, wave1):
    """[C3] Tower actions (PlaceTower, UpgradeTower, SetTargeting, SetAimPoint, SellTower with live projectiles) are
    applied by fs_actions.cpp: the Rollout never leaves C++ and stays digest-equal."""
    from bloonsim.fast import Rollout
    from bloonsim.match.actions import PlaceTower, SellTower, SetAimPoint, SetTargeting, UpgradeTower

    from .helpers import zoo_state

    ms = zoo_state(gd, "py", ("DartMonkey", "DartlingGun", "SuperMonkey"), tiers=2, round_index=24)
    for p in ms.players:
        p.cash = 100000.0
    m = Match.from_state(ms, gd)
    r = Rollout(ms, gd)
    assert r.is_native
    t0 = m.tick
    ids = {s.index: sorted(s.towers) for s in ms.sides}
    plan = {
        20: [(0, PlaceTower("DartMonkey", 120.0, 160.0)), (1, PlaceTower("SuperMonkey", 100.0, 140.0))],
        60: [(0, UpgradeTower(ids[0][0], 0)), (1, UpgradeTower(ids[1][2], 1))],
        90: [(0, SetTargeting(ids[0][0], "Strong")), (1, SetTargeting(ids[1][0], "Last"))],
        120: [(0, SetAimPoint(ids[0][1], 50.0, 50.0)), (1, SetAimPoint(ids[1][1], 200.0, 300.0))],
        200: [(0, SellTower(ids[0][3])), (1, SellTower(ids[1][4]))],
        260: [(0, UpgradeTower(ids[0][2], 1)), (0, SetTargeting(ids[0][5], "Close"))],
    }
    for dt, acts in plan.items():
        for p, a in acts:
            m.submit(p, [a], at_tick=t0 + dt)
            r.submit(p, a, at_tick=t0 + dt)
    for _ in range(40):
        m.step(10)
        r.step(10)
        assert r.digest() == m.digest(), m.tick
    accepted = [a for a in m.state.action_results if a.accepted]
    assert len(accepted) >= 9, [(a.action, a.reason) for a in m.state.action_results]
    assert r.python_ticks == 0 and r.is_native


@pytest.mark.parametrize("towers,tiers,rnd,map_name", NATIVE_ZOOS[:2])
def test_tower_zoo_routed_to_python_identical(gd, cfull, monkeypatch, towers, tiers, rnd, map_name):
    """With the native tower set empty, a Rollout with towers runs every tick on Python: digests stay equal."""
    from bloonsim.fast import Rollout, bridge

    from .helpers import zoo_state

    monkeypatch.delenv(bridge.NATIVE_TOWERS_ENV, raising=False)
    monkeypatch.setattr(bridge, "NATIVE_TOWER_TYPES", frozenset())
    ms = zoo_state(gd, "py", towers, tiers=tiers, round_index=rnd, map_name=map_name)
    m = Match.from_state(ms, gd)
    r = Rollout(ms, gd)
    assert not r.is_native
    for _ in range(6):
        m.step(50)
        r.step(50)
        assert r.digest() == m.digest(), (towers, m.tick)
    assert r.python_ticks == 300


@pytest.mark.parametrize("name", ["meta_vs_idle", "easy_vs_meta", "meta_vs_meta"])
def test_golden_matches_cpp_full(gd, cfull, wave1, monkeypatch, name):
    """The three golden matches on ``core="cpp_full"`` against ``core="py"``, digests every 60 ticks. Their loadouts
    hold unported towers (Bloonchipper, Banana Farm, Monkey Apprentice): those ticks fall back to Python, the others
    (no tower yet, or only wave-1 towers on the fields) run natively."""
    from bloonsim.match.runner import PlayerSlot, run_headless_match
    from tests.conformance.test_determinism import GOLDEN_MATCHES, _player

    from bloonsim.match.config import Loadout, MatchConfig, VisibilityConfig
    from bloonsim.players.scripted import load_strategy
    from bloonsim.unknowns import UnknownsConfig

    s0, s1, seed, ticks = GOLDEN_MATCHES[name]
    los = tuple(Loadout(tuple(load_strategy(s).towers)) if s else Loadout(("DartMonkey", "BananaFarm",
                                                                             "MonkeyVillage")) for s in (s0, s1))
    out = {}
    for core in ("py", "cpp_full"):
        cfg = MatchConfig(map_name="park", loadouts=los, seed=seed, unknowns=UnknownsConfig(),
                          visibility=(VisibilityConfig(), VisibilityConfig()), max_ticks=ticks, core=core)
        slots = (PlayerSlot(_player(gd, s0), decision_period_ticks=6),
                 PlayerSlot(_player(gd, s1), decision_period_ticks=6))
        out[core] = run_headless_match(cfg, slots, gd, digest_every=60)
    py, cf = out["py"], out["cpp_full"]
    assert len(py.digests) >= ticks // 60
    assert _diff(py.digests, cf.digests) == []
    assert py.digest() == cf.digest()


def test_regrow_status_copy_identical(gd, cfull):
    """[fix-regrow] A boosted regrow bloon regrows (UpgradeBloon: ClearStatusEffects(true) + GetCopy): a
    BloonSpeedBoost with layers -1 is copied with its full duration back, one with a single layer is dropped. The
    C++ engine (do_regrow) and Python (status.on_regrow) agree tick for tick."""
    from bloonsim.constants import STATUS_FLAGS
    from bloonsim.engine import bloons as eb
    from bloonsim.engine.phases import StepContext
    from bloonsim.engine.status import StatusInstance
    from bloonsim.f32 import f32
    from bloonsim.fast import Rollout

    boost = STATUS_FLAGS["BloonSpeedBoost"]
    m = _idle_match(gd, "py", "park", digest_every=0)
    m.step(5)
    ms = m.state
    side = ms.sides[0]
    order = list(gd.bloon_order)
    ids = []
    for layers, timer in ((-1, 2.9), (1, 2.95)):
        bid = eb.add_bloon(side, gd, StepContext(ms=ms, gd=gd, tick=ms.tick), "Green", sent=True, camo=False,
                           regrow=True)
        row = side.bloons.row_of(bid)
        side.bloons.spawned_type_idx[row] = order.index("Yellow")
        side.bloons.regrow_history[bid] = (order.index("Yellow"), order.index("Green"))
        side.bloons.regrow_timer[row] = f32(timer)
        side.bloons.statuses[bid] = {boost: StatusInstance(
            bit=boost, remaining=f32(3.0), layers_left=layers, speed_scale=f32(1.25), source_player=1,
            params={"source": "BloonPower_Boost", "modifier_id": 1}, duration=f32(8.0))}
        ids.append(bid)
    from bloonsim.fast import bridge

    assert bridge.check_supported(ms, gd) is None
    py = Match.from_state(ms, gd)
    r = Rollout(ms, gd)
    assert r.is_native
    for _ in range(12):
        py.step(5)
        r.step(5)
        assert r.digest() == py.digest(), py.tick
    assert r.python_ticks == 0
    b = py.state.sides[0].bloons
    new = {gd.bloon_order[int(b.type_idx[i])]: int(b.id[i]) for i in range(b.n) if b.alive[i] and int(b.id[i]) > ids[1]}
    assert set(new) == {"Yellow"} and all(i not in b.statuses for i in ids)
    kept = [b.statuses[i][boost] for i in (int(b.id[k]) for k in range(b.n)) if i in b.statuses and i > ids[1]]
    assert len(kept) == 1 and kept[0].layers_left == -1 and float(kept[0].remaining) < 8.0 \
        and float(kept[0].remaining) > 7.0  # full duration at the regrow, then counting down


def test_regrow_due_in_the_pop_tick_identical(gd, cfull):
    """[fix-regen] A regrow Green (history Yellow, Green) marked popped in the tick its regen timer comes due: the
    history loses its back first (CRegenStatusEffect::UpgradeBloon @0x1001eac20), so the Blue child carries
    (Yellow, Blue) and later regrows into Yellow. C++ (fs_bloons process_bloons) and Python agree tick for tick."""
    from bloonsim.engine import bloons as eb
    from bloonsim.engine.phases import StepContext
    from bloonsim.f32 import f32
    from bloonsim.fast import Rollout, bridge

    m = _idle_match(gd, "py", "park", digest_every=0)
    m.step(5)
    ms = m.state
    side = ms.sides[0]
    order = list(gd.bloon_order)
    bid = eb.add_bloon(side, gd, StepContext(ms=ms, gd=gd, tick=ms.tick), "Green", sent=True, camo=False, regrow=True)
    b = side.bloons
    row = b.row_of(bid)
    b.spawned_type_idx[row] = order.index("Yellow")
    b.regrow_history[bid] = (order.index("Yellow"), order.index("Green"))
    b.regrow_timer[row] = f32(2.995)
    eb.mark_damage(side, row, 0.0)
    assert bridge.check_supported(ms, gd) is None
    py = Match.from_state(ms, gd)
    r = Rollout(ms, gd)
    assert r.is_native
    py.step(1)
    r.step(1)
    assert r.digest() == py.digest()
    pb = py.state.sides[0].bloons
    kids = [int(pb.id[i]) for i in range(pb.n) if pb.alive[i] and int(pb.id[i]) > bid]
    assert len(kids) == 1 and pb.regrow_history[kids[0]] == (order.index("Yellow"), order.index("Blue"))
    for _ in range(8):
        py.step(25)
        r.step(25)
        assert r.digest() == py.digest(), py.tick
    assert r.python_ticks == 0
    assert [gd.bloon_order[int(pb.type_idx[i])] for i in range(pb.n) if pb.alive[i] and int(pb.id[i]) > bid] \
        == ["Yellow"]


# ---------------------------------------------------------------------------------------------------------------
# Rollout
# ---------------------------------------------------------------------------------------------------------------


def test_rollout_lockstep_with_python(gd, cfull):
    """A Rollout (C++), its clones and a Python Match stay digest-equal; the clone does not disturb the parent."""
    from bloonsim.fast import Rollout
    from bloonsim.match.actions import SendBloons

    m = _idle_match(gd, "py", "offside", digest_every=0)
    _run_plan(m, _sends_plan(gd), 3000)
    r = Rollout(m.state, gd)
    assert r.is_native and r.digest() == m.digest()
    ref = m.fork()
    c = r.clone()
    for k in range(10):
        a = SendBloons("RedGroup1" if k % 2 else "BlueGroup1")
        m.submit(k % 2, [a])
        r.submit(k % 2, a)
        m.step(337)
        r.step(337)
        assert r.tick == m.tick and r.lives(0) == m.state.players[0].lives and r.cash(1) == m.state.players[1].cash
        assert r.queued_against(0) == __import__("bloonsim.match.sends", fromlist=["x"]).queued_against(m.state, 0)
        assert r.digest() == m.digest()
    assert r.python_ticks == 0
    ref.step(3370)
    c.step(3370)
    assert c.digest() == ref.digest()


def _fork_fields(r) -> tuple:
    return (r.lives_lost, r.first_leak_tick, r.dead, r.death_tick, r.end_tick, r.start_tick, r.decided, r.reason,
            r.sends_bought, r.sends_rejected, r.rejected_reasons, r.lives_end, r.winner, r.extra)


@pytest.mark.parametrize("towers", [False, True])
def test_analysis_fork_fast_equals_python(gd, cfull, monkeypatch, towers):
    """``analysis.run_fork`` on a Rollout (C++ while supported) gives the same ForkResult as on a Match."""
    from bloonsim.analysis._core import ForkJob, SendOrder, run_fork

    from .helpers import zoo_state

    if towers:
        ms = zoo_state(gd, "py", ("DartMonkey", "BombTower", "TackTower"), round_index=12)
    else:
        m = _idle_match(gd, "py", "park", digest_every=0)
        m.step(4000)
        ms = m.state
    sends = tuple(SendOrder(s) for s in ("RedGroup1", "BlueGroup1", "GreenGroup1", "YellowGroup1", "PinkGroup1",
                                         "BlackGroup1", "WhiteGroup1", "ZebraGroup1"))
    jobs = [ForkJob(defender=0, sends=sends, boost_offset=30, horizon_ticks=1500, stop="horizon"),
            ForkJob(defender=1, sends=sends[:3], horizon_ticks=1200, stop="first_leak"),
            ForkJob(defender=0, sends=sends, react_tower_boost=True, horizon_ticks=900, stop="death")]
    for job in jobs:
        monkeypatch.setenv("BLOONSIM_ANALYSIS_FAST", "0")
        a = run_fork(ms, gd, job)
        monkeypatch.setenv("BLOONSIM_ANALYSIS_FAST", "1")
        b = run_fork(ms, gd, job)
        assert _fork_fields(a) == _fork_fields(b), job
        assert a.sends_bought > 0


def test_rollout_python_fallback(gd, cfull, monkeypatch):
    """A PlaceTower in a Rollout: [C3] applied natively for a native tower type; with the native set empty that tick
    (and every later tick with a tower) runs on Python. Results identical."""
    from bloonsim.fast import Rollout
    from bloonsim.match.actions import PlaceTower

    m = _idle_match(gd, "py", "park", digest_every=0)
    m.step(1200)
    r = Rollout(m.state, gd)
    a = PlaceTower("DartMonkey", 60.0, 150.0)
    m.submit(0, [a], at_tick=m.tick + 30)
    r.submit(0, a, at_tick=r.tick + 30)
    m.step(600)
    r.step(600)
    assert r.digest() == m.digest()
    # with bridge.NATIVE_TOWERS off the tower keeps the Rollout on Python from the placement on
    assert (r.python_ticks == 0) == _native_towers() and r.is_native == _native_towers()
    assert len(r.state.sides[0].towers) == 1
    # a field with an unsupported tower runs on Python, tick by tick
    from .helpers import refuse_tiers, zoo_state

    refuse_tiers(monkeypatch)  # [sim-cobra] the Cobra 3/1 compiles since the port: refused synthetically
    ms = zoo_state(gd, "py", ("DartMonkey", "CobraMonkey", "TackTower"), round_index=15)
    m2 = Match.from_state(ms, gd)
    r2 = Rollout(ms, gd)
    m2.step(120)
    r2.step(120)
    assert r2.digest() == m2.digest() and not r2.is_native and r2.python_ticks == 120
