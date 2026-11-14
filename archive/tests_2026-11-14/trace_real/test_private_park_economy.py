"""Session P, the economy of an authoritative online client (ROADMAP A2, A3 cost, A4 on an authoritative receiver,
A5 guest side, A8, A10 money and cap; docs/ground_truth/PHASE_A_PLAN_2026-10-19.md §0 "Session P", §3).  [sim-p-audit]

Trace: ``tests/trace_real/_traces.py`` ``private_wattle_P1`` (recorded 2026-10-21, recorder v5, live online private
match; the ``private_park_P1`` key names the same file). What was played differs from the plan's script: map
**wattle_resorts**, Assault with **ClassicRules + Private** (no Boosts Only in the private lobby; each loadout keeps
its own three powers and gets a lottery tower), the recording client is the **guest** (``match.local_slot`` 1, host
slot 0), both slots to round 17, the local player's lives reach 0 at frame 17973 (game over), 18 168 frames. The
second match (host-slot swap, ``private_park_P2``) was not played.

Every number below is read from the trace (``p_inspect`` scan, 2026-10-21): round starts on both slots at 360, 1496,
2764, 3758, 5125, 6229, 7282, 8822, 10183, 11069, 11983, 12779, 13473, 14329, 16081, 16995, 17921; the local
income timer wraps every 360 frames (49 payouts, 360 to 17640); local sends 8 Reds 1551-1716, 7 Blues 6537-6626,
Red / Blue / Green / Yellow / Blue (spaced) / Pink / Black / White 14433-14623, 4 Rainbows 17391-17416 (27 sends, 9
distinct sets, no camo or regrow bought by the local player); the opponent's sends on the local field include a camo
regrow Red at 13079 and a camo regrow Blue at 13195 (round 12); the local 1/3 bank (tower 607, 0/3 at 11924) records
its balance every frame: +15 per banana, truncated interest at the round starts (75 -> 82 at 11983, 817 -> 898 at
12779), the MaxMoney cap 5000 reached at 16995 (4605 -> 5000) and held to the end, never clicked.

The local slot is authoritative: its cash, income, income timer and lives are compared on every frame by the diff
(``bloonsim.trace.diff`` client mode, ``MatchConfig.local_slot``); the other slot is a mirror (cash / income are the
owner's 2 s copies, ignored with the slot-qualified ignore). The whole-trace diff is
``test_private_wattle_session_p.py``; the tests here pin the economy facts and the bounded diffs.
"""

from __future__ import annotations

import bisect
from functools import lru_cache
from typing import Any

import pytest

from tests.trace_real._traces import needs, path

KEY = "private_wattle_P1"
pytestmark = needs(KEY)
LAST_ROUND = 15
#: frames between a local purchase and its cash drop (the local send is applied in its purchase tick)
SEND_WINDOW = 1
INCOME_PERIOD = 360  # frames per payout (GiveCashTimer 6 s, float32 dt)
BANK_ID = 607
BANK_CAP = 5000.0


@lru_cache(maxsize=None)
def context() -> Any:
    from bloonsim.trace import dataset as DS

    ctx = DS.open_context(path(KEY))
    assert not ctx.spectator and not ctx.sandbox
    assert ctx.local_slot == 1 and ctx.config.local_slot == 1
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
    """(frame, SendBloons) bought by the local player (derived from the opponent mirror's queue, no lag)."""
    from bloonsim.match import actions as A
    from bloonsim.trace import dataset as DS

    ctx = context()
    acts, _ = DS.derive(ctx)
    ls = local_slot()
    return tuple((ta.tick + ctx.offset, ta.action) for ta in acts
                 if ta.player == ls and isinstance(ta.action, A.SendBloons))


def test_p_is_a_guest_client_on_wattle_resorts():
    """A5 (guest half): the recording client is slot 1, the host slot 0; the setup record says wattle_resorts,
    Assault, ClassicRules + Private; the two slots start every round in the same frame."""
    ctx = context()
    assert local_slot() == 1 and int(ctx.config.unknowns.host_slot) == 0
    assert ctx.map_name == "wattle_resorts" and ctx.mode == "Assault"
    assert any("ClassicRules" in r for r in ctx.rules) and any("Private" in r for r in ctx.rules)
    assert round_starts(0) == round_starts(1)
    assert [r for _, r in round_starts(1)] == list(range(0, 18))
    assert [t for t, _ in round_starts(1)][1:] == [360, 1496, 2764, 3758, 5125, 6229, 7282, 8822, 10183, 11069,
                                                     11983, 12779, 13473, 14329, 16081, 16995, 17921]


