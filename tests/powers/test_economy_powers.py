"""Economy powers (category ``Economy``): every power's concrete effect, from data.  [pw-eco]

Semantics and binary addresses: ``bloonsim/engine/tasks/powers_economy.py`` and docs/simulator/powers/economy.md.
The matches use ``Assault`` + ``ClassicRules`` (no ForcedPowers); every expected value is computed from the power /
weapon / tower data, never typed in."""

from __future__ import annotations

import dataclasses
import math

import numpy as np
import pytest

from bloonsim.f32 import f32
from bloonsim.match import powers as mp
from bloonsim.match.actions import ActivatePower, RejectReason, SendBloons
from bloonsim.match.config import Loadout, MatchConfig
from bloonsim.match.events import EventKind
from bloonsim.match.scenario import BloonSpec, PlayerSpec, Scenario, TowerSpec, build_state
from bloonsim.unknowns import UnknownsConfig

pytestmark = pytest.mark.needs_game_data

MODE, RULESET = "Assault", "ClassicRules"
TOWERS = ("BananaFarm", "DartMonkey", "MonkeyVillage")
FARM_AT = ((120.0, 160.0), (150.0, 200.0))

ECO = ("EconomyPower_EcoBoost", "EconomyPower_SaltedWounds", "EconomyPower_CashInjection",
       "EconomyPower_RubberToGold", "EconomyPower_BudgetBloons", "EconomyPower_CopyEco",
       "EconomyPower_ImprovedEcoBoost", "EconomyPower_EcoAmplifier", "EconomyPower_SuperEcoBoost",
       "EconomyPower_BetterSoil", "EconomyPower_FertileSoil", "EconomyPower_GeneticallyEnhancedCrops",
       "EconomyPower_DualEcoBoost")
INCOME_BOOSTS = ("EconomyPower_EcoBoost", "EconomyPower_ImprovedEcoBoost", "EconomyPower_SuperEcoBoost",
                 "EconomyPower_DualEcoBoost")
SOILS = ("EconomyPower_BetterSoil", "EconomyPower_FertileSoil", "EconomyPower_DualEcoBoost")


# ------------------------------------------------------------------------------------------------------------------
# helpers
# ------------------------------------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def egd(game_data_root):
    from bloonsim.data.gamedata import load_game_data

    return load_game_data(game_data_root, MODE, RULESET)


def eco_match(gd, powers=((), ()), *, round=5, towers=((), ()), bloons=((), ()), cash=(1e6, 1e6),  # noqa: A002
              income=(250.0, 250.0), uses=({}, {}), unknowns=None, natural_waves="none"):
    """A scenario match whose players own ``powers``; every power is ready (elapsed = MaxCooldown)."""
    from bloonsim.match.match import Match

    los = tuple(Loadout(TOWERS, powers=tuple(p)) for p in powers)
    cfg = MatchConfig(map_name="park", loadouts=los, seed=1, mode=MODE, ruleset=RULESET,
                      unknowns=unknowns or UnknownsConfig())
    players = tuple(PlayerSpec(cash=cash[i], income=income[i], lives=10**9, towers=tuple(towers[i]),
                               power_uses=dict(uses[i]),
                               power_elapsed={p: float(gd.powers[p].max_cooldown) for p in powers[i]})
                    for i in (0, 1))
    sc = Scenario(config=cfg, round=round, time_into_round=0.0, players=players, bloons=bloons,
                  natural_waves=natural_waves, trust_positions=True)
    return Match.from_state(build_state(sc, gd), gd)


def ctx_of(m, slot=0):
    from bloonsim.engine.phases import StepContext

    return StepContext(ms=m.state, gd=m.gd, tick=m.state.tick, slot=slot)


def activate(m, player, power):
    tick = m.tick
    a = ActivatePower(power)
    m.submit(player, [a])
    m.step()
    rs = [r for r in m.state.action_results if r.tick == tick and r.player == player and r.action == a]
    assert rs
    return rs[-1]


def task_params(gd, power, ttype):
    w = mp.power_weapon(gd, gd.powers[power])
    return next(t.params for t in w.tasks if t.type == ttype)


def events(m, kind, since=0, player=None):
    return [e for e in m.state.events.events if e.kind is kind and e.tick >= since
            and (player is None or e.player == player)]


def live(side, kind):
    return [t for t in list(side.tasks.values()) + list(side.pending_tasks) if t.kind == kind and t.alive]


def ready_again(m, player, power):
    """Skip the cooldown and the global lock (test convenience)."""
    t = mp.tracker(m.state, player, power)
    t.elapsed = f32(float(m.gd.powers[power].max_cooldown))
    m.state.players[player].global_power_lock = 0.0


