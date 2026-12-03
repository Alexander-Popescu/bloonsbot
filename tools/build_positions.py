"""Build the state-keyed positions dataset v6 (``bloonsim.trace.positions``, PLAN §5 W1, SPEC §2.1).

    PYTHONHASHSEED=0 python3 tools/venv_run.py . tools/build_positions.py [--dataset DIR] [--out DIR] [--matches ID ...]
        [--workers 8] [--limit N] [--report] [--no-calib] [--fit-calibration] [--fixture PATH]

* Records: the pro selection (``propos.select_records(rooms="pro")``: the ZOMG room) of the main dataset with the
  records dataset (``--v6-dataset``, default ``league.paths.records_dir()``, ``real_matches_v17``) in place of each
  record it holds; a modified client's record is left out. Each is replayed as the league's base game
  (``trace.positions.replay``, [base-replay]).
* Output (``--out``, default ``<dataset>/<trace.positions.POSITIONS>``, git-ignored): ``<match_id>.jsonl`` (header + one row per
  (player, decision tick)), ``calib/<match_id>.jsonl`` (the calibration forks), ``_index.json`` (one entry per match,
  merged across runs), ``fidelity.md`` (the first-divergence report; ``--report`` adds the seeds-off replay).
* ``--fit-calibration``: fit ``bloonsim/search/calibration.json`` (``--calibration-out``) and
  ``<out>/calibration_report.md`` from the calib rows present (``bloonsim.search.calibration.fit_calibration``).
* ``--fixture PATH``: write a 50-row JSONL fixture sampled evenly from the built files (``tests/search/fixtures``).
"""

from __future__ import annotations

import argparse
import functools
import json
import sys
import time
from pathlib import Path

print = functools.partial(print, flush=True)  # noqa: A001


def _job(args: tuple) -> tuple[str, dict | None, str]:
    mid, rec, where, out, report, calib = args
    try:
        from bloonsim.trace import dataset as DS
        from bloonsim.trace import positions as POS
        from bloonsim.trace import propos as PP

        actions, _ref = DS.load_inputs(Path(where), mid)
        gd = PP.game_data(rec)
        entry = POS.build_match(rec, actions, gd, out=Path(out), report=report, calib=calib)
        return mid, entry, ""
    except Exception as e:  # noqa: BLE001 - one bad match must not stop the batch
        import traceback

        return mid, None, f"{type(e).__name__}: {e} | {traceback.format_exc(limit=3)[-600:]}"


