"""The v2 planner's opponent branches (docs/decision/OVERHAUL_V2_SPEC_2026-11-05.md §4;
bloonsim/decision/plan/opponent_branches.py): the weights, the takedown / observed / pro / joint / rush conditions and
his cash with his banks excluded. Synthetic contexts (no forks, no lattice: the rush plan is stubbed) plus one real
position (m14 t24072, skipped when the git-ignored session is absent)."""

from __future__ import annotations

from types import SimpleNamespace as NS

import pytest

from bloonsim.decision.plan import opponent_branches as OB
from bloonsim.decision.plan.types import Candidate, PlanContext

HIS_LO = ("MonkeyBuccaneer", "BananaFarm", "MonkeyApprentice")


@pytest.fixture(scope="module")
def gd():
    from bloonsim.data.gamedata import load_game_data

    return load_game_data()


def _tower(tid, typ, seq=(), bank=None):
    return NS(id=tid, type_name=typ, kind="tower", upgrade_seq=tuple(seq), bank=bank)


def _state(*, his_cash=2000.0, towers=(), queue=(), events=(), powers=("TowerPower_Boost",)):
    me = NS(cash=1000.0, income=500.0, powers=[], loadout=NS(towers=("BananaFarm",)))
    him = NS(cash=float(his_cash), income=600.0, loadout=NS(towers=HIS_LO),
             powers=[NS(power=p, uses=0, max_uses=1) for p in powers])
    sides = [NS(towers={}, spawner=NS(send_queue=list(queue))),
             NS(towers={t.id: t for t in towers}, spawner=NS(send_queue=[]))]
    return NS(players=[me, him], sides=sides, network=[], events=NS(since=lambda _t: list(events)))


def _obs(cash, events=()):
    return NS(opponent=NS(cash=cash, income=600.0, loadout_towers=None), opponent_board=NS(towers=None),
              events=tuple(events), own_field_sends=())


def _ctx(gd, *, cash=2000.0, obs_cash="same", towers=(), queue=(), profile=None, loadout=HIS_LO, rnd=20,
         cache=None, events=()):
    st = _state(his_cash=cash, towers=towers, queue=queue)
    oc = cash if obs_cash == "same" else obs_cash
    return PlanContext(state=st, obs=_obs(oc, events), me=0, gd=gd, tick=24072, round=rnd, cash=2653.0, free=2653.0,
                       income=900.0, profile=profile, his_loadout=tuple(loadout),
                       cache={} if cache is None else cache)


def _send(bloonset):
    plan = NS(sends=(NS(bloonset=bloonset),), composition=((bloonset, 1),), key=f"1x{bloonset}")
    return Candidate(label=f"send:1x{bloonset}", kind="attack", actions=(), cost=2500.0, plan=plan)


HOLD = Candidate(label="hold", kind="hold", actions=(), cost=0.0)


@pytest.fixture
def rush_at(monkeypatch):
    """Stub the lattice: his rush plan exists when the rush cash reaches ``need`` (None: never)."""
    state = {"need": None, "seen": [], "always": False}

    def fake(ctx, c, why):
        state["seen"].append(c)
        if state["need"] is None or (c < state["need"] and not state["always"]):
            return None, f"rush: none affordable at {why}"
        return NS(key="9xCeramicGroup1|allout", cost=float(state["need"]), rbe=900), f"rush: stub at {why}"

    monkeypatch.setattr(OB, "_rush_plan", fake)
    return state


def _table_sum(rows):
    return sum(b.weight for b in rows)


def test_weights_sum_to_one_and_none_keeps_its_floor(gd, rush_at):
    rush_at["need"] = 1000.0
    prof = {"windows": 3, "min_windows": 2, "shown": ("buy", "power"), "buys_per_window": 1.5, "eco_windows": 0}
    for cand, mb in ((_send("BFBGroup1"), 5), (_send("BFBGroup1"), 7), (_send("PinkGroup1"), 7), (HOLD, 5)):
        rows = OB.branches(_ctx(gd, profile=prof), cand, max_branches=mb)
        assert rows[0].key == "none"
        assert len(rows) <= mb
        assert _table_sum(rows) == pytest.approx(1.0)
        assert rows[0].weight >= OB.NONE_FLOOR - 1e-12
        assert all(b.note for b in rows)
        for b in rows:
            if b.key == "rush":
                assert b.weight > 0.0 and not b.plausible and b.his_plan is not None
            elif b.key != "none":
                assert b.weight > 0 and b.plausible
    # the full table for a MOAB send against a Buccaneer loadout: none floored, the others scaled to 0.8
    rows = OB.branches(_ctx(gd, profile=prof), _send("BFBGroup1"), max_branches=7)
    assert [b.key for b in rows] == ["none", "rush", "takedown", "observed", "joint", "pro:0", "pro:1"]
    assert rows[0].weight == pytest.approx(OB.NONE_FLOOR)


