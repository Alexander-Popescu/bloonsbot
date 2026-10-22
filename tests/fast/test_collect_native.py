"""[package 5] Banana Farm (every path), the Monkey Bank and the Monkey Farmer on the full-tick C++ engine
(``bloonsim/cpp/full/fs_collectables.cpp``): ``Rollout(require_native=True)`` digest-equal to the Python reference.

Covered natively: RandomFire (FireFullRange) -> Collectable pickups (two tower-RNG draws, Forward + KeepOnScreen
clamping, speed decay, expiry), bank deposits (``Bank: true``), round-start interest and the ``FiresOnRoundEnd``
IncomeChange, the farmer's ``CollectCollectables`` pulls (claim within Range, CollectionDelay, Speed, collection).
Player collection (CollectAt / HoverCollect), WithdrawBank, placements, upgrades and sales are actions: they run
on Python for their tick until package 0b (C3), and the Rollout returns to C++ right after."""

from __future__ import annotations

import itertools

import pytest

from bloonsim.match.match import Match

BLOON_BOOST = "BloonPower_Boost"
SENDS = ("CeramicGroup1", "RainbowGroup1", "MOABSpaced1", "ZebraGroup1", "LeadGroup1")
NATIVE = frozenset({"BananaFarm", "MonkeyFarmer"})


@pytest.fixture(scope="session")
def cfull():
    from bloonsim import fast

    if not fast.available():
        pytest.skip(f"bloonsim._cfull not usable: {fast.LOAD_ERROR}")
    return fast


@pytest.fixture
def native(monkeypatch):
    """The package-5 tower set natively, whatever the environment says."""
    from bloonsim.fast import bridge

    monkeypatch.delenv(bridge.NATIVE_TOWERS_ENV, raising=False)
    monkeypatch.setattr(bridge, "NATIVE_TOWER_TYPES", bridge.NATIVE_TOWER_TYPES | NATIVE)
    return bridge


def _state(gd, seqs, rnd=12, map_name="park", farmer=False, bank_balance=None, extra=()):
    """Farms with upgrade sequences ``seqs`` (plus ``extra`` (type, seq) towers) along both tracks, natural round
    ``rnd`` with a full send queue; ``farmer``: a farmer placed next to each field's first farm (PlaceTower, one
    Python tick); ``bank_balance``: preset balance of every bank."""
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state

    types = tuple(dict.fromkeys(("BananaFarm",) + tuple(t for t, _ in extra) + ("DartMonkey", "TackTower")))[:3]
    cfg = MatchConfig(map_name=map_name, loadouts=(Loadout(types),) * 2, seed=5, core="py")
    specs = _track_specs(gd, cfg, [("BananaFarm", s) for s in seqs] + list(extra))
    ms = build_state(Scenario(config=cfg, round=rnd, time_into_round=0.0, players=tuple(
        PlayerSpec(cash=0.0, income=250.0, lives=10**6, towers=specs[i], power_elapsed={BLOON_BOOST: 1000.0})
        for i in (0, 1)), incoming_sends=(SENDS, SENDS), trust_positions=True), gd)
    if farmer:
        ms = _place_farmers(gd, ms)
    if bank_balance is not None:
        from bloonsim.engine.collectables import BankState, _bank_params

        for side in ms.sides:
            for t in side.towers.values():
                p = _bank_params(gd, t)
                if p is not None:
                    t.bank = BankState(balance=float(bank_balance), max_money=float(p["MaxMoney"]),
                                       interest_multiplier=float(p.get("InterestMultiplier", 1.0)))
    return ms


def _track_specs(gd, cfg, placed):
    """Per field, the ``placed`` (type, seq) towers spread along the first route, 30 px off the track."""
    from bloonsim.engine.paths import side_routes
    from bloonsim.match.scenario import TowerSpec
    from bloonsim.unknowns import UnknownsConfig

    specs = []
    for side in cfg.map_sides:
        r = side_routes(gd, cfg.map_name, side, UnknownsConfig().link_flag_underground_bit)
        r = r[min(r)]
        n = len(r.xs)
        out = []
        for k, (name, seq) in enumerate(placed):
            j = int((k + 1) * (n - 1) / (len(placed) + 1))
            j2 = min(j + 1, n - 1)
            dx, dy = float(r.xs[j2] - r.xs[j]), float(r.ys[j2] - r.ys[j])
            norm = max((dx * dx + dy * dy) ** 0.5, 1e-6)
            off = 30.0 if k % 2 == 0 else -30.0
            out.append(TowerSpec(name, min(max(float(r.xs[j]) - dy / norm * off, 8.0), 232.0),
                                 min(max(float(r.ys[j]) + dx / norm * off, 8.0), 312.0), tuple(seq)))
        specs.append(tuple(out))
    return specs


