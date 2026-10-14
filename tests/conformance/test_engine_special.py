"""Banana Farm, Monkey Bank, Village, statuses (WORK_BREAKDOWN §2 WS4 "Banana Farm", "Bank", "Village",
"Statuses"; ES §5.7, §6.2, §6.4; research/towers/banana_farm.md)."""

from __future__ import annotations

import pytest

from bloonsim.constants import STATUS_FLAGS
from bloonsim.data.towers import TaskSpec
from bloonsim.match.actions import CollectAt, WithdrawBank

from . import _oracle as O
from ._support import (assert_confirmed, bloon_ids, bloon_type, find_tasks, live_tasks, only_tower, pending,
                       point_at, route_def, row_of, run, scenario_match, step_ctx, submit_and_step)

pytestmark = pytest.mark.conformance


def _tspec(type_name, x, y, seq=()):
    from bloonsim.match.scenario import TowerSpec

    return TowerSpec(type_name=type_name, x=x, y=y, upgrade_seq=tuple(seq))


def _farm_match(gd, seq=(), round=1):
    m = scenario_match(gd, round=round, towers=((_tspec("BananaFarm", 120.0, 160.0, seq),), ()),
                       loadout=("BananaFarm", "DartMonkey", "MonkeyVillage"))
    side = m.state.sides[0]
    return m, side, only_tower(side, "BananaFarm")


def _until_round(m, r, max_ticks=3000):
    for _ in range(max_ticks):
        if m.state.round.current >= r:
            return m.tick
        m.step()
    raise AssertionError(f"round {r} did not start")


def _collectables(side):
    return [t for t in live_tasks(side) if getattr(t, "kind", None) == "collectable" and t.alive]


# ---------------------------------------------------------------------------------------------------------------
# Banana Farm (ES §6.4)
# ---------------------------------------------------------------------------------------------------------------


def _farm_shot_ticks(m, farm, n):
    shots, last = [], farm.weapons[0].shots_this_round
    for _ in range(n):
        t = m.tick
        m.step()
        s = farm.weapons[0].shots_this_round
        if s > last:
            shots.append(t)
        last = s
    return shots


def test_farm_two_shots_at_half_window_and_window(gd):
    m, side, farm = _farm_match(gd)
    start = _until_round(m, 2) - 1  # index of the round-2 start tick
    shots = _farm_shot_ticks(m, farm, 1200)
    window = gd.rounds[2].spawn_window(gd.rules)
    cd, fd = O.weapon_interval_ticks(window / 2, 0.0)
    expected = [start + cd + fd, start + 2 * (cd + fd)]
    assert len(shots) == 2
    assert all(abs(a - b) <= 1 for a, b in zip(shots, expected)), (shots, expected)


@pending("ES#29", "knob:farm_between_rounds", reason="exact banana shot ticks and the farm placed between rounds")
def test_farm_shot_ticks_game_confirmed(gd):
    m, side, farm = _farm_match(gd)
    start = _until_round(m, 2) - 1
    shots = _farm_shot_ticks(m, farm, 1200)
    assert_confirmed("ES#29", [s - start for s in shots])


def test_banana_value_and_collection(gd):
    m, side, farm = _farm_match(gd)
    _until_round(m, 2)
    for _ in range(1200):
        m.step()
        if _collectables(side):
            break
    c = _collectables(side)[0]
    assert c.value == 60  # trunc(lerp([60, 60], u) x CollectableIncomeMul 1.0)
    # [merge] RE-ECO spawns pickups at the farm (fire position), so several can lie within one touch radius: every
    # pickup within its CollectionRadius of the touch is collected (60 each).
    near = [o for o in _collectables(side) if (o.x - c.x) ** 2 + (o.y - c.y) ** 2 <= o.collection_radius ** 2]
    assert all(o.value == 60 for o in near)
    cash = m.state.players[0].cash
    assert submit_and_step(m, 0, CollectAt(c.x, c.y)).accepted
    assert m.state.players[0].cash - cash == 60 * len(near)


def test_valuable_bananas_pay_90(gd):
    m, side, farm = _farm_match(gd, seq=(1, 1))
    _until_round(m, 2)
    for _ in range(1200):
        m.step()
        if _collectables(side):
            break
    c = _collectables(side)[0]
    cash = m.state.players[0].cash
    assert submit_and_step(m, 0, CollectAt(c.x, c.y)).accepted
    assert m.state.players[0].cash - cash == 90