def ticks_until(threshold: float) -> int:
    """Float32 sum of dt reaching ``threshold`` (number of additions)."""
    from bloonsim.constants import DT

    t, n = f32(0.0), 0
    while not t >= f32(threshold):
        t, n = f32(t + DT), n + 1
    return n


def add_bloons(m, slot, type_name, n, *, leak=False):
    from bloonsim.engine.bloons import add_bloon

    side = m.state.sides[slot]
    ctx = ctx_of(m, slot)
    ids = [add_bloon(side, m.gd, ctx, type_name, sent=True, camo=False, regrow=False) for _ in range(n)]
    if leak:
        b = side.bloons
        for bid in ids:
            b.distance[b.row_of(bid)] = np.float32(1e6)
    return ids


def pop_now(m, slot, ids):
    b = m.state.sides[slot].bloons
    for bid in ids:
        r = b.row_of(bid)
        b.health[r] = np.float32(0.0)
        b.popped[r] = True


def start_round(m, r):
    from bloonsim.match import rounds

    rounds.start_round(m.state, m.gd, ctx_of(m, None), r)


# ------------------------------------------------------------------------------------------------------------------
# uses, cooldowns, dispatch (data: Count, MaxCooldown, PowerGlobalCooldown)
# ------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("power", ECO)
def test_uses_cooldown_and_global_lock_from_data(egd, power):
    pd = egd.powers[power]
    assert pd.category == "Economy" and pd.placement_mode == "InstantUse"
    m = eco_match(egd, ((power,), ()), towers=((TowerSpec("BananaFarm", *FARM_AT[0]),), ()),
                  uses=({power: pd.count - 1}, {}))
    r = activate(m, 0, power)
    assert r.accepted, r
    assert not [e for e in events(m, EventKind.UNIMPLEMENTED) if e.data["what"] != "PowerEnergyCost"]
    t = mp.tracker(m.state, 0, power)
    assert t.uses == pd.count and t.elapsed == f32(m.dt)  # Use() zeroed it, then that tick's PROFILE phase ran
    ready_again(m, 0, power)
    assert activate(m, 0, power).reason is RejectReason.POWER_NO_USES
    m2 = eco_match(egd, ((power,), ()))
    assert activate(m2, 0, power).accepted
    if pd.count < 2:
        assert activate(m2, 0, power).reason is RejectReason.POWER_NO_USES  # checked before the lock
        return
    lock = float(egd.rules.power_global_cooldown)
    if lock > 0:
        assert activate(m2, 0, power).reason is RejectReason.POWER_LOCKED
    m2.state.players[0].global_power_lock = 0.0
    assert activate(m2, 0, power).reason is RejectReason.POWER_NOT_READY
    assert mp.cooldown_of(m2.state, egd, 0, power) == f32(float(pd.max_cooldown))


# ------------------------------------------------------------------------------------------------------------------
# IncomeChange: Eco Boost, Improved Eco Boost, Super Eco Boost, Dual Eco Boost
# ------------------------------------------------------------------------------------------------------------------

def _boost(gd, power, rnd):
    p = task_params(gd, power, "IncomeChange")
    rf = f32(float(rnd)) if rnd > 0 else 1.0
    return float(f32(f32(float(gd.rules.bonus_income_mul)) * f32(f32(float(p["MoneyPerRound"])) * rf)))


@pytest.mark.parametrize("power", INCOME_BOOSTS)
@pytest.mark.parametrize("rnd", [0, 1, 7, 23])
def test_income_boost_adds_money_per_round_times_round(egd, power, rnd):
    m = eco_match(egd, ((power,), ()), round=rnd)
    p0, p1 = m.state.players
    assert activate(m, 0, power).accepted
    assert p0.income == 250.0 + _boost(egd, power, rnd)
    assert p1.income == 250.0  # TargetingSide Self
    t0 = m.tick
    m.step(400)
    paid = events(m, EventKind.INCOME_PAID, since=t0, player=0)
    assert paid and paid[0].data["amount"] == p0.income  # the next 6 s payout pays the boosted income


def test_income_boosts_stack_with_the_round_of_each_cast(egd):
    power = "EconomyPower_EcoBoost"
    m = eco_match(egd, ((power,), ()), round=4)
    assert activate(m, 0, power).accepted
    start_round(m, 9)
    ready_again(m, 0, power)
    assert activate(m, 0, power).accepted
    assert m.state.players[0].income == 250.0 + _boost(egd, power, 4) + _boost(egd, power, 9)


