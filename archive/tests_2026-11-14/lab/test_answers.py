"""The ANSWER table's rows (``bloonsim/lab/answers.py``, T3) on planted boards (``match.scenario``, no natural waves):

* a volcano board with a 2-0 Bloonchipper, a 2-0 farm and $3,000 yields the Chipper's next path-1 tiers (3-0 as an
  upgrade row, 3-0 -> 4-0 as a chain row, sell-funded when the cash is short) and its 2-1, priced at the game data's
  prices;
* a power row is priced above zero, the hold row costs nothing and comes first;
* a row dearer than the cash exists only as ``sell_fund``, its sells covering the shortfall;
* the targeting rows are free and cover every mode the targeting box offers;
* the enumeration is deterministic, ordered, and within ``max_specs``;
* ``apply_answer`` of an upgrade row tiers the tower and takes its price; a compound equal to a chain dedupes;
* the targeting prior puts Strong on the MOAB-class tower first against a BFB rush; ``to_dict`` round-trips.
"""

from __future__ import annotations

import pytest

from bloonsim.lab import answers as A

pytestmark = pytest.mark.needs_game_data

US = ("BananaFarm", "Bloonchipper", "MonkeyAce")
#: the ruleset's forced powers (Boosts Only): Bloon Boost is an offence power, never an answer
POWERS = ("TowerPower_Boost", "BloonPower_Boost", "TrackPower_RedHotSpikes")
DEFENSIVE = {"TowerPower_Boost", "TrackPower_RedHotSpikes"}
_SPOTS: dict[tuple, tuple] = {}


def _state(gd, *, map_name="volcano", rnd=13, cash=3000.0, towers=(), power_uses=None):
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state

    cfg = MatchConfig(map_name=map_name, loadouts=(Loadout(US), Loadout(US)), seed=1)
    ready = {p: 999.0 for p in POWERS}
    sc = Scenario(config=cfg, round=rnd, time_into_round=0.0,
                  players=(PlayerSpec(cash=cash, income=400.0, lives=150, towers=tuple(towers),
                                      power_uses=dict(power_uses or {}), power_elapsed=ready),
                           PlayerSpec(cash=cash, income=400.0, lives=150, power_elapsed=ready)),
                  natural_waves="none")
    return build_state(sc, gd)


def _spots(gd, map_name, types):
    """Spots for ``types`` placed in order (each with the earlier ones standing): farms at the SpotPlanner farm spot,
    the others at the pro spot, else the coverage spot."""
    from bloonsim.maps_ai.placement import best_spot, farm_spot, pro_spot
    from bloonsim.match.scenario import TowerSpec

    key = (map_name, tuple(types))
    if key not in _SPOTS:
        placed: list = []
        for typ in types:
            env = A._spot_env(_state(gd, map_name=map_name, towers=placed), 0, gd, US)
            p = farm_spot(env, typ) if typ == "BananaFarm" else (pro_spot(env, typ) or best_spot(env, typ))
            assert p is not None, (map_name, typ)
            placed.append(TowerSpec(typ, float(p[0]), float(p[1])))
        _SPOTS[key] = tuple((s.x, s.y) for s in placed)
    return _SPOTS[key]


def _board(gd, rows, *, map_name="volcano", rnd=13, cash=3000.0, power_uses=None):
    """``rows``: (type, upgrade_seq) per tower."""
    from bloonsim.match.scenario import TowerSpec

    xy = _spots(gd, map_name, [t for t, _s in rows])
    towers = tuple(TowerSpec(t, x, y, upgrade_seq=tuple(seq)) for (t, seq), (x, y) in zip(rows, xy))
    return _state(gd, map_name=map_name, rnd=rnd, cash=cash, towers=towers, power_uses=power_uses)


def _id(ms, typ, me=0):
    return min(t for t, v in ms.sides[me].towers.items() if v.type_name == typ and v.kind == "tower")


VOLCANO = (("BananaFarm", (0, 0)), ("Bloonchipper", (0, 0)))


def _expected(gd, typ, path, tiers):
    pm = float(gd.rules.price_modifier)
    return sum(float(gd.towers[typ].upgrade_prices[path][k]) * pm for k in tiers)


