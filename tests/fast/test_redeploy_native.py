"""[redeploy] The Heli Pilot x/4 Support Chinook's RedeployTower flight in both engines (engine.aircraft
_redeploy_motion / redeploy, fs_aircraft.cpp redeploy_motion / air_tower_command), digest-equal every tick with no
Python tick: a pick-up and drop (the carried tower disabled and left standing until the drop, the drop area's mask
modifier refusing a placement there), a drop point blocked before the pick-up (the flight gives up), the Heli sold while
carrying (the tower is set down at the drop point), and the carried tower sold while carried (the modifier stays).
"""

from __future__ import annotations

import pytest

from bloonsim.match.config import Loadout, MatchConfig
from bloonsim.match.match import Match


@pytest.fixture(scope="module")
def cfull():
    from bloonsim import fast

    if not fast.available():
        pytest.skip("bloonsim._cfull is not built (python tools/build_core.py)")
    return fast.lib


def _spots(gd, m, n: int, tower: str, gap: float, avoid=()) -> list[tuple[float, float]]:
    from bloonsim.engine.placement import can_place

    out: list[tuple[float, float]] = []
    for y in range(25, 305, 7):
        for x in range(20, 225, 7):
            if any((x - a) ** 2 + (y - b) ** 2 < gap ** 2 for a, b in out) or \
                    any((x - a) ** 2 + (y - b) ** 2 < 50 ** 2 for a, b in avoid):
                continue
            if can_place(m.state.sides[0], gd, "park", tower, float(x), float(y)).ok:
                out.append((float(x), float(y)))
                if len(out) == n:
                    return out
    raise AssertionError(f"{len(out)} free spots")


def test_redeploy_two_engines_every_tick(gd, cfull, monkeypatch):
    from bloonsim import fast
    from bloonsim.engine import aircraft as air
    from bloonsim.engine.placement import can_place
    from bloonsim.fast import Rollout, bridge, static
    from bloonsim.match.actions import PlaceTower, SellTower, TowerCommand, UpgradeTower

    monkeypatch.delenv(bridge.NATIVE_TOWERS_ENV, raising=False)
    monkeypatch.delenv(fast.REQUIRE_NATIVE_ENV, raising=False)
    monkeypatch.setattr(bridge, "NATIVE_TOWER_TYPES", bridge.NATIVE_TOWER_TYPES | static.PACKAGE6_TOWER_TYPES)
    m = Match.new(MatchConfig(map_name="park", loadouts=(Loadout(("HeliPilot", "DartMonkey", "MonkeyAce")),) * 2,
                              seed=11, max_round=40, core="py"), gd)
    for p in m.state.players:
        p.lives = 10 ** 6
        p.cash = 1000000.0
    m.step(30)
    r = Rollout(m.state, gd, require_native=True)
    helis_at = _spots(gd, m, 4, "HeliPilot", 40.0)
    sp = _spots(gd, m, 8, "DartMonkey", 24.0, helis_at)
    darts_at, drops = sp[0:4], sp[4:8]
    t0 = m.tick

    def submit(dt: int, a) -> None:
        m.submit(0, [a], at_tick=t0 + dt)
        r.submit(0, a, at_tick=t0 + dt)

    def step() -> None:
        m.step(1)
        r.step(1)
        assert r.digest() == m.digest(), m.tick

    for k in range(4):
        submit(1, PlaceTower("HeliPilot", *helis_at[k]))
        submit(1, PlaceTower("DartMonkey", *darts_at[k]))
    for _ in range(3):
        step()
    side = m.state.sides[0]
    helis = [t.id for t in side.towers.values() if t.type_name == "HeliPilot"]
    darts = [t.id for t in side.towers.values() if t.type_name == "DartMonkey"]
    assert len(helis) == 4 and len(darts) == 4
    for k, h in enumerate(helis):
        for j in range(4):
            submit(5 + 5 * j, UpgradeTower(h, 1))  # 0/4 Support Chinook
    while m.tick < t0 + 30:
        step()
    for k in range(4):
        submit(31, TowerCommand(helis[k], "redeploy", drops[k], target_tower_id=darts[k]))
    submit(31, TowerCommand(helis[0], "redeploy", drops[0], target_tower_id=helis[1]))  # cooldown: not ready
    submit(33, PlaceTower("DartMonkey", *drops[1]))  # blocks the second drop point before the pick-up
    planes = [side.towers[h].children[0] for h in helis]
    start = {d: (side.towers[d].x, side.towers[d].y) for d in darts}
    seen: dict[str, int] = {}
    for _ in range(1200):
        step()
        s = m.state.sides[0]
        st = [air.state(s.towers[p]) if p in s.towers else None for p in planes]
        if st[0] is not None and st[0].carrying and "carry0" not in seen:
            seen["carry0"] = m.tick
            assert not s.towers[darts[0]].enabled and (s.towers[darts[0]].x, s.towers[darts[0]].y) == start[darts[0]]
            assert can_place(s, gd, "park", "DartMonkey", *drops[0]).reason == "mask"  # the drop area modifier
            submit(m.tick - t0 + 1, PlaceTower("DartMonkey", *drops[0]))  # inside the drop area: refused
        if st[0] is not None and "carry0" in seen and not st[0].carrying and "drop0" not in seen:
            seen["drop0"] = m.tick
        if st[1] is not None and "fail1" not in seen and m.tick > t0 + 33 and st[1].mode != air.REDEPLOY:
            seen["fail1"] = m.tick
        if st[2] is not None and st[2].carrying and "sell2" not in seen:
            seen["sell2"] = m.tick
            submit(m.tick - t0 + 1, SellTower(helis[2]))
        if st[3] is not None and st[3].carrying and "sell3" not in seen:
            seen["sell3"] = m.tick
            submit(m.tick - t0 + 1, SellTower(darts[3]))
    assert r.python_ticks == 0, r.fallback_counts
    s = m.state.sides[0]
    print("\nredeploy ticks:", {k: v - t0 for k, v in seen.items()})
    for k, d in enumerate(darts):
        t = s.towers.get(d)
        print(f"dart {k}: {start[d]} -> {None if t is None else (t.x, t.y)} (drop {drops[k]})")
    print("mask modifiers left:", s.mask_mods)
    assert set(seen) == {"carry0", "drop0", "fail1", "sell2", "sell3"}, seen
    d0, d1, d2 = (s.towers[d] for d in darts[:3])
    assert (d0.x, d0.y) == drops[0] and d0.enabled and d0.flags["can_upgrade"] is True
    assert (d1.x, d1.y) == start[darts[1]] and d1.enabled and d1.flags["can_upgrade"] is True
    assert (d2.x, d2.y) == drops[2] and d2.enabled and helis[2] not in s.towers
    assert darts[3] not in s.towers and [m_[1:3] for m_ in s.mask_mods] == [drops[3]]
    assert air.state(s.towers[planes[0]]).mode == air.FOLLOW_PLAYER
    res = [(type(x.action).__name__, x.accepted, x.reason.value if x.reason else None)
           for x in m.state.action_results if x.tick > t0 + 30]
    print("results:", res)
    assert res.count(("TowerCommand", True, None)) == 4, res
    assert ("TowerCommand", False, "ability_not_ready") in res and ("PlaceTower", False, "invalid_placement") in res
    assert [(type(x.action).__name__, x.accepted) for x in r.state.action_results if x.tick > t0 + 30] == \
        [(a, ok) for a, ok, _w in res]
