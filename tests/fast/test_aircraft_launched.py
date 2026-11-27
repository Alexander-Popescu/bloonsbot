"""Package 6+: LaunchAircraft planes in the C++ engine (bloonsim/cpp/full/fs_aircraft.cpp).  [perf]

Phoenix (Apprentice x/4 ability: PathOrigin centre, unit circle path, Duration removal), Supply Drop (Sniper x/4
ability: custom path from two user-tower draws per node, RandomFire crates, TerminateAtEndOfPath), Aircraft Carrier
(Buccaneer 4/x: curve flight to the parent mode's target, MaxAircraft, removal without a target), the RedeployTower flight
mode, and the GoneTower a removal leaves to statuses and projectiles (one Bloons::gone entry shared by both, so sales of
status-applying aircraft towers are native). A ``Rollout`` stays digest-equal to the Python engine every tick.
"""

from __future__ import annotations

import pytest

from bloonsim.match.match import Match

LAUNCH_ZOOS = ["phoenix", "supply_drop", "carrier"]


@pytest.fixture(scope="module")
def cfull():
    from bloonsim import fast

    if not fast.available():
        pytest.skip("bloonsim._cfull is not built (python tools/build_core.py)")
    return fast.lib


@pytest.fixture
def airset(monkeypatch):
    """The default native tower set whatever the environment says; strictness off by default."""
    from bloonsim import fast
    from bloonsim.fast import bridge

    monkeypatch.delenv(bridge.NATIVE_TOWERS_ENV, raising=False)
    monkeypatch.delenv(fast.REQUIRE_NATIVE_ENV, raising=False)
    return bridge


def _zoo_pair(gd, name: str, mutate=None, **override):
    from bloonsim.fast import Rollout
    from tests.fast.zoos import get_zoo, zoo_state

    st = zoo_state(gd, get_zoo(gd, name, **override))
    if mutate is not None:
        mutate(st)
    m = Match.from_state(st, gd)
    r = Rollout(m.state, gd, require_native=True)
    assert r.is_native, r.fallback_counts
    return m, r


