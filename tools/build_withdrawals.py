"""Infer the pro records' bank withdrawals from their cash samples and write the sidecars (``bloonsim.trace.withdrawals``).

Run from any checkout (``<repo>`` = the checkout root)::

    PYTHONHASHSEED=0 python3 "<repo>/tools/venv_run.py" "<repo>" tools/build_withdrawals.py [--dataset DIR] [--rooms pro|all]
        [--workers 4] [--only ID,ID] [--no-compare] [--dry-run]

For every spectator record (``trace.propos.is_resync``) of the selection with a bank (a BananaFarm at path-2 tier 3+
in its recorded actions) it replays the record once with the inference (and once without, unless ``--no-compare``),
writes ``<dataset>/withdrawals/<match_id>.json`` (not with ``--dry-run``) and prints one quality line per record and
banking slot: the cash jumps above the sim's (> ``JUMP_MIN``), those while the slot held a bank with a balance, the
jumps matched to bank balances and the withdrawals inferred, the residuals, and the cash error over the bank's life
(mean |drift| per sample and samples within 120) with the inferred withdrawals and without. The summary sums them.
"""

from __future__ import annotations

import argparse
import functools
import statistics
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

print = functools.partial(print, flush=True)  # noqa: A001


def _one(args: tuple[str, str, bool, bool, Any]) -> dict[str, Any]:
    from bloonsim.trace import propos as P
    from bloonsim.trace import withdrawals as W

    ds, mid, compare, dry, resync = args
    if resync != "default":
        W.RESYNC_MIN = None if resync is None else float(resync)
    rec = _load_rec(Path(ds), mid)
    out = W.infer_record(rec, P.game_data(rec), dataset=ds, compare=compare)
    if not dry:
        W.write(ds, out)
    return out


