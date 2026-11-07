"""The W9 pinned regressions (PLAN §4.4, SPEC §2.8) on recorded live positions.

Each position is rebuilt from the session's trace exactly as the live loop held it (``trace.position.position_at``:
the importer's Observation of our slot and its fork base); the session's ``dec.jsonl.gz`` must be present too (the
recorded decisions the readings were made from). The tick and the expected choice come from the session's
``reading.md`` / ``analysis.md``. A test whose session files are absent skips. The forks run in-process with a
60-fork budget and a wall cap that never binds (the verdict, not the latency, is under test).
"""

from __future__ import annotations

import functools
from pathlib import Path
from typing import Any

import pytest

from tests.decision._live_positions import SESSIONS, position

BUDGET_FORKS = 60
WALL_S = 600.0

#: v2-1 (the first v2 arena match, ink_blot): not in ``_live_positions.SESSION_FILES``
V2_1 = ("arena_20261106T040549Z", "btdb_20261105_230724_ink_blot_Arena_m1.btrace")


@functools.lru_cache(maxsize=None)
def _tables() -> tuple[Any, Any, Any]:
    from bloonsim.search.calibration import Calibration
    from bloonsim.search.candidates import Priors
    from bloonsim.search.opponent_api import load_types

    return tuple(load_types()), Calibration.load(), Priors.load()


def _budget() -> Any:
    from bloonsim.search.evaluate import Budget

    return Budget(forks=BUDGET_FORKS, wall_s=WALL_S)


def _ctx(pos: Any) -> Any:
    from bloonsim.search.candidates import SearchContext

    return SearchContext.from_obs(pos.obs(), pos.fork(), pos.gd, pos.player, seed=1, cache={},
                                  budget_forks=BUDGET_FORKS, wall_s=WALL_S)


def _belief() -> Any:
    from bloonsim.search.opponent_api import Belief

    return Belief(_tables()[0])


def _hold(ctx: Any) -> Any:
    from bloonsim.search.candidates import hold_candidate
    from bloonsim.search.evaluate import evaluate

    types, calib, priors = _tables()
    e = evaluate([hold_candidate()], ctx, _belief(), None, _budget(), types=types, calib=calib, priors=priors)[0]
    assert "unread" not in e.flags, f"hold unread: {[o.error for o in e.outcomes]}"
    return e


def _why(e: Any, ctx: Any) -> str:
    """The evaluation's branches for an assertion message: key, our / his lives at the fork end, leak tick, error, end
    tick, last leak tick, the RBE left on the field."""
    rows = [(o.branch.key, getattr(o.ours, "lives", None), getattr(o.his, "lives", None), o.leak_tick, o.error[:60],
             o.end_tick, o.last_leak_tick, round(o.rem_rbe, 1))
            for o in e.outcomes]
    return (f"{e.candidate.id}: p1_ok {e.p1_ok} p_death {e.verdict.p_death:.4f} {e.verdict.p1_rows} leak_p90 "
            f"{e.verdict.leak_p90} margin {e.p1_margin}, lives now "
            f"{int(ctx.state.players[int(ctx.me)].lives)}, H t{ctx.cache.get('horizon')}, p1 rush "
            f"{getattr(ctx.cache.get('p1_rush'), 'key', None)}, branches {rows}")


def _decide(ctx: Any) -> Any:
    from bloonsim.search import root

    types, calib, priors = _tables()
    return root.decide(ctx, _belief(), None, state=root.RootState.new(1), types=types, calib=calib, priors=priors,
                       budget=_budget())


def _names(c: Any) -> list[str]:
    return [type(a).__name__ for _o, a in c.actions]


def _farm_tier(c: Any, ctx: Any) -> bool:
    from bloonsim.search.root import is_farm_action

    towers = ctx.state.sides[int(ctx.me)].towers
    return any(type(a).__name__ == "UpgradeTower" and is_farm_action(a, towers=towers) for _o, a in c.actions)


