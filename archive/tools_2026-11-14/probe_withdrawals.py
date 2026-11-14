"""Read the bank-withdrawal inference (``bloonsim.trace.withdrawals``) sample by sample on one record.

Run from any checkout (``<repo>`` = the checkout root)::

    python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/probe_withdrawals.py ID --slot 1 [--lo T] [--hi T]
        [--jumps-only] [--dataset DIR]

The record is replayed once with the inference on (exactly as ``infer_record`` does). For every GT cash sample of
``--slot`` with an engine tick in [lo, hi] (``--jumps-only``: only the samples whose recorded cash jumped above the
sim's by more than ``JUMP_MIN``) one line: the engine tick, the recorded cash and income, the sim's cash entering the
tick and its income, the jump (record - sim), the slot's banks [ordinal:balance] before the inference acts, what the
inference matched there (ordinal, amount, rule), and the seat's recorded actions from the previous sample to the next
one (engine ticks; a sale with its tower type and tiers, ``sac`` = a Temple sacrifice). The banks' balances of the
sim's sales are listed from the replay's events (``sold``: tower ordinal, sell value, bank paid).
"""

from __future__ import annotations

import argparse
import functools
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

print = functools.partial(print, flush=True)  # noqa: A001


def _load_rec(ds: Path, mid: str) -> dict[str, Any]:
    import json

    with open(ds / "matches.jsonl", encoding="utf-8") as fh:
        for line in fh:
            if f'"match_id": "{mid}"' in line or f'"match_id":"{mid}"' in line:
                r = json.loads(line)
                if r["match_id"] == mid:
                    return r
    raise KeyError(mid)


