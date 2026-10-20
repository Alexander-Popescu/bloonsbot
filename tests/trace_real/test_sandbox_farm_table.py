"""PENDING (session S, step 1): cash per round of a 2/0 Banana Farm and a 0/3 Monkey Bank with one withdrawal, in
Sandbox on park (ROADMAP A10 Sandbox part, A12 farm half; docs/ground_truth/PHASE_A_PLAN_2026-10-19.md §0 "Session S"
step 1, §3 A12).

Skips with the session name until ``tests/trace_real/_traces.py`` ``TRACES["sandbox_park_S"]`` names the recording.
The user's script: a 2/0 farm and a 0/3 bank, HUD round starts for rounds 1-6, bananas collected by hovering, the
bank clicked once around round 4, nothing else near them.

Measurement (local slot, ``match.local_slot``): per frame the cash change minus the Sandbox top-up
(``CSandboxHud::Process``: +300000 whenever cash < 300000) and minus the income payout (``income_timer`` wrapped:
``income x income_mult``). What is left and positive is a farm collection when a pickup (``CCollectableTask``) of the
2/0 farm vanished in that frame, else the bank withdrawal. Sends in Sandbox are free HUD spawns with no eco
(``CSandboxHud::SendBloons``), so the eco side of A12 is the send table verified by ``test_send_eco_ledger.py``.

When the trace exists, :func:`test_s1_writes_the_a12_farm_table_into_es` writes the measured table into the marked
block of ``docs/simulator/engine_semantics.md`` §6.4 (idempotent: it rewrites the block only when it changed). The
farm-vs-eco comparison (A12 "farm-first vs eco-first") is arithmetic on that table and the send table.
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
ROUNDS = range(1, 7)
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
    payouts: float = 0.0


@lru_cache(maxsize=None)
def measure() -> tuple[Any, int, int, dict[int, Row]]:
    """(trace context, farm id, bank id, {round: Row})."""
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
    for fr in frames:
        rd = int(fr.round["round"]) if fr.round else 0
        if rd != last:
            starts.append((fr.tick, rd))
        last = rd
    end = frames[-1]
    farms = {(int(t["ul0"]), int(t["ul1"])): int(t["id"]) for t in end.towers
             if not t["removed"] and nm.tower(t["type"]) == "BananaFarm"}
    assert (2, 0) in farms and (0, 3) in farms, f"S step 1 needs a 2/0 farm and a 0/3 bank, found {farms}"
    farm, bank = farms[(2, 0)], farms[(0, 3)]
    classes = tr.classes

    def farm_pickups(fr: Any) -> set[Any]:
        return {k["ptr"] for k in fr.tasks if not k["dead"] and int(k["owner_tower_id"]) == farm
                and classes.get(k["vtable"], "").endswith("CCollectableTask")}

    rows = {r: Row(r) for r in ROUNDS}
    prev = None
    for fr in frames:
        if prev is not None:
            rnd = starts[bisect.bisect_right([t for t, _ in starts], fr.tick) - 1][1]
            p0, p1 = prev.player, fr.player
            d = float(p1["cash"]) - float(p0["cash"])
            if float(p0["cash"]) < SANDBOX_TOPUP:
                d -= SANDBOX_TOPUP
            if float(p1["income_timer"]) < float(p0["income_timer"]):
                pay = float(p0["income"]) * float(p0["income_mult"])
                d -= pay
                if rnd in rows:
                    rows[rnd].payouts += pay
            if d > 0.0 and rnd in rows:
                gone = len(farm_pickups(prev) - farm_pickups(fr))
                if gone:
                    rows[rnd].farm_cash += d
                    rows[rnd].collections.append((fr.tick, gone, d))
                else:
                    rows[rnd].withdrawals.append((fr.tick, d))
        prev = fr
    return ctx, farm, bank, rows


def test_s1_protocol_six_rounds_one_withdrawal():
    _ctx, _farm, _bank, rows = measure()
    assert all(rows[r].collections for r in ROUNDS), "a round without a farm collection"
    w = [x for r in ROUNDS for x in rows[r].withdrawals]
    assert len(w) == 1, f"expected exactly one bank withdrawal, got {w}"


def test_s1_banana_values_within_the_data_range():
    """Each collection pays k pickups of ``trunc(f32((MoneyRange + round x MoneyRangeIncreasePerRound) x
    CollectableIncomeMul))`` (``engine.collectables``), bounded by the 2/0 farm's data."""
    from bloonsim.f32 import f32

    ctx, _farm, _bank, rows = measure()
    gd = ctx.gd
    rt = gd.resolved("BananaFarm", (0, 0))
    specs = [t for w in rt.weapons if w is not None for t in w.tasks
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


def test_s1_sandbox_diff_clean_through_round_6():
    """Farm shots, spread, pickups and the bank weapons' round-start cycle match the sim through round 6 (Sandbox
    ignores cash / income; the money is the table)."""
    from bloonsim.trace import diff

    ctx, *_ = measure()
    end = None
    for fr in ctx.trace.frames():
        if fr.round is not None and int(fr.round["round"]) > max(ROUNDS):
            end = fr.tick - 1
            break
    args = [str(path(KEY))] + (["--max-ticks", str(end - ctx.offset)] if end is not None else [])
    assert diff.main(args) == 0


def test_s1_withdrawal_equals_the_recorded_balance():
    """Route (b) check: the withdrawal's cash jump is the bank's balance of the frame before (needs recorder v5)."""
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
    assert amount == float(before)


def table_markdown(rows: dict[int, Row]) -> str:
    lines = ["| Round | Farm 2/0 collections | Farm cash | Bank withdrawal | Income payouts |", "|---|---|---|---|---|"]
    for r in ROUNDS:
        row = rows[r]
        w = ", ".join(f"{a:g} (frame {t})" for t, a in row.withdrawals) or "-"
        lines.append(f"| {r} | {sum(k for _, k, _ in row.collections)} | {row.farm_cash:g} | {w} | {row.payouts:g} |")
    return "\n".join(lines)


def test_s1_writes_the_a12_farm_table_into_es():
    *_, rows = measure()
    text = ES.read_text(encoding="utf-8")
    assert BEGIN in text and END in text
    head, rest = text.split(BEGIN, 1)
    _old, tail = rest.split(END, 1)
    block = (f"\n{table_markdown(rows)}\n\n(Measured from trace `{path(KEY).name}` by "
             f"`tests/trace_real/test_sandbox_farm_table.py`.)\n")
    new = head + BEGIN + block + END + tail
    if new != text:
        ES.write_text(new, encoding="utf-8")
    assert BEGIN + block + END in ES.read_text(encoding="utf-8")