def write_fixture(root: Path, path: Path, n: int = 50) -> int:
    from bloonsim.trace import positions as POS

    files = sorted(p for p in Path(root).glob("*.jsonl"))
    if not files:
        return 0
    rows = []
    per = max(1, -(-n // len(files)))
    for f in files:
        rs = list(POS.iter_rows(f))
        if not rs:
            continue
        step = max(1, len(rs) // per)
        rows += rs[::step][:per]
        if len(rows) >= n:
            break
    rows = rows[:n]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(POS._dumps(r) + "\n" for r in rows), encoding="utf-8")
    return len(rows)


def main(argv: list[str] | None = None) -> int:
    from bloonsim.trace import dataset as DS
    from bloonsim.trace import positions as POS
    from bloonsim.trace import propos as PP

    ap = argparse.ArgumentParser(prog="tools/build_positions.py", description=__doc__.split("\n")[0])
    ap.add_argument("--dataset", type=Path, default=None)
    ap.add_argument("--v6-dataset", type=Path, default=None)
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--matches", nargs="+", default=None)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--limit", type=int, default=None, help="only the first N selected matches")
    ap.add_argument("--report", action="store_true", help="also replay with the seeds stripped (first divergence)")
    ap.add_argument("--no-calib", action="store_true", help="skip the calibration forks")
    ap.add_argument("--no-build", action="store_true", help="only the report / fit / fixture from built files")
    ap.add_argument("--fit-calibration", action="store_true")
    ap.add_argument("--calibration-out", type=Path, default=None)
    ap.add_argument("--fixture", type=Path, default=None)
    a = ap.parse_args(argv)
    ds = (a.dataset or Path(DS.default_dataset_dir())).resolve()
    out = (a.out or ds / POS.POSITIONS).resolve()
    if not a.no_build:
        from bloonsim.league import paths

        recs, where = POS.load_records(ds, a.v6_dataset or paths.records_dir())
        sel, _skipped = PP.select_records(recs, rooms="pro")
        if a.matches:
            want = set(a.matches)
            sel = [r for r in recs if r["match_id"] in want]
        from bloonsim.trace import dataset_tables as DT

        mod = sorted(r["match_id"] for r in sel if DT.modified_client(r))
        if mod:  # a modified client's record does not replay (dataset_tables.modified_client)
            print(f"skipped (modified client): {' '.join(mod)}")
            sel = [r for r in sel if r["match_id"] not in set(mod)]
        if a.limit:
            sel = sel[: a.limit]
        print(f"positions v6: {len(sel)} matches -> {out} ({a.workers} workers, report {a.report}, "
              f"calib {not a.no_calib})")
        index = POS.load_index(out)
        # longest matches first (the pool's tail is the longest replay otherwise)
        sel = sorted(sel, key=lambda r: (-int((r.get("ticks") or [0, 0])[1]), r["match_id"]))
        jobs = [(r["match_id"], r, str(where[r["match_id"]]), str(out), a.report, not a.no_calib) for r in sel]
        t0 = time.time()
        failed = []
        if a.workers > 1 and len(jobs) > 1:
            import multiprocessing as mp

            with mp.get_context("spawn").Pool(a.workers, maxtasksperchild=8) as pool:
                it = pool.imap_unordered(_job, jobs)
                for mid, entry, err in it:
                    _done(index, out, mid, entry, err, failed, t0)
        else:
            for j in jobs:
                _done(index, out, *_job(j), failed, t0)
        print(f"built {len(jobs) - len(failed)} of {len(jobs)} matches in {time.time() - t0:.0f} s; "
              f"failed {len(failed)}")
        for f in failed:
            print(f"  FAILED {f}")
    index = POS.load_index(out)
    if index:
        (out / POS.FIDELITY_MD).write_text(POS.fidelity_report(index), encoding="utf-8")
        print(f"report: {out / POS.FIDELITY_MD}")
    if a.fit_calibration:
        from bloonsim.search import calibration as CAL

        res = CAL.fit_calibration(out, None, out=a.calibration_out, report=out / CAL.REPORT_MD,
                                  manifest=ds / DS.MANIFEST)
        print(f"calibration: {res['n_rushes']} rushes, {res['n_natural']} natural rounds -> "
              f"{a.calibration_out or CAL.CALIBRATION_PATH}; report {out / CAL.REPORT_MD}")
    if a.fixture:
        n = write_fixture(out, a.fixture)
        print(f"fixture: {n} rows -> {a.fixture}")
    return 0


def _done(index: dict, out: Path, mid: str, entry: dict | None, err: str, failed: list, t0: float) -> None:
    from bloonsim.trace import positions as POS

    if entry is None:
        failed.append(f"{mid}: {err}")
        print(f"FAILED {mid}: {err}")
        return
    index[mid] = entry
    POS.write_index(out, index)
    off = f", off {entry.get('first_divergence_tick_off')}" if "first_divergence_tick_off" in entry else ""
    print(f"{mid}: {entry['rows']} rows, {entry['fidelity_ok_rows']} high-fidelity, first divergence "
          f"{entry['first_divergence_tick']}{off}, {entry['calib_rows']} calib, {entry['wall_s']} s "
          f"(elapsed {time.time() - t0:.0f} s)")


if __name__ == "__main__":
    sys.exit(main())