def test_uncollected_banana_vanishes_after_15s(gd):
    m, side, farm = _farm_match(gd)
    _until_round(m, 2)
    old = {id(c) for c in _collectables(side)}  # bananas of the between-round shots (knob farm_between_rounds)
    for _ in range(1200):
        m.step()
        if [c for c in _collectables(side) if id(c) not in old]:
            break
    c = [c for c in _collectables(side) if id(c) not in old][0]
    born = m.tick
    cash = m.state.players[0].cash
    for _ in range(1000):
        m.step()
        if not c.alive or c not in live_tasks(side):
            break
    assert abs((m.tick - born) - O.ticks_until(15.0)) <= 1
    gained = m.state.players[0].cash - cash  # only income payments: GivesCashWhenExpired defaults to false
    assert gained % m.state.players[0].income == 0


# ---------------------------------------------------------------------------------------------------------------
# Monkey Bank
# ---------------------------------------------------------------------------------------------------------------


def _bank_round(gd, seq=(1, 1, 1)):
    """Run round 2 of a bank farm, popping field 0's natural bloons as they appear so the round completes (idle,
    it would end by the fail-safe instead). Returns (match, farm, income at round start, balance at round start,
    balance just before this field's round completion)."""
    from bloonsim.engine.bloons import remove_bloon
    from bloonsim.match.events import EventKind

    from ._support import bloon_ids, row_of

    m, side, farm = _farm_match(gd, seq=seq)
    _until_round(m, 2)
    income0, b0 = m.state.players[0].income, farm.bank.balance
    for _ in range(4000):
        for i in list(bloon_ids(side)):
            remove_bloon(side, row_of(side, i), counts_as_popped=True)
        b, t = farm.bank.balance, m.tick
        m.step()
        if any(e.kind is EventKind.ROUND_COMPLETED and 0 in (e.side, e.player) for e in m.state.events.since(t)):
            assert m.state.round.current == 2
            return m, farm, income0, b0, b
    raise AssertionError("round 2 never completed on field 0")


def test_bank_deposits_675_per_round(gd):
    """45 deposits of $15 per round. The shots are spread over CRound::GetDuration() plus wind-ups and the
    RandomFire 0-2 s delays (ES §6.4), so the last ones land after the field completed its round: count every
    deposit from round 2's start to round 3's start."""
    from bloonsim.match.events import EventKind

    m, side, farm = _farm_match(gd, seq=(1, 1, 1))
    start = _until_round(m, 2)
    _until_round(m, 3, max_ticks=4000)
    deps = [e.data["amount"] for e in m.state.events.since(start)
            if e.kind is EventKind.BANK_DEPOSITED and e.data.get("tower") == farm.id and e.tick < m.tick - 1]
    assert len(deps) == 45 and sum(deps) == pytest.approx(675.0)


def test_bank_income_change_at_round_start(gd):
    """[RE-ECO] CONFIRMED: the FiresOnRoundEnd IncomeChange (+30) fires at the ROUND START
    (CWeapon::HandleEvent(CRoundStartedEvent) 0x10036ca53; the CRoundEndedEvent handler @0x10036cbc8 is empty).
    Was test_bank_income_change_at_round_completion (the WS3/WS4 round-end model)."""
    m, farm, income0, b0, before = _bank_round(gd)
    assert m.state.players[0].income == income0  # nothing at this field's round completion
    inc = m.state.players[0].income
    _until_round(m, 3, max_ticks=4000)
    assert m.state.players[0].income - inc == pytest.approx(30.0)


def test_bank_interest_at_next_round_start(gd):
    """[RE-ECO] CONFIRMED (was the pending OQ:banana_farm#2 test): interest at the next ROUND START on the whole
    balance, ``trunc(f32(balance) * 1.1f)``, then the 5000 cap (CWeapon::HandleEvent(CRoundStartedEvent)
    0x10036c9c6-0x10036ca43); nothing at round completion."""
    import math

    from bloonsim.f32 import f32
    from bloonsim.match.events import EventKind

    m, farm, income0, b0, before = _bank_round(gd)
    assert farm.bank.balance >= before  # the round completion added no interest
    start = m.tick
    r3 = _until_round(m, 3, max_ticks=4000)
    ev = [e for e in m.state.events.since(start) if e.kind is EventKind.BANK_INTEREST and e.data["tower"] == farm.id]
    assert len(ev) == 1 and ev[0].data["before"] > 0 and ev[0].tick == r3 - 1
    b = ev[0].data["before"]
    assert ev[0].data["after"] == min(float(math.trunc(f32(f32(b) * f32(1.1)))), 5000.0)