def test_volcano_chipper_tiers_priced(gd):
    ms = _board(gd, VOLCANO)
    chip = _id(ms, "Bloonchipper")
    rows = A.enumerate_answers(ms, 0, gd, loadout=US)
    by = {s.key.split("|", 1)[-1]: s for s in rows}
    up = by.get(f"up:{chip}.0->30")
    assert up is not None, sorted(by)
    assert up.kind in ("upgrade", "sell_fund") and (up.kind == "upgrade") == (up.cost <= 3000.0)
    assert up.cost == pytest.approx(_expected(gd, "Bloonchipper", 0, (2,)), abs=2.5)
    assert up.upgraded == ((chip, 0, 3),) and up.targets == (chip,)
    # 3-0 -> 4-0: a row only where the cash plus the farm's sale funds it ($3,000 does not on this board)
    want = _expected(gd, "Bloonchipper", 0, (2, 3))
    from bloonsim.economy.sells import sell_values

    farm_sale = dict(sell_values(ms, gd, 0))[_id(ms, "BananaFarm")]
    assert (f"chain:{chip}.0->40" in by) == (want <= 3000.0 + farm_sale), (want, farm_sale)
    cash = max(3000.0, want - farm_sale + 5.0)
    rich = {s.key.split("|", 1)[-1]: s for s in A.enumerate_answers(_board(gd, VOLCANO, cash=cash), 0, gd,
                                                                      loadout=US)}
    ch = rich.get(f"chain:{chip}.0->40")
    assert ch is not None, (sorted(rich), want, cash)
    assert (ch.base or ch.kind) == "chain" and (ch.kind == "sell_fund") == (want > cash)
    assert ch.cost == pytest.approx(want, abs=5.0)
    assert ch.upgraded == ((chip, 0, 3), (chip, 0, 4))
    offs = [o for o, a in ch.actions if type(a).__name__ == "UpgradeTower"]
    assert offs[0] >= A.ENACT_TICKS and offs[1] > offs[0]
    other = by.get(f"up:{chip}.1->21")
    assert other is not None and other.cost == pytest.approx(_expected(gd, "Bloonchipper", 1, (0,)), abs=2.5)
    # the farm's tiers are the ECO table's, not answers
    farm = _id(ms, "BananaFarm")
    assert not any(t == farm for s in rows for t, _p, _k in s.upgraded)


def test_hold_first_and_powers_priced(gd):
    ms = _board(gd, VOLCANO)
    rows = A.enumerate_answers(ms, 0, gd, loadout=US)
    assert rows[0].kind == "hold" and rows[0].cost == 0.0 and rows[0].actions == () and rows[0].net_cash == 0.0
    pw = [s for s in rows if s.kind == "power"]
    assert pw, A.counts(rows)
    assert {s.power for s in pw} == DEFENSIVE, [s.key for s in pw]
    for s in pw:
        assert s.power_price > 0.0 and s.cost == 0.0, s
    boost = next(s for s in pw if s.power == "TowerPower_Boost")
    # scarcity: the last use is dearer than the first
    last = A.power_price(gd, "TowerPower_Boost", uses=2, max_uses=3, round_=13)
    assert last > boost.power_price > 0.0
    rhs = next((s for s in pw if s.power == "TrackPower_RedHotSpikes"), None)
    if rhs is not None:  # placed at the exit spot of our track
        act = rhs.actions[0][1]
        assert act.x is not None and act.y is not None
    # a power with no use left is no row
    spent = A.enumerate_answers(_board(gd, VOLCANO, power_uses={"TowerPower_Boost": 3}), 0, gd, loadout=US)
    assert not any(s.power == "TowerPower_Boost" for s in spent)


