"""Session S, step 1: cash per round of a 2/0 Banana Farm and a 0/3 Monkey Bank with one withdrawal, in Sandbox on
park (ROADMAP A10 Sandbox part, A12 farm half; docs/ground_truth/PHASE_A_PLAN_2026-10-19.md §0 "Session S" step 1,
§3 A12). Trace: ``tests/trace_real/_traces.py`` ``sandbox_park_S`` (recorded 2026-10-21, recorder v5).

What the recording holds (the plan asked for six rounds; the user started rounds by hand and sold both farms
before a fifth): farm 605 placed at 379, 1/0 at 435, 2/0 at 443 and sold at 6676; bank 606 placed at 784, 0/3 at
1002, clicked once at 6328 (balance 2162 -> 0, cash +2162) and sold at 6795; rounds 1 (1794-3822), 2 (3860-5736)
and 4 (5748-7982, the HUD's round picker skipped 3) with the farms standing through rounds 1, 2 and the first
third of round 4. So the table has rounds 1, 2 and 4 (``ROUNDS``: the rounds that started while the 2/0 farm
stood). More rounds would add rows with the same per-round structure: the farm's 7 shots per round (MaxShots 2/0)
spread over the round, the bank's deposits at the farm cadence and its 10 % interest at the next round start, the
collections being the user's hover timing. The bank's balance is compared tick by tick by the diff (v5 ``balance``),
so the money mechanics are verified by ``test_s1_sandbox_diff_clean_through_the_farm_window`` on top of the table.

Measurement (local slot, ``match.local_slot``): per frame the cash change minus the Sandbox top-up
(``CSandboxHud::Process``: +300000 whenever cash < 300000, seen as a jump above 100000) and minus the income payout
(``income_timer`` wrapped: ``income x income_mult``, which in Sandbox includes the bank's IncomeChange added at every
round start: 250, then 280, 310, 340). What is left and positive is a farm collection when a pickup
(``CCollectableTask``) of the 2/0 farm vanished in that frame, a sale when a tower vanished, else the bank
withdrawal. Sends in Sandbox are free HUD spawns with no eco (``CSandboxHud::SendBloons``), so the eco side of A12
is the send table verified by ``test_send_eco_ledger.py``.

:func:`test_s1_writes_the_a12_farm_table_into_es` writes the measured table into the marked block of
``docs/simulator/engine_semantics.md`` §6.4 (idempotent: it rewrites the block only when it changed).
"""

from __future__ import annotations

import bisect
import math
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import pytest

from tests.trace_real._traces import needs, path

KEY = "sandbox_park_S"
pytestmark = needs(KEY)
#: the rounds the 2/0 farm stood through (round 3 was skipped by the HUD's round picker; the farms were sold in 4)
ROUNDS = (1, 2, 4)
SANDBOX_TOPUP = 300000.0
ES = Path(__file__).resolve().parents[2] / "docs" / "simulator" / "engine_semantics.md"
BEGIN = "<!-- A12 farm table: begin (written by tests/trace_real/test_sandbox_farm_table.py) -->"
END = "<!-- A12 farm table: end -->"


@dataclass
class Row:
    rnd: int
    farm_cash: float = 0.0
    collections: list[tuple[int, int, float]] = field(default_factory=list)  # (frame, pickups, cash)
    withdrawals: list[tuple[int, float]] = field(default_factory=list)
    sales: list[tuple[int, float]] = field(default_factory=list)
    payouts: float = 0.0
    bank_in: float = 0.0  # deposits + interest seen on the recorded balance (v5)


