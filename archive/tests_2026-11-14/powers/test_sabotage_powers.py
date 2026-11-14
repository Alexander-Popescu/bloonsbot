"""Sabotage powers: cross-client arrival, the concrete effect on the opponent, durations and uses from the data.
[pw-sabotage]

Every test plays a real two-player match (Assault / ClassicRules, the bot's scope): player 0 casts a sabotage power,
player 1 is the victim. Expected values come from the power / weapon files, never literals.
"""

from __future__ import annotations

import pytest

from bloonsim.constants import DT
from bloonsim.engine import modifiers
from bloonsim.engine.tasks import powers_sabotage as sab
from bloonsim.f32 import f32
from bloonsim.match import actions as A
from bloonsim.match.config import Loadout, MatchConfig
from bloonsim.match.economy import CashSource, add_cash

pytestmark = pytest.mark.needs_game_data

MODE, RULESET, MAP = "Assault", "ClassicRules", "park"
TOWERS = ("DartMonkey", "BananaFarm", "MonkeyVillage")
VICTIM_POWER = "TowerPower_Boost"
SLOWS = ("SabotagePower_Slow", "SabotagePower_LongSlow", "SabotagePower_ExtraSlow", "SabotagePower_TowerBlindness",
         "SabotagePower_Cripple")


@pytest.fixture(scope="module")
def sgd(game_data_root):
    from bloonsim.data.gamedata import load_game_data

    return load_game_data(game_data_root, mode=MODE, ruleset=RULESET)


# ------------------------------------------------------------------------------------------------------------------
# helpers
# ------------------------------------------------------------------------------------------------------------------

def _match(gd, power, victim_powers=(VICTIM_POWER,)):  # noqa: ANN001
    from bloonsim.match.match import Match

    lo0 = Loadout(TOWERS, powers=(power,))
    lo1 = Loadout(TOWERS, powers=tuple(victim_powers))
    m = Match.new(MatchConfig(map_name=MAP, loadouts=(lo0, lo1), mode=MODE, ruleset=RULESET), gd)
    for p in m.state.players:
        p.cash = 20000.0
    return m


def _spots(m, gd, player, type_name, n):  # noqa: ANN001
    """n valid, non-overlapping placement spots for ``type_name`` on the player's field (grid scan)."""
    from bloonsim.engine.placement import can_place

    side = m.state.sides[player]
    out = []
    for y in range(40, 300, 12):
        for x in range(20, 230, 12):
            if not can_place(side, gd, MAP, type_name, float(x), float(y)).ok:
                continue
            if all((x - a) ** 2 + (y - b) ** 2 > 40 ** 2 for a, b in out):
                out.append((float(x), float(y)))
                if len(out) == n:
                    return out
    raise AssertionError(f"no {n} spots for {type_name}")


def _place(m, gd, player, type_name, xy=None):  # noqa: ANN001
    xy = xy or _spots(m, gd, player, type_name, 1)[0]
    before = set(m.state.sides[player].towers)
    m.submit(player, [A.PlaceTower(type_name, *xy)])
    m.step()
    (tid,) = set(m.state.sides[player].towers) - before
    return m.state.sides[player].towers[tid]


def _ready(m, player):  # noqa: ANN001
    for t in m.state.players[player].powers:
        t.elapsed = 1000.0
    m.state.players[player].global_power_lock = 0.0


def _act(m, player, action):  # noqa: ANN001
    """Submit one action for the next tick, run that tick, return its ActionResult."""
    m.submit(player, [action])
    n = len(m.state.action_results)
    m.step()
    (r,) = [r for r in m.state.action_results[n:] if r.action is action]
    return r


def _cast(m, power, **kw):  # noqa: ANN001
    """Player 0 casts; returns the tick at which the effect arrived on player 1's field (message delivered)."""
    _ready(m, 0)
    r = _act(m, 0, A.ActivatePower(power, **kw))
    assert r.accepted, r
    (msg,) = [x for x in m.state.network if x.kind == sab.SABOTAGE_KIND]
    assert msg.sender == 0 and msg.payload["target"] == 1 and msg.payload["power"] == power
    arrival = m.state.tick
    m.step()  # NETWORK phase of the next tick delivers it
    assert not [x for x in m.state.network if x.kind == sab.SABOTAGE_KIND]
    return arrival


