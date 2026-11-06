"""Sell to defend (``scan.sell_to_defend``) and the scan's targeting rows (``scan.targeting_candidates``) on the E10
match 10b positions (analysis fixes 4 and 6): t21021 r20 ($883, the scan wanted Ace 3-x $1,800; 70 + 59 lives
leaked after) and t26390 r23 ($487, the scan wanted $4,425; death t27907)."""

from __future__ import annotations

from bloonsim.decision import vulnfinder as V
from bloonsim.decision.reactions import ECO_TOWERS, placement_candidates, sell_values
from bloonsim.decision.search import DefenceCandidate
from tests.decision._live_positions import position, requires

H = 3600


def _sells(st, me, gd, dead):
    """As ``player._scan_sells``: non-eco towers, the eco ones too on a lethal forecast."""
    types = {t.type_name for t in st.sides[me].towers.values()}
    eco = set(ECO_TOWERS)
    out = [(int(a), float(v), False) for a, v in sell_values(st, gd, me, types - eco)]
    if dead:
        out += [(int(a), float(v), True) for a, v in sell_values(st, gd, me, eco)]
    return [s for s in out if s[1] > 0]


def _table(st, me, gd, cap):
    types = sorted({t.type_name for t in st.sides[me].towers.values()})
    cands = V.path_chains(st, me, gd, cap=cap, exclude=("BananaFarm",))
    for price, pt in placement_candidates(st, gd, me, types, max_types=3):
        cands.append(DefenceCandidate(actions=(pt,), cost=float(price), kind="extra", label=f"new:{pt.tower[:8]}"))
    return cands


def _scan(name):
    pos = position(name)
    st, me, gd = pos.state, pos.player, pos.gd
    cash, income = float(st.players[me].cash), float(st.players[me].income)
    base = V.scan_field(st, me, gd, horizon=H, max_loss=10)
    sells = _sells(st, me, gd, base.dead)
    budget = V.scan_budget(cash, income, 1.0)
    cands = _table(st, me, gd, budget + max(v for _t, v, _e in sells))
    res = V.scan_fix(st, me, gd, cands, horizon=H, max_loss=10, cash=cash, base=base, budget=budget,
                     max_forks=40, sells=sells)
    return base, res


@requires("m10b:t21021")
def test_m10b_t21021_sell_cobra_buys_the_ace_that_holds():
    """Nothing within $1,423 holds (best new:MonkeyAce, 54 lost); "sell Cobra 3-2 ($2,080) + Ace 3-2 ($1,800)"
    is forked at the fork point and loses 0 of 150: the choice (the match lost 70 + 59 without it)."""
    base, res = _scan("m10b:t21021")
    # the real match lost 129 lives here; the forecast said 150 (dead) while the Ace plane was imported with a fresh
    # flight state and idle weapons (fixed 92d665b / the plane audit): now 135, close to the game. The rule under
    # test is the sale below, not the exact baseline.
    assert base.lost >= 100
    sells = [r for r in res.table if r[0].startswith("sell:")]
    assert sells  # the fork accepted SellTower (an "error" verdict is dropped from the table)
    assert not any(r[2] <= 10 and not r[3] for r in res.table if not r[0].startswith("sell:"))
    assert res.choice is not None and res.choice.label.startswith("sell:")
    assert res.choice.actions[0].__class__.__name__ == "SellTower"
    assert res.choice_lost == 0 and not res.choice_dead


@requires("m10b:t26390")
def test_m10b_t26390_sales_forked_but_every_row_dies():
    """The engine's verdict (2026-11-05): the sale rows fork (no error) but every row dies with all 92 lives (MOAB
    + Ceramic x3 + Rainbow x2 within the window): one sale + one 1-3 tier buy cannot hold; pinned."""
    base, res = _scan("m10b:t26390")
    assert base.dead and base.lost == 92
    assert any(r[0].startswith("sell:") for r in res.table)
    assert all(r[3] for r in res.table)
    assert res.choice is None or res.choice_dead


@requires("m10b:t21021")
def test_m10b_t21021_targeting_rows_fork_free():
    """[scan targeting] Two dearest popping towers (not farms), each allowed mode but the current one, cost 0, ranked
    first; every row forks (no error)."""
    pos = position("m10b:t21021")
    st, me, gd = pos.state, pos.player, pos.gd
    tg = V.targeting_candidates(st, me, gd, exclude=("BananaFarm",))
    ids = {c.actions[0].tower_id for c in tg}
    assert 1 <= len(ids) <= 2 and all(float(c.cost) == 0.0 and c.label.startswith("tgt:") for c in tg)
    towers = st.sides[me].towers
    assert all(towers[c.actions[0].tower_id].targeting != c.actions[0].mode for c in tg)
    assert all(towers[i].type_name != "BananaFarm" for i in ids)
    ranked = V.rank_scan_table(st, me, list(tg) + _table(st, me, gd, 1500.0)[:2], "plain")
    assert all(c.label.startswith("tgt:") for c in ranked[: len(tg)])
    base = V.scan_field(st, me, gd, horizon=H, max_loss=10)
    res = V.scan_fix(st, me, gd, tg, horizon=H, max_loss=10, cash=0.0, base=base, max_forks=len(tg), combo_top=0)
    assert {r[0] for r in res.table} == {c.label for c in tg}