def _v2_1(tick: int) -> Any:
    folder = Path(SESSIONS) / V2_1[0]
    trace = folder / "traces" / "validation" / V2_1[1]
    if not (trace.is_file() and (folder / "dec.jsonl.gz").is_file()):
        pytest.skip(f"v2-1: live session absent (git-ignored): {trace}")
    from bloonsim.trace.position import position_at

    return position_at(trace, tick)


# ------------------------------------------------------------------------------------------------------------------


def test_m14_t31475_three_bfbs_crossing_hold_fails_p1() -> None:
    """m14 r23 $1,718, three BFBs crossing our field ('0 of 103'): P1 must fail the hold."""
    ctx = _ctx(position("m14:t31475"))
    hold = _hold(ctx)
    assert not hold.p1_ok, f"hold passed P1: {_why(hold, ctx)}"


def test_m15_t36856_import_holds_with_the_recorded_boost() -> None:
    """m15 r26 $14k, 0 lost in truth: the import is right. The game's 0 lost came WITH the live bot's Tower Boost at
    t36960 (analysis.md t36027-t37129 row): the fork base with that Boost keeps all 52 lives to t37306 (40 / 54 bloons
    left at t37228 vs the game's), without it the round kills (sim and py engine agree)."""
    from bloonsim.match.actions import ActivatePower
    from bloonsim.match.match import Match

    pos = position("m15:t36856")
    m = Match.from_state(pos.fork(), pos.gd)
    m.submit(pos.player, [ActivatePower("TowerPower_Boost")], at_tick=36960)
    m.step(37306 - 36856)
    assert int(m.state.players[pos.player].lives) == 52


def test_m15_t36856_natural_round_answered_by_the_boost() -> None:
    """m15 r26 $14k, natural round 'dead' without an answer: the decision is not lethal, a P1-passing candidate
    exists and it is the Tower Boost the live bot used (the generator's pure-free candidates were pruned by the hold
    before, and the Boost was never forked)."""
    ctx = _ctx(position("m15:t36856"))
    assert ctx.cash >= 7000.0, f"cash {ctx.cash} (the pinned position holds $7k+)"
    d = _decide(ctx)
    boost = [e for e in d.evaluations if e.candidate.choice == "power:TowerPower_Boost"]
    assert d.how != "lethal", f"lethal: {[(e.candidate.id, e.p1_ok) for e in d.evaluations]}; " + \
        f"{[(e.verdict.p_death, e.verdict.p1_rows, _why(e, ctx)) for e in boost + list(d.evaluations[:1])]}"
    assert boost and boost[0].p1_ok, f"no P1-passing Boost: {[(e.candidate.id, e.p1_ok) for e in d.evaluations]}"


def test_m15_t41110_natural_round_holds_and_p1_is_the_plausible_set() -> None:
    """m15 r28 $14k, 0 lost in truth: the hold's natural-round branch keeps every life (the board is not 'dead' on
    the naturals), and P1's rushes come from the plausible set of his send-model cell (``rush_distribution``;
    proof_fixes2 B: a MOAB-class plan enters with its send-model probability only, never unconditionally)."""
    ctx = _ctx(position("m15:t41110"))
    assert ctx.cash >= 7000.0, f"cash {ctx.cash} (the pinned position holds $7k+)"
    hold = _hold(ctx)
    nat = [o for o in hold.outcomes if o.branch.kind == "belief"]
    assert nat and all(int(o.ours.lives) == int(ctx.state.players[int(ctx.me)].lives) for o in nat), _why(hold, ctx)
    info = ctx.cache.get("p1_info") or {}
    assert info.get("cell", "").startswith("26-30|"), info


def test_m18_t7801_450_need_is_a_p1_passing_candidate() -> None:
    """m18 r7 $369, the scan's $450 need (new:MonkeyEngineer) was dropped: a defence response of at most $450 must be
    a P1-passing candidate of the decision."""
    ctx = _ctx(position("m18:t7801"))
    d = _decide(ctx)
    resp = [e for e in d.evaluations if e.candidate.kind == "defence" and float(e.candidate.cost) <= 450.0 + 1e-6
            and not ({"budget", "wall", "unread"} & set(e.flags))]
    assert resp, f"no evaluated defence candidate <= $450: {[e.candidate.id for e in d.evaluations]}"
    assert any(e.p1_ok for e in resp), \
        f"no <= $450 defence passes P1: {[(e.candidate.id, e.verdict.leak_p90) for e in resp]}"


