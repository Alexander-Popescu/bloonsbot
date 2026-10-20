"""PENDING (session P1): the economy of an authoritative client in a private park match (ROADMAP A2, A3 cost, A4 on an
authoritative receiver, A8 exact, A10 money; docs/ground_truth/PHASE_A_PLAN_2026-10-19.md §0 "Session P", §3).

Every test skips with the session name until ``tests/trace_real/_traces.py`` ``TRACES["private_park_P1"]`` names the
recording. What P1 contains (the user's script): a 2/0 farm by round 3, a 0/3 bank by round 8 clicked once around
round 12, an eco send every round from round 1 with ten or more send types, a camo and a regrow send in the first
round the camo button lights up, Tower / Bloon Boost and Red Hot Spikes twice each, play to round 15-18.

The local slot (``match.local_slot``) is authoritative: its cash, income and ``income_timer`` are the real ledger.
The other slot is a mirror (cash / income are 2 s network copies), so its economy is not compared.

Notes for the implementer who fills the constant:

* **Bank withdrawal (A10 route (b)) is not derived** (``bloonsim/trace/inputs.py`` "not derived: ... bank
  withdrawal"). It was not written on branch ``sim-a-econ`` because no trace on disk can test it: the only traces
  with banks are Battles TV mirrors (park, swamp), whose cash is a ``SetCash`` copy every 2 s and whose bank balance
  is not recorded, so a withdrawal's cash jump cannot be told from payouts and purchases there. On P1's local slot
  the click is one frame where cash rises by the bank's balance with no income payout (``income_timer`` did not
  wrap) and no pickup collected; derive ``WithdrawBank(<bank's placement ordinal>)`` at that frame
  (``match.actions.WithdrawBank``, ``engine.collectables.withdraw_bank``). With recorder v5 (``sim-a-rec``) the
  weapon record carries ``balance``: the jump must equal the balance of the frame before (and the diff compares
  ``towers.*.weapons.*.balance``). Until then :func:`test_p1_local_economy_diffs_clean_through_round_15` stops being
  clean at the click and reports it as the expected failure below.
* The remote slot's economy is ignored with the slot-qualified ignore ``s<remote>:player.cash`` of branch
  ``sim-a0-diff`` (PHASE_A_PLAN §4.2 item 3); before that lands the pattern matches nothing.
"""

from __future__ import annotations

import bisect
from functools import lru_cache
from typing import Any

import pytest

from tests.trace_real._traces import needs, path

KEY = "private_park_P1"
pytestmark = needs(KEY)
LAST_ROUND = 15
#: frames between a local purchase and its cash drop / the wave in the opponent mirror's queue (searched both ways)
SEND_WINDOW = 2


@lru_cache(maxsize=None)
def context() -> Any:
    from bloonsim.trace import dataset as DS

    ctx = DS.open_context(path(KEY))
    assert not ctx.spectator and not ctx.sandbox
    return ctx


def local_slot() -> int:
    ls = (context().trace.match or {}).get("local_slot")
    assert ls in (0, 1)
    return int(ls)


@lru_cache(maxsize=None)
def frames_of(slot: int) -> tuple[Any, ...]:
    return tuple(fr for fr in context().trace.frames(slot) if fr.slot == slot)


def round_starts(slot: int) -> list[tuple[int, int]]:
    out, last = [], None
    for fr in frames_of(slot):
        if fr.round is not None:
            rd = int(fr.round.get("round", 0))
            if rd != last:
                out.append((fr.tick, rd))
            last = rd
    return out


def round_at(slot: int, tick: int) -> int:
    rs = round_starts(slot)
    i = bisect.bisect_right([t for t, _ in rs], tick) - 1
    return rs[i][1] if i >= 0 else 0


def end_of_round(slot: int, rnd: int) -> int:
    """Last frame before round ``rnd + 1`` starts (the trace's end when it never does)."""
    for t, r in round_starts(slot):
        if r == rnd + 1:
            return t - 1
    return frames_of(slot)[-1].tick


@lru_cache(maxsize=None)
def local_sends() -> tuple[tuple[int, Any], ...]:
    """(frame, SendBloons) bought by the local player (derived from the opponent mirror's queue)."""
    from bloonsim.match import actions as A
    from bloonsim.trace import dataset as DS

    ctx = context()
    acts, _ = DS.derive(ctx)
    ls = local_slot()
    return tuple((ta.tick + ctx.offset, ta.action) for ta in acts
                 if ta.player == ls and isinstance(ta.action, A.SendBloons))


