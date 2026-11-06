"""Pro positions yardstick (ROADMAP D9 on real pro matches; ``bloonsim.trace.propos``;
``docs/decision/PRO_YARDSTICK_2026-10-30.md``).

Run from any checkout (``<repo>`` = the checkout root)::

    python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/pro_positions.py build [--dataset DIR] [--out DIR]
        [--all-rooms | --rooms WORD] [--per-match N] [--matches ID ...]

* ``build``: every pro record of the dataset (default ``game_data/datasets/real_matches``; ``--all-rooms``: every human
  record but Card Battle, duplicates dropped; ``--rooms WORD``: the records whose room holds WORD) -> its positions
  (rush, leak, place, upgrade), each rebuilt by a forward replay of both players' stored inputs and checked against the
  record's cash / lives samples; writes ``DIR/positions/<tag>.jsonl`` (default tag ``pro``, ``all`` or the room word)
  and ``<tag>_build.json`` (per match: the replay, the first core rejection, the first sample outside the tolerances).

The ``score`` command (the kill / vulnerability finders and the old decision player at each position) was deleted
with those searches (W10).
"""

from __future__ import annotations

import argparse
import functools
import json
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bloonsim.trace import propos as P  # noqa: E402

print = functools.partial(print, flush=True)  # noqa: A001


def _dataset(a: argparse.Namespace) -> Path:
    from bloonsim.trace.dataset import default_dataset_dir

    return Path(a.dataset).expanduser().resolve() if a.dataset else default_dataset_dir()


def _tag(a: argparse.Namespace) -> str:
    if getattr(a, "tag", None):
        return str(a.tag)
    if getattr(a, "all_rooms", False):
        return "all"
    if getattr(a, "rooms", None):
        return str(a.rooms).lower()
    return "pro"


def _out_dir(a: argparse.Namespace, ds: Path) -> Path:
    if getattr(a, "out", None):
        return Path(a.out).expanduser().resolve()
    if getattr(a, "positions", None):
        return Path(a.positions).expanduser().resolve()
    return ds / P.POSITIONS_DIR


# ------------------------------------------------------------------------------------------------------------------
def build(ds: Path, out: Path, *, rooms: str = "pro", tag: str = "pro", per_match: int = P.PER_MATCH,
          matches: list[str] | None = None, recs: list[dict[str, Any]] | None = None,
          inputs: dict[str, Any] | None = None, resync: bool = P.RESYNC) -> dict[str, Any]:
    """The build command (module docstring); ``recs`` / ``inputs`` (match id -> timed actions) replace the dataset
    (tests); ``resync`` False: replay records as participant matches (``propos.is_resync``)."""
    from bloonsim.decision.declog import git_ref
    from bloonsim.trace import dataset as DS

    t0 = time.perf_counter()
    all_recs = recs if recs is not None else DS.load_matches(ds)
    sel, skipped = P.select_records(all_recs, rooms)
    if matches:
        sel = [r for r in sel if r["match_id"] in set(matches)]
    lines: list[dict[str, Any]] = []
    infos = []
    for r in sel:
        acts = inputs[r["match_id"]] if inputs is not None else DS.load_inputs(ds, r["match_id"])[0]
        ls, info = P.build_record(r, acts, per_match=per_match, resync=resync)
        lines += ls
        infos.append(info)
        by = defaultdict(int)
        for x in ls:
            by[x["kind"]] += 1
        print(f"{r['match_id']} {r.get('map')} {info['room']}: {len(ls)} positions {dict(by)}, "
              f"{info['low_fidelity']} low fidelity; sim end {info.get('sim_end')} {info.get('sim_result')}, "
              f"first bad sample {info.get('first_bad_sample')}; {info['wall_s']} s")
    wall = round(time.perf_counter() - t0, 1)
    header = {"code_commit": git_ref("HEAD", short=True), "dataset": str(ds), "rooms": rooms, "tag": tag,
              "resync": bool(resync),
              "per_match": per_match, "matches": [r["match_id"] for r in sel], "skipped": skipped,
              "params": {"outcome_s": P.OUTCOME_S, "fid_samples": P.FID_SAMPLES, "lives_tol": P.LIVES_TOL,
                         "lives_tol_rel": P.LIVES_TOL_REL, "clock_ticks": P.CLOCK_TICKS,
                         "cash_tol_abs": P.CASH_TOL_ABS, "cash_tol_rel": P.CASH_TOL_REL,
                         "leak_window_s": P.LEAK_WINDOW_S, "queue_retry_ticks": P.QUEUE_RETRY_TICKS},
              "wall_s": wall}
    path = P.write_positions(out / f"{tag}.jsonl", header, lines)
    summ = {"header": header, "matches": infos, "positions": len(lines),
            "by_kind": {k: {"n": sum(1 for x in lines if x["kind"] == k),
                            "high_fidelity": sum(1 for x in lines if x["kind"] == k and x["low_fidelity"] is False),
                            "native_ok": sum(1 for x in lines if x["kind"] == k and x["low_fidelity"] is False
                                             and x["native"] is None)}
                        for k in P.KINDS}}
    (out / f"{tag}_build.json").write_text(json.dumps(summ, indent=1, sort_keys=True, default=P._json) + "\n",
                                           encoding="utf-8")
    print(f"wrote {len(lines)} positions to {path} ({wall} s); by kind {summ['by_kind']}")
    return summ


# ------------------------------------------------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--dataset", default=None)
    b.add_argument("--out", default=None, help="positions dir (default DATASET/positions)")
    g = b.add_mutually_exclusive_group()
    g.add_argument("--all-rooms", action="store_true")
    g.add_argument("--rooms", default=None, help="a word the room name must hold (e.g. ceramic)")
    b.add_argument("--per-match", type=int, default=P.PER_MATCH)
    b.add_argument("--matches", nargs="*", default=None)
    b.add_argument("--tag", default=None)
    b.add_argument("--no-resync", action="store_true",
                   help="replay records as participant matches (no mirror inputs; the 2026-10-30 first build)")
    a = ap.parse_args(argv)
    ds = _dataset(a)
    rooms = "all" if a.all_rooms else (a.rooms or "pro")
    build(ds, _out_dir(a, ds), rooms=rooms, tag=_tag(a), per_match=a.per_match, matches=a.matches,
          resync=not a.no_resync)
    return 0


if __name__ == "__main__":
    sys.exit(main())