def _tower_modifier_spec(gd, power):  # noqa: ANN001
    from bloonsim.match.powers import power_weapon

    (spec,) = [t for t in power_weapon(gd, gd.powers[power]).tasks if t.type == "TowerModifier"]
    return spec


def _profile_spec(gd, power, task_type):  # noqa: ANN001
    from bloonsim.match.powers import power_weapon

    (spec,) = [t for t in power_weapon(gd, gd.powers[power]).tasks if t.type == task_type]
    return spec


def _ticks(duration: float) -> int:
    """TASKS passes until a float32 ``elapsed += dt`` reaches ``duration`` (the first pass is the arrival tick)."""
    t, n = f32(0.0), 0
    while not t >= f32(duration):
        t, n = f32(t + DT), n + 1
    return n


def _mods(tower, power):  # noqa: ANN001
    return [mm for mm in tower.modifiers if mm.source.startswith(f"task:{power}:")]


def _run_until(m, cond, limit=3000):  # noqa: ANN001
    """Step until cond() holds; return the number of steps taken."""
    for k in range(limit):
        if cond():
            return k
        m.step()
    raise AssertionError("condition never reached")


# ------------------------------------------------------------------------------------------------------------------
# data, uses, cooldown, arrival
# ------------------------------------------------------------------------------------------------------------------

def test_every_sabotage_power_runs_without_unimplemented_tasks(sgd):
    names = sorted(n for n, p in sgd.powers.items() if p.category == "Sabotage")
    assert len(names) == 13
    for name in names:
        m = _match(sgd, name)
        victim = _place(m, sgd, 1, "DartMonkey")
        kw = {"target_tower_id": victim.id} if sgd.powers[name].placement_mode == "TargetTower" else {}
        _cast(m, name, **kw)
        m.step(5)
        unimpl = m.state.reported.get("unimplemented", set())
        assert not {u for u in unimpl if u != "PowerEnergyCost"}, (name, unimpl)


def test_uses_and_cooldown_from_data(sgd):
    for name in ("SabotagePower_EcoNerf", "SabotagePower_TeamTowerStun", "SabotagePower_Slow"):
        pd = sgd.powers[name]
        m = _match(sgd, name)
        (t,) = m.state.players[0].powers
        assert t.max_uses == pd.count and t.elapsed == f32(f32(pd.max_cooldown) * 0.5)
        for k in range(pd.count):
            _ready(m, 0)
            assert _act(m, 0, A.ActivatePower(name)).accepted
            assert t.uses == k + 1 and t.elapsed == f32(DT)  # Use() reset it, then this tick's PROFILE Update
        _ready(m, 0)
        r = _act(m, 0, A.ActivatePower(name))
        assert not r.accepted and r.reason is A.RejectReason.POWER_NO_USES


def test_effect_arrives_by_message_on_victim_field_only(sgd):
    from bloonsim.unknowns import UnknownsConfig
    from bloonsim.match.match import Match

    name = "SabotagePower_Slow"
    lo0, lo1 = Loadout(TOWERS, powers=(name,)), Loadout(TOWERS, powers=(VICTIM_POWER,))
    m = Match.new(MatchConfig(map_name=MAP, loadouts=(lo0, lo1), mode=MODE, ruleset=RULESET,
                              unknowns=UnknownsConfig(network_latency_s=0.5)), sgd)
    for p in m.state.players:
        p.cash = 20000.0
    own = _place(m, sgd, 0, "DartMonkey")
    victim = _place(m, sgd, 1, "DartMonkey")
    _ready(m, 0)
    assert _act(m, 0, A.ActivatePower(name)).accepted
    (msg,) = [x for x in m.state.network if x.kind == sab.SABOTAGE_KIND]
    assert msg.deliver_at == pytest.approx(m.state.time - DT + 0.5, abs=1e-9)
    steps = _run_until(m, lambda: bool(_mods(victim, name)))
    assert steps == pytest.approx(0.5 / DT, abs=1)  # one latency later
    assert not _mods(own, name)  # the caster's own towers are never touched