def test_bank_cap_and_withdraw(gd):
    m, side, farm = _farm_match(gd, seq=(1, 1, 1))
    run(m, 2)
    assert farm.bank.max_money == 5000 and farm.bank.interest_multiplier == pytest.approx(1.1)
    farm.bank.balance = 1234.0
    cash = m.state.players[0].cash
    assert submit_and_step(m, 0, WithdrawBank(farm.id)).accepted
    assert m.state.players[0].cash - cash == pytest.approx(1234.0)
    assert farm.bank.balance == 0.0


# ---------------------------------------------------------------------------------------------------------------
# Village (ES §6.2): same-stat auras do not stack
# ---------------------------------------------------------------------------------------------------------------

STATS = ("TargetRange", "Cooldown", "FireDelay", "PoppingPower", "Cost", "AbilityCooldown")


def _dart_with_villages(gd, n):
    d = 300.0
    x, y = point_at(route_def(gd, "park", "left", 0).points, d)
    towers = (_tspec("DartMonkey", x, y),) + tuple(_tspec("MonkeyVillage", x + 25.0 * (i + 1), y + 25.0)
                                                    for i in range(n))
    m = scenario_match(gd, towers=(towers, ()))
    run(m, 2)
    dart = only_tower(m.state.sides[0], "DartMonkey")
    from bloonsim.engine.modifiers import effective_value

    return {s: effective_value(dart, s, 100.0) for s in STATS}


def test_two_villages_do_not_stack(gd):
    none, one, two = (_dart_with_villages(gd, n) for n in (0, 1, 2))
    assert one != none  # a village changes something
    assert two == one


# ---------------------------------------------------------------------------------------------------------------
# Statuses (ES §5.7)
# ---------------------------------------------------------------------------------------------------------------


@pytest.fixture
def zoo(gd):
    from bloonsim.match.scenario import BloonSpec

    names = ("Red", "White", "Zebra", "Ceramic", "MOAB", "BFB", "ZOMG")
    m = scenario_match(gd, bloons=(tuple(BloonSpec(b, 0, 60.0 + 40 * i) for i, b in enumerate(names)), ()))
    side = m.state.sides[0]
    return m, side, {bloon_type(gd, side, row_of(side, i)): row_of(side, i) for i in bloon_ids(side)}


def _glue_task(gd):
    w = gd.resolved("GlueGunner", ()).weapons[0]
    t = [s for s in find_tasks(w.tasks, "StatusEffect") if s.params.get("Status") == "Glue"][0]
    assert not t.params.get("AllowTimeRemainingOverride")
    return t


def _ice_task(gd):
    w = gd.resolved("IceTower", ()).weapons[0]
    return [s for s in find_tasks(w.tasks, "StatusEffect") if s.params.get("Status") == "Ice"][0]


def _apply(gd, m, side, row, task):
    from bloonsim.engine.status import apply_status

    return apply_status(side, gd, step_ctx(m, 0), row, task, source_tower=None, source_player=1)


@pytest.mark.parametrize("bloon", ["MOAB", "BFB", "ZOMG"])
def test_moab_class_ignore_glue_and_stun(gd, zoo, bloon):
    m, side, rows = zoo
    assert _apply(gd, m, side, rows[bloon], _glue_task(gd)) is False
    stun = TaskSpec(type="StatusEffect", params={"Status": "Stun", "Duration": 1.0})
    assert _apply(gd, m, side, rows[bloon], stun) is False
    assert not side.bloons.statuses.get(int(side.bloons.id[rows[bloon]]))


@pytest.mark.parametrize("bloon,ok", [("White", False), ("Zebra", False), ("Red", True)])
def test_white_zebra_ignore_ice(gd, zoo, bloon, ok):
    m, side, rows = zoo
    assert _apply(gd, m, side, rows[bloon], _ice_task(gd)) is ok


def test_glue_reapply_without_override_is_discarded(gd, zoo):
    m, side, rows = zoo
    row = rows["Ceramic"]
    assert _apply(gd, m, side, row, _glue_task(gd)) is True
    run(m, 60)
    row = row_of(side, int(side.bloons.id[row]))
    st = side.bloons.statuses[int(side.bloons.id[row])][STATUS_FLAGS["Glue"]]
    remaining = st.remaining
    assert _apply(gd, m, side, row, _glue_task(gd)) is False
    assert st.remaining == remaining


def test_statuses_process_in_ascending_bit_order(gd, zoo):
    m, side, rows = zoo
    bid = int(side.bloons.id[rows["Ceramic"]])
    assert _apply(gd, m, side, rows["Ceramic"], _glue_task(gd))
    assert _apply(gd, m, side, rows["Ceramic"], TaskSpec(type="StatusEffect", params={"Status": "Stun",
                                                                                      "Duration": 1.0}))
    assert list(side.bloons.statuses[bid]) == sorted(side.bloons.statuses[bid])
