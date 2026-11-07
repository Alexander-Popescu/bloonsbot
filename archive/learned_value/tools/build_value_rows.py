"""Build the learned value's training rows (``bloonsim/search/value_model.py``): one row per (decision tick, side).

    python3 -I tools/venv_run.py . tools/build_value_rows.py [--positions DIR] [--sessions DIR] [--out PATH]
                                                             [--workers 8] [--limit N]

* positions_v6 (``<dataset>/positions_v6/<match_id>.jsonl``, 285 matches): every position row, from its player's side
  (both players have rows at every payout and round start); label = that player won (``header.result.winner``).
  The eco-stream rate = the player's SendBloons action ticks (the rows' ``next`` at their own tick) in the 30 s
  before the row; the seconds into the round from the round's first row.
* the live arena sessions (``game_data/live_sessions/arena_*``): the position at each decision tick of
  ``dec.jsonl.gz`` (``trace.position.positions_at``, the live loop's own importer), both slots, read by
  ``value_model.side_from_state`` (the run-time reader); label from ``summary.json`` ``final.result`` and our slot.

Output ``game_data/datasets/real_matches/value_rows.npz`` (git-ignored): ``X`` (float32, ``value_model.FEATURES``),
``y`` (int8), ``match`` (index into ``match_ids``), ``round``, ``tick``, ``source`` (0 v6, 1 live), ``features``.
"""

from __future__ import annotations

import argparse
import bisect
import gzip
import json
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_GD = None


def _gd():
    global _GD
    if _GD is None:
        from bloonsim.data.gamedata import load_game_data

        _GD = load_game_data()
    return _GD


