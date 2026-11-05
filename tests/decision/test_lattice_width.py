"""T3 lattice width (``docs/decision/OVERHAUL_PLAN_2026-11-05.md``): the wide kill lattice carries the regrow zebra /
rainbow / ceramic, camo lead and MOAB + regrow families whatever the Pareto front's reduction keeps; the wide kill
think forks them big-first, with the near-kill variants unconditional, and logs every forked plan's per-reaction
verdicts. Real positions skip when the git-ignored sessions are absent."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from bloonsim.decision import rushes
from bloonsim.decision.thinks import ThinkInput, reaction_log, wide_kill_spec, widen_kill
from tests.decision._live_positions import position

#: the live kill lattice's options under the pro behaviour (``SearchPlayer._own_lattice_kw``: kill.burst "pro",
#: kill.board_camo, powers.boost_variants; SearchConfig kill_finder_spacings / kill_horizon_s / kill_finder_pairs)
LIVE_KW = dict(spacing_options="human,spaced:2", horizon_s=2.0, max_pairs=8, order="pro", board_camo=True,
               boost_variants=True)


def _lattice(name: str, *, wide: bool):
    pos = position(name)
    o = pos.obs()
    return rushes.lattice_for_state(pos.state, pos.player, pos.gd, cash=float(o.me.cash),
                                    income=float(o.me.income or 0.0), wide=wide, **LIVE_KW)


def test_t17834_wide_lattice_has_the_regrow_and_camo_families():
    narrow = _lattice("m6:t17834", wide=False)
    before = narrow.families(narrow.plans(256))
    for fam in ("regrow_ceramic", "regrow_rainbow", "regrow_zebra", "camo_lead"):
        assert fam not in before, before  # the match-6 lattice: none of them (§1 (d))
    lat = _lattice("m6:t17834", wide=True)
    plans = rushes.big_first(lat.plans(256))
    after = lat.families(plans)
    for fam in ("regrow_ceramic", "regrow_rainbow", "regrow_zebra", "camo_lead"):
        assert after.get(fam, 0) >= 3, after
    keys = [p.key for p in plans]
    # big-first: the dearest member of each family inside the first 20 plans (an 80-fork search reaches them)
    for fam in ("regrow_ceramic", "regrow_rainbow", "camo_lead"):
        i = next(i for i, p in enumerate(plans) if fam in rushes.plan_families(p, lat.by_key))
        assert i < 20, (fam, i, keys[:20])
    # fractions to 1.0: a level-0 plan of each family spends at least half the cash available
    for fam in ("regrow_ceramic", "regrow_rainbow", "camo_lead"):
        top = max(p.cost for p in plans if fam in rushes.plan_families(p, lat.by_key))
        assert top >= 0.5 * lat.avail, (fam, top, lat.avail)


def test_moab_regrow_from_the_moab_unlock_round():
    """MOABSpaced1 unlocks at our round counter 18 (t17834 / t18537 are round 17: no MOAB-class send exists for us
    there); from round 18 the wide lattice pairs the MOAB with a regrow family, MOAB first. t19838 (round 18) with
    the r17 cash $3,803 (its own $1,745 pays one $1,500 MOAB and nothing beside it)."""
    lat = _lattice("m6:t19838", wide=True).derive(cash=3803.0)
    plans = lat.plans(256)
    fams = lat.families(plans)
    assert fams.get("moab_regrow", 0) >= 1, fams
    p = next(p for p in plans if "moab_regrow" in rushes.plan_families(p, lat.by_key))
    assert lat.by_key[p.composition[0][0]].moab, p.key


def test_wide_static_part_is_a_superset_and_cached_apart():
    lat = _lattice("m6:t17834", wide=False)
    wl = lat.widened()
    assert wl.wide and wl is not lat and wl.widened() is wl
    narrow = {tuple(v.key for v in c) for c, _ in lat.comps}
    wide = {tuple(v.key for v in c) for c, _ in wl.comps}
    assert narrow < wide
    assert not lat.wide  # the cached static part of the narrow lattice is untouched
    assert len(lat.comps) < len(wl.comps)


def test_t9804_wide_adds_nothing_before_the_families_unlock():
    narrow = _lattice("m6:t9804", wide=False)
    wl = narrow.widened()
    assert [p.key for p in wl.plans(256)] == [p.key for p in narrow.plans(256)]


def test_widen_kill_input():
    lat = _lattice("m6:t17834", wide=False)
    plans = lat.plans(12)
    from bloonsim.decision.queries import Budget

    inp = ThinkInput(kind="kill", tick=17834, round=17, state=None, qkind="KILL",
                     params={"plans": plans, "expand": lat.siblings, "variants": lat.variant_plans, "variant_top": 2},
                     budget=Budget(24, 60000), applies_at=None)
    spec = wide_kill_spec(SimpleNamespace(get=lambda k, d=None: {"kill.wide": True}.get(k, d)))
    assert spec is not None and spec["forks"] == rushes.WIDE_FORKS
    w = widen_kill(inp, spec)
    assert w.budget.forks == 80 and w.budget.ticks == 200000
    assert w.params["near_frac"] == 0.0 and w.params["variant_top"] == 4
    keys = {p.key for p in w.params["plans"]}
    assert {p.key for p in plans} <= keys
    wl = w.params["expand"].__self__
    assert wl.wide and "regrow_ceramic" in wl.families(w.params["plans"])
    assert wide_kill_spec(SimpleNamespace(get=lambda k, d=None: d)) is None  # absent: the think as before
    assert widen_kill(ThinkInput(kind="kill", tick=0, round=0, state=None, qkind="KILL", params={}, budget=None,
                                 applies_at=None), spec).params == {}


def test_reaction_log_rows():
    plan = SimpleNamespace(key="6xCeramicSpaced1+r|human", cost=1500.0, tags=frozenset({"regrow", "ceramic"}))
    rows = reaction_log(SimpleNamespace(evaluated=[
        SimpleNamespace(plan=plan, verdict="kill", lives_taken=111, lives_before=111, kill=True, robust=False,
                        reactions={"income": "held", "sell_buy": "kill"}, note=""),
        SimpleNamespace(plan=plan, verdict="pruned", lives_taken=0, lives_before=111, kill=False, robust=None,
                        reactions={}, note="subset"),
        SimpleNamespace(plan=plan, verdict="held", lives_taken=40, lives_before=111, kill=False, robust=None,
                        reactions={}, note="")]))
    assert rows == ["6xCeramicSpaced1+r|human $1500 [ceramic,regrow] | none=kill 111/111 | income=held sell_buy=kill"
                    " | -> fragile",
                    "6xCeramicSpaced1+r|human $1500 [ceramic,regrow] | none=held 40/111 | -> held"]


@pytest.mark.parametrize("wide", [False, True])
def test_lattice_build_is_fast(wide):
    import time

    lat = _lattice("m6:t17834", wide=False)
    t0 = time.perf_counter()
    (lat.widened() if wide else lat.derive(cash=lat.view.cash - 1.0)).plans(256)
    assert time.perf_counter() - t0 < 1.0