def test_dear_rows_only_sell_funded(gd):
    cash = 3000.0
    ms = _board(gd, (("BananaFarm", (0, 0)), ("Bloonchipper", (0, 0)), ("MonkeyAce", ())), cash=cash)
    rows = A.enumerate_answers(ms, 0, gd, loadout=US)
    funded = [s for s in rows if s.kind == "sell_fund"]
    assert funded, A.counts(rows)
    for s in rows:
        if s.kind == "sell_fund":
            assert s.cost > cash and s.sales >= s.cost - cash - 1e-6, s.key
            assert s.net_cash == pytest.approx(s.cost - s.sales)
            assert not {t for t, _v in s.sells} & set(s.targets), s.key
            sold = [a for _o, a in s.actions if type(a).__name__ == "SellTower"]
            first_buy = min(o for o, a in s.actions if type(a).__name__ != "SellTower")
            assert sold and max(o for o, a in s.actions if type(a).__name__ == "SellTower") < first_buy
            # the shortest prefix: without its last sell the row is short
            assert s.sales - s.sells[-1][1] < s.cost - cash
        else:
            assert s.cost <= cash + 1e-6 and not s.sells, s.key
    # the default order: the farm (its next tier pays back) before the defence towers
    order = A.sell_order(ms, 0, gd, loadout=US)
    assert order[0] == _id(ms, "BananaFarm")


def test_targeting_rows_free_and_complete(gd):
    from bloonsim.loadout.targeting import tower_options

    ms = _board(gd, (("BananaFarm", (0, 0)), ("Bloonchipper", (0, 0)), ("MonkeyAce", ())))
    rows = A.enumerate_answers(ms, 0, gd, loadout=US)
    tg = [s for s in rows if s.kind == "targeting"]
    assert tg and all(s.cost == 0.0 and s.net_cash == 0.0 and not s.sells for s in tg)
    have = {s.targeting[0] for s in tg}
    for typ in ("Bloonchipper", "MonkeyAce"):
        tid = _id(ms, typ)
        modes, path = tower_options(ms, gd, tid)
        cur = ms.sides[0].towers[tid].targeting
        for m in modes:
            if m != cur:
                assert (tid, m) in have, (typ, m, sorted(have))
        if path is not None:
            assert any(t == tid and m.startswith("path:") for t, m in have)
    assert not any(t == _id(ms, "BananaFarm") for t, _m in have)


def test_deterministic_ordered_capped(gd):
    ms = _board(gd, (("BananaFarm", (0, 0)), ("Bloonchipper", (0, 0)), ("MonkeyAce", ())))
    a = A.enumerate_answers(ms, 0, gd, loadout=US)
    b = A.enumerate_answers(_board(gd, (("BananaFarm", (0, 0)), ("Bloonchipper", (0, 0)), ("MonkeyAce", ()))), 0,
                            gd, loadout=US)
    assert [s.key for s in a] == [s.key for s in b]
    assert [tuple(map(repr, s.actions)) for s in a] == [tuple(map(repr, s.actions)) for s in b]
    assert len(a) <= A.MAX_SPECS and len({s.key for s in a}) == len(a)
    assert a[0].kind == "hold"
    assert [(s.net_cash, s.key) for s in a[1:]] == sorted((s.net_cash, s.key) for s in a[1:])
    assert all(s.actions == tuple(sorted(s.actions, key=lambda x: x[0])) for s in a)
    assert {s.kind for s in a} >= {"hold", "upgrade", "power", "targeting", "place", "compound"}, A.counts(a)
    small = A.enumerate_answers(ms, 0, gd, loadout=US, max_specs=12)
    assert len(small) == 12 and small[0].kind == "hold"
    assert {s.key for s in small} <= {s.key for s in a}
    # the plain-data round trip
    for s in a:
        assert A.AnswerSpec.from_dict(s.to_dict()) == s


