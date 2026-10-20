"""[C3] Native tower actions (bloonsim/cpp/full/fs_actions.cpp) and native stop conditions: a Rollout never leaves
the C++ engine for PlaceTower / UpgradeTower / SellTower / SetTargeting / SetAimPoint / UseAbility / TowerCommand and
stays digest-equal to the Python engine (state_digest hashes the events and the action results too).  [perf]
"""

from __future__ import annotations

from pathlib import Path

import pytest

from bloonsim.match.config import Loadout, MatchConfig
from bloonsim.match.match import Match

NATIVE_EASY = Path(__file__).resolve().parent / "data" / "native_easy.json"
LOADOUT0 = ("DartMonkey", "TackTower", "SuperMonkey")
LOADOUT1 = ("DartlingGun", "DartMonkey", "TackTower")


@pytest.fixture(scope="module")
def cfull():
    from bloonsim import fast

    if not fast.available():
        pytest.skip("bloonsim._cfull is not built (python tools/build_core.py)")
    return fast.lib


@pytest.fixture
def wave1(monkeypatch):
    """The wave-1 native tower set, whatever the environment says; strictness off by default."""
    from bloonsim import fast
    from bloonsim.fast import bridge, static

    monkeypatch.delenv(bridge.NATIVE_TOWERS_ENV, raising=False)
    monkeypatch.delenv(fast.REQUIRE_NATIVE_ENV, raising=False)
    monkeypatch.setattr(bridge, "NATIVE_TOWER_TYPES", static.WAVE1_TOWER_TYPES)
    return bridge


# ---------------------------------------------------------------------------------------------------------------
# a scripted match on a native-only loadout
# ---------------------------------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def recorded(gd):
    """native_easy vs native_easy on mine, recorded on the Python engine (decisions every 6 ticks), 12,000 ticks,
    digests every 60."""
    from bloonsim.match.runner import PlayerSlot, drive, start_players
    from bloonsim.players.scripted import ScriptedPlayer, load_strategy

    s = load_strategy(NATIVE_EASY)
    cfg = MatchConfig(map_name="mine", loadouts=(Loadout(tuple(s.towers)),) * 2, seed=13, core="py")
    m = Match.new(cfg, gd, digest_every=60)
    slots = (PlayerSlot(ScriptedPlayer(s, gd=gd), decision_period_ticks=6),
             PlayerSlot(ScriptedPlayer(s, gd=gd), decision_period_ticks=6))
    start_players(m, slots)
    while m.result is None and m.tick < 12000:
        drive(m, slots, min(600, 12000 - m.tick))
    return cfg, m