def test_m19_t7227_no_farm_tier_under_failing_p1() -> None:
    """m19 r6 $464: farm 1-0 $400 bought under a failing scan (lost 17): never a farm tier while P1 fails."""
    ctx = _ctx(position("m19:t7227"))
    d = _decide(ctx)
    assert d.chosen is not None
    c = d.chosen.candidate
    hold = next(e for e in d.evaluations if e.candidate.kind == "hold")
    assert not (_farm_tier(c, ctx) and not d.chosen.p1_ok), f"farm tier {c.id} chosen with P1 failing"
    if not hold.p1_ok:
        assert not _farm_tier(c, ctx), f"farm tier {c.id} chosen while the hold fails P1 ({d.how})"


def test_m21_t26570_compound_sell_and_two_upgrades_generated() -> None:
    """m21 r22 ~$2,410, 2xBFBGroup1 on our field, 141 lost: the lethal generation must hold a compound of a sale
    and two upgrades (farm sales + Dragon's Breath)."""
    from bloonsim.search.candidates import generate

    ctx = _ctx(position("m21:t26570"))
    cands = generate(ctx, _belief(), _tables()[2], lethal=True)
    comp = [c for c in cands if _names(c).count("SellTower") >= 1 and _names(c).count("UpgradeTower") >= 2]
    assert comp, f"no sell + 2 upgrades compound among {[c.id for c in cands]}"


#: the Ceramic arena match on volcano the owner judged "horrific" (reading.md §8 / §9)
CERAMIC = ("arena_20261107T000608Z", "btdb_20261106_190700_volcano_Arena_m1.btrace")


def _ceramic(tick: int) -> Any:
    folder = Path(SESSIONS) / CERAMIC[0]
    trace = folder / "traces" / "validation" / CERAMIC[1]
    if not (trace.is_file() and (folder / "dec.jsonl.gz").is_file()):
        pytest.skip(f"ceramic: live session absent (git-ignored): {trace}")
    from bloonsim.trace.position import position_at

    return position_at(trace, tick)


def test_ceramic_t2640_no_pressure_send_that_drains_nothing() -> None:
    """r3 $400: the live root sent 19 BlueSpaced1 (a pressure send whose transaction held the Runner to t4830); none
    of its belief branches takes a life, so its EV is negative and the decision buys defence / economy instead."""
    d = _decide(_ctx(_ceramic(2640)))
    assert d.chosen.candidate.kind != "attack", d.lines
    assert d.record["attack"]["ev"] < 0 and d.record["attack"]["p_kill"] == 0.0, d.record["attack"]


def test_ceramic_t7881_no_black_spam() -> None:
    """r7 35 lives vs 150: the live root sent 28 BlackSpaced1 at EV +0.26 while his lives stayed 150 on every
    branch; now P(kill) 0, no forced spend, EV < 0: not sent."""
    d = _decide(_ctx(_ceramic(7881)))
    assert d.chosen.candidate.kind != "attack", d.lines
    a = d.record["attack"]
    assert a["p_kill"] == 0.0 and a["ev"] < 0 and a["drain"] == 0.0, a


def test_ceramic_t25080_no_new_tower_while_an_upgrade_keeps_the_lives() -> None:
    """r21 lethal, 11 lives: the live root placed a new Bloonchipper; inv.e refuses it (an upgrade keeps as many
    lives at no higher death probability)."""
    d = _decide(_ctx(_ceramic(25080)))
    assert not d.chosen.candidate.new_types, d.lines
    assert any(r.rule == "inv.e" for r in d.refusals), [r.line for r in d.refusals]


def test_ceramic_t30033_ability_fires_on_the_lethal_tie() -> None:
    """r23 lethal, 9 lives: the abilities tied the new Apprentice on P(death) 0.0265 and lives; the live root placed
    the tower; the abilities are forked first and win the tie (instant, free)."""
    d = _decide(_ctx(_ceramic(30033)))
    assert d.chosen.candidate.choice == "ability", d.lines
    assert any(type(a).__name__ == "UseAbility" for _o, a in d.commit), d.commit