def test_moab_send_against_a_buccaneer_loadout_adds_takedown(gd, rush_at):
    from bloonsim.decision.power_bait import P_POWER_ANSWER

    rows = {b.key: b for b in OB.branches(_ctx(gd), _send("BFBGroup1"))}
    assert "takedown" in rows
    assert rows["takedown"].reaction_set == ("takedown",)
    assert "P_POWER_ANSWER" in rows["takedown"].note and "MonkeyBuccaneer" in rows["takedown"].note
    # alone with none (no profile, no rush; max 2 keeps none + takedown by PRIORITY): its own weight unscaled
    rows3 = {b.key: b for b in OB.branches(_ctx(gd), _send("BFBGroup1"), max_branches=2)}
    assert set(rows3) == {"none", "takedown"}
    assert rows3["takedown"].weight == pytest.approx(P_POWER_ANSWER)
    assert rows3["none"].weight == pytest.approx(1.0 - P_POWER_ANSWER)
    # no takedown: a non-MOAB send, or a loadout without a takedown tower
    assert "takedown" not in {b.key for b in OB.branches(_ctx(gd), _send("PinkGroup1"))}
    lo = ("DartMonkey", "BananaFarm", "MonkeyApprentice")
    assert "takedown" not in {b.key for b in OB.branches(_ctx(gd, loadout=lo), _send("BFBGroup1"))}


def test_a_non_sending_candidate_without_his_rush_gets_none_plus_rush_when_affordable(gd, rush_at):
    rows = OB.branches(_ctx(gd), HOLD)
    assert [b.key for b in rows] == ["none"] and rows[0].weight == pytest.approx(1.0)
    rush_at["need"] = 1500.0
    rows = OB.branches(_ctx(gd, cash=2000.0, rnd=8), HOLD)
    assert [b.key for b in rows] == ["none", "rush"]
    # never plausible; its weight = the pro rush rate of the round (rush_profile.json r8 0.5566)
    rate, _src = OB.rush_rate(8)
    assert not rows[1].plausible and rows[1].weight == pytest.approx(rate)
    assert rows[0].weight == pytest.approx(1.0 - rate)
    assert "rush_profile.json r8 rate" in rows[1].note
    # a rate above 1 - floor (r20 rate >= 1): none keeps its floor
    rows = OB.branches(_ctx(gd, cash=2000.0, rnd=20), HOLD)
    assert rows[0].weight == pytest.approx(OB.NONE_FLOOR) and rows[1].weight == pytest.approx(1.0 - OB.NONE_FLOOR)
    # a round without a row: the pooled rate
    w99, src99 = OB.rush_rate(99)
    assert 0.0 < w99 <= 1.0 and "pooled" in src99
    # his cash too low for the stubbed plan: no rush branch
    assert [b.key for b in OB.branches(_ctx(gd, cash=900.0), HOLD)] == ["none"]
    # the rush cash is capped by the pro p75 rush cost of the round (rush_profile.json)
    from bloonsim.decision.power_bait import pro_rush_cost

    p75, _r = pro_rush_cost(20, "p75")
    OB.branches(_ctx(gd, cash=1e6, rnd=20), HOLD)
    assert rush_at["seen"][-1] == pytest.approx(min(1e6, p75))
    # his rush already on our field (queued): the rush branch is still never plausible
    rush_at["need"] = 1500.0
    rows = {b.key: b for b in OB.branches(_ctx(gd, cash=2000.0, rnd=8, queue=[NS(remaining_count=4, sender=1)]),
                                          HOLD)}
    assert "rush" in rows and not rows["rush"].plausible
    # his cash estimated (hidden): the weight halved, the note says so
    rows = {b.key: b for b in OB.branches(_ctx(gd, cash=2000.0, rnd=8, obs_cash=None), HOLD)}
    assert "rush" in rows and not rows["rush"].plausible and "estimated" in rows["rush"].note
    assert rows["rush"].weight == pytest.approx(rate / 2.0)
    # measured cash below the plan (a lattice plan paid only with the payouts / the quantile): no rush branch
    rush_at["always"] = True
    ctx = _ctx(gd, cash=1200.0)
    assert [b.key for b in OB.branches(ctx, HOLD)] == ["none"]
    assert any("measured cash $1,200 < plan" in n for n in ctx.notes)
    rush_at["always"] = False
    # his sends queued on our field: the joint branch, still no pro rows (we do not send)
    rush_at["need"] = None
    rows = OB.branches(_ctx(gd, queue=[NS(remaining_count=4, sender=1)]), HOLD)
    assert [b.key for b in rows] == ["none", "joint"]
    assert "his rush on our field" in rows[1].note