# ------------------------------------------------------------------------------------------------------------------
# Copy Eco
# ------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("own,opp", [(250.0, 400.0), (250.0, 900.0), (600.0, 400.0), (400.0, 400.0)])
def test_copy_eco_copies_opponent_income_capped_never_reduces(egd, own, opp):
    power = "EconomyPower_CopyEco"
    p = task_params(egd, power, "IncomeChange")
    cap = float(p["CopyCap"])
    mm = float(f32(float(p["MoneyMultiplier"])))
    m = eco_match(egd, ((power,), ()), income=(own, opp))
    assert activate(m, 0, power).accepted
    new = cap if mm * opp > cap else opp * mm
    expected = own if (p.get("NeverReduce") and own > new) else new
    assert m.state.players[0].income == expected
    assert m.state.players[1].income == opp


def test_copy_eco_reads_the_mirror_income_from_net_ticks(egd):
    """The caster's client copies its mirror of the opponent (the last net-tick income), not the live value."""
    power = "EconomyPower_CopyEco"
    m = eco_match(egd, ((power,), ()), income=(250.0, 300.0))
    m.step(int(round(2.0 / m.dt)) + 5)  # one net tick delivered
    assert m.state.players[0].synced_opponent_income == 300.0
    m.state.players[1].income = 500.0  # changed after the last net tick
    assert activate(m, 0, power).accepted
    assert m.state.players[0].income == 300.0
    m2 = eco_match(egd, ((power,), ()), income=(250.0, 300.0),
                   unknowns=UnknownsConfig(copy_eco_opponent_income="true"))
    m2.step(int(round(2.0 / m2.dt)) + 5)
    m2.state.players[1].income = 500.0
    assert activate(m2, 0, power).accepted
    assert m2.state.players[0].income == min(500.0, float(task_params(egd, power, "IncomeChange")["CopyCap"]))


# ------------------------------------------------------------------------------------------------------------------
# MoneyChange: Cash Injection
# ------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("rnd", [0, 3, 19, 20, 35])
def test_cash_injection_pays_money_per_round_capped(egd, rnd):
    power = "EconomyPower_CashInjection"
    p = task_params(egd, power, "MoneyChange")
    m = eco_match(egd, ((power,), ()), round=rnd)
    c0, i0 = m.state.players[0].cash, m.state.players[0].income
    assert activate(m, 0, power).accepted
    rf = f32(float(rnd)) if rnd > 0 else 1.0
    v = f32(f32(float(p["MoneyPerRound"])) * rf)
    mx = f32(float(p["MaxMoney"]))
    expected = float(v if mx > v else mx)
    assert m.state.players[0].cash - c0 == expected
    assert m.state.players[0].income == i0
    ev = [e for e in events(m, EventKind.CASH_CHANGED, player=0) if e.data["source"] == "power"]
    assert [e.data["amount"] for e in ev] == [expected]


# ------------------------------------------------------------------------------------------------------------------
# IncomeOverTime: Eco Amplifier
# ------------------------------------------------------------------------------------------------------------------

def test_eco_amplifier_doubles_exactly_the_next_payout(egd):
    power = "EconomyPower_EcoAmplifier"
    p = task_params(egd, power, "IncomeOverTime")
    mult = f32(float(p["IncomeMultiplier"]))
    m = eco_match(egd, ((power,), ()), income=(270.0, 250.0))
    pl = m.state.players[0]
    assert activate(m, 0, power).accepted
    assert pl.income_multiplier == mult and pl.income == 270.0
    m.step(int(p["NumPersists"]) * 360 + 400)
    paid = [e.data["amount"] for e in events(m, EventKind.INCOME_PAID, player=0)]
    n = int(p["NumPersists"])
    assert paid[:n] == [270.0 * float(mult)] * n and paid[n] == 270.0
    assert pl.income_multiplier == 1.0 and pl.income == 270.0
    assert not live(m.state.sides[0], "income_over_time")
    other = [e.data["amount"] for e in events(m, EventKind.INCOME_PAID, player=1)]
    assert other and set(other) == {250.0}


def test_eco_amplifier_payout_tick_is_the_regular_one(egd):
    """The multiplier changes only the amount: the doubled payout falls on the normal 6 s tick (FixedProcess)."""
    power = "EconomyPower_EcoAmplifier"
    m = eco_match(egd, ((power,), ()))
    ref = eco_match(egd, ((power,), ()))
    assert activate(m, 0, power).accepted
    ref.step(1)
    m.step(800)
    ref.step(799)
    a = [e.tick for e in events(m, EventKind.INCOME_PAID, player=0)]
    b = [e.tick for e in events(ref, EventKind.INCOME_PAID, player=0)]
    assert a == b and a


# ------------------------------------------------------------------------------------------------------------------
# GiveCashForLeaks: Salted Wounds (TargetingSide Opponent)
# ------------------------------------------------------------------------------------------------------------------