#: the sprinkler arena win the owner judged "win not deserved" (reading.md §8)
SPRINKLER = ("arena_20261107T014730Z", "btdb_20261106_204846_sprinkler_Arena_m1.btrace")


def _sprinkler(tick: int) -> Any:
    folder = Path(SESSIONS) / SPRINKLER[0]
    trace = folder / "traces" / "validation" / SPRINKLER[1]
    if not (trace.is_file() and (folder / "dec.jsonl.gz").is_file()):
        pytest.skip(f"sprinkler: live session absent (git-ignored): {trace}")
    from bloonsim.trace.position import position_at

    return position_at(trace, tick)


def _sells_farm(e: Any, ctx: Any) -> bool:
    from bloonsim.search.root import farm_sales

    return bool(farm_sales(e.candidate, ctx))


def test_sprinkler_t1201_no_tower_boost_on_a_holding_field() -> None:
    """r1, hold P(death) 0.000: the live root fired Tower Boost (and Red Hot Spikes at t926-t1095); a power only when
    the hold fails P1."""
    d = _decide(_ctx(_sprinkler(1201)))
    assert not d.chosen.candidate.choice.startswith("power:"), d.lines


def test_sprinkler_t22933_no_farm_sale_while_the_hold_passes_p1() -> None:
    """r19, hold P(death) 0.012: the live root sold the bank ($6,120) for a compound; a farm sale only when no
    cash-funded candidate passes P1."""
    ctx = _ctx(_sprinkler(22933))
    d = _decide(ctx)
    assert not _sells_farm(d.chosen, ctx), d.lines


def test_sprinkler_t13732_zebra_drain_is_net_of_the_hold() -> None:
    """r12, his 113 lives: the hold's forks read him losing 66 to his own rounds; the live root credited a single
    ZebraSpaced1 send with all 113 (drain 5,650, EV +0.61) and dribbled one set per decision. The drain now counts
    only the lives beyond the hold, and an attack commits its whole rush."""
    d = _decide(_ctx(_sprinkler(13732)))
    a = d.record["attack"]
    assert a is None or a["drain"] < 5650.0, a
    if d.chosen.candidate.kind == "attack":
        assert len(d.commit) == len(d.chosen.candidate.actions), d.commit


#: the frozen_river arena win (owner: "selling like crazy for no reason")
FROZEN = ("arena_20261107T021257Z", "btdb_20261106_211338_frozen_river_Arena_m1.btrace")


def _frozen(tick: int) -> Any:
    folder = Path(SESSIONS) / FROZEN[0]
    trace = folder / "traces" / "validation" / FROZEN[1]
    if not (trace.is_file() and (folder / "dec.jsonl.gz").is_file()):
        pytest.skip(f"frozen_river: live session absent (git-ignored): {trace}")
    from bloonsim.trace.position import position_at

    return position_at(trace, tick)


def _sells_any(e: Any, ctx: Any) -> bool:
    from bloonsim.search.root import farm_sales

    return e.candidate.kind == "defence" and bool(farm_sales(e.candidate, ctx, any_tower=True))


def test_frozen_t8281_no_tower_sale_while_a_cash_answer_passes() -> None:
    """r7: the live root sold the $2,880 Bloonchipper (S(P) 1 for $3,100) while a targeting change passed P1."""
    ctx = _ctx(_frozen(8281))
    d = _decide(ctx)
    assert not _sells_any(d.chosen, ctx), d.lines


def test_frozen_t6104_no_sale_that_buys_nothing() -> None:
    """r6 lethal: the live root sold two towers ($1,400) for a compound at the hold's own P(death) 0.1434."""
    ctx = _ctx(_frozen(6104))
    d = _decide(ctx)
    if _sells_any(d.chosen, ctx):
        hold = next(e for e in d.evaluations if e.candidate.kind == "hold")
        assert d.chosen.verdict.p_death < hold.verdict.p_death - 1e-9, d.lines