def test_guest_round_timers_are_the_host_messages():
    """A5: the guest's timer list holds its own ``(1, 6.0)`` from frame 1 (StartGame), no fail-safe in the round-1
    start frame (360 lists no timer), and from then on only the host's messages: the fail-safe copy a few frames after
    each round start (1-15 frames of latency) and the 4.5 / 4.0 / 2.0 s timers reduced by the frames they took."""
    from bloonsim.constants import DT

    F = {fr.tick: fr for fr in frames_of(0)}  # the timer list is a screen-level record, written on slot 0's frames
    assert [(t["round"], t["threshold"]) for t in F[1].timers] == [(1, 6.0)]
    assert F[360].timers == []
    # the host's fail-safe for round 2 arrived in 361 with its threshold reduced by one dt (22.675 - dt)
    (t2,) = F[361].timers
    assert t2["round"] == 2 and abs(t2["threshold"] - (F[360].round["window"] + 10 + 1 - DT)) < 1e-4
    # the 4.0 s timer (the guest's own completion, scheduled by the host) arrived 2 frames late: 4.0 - 2 dt
    late = [t for t in F[1258].timers if t["round"] == 2 and t["threshold"] < 5.0]
    assert len(late) == 1 and abs(late[0]["threshold"] - (4.0 - 2 * DT)) < 1e-4
    # the +2.0 branch (round 14): 2.0 - 8 dt at 14217
    both = [t for t in F[14217].timers if t["round"] == 14 and t["threshold"] < 2.0]
    assert len(both) == 1 and abs(both[0]["threshold"] - (2.0 - 8 * DT)) < 1e-4


def test_income_payouts_every_360_frames_over_17_rounds():
    """A2: the authoritative income timer wraps every 360 frames from 360 to 17640 (49 payouts over 17 rounds), the
    carried remainder growing by the float32 drift; cash rises by the income at every wrap."""
    from bloonsim.constants import DT

    ls = local_slot()
    wraps = []
    prev = None
    for fr in frames_of(ls):
        p = fr.player
        if p is None:
            continue
        it = float(p["income_timer"])
        if prev is not None and it < prev[0]:
            wraps.append((fr.tick, it, float(p["cash"]) - prev[1], prev[2]))
        prev = (it, float(p["cash"]), float(p["income"]))
    assert [w[0] for w in wraps] == list(range(INCOME_PERIOD, 17641, INCOME_PERIOD))
    assert all(0.0 <= w[1] < DT for w in wraps)
    assert all(w[1] <= wraps[i + 1][1] for i, w in enumerate(wraps[:-1]))  # the remainder only grows
    # the cash jump of the wrap frame is the income unless a purchase / collection landed in the same frame
    assert sum(1 for w in wraps if abs(w[2] - w[3]) < 1e-6) >= 40


@pytest.mark.slow
def test_local_economy_diffs_clean_through_round_15():
    """A2, A3, A4, A10 on the authoritative slot: the diff with the local economy compared is clean to the end of
    round 15 (the mirror slot's cash / income ignored as the diff does by itself)."""
    from bloonsim.trace import dataset as DS

    ctx = context()
    end = end_of_round(local_slot(), LAST_ROUND)
    assert round_at(local_slot(), end) >= LAST_ROUND
    acts, _ = DS.derive(ctx)
    # tol 1e-12: the economy (cash, income, income timer, lives, bank balance) is compared exactly in effect, while a
    # position gets the diff's float32 floor (``trace.view.POS_ABS_TOL``, applied only when tol > 0): with tol 0.0 the
    # Heli's projectiles at 13622 are one float32 ulp off in y (236.37755 vs 236.37756; the sim integrates projectiles
    # side-local, the game in screen coordinates, [verify1]), which is the documented comparison contract
    rep = DS.replay(ctx, acts, max_ticks=end - ctx.offset, tol=1e-12)
    assert not rep.diverged, rep.format(20)


def test_cash_per_send():
    """A3 cost: every local send lowers the authoritative cash by ``quote().cost`` in its purchase frame; 27 sends
    of 9 distinct sets (the plan asked for ten, and for camo / regrow sends: the local player bought none, see
    :func:`test_camo_and_regrow_unlock_round`)."""
    from bloonsim.match.match import new_state
    from bloonsim.match.sends import quote

    ctx = context()
    ls = local_slot()
    ms = new_state(ctx.config, ctx.gd)
    cash = {fr.tick: float(fr.player["cash"]) for fr in frames_of(ls) if fr.player is not None}
    sends = local_sends()
    assert len(sends) == 27 and len({a.bloonset for _, a in sends}) == 9
    assert not any(a.camo or a.regrow for _, a in sends)
    bad = []
    for t, a in sends:
        cost = quote(ms, ctx.gd, ls, a.bloonset, a.camo, a.regrow).cost
        drops = [cash[f - 1] - cash[f] for f in range(t - SEND_WINDOW, t + SEND_WINDOW + 1)
                 if f in cash and f - 1 in cash]
        if not any(abs(d - cost) <= 1e-6 for d in drops):
            bad.append((t, a.bloonset, cost, drops))
    assert bad == []