def test_bridge_runs_sabotage_states_natively(sgd):
    """[package 8] The in-flight "sabotage_power" message and the live profile task run in fs_powers.cpp: a strict
    C++ Rollout from the state with the message in flight stays digest-equal through its arrival and the profile."""
    from bloonsim import fast
    from bloonsim.fast.bridge import check_supported
    from bloonsim.match.match import Match
    from bloonsim.match.snapshot import clone_state, state_digest

    m = _match(sgd, "SabotagePower_EcoNerf")
    _ready(m, 0)
    assert _act(m, 0, A.ActivatePower("SabotagePower_EcoNerf")).accepted
    assert check_supported(m.state, sgd) is None
    start = clone_state(m.state)
    m.step()
    assert any(t.kind == sab.PROFILE_TASK_KIND for t in m.state.sides[1].tasks.values())
    assert check_supported(m.state, sgd) is None
    if not fast.available():
        return
    py = Match.from_state(clone_state(start), sgd)
    r = fast.Rollout(start, sgd, require_native=True)
    for _ in range(240):
        py.step(1)
        r.step(1)
        assert r.digest() == state_digest(py.state), py.tick
    assert r.python_ticks == 0


# ------------------------------------------------------------------------------------------------------------------
# tower debuffs
# ------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("power", SLOWS)
def test_tower_debuff_values_and_duration(sgd, power):
    spec = _tower_modifier_spec(sgd, power)
    m = _match(sgd, power)
    victim = _place(m, sgd, 1, "DartMonkey")
    arrival = _cast(m, power)
    (mm,) = _mods(victim, power)
    assert mm.level == int(spec.params["PriorityLevel"])
    for stat, (a, b) in spec.params["Modifier"].items():
        base = 2 if stat in ("PoppingPower",) else 0.95
        got = modifiers.effective_value(victim, stat, base)
        if stat == "PoppingPower":
            assert got == int(f32(f32(base * a) + b))  # integer stat, truncated
        else:
            assert got == pytest.approx(base * a + b, rel=1e-6)
    # towers placed after arrival are not debuffed (ModifyNewlySpawnedTowers false)
    assert spec.params["ModifyNewlySpawnedTowers"] is False
    late = _place(m, sgd, 1, "DartMonkey")
    assert not _mods(late, power)
    _run_until(m, lambda: not _mods(victim, power))
    assert m.state.tick - 1 == arrival + _ticks(float(spec.params["Duration"])) - 1


def test_slow_stacks_with_a_second_cast(sgd):
    power = "SabotagePower_Slow"
    a = float(_tower_modifier_spec(sgd, power).params["Modifier"]["Cooldown"][0])
    m = _match(sgd, power)
    victim = _place(m, sgd, 1, "DartMonkey")
    _cast(m, power)
    _cast(m, power)
    assert len(_mods(victim, power)) == 2
    assert modifiers.effective_value(victim, "Cooldown", 1.0) == f32(f32(f32(1.0) * f32(a)) * f32(a))


# ------------------------------------------------------------------------------------------------------------------
# Knock Out / Team Tower Stun (IsFunctionallyEnabled)
# ------------------------------------------------------------------------------------------------------------------

def _count_weapon_calls(monkeypatch):  # noqa: ANN001
    import bloonsim.engine.weapons as W

    calls: dict[int, int] = {}
    orig = W.process_weapon

    def spy(side, gd, ctx, tower, ws, w, **kw):  # noqa: ANN001
        calls[tower.id] = calls.get(tower.id, 0) + 1
        return orig(side, gd, ctx, tower, ws, w, **kw)

    monkeypatch.setattr(W, "process_weapon", spy)
    return calls