def v6_match(path: str) -> tuple[str, list[list[float]], list[int], list[int], list[int]]:
    """(match id, rows, labels, rounds, ticks) of one positions_v6 file."""
    from bloonsim.search import value_model as VM

    gd = _gd()
    p = Path(path)
    rows = []
    header = {}
    with p.open(encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            d = json.loads(line)
            if d.get("type") == "header":
                header = d
            elif d.get("type") == "position":
                rows.append(d)
    winner = (header.get("result") or {}).get("winner")
    if winner not in (0, 1) or not rows:
        return p.stem, [], [], [], []
    rows.sort(key=lambda r: (int(r["tick"]), int(r["player"])))
    starts: dict[int, int] = {}
    sends: dict[int, set[int]] = {0: set(), 1: set()}
    for r in rows:
        starts.setdefault(int(r.get("round") or 0), int(r["tick"]))
        nx = r.get("next") or {}
        if nx.get("type") == "SendBloons" and nx.get("tick") is not None and int(nx["tick"]) == int(r["tick"]):
            sends[int(r["player"])].add(int(r["tick"]))
    sl = {k: sorted(v) for k, v in sends.items()}

    def recent(pl: int, t: int) -> int:
        xs = sl[pl]
        return bisect.bisect_left(xs, t) - bisect.bisect_left(xs, t - VM.STREAM_TICKS)

    X, y, rd, tk = [], [], [], []
    for r in rows:
        me, t, rnd = int(r["player"]), int(r["tick"]), int(r.get("round") or 0)
        a = VM.side_from_row(r, "me", gd, recent(me, t))
        b = VM.side_from_row(r, "them", gd, recent(1 - me, t))
        rs = min(VM.ROUND_S_MAX, max(0.0, (t - starts.get(rnd, t)) / 60.0))
        X.append(VM.vector(a, b, rnd, rs))
        y.append(int(me == int(winner)))
        rd.append(rnd)
        tk.append(t)
    return p.stem, X, y, rd, tk


def _session_trace(folder: Path) -> Path | None:
    try:
        sm = json.loads((folder / "summary.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    t = sm.get("trace")
    if t and Path(t).is_file():
        return Path(t)
    found = sorted((folder / "traces" / "validation").glob("*.btrace"))
    return found[0] if found else None


def live_session(folder_s: str) -> tuple[str, list[list[float]], list[int], list[int], list[int]]:
    """(session id, rows, labels, rounds, ticks): both slots at each decision tick of the session."""
    from bloonsim.search import value_model as VM
    from bloonsim.trace.position import positions_at

    folder = Path(folder_s)
    sm = json.loads((folder / "summary.json").read_text(encoding="utf-8"))
    result = str((sm.get("final") or {}).get("result") or "")
    slot = (sm.get("session") or {}).get("slot")
    if slot is None:
        slot = (sm.get("session") or {}).get("match", {}).get("local_slot")
    trace = _session_trace(folder)
    if result not in ("win", "loss") or slot not in (0, 1) or trace is None:
        return folder.name, [], [], [], []
    ticks: set[int] = set()
    with gzip.open(folder / "dec.jsonl.gz", "rt", encoding="utf-8") as fh:
        for line in fh:
            d = json.loads(line)
            t = d.get("tick")
            if t is None and isinstance(d.get("state"), dict):
                t = d["state"].get("tick")
            if d.get("type") in ("search", "decision") and t is not None:
                ticks.add(int(t))
    if not ticks:  # an old log schema without decision ticks: every 2 s to the match's end
        ticks = set(range(120, int((sm.get("final") or {}).get("tick") or 0), 120))
    pos = positions_at(trace, sorted(ticks))
    X, y, rd, tk = [], [], [], []
    for t in sorted(pos):
        ms = pos[t].state
        gd = pos[t].gd
        rnd, rs = VM.round_of(ms), VM.round_s_of(ms)
        for side in (0, 1):
            try:
                a = VM.side_from_state(ms, side, gd)
                b = VM.side_from_state(ms, 1 - side, gd)
            except Exception as e:  # noqa: BLE001 - one unreadable position is skipped (printed)
                print(f"{folder.name} t{t}: {type(e).__name__}: {e}", flush=True)
                continue
            X.append(VM.vector(a, b, rnd, rs))
            y.append(int((result == "win") == (side == int(slot))))
            rd.append(rnd)
            tk.append(int(t))
    return folder.name, X, y, rd, tk


def main(argv: list[str] | None = None) -> int:
    import numpy as np

    from bloonsim.search import value_model as VM
    from bloonsim.trace.dataset import default_dataset_dir

    ds = default_dataset_dir()
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--positions", default=str(ds / "positions_v6"))
    ap.add_argument("--sessions", default=str(ds.parents[1] / "live_sessions"))
    ap.add_argument("--out", default=str(ds / "value_rows.npz"))
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--limit", type=int, default=None, help="positions_v6 matches (smoke runs)")
    ap.add_argument("--no-live", action="store_true")
    a = ap.parse_args(argv)
    t0 = time.time()
    files = sorted(str(f) for f in Path(a.positions).glob("*.jsonl"))[: a.limit]
    sessions = [] if a.no_live else sorted(str(f) for f in Path(a.sessions).glob("arena_*") if f.is_dir())
    X, y, M, R, T, S, ids = [], [], [], [], [], [], []
    with ProcessPoolExecutor(max_workers=max(1, int(a.workers))) as ex:
        futs = [(0, ex.submit(live_session, s)) for s in sessions] + [(1, ex.submit(v6_match, f)) for f in files]
        for src_rank, fut in futs:
            mid, xs, ys, rs, ts = fut.result()
            if not xs:
                print(f"skip {mid}: no rows", flush=True)
                continue
            src = 1 if src_rank == 0 else 0
            k = len(ids)
            ids.append(mid)
            X += xs
            y += ys
            M += [k] * len(xs)
            R += rs
            T += ts
            S += [src] * len(xs)
            if src == 1:
                print(f"live {mid}: {len(xs)} rows, label share {sum(ys) / len(ys):.2f}", flush=True)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(out, X=np.asarray(X, dtype=np.float32), y=np.asarray(y, dtype=np.int8),
                        match=np.asarray(M, dtype=np.int32), round=np.asarray(R, dtype=np.int16),
                        tick=np.asarray(T, dtype=np.int32), source=np.asarray(S, dtype=np.int8),
                        match_ids=np.asarray(ids), features=np.asarray(VM.FEATURES))
    n_live = sum(S)
    n_sess = len({m for m, s in zip(M, S) if s})
    print(f"wrote {out}: {len(X)} rows ({len(X) - n_live} v6 from {len(ids) - n_sess} matches, {n_live} live from "
          f"{n_sess} sessions), {len(VM.FEATURES)} features, {time.time() - t0:.0f} s", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