def _farmer_spot(gd, ms, side):
    from bloonsim.engine import placement

    f = next(t for t in side.towers.values() if t.type_name == "BananaFarm")
    for r in range(16, 60, 4):
        for dx, dy in ((r, 0), (-r, 0), (0, r), (0, -r), (r, r), (-r, -r), (r, -r), (-r, r)):
            x, y = float(f.x + dx), float(f.y + dy)
            if 5 < x < 235 and 5 < y < 315 and placement.can_place(side, gd, ms.config.map_name, "MonkeyFarmer",
                                                                  x, y).ok:
                return x, y
    raise AssertionError("no farmer spot")


def _place_farmers(gd, ms):
    from bloonsim.match.actions import PlaceTower

    m = Match.from_state(ms, gd)
    for p, side in enumerate(ms.sides):
        m.submit(p, [PlaceTower("MonkeyFarmer", *_farmer_spot(gd, ms, side))], at_tick=m.tick)
    m.step()
    assert sum(t.type_name == "MonkeyFarmer" for s in m.state.sides for t in s.towers.values()) == 2
    return m.state


def _lockstep(gd, ms, ticks, every, boost=True, min_starts=0, cap=3):
    """Python Match vs a require_native Rollout from ``ms``: digest-equal every ``every`` ticks for ``ticks`` ticks
    (longer, up to ``cap`` x ``ticks``, until ``min_starts`` round starts were seen); returns (match, rollout,
    {live kind: task-ticks seen}, round starts seen)."""
    from bloonsim.fast import Rollout
    from bloonsim.match.actions import ActivatePower

    m = Match.from_state(ms, gd)
    r = Rollout(ms, gd, require_native=True)  # a Python tick raises NativeRequired
    assert r.is_native, r.fallback_reason
    if boost:
        for p in (0, 1):
            m.submit(p, [ActivatePower(BLOON_BOOST)])
            r.submit(p, ActivatePower(BLOON_BOOST))
    kinds: dict[str, int] = {}
    rounds = {m.state.round.current}
    for k in range(cap * ticks // every):
        if k >= ticks // every and len(rounds) - 1 >= min_starts:
            break
        m.step(every)
        r.step(every)
        assert r.digest() == m.digest(), m.tick
        for s in m.state.sides:
            for t in s.tasks.values():
                kinds[t.kind] = kinds.get(t.kind, 0) + 1
        rounds.add(m.state.round.current)
    assert r.python_ticks == 0
    return m, r, kinds, len(rounds) - 1


def _seqs(tdef) -> list[tuple[int, ...]]:
    out = []
    for a, b in tdef.legal_combos or [(0, 0)]:
        for pos in itertools.combinations(range(a + b), b):
            out.append(tuple(1 if i in pos else 0 for i in range(a + b)))
    return out


# ---------------------------------------------------------------------------------------------------------------
# fast
# ---------------------------------------------------------------------------------------------------------------


def test_every_farm_sequence_and_the_farmer_compile(gd, cfull):
    from bloonsim.fast import static

    for s in _seqs(gd.towers["BananaFarm"]):
        static.compile_spec(gd, "BananaFarm", s)
    static.compile_spec(gd, "MonkeyFarmer", ())


def test_farm_and_farmer_in_the_native_set(cfull):
    from bloonsim.fast import bridge

    assert NATIVE <= bridge.NATIVE_TOWER_TYPES


def test_farm_path1_native(gd, cfull, native):
    ms = _state(gd, [(), (0,), (0, 0), (0, 0, 0), (0, 0, 0, 0), (0, 0, 0, 0, 1, 1)])
    _, _, kinds, _ = _lockstep(gd, ms, 1200, 5)
    assert kinds.get("randomfire") and kinds.get("collectable")


def test_bank_native(gd, cfull, native):
    """x/3, x/4 banks: deposits, a round-start interest step (capped) and the bank income change."""
    ms = _state(gd, [(1, 1, 1), (1, 1, 1, 1), (0, 1, 1, 1), (0, 0, 1, 1, 1, 1)], rnd=15, map_name="the_rift",
                bank_balance=4000.0)
    income0 = ms.players[0].income
    m, _, _, starts = _lockstep(gd, ms, 1500, 10)
    assert starts >= 1 and m.state.players[0].income > income0
    assert any(t.bank.balance == 5000.0 for t in m.state.sides[0].towers.values())  # x/3 cap


def test_farmer_native(gd, cfull, native):
    ms = _state(gd, [(0, 0), (1, 1), (0,)], rnd=18, farmer=True)
    m, _, kinds, _ = _lockstep(gd, ms, 1500, 5)
    assert kinds.get("hover_collect") and m.state.players[0].stats.get("cash_collectable", 0) > 0


def test_collect_actions_on_python_then_native_again(gd, cfull, native):
    """CollectAt / HoverCollect / WithdrawBank / UpgradeTower / SellTower with live pickups and pending RandomFires:
    [C3] the collect / bank / upgrade actions are native; [package 3] so is the sale of a farm whose RandomFires
    outlive it (RandomFireState.user_tower); digest-equal every tick, never on Python."""
    from bloonsim.fast import Rollout
    from bloonsim.match.actions import CollectAt, HoverCollect, SellTower, UpgradeTower, WithdrawBank

    ms = _state(gd, [(0, 0), (1, 1, 1), (1,)], rnd=14, bank_balance=1000.0)
    m = Match.from_state(ms, gd)
    r = Rollout(ms, gd)
    farms = [t.id for t in ms.sides[0].towers.values()]
    plan = {}
    for k in range(300, 1500, 37):  # cursor sweeps and clicks over field 0
        x, y = 20.0 + (k * 7) % 200, 40.0 + (k * 11) % 260
        plan.setdefault(k, []).append(HoverCollect(x, y) if k % 2 else CollectAt(x, y))
    plan.setdefault(700, []).append(WithdrawBank(farms[1]))
    plan.setdefault(820, []).append(UpgradeTower(farms[2], 1))  # 0/1 -> 0/2 mid-round (shot rescale)
    plan.setdefault(1000, []).append(SellTower(farms[0]))  # pending RandomFires keep the sold farm
    for t in range(1700):
        for a in plan.get(m.tick, ()):
            m.submit(0, [a], at_tick=m.tick)
            r.submit(0, a, at_tick=m.tick)
        m.step()
        r.step()
        assert r.digest() == m.digest(), m.tick
    assert r.python_ticks == 0
    assert m.state.players[0].stats.get("cash_collectable", 0) > 0 and m.state.players[0].stats.get("cash_bank")


# ---------------------------------------------------------------------------------------------------------------
# [C8-4] Engineer 4/x Bloon Trap cash: RBEProjectile > Collectable (TCtx.rbe_money, fs_collectables.cpp)
# ---------------------------------------------------------------------------------------------------------------


def _trap_lockstep(gd, ticks, plan, collect_first=False):
    """The ``engineer_trap`` zoo on a Python Match and a require_native Rollout, digests every tick. ``plan``:
    {tick offset: [(player, action)]}; ``collect_first``: player 0 clicks (CollectAt) its first pickup the tick after
    it appears. Returns (match, {collectable id: (side, owner tower, value)}, trap MaxRBE)."""
    from bloonsim.fast import Rollout
    from bloonsim.match.actions import CollectAt
    from bloonsim.match.snapshot import clone_state

    from .zoos import get_zoo, zoo_state

    ms = zoo_state(gd, get_zoo(gd, "engineer_trap"))
    m = Match.from_state(clone_state(ms), gd)
    r = Rollout(clone_state(ms), gd, require_native=True)
    assert r.is_native, r.fallback_reason
    t0 = m.tick
    for at, acts in plan.items():
        for p, a in acts:
            m.submit(p, [a], at_tick=t0 + at)
            r.submit(p, a, at_tick=t0 + at)
    cols: dict[int, tuple[int, int, float]] = {}
    click, clicked = None, False
    for _ in range(ticks):
        if click is not None and not clicked:
            m.submit(0, [click], at_tick=m.tick)
            r.submit(0, click, at_tick=m.tick)
            clicked = True
        m.step()
        r.step()
        assert r.digest() == m.digest(), m.tick
        for s in m.state.sides:
            for t in s.tasks.values():
                if t.kind == "collectable" and t.id not in cols:
                    cols[t.id] = (s.index, t.owner_tower, t.value)
                    if collect_first and click is None and s.index == 0:
                        click = CollectAt(float(t.x), float(t.y))
    assert r.python_ticks == 0
    max_rbe = gd.resolved("MonkeyEngineer", (0, 0, 0, 0)).weapons[3].tasks[0].children[0].children[0].params["MaxRBE"]
    return m, cols, int(max_rbe)


def test_engineer_trap_compiles(gd, cfull):
    """Every Engineer sequence compiles (91 / 91): the 4/x RBEProjectile > Collectable is no longer refused."""
    from bloonsim.fast.static import compile_spec

    seqs = _seqs(gd.towers["MonkeyEngineer"])
    assert len(seqs) == 91
    for seq in seqs:
        compile_spec(gd, "MonkeyEngineer", seq)


def test_engineer_trap_cash_native(gd, cfull):
    """[C8-4] Traps fill (MultiLayerDamage Kill + TrapBloon), terminate into a pickup worth rbe_cur (MoneyRange =
    (cur, cur), >= MaxRBE), player 0 clicks its first one (ClickOnly, manual bonus, RestoreAmmo child), the others
    pay on expiry (GivesCashWhenExpired, 15 s): digest-equal every tick, never on Python."""
    m, cols, max_rbe = _trap_lockstep(gd, 2100, {}, collect_first=True)
    traps = [v for v in cols.values() if v[2] >= max_rbe]
    assert len(traps) >= 3 and {s for s, _, _ in traps} == {0, 1}, cols
    for p in (0, 1):
        assert m.state.players[p].stats.get("cash_collectable", 0) > 0


def test_engineer_trap_sold_engineer_native(gd, cfull):
    """[C8-4] An Engineer sold with a live, part-filled trap: the trap keeps trapping with the projectile's GoneTower
    (do_trap's gone path: pops_by_tower of the sold id) and a trap filling after its Engineer's sale pays a pickup
    without a tower (no RNG draws); SellTower native, digest-equal every tick."""
    from bloonsim.match.actions import SellTower

    m, cols, max_rbe = _trap_lockstep(gd, 1400, {90: [(0, SellTower(1))], 1100: [(0, SellTower(6))]})
    pops = m.state.sides[0].stats.get("pops_by_tower") or {}
    assert 1 not in m.state.sides[0].towers and 6 not in m.state.sides[0].towers
    assert pops.get(1, 0) > 100, pops  # 8 at the sale; the GoneTower trap kills afterwards
    assert any(s == 0 and owner == 0 and v >= max_rbe for s, owner, v in cols.values()), cols


# ---------------------------------------------------------------------------------------------------------------
# [sim-lives-native] lives crates: LivesRange compiles, do_collect -> give_lives (fs_match.cpp), imported crates
# with lives are native (bridge._col_task_reason)
# ---------------------------------------------------------------------------------------------------------------


def _lives_events(m, player, since=0):
    from bloonsim.match.events import EventKind

    return [e for e in m.state.events.events[since:] if e.kind is EventKind.LIVES_GAINED and e.player == player]


def lives_crate_scenario(gd):
    """A Python-built state holding two live lives crates, for ``tools/diff_engines.py --scenario
    tests.fast.test_collect_native:lives_crate_scenario --strict --every 1``: farms run on the Python engine until
    both fields hold an uncollected pickup; field 0's gets ``lives 60, LimitHealth`` with player 0 at 140 lives (the
    cap: +10 -> 150), field 1's ``lives 2000`` without the limit (AddHealth: n >= 1001 -> -2). Both players click
    their crate at the start tick (CollectAt). Returns (state, [(submit tick, StampedAction)])."""
    from bloonsim.match.actions import CollectAt, StampedAction
    from bloonsim.match.snapshot import clone_state

    m = Match.from_state(_state(gd, [(0, 0), (1, 1), (0,)], rnd=14), gd)
    crates = {}
    for _ in range(900):
        m.step()
        crates = {s.index: c for s in m.state.sides for c in s.tasks.values()
                  if c.kind == "collectable" and c.alive and c.uncollected and c.owner_player == s.index}
        if len(crates) == 2:
            break
    assert len(crates) == 2, "no pickup on both fields"
    ms = clone_state(m.state)
    for p, (lives, crate_lives, limit) in enumerate(((140, 60, True), (10**6, 2000, False))):
        c = next(t for t in ms.sides[p].tasks.values() if t.id == crates[p].id)
        c.lives, c.limit_health = crate_lives, limit
        ms.players[p].lives = lives
    acts = [(ms.tick, StampedAction(tick=ms.tick, player=p, seq=-1, action=CollectAt(float(crates[p].x),
                                                                                     float(crates[p].y))))
            for p in (0, 1)]
    return ms, acts


def test_imported_lives_crate_native(gd, cfull, native):
    """Crates with lives fired on Python, imported (no `collectable children / lives` refusal any more) and
    collected natively: LimitHealth 140 + 60 -> 150 (+10), 2000 lives -> -2; digest-equal every tick."""
    from bloonsim.fast import Rollout, bridge
    from bloonsim.match.snapshot import clone_state

    ms, acts = lives_crate_scenario(gd)
    assert bridge.check_supported(ms, gd) is None
    m = Match.from_state(clone_state(ms), gd)
    r = Rollout(clone_state(ms), gd, require_native=True)
    assert r.is_native, r.fallback_reason
    for _, sa in acts:
        m.submit(sa.player, [sa.action], at_tick=sa.tick)
        r.submit(sa.player, sa.action, at_tick=sa.tick)
    n0 = len(m.state.events.events)
    for _ in range(120):
        m.step()
        r.step()
        assert r.digest() == m.digest(), m.tick
    assert r.python_ticks == 0
    assert [(e.data["amount"], e.data["lives"]) for e in _lives_events(m, 0, n0)] == [(10, 150)]
    assert [e.data["amount"] for e in _lives_events(m, 1, n0)] == [-2]


def _lives_gd(**params):
    """A private GameData (the memoized one stays clean) whose Dart Monkey 0/0 weapon (slot 0) fires the Heli x/4
    Support Chinook's lives crate before its dart: the real node (LivesRange [50, 75], Duration 10, Forward 156.25
    KeepOnScreen, TextEffect child) with ``params`` overrides and its ChangeSubtaskEnabled child dropped (ported by
    sim-heli-chinook)."""
    import dataclasses

    from bloonsim.data.gamedata import build_game_data
    from bloonsim.data.locate import find_game_data_root
    from bloonsim.data.upgrades import ResolutionPolicy

    sgd = build_game_data(find_game_data_root(None))
    air = sgd.resolved("HeliPilot", (1, 1, 1, 1)).aircraft
    crate = next(t for t in air.weapons[8].tasks if t.type == "Collectable" and t.params.get("LivesRange"))
    crate = dataclasses.replace(crate, params={**crate.params, **params},
                                children=tuple(c for c in crate.children if c.type != "ChangeSubtaskEnabled"))
    rt = sgd.resolved("DartMonkey", ())
    w = rt.weapons[0]
    weapons = (dataclasses.replace(w, tasks=(crate,) + tuple(w.tasks)),) + tuple(rt.weapons[1:])
    sgd._resolved[(("DartMonkey", ()), ResolutionPolicy())] = dataclasses.replace(rt, weapons=weapons)
    return sgd


def _lives_lockstep(sgd, lives, ticks, click=False, rnd=8):
    """Four grafted Dart Monkeys per field (park, natural round ``rnd``, no sends), players at ``lives``: a Python
    Match and a require_native Rollout digest-equal every tick; ``click``: player 0 clicks (CollectAt) each new
    field-0 crate the tick after it appears. Returns the Match."""
    from bloonsim.fast import Rollout
    from bloonsim.match.actions import CollectAt
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state
    from bloonsim.match.snapshot import clone_state

    cfg = MatchConfig(map_name="park", loadouts=(Loadout(("DartMonkey", "TackTower", "BananaFarm")),) * 2, seed=5,
                      core="py")
    specs = _track_specs(sgd, cfg, [("DartMonkey", ())] * 4)
    ms = build_state(Scenario(config=cfg, round=rnd, time_into_round=0.0, players=tuple(
        PlayerSpec(cash=0.0, income=250.0, lives=lives[i], towers=specs[i]) for i in (0, 1)),
        incoming_sends=((), ()), trust_positions=True), sgd)
    m = Match.from_state(clone_state(ms), sgd)
    r = Rollout(clone_state(ms), sgd, require_native=True)
    assert r.is_native, r.fallback_reason
    seen: set[int] = set()
    for _ in range(ticks):
        m.step()
        r.step()
        assert r.digest() == m.digest(), m.tick
        if click:
            for c in list(m.state.sides[0].tasks.values()):
                if c.kind == "collectable" and c.alive and c.id not in seen:
                    seen.add(c.id)
                    a = CollectAt(float(c.x), float(c.y))
                    m.submit(0, [a], at_tick=m.tick + 1)
                    r.submit(0, a, at_tick=m.tick + 1)
    assert r.python_ticks == 0
    return m


def test_lives_range_compiles(cfull):
    """The Chinook's lives crate (LivesRange [50, 75]) compiles: no `Collectable.LivesRange` refusal."""
    from bloonsim.fast import static

    static.compile_spec(_lives_gd(), "DartMonkey", ())


def test_chinook_lives_crate_clicked_native(cfull):
    """The real lives crate fired natively (u2 draw over [50, 75]), player 0 clicks each of its crates (no limit:
    100 + n), player 1's expire unpaid (no GivesCashWhenExpired)."""
    m = _lives_lockstep(_lives_gd(), (100, 100), 900, click=True)
    g0 = _lives_events(m, 0)
    assert g0 and all(50 <= e.data["amount"] <= 75 for e in g0), g0
    assert len({e.data["amount"] for e in g0}) > 1  # the tower-RNG draw, not a constant
    assert not _lives_events(m, 1)


def test_lives_crate_limit_health_native(cfull):
    """LimitHealth (AutoCollect: collected at fire): player 0 at 140 gets +10 -> 150, player 1 at 400 gets
    150 - 400 = -250 -> 150 (the unsigned compare's negative n); every later crate stays at the cap."""
    m = _lives_lockstep(_lives_gd(LimitHealth=True, AutoCollect=True), (140, 400), 900)
    g0, g1 = _lives_events(m, 0), _lives_events(m, 1)
    assert len(g0) > 1 and len(g1) > 1
    assert (g0[0].data["amount"], g0[0].data["lives"]) == (10, 150)
    assert (g1[0].data["amount"], g1[0].data["lives"]) == (-250, 150)
    assert all(e.data["lives"] <= 150 for e in g0 + g1)


def test_lives_crate_anticheat_native(cfull):
    """AddHealth's anti-cheat: a crate of 1500 lives (n >= 1001) gives -2."""
    m = _lives_lockstep(_lives_gd(LivesRange=[1500, 1500], AutoCollect=True), (10**6, 10**6), 600)
    for p in (0, 1):
        g = _lives_events(m, p)
        assert g and all(e.data["amount"] == -2 for e in g), g


# ---------------------------------------------------------------------------------------------------------------
# slow: every tick, at least three round starts
# ---------------------------------------------------------------------------------------------------------------


@pytest.mark.slow
@pytest.mark.parametrize("seqs,rnd,map_name", [
    ([(), (0,), (0, 0), (0, 0, 0), (0, 0, 0, 0), (0, 0, 0, 0, 1, 1)], 12, "park"),
    ([(1,), (1, 1), (0, 1, 1), (0, 0, 1, 1), (1, 0), (1, 1, 0, 0)], 20, "mine"),
])
def test_farm_tiers_native_long(gd, cfull, native, seqs, rnd, map_name):
    _, _, kinds, starts = _lockstep(gd, _state(gd, seqs, rnd, map_name), 3600, 1, min_starts=3)
    assert starts >= 3 and kinds.get("collectable")


@pytest.mark.slow
def test_bank_native_long(gd, cfull, native):
    ms = _state(gd, [(1, 1, 1), (1, 1, 1, 1), (0, 1, 1, 1), (0, 0, 1, 1, 1, 1)], rnd=15, map_name="the_rift")
    m, _, _, starts = _lockstep(gd, ms, 3600, 1, min_starts=3)
    assert starts >= 3 and all(t.bank is not None and t.bank.balance > 0 for t in m.state.sides[1].towers.values())


@pytest.mark.slow
def test_farmer_native_long(gd, cfull, native):
    m, _, kinds, starts = _lockstep(gd, _state(gd, [(0, 0), (1, 1), (0,)], rnd=18, farmer=True), 3600, 1,
                                    min_starts=3)
    assert starts >= 3 and kinds.get("hover_collect")


@pytest.mark.slow
def test_every_farm_sequence_native(gd, cfull, native):
    """All 91 upgrade sequences, six farms per field, digests every 10 ticks over >= 3 round starts."""
    seqs = _seqs(gd.towers["BananaFarm"])
    maps = ("park", "mine", "interchange", "the_rift", "hydro_dam")
    for ci in range(0, len(seqs), 6):
        chunk, map_name, rnd = seqs[ci:ci + 6], maps[(ci // 6) % 5], 10 + (ci // 6) % 15
        _, _, _, starts = _lockstep(gd, _state(gd, chunk, rnd, map_name), 2400, 10, min_starts=3, cap=8)
        assert starts >= 3, (chunk, map_name)