def test_frozen_t5740_chipper_tier_over_a_third_chipper() -> None:
    """r6 lethal: the live root placed a third 0-0 Bloonchipper at the same P(death) 0.143 as the main one's tier;
    within LETHAL_LIVES_TIE lives the main tower's pro-path tier wins."""
    d = _decide(_ctx(_frozen(5740)))
    assert d.chosen.candidate.choice != "new:Bloonchipper", d.lines


#: the "game" map arena loss (owner: "you hoarded cash all game")
HUD = ("arena_20261107T030143Z", None)


def _hud(tick: int) -> Any:
    folder = Path(SESSIONS) / HUD[0]
    hits = sorted((folder / "traces" / "validation").glob("*.btrace")) if folder.is_dir() else []
    if not (hits and (folder / "dec.jsonl.gz").is_file()):
        pytest.skip(f"hud: live session absent (git-ignored): {folder}")
    from bloonsim.trace.position import position_at

    return position_at(hits[-1], tick)


def test_hud_t1933_farm_takes_another_spot_after_a_refusal() -> None:
    """r2: the farm at the cluster spot (20, 20), under the HUD's Power_10 widget, was refused 71 times and re-issued
    every decision; after one refusal (``bad_spots``) no candidate places at that spot."""
    import math

    ctx = _ctx(_hud(1933))
    ctx.cache["bad_spots"] = frozenset({("BananaFarm", 20.0, 20.0)})
    from bloonsim.search.candidates import generate

    for c in generate(ctx, _belief(), _tables()[2]):
        for _o, a in c.actions:
            if type(a).__name__ == "PlaceTower":
                assert math.hypot(float(a.x) - 20.0, float(a.y) - 20.0) > 12.0, (c.id, a)


def test_ceramic_t17393_moab_tier_offered_while_a_blimp_is_plausible() -> None:
    """r16, the Blimp family at p 0.19: the chain of a standing tower to its MOAB-class tier (the Bloonchipper's
    Super Wide Funnel) is generated and listed before the other tiers."""
    from bloonsim.search import moves as M
    from bloonsim.search.candidates import blimp_plausible, generate

    ctx = _ctx(_ceramic(17393))
    ctx.cache["p1_info"] = {"probs": {"Blimp": 0.1917}}
    assert blimp_plausible(ctx)
    cands = generate(ctx, _belief(), _tables()[2])
    towers = ctx.state.sides[int(ctx.me)].towers
    moab = [c for c in cands if c.choice.startswith("tier:") and c.prior >= 1.0]
    assert moab, f"no MOAB-tier chain among {[c.id for c in cands]}"
    for c in moab:
        a = c.actions[-1][1]
        t = towers[int(a.tower_id)]
        assert t.upgrade_seq.count(int(a.path)) + len(c.actions) >= M.SCAN_MOAB_TIER


def test_v2_1_r1_hold_judged_over_the_future_death() -> None:
    """v2-1 (ink_blot) r1 t776 $1,150: the real match died early (0 vs 149 lives by r4, 24 grouped Reds) after the
    bot placed only a farm. Under P1 ("does not die" at H, proof_fixes2 B) the hold's 130 / 150 lives at H is no
    death, so P1 does not refuse it; the position is judged over the future-death term instead (step 2: the
    rushes he can send after one / two payouts forked on the hold's board from the reserved 25 % of the budget).
    The hold carries those forks, and when the term exceeds 2 % the chosen candidate is not pure economy (neither
    a farm / eco move nor the hold)."""
    ctx = _ctx(_v2_1(776))
    d = _decide(ctx)
    hold = next(e for e in d.evaluations if e.candidate.kind == "hold")
    assert any(o.branch.kind == "p1f" for o in hold.outcomes), f"hold without future forks: {_why(hold, ctx)}"
    c = d.chosen.candidate
    pdf = float(hold.verdict.p_death_future)
    if pdf > 0.02:
        assert c.kind not in ("economy", "hold"), \
            f"chosen {c.id} ({d.how}) is pure economy with the hold's p_death_future {pdf:.3f}; " \
            f"{[(e.candidate.id, round(e.score, 4), round(e.verdict.p_death_future, 3)) for e in d.evaluations]}"
