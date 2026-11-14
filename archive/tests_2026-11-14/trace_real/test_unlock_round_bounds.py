"""A8 (bounds): the first camo / regrow purchase seen in the traces is allowed by the sim at the sender's round
(ROADMAP A8, ES §8.1 "Unlock round", ``match/sends.py`` ``modifier_unlock_rounds`` / ``quote``).

The menu state is not recorded, so a trace only bounds the unlock round from above: a send bought in round R proves
``unlock <= R``; only a send bought in the unlock round itself (session P1) proves the value. Found:

* mine (Battles TV, Arena Default: CamoUnlockRound 12, RegenUnlockRound 8, BloonUnlockRoundOffset 2): the first
  regrow send is player 1's YellowGroup1 regrow at frame 9726 (stamp 9725, wave in field 0's queue at 9727), in
  round 8 (8781-10102). The sim's regrow unlock is the raw 8 (``camo_regrow_unlock_offset_applies = False``), so
  that purchase is allowed; with the offset applied it would be round 10 and the purchase impossible, so this trace
  also excludes the knob value True (with offset 2).
* swamp (Speed Bananza, offset 0): the first camo send is player 0's LeadGroup1 camo + regrow at frame 11684 (stamp
  11683, wave in field 1's queue at 11685), round 14 (10979-12069): camo unlock <= 14 (sim: 12).
* park: no camo or regrow send.
"""

from __future__ import annotations

import dataclasses
from functools import lru_cache
from typing import Any

import pytest

from tests.trace_real._traces import needs, path


@lru_cache(maxsize=None)
def first_modifier_sends(key: str) -> tuple[Any, dict[str, tuple[int, int, int, Any]]]:
    """(trace context, {"camo" | "regrow": (frame, sender, sender's round, SendBloons)}) for the first such send."""
    import bisect

    from bloonsim.match import actions as A
    from bloonsim.trace import dataset as DS

    ctx = DS.open_context(path(key))
    starts: list[list[tuple[int, int]]] = [[], []]
    last = [None, None]
    for fr in ctx.trace.frames():
        if fr.slot in (0, 1) and fr.round is not None:
            rd = int(fr.round.get("round", 0))
            if last[fr.slot] is None or rd != last[fr.slot]:
                starts[fr.slot].append((fr.tick, rd))
            last[fr.slot] = rd
    acts, _ = DS.derive(ctx)
    out: dict[str, tuple[int, int, int, Any]] = {}
    for ta in acts:
        a = ta.action
        if not isinstance(a, A.SendBloons):
            continue
        frame = ta.tick + ctx.offset
        i = bisect.bisect_right([t for t, _ in starts[ta.player]], frame) - 1
        rnd = starts[ta.player][i][1] if i >= 0 else 0
        for kind, on in (("camo", a.camo), ("regrow", a.regrow)):
            if on and kind not in out:
                out[kind] = (frame, ta.player, rnd, a)
    return ctx, out


def _quote(ctx: Any, player: int, a: Any, rnd: int, *, offset_applies: bool | None = None) -> Any:
    from bloonsim.match.match import new_state
    from bloonsim.match.sends import quote

    cfg = ctx.config
    if offset_applies is not None:
        cfg = dataclasses.replace(cfg, unknowns=dataclasses.replace(
            cfg.unknowns, camo_regrow_unlock_offset_applies=offset_applies))
    ms = new_state(cfg, ctx.gd)
    return ms, quote(ms, ctx.gd, player, a.bloonset, a.camo, a.regrow, round=rnd)


@pytest.mark.slow
@needs("tv_mine_arena")
def test_regrow_purchasable_by_round_8_on_mine():
    from bloonsim.match.sends import modifier_unlock_rounds

    ctx, first = first_modifier_sends("tv_mine_arena")
    assert "camo" not in first  # no camo send on mine
    frame, player, rnd, a = first["regrow"]
    assert (frame, player, rnd, a.bloonset, a.camo, a.regrow) == (9726, 1, 8, "YellowGroup1", False, True)
    r = ctx.gd.rules
    assert (r.camo_unlock_round, r.regen_unlock_round, r.bloon_unlock_round_offset) == (12, 8, 2)
    ms, q = _quote(ctx, player, a, rnd)
    assert q.unlocked and q.modifiers_allowed
    assert modifier_unlock_rounds(ms, ctx.gd)[1] <= rnd
    # the other knob value cannot explain the trace: regrow would unlock at 8 + 2 = 10
    ms2, q2 = _quote(ctx, player, a, rnd, offset_applies=True)
    assert modifier_unlock_rounds(ms2, ctx.gd)[1] == 10 and not q2.modifiers_allowed


@pytest.mark.slow
@needs("tv_swamp_speed_bananza")
def test_camo_purchasable_by_round_14_on_swamp():
    from bloonsim.match.sends import modifier_unlock_rounds

    ctx, first = first_modifier_sends("tv_swamp_speed_bananza")
    frame, player, rnd, a = first["camo"]
    assert (frame, player, rnd, a.bloonset, a.camo, a.regrow) == (11684, 0, 14, "LeadGroup1", True, True)
    assert first["regrow"][:3] == (11684, 0, 14)
    ms, q = _quote(ctx, player, a, rnd)
    assert q.unlocked and q.modifiers_allowed
    camo_round, regrow_round = modifier_unlock_rounds(ms, ctx.gd)
    assert camo_round <= rnd and regrow_round <= rnd


@pytest.mark.slow
@needs("tv_park_arena")
def test_park_has_no_modifier_send():
    _ctx, first = first_modifier_sends("tv_park_arena")
    assert first == {}


def test_target_rules_use_the_raw_modifier_rounds(gd):
    """Assault / Boosts Only (the default data): the sim's camo / regrow unlock rounds are the raw rule values."""
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import new_state
    from bloonsim.match.sends import modifier_unlock_rounds

    ms = new_state(MatchConfig(map_name="park", loadouts=(Loadout(("DartMonkey",)), Loadout(("DartMonkey",)))), gd)
    assert ms.config.unknowns.camo_regrow_unlock_offset_applies is False
    assert modifier_unlock_rounds(ms, gd) == (gd.rules.camo_unlock_round, gd.rules.regen_unlock_round)