def test_scripted_native_match_never_leaves_cpp(gd, cfull, wave1, recorded):
    """The recorded action log replayed on a strict Rollout: 12,000 ticks, no Python tick, digests equal every 60."""
    from bloonsim.fast import Rollout
    from bloonsim.match.match import new_state

    cfg, m = recorded
    r = Rollout(new_state(cfg, gd), gd, require_native=True)
    log = list(m.action_log)
    i = 0
    checks = 0
    while r.tick < m.tick:
        while i < len(log) and log[i][0] == r.tick:
            sa = log[i][1]
            got = r.submit(sa.player, sa.action, at_tick=sa.tick)
            assert got.seq == sa.seq
            i += 1
        nxt = min([m.tick, (r.tick // 60 + 1) * 60] + ([log[i][0]] if i < len(log) else []))
        r.step(nxt - r.tick)
        if r.tick in m.digests:
            assert r.digest() == m.digests[r.tick], r.tick
            checks += 1
    assert r.tick == m.tick >= 10000 and checks >= 160
    assert r.python_ticks == 0 and r.is_native
    res = m.state.action_results
    kinds = {type(a.action).__name__ for a in res if a.accepted}
    assert {"PlaceTower", "UpgradeTower", "SendBloons"} <= kinds, kinds
    assert sum(type(a.action).__name__ == "UpgradeTower" and a.accepted for a in res) >= 10
    assert r.state.action_results == res and r.state.events.events == m.state.events.events


# ---------------------------------------------------------------------------------------------------------------
# every rejection reason, applied natively
# ---------------------------------------------------------------------------------------------------------------

def _idle(gd, cash: float = 100000.0) -> Match:
    m = Match.new(MatchConfig(map_name="park", loadouts=(Loadout(LOADOUT0), Loadout(LOADOUT1)), seed=7, max_round=40,
                              core="py"), gd)
    for p in m.state.players:
        p.lives = 10 ** 6
        p.cash = cash
    m.step(30)
    return m


def _pair(gd, wave1, *, strict: bool = True, cash: float = 100000.0):
    from bloonsim.fast import Rollout

    m = _idle(gd, cash)
    r = Rollout(m.state, gd, require_native=strict)
    assert r.is_native
    return m, r


def _run(m, r, plan: dict[int, list], ticks: int, every: int = 1) -> None:
    """Submit ``plan`` (offset -> [(player, action)]) to both engines, run ``ticks`` comparing digests."""
    t0 = m.tick
    for dt, acts in sorted(plan.items()):
        for p, a in acts:
            m.submit(p, [a], at_tick=t0 + dt)
            r.submit(p, a, at_tick=t0 + dt)
    for _ in range(ticks // every):
        m.step(every)
        r.step(every)
        assert r.digest() == m.digest(), m.tick


def _spots(gd, m: Match, side: int, n: int, want: str = "", tower: str = "SuperMonkey") -> list[tuple[float, float]]:
    """``n`` spots of the side where ``engine.placement.can_place`` of ``tower`` gives ``want`` ("" = ok, "mask"),
    40 px apart, scanning a fixed grid (test setup on the Python reference state)."""
    from bloonsim.engine.placement import can_place

    out: list[tuple[float, float]] = []
    for y in range(20, 310, 7):
        for x in range(20, 225, 9):
            if any((x - a) ** 2 + (y - b) ** 2 < 1600 for a, b in out):
                continue
            chk = can_place(m.state.sides[side], gd, "park", tower, float(x), float(y))
            if (chk.reason if not chk.ok else "") == want:
                out.append((float(x), float(y)))
                if len(out) == n:
                    return out
    raise AssertionError(f"no {want or 'free'} spots")


def _reasons(ms, start: int) -> list[tuple[str, bool, str | None]]:
    return [(type(a.action).__name__, a.accepted, a.reason.value if a.reason else None)
            for a in ms.action_results[start:]]


def test_place_rejections(gd, cfull, wave1):
    """not_in_loadout (a non-native type, an unknown name), insufficient_cash, invalid_placement (overlap, mask,
    bounds); accepted placements of every native loadout type (Dartling: ManualPassive default target)."""
    from bloonsim.match.actions import PlaceTower

    m, r = _pair(gd, wave1)
    n0 = len(m.state.action_results)
    a0, a1, a2 = _spots(gd, m, 0, 3)
    b0, = _spots(gd, m, 1, 1)
    path_pt, = _spots(gd, m, 0, 1, want="mask", tower="DartMonkey")
    plan = {
        1: [(0, PlaceTower("DartMonkey", *a0)), (0, PlaceTower("TackTower", *a0)),  # the second overlaps
            (0, PlaceTower("NinjaMonkey", *a1)), (0, PlaceTower("NoSuchTower", *a1)),
            (1, PlaceTower("DartlingGun", *b0))],
        5: [(0, PlaceTower("SuperMonkey", *a1)), (0, PlaceTower("DartMonkey", -30.0, 50.0)),
            (0, PlaceTower("DartMonkey", *path_pt)), (0, PlaceTower("TackTower", *a2))],
    }
    _run(m, r, plan, 40)
    got = _reasons(m.state, n0)
    assert ("PlaceTower", False, "not_in_loadout") in got
    assert sum(g == ("PlaceTower", False, "invalid_placement") for g in got) >= 2, got
    assert sum(g == ("PlaceTower", True, None) for g in got) >= 4, got
    whys = {a.info.get("why") for a in m.state.action_results[n0:] if a.reason and a.reason.value == "invalid_placement"}
    assert whys == {"overlap", "mask", "bounds"}, whys
    assert [a.info.get("blocking_tower") for a in m.state.action_results[n0:]
            if a.info.get("why") == "overlap"] == [min(m.state.sides[0].towers)]
    assert r.python_ticks == 0
    # insufficient cash: a poor player 1
    m2, r2 = _pair(gd, wave1, cash=100.0)
    n0 = len(m2.state.action_results)
    _run(m2, r2, {1: [(1, PlaceTower("DartlingGun", *b0)), (1, PlaceTower("DartMonkey", *b0))]}, 10)
    got = _reasons(m2.state, n0)
    assert got == [("PlaceTower", False, "insufficient_cash")] * 2, got
    assert m2.state.action_results[-1].info == r2.state.action_results[-1].info == {"cost": 200.0}


def test_upgrade_sell_target_rejections(gd, cfull, wave1):
    """UpgradeTower (accepted up to 4/0 and 3/2, max_tier, illegal_crosspath, no_such_tower, not_owner,
    invalid_argument, unsupported rng_state, a sold tower), SellTower (live projectiles: TerminateOnTowerRemoved /
    GoneTower), SetTargeting (changed, invalid_target_mode), SetAimPoint, UseAbility (no_ability), TowerCommand
    (unsupported + the unimplemented report), all native."""
    from bloonsim.match.actions import (PlaceTower, SellTower, SendBloons, SetAimPoint, SetTargeting, TowerCommand,
                                        UpgradeTower, UseAbility)

    m, r = _pair(gd, wave1)
    a0, a1, a2 = _spots(gd, m, 0, 3)
    b0, = _spots(gd, m, 1, 1)
    _run(m, r, {1: [(0, PlaceTower("DartMonkey", *a0)), (0, PlaceTower("DartMonkey", *a1)),
                    (0, PlaceTower("TackTower", *a2)), (1, PlaceTower("DartlingGun", *b0)),
                    (1, SendBloons("RedGroup1")), (0, SendBloons("RedGroup1"))]}, 5)
    d1, d2, tack = sorted(m.state.sides[0].towers)
    dl, = m.state.sides[1].towers
    n0 = len(m.state.action_results)
    up = UpgradeTower
    plan = {
        2: [(0, up(d1, 0)), (0, up(d1, 0)), (0, up(d1, 0)), (0, up(d1, 0)), (0, up(d1, 0)),  # 4/0 then max_tier
            (0, up(d2, 0)), (0, up(d2, 0)), (0, up(d2, 0)), (0, up(d2, 1)), (0, up(d2, 1)), (0, up(d2, 1)),  # 3/3
            (0, up(9999, 0)), (0, up(dl, 0)), (0, up(tack, 2)), (0, UpgradeTower(tack, 0, rng_state=5))],
        20: [(0, SetTargeting(d1, "Strong")), (0, SetTargeting(tack, "First")), (0, SetTargeting(d2, "Bogus")),
             (1, SetAimPoint(dl, 40.0, 60.0)), (0, UseAbility(d1)), (0, TowerCommand(d1, "flight_mode", ("Patrol",))),
             (0, TowerCommand(d2, "flight_mode", ("Patrol",)))],
        200: [(0, SellTower(d2)), (0, UpgradeTower(d2, 0)), (0, SetTargeting(d2, "Last")), (0, SellTower(dl)),
              (1, SellTower(dl))],
        201: [(0, SellTower(d2))],
    }
    _run(m, r, plan, 260)
    got = _reasons(m.state, n0)
    want = [("UpgradeTower", True, None)] * 4 + [("UpgradeTower", False, "max_tier")] + \
        [("UpgradeTower", True, None)] * 5 + [("UpgradeTower", False, "illegal_crosspath"),
                                              ("UpgradeTower", False, "no_such_tower"),
                                              ("UpgradeTower", False, "not_owner"),
                                              ("UpgradeTower", False, "invalid_argument"),
                                              ("UpgradeTower", False, "unsupported")]
    assert got[:len(want)] == want, got
    rest = got[len(want):]
    assert rest[:3] == [("SetTargeting", True, None), ("SetTargeting", False, "invalid_target_mode"),
                        ("SetTargeting", False, "invalid_target_mode")], rest
    assert ("SetAimPoint", True, None) in rest and ("UseAbility", False, "no_ability") in rest
    assert rest.count(("TowerCommand", False, "unsupported")) == 2
    assert ("SellTower", True, None) in rest and ("SellTower", False, "not_owner") in rest
    assert rest[-1] == ("SellTower", False, "no_such_tower")
    assert d2 not in m.state.sides[0].towers and dl not in m.state.sides[1].towers
    assert "TowerCommand:flight_mode" in m.state.reported.get("unimplemented", set())
    assert r.python_ticks == 0


def test_temple_crosspath_upgrade_native(gd, cfull, wave1):
    """[package 3] The Temple upgrade (Super 3/0 -> 4/0: Sacrifice) is native; [C8-1] so is the crosspath upgrade of a
    Temple whose sacrifice removed weapon slots (``flags["removed_slots"]``, 4/0 -> 4/1 -> 4/2): the removed slots stay
    None (towers._sync_weapons, fs_actions.cpp apply_upgrade). Zoo ``temple_crosspath`` (three Dart 2/2 victims in
    range, round 30, interchange) on a strict Rollout, digest-equal every tick, zero Python ticks."""
    from bloonsim.fast import Rollout
    from bloonsim.match.match import Match

    from .zoos import get_zoo, zoo_actions, zoo_state

    zoo = get_zoo(gd, "temple_crosspath")
    st = zoo_state(gd, zoo)
    m = Match.from_state(st, gd)
    r = Rollout(st, gd, require_native=True)
    supers = {p: [t.id for t in st.sides[p].towers.values() if t.type_name == "SuperMonkey"] for p in (0, 1)}
    n_towers = {p: len(st.sides[p].towers) for p in (0, 1)}
    n0 = len(m.state.action_results)
    removed_after_temple = {}
    for at, sa in zoo_actions(zoo, m.tick, gd):
        m.submit(sa.player, [sa.action], at_tick=at)
        r.submit(sa.player, sa.action, at_tick=at)
    t0 = m.tick
    while m.tick < t0 + zoo.ticks:
        m.step(1)
        r.step(1)
        assert r.digest() == m.digest(), m.tick
        if m.tick == t0 + 149:  # the sacrifice animation is over, the crosspath upgrades are still due
            removed_after_temple = {p: tuple(m.state.sides[p].towers[supers[p][0]].flags.get("removed_slots") or ())
                                    for p in (0, 1)}
    assert r.python_ticks == 0 and r.is_native
    res = m.state.action_results[n0:]
    assert [(type(a.action).__name__, a.accepted) for a in res] == [("UpgradeTower", True)] * 6, res
    for p in (0, 1):
        s = m.state.sides[p]
        tid, = supers[p]
        t = s.towers[tid]
        removed = tuple(t.flags.get("removed_slots") or ())
        assert tuple(t.upgrade_seq) == (0, 0, 0, 0, 1, 1)
        assert removed and removed == removed_after_temple[p] and min(removed) >= 9, removed
        assert all(t.weapons[i] is None for i in removed if i < len(t.weapons))
        assert t.weapons[7] is not None and t.weapons[7].private.get("fire_modifiers")
        assert len(s.towers) < n_towers[p]  # victims sacrificed
        ct = r.state.sides[p].towers[tid]
        assert all(ct.weapons[i] is None for i in removed if i < len(ct.weapons))


def test_round_sell_price_modifier_is_zero_in_the_data(gd):
    """[C8-3] A sale under a non-zero RoundSellPriceModifier is refused on purpose: engine.towers.sell_value raises
    NotImplementedError for it and fs_actions.cpp tower_actions_precheck sends such a tick to Python. The game data has
    0.0, so the branch is dead; a data update that changes it must fail here, not fall back silently."""
    assert float(gd.rules.round_sell_price_modifier) == 0.0
    assert float(gd.rules.sell_price_modifier) == 0.8


def test_use_ability_begin_path(gd, cfull, wave1):
    """UseAbility on SuperMonkey x/4 (a ManuallyFired MultiLayerDamage slot, native since package 1): the button's
    BeginFiring at APPLY_ACTIONS, fired by the TOWERS phase; not-ready / slot rejections; digest-equal every tick."""
    from bloonsim.match.actions import PlaceTower, SendBloons, UpgradeTower, UseAbility

    m, r = _pair(gd, wave1)
    a0, = _spots(gd, m, 0, 1)
    _run(m, r, {1: [(0, PlaceTower("SuperMonkey", *a0))]}, 2)
    s, = m.state.sides[0].towers
    n0 = len(m.state.action_results)
    plan = {1: [(0, UpgradeTower(s, 1))] * 4,
            3: [(0, UseAbility(s, slot=0))],
            400: [(1, SendBloons("RedGroup1"))] * 3}
    for k in range(6):
        plan.setdefault(420 + 300 * k, []).extend([(0, UseAbility(s)), (0, UseAbility(s))])
    _run(m, r, plan, 2300)
    got = _reasons(m.state, n0)
    assert got[:4] == [("UpgradeTower", True, None)] * 4, got
    abil = [g for g in got if g[0] == "UseAbility"]
    assert abil[0] == ("UseAbility", False, "no_ability")  # slot 0 is not the ability slot
    assert ("UseAbility", True, None) in abil and ("UseAbility", False, "ability_not_ready") in abil, abil
    assert r.python_ticks == 0


def test_farm_collect_bank_actions(gd, cfull, wave1, monkeypatch):
    """[pkg5] Banana Farm placements (mid-round reset) and upgrades during a round (on_tower_upgraded rescale), the
    lobby Monkey Farmer (allowed / refused), CollectAt, HoverCollect, WithdrawBank (bank path, empty bank, unknown
    tower) through fs_collectables: all native, digest-equal every tick."""
    from bloonsim.fast import Rollout, static
    from bloonsim.match.actions import CollectAt, HoverCollect, PlaceTower, UpgradeTower, WithdrawBank

    monkeypatch.setattr(wave1, "NATIVE_TOWER_TYPES", static.WAVE1_TOWER_TYPES | static.PACKAGE5_TOWER_TYPES)
    lo0, lo1 = ("BananaFarm", "DartMonkey", "TackTower"), ("DartMonkey", "TackTower", "SuperMonkey")
    m = Match.new(MatchConfig(map_name="park", loadouts=(Loadout(lo0), Loadout(lo1)), seed=7, max_round=40,
                              core="py"), gd)
    for p in m.state.players:
        p.lives = 10 ** 6
        p.cash = 100000.0
    m.step(30)
    r = Rollout(m.state, gd, require_native=True)
    assert r.is_native
    f0, f1, f2 = _spots(gd, m, 0, 3, tower="BananaFarm")
    g0, = _spots(gd, m, 1, 1, tower="BananaFarm")
    n0 = len(m.state.action_results)
    _run(m, r, {1: [(0, PlaceTower("BananaFarm", *f0)), (0, PlaceTower("MonkeyFarmer", *f2)),
                    (1, PlaceTower("MonkeyFarmer", *g0))]}, 3)
    farm = min(t for t, tw in m.state.sides[0].towers.items() if tw.type_name == "BananaFarm")
    plan: dict[int, list] = {
        450: [(0, PlaceTower("BananaFarm", *f1))],  # placed while the round is active
        500: [(0, UpgradeTower(farm, 0))], 700: [(0, UpgradeTower(farm, 0))],
        520: [(0, WithdrawBank(farm)), (0, WithdrawBank(424242))],
    }
    for k in range(12):
        t = 600 + 150 * k
        plan.setdefault(t, []).append((0, CollectAt(*f0)))
        plan.setdefault(t + 70, []).append((0, HoverCollect(*f1)))
    _run(m, r, plan, 2600)
    farm2 = max(t for t, tw in m.state.sides[0].towers.items() if tw.type_name == "BananaFarm")
    bank_plan = {1: [(0, UpgradeTower(farm2, 1))] * 3}  # the bank path (MaxMoney)
    for k in range(4):
        bank_plan[400 + 500 * k] = [(0, WithdrawBank(farm2)), (0, CollectAt(*f1))]
    _run(m, r, bank_plan, 2400)
    got = _reasons(m.state, n0)
    assert got[:3] == [("PlaceTower", True, None), ("PlaceTower", True, None),
                       ("PlaceTower", False, "not_in_loadout")], got
    assert m.state.action_results[n0 + 2].info == {"why": "MonkeyFarmer: needs a BananaFarm in the loadout"}
    assert ("WithdrawBank", False, "no_such_tower") in got
    assert got.count(("UpgradeTower", True, None)) == 5, got
    gains = [(type(a.action), a.info["cash"]) for a in m.state.action_results[n0:]
             if type(a.action) in (CollectAt, WithdrawBank) and a.accepted]
    assert all(type(g) is float for _, g in gains)
    assert any(g > 0 for k, g in gains if k is CollectAt) and any(g > 0 for k, g in gains if k is WithdrawBank), gains
    assert any(type(a.action) is HoverCollect and a.info["claimed"] for a in m.state.action_results[n0:])
    assert r.python_ticks == 0


def test_village_cost_aura_and_fanclub(gd, cfull, wave1, monkeypatch):
    """[pkg4] A Monkey Village (aura with a Cost pair) placed natively; Darts placed and upgraded in its range pay the
    aura price (combine_auras at the point / the tower's own stack); Dart 0/4 Fan Club's ManuallyFired TowerModifier
    through UseAbility; Village upgrades re-aura; digest-equal every tick, no Python tick."""
    from bloonsim.fast import Rollout, static
    from bloonsim.match.actions import PlaceTower, SendBloons, UpgradeTower, UseAbility

    monkeypatch.setattr(wave1, "NATIVE_TOWER_TYPES", static.WAVE1_TOWER_TYPES | static.PACKAGE4_TOWER_TYPES)
    lo = Loadout(("MonkeyVillage", "DartMonkey", "TackTower"))
    m = Match.new(MatchConfig(map_name="park", loadouts=(lo, lo), seed=7, max_round=40, core="py"), gd)
    for p in m.state.players:
        p.lives = 10 ** 6
        p.cash = 200000.0
    m.step(30)
    r = Rollout(m.state, gd, require_native=True)
    assert r.is_native
    v0, = _spots(gd, m, 0, 1, tower="MonkeyVillage")
    _run(m, r, {1: [(0, PlaceTower("MonkeyVillage", *v0))]}, 3)
    near = sorted(_spots(gd, m, 0, 12, tower="DartMonkey"), key=lambda s: (s[0] - v0[0]) ** 2 + (s[1] - v0[1]) ** 2)
    n0 = len(m.state.action_results)
    _run(m, r, {1: [(0, PlaceTower("DartMonkey", *near[0])), (0, PlaceTower("DartMonkey", *near[1])),
                    (0, PlaceTower("DartMonkey", *near[-1]))]}, 3)
    darts = sorted(t for t, tw in m.state.sides[0].towers.items() if tw.type_name == "DartMonkey")
    vil = min(t for t, tw in m.state.sides[0].towers.items() if tw.type_name == "MonkeyVillage")
    plan = {1: [(0, UpgradeTower(darts[0], 1))] * 4 + [(0, UpgradeTower(darts[1], 0))] * 2,
            5: [(0, UpgradeTower(vil, 0)), (0, UpgradeTower(vil, 1))],
            9: [(0, UpgradeTower(darts[1], 0)), (0, UpgradeTower(darts[2], 0))],
            400: [(1, SendBloons("RedGroup1"))] * 3}
    for k in range(5):
        plan.setdefault(420 + 250 * k, []).append((0, UseAbility(darts[0])))
    _run(m, r, plan, 1700)
    res = m.state.action_results[n0:]
    costs = [a.info["cost"] for a in res if type(a.action) is PlaceTower and a.accepted]
    assert len(costs) == 3 and min(costs) < 200.0, costs  # the Village's Cost aura at the point
    assert all(a.accepted for a in res if type(a.action) is UpgradeTower), _reasons(m.state, n0)
    assert any(type(a.action) is UseAbility and a.accepted for a in res), _reasons(m.state, n0)
    assert r.python_ticks == 0


# ---------------------------------------------------------------------------------------------------------------
# stop conditions
# ---------------------------------------------------------------------------------------------------------------

def _py_until(m: Match, hit, limit: int) -> int:
    n = 0
    while n < limit and m.result is None and hit(m.state) is None:
        m.step(1)
        n += 1
    return n


@pytest.mark.parametrize("native", [True, False])
def test_stop_conditions(gd, cfull, wave1, native):
    """StopWhen: lives below N, round reached, send queue emptied; the same tick as a Python loop testing the
    condition before every tick, digests equal; native and Python fallback steppers agree."""
    from bloonsim.fast import Rollout
    from bloonsim.fast.rollout import StopWhen
    from bloonsim.match.actions import SendBloons

    m = _idle(gd)
    for p in m.state.players:
        p.lives = 150
    r = Rollout(m.state, gd, native=native)
    for k in range(4):
        m.submit(1, [SendBloons("RedGroup1")])
        r.submit(1, SendBloons("RedGroup1"))
    stop = StopWhen(queue_empty=0)
    n = r.step(5000, stop=stop)
    assert r.stopped == "queue" and n == _py_until(m, stop.hit, 5000)
    assert r.digest() == m.digest()
    stop = StopWhen(round_reached=m.state.round.current + 2)
    n = r.step(20000, stop=stop)
    assert r.stopped == "round" and n == _py_until(m, stop.hit, 20000) and n > 0
    assert r.digest() == m.digest()
    stop = StopWhen(lives_below=(140, None))
    n = r.step(40000, stop=stop)
    assert r.stopped == "lives0" and n == _py_until(m, stop.hit, 40000) and n > 0
    assert r.digest() == m.digest() and r.lives(0) < 140
    assert r.step(10, stop=stop) == 0 and r.stopped == "lives0"  # already holds: no tick
    assert r.step(7) == 7 and r.stopped is None
    if native:
        assert r.python_ticks == 0