@lru_cache(maxsize=None)
def measure() -> tuple[Any, int, int, dict[int, Row]]:
    """(trace context, farm id, bank id, {round: Row}); the farm and the bank are the towers that reached 2/0 and
    0/3 in any frame (both were sold before the trace ends)."""
    from bloonsim.trace import dataset as DS
    from bloonsim.trace.view import Names

    ctx = DS.open_context(path(KEY))
    assert ctx.sandbox and ctx.map_name == "park"
    tr = ctx.trace
    ls = int((tr.match or {}).get("local_slot"))
    nm = Names.of_trace(tr)
    frames = [fr for fr in tr.frames(ls) if fr.slot == ls and fr.player is not None]
    starts: list[tuple[int, int]] = []
    last = None
    tiers: dict[int, set[tuple[int, int]]] = {}
    for fr in frames:
        rd = int(fr.round["round"]) if (fr.round and fr.round["active"]) else (last if last else 0)
        if fr.round and fr.round["active"] and rd != last:
            starts.append((fr.tick, rd))
        last = rd
        for t in fr.towers:
            if not t["removed"] and nm.tower(t["type"]) == "BananaFarm":
                tiers.setdefault(int(t["id"]), set()).add((int(t["ul0"]), int(t["ul1"])))
    farms = {(2, 0): [i for i, s in tiers.items() if (2, 0) in s], (0, 3): [i for i, s in tiers.items() if (0, 3) in s]}
    assert farms[(2, 0)] and farms[(0, 3)], f"S step 1 needs a 2/0 farm and a 0/3 bank, found {tiers}"
    farm, bank = farms[(2, 0)][0], farms[(0, 3)][0]
    classes = tr.classes

    def farm_pickups(fr: Any) -> set[Any]:
        return {k["ptr"] for k in fr.tasks if not k["dead"] and int(k["owner_tower_id"]) == farm
                and classes.get(k["vtable"], "").endswith("CCollectableTask")}

    def balance(fr: Any) -> float | None:
        for t in fr.towers:
            if int(t["id"]) == bank and not t["removed"]:
                for w in t.get("weapons") or ():
                    b = w.get("balance")
                    if b is not None and not math.isnan(float(b)):
                        return float(b)
        return None

    rows = {r: Row(r) for r in ROUNDS}
    prev = None
    end_tick = max(fr.tick for fr in frames if any(int(t["id"]) == bank for t in fr.towers)) + 1
    for fr in frames:
        if fr.tick > end_tick:
            break  # the bank's sale frame is the last one measured
        if prev is not None:
            i = bisect.bisect_right([t for t, _ in starts], fr.tick) - 1
            rnd = starts[i][1] if i >= 0 else 0
            p0, p1 = prev.player, fr.player
            d = float(p1["cash"]) - float(p0["cash"])
            if d > SANDBOX_TOPUP / 3:  # the HUD top-up fired in this frame (a purchase took the cash below 300000)
                d -= SANDBOX_TOPUP
            if float(p1["income_timer"]) < float(p0["income_timer"]):
                pay = float(p0["income"]) * float(p0["income_mult"])
                d -= pay
                if rnd in rows:
                    rows[rnd].payouts += pay
            b0, b1 = balance(prev), balance(fr)
            if rnd in rows and b0 is not None and b1 is not None and b1 > b0:
                rows[rnd].bank_in += b1 - b0
            if d > 0.0 and rnd in rows:
                gone = len(farm_pickups(prev) - farm_pickups(fr))
                sold = {t["id"] for t in prev.towers if not t["removed"]} - {t["id"] for t in fr.towers if not t["removed"]}
                if gone:
                    rows[rnd].farm_cash += d
                    rows[rnd].collections.append((fr.tick, gone, d))
                elif sold:
                    rows[rnd].sales.append((fr.tick, d))
                else:
                    rows[rnd].withdrawals.append((fr.tick, d))
        prev = fr
    return ctx, farm, bank, rows


def test_s1_protocol_three_rounds_one_withdrawal_two_sales():
    _ctx, _farm, _bank, rows = measure()
    assert all(rows[r].collections for r in ROUNDS), "a round without a farm collection"
    w = [x for r in ROUNDS for x in rows[r].withdrawals]
    assert w == [(6328, 2162.0)], f"expected exactly one bank withdrawal (6328, 2162), got {w}"
    assert [x for r in ROUNDS for x in rows[r].sales] == [(6676, 2400.0), (6795, 6390.0)]  # farm, then the bank


