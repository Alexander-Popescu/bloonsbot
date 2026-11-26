"""Wave 2 package 6: aircraft in the C++ engine (bloonsim/cpp/full/fs_aircraft.cpp).  [perf]

Monkey Ace FollowPath planes (on the unit figure-8 / circle paths, off path after a flight_path switch and the
rejoin), Heli Pilot list aircraft in FollowPlayer (fixed target and the SetCursor input), LockInPlace, Patrol and
Pursuit (the strength-grid scan, same-tick re-picks), avoidance between aircraft, UpdateRotationToTarget, map clamping,
ForwardFiring darts, Villages over aircraft; native placement of AircraftList towers and the flight TowerCommands. A
``Rollout(require_native=True)`` stays digest-equal to the Python engine every tick.
"""

from __future__ import annotations

import pytest

from bloonsim.match.config import Loadout, MatchConfig
from bloonsim.match.match import Match

AIR_LOADOUT = ("MonkeyAce", "HeliPilot", "DartMonkey")


@pytest.fixture(scope="module")
def cfull():
    from bloonsim import fast

    if not fast.available():
        pytest.skip("bloonsim._cfull is not built (python tools/build_core.py)")
    return fast.lib


@pytest.fixture
def airset(monkeypatch):
    """The native tower set with the package-6 types, whatever the environment says; strictness off by default."""
    from bloonsim import fast
    from bloonsim.fast import bridge, static

    monkeypatch.delenv(bridge.NATIVE_TOWERS_ENV, raising=False)
    monkeypatch.delenv(fast.REQUIRE_NATIVE_ENV, raising=False)
    monkeypatch.setattr(bridge, "NATIVE_TOWER_TYPES", bridge.NATIVE_TOWER_TYPES | static.PACKAGE6_TOWER_TYPES)
    return bridge


def _zoo_pair(gd, name: str, **override):
    from bloonsim.fast import Rollout
    from tests.fast.zoos import get_zoo, zoo_state

    st = zoo_state(gd, get_zoo(gd, name, **override))
    m = Match.from_state(st, gd)
    r = Rollout(m.state, gd, require_native=True)
    assert r.is_native, r.fallback_counts
    return m, r