def test_knock_out_disables_only_the_chosen_tower(sgd, monkeypatch):
    power = "SabotagePower_KnockOut"
    spec = _tower_modifier_spec(sgd, power)
    m = _match(sgd, power)
    a, b = _spots(m, sgd, 1, "DartMonkey", 2)
    target = _place(m, sgd, 1, "DartMonkey", a)
    other = _place(m, sgd, 1, "DartMonkey", b)
    arrival = _cast(m, power, target_tower_id=target.id)
    assert not sab.functionally_enabled(target) and sab.functionally_enabled(other)
    calls = _count_weapon_calls(monkeypatch)
    m.step(10)
    assert calls.get(target.id, 0) == 0 and calls.get(other.id, 0) > 0  # no weapon Process at all
    _run_until(m, lambda: sab.functionally_enabled(target))
    assert m.state.tick - 1 == arrival + _ticks(float(spec.params["Duration"])) - 1
    calls.clear()
    m.step(2)
    assert calls.get(target.id, 0) > 0


def test_knock_out_needs_a_valid_opponent_tower(sgd):
    power = "SabotagePower_KnockOut"
    m = _match(sgd, power)
    own = _place(m, sgd, 0, "DartMonkey")
    (t,) = m.state.players[0].powers
    for bad in (None, own.id, 987654):
        _ready(m, 0)
        r = _act(m, 0, A.ActivatePower(power, target_tower_id=bad))
        assert not r.accepted and r.reason is A.RejectReason.POWER_INVALID_TARGET
    assert t.uses == 0  # nothing consumed


def test_knock_out_village_stops_its_aura(sgd):
    power = "SabotagePower_KnockOut"
    m = _match(sgd, power)
    village = _place(m, sgd, 1, "MonkeyVillage")
    dart = None
    for x in range(-60, 61, 6):
        for y in range(-60, 61, 6):
            from bloonsim.engine.placement import can_place

            if can_place(m.state.sides[1], sgd, MAP, "DartMonkey", village.x + x, village.y + y).ok:
                dart = _place(m, sgd, 1, "DartMonkey", (village.x + x, village.y + y))
                break
        if dart:
            break
    assert dart is not None
    m.step(3)
    from bloonsim.match.match import tower_price

    base = sgd.towers["DartMonkey"].upgrade_prices[0][0]
    buffed = tower_price(m.state, sgd, 1, base, dart.x, dart.y, tower_id=dart.id)
    plain = tower_price(m.state, sgd, 1, base, -1e6, -1e6)
    assert buffed < plain  # the village discount reaches the dart
    _cast(m, power, target_tower_id=village.id)
    m.step(2)
    assert tower_price(m.state, sgd, 1, base, dart.x, dart.y, tower_id=dart.id) == plain
    _run_until(m, lambda: sab.functionally_enabled(village))
    m.step(2)
    assert tower_price(m.state, sgd, 1, base, dart.x, dart.y, tower_id=dart.id) == buffed


def test_knock_out_suspends_modifiers_the_tower_gives(sgd):
    """A timed modifier sourced by the knocked-out tower (e.g. an Overclock) leaves its targets while the source is
    disabled and is applied again when it is re-enabled (CApplyTowerModifierTask::Process 0x10039a4b6)."""
    from bloonsim.data.towers import TaskSpec
    from bloonsim.engine.phases import StepContext
    from bloonsim.engine.tasks import TaskContext

    power = "SabotagePower_KnockOut"
    m = _match(sgd, power)
    a, b = _spots(m, sgd, 1, "DartMonkey", 2)
    giver = _place(m, sgd, 1, "DartMonkey", a)
    taker = _place(m, sgd, 1, "DartMonkey", b)
    ctx = StepContext(ms=m.state, gd=sgd, tick=m.state.tick, slot=1)
    spec = TaskSpec(type="TowerModifier", params={"Range": 1000.0, "PriorityLevel": 3, "Duration": 60.0,
                                                   "Modifier": {"Cooldown": [0.5, 0]}})
    mt = modifiers.fire_tower_modifier(spec, TaskContext(side=m.state.sides[1], gd=sgd, ctx=ctx, owner_player=1,
                                                         tower=giver, weapon_slot=0, origin=(giver.x, giver.y)))
    assert [t for t, _ in mt.targets] == [taker.id]
    _cast(m, power, target_tower_id=giver.id)
    assert mt.targets == [] and not [mm for mm in taker.modifiers if mm.task_id == mt.id]
    assert mt.src_enabled is False
    _run_until(m, lambda: sab.functionally_enabled(giver))
    m.step()
    assert [t for t, _ in mt.targets] == [taker.id] and mt.src_enabled is True