def _lockstep(m, r, ticks: int, every: int) -> None:
    for _ in range(ticks // every):
        m.step(every)
        r.step(every)
        assert r.digest() == m.digest(), m.tick
    assert r.python_ticks == 0, r.fallback_counts


def _planes(state, type_name: str) -> list:
    return [t for s in state.sides for t in s.towers.values() if t.kind == "aircraft" and t.type_name == type_name]


@pytest.mark.parametrize("name", LAUNCH_ZOOS)
def test_launch_zoo_digest_equal(gd, cfull, airset, name):
    """Each launch zoo: 600 ticks, digests every 10, no Python tick (the launches happen natively)."""
    m, r = _zoo_pair(gd, name)
    _lockstep(m, r, 600, 10)


@pytest.mark.slow
@pytest.mark.parametrize("name", LAUNCH_ZOOS)
def test_launch_zoo_every_tick(gd, cfull, airset, name):
    """Each launch zoo over its whole length (Phoenix 1800 ticks: its 23 s Duration ends), digests every tick."""
    from tests.fast.zoos import get_zoo

    m, r = _zoo_pair(gd, name)
    _lockstep(m, r, get_zoo(gd, name).ticks, 1)


def test_launched_flight_exercised(gd, cfull, airset):
    """The zoos really launch and remove: Phoenix on its circle with lifetime_left, gone after 23 s; Supply Drop
    planes on their custom paths, gone at the end of the path; carriers in curve flight (MaxAircraft 3 per tower)."""
    from bloonsim.engine import aircraft as air

    m, r = _zoo_pair(gd, "phoenix")
    r.step(30)
    ph = _planes(r.state, "PhoenixPlane")
    assert len(ph) == 8 and all(p.flags["launched"] is True and type(p.lifetime_left) is float for p in ph)
    assert all(air.state(p).centre == (120.0, 160.0) and air.state(p).path_index == 2 for p in ph)
    r.step(1400)
    assert not _planes(r.state, "PhoenixPlane") and r.python_ticks == 0
    m, r = _zoo_pair(gd, "supply_drop")
    r.step(5)
    sd = _planes(r.state, "SupplyDropPlane")
    assert sd and all(air.state(p).custom_path is not None for p in sd)
    r.step(400)
    assert not _planes(r.state, "SupplyDropPlane") and r.python_ticks == 0
    m, r = _zoo_pair(gd, "carrier")
    r.step(120)
    cv = _planes(r.state, "AircraftCarrier")
    assert cv and all(air.state(p).use_target_path and len(air.state(p).curves) == 2 for p in cv)
    for s in r.state.sides:
        for t in s.towers.values():
            if t.type_name == "MonkeyBuccaneer":
                assert sum(s.towers[c].kind == "aircraft" for c in t.children) <= 3


@pytest.mark.parametrize("name,ticks", [("phoenix", 60), ("supply_drop", 40), ("carrier", 150)])
def test_launched_round_trip(gd, cfull, airset, name, ticks):
    """A launched plane's AirState (curves, custom path), flags (launched, in Python's key order) and lifetime survive
    a C++ import / export unchanged."""
    from bloonsim.fast import bridge
    from bloonsim.match.snapshot import state_digest
    from tests.fast.zoos import get_zoo, zoo_state

    m = Match.from_state(zoo_state(gd, get_zoo(gd, name)), gd)
    m.step(ticks)
    ms = m.state
    sim = bridge.to_sim(ms, gd)
    out = bridge.template_like(ms)
    bridge.export_into(sim, out)
    assert state_digest(out) == state_digest(ms)
    planes = [t for t in out.sides[0].towers.values() if t.kind == "aircraft"]
    assert planes
    for t in planes:
        assert list(t.flags) == list(ms.sides[0].towers[t.id].flags)


def test_sales_share_the_gone_tower(gd, cfull, airset):
    """Sales of Heli x/3, Ace 4/0 and Buccaneer 4/0 towers while their aircraft's statuses (MultiLayerDamage) are
    live: one GoneTower per removal shared by the statuses and the surviving projectiles (fs_actions remove_tower,
    fs_io import / export by identity, fs_status do_status_task), natively, digest-equal every tick."""
    from bloonsim.match.actions import SellTower

    m, r = _zoo_pair(gd, "air_sale")
    sold: set[int] = set()
    gone_status = gone_proj = 0
    for _ in range(600):
        for p, s in enumerate(m.state.sides):
            for sts in s.bloons.statuses.values():
                for x in sts.values():
                    src = s.towers.get(x.source_tower) if x.source_tower is not None else None
                    if src is not None and src.kind == "aircraft" and src.parent_id not in sold:
                        sold.add(src.parent_id)
                        m.submit(p, [SellTower(src.parent_id)], at_tick=m.tick)
                        r.submit(p, SellTower(src.parent_id), at_tick=m.tick)
        m.step(1)
        r.step(1)
        assert r.digest() == m.digest(), m.tick
        for s in m.state.sides:
            gone_proj += sum("gone_tower" in (getattr(k, "private", None) or {})
                             for k in list(s.tasks.values()) + list(s.pending_tasks))
            gone_status += sum("gone_tower" in x.params for sts in s.bloons.statuses.values() for x in sts.values())
    assert r.python_ticks == 0, r.fallback_counts
    assert len(sold) >= 4 and gone_status > 0 and gone_proj > 0


def test_supply_drop_sale_with_pending_randomfire(gd, cfull, airset):
    """A Sniper x/4 sold while its Supply Drop plane's RandomFire is pending: the RandomFire keeps the removed plane as
    its user tower ([package 3] ColTask::user_tower, carried natively since the merge), digest-equal every tick with
    no Python tick."""
    from bloonsim.match.actions import SellTower

    m, r = _zoo_pair(gd, "supply_drop")
    m.step(10)
    r.step(10)
    sn = next(t.id for t in m.state.sides[0].towers.values() if t.type_name == "SniperMonkey" and t.children)
    m.submit(0, [SellTower(sn)], at_tick=m.tick)
    r.submit(0, SellTower(sn), at_tick=m.tick)
    plane_user = 0
    for _ in range(300):
        m.step(1)
        r.step(1)
        assert r.digest() == m.digest(), m.tick
        plane_user += sum(getattr(getattr(k, "user_tower", None), "kind", None) == "aircraft"
                          for s in r.state.sides for k in list(s.tasks.values()) + list(s.pending_tasks))
    assert r.python_ticks == 0, r.fallback_counts
    assert plane_user > 0


def test_redeploy_flight_mode_native(gd, cfull, airset):
    """The RedeployTower flight mode set in the state with no carried tower (id 0): the flight hovers (avoidance and a
    zero generic move, UpdateMotion 0x10029e9c6), natively and digest-equal; [redeploy] the mode is ported, so nothing
    is reported unimplemented."""
    from bloonsim.engine import aircraft as air

    def to_redeploy(st):
        for s in st.sides:
            for t in s.towers.values():
                a = air.state(t)
                if a is not None:
                    a.mode = air.REDEPLOY
                    break

    m, r = _zoo_pair(gd, "heli", mutate=to_redeploy)
    _lockstep(m, r, 300, 1)
    assert "aircraft:RedeployTower" not in m.state.reported.get("unimplemented", set())
    assert "aircraft:RedeployTower" not in r.state.reported.get("unimplemented", set())
    assert any(air.state(t) is not None and air.state(t).mode == air.REDEPLOY for t in m.state.sides[0].towers.values())


def test_compile_verdicts_6p(gd, cfull):
    """LaunchAircraft compiles (Apprentice x/4, Sniper x/4, Buccaneer 4/x); Heli x/4's Redeploy task compiles and,
    [sim-heli-chinook] with VitalSupplies' ChangeSubtaskEnabled, so does the whole x/4 aircraft."""
    from bloonsim.fast import bridge
    from bloonsim.fast.static import compile_aircraft_spec

    for t, seq in [("MonkeyApprentice", (1, 1, 1, 1)), ("MonkeyApprentice", (1, 1, 1, 1, 0)),
                   ("SniperMonkey", (1, 1, 1, 1)), ("MonkeyBuccaneer", (0, 0, 0, 0)),
                   ("MonkeyBuccaneer", (0, 0, 0, 0, 1, 1))]:
        assert bridge.spec_reason(gd, t, seq) is None, (t, seq)
    assert compile_aircraft_spec(gd, "HeliPilot", (1, 1, 1, 1))["weapons"][8] is not None