def _lockstep(m, r, ticks: int, every: int) -> None:
    for _ in range(ticks // every):
        m.step(every)
        r.step(every)
        assert r.digest() == m.digest(), m.tick
    assert r.python_ticks == 0


ZOOS = ["ace", "ace_paths", "heli", "heli_cursor", "heli_pursuit", "heli_lock", "heli_patrol", "air_village"]


@pytest.mark.parametrize("name", ZOOS)
def test_zoo_digest_equal(gd, cfull, airset, name):
    """Each flight-mode zoo: 600 ticks, digests every 10, no Python tick."""
    m, r = _zoo_pair(gd, name)
    _lockstep(m, r, 600, 10)


@pytest.mark.slow
@pytest.mark.parametrize("name", ZOOS)
def test_zoo_every_tick_3600(gd, cfull, airset, name):
    """Each flight-mode zoo: 3600 ticks, digests every tick."""
    m, r = _zoo_pair(gd, name)
    _lockstep(m, r, 3600, 1)


@pytest.mark.slow
@pytest.mark.parametrize("name,map_,rnd", [("heli_pursuit", "mine", 28), ("ace_paths", "interchange", 27),
                                           ("heli_patrol", "interchange", 27), ("heli_cursor", "mine", 28)])
def test_zoo_other_maps(gd, cfull, airset, name, map_, rnd):
    m, r = _zoo_pair(gd, name, map=map_, round=rnd)
    _lockstep(m, r, 2400, 1)


def test_flight_states_exercised(gd, cfull, airset):
    """The zoos really fly every mode: an Ace plane off its path rejoins, Helis pursue (with re-picks) and patrol."""
    from bloonsim.engine import aircraft as air

    m, r = _zoo_pair(gd, "ace_paths")
    off = [t.id for t in m.state.sides[0].towers.values() if (st := air.state(t)) is not None and not st.on_path]
    assert off
    r.step(300)
    rs = r.state
    assert all(air.state(rs.sides[0].towers[i]).on_path for i in off[:1])
    m, r = _zoo_pair(gd, "heli_pursuit")
    picks = set()
    for _ in range(60):
        r.step(5)
        for t in r.state.sides[0].towers.values():
            st = air.state(t)
            if st is not None and st.mode == air.PURSUIT and st.pursuit is not None:
                picks.add((t.id, st.pursuit))
    assert len(picks) > 8


def test_import_export_round_trip(gd, cfull, airset):
    """AirState, the aircraft flags (None placeholder for "air"), the cursor and aircraft projectile references
    survive a C++ import / export unchanged."""
    from bloonsim.fast import bridge
    from bloonsim.match.snapshot import state_digest
    from tests.fast.zoos import get_zoo, zoo_state

    st = zoo_state(gd, get_zoo(gd, "heli_cursor"))
    m = Match.from_state(st, gd)
    m.step(120)  # live darts with ("aircraft", ...) references
    ms = m.state
    assert any(p.task_ref[0][0] == "aircraft" for s in ms.sides for p in s.tasks.values()
               if getattr(p, "task_ref", None))
    sim = bridge.to_sim(ms, gd)
    out = bridge.template_like(ms)
    bridge.export_into(sim, out)
    assert state_digest(out) == state_digest(ms)
    assert out.players[0].cursor == ms.players[0].cursor == (120.0, 100.0)
    t = next(t for t in out.sides[0].towers.values() if t.kind == "aircraft")
    assert list(t.flags) == list(ms.sides[0].towers[t.id].flags)


def _idle(gd, cash: float = 100000.0) -> Match:
    m = Match.new(MatchConfig(map_name="park", loadouts=(Loadout(AIR_LOADOUT), Loadout(AIR_LOADOUT)), seed=11,
                              max_round=40, core="py"), gd)
    for p in m.state.players:
        p.lives = 10 ** 6
        p.cash = cash
    m.step(30)
    return m


def _spots(gd, m: Match, side: int, n: int, tower: str) -> list[tuple[float, float]]:
    from bloonsim.engine.placement import can_place

    out: list[tuple[float, float]] = []
    for y in range(30, 300, 11):
        for x in range(25, 220, 13):
            if any((x - a) ** 2 + (y - b) ** 2 < 3600 for a, b in out):
                continue
            if can_place(m.state.sides[side], gd, "park", tower, float(x), float(y)).ok:
                out.append((float(x), float(y)))
                if len(out) == n:
                    return out
    raise AssertionError("no free spots")


def _run(m, r, plan: dict[int, list], ticks: int, every: int = 1) -> None:
    t0 = m.tick
    for dt, acts in sorted(plan.items()):
        for p, a in acts:
            m.submit(p, [a], at_tick=t0 + dt)
            r.submit(p, a, at_tick=t0 + dt)
    for _ in range(ticks // every):
        m.step(every)
        r.step(every)
        assert r.digest() == m.digest(), m.tick


def test_native_placement_and_flight_commands(gd, cfull, airset):
    """PlaceTower of Ace / Heli creates the list aircraft natively (fs_actions create_tower -> fs_aircraft
    air_spawn_list_aircraft); TowerCommand flight_mode / move_target / patrol / flight_path applied natively, with the
    Python rejections (mode not available, bad arguments after the patrol mode switch, unknown command, an aircraft
    id); digest-equal every tick, no Python tick."""
    from bloonsim.fast import Rollout
    from bloonsim.match.actions import PlaceTower, TowerCommand

    m = _idle(gd)
    r = Rollout(m.state, gd, require_native=True)
    a0, a1 = _spots(gd, m, 0, 2, "HeliPilot")
    b0, b1 = _spots(gd, m, 1, 2, "HeliPilot")
    n0 = len(m.state.action_results)
    nid = m.state.ids.next_id
    _run(m, r, {1: [(0, PlaceTower("HeliPilot", *a0)), (0, PlaceTower("MonkeyAce", *a1)),
                    (1, PlaceTower("MonkeyAce", *b0)), (1, PlaceTower("HeliPilot", *b1))]}, 120)
    heli0 = next(t.id for t in m.state.sides[0].towers.values() if t.type_name == "HeliPilot")
    ace0 = next(t.id for t in m.state.sides[0].towers.values() if t.type_name == "MonkeyAce")
    ace1 = next(t.id for t in m.state.sides[1].towers.values() if t.type_name == "MonkeyAce")
    heli1 = next(t.id for t in m.state.sides[1].towers.values() if t.type_name == "HeliPilot")
    plane0 = m.state.sides[0].towers[heli0].children[0]
    assert nid <= heli0 < plane0 and r.python_ticks == 0
    plan = {
        1: [(0, TowerCommand(heli0, "flight_mode", ("LockInPlace",))), (0, TowerCommand(heli0, "move_target", (50, 60))),
            (1, TowerCommand(heli1, "patrol", (20.0, 40.0, 200.0, 250.0))), (0, TowerCommand(ace0, "flight_path", (1,)))],
        60: [(0, TowerCommand(heli0, "flight_mode", ("Pursuit",))),  # not available at 0/0: invalid_argument
             (1, TowerCommand(heli1, "patrol", (1.0,))),  # args error after the mode switch
             (1, TowerCommand(ace1, "flight_path", ("2",))), (0, TowerCommand(ace0, "redeploy", ())),
             (0, TowerCommand(plane0, "flight_mode", ("Patrol",))), (0, TowerCommand(heli0, "flight_mode", ()))],
        200: [(0, TowerCommand(heli0, "flight_mode", ("FollowPlayer",))), (1, TowerCommand(heli1, "move_target", ("x",)))],
    }
    _run(m, r, plan, 900)
    assert r.python_ticks == 0
    got = [(type(a.action).__name__, a.accepted, a.reason.value if a.reason else None)
           for a in m.state.action_results[n0:]]
    assert got.count(("PlaceTower", True, None)) == 4, got
    assert ("TowerCommand", False, "invalid_argument") in got  # [redeploy] the Ace's redeploy without a drop point
    assert ("TowerCommand", False, "no_such_tower") in got
    assert sum(g == ("TowerCommand", True, None) for g in got) >= 5, got


def test_set_cursor_native(gd, cfull, airset):
    """SetCursor is applied natively (fs_aircraft air_set_cursor) and FollowPlayer Helis fly to each new cursor
    (match.apply_cursor in fs_match step_tick); digest-equal every tick, no Python tick."""
    from bloonsim.fast import Rollout
    from bloonsim.match.actions import PlaceTower, SetCursor

    m = _idle(gd)
    r = Rollout(m.state, gd, require_native=True)
    a0, = _spots(gd, m, 0, 1, "HeliPilot")
    b0, = _spots(gd, m, 1, 1, "HeliPilot")
    plan = {1: [(0, PlaceTower("HeliPilot", *a0)), (1, PlaceTower("HeliPilot", *b0))]}
    for k in range(6):
        plan[30 + 90 * k] = [(0, SetCursor(30.0 + 35.0 * k, 280.0 - 40.0 * k)), (1, SetCursor(200.0 - 30.0 * k, 50.0))]
    _run(m, r, plan, 600)
    assert r.python_ticks == 0
    assert m.state.players[1].cursor == r.state.players[1].cursor == (50.0, 50.0)


def test_aircraft_tower_upgrades_and_sales_native(gd, cfull, airset):
    """Upgrades of Ace / Heli carry the aircraft along (RNG copy, parent sequence, aircraft spec, weapon sync with
    detached darts: fs_aircraft air_on_parent_upgraded) and sales remove the aircraft with the tower
    (air_remove_children), natively; [package 2] the Heli 4/0 upgrade (Target movement) is native too. Digest-equal
    every tick."""
    from bloonsim.fast import Rollout
    from bloonsim.match.actions import PlaceTower, SellTower, UpgradeTower

    m = _idle(gd)
    r = Rollout(m.state, gd)
    a0, a1, a2 = _spots(gd, m, 0, 3, "HeliPilot")
    _run(m, r, {1: [(0, PlaceTower("HeliPilot", *a0)), (0, PlaceTower("MonkeyAce", *a1)),
                    (0, PlaceTower("HeliPilot", *a2))]}, 30)
    helis = [t.id for t in m.state.sides[0].towers.values() if t.type_name == "HeliPilot"]
    ace = next(t.id for t in m.state.sides[0].towers.values() if t.type_name == "MonkeyAce")
    heli, heli2 = helis
    plan = {1: [(0, UpgradeTower(heli, 0))], 40: [(0, UpgradeTower(heli, 0))], 80: [(0, UpgradeTower(ace, 0))],
            100: [(0, UpgradeTower(heli, 0)), (0, UpgradeTower(heli2, 1))], 140: [(0, UpgradeTower(ace, 0))],
            200: [(0, SellTower(ace))], 260: [(0, UpgradeTower(heli2, 1)), (0, SellTower(heli2))]}
    _run(m, r, plan, 400)
    assert r.python_ticks == 0, r.fallback_counts
    side = m.state.sides[0]
    assert side.towers[heli].upgrade_seq == (0, 0, 0) and ace not in side.towers and heli2 not in side.towers
    assert [t.kind for t in side.towers.values()] == ["tower", "aircraft"]
    # Heli 4/0 (Apache Dartship: Target movement, native since package 2) upgrades natively, missiles in flight
    _run(m, r, {1: [(0, UpgradeTower(heli, 0))]}, 120)
    assert r.python_ticks == 0, r.fallback_counts
    assert m.state.sides[0].towers[heli].upgrade_seq == (0, 0, 0, 0)


@pytest.mark.slow
def test_random_air_action_stream(gd, cfull, airset):
    """A seeded random stream on both fields (placements, upgrades along native paths, flight commands, cursors,
    sales, sends) over 3000 ticks, digest-equal every tick; only the sales of towers whose aircraft apply statuses
    (Heli x/3 Downdraft MoveToPath: the GoneTower the statuses read) run their tick on Python."""
    import random

    from bloonsim.fast import Rollout
    from bloonsim.match.actions import PlaceTower, SellTower, SendBloons, SetCursor, TowerCommand, UpgradeTower

    m = _idle(gd)
    r = Rollout(m.state, gd)
    rng = random.Random(3)
    spots = {p: _spots(gd, m, p, 4, "HeliPilot") for p in (0, 1)}
    t0 = m.tick
    plan: dict[int, list] = {}
    for p in (0, 1):
        for k, (x, y) in enumerate(spots[p]):
            plan.setdefault(1 + 7 * k, []).append((p, PlaceTower("HeliPilot" if k % 2 == 0 else "MonkeyAce", x, y)))
    m_ids: dict[int, list] = {}
    _run(m, r, plan, 60)
    for p in (0, 1):
        m_ids[p] = [(t.id, t.type_name) for t in m.state.sides[p].towers.values() if t.kind == "tower"]
    plan = {}
    for dt in range(5, 2900, 23):
        p = rng.randrange(2)
        tid, typ = rng.choice(m_ids[p])
        roll = rng.random()
        if roll < 0.25:
            # native paths only: Heli path 1 to 3 and path 2 to 3 (one of them <= 2); Ace path 1 to 2
            path = rng.randrange(2) if typ == "HeliPilot" else 0
            a = UpgradeTower(tid, path)
        elif roll < 0.55 and typ == "HeliPilot":
            mode = rng.choice(["FollowPlayer", "LockInPlace", "Patrol", "Pursuit"])
            a = rng.choice([TowerCommand(tid, "flight_mode", (mode,)),
                            TowerCommand(tid, "move_target", (rng.uniform(0, 240), rng.uniform(0, 320))),
                            TowerCommand(tid, "patrol", (rng.uniform(0, 240), rng.uniform(0, 320),
                                                         rng.uniform(0, 240), rng.uniform(0, 320)))])
        elif roll < 0.65 and typ == "MonkeyAce":
            a = TowerCommand(tid, "flight_path", (rng.randrange(1, 3),))
        elif roll < 0.85:
            a = SetCursor(rng.uniform(0, 240), rng.uniform(0, 320))
        elif roll < 0.9 and dt > 2000:
            a = SellTower(tid)
        else:
            a = SendBloons(rng.choice(["RedGroup1", "BlueGroup1", "GreenGroup1"]))
        plan.setdefault(dt, []).append((p, a))
    # upgrades past the native tiers would leave C++: keep the stream inside them
    seqs = {tid: [] for p in (0, 1) for tid, _ in m_ids[p]}
    typs = {tid: typ for p in (0, 1) for tid, typ in m_ids[p]}
    for dt in sorted(plan):
        keep = []
        for p, a in plan[dt]:
            if isinstance(a, UpgradeTower):
                s = seqs[a.tower_id] + [a.path]
                a1, a2 = s.count(0), s.count(1)
                lim = (3, 3) if typs[a.tower_id] == "HeliPilot" else (2, 0)
                if a1 > lim[0] or a2 > lim[1] or min(a1, a2) > 2:
                    continue
                seqs[a.tower_id] = s
            keep.append((p, a))
        plan[dt] = keep
    _run(m, r, plan, 3000)
    sells = sum(isinstance(a, SellTower) for acts in plan.values() for _, a in acts)
    assert r.python_ticks <= sells, r.fallback_counts
    assert all(w.kind == "action" and "SellTower" in w for w in r.fallback_counts), r.fallback_counts
    kinds = {type(x.action).__name__ for x in m.state.action_results if x.accepted}
    assert {"UpgradeTower", "TowerCommand", "SetCursor", "PlaceTower"} <= kinds, kinds


def compiling_sequences(gd, tower: str) -> list[tuple[int, ...]]:
    """Every legal upgrade sequence of ``tower`` whose tower spec and list-aircraft spec compile."""
    import itertools

    from bloonsim.fast import static

    out = []
    for a, b in gd.towers[tower].legal_combos or [(0, 0)]:
        for pos in itertools.combinations(range(a + b), b):
            s = tuple(1 if i in pos else 0 for i in range(a + b))
            try:
                static.compile_spec(gd, tower, s)
                static.compile_aircraft_spec(gd, tower, s)
            except static.SpecUnsupported:
                continue
            out.append(s)
    return out


def sweep_chunk_state(gd, tower: str, chunk, map_name: str, rnd: int, prelude: tuple[str, ...]):
    """Six sequences per field along the first route, rounds 18+ with sends, then the flight prelude (one Python
    tick)."""
    from bloonsim.engine.paths import side_routes
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state
    from bloonsim.unknowns import UnknownsConfig
    from tests.fast.zoos import SENDS, run_prelude

    cfg = MatchConfig(map_name=map_name, loadouts=(Loadout((tower,)),) * 2, seed=5, core="py")
    specs = []
    for side in cfg.map_sides:
        rr = side_routes(gd, map_name, side, UnknownsConfig().link_flag_underground_bit)
        rr = rr[min(rr)]
        n = len(rr.xs)
        out = []
        for k, seq in enumerate(chunk):
            j = int((k + 1) * (n - 1) / (len(chunk) + 1))
            j2 = min(j + 1, n - 1)
            dx, dy = float(rr.xs[j2] - rr.xs[j]), float(rr.ys[j2] - rr.ys[j])
            norm = max((dx * dx + dy * dy) ** 0.5, 1e-6)
            off = 22.0 if k % 2 == 0 else -22.0
            out.append(TowerSpec(tower, min(max(float(rr.xs[j]) - dy / norm * off, 5.0), 235.0),
                                 min(max(float(rr.ys[j]) + dx / norm * off, 5.0), 315.0), seq))
        specs.append(tuple(out))
    ms = build_state(Scenario(config=cfg, round=rnd, time_into_round=0.0, players=tuple(
        PlayerSpec(cash=0.0, income=250.0, lives=10**6, towers=specs[i]) for i in (0, 1)),
        incoming_sends=(SENDS, SENDS), trust_positions=True), gd)
    return run_prelude(gd, ms, prelude) if prelude else ms


@pytest.mark.slow
@pytest.mark.parametrize("tower", ["MonkeyAce", "HeliPilot"])
def test_native_every_upgrade_sequence(gd, cfull, airset, tower):
    """Every compiling upgrade sequence of Ace / Heli runs natively and stays digest-equal: six per field, five maps,
    flight preludes cycling (none, ace_path / pursuit, patrol, lock, cursor), 1200 ticks, digests every 5."""
    from bloonsim.fast import Rollout

    ok = compiling_sequences(gd, tower)
    assert len(ok) >= (91 if tower == "MonkeyAce" else 30), ok  # [package 3] every Ace sequence (TimerFire)
    maps = ("park", "mine", "interchange", "the_rift", "hydro_dam")
    preludes = ((), ("warm:60", "ace_path", "pursuit"), ("patrol",), ("lock",), ("cursor",))
    for ci in range(0, len(ok), 6):
        k = ci // 6
        chunk = ok[ci:ci + 6]
        ms = sweep_chunk_state(gd, tower, chunk, maps[k % 5], 18 + k % 15, preludes[k % 5])
        m = Match.from_state(ms, gd)
        ro = Rollout(m.state, gd, require_native=True)
        for _ in range(240):
            m.step(5)
            ro.step(5)
            assert ro.digest() == m.digest(), (tower, chunk, m.tick)
        assert ro.python_ticks == 0


def test_default_native_set():
    from bloonsim.fast import bridge, static

    assert static.PACKAGE6_TOWER_TYPES == {"MonkeyAce", "HeliPilot"}
    assert static.PACKAGE6_TOWER_TYPES <= bridge.NATIVE_TOWER_TYPES


def test_compile_verdicts(gd, cfull):
    """Which aircraft specs compile (static.compile_aircraft_spec / ensure_aircraft_spec)."""
    from bloonsim.fast.static import SpecUnsupported, compile_aircraft_spec

    def ok(t, seq):
        try:
            compile_aircraft_spec(gd, t, seq)
            return True
        except SpecUnsupported:
            return False

    # [package 2] the Target movement compiles: Ace 3/0 (Neva-Miss) and Heli 4/x (Apache) aircraft are native
    assert all(ok("MonkeyAce", s) for s in [(), (0,), (0, 0), (0, 0, 0), (0, 0, 0, 0)])
    # [package 3] TimerFire compiles: every Ace sequence (x/1+ bombs / Ground Zero) is native
    assert all(ok("MonkeyAce", s) for s in [(1,), (1, 1, 1), (1, 1, 1, 1), (0, 0, 1, 1), (1, 1, 1, 0, 0)])
    assert all(ok("HeliPilot", s) for s in [(), (0, 0, 0), (1, 1, 1), (0, 0, 0, 1, 1), (1, 1, 1, 0, 0), (0, 0, 0, 0)])
    # [C8-5] the x/4 Support Chinook (ChangeSubtaskEnabled, the lives crate, RedeployTower's report) compiles
    assert all(ok("HeliPilot", s) for s in [(1, 1, 1, 1), (1, 1, 1, 1, 0), (1, 1, 1, 1, 0, 0), (0, 1, 1, 1, 1, 0)])


# ---- [C8-5] Heli x/4 Support Chinook: ChangeSubtaskEnabled and the runtime disabled-task set ---------------------

def _chinook_sets(state) -> dict[int, object]:
    """aircraft id -> its Chinook slot's ``private["disabled_tasks"]`` (None = the spec's DisabledTasks)."""
    return {t.id: t.weapons[8].private.get("disabled_tasks") for s in state.sides for t in s.towers.values()
            if t.kind == "aircraft" and len(t.weapons) > 8 and t.weapons[8] is not None}


def test_chinook_zoo_every_tick(gd, cfull, airset):
    """The heli_chinook zoo (tests/fast/zoos.py) with its actions, digest-equal every tick for 420 ticks, no Python
    tick, and the behaviour happened on the C++ side (its exported state): the first fire drops a cash crate from the
    spec's set [1] and a lives crate from the planted runtime set [0]; player 0's collection flips [1] -> [0] and
    [0] -> [1] (+1750 cash and +50..75 lives each); player 1's sale with crates pending, its collection after the
    sale (no flip: the aircraft is gone), the re-bought Helis' fresh aircraft (no runtime set) and the path-1
    upgrade of a Chinook carrying its runtime set."""
    from bloonsim.fast import Rollout
    from tests.fast.zoos import get_zoo, zoo_actions, zoo_state

    z = get_zoo(gd, "heli_chinook")
    st = zoo_state(gd, z)
    t0 = st.tick
    start = _chinook_sets(st)
    p0 = {t.id for t in st.sides[0].towers.values() if t.kind == "aircraft"}
    p1 = {t.id for t in st.sides[1].towers.values() if t.kind == "aircraft"}
    m = Match.from_state(st, gd)
    r = Rollout(m.state, gd, require_native=True)
    assert r.is_native, r.fallback_counts
    acts = zoo_actions(z, t0, gd)
    for at, sa in acts:
        m.submit(sa.player, [sa.action], at_tick=at)
        r.submit(sa.player, sa.action, at_tick=at)
    seen: dict[int, dict[int, object]] = {}
    lives: dict[int, list[int]] = {}
    for k in range(1, 421):
        m.step(1)
        r.step(1)
        assert r.digest() == m.digest(), m.tick
        if k in (1, 61, 131, 241, 301):
            rs = r.state  # the C++ engine's export
            seen[k] = _chinook_sets(rs)
            lives[k] = [p.lives for p in rs.players]
            if k == 1:
                crates = [c for s in rs.sides for c in s.tasks.values() if getattr(c, "kind", None) == "collectable"]
                assert sorted({(c.value, c.lives > 0) for c in crates}) == [(0.0, True), (1750.0, False)]
                assert len(crates) == 12
    assert r.python_ticks == 0, r.fallback_counts
    assert sorted(map(str, start.values())) == ["None"] * 8 + ["[0]"] * 4
    # player 0 collected at +60: every runtime set flipped
    assert all(seen[61][i] == ([1] if start[i] == [0] else [0]) for i in p0)
    assert all(seen[61][i] == start[i] for i in p1)
    assert lives[61][0] >= 1000 + 2 * 50 and lives[61][1] == 1000
    # +131: player 0's 0/4 and player 1's 2/4 sold and bought back (fresh aircraft, no runtime set)
    fresh = set(seen[131]) - p0 - p1
    assert len(fresh) == 4 and all(seen[131][i] is None for i in fresh)
    # player 1 collected at +240: its surviving 0/4 flip to [0], its 1/4 back to [1]; the sold ones are gone
    kept1 = p1 & set(seen[241])
    assert len(kept1) == 4 and all(seen[241][i] == ([1] if start[i] == [0] else [0]) for i in kept1)
    assert lives[241][1] >= 1000 + 2 * 50
    # +300: the path-1 upgrades keep the aircraft and its runtime set (0/4 -> 1/4, 1/4 -> 2/4)
    assert all(seen[301][i] == seen[241][i] for i in kept1 | (p0 & set(seen[241])))
    ups = {t.id: t.upgrade_seq for s in r.state.sides for t in s.towers.values() if t.kind == "aircraft"}
    assert sum(len(ups[i]) == 5 for i in kept1) == 2 and sum(len(ups[i]) == 6 for i in kept1) == 2


def _ability_results(state, t0: int) -> list[tuple[int, int, int, bool, str | None]]:
    from bloonsim.match.actions import UseAbility

    return [(r.tick - t0, r.player, r.action.tower_id, bool(r.accepted), r.reason.value if r.reason else None)
            for r in state.action_results if isinstance(r.action, UseAbility)]


def test_chinook_ability_zoo_every_tick(gd, cfull, airset):
    """[sim-chinook-ability] The chinook_ability zoo: UseAbility on the parent Heli / Ace fires its aircraft's ability
    (docs/simulator/CHINOOK_ABILITY_2026-10-23.md), digest-equal every tick for 520 ticks with no Python tick, the
    same accept / reject pattern on both engines: a fresh aircraft's Vital Supplies and Ground Zero are ready, the
    planted 2/4 cooldown and a used ability are not, a sold Heli is no_such_tower, a re-bought one is ready again; the
    crate of every accepted Heli use is a 1,750 cash crate owned by the aircraft."""
    from bloonsim.fast import Rollout
    from tests.fast.zoos import get_zoo, zoo_actions, zoo_state

    z = get_zoo(gd, "chinook_ability")
    st = zoo_state(gd, z)
    t0 = st.tick
    heli = {p: sorted(t.id for t in st.sides[p].towers.values() if t.type_name == "HeliPilot") for p in (0, 1)}
    ace = {p: sorted(t.id for t in st.sides[p].towers.values() if t.type_name == "MonkeyAce") for p in (0, 1)}
    seq = {p: [t.upgrade_seq for t in sorted(st.sides[p].towers.values(), key=lambda t: t.id)
               if t.type_name == "HeliPilot"] for p in (0, 1)}
    m = Match.from_state(st, gd)
    r = Rollout(m.state, gd, require_native=True)
    assert r.is_native, r.fallback_counts
    for at, sa in zoo_actions(z, t0, gd):
        m.submit(sa.player, [sa.action], at_tick=at)
        r.submit(sa.player, sa.action, at_tick=at)
    crates_at_6 = None
    for k in range(1, 521):
        m.step(1)
        r.step(1)
        assert r.digest() == m.digest(), m.tick
        if k == 6:
            rs = r.state
            air = {t.id for s in rs.sides for t in s.towers.values() if t.kind == "aircraft"}
            crates_at_6 = [c for s in rs.sides for c in s.tasks.values() if getattr(c, "kind", None) == "collectable"]
            assert {c.owner_tower for c in crates_at_6} <= air
    assert r.python_ticks == 0, r.fallback_counts
    # 0/4 x 2 per field: one cash crate each at +5 (the 2/4s are still cooling down)
    assert sorted((c.value, c.lives) for c in crates_at_6) == [(1750.0, 0)] * 4
    res = _ability_results(m.state, t0)
    by = {(dt, tid): (ok, why) for dt, _p, tid, ok, why in res}
    for p in (0, 1):
        for tid, s in zip(heli[p], seq[p]):
            fresh = len(s) == 4
            assert by[(5, tid)] == ((True, None) if fresh else (False, "ability_not_ready"))
            assert by[(90, tid)] == (False, "ability_not_ready")
            if fresh and p == 0:
                assert by[(420, tid)] == (False, "no_such_tower")  # sold at +120
            else:
                assert by[(420, tid)] == ((False, "ability_not_ready") if fresh else (True, None))
        assert [by[(5, tid)] for tid in ace[p]] == [(True, None)] * 2  # Ground Zero on the Ace's aircraft
    rebought = [(dt, ok) for dt, p, tid, ok, why in res if dt == 146]
    assert rebought == [(146, True), (146, True)]
    # the C++ engine's own results agree
    assert _ability_results(r.state, t0) == [x for x in res if x[0] <= 520]


def test_chinook_placed_and_upgraded_native(gd, cfull, airset):
    """[C8-5] A Heli placed through PlaceTower and upgraded to 0/4 and on to 2/4 inside the run stays native (the
    x/3 -> x/4 UpgradeTower is no longer refused: the aircraft spec compiles, ``_attach_aircraft`` drops
    AircraftList); digest-equal every tick."""
    from bloonsim.fast import Rollout, bridge
    from bloonsim.match.actions import PlaceTower, UpgradeTower

    assert bridge.upgrade_native(gd, "HeliPilot", (1, 1, 1), 1)
    assert bridge.upgrade_native(gd, "HeliPilot", (1, 1, 1, 1, 0), 0)
    m = _idle(gd)
    r = Rollout(m.state, gd, require_native=True)
    a0, = _spots(gd, m, 0, 1, "HeliPilot")
    _run(m, r, {1: [(0, PlaceTower("HeliPilot", *a0))]}, 10)
    heli = next(t.id for t in m.state.sides[0].towers.values() if t.type_name == "HeliPilot")
    _run(m, r, {1 + 5 * k: [(0, UpgradeTower(heli, path))] for k, path in enumerate((1, 1, 1, 1, 0, 0))}, 240)
    assert r.python_ticks == 0, r.fallback_counts
    side = r.state.sides[0]
    assert side.towers[heli].upgrade_seq == (1, 1, 1, 1, 0, 0)
    plane = side.towers[side.towers[heli].children[0]]
    assert plane.weapons[8] is not None and plane.weapons[8].private.get("disabled_tasks") is None