def _salted(egd, latency=0.0):
    power = "EconomyPower_SaltedWounds"
    m = eco_match(egd, ((power,), ()), unknowns=UnknownsConfig(network_latency_s=latency))
    assert activate(m, 0, power).accepted
    for _ in range(200):  # the victim's copy starts when the power message arrives
        if live(m.state.sides[1], "cash_for_leaks"):
            break
        m.step()
    return m, task_params(egd, power, "GiveCashForLeaks")


def _true_rbe(gd, name):
    from bloonsim.engine.bloons import true_rbe

    m = gd.bloons[name]
    return true_rbe(gd, name, float(m.initial_health))


def test_salted_wounds_pays_the_caster_income_per_leaked_rbe(egd):
    m, p = _salted(egd)
    payer = live(m.state.sides[0], "cash_for_leaks")
    reporter = live(m.state.sides[1], "cash_for_leaks")
    assert len(payer) == 1 and not payer[0].reporter and len(reporter) == 1 and reporter[0].reporter
    p0, p1 = m.state.players
    i0, i1, lives1 = p0.income, p1.income, p1.lives
    add_bloons(m, 1, "Red", 3, leak=True)
    m.step(int(round(1.2 / m.dt)) + 2)
    gain = min(float(p["IncomePerRBE"]) * 3 * _true_rbe(egd, "Red") + float(p["IncomePerLeak"]) * 3,
               float(p["IncomeCap"]))
    assert p0.income == i0 + gain
    assert p1.income == i1 and p1.lives == lives1 - 3  # the victim still loses its lives normally
    assert not [e for e in events(m, EventKind.CASH_CHANGED, player=0) if e.data["source"] == "per_leak"]


def test_salted_wounds_income_is_capped_per_use(egd):
    m, p = _salted(egd)
    i0 = m.state.players[0].income
    add_bloons(m, 1, "Ceramic", 2, leak=True)
    m.step(int(round(1.2 / m.dt)) + 2)
    assert float(p["IncomePerRBE"]) * 2 * _true_rbe(egd, "Ceramic") > float(p["IncomeCap"])
    assert m.state.players[0].income == i0 + float(p["IncomeCap"])
    add_bloons(m, 1, "Red", 2, leak=True)
    m.step(int(round(1.2 / m.dt)) + 2)
    assert m.state.players[0].income == i0 + float(p["IncomeCap"])


def test_salted_wounds_ends_after_duration_time(egd):
    m, p = _salted(egd)
    dur = float(p["DurationTime"])
    m.step(int(math.ceil((dur + 1.5) / m.dt)))
    assert not live(m.state.sides[1], "cash_for_leaks") and not live(m.state.sides[0], "cash_for_leaks")
    assert "leak_observers" not in m.state.sides[1].stats
    i0 = m.state.players[0].income
    add_bloons(m, 1, "Red", 3, leak=True)
    m.step(120)
    assert m.state.players[0].income == i0


def test_salted_wounds_reports_once_per_second(egd):
    """The victim's copy reports every 1 s (timer 1.0 counted down by dt, sent at 0 > timer), even with no leak."""
    from bloonsim.constants import DT

    m, p = _salted(egd)
    t_r = m.tick - 1  # tick in which the victim's copy was created (it first runs in that tick's TASKS phase)
    add_bloons(m, 1, "Red", 1, leak=True)
    m.step(int(round(3.5 / m.dt)))
    timer, k = f32(1.0), 0
    while not 0.0 > timer:
        timer, k = f32(timer - DT), k + 1
    ch = [e for e in events(m, EventKind.INCOME_CHANGED, player=0) if e.data.get("source") == "per_leak"]
    # sent in the k-th Process (tick t_r + k - 1), delivered at the next tick boundary (latency 0)
    assert [e.tick for e in ch] == [t_r + k]
    rep = live(m.state.sides[1], "cash_for_leaks")[0]
    assert rep.batch_leaks == 0 and rep.total_leaks == 1


def test_salted_wounds_from_the_opponent_side(egd):
    """Player 1 casting pays player 1 for player 0's leaks."""
    power = "EconomyPower_SaltedWounds"
    p = task_params(egd, power, "GiveCashForLeaks")
    m = eco_match(egd, ((), (power,)))
    assert activate(m, 1, power).accepted
    m.step(2)
    i1 = m.state.players[1].income
    add_bloons(m, 0, "Red", 2, leak=True)
    m.step(int(round(1.2 / m.dt)) + 2)
    assert m.state.players[1].income == i1 + float(p["IncomePerRBE"]) * 2 * _true_rbe(egd, "Red")
    assert m.state.players[0].income == 250.0


# ------------------------------------------------------------------------------------------------------------------
# GrantCashPerPop: Rubber to Gold
# ------------------------------------------------------------------------------------------------------------------