def test_bank_exclusion_applies_to_the_estimate_only(gd):
    farm = _tower(7, "BananaFarm", (1, 1, 1, 1), bank=NS(balance=3000.0))  # 0-4: a bank
    plain = _tower(8, "BananaFarm", (0, 0), bank=None)  # 2-0: no bank
    # measured cash (the memory feed) already excludes his bank balances: unchanged with an x-4 farm
    ctx = _ctx(gd, cash=5000.0, towers=(farm, plain))
    parts = OB.his_cash_parts(ctx)
    assert parts["source"] == "observed" and parts["bank"] == pytest.approx(3000.0) and not parts["excluded"]
    assert OB.his_cash(ctx) == pytest.approx(5000.0)
    assert OB.his_cash(ctx, exclude_banks=True) == pytest.approx(2000.0)  # the override
    # estimated cash (hidden: the fork base / belief, which credits deposits as cash): reduced
    est = _ctx(gd, cash=5000.0, obs_cash=None, towers=(farm, plain))
    p2 = OB.his_cash_parts(est)
    assert p2["source"] == "base" and p2["excluded"]
    assert OB.his_cash(est) == pytest.approx(2000.0)
    assert OB.his_cash(est, exclude_banks=False) == pytest.approx(5000.0)
    assert OB.his_cash(_ctx(gd, cash=5000.0, obs_cash=None, towers=(plain,))) == pytest.approx(5000.0)
    # never below 0
    assert OB.his_cash(_ctx(gd, cash=1000.0, obs_cash=None, towers=(farm,))) == 0.0
    # the ledger alone (no balance in the base): it carries his deposits across rounds in ctx.cache, also while
    # his cash is measured, so the first hidden read already knows them
    from bloonsim.decision.econ import bank_params

    dep = bank_params(gd, "BananaFarm", 0, 4)[0]
    bare = _tower(9, "BananaFarm", (1, 1, 1, 1), bank=None)
    cache: dict = {}
    assert OB.his_cash(_ctx(gd, cash=5000.0, towers=(bare,), rnd=10, cache=cache)) == pytest.approx(5000.0)
    assert OB.his_cash(_ctx(gd, cash=5000.0, towers=(bare,), rnd=11, cache=cache)) == pytest.approx(5000.0)
    low = OB.his_cash(_ctx(gd, cash=5000.0, obs_cash=None, towers=(bare,), rnd=12, cache=cache))
    assert low < 5000.0 and 5000.0 - low >= dep - 1e-6
    # a withdrawal of his empties that bank
    wd = NS(kind=NS(value="bank_withdrawn"), player=1, data={"tower": 9})
    assert OB.his_cash(_ctx(gd, cash=5000.0, obs_cash=None, towers=(bare,), rnd=12, cache=cache,
                            events=(wd,))) == pytest.approx(5000.0)


def test_the_observed_branch_needs_two_rush_windows(gd, rush_at):
    one = {"windows": 1, "min_windows": 2, "shown": ("buy",), "buys_per_window": 2.0, "eco_windows": 0}
    assert "observed" not in {b.key for b in OB.branches(_ctx(gd, profile=one), HOLD)}
    two = dict(one, windows=2, shown=("power",))
    rows = {b.key: b for b in OB.branches(_ctx(gd, profile=two), HOLD)}
    assert "observed" in rows
    ob = rows["observed"]
    assert "income" not in ob.reaction_set  # he never bought in a rush window: the building model is dropped
    assert "tower_boost" in ob.reaction_set  # powers are never skipped (observed_filter)
    assert ob.his_sells == ()  # he never sold
    assert ob.weight == pytest.approx(OB.OBSERVED_PRIOR) and "spec §4" in ob.note
    farm = _tower(7, "BananaFarm", (0, 0))
    sold = dict(two, shown=("buy", "sell"))
    ob2 = {b.key: b for b in OB.branches(_ctx(gd, profile=sold, towers=(farm,)), HOLD)}["observed"]
    assert "income" in ob2.reaction_set and ob2.his_sells == ("BananaFarm",)


