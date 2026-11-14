"""[T2] The RUSH table's enumeration (``bloonsim.rush.enumerate``; PLAN_2026-11-07_PRUNE_AND_TABLES §2.3): every rush
we could send now, from the complete dump down, as plain-data rows.

Synthetic boards: a fresh Park match with the sender's round counter and cash set (the catalogue, the unlocks and
the dispatch read only those and the empty queue). The live check rebuilds a round-13 tick of the "game" session
arena_20261107T030143Z (the match a $4,050 regrow-Yellow dump decided) when the git-ignored session is present."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from bloonsim.rush.enumerate import (MAX_SPECS, PRO_RUSH_MIN, FundingTiers, RushSpec, enumerate_rushes,
                                     enumeration_budget, funding_from_state)
from bloonsim.rush.lattice import PowerAvail
from tests.conftest import game_data_path, needs_trace

TOWERS = ("DartMonkey", "BananaFarm", "TackTower")
SESSION = game_data_path("live_sessions/arena_20261107T030143Z")
NO_BOOST = PowerAvail(None)
BOOST = PowerAvail(0.0)


@pytest.fixture(scope="module")
def base(gd):
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match

    cfg = MatchConfig(map_name="park", seed=7, loadouts=(Loadout(TOWERS), Loadout(TOWERS)))
    return Match.new(cfg, gd).state


def board(base, rnd: int, cash: float, me: int = 0):
    from bloonsim.match.snapshot import clone_state

    st = clone_state(base, drop_events=True)
    st.sides[me].round.round = int(rnd)
    st.players[me].cash = float(cash)
    return st


def regrow_yellow_dumps(specs, tier: str | None = "L0"):
    return [s for s in specs if s.bloon == "Yellow" and s.regrow and not s.camo and s.fraction == 1.0
            and (tier is None or s.funding_tier == tier)]


@pytest.mark.needs_game_data
def test_r13_regrow_yellow_full_cash_dump(gd, base):
    st = board(base, 13, 4050.0)
    specs = enumerate_rushes(st, 0, gd, FundingTiers(L0=4050.0), powers=NO_BOOST, his_boost_ready=False)
    assert 0 < len(specs) <= MAX_SPECS
    dumps = regrow_yellow_dumps(specs)
    assert dumps, sorted({s.family_key for s in specs})
    best = max(dumps, key=lambda s: s.cost)
    assert 0.0 <= 4050.0 - best.cost <= 100.0, (best.key, best.cost)
    assert best.count == len(best.plan.sends) and best.funding_amount == 4050.0
    assert {s.spacing for s in dumps} == {"allout", "human"}
    assert all(s.boost == "none" and not s.bait for s in specs)  # no Bloon Boost: no boosted row, no bait
    assert all(s.cost <= 4050.0 + 1e-6 for s in specs)


@pytest.mark.needs_game_data
def test_moab_from_its_first_legal_round_only(gd, base):
    from bloonsim.analysis.sends import catalogue

    cat = catalogue(base, 0, gd, round=1, include_locked=True)
    first = min(v.unlock_round for v in cat if v.bloon == "MOAB")
    kw = dict(powers=NO_BOOST, his_boost_ready=False)
    before = enumerate_rushes(board(base, first - 1, 6000.0), 0, gd, FundingTiers(L0=6000.0), **kw)
    at = enumerate_rushes(board(base, first, 6000.0), 0, gd, FundingTiers(L0=6000.0), **kw)
    assert before and not [s for s in before if s.family == "MOAB"]
    moabs = [s for s in at if s.family == "MOAB"]
    assert moabs and max(s.count for s in moabs) == 4  # floor(6000 / 1500)
    # never dropped by the budget: a tiny budget still keeps the MOAB-class rows first
    small = enumerate_rushes(board(base, first, 6000.0), 0, gd, FundingTiers(L0=6000.0), max_specs=5, **kw)
    assert len(small) == 5 and any(s.family == "MOAB" for s in small)


@pytest.mark.needs_game_data
def test_tiers_are_monotone(gd, base):
    st = board(base, 13, 2000.0)
    f = FundingTiers(L0=2000.0, L1=3500.0, L1b=4200.0)
    specs = enumerate_rushes(st, 0, gd, f, powers=NO_BOOST, his_boost_ready=False)
    tiers = [s.funding_tier for s in specs]
    assert set(tiers) == {"L0", "L1", "L1b"}
    rank = {"L0": 0, "L1": 1, "L1b": 2}
    assert [rank[t] for t in tiers] == sorted((rank[t] for t in tiers), reverse=True)  # tier descending
    for t in ("L0", "L1", "L1b"):
        rbe = [s.rbe for s in specs if s.funding_tier == t]
        assert rbe == sorted(rbe, reverse=True)  # RBE descending inside a tier
    assert all(s.cost <= s.funding_amount + 1e-6 for s in specs)
    assert all(s.cost <= 2000.0 + 1e-6 for s in specs if s.funding_tier == "L0")
    assert any(s.cost > 2000.0 for s in specs if s.funding_tier == "L1")
    assert any(s.cost > 3500.0 for s in specs if s.funding_tier == "L1b")
    # the $250 floor: a row under a pro rush only where its family has nothing above it
    for s in specs:
        if s.cost < PRO_RUSH_MIN:
            assert not [x for x in specs if x.funding_tier == s.funding_tier and x.family_key == s.family_key
                        and x.cost >= PRO_RUSH_MIN]
    # the full count and the two fractions per (tier, family, spacing, boost) at most
    groups: dict[tuple, set] = {}
    for s in specs:
        groups.setdefault((s.funding_tier, s.family_key, s.spacing, s.boost, s.bait), set()).add(s.count)
    assert max(len(c) for c in groups.values()) <= 3
    # a tier with no new money is not a tier; the bare board has no farm or bank
    assert [n for n, _ in FundingTiers(L0=900.0, L1=900.0, L1b=900.0).tiers()] == ["L0"]
    fs = funding_from_state(st, 0, gd)
    assert fs.L0 == 2000.0 and fs.L1 == fs.L1b == 2000.0 and fs.L2 == ()
    assert [n for n, _ in funding_from_state(st, 0, gd, defence_sells=[(5, 100.0), (6, 50.0)]).tiers()] == \
        ["L0", "L2:1", "L2:2"]


@pytest.mark.needs_game_data
def test_bait_twins_only_when_his_tower_boost_is_ready(gd, base):
    st = board(base, 13, 4050.0)
    f = FundingTiers(L0=4050.0)
    ready = enumerate_rushes(st, 0, gd, f, powers=BOOST, his_boost_ready=True)
    idle = enumerate_rushes(st, 0, gd, f, powers=BOOST, his_boost_ready=False)
    bait = [s for s in ready if s.bait]
    assert bait and all(s.boost == "none" and s.plan.boost_tick is None for s in bait)
    assert all(s.key.endswith("|bait") for s in bait)
    assert not [s for s in idle if s.bait]
    assert {s.boost for s in idle} == {"none", "first", "exit"}
    for s in idle:
        if s.boost == "none":
            assert s.plan.boost_tick is None
        else:
            assert s.plan.boost_tick is not None and s.plan.boost_tick >= s.plan.tick0
    # no Bloon Boost to bait with: no bait twin, no boosted row
    none = enumerate_rushes(st, 0, gd, f, powers=NO_BOOST, his_boost_ready=True)
    assert not [s for s in none if s.bait or s.boost != "none"]


@pytest.mark.needs_game_data
def test_determinism_and_round_trip(gd, base):
    f = FundingTiers(L0=4050.0, L1=5200.0)
    a = enumerate_rushes(board(base, 13, 4050.0), 0, gd, f, powers=BOOST, his_boost_ready=True)
    b = enumerate_rushes(board(base, 13, 4050.0), 0, gd, f, powers=BOOST, his_boost_ready=True)
    assert [s.key for s in a] == [s.key for s in b]
    assert len({s.key for s in a}) == len(a) == MAX_SPECS
    assert [s.plan.purchase_ticks for s in a] == [s.plan.purchase_ticks for s in b]
    for s in a[:50]:
        assert RushSpec.from_dict(s.to_dict()) == s
    assert FundingTiers.from_dict(f.to_dict()) == f
    # the round override (a direct lattice on catalogue(round=)) gives the state's own round's rows
    c = enumerate_rushes(board(base, 5, 4050.0), 0, gd, f, powers=BOOST, his_boost_ready=True, round=13)
    assert [s.key for s in c] == [s.key for s in a]
    rep = enumeration_budget(a)
    assert rep["total"] == len(a) and sum(rep["by_tier"].values()) == len(a)


def _replay_session():
    name = "_t2_replay_session"
    if name in sys.modules:
        return sys.modules[name]
    tools = Path(__file__).resolve().parents[2] / "tools" / "replay_session.py"
    spec = importlib.util.spec_from_file_location(name, tools)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


#: the round-13 start of the session (3:56, engine tick ~ 60 / s): our cash $4,344 (reading.md)
R13_TICK = 14200


@pytest.mark.needs_game_data
@needs_trace(SESSION)
def test_live_session_r13_regrow_yellow_dump():
    from bloonsim.trace.position import position_at

    rs = _replay_session()
    pos = position_at(rs.trace_of(SESSION), R13_TICK)
    st, me, gd = pos.fork(), pos.player, pos.gd
    assert int(st.sides[me].round.round) in (12, 13)
    funding = funding_from_state(st, me, gd)
    specs = enumerate_rushes(st, me, gd, funding)
    assert len(specs) == MAX_SPECS
    dumps = regrow_yellow_dumps(specs, tier=None)
    assert dumps, sorted({s.family_key for s in specs})
    near = [s for s in dumps if abs(s.cost - 4050.0) <= 405.0]
    assert near, [(s.key, s.cost) for s in dumps]
    # observed 2026-11-07: our L0 $4,343.60 (no farm, no bank: L1 = L1b = L0), YellowGroup1+r $135, so the dump is
    # 32 x YellowGroup1+r = $4,320 at L0 in all eight shapes (allout / human x none / first / exit / bait: his Tower
    # Boost and our Bloon Boost were ready); his own position held $4,033.10 (29 x = $3,915) and the dump he sent was
    # 30 x = $4,050
    l0 = [s for s in near if s.funding_tier == "L0"]
    assert {(s.spacing, s.boost, s.bait) for s in l0} >= {("allout", "none", False), ("human", "none", False)}
    assert all(s.cost <= funding.L0 + 1e-6 and s.bloonset == "YellowGroup1" for s in l0)


@pytest.mark.needs_game_data
@pytest.mark.parametrize("rnd,cash", [(5, 1000.0), (13, 4050.0), (25, 12000.0)])
def test_every_legal_family_is_enumerated(gd, base, rnd, cash):
    from bloonsim.analysis.sends import catalogue
    from bloonsim.rush.enumerate import family_key, family_of, legal, shape_of

    st = board(base, rnd, cash)
    want = {family_key(family_of(v.bloon), shape_of(v.bloonset), v.camo, v.regrow)
            for v in catalogue(st, 0, gd) if legal(v, rnd) and v.cost <= cash * 1.25}
    f = FundingTiers(L0=cash, L1=cash * 1.25)
    full = enumerate_rushes(st, 0, gd, f, powers=BOOST, his_boost_ready=True, max_specs=10 ** 6)
    capped = enumerate_rushes(st, 0, gd, f, powers=BOOST, his_boost_ready=True)
    assert {s.family_key for s in full} == want
    # the budget keeps every (tier, family) group's best row: no family is lost to the cap
    assert {(s.funding_tier, s.family_key) for s in capped} == {(s.funding_tier, s.family_key) for s in full}
    assert len(capped) == min(len(full), MAX_SPECS)
    if rnd >= 25:
        assert {"MOAB", "BFB", "ZOMG"} <= {s.family for s in capped}