def test_rubber_to_gold_pays_amount_per_pop_on_the_casters_field(egd):
    power = "EconomyPower_RubberToGold"
    p = task_params(egd, power, "GrantCashPerPop")
    m = eco_match(egd, ((power,), ()))
    assert activate(m, 0, power).accepted
    c0, c1 = m.state.players[0].cash, m.state.players[1].cash
    mine = add_bloons(m, 0, "Red", 5)
    theirs = add_bloons(m, 1, "Red", 4)
    pop_now(m, 0, mine)
    pop_now(m, 1, theirs)
    m.step()
    amt = float(f32(float(p["Amount"])))
    pops = [e for e in events(m, EventKind.CASH_CHANGED, player=0) if e.data["source"] == "pop"]
    assert [e.data["amount"] for e in pops] == [amt] * 5
    assert m.state.players[0].cash == c0 + 5 * amt
    assert m.state.players[1].cash == c1


def test_rubber_to_gold_counts_every_layer_pop(egd):
    power = "EconomyPower_RubberToGold"
    amt = float(f32(float(task_params(egd, power, "GrantCashPerPop")["Amount"])))
    m = eco_match(egd, ((power,), ()))
    assert activate(m, 0, power).accepted
    ids = add_bloons(m, 0, "Blue", 1)
    pop_now(m, 0, ids)
    m.step()
    kids = [int(m.state.sides[0].bloons.id[i]) for i in range(m.state.sides[0].bloons.n)
            if m.state.sides[0].bloons.alive[i]]
    pop_now(m, 0, kids)
    m.step()
    pops = [e for e in events(m, EventKind.CASH_CHANGED, player=0) if e.data["source"] == "pop"]
    assert len(pops) == 1 + len(kids) and all(e.data["amount"] == amt for e in pops)


def test_rubber_to_gold_window_ends_at_duration(egd):
    """Process tests ``elapsed >= Duration`` before adding dt: pops in the BLOONS phase of the K-th tick after the
    cast still pay (K = float32 ticks to reach Duration), pops one tick later do not."""
    power = "EconomyPower_RubberToGold"
    p = task_params(egd, power, "GrantCashPerPop")
    k = ticks_until(float(p["Duration"]))
    for extra, paid in ((0, True), (1, False)):
        m = eco_match(egd, ((power,), ()))
        t_cast = m.tick
        assert activate(m, 0, power).accepted
        m.step(t_cast + k - m.tick)  # next tick to run is t_cast + k
        assert m.tick == t_cast + k
        m.step(extra)
        ids = add_bloons(m, 0, "Red", 1)
        pop_now(m, 0, ids)
        t = m.tick
        m.step()
        got = [e for e in events(m, EventKind.CASH_CHANGED, since=t, player=0) if e.data["source"] == "pop"]
        assert bool(got) is paid, (extra, k)
    assert not live(m.state.sides[0], "cash_per_pop") and "pop_observers" not in m.state.sides[0].stats


def test_rubber_to_gold_cap_is_the_constructor_default(egd):
    from bloonsim.engine.tasks import powers_economy as pe

    power = "EconomyPower_RubberToGold"
    m = eco_match(egd, ((power,), ()))
    assert activate(m, 0, power).accepted
    st = live(m.state.sides[0], "cash_per_pop")[0]
    assert st.cap == pe.GRANT_CASH_PER_POP_CAP
    st.given = f32(st.cap - 1.0)  # one dollar left
    ids = add_bloons(m, 0, "Red", 2)
    pop_now(m, 0, ids)
    m.step()
    pops = [e.data["amount"] for e in events(m, EventKind.CASH_CHANGED, player=0) if e.data["source"] == "pop"]
    assert pops == [1.0]
    m.step()
    assert not live(m.state.sides[0], "cash_per_pop")


# ------------------------------------------------------------------------------------------------------------------
# ApplyBloonSpawnModifier cost / eco factors: Budget Bloons
# ------------------------------------------------------------------------------------------------------------------

def _sends(gd, rnd, positive=True):
    from bloonsim.match.sends import is_moab_class, unlock_round

    out = [d for d in gd.sends if unlock_round(gd, d) <= rnd and not is_moab_class(gd, d.bloon)
           and ((d.income_change >= 0) if positive else (d.income_change < 0))]
    return out


def test_budget_bloons_registers_its_modifier_on_the_casters_field(egd):
    """The modifier lives in the caster's own bloon manager for Duration (float32 countdown, ES §9.3 lifetime) and
    exposes its factors as ``SpawnModifierInstance.params`` (what ``match.sends`` reads)."""
    power = "EconomyPower_BudgetBloons"
    p = task_params(egd, power, "ApplyBloonSpawnModifier")
    m = eco_match(egd, ((power,), ()), round=30)
    assert activate(m, 0, power).accepted
    mods = m.state.sides[0].spawn_modifiers
    assert len(mods) == 1 and not m.state.sides[1].spawn_modifiers
    assert mods[0].params["BloonCostMultiplier"] == p["BloonCostMultiplier"]
    assert mods[0].params["IncomeNegativeMultiplier"] == p["IncomeNegativeMultiplier"]
    assert mods[0].owner_player == 0 and mods[0].affects == 4  # PlayerSent
    m.step(ticks_until(float(p["Duration"])) + 5)
    assert not m.state.sides[0].spawn_modifiers