def test_apply_upgrade_and_place_chain(gd):
    ms = _board(gd, VOLCANO, cash=20000.0)
    chip = _id(ms, "Bloonchipper")
    rows = A.enumerate_answers(ms, 0, gd, loadout=US, cash=20000.0)
    up = next(s for s in rows if s.key == f"up:{chip}.0->30")
    out = A.apply_answer(ms, 0, gd, up)
    t = out.sides[0].towers[chip]
    assert (t.upgrade_seq.count(0), t.upgrade_seq.count(1)) == (3, 0)
    assert out.players[0].cash == pytest.approx(20000.0 - up.cost)
    assert out.tick == ms.tick + max(o for o, _a in up.actions) + 1
    assert ms.sides[0].towers[chip].upgrade_seq.count(0) == 2  # the state is untouched
    pc = next((s for s in rows if s.kind == "place_chain" and s.key.endswith("->20")), None)
    if pc is not None:  # the placed tower's tiers bound to its real id
        out2 = A.apply_answer(ms, 0, gd, pc)
        new = [v for k, v in out2.sides[0].towers.items() if k not in ms.sides[0].towers and v.kind == "tower"]
        assert len(new) == 1 and new[0].upgrade_seq.count(0) == 2, pc.key
        assert out2.players[0].cash == pytest.approx(20000.0 - pc.cost)
    hold = A.apply_answer(ms, 0, gd, A.HOLD)
    assert A.board_signature(hold, 0) == A.board_signature(ms, 0)


def test_compound_equal_to_chain_dedupes(gd):
    ms = _board(gd, VOLCANO, cash=20000.0)
    chip = _id(ms, "Bloonchipper")
    rows = A.enumerate_answers(ms, 0, gd, loadout=US, cash=20000.0)
    up = next(s for s in rows if s.key == f"up:{chip}.0->30")
    chain = next(s for s in rows if s.key == f"chain:{chip}.0->40")
    comp = A.compose(ms, 0, gd, up, up, cash=20000.0, loadout=US)
    assert comp is not None and comp.kind == "compound" and comp.cost == pytest.approx(chain.cost)
    assert A.dedupe(ms, 0, gd, [chain, comp]) == [chain]
    s1 = A.board_signature(A.apply_answer(ms, 0, gd, chain), 0)
    s2 = A.board_signature(A.apply_answer(ms, 0, gd, comp), 0)
    assert s1 == s2 == A.predicted_signature(ms, 0, gd, chain)
    assert not any(s.kind == "compound" and A.dedupe_key(ms, 0, gd, s) == A.dedupe_key(ms, 0, gd, chain)
                   for s in rows)


def test_targeting_prior_strong_on_the_moab_tower(gd):
    from bloonsim.loadout.targeting import tower_options

    ms = _board(gd, (("BananaFarm", (0, 0)), ("Bloonchipper", (0, 0, 0))))
    chip = _id(ms, "Bloonchipper")
    modes, _p = tower_options(ms, gd, chip)
    assert A.threat_classes("BFB") == {"blimp"} and A.threat_classes("Lead+camo") == {"lead", "camo"}
    roles = A.tower_roles(ms, 0, gd)
    assert roles["moab_answer"] == (chip,)
    rows = A.targeting_rows_for("BFB", ms, 0, gd)
    assert rows and all(s.kind == "targeting" and s.cost == 0.0 for s in rows)
    if "Strong" in modes and ms.sides[0].towers[chip].targeting != "Strong":
        assert rows[0].targeting == ((chip, "Strong"),) and "pro prior" in rows[0].note
    plain = A.targeting_rows_for("RBG", ms, 0, gd)
    assert sorted(s.key for s in plain) == [s.key for s in plain]


@pytest.mark.parametrize("rnd,rows,cash", [
    (5, (("BananaFarm", (0,)), ("Bloonchipper", ())), 800.0),
    (13, (("BananaFarm", (0, 0)), ("Bloonchipper", (0, 0)), ("MonkeyAce", (1, 1))), 3000.0),
    (25, (("BananaFarm", (1, 1, 1)), ("BananaFarm", (0, 0, 0)), ("Bloonchipper", (0, 0, 0, 0, 1)),
          ("MonkeyAce", (1, 1, 1, 0)), ("Bloonchipper", (0, 0))), 8000.0),
])
def test_row_counts(gd, rnd, rows, cash):
    ms = _board(gd, rows, rnd=rnd, cash=cash)
    notes: list[str] = []
    out = A.enumerate_answers(ms, 0, gd, loadout=US, notes=notes)
    print(f"r{rnd} ${cash:,.0f}: {len(out)} rows {A.counts(out)} notes={notes}")
    assert 1 < len(out) <= A.MAX_SPECS and out[0].kind == "hold"