def _load_rec(ds: Path, mid: str) -> dict[str, Any]:
    import json

    with open(ds / "matches.jsonl", encoding="utf-8") as fh:
        for line in fh:
            if f'"match_id": "{mid}"' in line or f'"match_id":"{mid}"' in line:
                r = json.loads(line)
                if r["match_id"] == mid:
                    return r
    raise KeyError(mid)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dataset", default=None)
    ap.add_argument("--rooms", default="pro", help="trace.propos.select_records rooms (pro | all)")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--only", default="")
    ap.add_argument("--no-compare", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--pool", action="store_true", help="only the league pool's banking seats (pro_candidates)")
    ap.add_argument("--summary", action="store_true", help="no replay: the quality lines of the written sidecars")
    ap.add_argument("--skip-done", action="store_true",
                    help="skip records whose sidecar already has the current parameters")
    ap.add_argument("--resync-min", default="default",
                    help="withdrawals.RESYNC_MIN for this run: a number, or 'off'")
    a = ap.parse_args(argv)
    resync: Any = a.resync_min if a.resync_min in ("default",) else (None if a.resync_min == "off"
                                                                       else float(a.resync_min))
    from bloonsim.trace import dataset as DS
    from bloonsim.trace import propos as P
    from bloonsim.trace import withdrawals as W

    ds = Path(a.dataset).expanduser().resolve() if a.dataset else DS.default_dataset_dir()
    allrecs = DS.load_matches(ds)
    recs = allrecs if a.rooms == "all" else P.select_records(allrecs, a.rooms)[0]
    recs = [r for r in recs if P.is_resync(r)]
    banked = {r["match_id"]: W.has_bank(r) for r in recs}
    if a.pool:
        # the league's pro pool (players.pro.pro_candidates): its banking seats only
        from bloonsim.players.pro import pro_candidates

        pool = {(c["match_id"], int(c["slot"])) for c in pro_candidates(ds, None)}
        banked = {m: [s for s in ss if (m, s) in pool] for m, ss in banked.items()}
    todo = sorted(m for m, s in banked.items() if s)
    if a.only:
        todo = [m for m in todo if m in set(a.only.split(","))]
    if a.summary:
        outs = [W.load(ds, m) for m in todo]
        _report([o for o in outs if o is not None], banked, len(todo), sum(len(banked[m]) for m in todo))
        return 0
    if resync != "default":
        W.RESYNC_MIN = resync  # (the workers set it again: _one)
    if a.skip_done:
        def done(m: str) -> bool:
            d = W.load(ds, m)
            return d is not None and (d.get("params") or {}).get("resync_min", "?") == W.RESYNC_MIN and any(
                "collect_jumps" in q for q in (d.get("quality") or {}).values())

        skipped = [m for m in todo if done(m)]
        todo = [m for m in todo if m not in set(skipped)]
        print(f"skipped {len(skipped)} records with a current sidecar")
    seats = sum(len(banked[m]) for m in todo)
    print(f"records {len(recs)} (spectator, rooms {a.rooms}); with a bank {len(todo)}, banking seats {seats}")
    with ProcessPoolExecutor(max_workers=max(1, a.workers)) as ex:
        _report(ex.map(_one, [(str(ds), m, not a.no_compare, a.dry_run, resync) for m in todo]), banked, len(todo),
                seats)
    return 0


def _report(outs: Any, banked: dict[str, list[int]], nrec: int, seats: int) -> None:
    """One quality line per banking seat of each result (``withdrawals.infer_record``), then the summary; the
    with / without comparison over the seats that have both."""
    tot: dict[str, float] = {"jumps": 0, "jumps_with_bank": 0, "payout_jumps": 0, "reversed_jumps": 0,
                             "sale_jumps": 0, "collect_jumps": 0, "jumps_matched": 0, "withdrawals": 0}
    err_w: list[float] = []
    err_wo: list[float] = []
    in_w = in_wo = n_s = 0
    res_all: list[float] = []
    rules: dict[str, int] = {}
    for out in outs:  # (the body keeps its indentation)
        if True:
            for s in banked[out["match_id"]]:
                q = out["quality"][str(s)]
                ws = [w for w in out["withdrawals"] if int(w["slot"]) == s]
                for k in tot:
                    tot[k] += q.get(k) or 0
                for h, n in (q.get("by_rule") or {}).items():
                    rules[h] = rules.get(h, 0) + n
                res = [abs(w["residual"]) for w in ws]
                res_all += res
                ew, ewo = q.get("error_with") or {}, q.get("error_without") or {}
                if ew.get("abs_mean") is not None and ewo.get("abs_mean") is not None:
                    err_w.append(ew["abs_mean"])
                    in_w += ew["within_120"]
                    n_s += ew["samples"]
                    err_wo.append(ewo["abs_mean"])
                    in_wo += ewo["within_120"]
                print(f"  {out['match_id']} p{s}: jumps {q['jumps']} (with a bank {q['jumps_with_bank']}, payouts "
                      f"{q.get('payout_jumps')}, reversed {q.get('reversed_jumps')}, sale {q.get('sale_jumps')}, "
                      f"pickups {q.get('collect_jumps')}), matched "
                      f"{q['jumps_matched']} -> {q['withdrawals']} withdrawals {q.get('by_rule')} ($"
                      f"{sum(w['amount'] for w in ws):,.0f}), |residual| median "
                      f"{statistics.median(res) if res else None}; bank life {q['bank_life']}: mean |drift| with "
                      f"{ew.get('abs_mean')} ({ew.get('within_120')}/{ew.get('samples')} within 120), without "
                      f"{ewo.get('abs_mean')} ({ewo.get('within_120')}/{ewo.get('samples')})")
    left = tot["payout_jumps"] + tot["reversed_jumps"] + tot["sale_jumps"] + tot["collect_jumps"]
    cand = tot["jumps_with_bank"] - left
    share = tot["jumps_matched"] / cand if cand else None
    print(f"\nsummary: {nrec} records, {seats} banking seats; jumps {int(tot['jumps'])}, while a bank held a "
          f"balance {int(tot['jumps_with_bank'])} (left alone: one income payout out of phase "
          f"{int(tot['payout_jumps'])}, taken back by the next samples {int(tot['reversed_jumps'])}, next to a bank "
          f"sale {int(tot['sale_jumps'])}, whole pickups {int(tot['collect_jumps'])}), "
          f"matched {int(tot['jumps_matched'])} of the {int(cand)} others "
          f"({None if share is None else round(100 * share, 1)} %) -> {int(tot['withdrawals'])} withdrawals "
          f"{rules}; "
          f"|residual| median {statistics.median(res_all) if res_all else None}, p90 "
          f"{sorted(res_all)[int(0.9 * (len(res_all) - 1))] if res_all else None}")
    if err_w:
        print(f"bank life, {len(err_w)} seats with both replays, per seat mean |drift| (sim - record per sample): "
              f"with {round(statistics.mean(err_w), 1)} "
              f"(median {round(statistics.median(err_w), 1)}), without "
              f"{round(statistics.mean(err_wo), 1) if err_wo else None} (median "
              f"{round(statistics.median(err_wo), 1) if err_wo else None}); samples within 120: with {in_w}, without "
              f"{in_wo} of {n_s}")


if __name__ == "__main__":
    sys.exit(main())