def test_budget_bloons_halves_the_casters_send_prices_for_its_duration(egd):
    from bloonsim.match import sends
    from bloonsim.match.sends import quote

    if not hasattr(sends, "send_cost_multiplier"):
        pytest.skip("the spawn-modifier price term is applied by pw-bloon's send_cost_multiplier (after the merge)")
    power = "EconomyPower_BudgetBloons"
    p = task_params(egd, power, "ApplyBloonSpawnModifier")
    rnd = 30
    m = eco_match(egd, ((power,), ()), round=rnd)
    d = _sends(egd, rnd)[0]
    q0 = quote(m.state, egd, 0, d.name, False, False)
    qc0 = quote(m.state, egd, 0, d.name, True, True)
    assert activate(m, 0, power).accepted
    q = quote(m.state, egd, 0, d.name, False, False)
    k = f32(f32(1.0) * f32(float(p["BloonCostMultiplier"])))
    assert q.cost == f32(k * f32(d.cost)) and q.cost < q0.cost
    assert q.income_change == q0.income_change  # positive eco: IncomePositiveMultiplier (absent = 1)
    qc = quote(m.state, egd, 0, d.name, True, True)
    t = f32(k * f32(egd.rules.camo_cost_mod))
    t = f32(t * f32(egd.rules.regen_cost_mod))
    assert qc.cost == f32(t * f32(d.cost)) and qc.cost < qc0.cost
    assert quote(m.state, egd, 1, d.name, False, False).cost == q0.cost  # the opponent's prices are untouched
    c0 = m.state.players[0].cash
    tick = m.tick
    m.submit(0, [SendBloons(d.name)])
    m.step()
    res = [r for r in m.state.action_results if r.tick == tick and r.player == 0][-1]
    assert res.accepted and m.state.players[0].cash == c0 - float(q.cost)
    m.step(ticks_until(float(p["Duration"])) + 5)
    assert quote(m.state, egd, 0, d.name, False, False).cost == q0.cost


def test_budget_bloons_halves_negative_eco_only(egd):
    from bloonsim.match.sends import quote

    power = "EconomyPower_BudgetBloons"
    p = task_params(egd, power, "ApplyBloonSpawnModifier")
    rnd = 60
    neg = _sends(egd, rnd, positive=False)
    if not neg:
        pytest.skip("no send with a negative income change in the data")
    m = eco_match(egd, ((power,), ()), round=rnd)
    d = neg[0]
    q0 = quote(m.state, egd, 0, d.name, False, False)
    assert activate(m, 0, power).accepted
    q = quote(m.state, egd, 0, d.name, False, False)
    assert q.income_change == f32(q0.income_change * f32(float(p["IncomeNegativeMultiplier"])))


def test_budget_bloons_runs_natively(egd):
    """[package 8] Budget Bloons' spawn modifier is native: fs_match.cpp do_send applies match.sends.quote's
    spawn-modifier price / eco factors (fs_powers.cpp pw_send_cost_mult / pw_send_eco); sends priced under it stay
    digest-equal."""
    from bloonsim import fast
    from bloonsim.fast.bridge import check_supported
    from bloonsim.match.actions import SendBloons
    from bloonsim.match.match import Match
    from bloonsim.match.snapshot import clone_state, state_digest

    power = "EconomyPower_BudgetBloons"
    m = eco_match(egd, ((power,), ()), round=30)
    assert activate(m, 0, power).accepted
    assert check_supported(m.state, egd) is None
    if not fast.available():
        return
    py = Match.from_state(clone_state(m.state), egd)
    r = fast.Rollout(clone_state(m.state), egd, require_native=True)
    for i, (camo, regrow) in enumerate(((False, False), (True, False), (True, True))):
        a = SendBloons("RedGroup1", camo=camo, regrow=regrow)
        py.submit(0, [a], at_tick=py.tick + 1 + i)
        r.submit(0, a, at_tick=py.tick + 1 + i)
    for _ in range(60):
        py.step(1)
        r.step(1)
        assert r.digest() == state_digest(py.state), py.tick
    assert r.python_ticks == 0


# ------------------------------------------------------------------------------------------------------------------
# TowerModifier with RoundDuration: Better Soil, Fertile Soil, Dual Eco Boost
# ------------------------------------------------------------------------------------------------------------------