def test_pro_branches_only_for_sending_candidates(gd, rush_at):
    sends = {b.key: b for b in OB.branches(_ctx(gd), _send("PinkGroup1"))}
    assert {"pro:0", "pro:1", "joint"} <= set(sends)
    p0 = sends["pro:0"]
    assert p0.reaction_set[0] == "pro:0" and "human_responses.json" in p0.note and "human_reactions.json" in p0.note
    assert p0.delay == OB._delay(OB.threat_class_of(_send("PinkGroup1").plan, gd))[0]
    # the rows replayed are the ones the forker gets from pro_responses (the kill finder's pro_responses dict)
    sets = OB.pro_responses(_ctx(gd))
    assert sets and all(isinstance(v, tuple) for v in sets.values())
    hold = {b.key for b in OB.branches(_ctx(gd, queue=[NS(remaining_count=2, sender=1)]), HOLD)}
    assert not any(k.startswith("pro:") for k in hold)
    assert not any(k.startswith("pro:") for k in (b.key for b in OB.branches(_ctx(gd), HOLD)))


def test_live_m19_t8704_his_greens_on_our_field_make_the_rush_not_plausible(gd):
    """m19 t8704 (r7): his Greens already on our field, his cash just spent; the rush branch bounded survival and
    pushed two farm sales. It may be forked and reported, never plausible."""
    from tests.decision._live_positions import position

    pos = position("m19:t8704")
    obs = pos.obs()
    ctx = PlanContext(state=pos.state, obs=obs, me=pos.player, gd=pos.gd, tick=int(obs.tick), round=int(obs.round),
                      cash=float(obs.me.cash), free=float(obs.me.cash), income=float(obs.me.income or 0.0),
                      his_loadout=tuple(obs.opponent.loadout_towers or ()), cache={})
    # his Greens are a pure eco stream (GreenGroup1, no camo / regrow): by the project's own definition not a rush,
    # so invariant (g)'s "a rush IS on the field" does not open (the v2 planner's first headless run sold its only farm
    # against a RedGroup1 eco stream through that gap); the rush branch stays implausible on his spent cash
    assert not OB.his_rush_on_our_field(ctx)
    rows = {b.key: b for b in OB.branches(ctx, HOLD)}
    assert "rush" not in rows or not rows["rush"].plausible
    print({k: (round(b.weight, 3), b.plausible, b.note) for k, b in rows.items()})


def test_live_m14_t24072_bfb_against_his_buccaneer(gd):
    from tests.decision._live_positions import position

    pos = position("m14:t24072")
    from bloonsim.decision.rushes import lattice_for_state

    obs = pos.obs()
    me = pos.player
    st = pos.state
    lat = lattice_for_state(st, me, pos.gd, cash=float(obs.me.cash))
    bfb = [p for p in lat.minimal_plans(("BFB",)) if p.boost == "none"]
    if not bfb:
        pytest.skip("no BFB plan affordable at the position")
    cand = Candidate(label=f"send:{bfb[0].key}", kind="attack", actions=(), cost=float(bfb[0].cost), plan=bfb[0])
    lo = obs.opponent.loadout_towers or ()
    ctx = PlanContext(state=st, obs=obs, me=me, gd=pos.gd, tick=int(obs.tick), round=int(obs.round),
                      cash=float(obs.me.cash), free=float(obs.me.cash), income=float(obs.me.income or 0.0),
                      his_loadout=tuple(lo), cache={})
    rows = OB.branches(ctx, cand)
    keys = [b.key for b in rows]
    assert keys[0] == "none" and len(rows) <= 5
    assert _table_sum(rows) == pytest.approx(1.0) and rows[0].weight >= OB.NONE_FLOOR - 1e-12
    if "MonkeyBuccaneer" in OB.his_loadout(ctx):
        assert "takedown" in keys
    assert OB.his_cash(ctx) >= 0.0
    for b in rows:
        print(b.key, round(b.weight, 3), b.reaction_set, b.delay, b.note)
    print("his cash", OB.his_cash_parts(ctx))
