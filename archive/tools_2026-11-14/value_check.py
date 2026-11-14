"""The offline check of M1 (``docs/league/DECISION_DESIGN_2026-11-13.md`` §6 M1 "Offline check"): stored files only,
no game.

    python tools/value_check.py [--ladder DIR] [--round 1] [--logs DIR ...] [--show N]

(a) **review**: the lines of ``RuleCoreV2.decide`` that test a round (``rnd <=``) or name the opening, each with
    whether it sits under the pre-M1 switch (``pre_m1``) or in R2 (unchanged by M1).
(b) **snapshots**: for every whole-position verdict (``whole``) of ``<ladder>/own/r<k>/verdict_r<k>.json`` (else
    ``pro/``; B: the bot, P: the
    pro in the seat, both at T(k+2)): ``value.forward_wealth`` of each side on the verdict's own clock (the payouts of
    its near horizon recovered from its ``fw_near``) against the table's ``fw_near`` (must agree to the dollar), and the
    order of B against P by ``value.margin`` (``FW + LV``, ``LV`` concave) against the table's ``W_near`` (``FW +
    life price x lives``, linear): the same sign wherever the lives are near 150 (``ln``'s local slope there is the
    table's price); every other case printed with its lives.
(c) **decision logs**: every ``tables/1`` decision of the logs that carries opening rows (B1's ``kind`` "opening"
    rows in its ``tables.answer``, or their values in ``p1.r0_open``): the old choice and the row the new value
    (``value.side_wealth`` of the row's end state: our side only, the rows carry no his side) takes; a log without them
    is counted, not read.
"""

from __future__ import annotations

import argparse
import inspect
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def review() -> list[str]:
    from bloonsim.decision_core.rules import RuleCoreV2

    src, start = inspect.getsourcelines(RuleCoreV2.decide)
    out = []
    l0_r2 = next((i for i, s in enumerate(src) if "# ---- R2:" in s), None)
    l0_l = next((i for i, s in enumerate(src) if "# ---- L (M1)" in s), None)
    for i, s in enumerate(src):
        if "rnd <=" in s or "opening" in s:
            where = ("R2 (above L)" if l0_r2 is not None and l0_l is not None and l0_r2 <= i < l0_l else
                     "pre_m1" if "pre_m1" in s or _guarded(src, i) else "UNGUARDED")
            out.append(f"  decide l.{start + i}: [{where}] {s.strip()[:110]}")
    return out


def _guarded(src: list[str], i: int) -> bool:
    """The line sits inside a block whose header (an ``if`` at a smaller indent) names ``pre_m1``."""
    ind = len(src[i]) - len(src[i].lstrip())
    for j in range(i - 1, -1, -1):
        s = src[j]
        if not s.strip():
            continue
        k = len(s) - len(s.lstrip())
        if k < ind:
            if s.lstrip().startswith(("if ", "elif ")) and "pre_m1" in s:
                return True
            ind = k
            if k <= 8:
                return False
    return False


def snapshots(ladder: Path, k: int, show: int) -> dict:
    import json

    from bloonsim.data.gamedata import load_game_data
    from bloonsim.decision_core import value as V

    vp = ladder / "own" / f"r{k}" / f"verdict_r{k}.json"
    if not vp.is_file():
        vp = ladder / "pro" / f"r{k}" / f"verdict_r{k}.json"
    d = json.loads(vp.read_text(encoding="utf-8"))
    gd = load_game_data()
    per = V.payout_ticks(gd)
    p = V.ValueParams()
    tail = float(V.by_round(p.fw_tail_rounds_by_round, k, 0.0) or 0.0)
    n = agree = fw_bad = 0
    off: list[str] = []
    for v0 in d.get("verdicts") or ():
        v = dict(v0.get("whole") or v0, fid=v0.get("fid"))
        B, P = v.get("B"), v.get("P")
        if not B or not P or B.get("fw_near") is None or P.get("fw_near") is None:
            continue
        n += 1
        fws = {}
        for side, x in (("B", B), ("P", P)):
            liq = float(x.get("liquid_clock", x.get("liquid")))
            inc, fr = float(x.get("income") or 0.0), float(x.get("farm_rate") or 0.0)
            pays = (float(x["fw_near"]) - liq - fr * tail * V.COLLECT_RATE) / inc if inc > 0 else 0.0
            rt = pays * per / tail if tail > 0 else 0.0
            fw = V.forward_wealth({"liquid": liq, "income": inc, "farm_rate": fr}, gd, rt, k, p)
            fws[side] = fw
            if abs(fw - float(x["fw_near"])) > 1.0:
                fw_bad += 1
                off.append(f"  {v.get('fid')} {side}: value FW {fw:,.1f} vs table fw_near {float(x['fw_near']):,.1f}")
        lb, lp = int(B["lives"]), int(P["lives"])
        m = (fws["B"] + V.lives_value(lb, k, p)) - (fws["P"] + V.lives_value(lp, k, p))
        tw = float(B["W_near"]) - float(P["W_near"])
        same = (m > 0) == (tw > 0) or abs(tw) < 1e-6 and abs(m) < 1e-6
        agree += int(same)
        if not same and len(off) < show:
            off.append(f"  {v.get('fid')}: lives B {lb} P {lp}, FW B {fws['B']:,.0f} P {fws['P']:,.0f}: table W gap "
                       f"{tw:+,.1f}, value margin {m:+,.1f}")
    return {"verdicts": n, "order_agrees": agree, "fw_mismatch": fw_bad, "lines": off}