def test_team_tower_stun_all_towers_and_placed_during(sgd, monkeypatch):
    power = "SabotagePower_TeamTowerStun"
    spec = _tower_modifier_spec(sgd, power)
    assert spec.params["ModifyMovingTowers"] is True and spec.params["ModifyNewlySpawnedTowers"] is False
    m = _match(sgd, power)
    a, b, c = _spots(m, sgd, 1, "DartMonkey", 3)
    t1 = _place(m, sgd, 1, "DartMonkey", a)
    t2 = _place(m, sgd, 1, "DartMonkey", b)
    own = _place(m, sgd, 0, "DartMonkey")
    arrival = _cast(m, power)
    assert not sab.functionally_enabled(t1) and not sab.functionally_enabled(t2) and sab.functionally_enabled(own)
    late = _place(m, sgd, 1, "DartMonkey", c)  # dragged in during the stun: CTowerMovedEvent adds the modifier
    assert len(_mods(late, power)) == 1 and not sab.functionally_enabled(late)
    _run_until(m, lambda: sab.functionally_enabled(t1))
    assert m.state.tick - 1 == arrival + _ticks(float(spec.params["Duration"])) - 1
    assert sab.functionally_enabled(t2) and sab.functionally_enabled(late)


# ------------------------------------------------------------------------------------------------------------------
# UI features: Sell Freeze, Deactivated Abilities, Power Lock
# ------------------------------------------------------------------------------------------------------------------

def test_sell_freeze(sgd):
    power = "SabotagePower_SellFreeze"
    spec = _profile_spec(sgd, power, "DisableUIFeature")
    assert spec.params["DisableSellingTowers"] is True
    m = _match(sgd, power)
    t1 = _place(m, sgd, 1, "DartMonkey")
    arrival = _cast(m, power)
    r = _act(m, 1, A.SellTower(t1.id))
    assert not r.accepted and r.reason is A.RejectReason.SELL_BLOCKED
    t2 = _place(m, sgd, 1, "DartMonkey")  # towers bought during the freeze cannot be sold either
    r = _act(m, 1, A.SellTower(t2.id))
    assert not r.accepted and r.reason is A.RejectReason.SELL_BLOCKED
    assert _act(m, 1, A.UpgradeTower(t1.id, 0)).accepted  # only selling is frozen
    _run_until(m, lambda: not sab.ui_feature_disabled(m.state, 1, sab.FEATURE_SELLING))
    assert m.state.tick - 1 == arrival + _ticks(float(spec.params["DurationTime"])) - 1
    assert _act(m, 1, A.SellTower(t1.id)).accepted


def test_deactivated_abilities(sgd):
    power = "SabotagePower_DeactivatedAbilities"
    spec = _profile_spec(sgd, power, "DisableUIFeature")
    m = _match(sgd, power)
    t = _place(m, sgd, 1, "DartMonkey")
    arrival = _cast(m, power)
    r = _act(m, 1, A.UseAbility(t.id))
    assert not r.accepted and r.reason is A.RejectReason.ABILITIES_BLOCKED
    assert not sab.ui_feature_disabled(m.state, 1, sab.FEATURE_SELLING)
    _run_until(m, lambda: not sab.ui_feature_disabled(m.state, 1, sab.FEATURE_ABILITIES))
    assert m.state.tick - 1 == arrival + _ticks(float(spec.params["DurationTime"])) - 1
    r = _act(m, 1, A.UseAbility(t.id))
    assert r.reason is not A.RejectReason.ABILITIES_BLOCKED