def _soil_value(gd, power, base=60.0):
    mod = task_params(gd, power, "TowerModifier")["Modifier"]["CollectableMoney"]
    return float(math.trunc(f32(f32(base * float(mod[0])) + float(mod[1]))))


def _farm_value(tower, base=60.0):
    from bloonsim.engine.modifiers import effective_value

    return float(effective_value(tower, "CollectableMoney", base))


@pytest.mark.parametrize("power", SOILS)
def test_soil_boosts_farm_collectables_for_round_duration_rounds(egd, power):
    p = task_params(egd, power, "TowerModifier")
    rd = int(p["RoundDuration"])
    r0 = 6
    m = eco_match(egd, ((power,), ()), round=r0,
                  towers=((TowerSpec("BananaFarm", *FARM_AT[0]),), (TowerSpec("BananaFarm", *FARM_AT[0]),)))
    farm = next(iter(m.state.sides[0].towers.values()))
    enemy_farm = next(iter(m.state.sides[1].towers.values()))
    assert _farm_value(farm) == 60.0
    assert activate(m, 0, power).accepted
    assert _farm_value(farm) == _soil_value(egd, power) > 60.0
    assert _farm_value(enemy_farm) == 60.0
    for r in range(r0 + 1, r0 + rd):
        start_round(m, r)
        m.step()
        assert _farm_value(farm) == _soil_value(egd, power), r
    start_round(m, r0 + rd)
    m.step()
    assert _farm_value(farm) == 60.0
    assert not live(m.state.sides[0], "tower_modifier_round_duration")


@pytest.mark.parametrize("power", SOILS)
def test_soil_reaches_farms_bought_later_and_does_not_stack(egd, power):
    from bloonsim.engine import towers

    m = eco_match(egd, ((power,), ()), round=6, towers=((TowerSpec("BananaFarm", *FARM_AT[0]),), ()))
    side = m.state.sides[0]
    assert activate(m, 0, power).accepted
    new = towers.create_tower(side, egd, ctx_of(m), "BananaFarm", *FARM_AT[1], owner=0, price_paid=0.0)
    m.step()
    assert _farm_value(new) == _soil_value(egd, power)
    ready_again(m, 0, power)
    assert activate(m, 0, power).accepted
    level = int(task_params(egd, power, "TowerModifier")["PriorityLevel"])
    for t in side.towers.values():
        assert len([x for x in t.modifiers if x.level == level]) == 1  # Stackable false: the level is replaced
        assert _farm_value(t) == _soil_value(egd, power)


def test_soil_collected_banana_pays_the_boosted_value(egd):
    from bloonsim.engine import collectables as col

    power = "EconomyPower_BetterSoil"
    m = eco_match(egd, ((power,), ()), round=6, towers=((TowerSpec("BananaFarm", *FARM_AT[0]),), ()))
    farm = next(iter(m.state.sides[0].towers.values()))
    assert activate(m, 0, power).accepted
    assert col._collect_amount(farm, 60.0, 1.0) == _soil_value(egd, power)


def test_dual_eco_boost_also_adds_income(egd):
    power = "EconomyPower_DualEcoBoost"
    m = eco_match(egd, ((power,), ()), round=8, towers=((TowerSpec("BananaFarm", *FARM_AT[0]),), ()))
    assert activate(m, 0, power).accepted
    assert m.state.players[0].income == 250.0 + _boost(egd, power, 8)


def test_round_duration_anchor_first_cast_knob(egd):
    """``eco_round_duration_anchor="first_cast"``: a later cast keeps the first cast's end round."""
    power = "EconomyPower_BetterSoil"
    rd = int(task_params(egd, power, "TowerModifier")["RoundDuration"])
    m = eco_match(egd, ((power,), ()), round=6, towers=((TowerSpec("BananaFarm", *FARM_AT[0]),), ()),
                  unknowns=UnknownsConfig(eco_round_duration_anchor="first_cast"))
    assert activate(m, 0, power).accepted
    start_round(m, 6 + rd - 1)
    ready_again(m, 0, power)
    assert activate(m, 0, power).accepted
    ends = {t.end_round for t in live(m.state.sides[0], "tower_modifier_round_duration")}
    assert ends == {6 + rd}


# ------------------------------------------------------------------------------------------------------------------
# WeaponBurstFire: Genetically Enhanced Crops
# ------------------------------------------------------------------------------------------------------------------