def test_camo_and_regrow_unlock_round():
    """A8: the opponent's camo + regrow Red (13079) and Blue (13195) arrive on the local field in round 12, the
    sim's camo unlock round (``modifier_unlock_rounds``: camo 12, regrow 8; offset 2 not applied to the toggles).
    That the opponent could not buy them in round 11 is not recorded (no menu state): the local player never
    toggled camo or regrow, so the exact lower bound still needs a recording with a local camo send in the first
    round the button lights up."""
    from bloonsim.match import actions as A
    from bloonsim.match.match import new_state
    from bloonsim.match.sends import modifier_unlock_rounds, quote
    from bloonsim.trace import dataset as DS

    ctx = context()
    ls = local_slot()
    ms = new_state(ctx.config, ctx.gd)
    camo_round, regrow_round = modifier_unlock_rounds(ms, ctx.gd)
    assert (camo_round, regrow_round) == (12, 8)
    acts, _ = DS.derive(ctx)
    # the opponent's purchase is stamped one tick (the send latency) before the wave shows in the local queue
    opp = [(ta.tick + ctx.offset + 1, ta.action) for ta in acts
           if ta.player == 1 - ls and isinstance(ta.action, A.SendBloons) and (ta.action.camo or ta.action.regrow)]
    assert [(t, a.camo, a.regrow) for t, a in opp] == [(13079, True, True), (13195, True, True)]
    assert opp[0][1].bloonset.startswith("Red") and opp[1][1].bloonset.startswith("Blue")
    assert all(round_at(ls, t) == camo_round for t, _ in opp)
    for _, a in opp:
        assert quote(ms, ctx.gd, ls, a.bloonset, True, True, round=camo_round).modifiers_allowed
        assert not quote(ms, ctx.gd, ls, a.bloonset, True, True, round=camo_round - 1).modifiers_allowed
    pytest.skip("A8 exact lower bound: the local player bought no camo / regrow send (the opponent's camo regrow "
                "sends in round 12 match the sim's unlock round 12; round 11 is unobserved)")


def test_sent_wave_head_ticks_in_its_arrival_tick_on_the_receiver():
    """A4 on an authoritative receiver: a wave entering the local field's empty sent queue is first seen with
    ``timer = -Interval + dt`` (it ticked in its arrival tick); behind a head at ``-Interval`` (ES §8.3)."""
    from bloonsim.constants import DT
    from bloonsim.f32 import f32

    seen: set[Any] = set()
    prev_n = 0
    heads = []
    for fr in frames_of(local_slot()):
        waves = [w for w in fr.waves if w["queue"] == 0]
        for w in waves:
            k = w.get("id") or w.get("ptr")
            if k in seen:
                continue
            seen.add(k)
            want = f32(f32(-float(w["interval"])) + f32(DT)) if prev_n == 0 else f32(-float(w["interval"]))
            assert float(w["timer"]) == want, (fr.tick, w)
            if prev_n == 0:
                heads.append(fr.tick)
        prev_n = len(waves)
    assert heads == [1869, 6387, 13079, 13195]


def _balances() -> list[tuple[int, float]]:
    out = []
    for fr in frames_of(local_slot()):
        for t in fr.towers:
            if t["id"] != BANK_ID or t["removed"]:
                continue
            for w in t.get("weapons") or ():
                b = w.get("balance")
                if b is not None and b == b:
                    out.append((fr.tick, float(b)))
    return out


def test_bank_balance_deposits_interest_and_cap():
    """A10 money on an authoritative client (recorder v5 ``balance``): the 0/3 bank from 11924 deposits 15 per
    banana, takes the truncated 10 % interest at every round start (75 -> 82 at 11983, 817 -> 898 at 12779), reaches
    MaxMoney 5000 at the round-16 start (16995: 4605 -> 5000, capped) and holds 5000 to the end (deposits refused).
    The diff compares the balance every frame (``test_private_wattle_session_p.py``). Never clicked: the withdrawal
    on an authoritative client is still only verified in Sandbox (session S)."""
    bal = _balances()
    assert bal[0] == (11924, 0.0) and bal[-1][1] == BANK_CAP
    by = dict(bal)
    starts = [t for t, r in round_starts(local_slot()) if t > 11924]
    assert starts[:2] == [11983, 12779]
    for t in starts:
        before, after = by[t - 1], by[t]
        want = min(float(int(before * 1.1 + 1e-9)), BANK_CAP)
        assert after == want, (t, before, after)
    assert (by[11982], by[11983]) == (75.0, 82.0) and (by[12778], by[12779]) == (817.0, 898.0)
    assert (by[16994], by[16995]) == (4605.0, 5000.0)
    deposits = [(t, b - by[t - 1]) for t, b in bal[1:] if b != by[t - 1] and t not in starts]
    assert deposits and all(d == 15.0 for _, d in deposits), deposits[:5]
    assert all(b == BANK_CAP for t, b in bal if t >= 16995)
    assert max(b for _, b in bal) == BANK_CAP


def test_bank_withdrawal_not_recorded():
    """A10 withdrawal on an authoritative client: the bank was never clicked (its balance never drops)."""
    bal = _balances()
    assert not [t for (t, b), (_, prev) in zip(bal[1:], bal) if b < prev]
    pytest.skip("the bank was never clicked in session P: the withdrawal on an authoritative non-Sandbox client is "
                "unobserved (Sandbox: session S, test_sandbox_farm_table)")