def test_power_lock_blocks_activation_not_running_powers(sgd):
    power = "SabotagePower_PowerLock"
    spec = _profile_spec(sgd, power, "DisableUIFeature")
    assert spec.params["DisablePowers"] is True and spec.params["DisableAbilities"] is False
    m = _match(sgd, power)
    t = _place(m, sgd, 1, "DartMonkey")
    _ready(m, 1)
    assert _act(m, 1, A.ActivatePower(VICTIM_POWER)).accepted  # a running Tower Boost ...
    boosted = len(_mods(t, VICTIM_POWER))
    assert boosted == 1
    arrival = _cast(m, power)
    assert len(_mods(t, VICTIM_POWER)) == 1  # ... keeps running
    _ready(m, 1)
    r = _act(m, 1, A.ActivatePower(VICTIM_POWER))
    assert not r.accepted and r.reason is A.RejectReason.POWER_LOCKED
    assert m.state.players[1].powers[0].uses == 1
    _run_until(m, lambda: not sab.ui_feature_disabled(m.state, 1, sab.FEATURE_POWERS))
    assert m.state.tick - 1 == arrival + _ticks(float(spec.params["DurationTime"])) - 1
    _ready(m, 1)
    assert _act(m, 1, A.ActivatePower(VICTIM_POWER)).accepted


# ------------------------------------------------------------------------------------------------------------------
# economy: Eco Nerf, Eco Choke
# ------------------------------------------------------------------------------------------------------------------

def _ctx(m):  # noqa: ANN001
    from bloonsim.engine.phases import StepContext

    return StepContext(ms=m.state, gd=m.gd, tick=m.state.tick, slot=1)


def test_eco_nerf_halves_every_cash_source(sgd):
    power = "SabotagePower_EcoNerf"
    spec = _profile_spec(sgd, power, "AddCashMult")
    mult = f32(float(spec.params["Multiplier"]))
    assert spec.params["MoneySourceBlacklist"] == []
    m = _match(sgd, power)
    arrival = _cast(m, power)
    for src in CashSource:
        if sab.CASH_SOURCE_FLAG.get(src.value) is None:
            continue
        assert add_cash(m.state, _ctx(m), 1, 100.0, src) == 100.0 * float(mult), src
        assert add_cash(m.state, _ctx(m), 0, 100.0, src) == 100.0  # the caster is not affected
    # the real income tick during the window
    p = m.state.players[1]
    before, n = p.stats.get("cash_income", 0.0), len(m.state.events.events)
    _run_until(m, lambda: p.stats.get("cash_income", 0.0) != before, limit=400)
    paid = [e for e in m.state.events.events[n:] if e.kind.value == "income_paid" and e.player == 1]
    assert paid and paid[-1].data["amount"] == p.income * p.income_multiplier * float(mult)
    _run_until(m, lambda: sab.money_multiplier(m.state, 1, CashSource.INCOME) == 1.0)
    assert m.state.tick - 1 == arrival + _ticks(float(spec.params["DurationTime"])) - 1


def test_eco_nerf_two_casts_multiply(sgd):
    power = "SabotagePower_EcoNerf"
    mult = f32(float(_profile_spec(sgd, power, "AddCashMult").params["Multiplier"]))
    m = _match(sgd, power)
    _cast(m, power)
    _cast(m, power)
    assert sab.money_multiplier(m.state, 1, CashSource.SELL) == f32(mult * mult)


def test_eco_choke_spares_the_blacklisted_sources(sgd):
    power = "SabotagePower_EcoChoke"
    spec = _profile_spec(sgd, power, "AddCashMult")
    mult = float(f32(float(spec.params["Multiplier"])))
    black = {sab.MONEY_SOURCE_FLAGS[s] for s in spec.params["MoneySourceBlacklist"]}
    m = _match(sgd, power)
    _cast(m, power)
    for src, flag in (("income", 0x4), ("collectable", 0x80), ("bank", 0x80), ("sell", 0x2), ("power", 0x8),
                      ("pop", 0x20)):
        expected = 100.0 if flag in black else 100.0 * mult
        assert add_cash(m.state, _ctx(m), 1, 100.0, CashSource(src)) == expected, src


def test_sell_value_is_scaled_by_eco_nerf(sgd):
    from bloonsim.engine.towers import sell_value

    power = "SabotagePower_EcoNerf"
    mult = float(f32(float(_profile_spec(sgd, power, "AddCashMult").params["Multiplier"])))
    m = _match(sgd, power)
    t = _place(m, sgd, 1, "DartMonkey")
    _cast(m, power)
    value = sell_value(t, sgd, m.state.sides[1].round.round)
    cash = m.state.players[1].cash
    r = _act(m, 1, A.SellTower(t.id))
    assert r.accepted
    gained = [e for e in m.state.events.events if e.kind.value == "cash_changed" and e.player == 1
              and e.data.get("source") == "sell"][-1].data["amount"]
    assert gained == value * mult and m.state.players[1].cash >= cash + gained - 1e-9


