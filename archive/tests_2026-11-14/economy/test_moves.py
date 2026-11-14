"""[T7] The economy moves (``bloonsim/economy/moves.py``) on the T5 synthetic round-13 Park board (``tests/lab/
test_offence.py``: our 2-0 and 1-0 farms, a 2-2 Dart, $4,050): every family enumerated and priced, a farm tier's
forward gain positive and above a withdrawal's, the eco chain sized by the closed-form EcoModel."""

from __future__ import annotations

import math
import warnings

import pytest

pytestmark = pytest.mark.needs_game_data


def _board(gd):
    from tests.lab.test_offence import board

    return board(gd, "weak")


def _banked(gd):
    """The weak board with our 1-0 farm bought to its 1-3 bank (applied on a clone); its balance, $1,000, is the
    ECO row's ``bank_balances`` override (our ``BankLedger``'s role: a fresh bank has no balance state yet)."""
    from bloonsim.lab.answers import AnswerSpec, apply_answer
    from bloonsim.match.actions import UpgradeTower

    st = _board(gd)
    farm = next(t for t in st.sides[0].towers.values() if t.type_name == "BananaFarm" and t.p1 == 1)
    cash = float(st.players[0].cash)
    st.players[0].cash = 1e6
    acts = tuple((i, UpgradeTower(int(farm.id), 1)) for i in range(3))
    out = apply_answer(st, 0, gd, AnswerSpec(kind="upgrade", actions=acts, cost=0.0, key="bank"))
    out.players[0].cash = cash
    t = out.sides[0].towers[int(farm.id)]
    assert (t.p1, t.p2) == (1, 3), (t.p1, t.p2)
    return out, int(farm.id)


def _moves(gd, st, banks=None):
    from bloonsim.economy.eco_table import eco_row
    from bloonsim.economy.moves import enumerate_economy_moves

    row = eco_row(st, 0, gd, bank_balances=banks)
    notes: list[str] = []
    return enumerate_economy_moves(st, 0, gd, row, loadout=("DartMonkey", "TackTower", "BananaFarm"), notes=notes), \
        row, notes


def test_every_family_is_enumerated_and_priced(gd):
    from bloonsim.economy.moves import eco_value

    st = _board(gd)
    moves, row, notes = _moves(gd, st)
    by = {}
    for m in moves:
        by.setdefault(m.move, []).append(m)
    assert {"farm.place", "farm.tier", "bank.chain", "eco.chain"} <= set(by), (sorted(by), notes)
    farms = {int(t.id): t for t in st.sides[0].towers.values() if t.type_name == "BananaFarm"}
    tiers = by["farm.tier"] + by.get("bank", [])
    assert {m.tower_id for m in tiers} == set(farms)
    for m in moves:
        assert m.cost >= 0 and m.kind == "economy" and m.key.startswith("eco:")
        assert set(m.eco_gain) == {"+3", "end"} and all(math.isfinite(v) for v in m.eco_gain.values())
        assert math.isfinite(eco_value(m, row))
        a = m.as_answer()
        assert a.kind == "economy" and a.key == m.key and tuple(a.actions) == tuple(m.actions)
        assert a.to_dict()["kind"] == "economy"
    place = by["farm.place"][0]
    assert type(place.actions[0][1]).__name__ == "PlaceTower" and place.after == ("BananaFarm", 0, 0)
    warnings.warn("economy moves r13 weak board: " + "; ".join(
        f"{m.key} ${m.cost:,.0f} gain +3 {m.eco_gain['+3']:,.0f} value {eco_value(m, row):,.0f}" for m in moves))


def test_farm_tier_gain_positive_and_above_a_withdrawal(gd):
    from bloonsim.economy.moves import eco_value

    st, bank_id = _banked(gd)
    moves, row, notes = _moves(gd, st, banks={bank_id: 1000.0})
    wd = [m for m in moves if m.move == "withdraw"]
    assert len(wd) == 1 and wd[0].tower_id == bank_id and wd[0].cash_now == pytest.approx(1000.0), notes
    tier = max((m for m in moves if m.move == "farm.tier" and m.tower_id != bank_id), key=lambda m: m.eco_gain["+3"])
    assert tier.eco_gain["+3"] > 0 and tier.eco_gain["end"] > 0
    assert tier.eco_gain["+3"] > wd[0].eco_gain["+3"]
    # a withdrawal is valued by the ECO row's own withdraw_delta: what the cash in hand gains over the balance kept
    b = next(x for x in row.banks if x.tower_id == bank_id)
    assert eco_value(wd[0], row) == pytest.approx(b.withdraw_delta[2])
    # a tier's value is its gain less its price (spend only: no sales)
    assert eco_value(tier, row) == pytest.approx(tier.eco_gain["+3"] - tier.cost)
    warnings.warn(f"farm tier {tier.key}: gain +3 {tier.eco_gain['+3']:,.0f} (price ${tier.cost:,.0f}, value "
                  f"{eco_value(tier, row):,.0f}); withdraw: gain {wd[0].eco_gain['+3']:,.0f}, value "
                  f"{eco_value(wd[0], row):,.0f}")


def test_eco_chain_sized_by_the_ecomodel_bound(gd):
    from bloonsim.analysis.sends import catalogue

    st = _board(gd)
    moves, _row, notes = _moves(gd, st)
    chain = [m for m in moves if m.move == "eco.chain"]
    assert len(chain) == 1, notes
    m = chain[0]
    unit = m.cost / m.count
    assert m.count == min(5, int(math.floor(float(st.players[0].cash) / unit + 1e-9)))
    assert all(type(a).__name__ == "SendBloons" for _o, a in m.actions) and len(m.actions) == m.count
    bset = m.actions[0][1].bloonset
    assert any(v.bloonset == bset and v.eco > 0 and v.unlocked for v in catalogue(st, 0, gd))
    assert m.d_income > 0 and m.eco_gain["+3"] > 0
    b = m.bound
    assert b["upper_bound"] >= b["nothing_score"] and b["quota"] == 5 and b["cash"] == pytest.approx(4050.0)
    offs = [o for o, _a in m.actions]
    assert offs == sorted(offs) and offs[0] == 0