def test_s1_banana_values_within_the_data_range():
    """Each collection pays k pickups of ``trunc(f32((MoneyRange + round x MoneyRangeIncreasePerRound) x
    CollectableIncomeMul))`` (``engine.collectables``), bounded by the 2/0 farm's data."""
    from bloonsim.f32 import f32

    ctx, _farm, _bank, rows = measure()
    gd = ctx.gd
    rt = gd.resolved("BananaFarm", (0, 0))  # purchase sequence (0, 0) = the 2/0 farm

    def walk(ts):  # noqa: ANN001, ANN202
        for t in ts:
            yield t
            yield from walk(getattr(t, "children", ()))

    specs = [t for w in rt.weapons if w is not None for t in walk(w.tasks)
             if t.type == "Collectable" and not t.params.get("Bank")]
    assert specs
    p = specs[0].params
    lo0, hi0 = (float(x) for x in p.get("MoneyRange", [0, 0]))
    inc = float(p.get("MoneyRangeIncreasePerRound", 0.0) or 0.0)
    mul = f32(float(gd.rules.collectable_income_mul))
    bad = []
    for r in ROUNDS:
        for frame, k, cash in rows[r].collections:
            lo = min(math.trunc(f32(f32(lo0 + q * inc) * mul)) for q in (r - 1, r))
            hi = max(math.trunc(f32(f32(hi0 + q * inc) * mul)) for q in (r - 1, r))
            if not k * lo <= cash <= k * hi:
                bad.append((frame, r, k, cash, lo, hi))
    assert bad == []


@pytest.mark.slow
def test_s1_sandbox_diff_clean_through_the_farm_window():
    """Farm shots, spread, pickups, the hover collections, the bank's deposits, interest, the withdrawal (derived
    from the v5 balance, ``inputs`` [s-bank]) and both sales match the sim tick by tick to the end of the farm
    window (the bank sold at 6795; the diff runs to 7000). Sandbox ignores cash / income; the balance is compared."""
    from bloonsim.trace import diff

    ctx, *_ = measure()
    assert diff.main([str(path(KEY)), "--max-ticks", str(7000 - ctx.offset)]) == 0


def test_s1_withdrawal_equals_the_recorded_balance():
    """Route (b) check: the withdrawal's cash jump is the bank's balance of the frame before (recorder v5)."""
    ctx, _farm, bank, rows = measure()
    (frame, amount), = [x for r in ROUNDS for x in rows[r].withdrawals]
    before = None
    for fr in ctx.trace.frames():
        if fr.tick == frame - 1:
            for t in fr.towers:
                if int(t["id"]) == bank:
                    vals = [w.get("balance") for w in (t.get("weapons") or ()) if w.get("balance") is not None
                            and not math.isnan(float(w["balance"]))]
                    before = vals[0] if vals else None
        if fr.tick >= frame:
            break
    if before is None:
        pytest.skip("no recorded bank balance (recorder before v5)")
    assert amount == float(before) == 2162.0


def table_markdown(rows: dict[int, Row]) -> str:
    lines = ["| Round | Farm 2/0 collections (pickups) | Farm cash | Bank deposits + interest | Bank withdrawal | "
             "Income payouts |", "|---|---|---|---|---|---|"]
    for r in ROUNDS:
        row = rows[r]
        w = ", ".join(f"{a:g} (frame {t})" for t, a in row.withdrawals) or "-"
        lines.append(f"| {r} | {sum(k for _, k, _ in row.collections)} | {row.farm_cash:g} | {row.bank_in:g} | {w} | "
                     f"{row.payouts:g} |")
    return "\n".join(lines)


def test_s1_writes_the_a12_farm_table_into_es():
    *_, rows = measure()
    text = ES.read_text(encoding="utf-8")
    assert BEGIN in text and END in text
    head, rest = text.split(BEGIN, 1)
    _old, tail = rest.split(END, 1)
    block = (f"\n{table_markdown(rows)}\n\n(Measured from trace `{path(KEY).name}` by "
             f"`tests/trace_real/test_sandbox_farm_table.py`: rounds 1, 2 and 4 are the rounds the 2/0 farm stood "
             f"through (round 3 was skipped by the HUD round picker, both farms were sold in round 4); a round's "
             f"farm cash is what the user's hover collected of that round's 7 bananas at 60 each; the bank's row "
             f"is its deposits plus the 10 % interest at the round start; the one withdrawal paid the full balance.)\n")
    new = head + BEGIN + block + END + tail
    if new != text:
        ES.write_text(new, encoding="utf-8")
    assert BEGIN + block + END in ES.read_text(encoding="utf-8")