# ------------------------------------------------------------------------------------------------------------------
# Price Gouge
# ------------------------------------------------------------------------------------------------------------------

def test_price_gouge_prices(sgd):
    from bloonsim.match.match import tower_price

    power = "SabotagePower_PriceGouge"
    spec = _tower_modifier_spec(sgd, power)
    ui = _profile_spec(sgd, power, "UITowerCostMult")
    a = float(spec.params["Modifier"]["Cost"][0])
    assert float(ui.params["Multiplier"]) == a
    m = _match(sgd, power)
    s1, s2 = _spots(m, sgd, 1, "DartMonkey", 2)
    t = _place(m, sgd, 1, "DartMonkey", s1)
    up = sgd.towers["DartMonkey"].upgrade_prices[0][0]
    base = sgd.towers["DartMonkey"].base_cost
    up_before = tower_price(m.state, sgd, 1, up, t.x, t.y, tower_id=t.id)
    buy_before = tower_price(m.state, sgd, 1, base, *s2, type_name="DartMonkey")

    def round5(v):  # noqa: ANN001
        from bloonsim.match.match import _roundf

        return float(int(f32(_roundf(f32(v / f32(5.0))) * f32(5.0))))

    arrival = _cast(m, power)
    assert tower_price(m.state, sgd, 1, up, t.x, t.y, tower_id=t.id) == round5(f32(f32(up) * f32(a)))
    buy = tower_price(m.state, sgd, 1, base, *s2, type_name="DartMonkey")
    assert buy == round5(f32(f32(base) * f32(a)))
    assert sab.ui_gate_price(m.state, sgd, 1, base) == float(int(f32(f32(buy_before) * f32(a))))
    cash = m.state.players[1].cash
    late = _place(m, sgd, 1, "DartMonkey", s2)
    assert cash - m.state.players[1].cash == buy and late.total_spent == buy
    m.step(2)
    assert len(_mods(late, power)) == 1  # one Cost modifier (moved + newly spawned do not stack)
    assert tower_price(m.state, sgd, 1, up, late.x, late.y, tower_id=late.id) == round5(f32(f32(up) * f32(a)))
    # the CanAffordTower gate (UITowerCostMult)
    m.state.players[1].cash = sab.ui_gate_price(m.state, sgd, 1, base) - 1.0
    r = _act(m, 1, A.PlaceTower("DartMonkey", *_spots(m, sgd, 1, "DartMonkey", 1)[0]))
    assert not r.accepted and r.reason is A.RejectReason.INSUFFICIENT_CASH
    m.state.players[1].cash = 20000.0
    _run_until(m, lambda: not _mods(t, power))
    assert m.state.tick - 1 == arrival + _ticks(float(spec.params["Duration"])) - 1
    assert sab.ui_tower_cost_mult(m.state, 1) is None
    assert tower_price(m.state, sgd, 1, up, t.x, t.y, tower_id=t.id) == up_before


# ------------------------------------------------------------------------------------------------------------------
# small units
# ------------------------------------------------------------------------------------------------------------------

def test_source_mask_reading():
    assert sab._source_mask({}) == 0
    assert sab._source_mask({"MoneySourceBlacklist": []}) == 0xFFFF
    assert sab._source_mask({"MoneySourceBlacklist": ["SellTower", "Task"]}) == 0xFFFF & ~0xA
    assert sab._source_mask({"MoneySourceWhitelist": ["SellTower"]}) == 0xFFFF


def test_functionally_enabled_reads_override_value():
    from types import SimpleNamespace

    def tw(*pairs):  # noqa: ANN001
        return SimpleNamespace(modifiers=[SimpleNamespace(values={"IsFunctionallyEnabled": p}) for p in pairs])

    assert sab.functionally_enabled(tw()) is True
    assert sab.functionally_enabled(tw((True, False))) is False
    assert sab.functionally_enabled(tw((False, False))) is True
    assert sab.functionally_enabled(tw((True, False), (True, True))) is True