def logs(dirs: list[Path], show: int, pattern: str = "*.jsonl.gz") -> dict:
    from bloonsim.decision_core import value as V
    from bloonsim.decision_core.record import read
    from bloonsim.data.gamedata import load_game_data

    gd = load_game_data()
    p = V.ValueParams()
    files = n_with = n_dec = flips = 0
    out: list[str] = []
    for d in dirs:
        for f in sorted(d.glob(pattern)):
            files += 1
            try:
                rows = read(f)
            except Exception as e:  # noqa: BLE001 - an unreadable log (counted)
                out.append(f"  {f.name}: unreadable ({type(e).__name__})")
                continue
            had = False
            for r in rows:
                dec = r.get("decision") or {}
                ro = (dec.get("p1") or {}).get("r0_open") or {}
                op = [x for x in ((r.get("tables") or {}).get("answer") or ()) if x.get("kind") == "opening"
                      and not x.get("refused") and x.get("cash") is not None]
                if not op and not ro.get("values"):
                    continue
                had = True
                n_dec += 1
                if not op:
                    continue
                rnd = int(r.get("round") or 1)
                rt = 1269.0  # B1's opening_round_ticks (the rows carry no round clock of their own)
                vals = {x["key"]: V.side_wealth(x, gd, rt, rnd, p) for x in op}
                new = max(vals, key=lambda k: (vals[k], k))
                old = ro.get("chosen")
                # a tie with the old choice (within $1) is no flip
                flip = old is not None and new != old and vals[new] > vals.get(old, -math.inf) + 1.0
                flips += int(flip)
                if (flip or old is None) and len(out) < show:
                    out.append(f"  {f.name} t{r.get('tick')} r{rnd}: old {old} -> new {new} "
                               f"({', '.join(f'{k} {v:,.0f}' for k, v in sorted(vals.items(), key=lambda x: -x[1]))})")
                elif len(out) < show and int(r.get("round") or 0) <= 2 and not flip:
                    out.append(f"  {f.name} t{r.get('tick')} r{rnd}: old {old} = new (by value; rows: "
                               f"{', '.join(f'{k} {v:,.0f}' for k, v in sorted(vals.items(), key=lambda x: -x[1]))})")
            n_with += int(had)
    return {"logs": files, "logs_with_opening_rows": n_with, "decisions_with_rows": n_dec, "flips": flips,
            "lines": out}


def main(argv: list[str] | None = None) -> int:
    from bloonsim.league.paths import main_checkout

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--ladder", default=str(main_checkout() / "game_data" / "league" / "ladder" /
                                            "enact-fix-f76536a-44136fa3"))
    ap.add_argument("--round", type=int, default=1)
    ap.add_argument("--logs", nargs="*", default=None, help="directories of decision logs (default: <ladder>/own/r<k>)")
    ap.add_argument("--glob", default="*.jsonl.gz", help="the log files of each --logs directory")
    ap.add_argument("--show", type=int, default=12)
    a = ap.parse_args(argv)
    ladder = Path(a.ladder)
    print("(a) review of RuleCoreV2.decide (round tests / opening references):")
    for ln in review() or ["  none"]:
        print(ln)
    print(f"(b) snapshots {ladder.name} round {a.round}:")
    s = snapshots(ladder, a.round, a.show)
    print(f"  verdicts {s['verdicts']}: B-vs-P order agrees {s['order_agrees']}, FW mismatches {s['fw_mismatch']}")
    for ln in s["lines"]:
        print(ln)
    dirs = [Path(x) for x in a.logs] if a.logs else [ladder / "own" / f"r{a.round}"]
    print(f"(c) decision logs {', '.join(d.name for d in dirs)}:")
    lg = logs(dirs, a.show, a.glob)
    print(f"  logs {lg['logs']}, with opening rows or values {lg['logs_with_opening_rows']}, decisions "
          f"{lg['decisions_with_rows']}, choices that flip {lg['flips']}")
    for ln in lg["lines"]:
        print(ln)
    return 0


if __name__ == "__main__":
    sys.exit(main())