def _acts(rec: dict[str, Any], p: int, lo: int, hi: int, off: int) -> list[str]:
    tiers: dict[int, list[int]] = {}
    types: dict[int, str] = {}
    out = []
    for b in rec["actions"]:
        if int(b["p"]) != p:
            continue
        k = b.get("tower")
        if b["type"] == "PlaceTower" and k is not None:
            types[int(k)] = str(b.get("tower_type"))
        if b["type"] == "UpgradeTower" and k is not None and b.get("tiers"):
            tiers[int(k)] = list(b["tiers"])
        t = int(b["tick"]) - off
        if lo < t <= hi:
            tag = f"{t}:{b['type']}" + (f"#{k}" if k is not None else "")
            if k is not None and b["type"] in ("SellTower", "UpgradeTower", "WithdrawBank"):
                tt = tiers.get(int(k), [0, 0])
                tag += f"({types.get(int(k), b.get('tower_type'))} {tt[0]}/{tt[1]}{' sac' if b.get('sacrificed') else ''})"
            out.append(tag)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("match_id")
    ap.add_argument("--slot", type=int, required=True)
    ap.add_argument("--lo", type=int, default=0)
    ap.add_argument("--hi", type=int, default=10 ** 9)
    ap.add_argument("--jumps-only", action="store_true")
    ap.add_argument("--dataset", default=None)
    a = ap.parse_args(argv)
    from bloonsim.match.events import EventKind
    from bloonsim.trace import dataset as DS
    from bloonsim.trace import propos as P
    from bloonsim.trace import withdrawals as W

    ds = Path(a.dataset).expanduser().resolve() if a.dataset else DS.default_dataset_dir()
    rec = _load_rec(ds, a.match_id)
    actions = DS.load_inputs(ds, a.match_id)[0]
    off = int(rec.get("tick_offset") or 0)
    s = int(a.slot)
    rows = {int(r[0]) - off: r for r in (rec.get("series") or {}).get(str(s), []) if r[1] is not None}
    ticks = sorted(rows)
    last = max((int(r[0]) - off for q in (0, 1) for r in (rec.get("series") or {}).get(str(q), [])), default=0)
    lines: list[str] = []
    holder: dict[str, Any] = {}

    class Hook(W._Hook):
        def __call__(self, t: int, ms: Any, rr: Any) -> list[Any]:
            holder["ms"] = ms
            holder["rr"] = rr
            pre = None
            if t in rows and a.lo <= t <= a.hi:
                pl = ms.players[s]
                placed = rr.placed[s]
                banks = [(placed.index(tid) if tid in placed else -1, b) for tid, b in W._banks(ms, s)]
                tr = self.track[s]
                pre = (float(pl.cash), float(pl.income), banks, len(tr.found),
                       (tr.payouts, tr.reversed, tr.sale, tr.collect))
            out = super().__call__(t, ms, rr)
            if pre is not None:
                cash, inc, banks, n0, c0 = pre
                tr = self.track[s]
                why = [n for n, x, y in zip(("payout", "reversed", "sale", "collect"), c0,
                                            (tr.payouts, tr.reversed, tr.sale, tr.collect)) if y > x]
                r = rows[t]
                jump = float(r[1]) - cash
                if a.jumps_only and jump <= W.JUMP_MIN:
                    return out
                i = ticks.index(t)
                prev = ticks[i - 1] if i else t - 120
                nxt = ticks[i + 1] if i + 1 < len(ticks) else t + 120
                got = [(w["tower_ordinal"], w["amount"], w["how"]) for w in self.track[s].found[n0:]]
                lines.append(f"{t:6d} rec {float(r[1]):9.0f} rinc {r[2]!s:>6} sim {cash:9.0f} sinc {inc:6.0f} "
                             f"jump {jump:8.0f} banks {[f'{k}:{b:.0f}' for k, b in banks if b > 0]} "
                             f"matched {got}{' left: ' + ','.join(why) if why else ''} | prev-interval {_acts(rec, s, prev - 120, prev, off)} "
                             f"this {_acts(rec, s, prev, t, off)} next {_acts(rec, s, t, nxt, off)}")
            return out

    gd = P.game_data(rec)
    plain = W.plain_jumps(rec, gd, actions, last) if W.REVERSAL_SAMPLES else None
    hook = Hook(rec, detect=True, plain=plain)
    P.replay_record(rec, actions, gd, (), until=min(last, a.hi + 1), withdrawals=False, inject=hook, send_lag=0, send_rtt=None)
    for ln in lines:
        print(ln)
    ms, rr = holder.get("ms"), holder.get("rr")
    if ms is not None:
        placed = rr.placed[s]
        from collections import Counter

        vals = Counter((round(float(e.data.get("value") or 0.0), 1), ) for e in ms.events.events
                       if e.kind == EventKind.COLLECTABLE_SPAWNED and e.player == s and a.lo <= e.tick <= a.hi)
        paid = Counter(round(float(e.data.get("amount") or 0.0), 1) for e in ms.events.events
                       if e.kind == EventKind.COLLECTED and a.lo <= e.tick <= a.hi and e.player == s)
        print(f"sim collectables of the slot (value: count): {dict(vals.most_common(12))}; collected amounts "
              f"{dict(paid.most_common(12))}")
        print("sim sales of the slot (tick, ordinal, type, value, bank):")
        for e in ms.events.events:
            if e.kind == EventKind.TOWER_SOLD and e.player == s and a.lo <= e.tick <= a.hi:
                tid = int(e.data["tower_id"])
                print(f"  {e.tick} #{placed.index(tid) if tid in placed else '?'} {e.data.get('type')} "
                      f"{e.data.get('value')} bank {e.data.get('bank')}")
    q = hook.track[s]
    print(f"slot {s}: jumps {q.jumps}, with a bank {q.jumps_bank}, payouts {q.payouts}, reversed {q.reversed}, "
          f"next to a bank sale {q.sale}, pickups {q.collect}, withdrawals {len(q.found)} "
          f"by rule {dict((h, sum(1 for w in q.found if w['how'] == h)) for h in {w['how'] for w in q.found})}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