def test_p1_local_economy_diffs_clean_through_round_15():
    """A2 (income timer carry over 15 rounds), A3 (cash after every send), A10 (farm cash), A4 (sent queue on an
    authoritative receiver): the diff with no economy ignore on the local slot is clean to the end of round 15."""
    from bloonsim.trace import dataset as DS

    ctx = context()
    remote = 1 - local_slot()
    end = end_of_round(local_slot(), LAST_ROUND)
    assert round_at(local_slot(), end) >= LAST_ROUND, "P1 ended before round 15"
    acts, _ = DS.derive(ctx)
    rep = DS.replay(ctx, acts, max_ticks=end - ctx.offset, tol=0.0,
                    ignore=[f"s{remote}:player.cash", f"s{remote}:player.income"])
    if rep.diverged and rep.slot == local_slot() and rep.differences:
        d = rep.differences[0]
        if d.path == "player.cash" and float(d.real) > float(d.sim):
            pytest.xfail(f"tick {rep.tick}: local cash {d.real} > sim {d.sim}: a bank withdrawal (not derived, see the "
                         "module docstring)")
    assert not rep.diverged, rep.format(20)


def test_p1_cash_per_send():
    """A3 cost: every local send lowers the authoritative cash by ``quote().cost`` within SEND_WINDOW frames of its
    stamp; ten or more send types, camo and regrow among them."""
    from bloonsim.match.match import new_state
    from bloonsim.match.sends import quote

    ctx = context()
    ls = local_slot()
    ms = new_state(ctx.config, ctx.gd)
    cash = {fr.tick: float(fr.player["cash"]) for fr in frames_of(ls) if fr.player is not None}
    sends = local_sends()
    assert len({a.bloonset for _, a in sends}) >= 10
    assert any(a.camo for _, a in sends) and any(a.regrow for _, a in sends)
    bad = []
    for t, a in sends:
        cost = quote(ms, ctx.gd, ls, a.bloonset, a.camo, a.regrow).cost
        drops = [cash[f - 1] - cash[f] for f in range(t - SEND_WINDOW, t + SEND_WINDOW + 1)
                 if f in cash and f - 1 in cash]
        if not any(abs(d - cost) <= 1e-9 for d in drops):
            bad.append((t, a.bloonset, a.camo, a.regrow, cost, drops))
    assert bad == []


def test_p1_camo_and_regrow_bought_in_their_unlock_round():
    """A8 exact: the first local camo and regrow sends fall in the sim's unlock rounds (P1 bought them in the first
    round the camo button lit up; regrow unlocks first, so its first purchase may be later than its unlock)."""
    from bloonsim.match.match import new_state
    from bloonsim.match.sends import modifier_unlock_rounds, quote

    ctx = context()
    ls = local_slot()
    ms = new_state(ctx.config, ctx.gd)
    camo_round, regrow_round = modifier_unlock_rounds(ms, ctx.gd)
    camo = [(t, a) for t, a in local_sends() if a.camo]
    regrow = [(t, a) for t, a in local_sends() if a.regrow]
    assert camo and regrow
    t, a = camo[0]
    assert round_at(ls, t) == camo_round
    assert quote(ms, ctx.gd, ls, a.bloonset, a.camo, a.regrow, round=camo_round).modifiers_allowed
    assert not quote(ms, ctx.gd, ls, a.bloonset, a.camo, a.regrow, round=camo_round - 1).modifiers_allowed
    assert round_at(ls, regrow[0][0]) >= regrow_round


def test_p1_sent_wave_head_ticks_in_its_arrival_tick_on_the_receiver():
    """A4 on an authoritative receiver: a wave entering the local field's empty sent queue is first seen with
    ``timer = -Interval + dt`` (it ticked in its arrival tick); behind a head at ``-Interval`` (ES §8.3)."""
    from bloonsim.constants import DT
    from bloonsim.f32 import f32

    seen: set[Any] = set()
    prev_n = 0
    checked = 0
    for fr in frames_of(local_slot()):
        waves = [w for w in fr.waves if w["queue"] == 0]
        for w in waves:
            k = w.get("id") or w.get("ptr")
            if k in seen:
                continue
            seen.add(k)
            want = f32(f32(-float(w["interval"])) + f32(DT)) if prev_n == 0 else f32(-float(w["interval"]))
            assert float(w["timer"]) == want, (fr.tick, w)
            checked += 1
        prev_n = len(waves)
    assert checked > 0


def test_p1_bank_balance_recorded():
    """A10 money needs the bank balance (recorder v5) or the route (b) derivation (module docstring)."""
    tr = context().trace
    weapons = [w for fr in frames_of(local_slot()) for t in fr.towers for w in (t.get("weapons") or ())]
    if not any("balance" in w for w in weapons):
        pytest.skip("trace recorded before recorder v5: no bank balance; route (b) not derived (module docstring)")
    assert tr.version >= 5