def test_gec_fires_every_farm_max_shots_mult_times_max_shots(egd):
    from bloonsim.engine.towers import ctx_policy, spec as tower_spec

    power = "EconomyPower_GeneticallyEnhancedCrops"
    mult = f32(float(task_params(egd, power, "WeaponBurstFire")["MaxShotsMult"]))
    tw = ((TowerSpec("BananaFarm", *FARM_AT[0]), TowerSpec("BananaFarm", *FARM_AT[1]),
           TowerSpec("DartMonkey", 200.0, 120.0)), ())
    m = eco_match(egd, ((power,), ()), round=6, towers=tw)
    ref = eco_match(egd, ((power,), ()), round=6, towers=tw)  # same match without the cast (regular shots)
    side = m.state.sides[0]
    farms = [t for t in side.towers.values() if t.type_name == "BananaFarm"]
    t0 = m.tick
    m.step(1)
    ref.step(1)
    shots = {t.id: [ws.shots_this_round for ws in t.weapons] for t in farms}
    assert activate(m, 0, power).accepted
    ref.step(1)
    ref_farms = [t for t in ref.state.sides[0].towers.values() if t.type_name == "BananaFarm"]
    # the shot counter is restored after the burst: the regular round shots continue exactly as without the cast
    assert [[ws.shots_this_round for ws in t.weapons] for t in farms] == \
           [[ws.shots_this_round for ws in t.weapons] for t in ref_farms]
    n_ticks = int(round(2.5 / m.dt))  # RandomFire waits up to 2 s
    m.step(n_ticks)
    ref.step(n_ticks)
    got = events(m, EventKind.COLLECTABLE_SPAWNED, since=t0)
    base = events(ref, EventKind.COLLECTABLE_SPAWNED, since=t0)
    for t in farms:
        max_shots = int(tower_spec(egd, t, ctx_policy(ctx_of(m))).weapons[0].params["MaxShots"])
        n = math.trunc(f32(mult * f32(float(max_shots))))
        extra = len([e for e in got if e.data["tower"] == t.id]) - len([e for e in base if e.data["tower"] == t.id])
        assert extra == n, (t.id, extra, n)
    assert not [e for e in got if e.data["tower"] not in shots]


# ------------------------------------------------------------------------------------------------------------------
# engine integration: C++ routing, fork determinism
# ------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("power", ["EconomyPower_EcoAmplifier", "EconomyPower_RubberToGold",
                                   "EconomyPower_SaltedWounds", "EconomyPower_BetterSoil"])
def test_live_eco_effects_run_natively(egd, power):
    """[package 8] The live Economy effects run in fs_powers.cpp: a state holding one is native, and a strict C++
    Rollout from it stays digest-equal to the Python engine every tick over several rounds (Better Soil's
    RoundDuration companion ends its CollectableMoney modifier three rounds later)."""
    from bloonsim import fast
    from bloonsim.fast.bridge import check_supported
    from bloonsim.match.match import Match
    from bloonsim.match.snapshot import clone_state, state_digest

    if not fast.available():
        pytest.skip("bloonsim._cfull is not built (python tools/build_core.py)")
    m = eco_match(egd, ((power,), ()), round=6, natural_waves="from_round",
                  towers=((TowerSpec("BananaFarm", *FARM_AT[0]),), ()))
    assert activate(m, 0, power).accepted
    assert check_supported(m.state, egd) is None
    py = Match.from_state(clone_state(m.state), egd)
    r = fast.Rollout(clone_state(m.state), egd, require_native=True)
    r0 = m.state.sides[0].round.round
    left = 120  # ticks still run once round r0 + 3 has started
    for _ in range(15000):
        py.step(1)
        r.step(1)
        assert r.digest() == state_digest(py.state), py.tick
        if py.state.sides[0].round.round >= r0 + 3:
            left -= 1
            if left == 0:
                break
    assert r.python_ticks == 0
    assert left == 0


def test_fork_is_deterministic_with_eco_tasks_alive(egd):
    from bloonsim.match.snapshot import state_digest

    m = eco_match(egd, (("EconomyPower_SaltedWounds", "EconomyPower_RubberToGold", "EconomyPower_EcoAmplifier"),
                        ()), round=6, natural_waves="from_round")
    for pw in ("EconomyPower_SaltedWounds", "EconomyPower_RubberToGold", "EconomyPower_EcoAmplifier"):
        m.state.players[0].global_power_lock = 0.0
        assert activate(m, 0, pw).accepted
    f = m.fork()
    m.step(600)
    f.step(600)
    assert state_digest(m.state) == state_digest(f.state)


def test_new_knob_defaults_keep_digests(egd):
    """The pw-eco knobs are digested only when set (``metadata={"digest": "unless_default"}``)."""
    from bloonsim.match.snapshot import state_digest

    a = eco_match(egd)
    b = eco_match(egd, unknowns=dataclasses.replace(UnknownsConfig(), eco_round_duration_anchor="cast"))
    assert state_digest(a.state) == state_digest(b.state)
