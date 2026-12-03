"""Rush rows of the live arena sessions in the shape of ``opponent.fit.rush_rows`` (root-cause build section C).

    PYTHONHASHSEED=0 python3 "<repo>/tools/venv_run.py" <worktree> tools/live_rush_rows.py [--sessions DIR ...] [--workers 6]
        [--out bloonsim/opponent/live_rush_rows.json]
    PYTHONHASHSEED=0 python3 "<repo>/tools/venv_run.py" <worktree> tools/live_rush_rows.py --replay [--types X.json]

Per session (``game_data/live_sessions/arena_*``): the trace (``summary.json["trace"]``, else
``traces/validation/*.btrace``) extracted to a match record (``trace.dataset.extract``: his and our actions from the
deriver, both fields' sent waves from the receivers' queues, lives / cash series), then ``fit._rec_rows`` over it.
A row with our slot as the sender is OUR rush with him defending (the type fit's rows: his cash / income / towers /
lives before, his response acts with their delays since the first spawn, Tower Boost, abilities, lives after, died);
a row with him as the sender is HIS rush on us (the send model's rows). Our sends in the trace are checked against
``act.jsonl`` (the SendBloons the live loop verified). Every row carries ``source: "live"`` and ``session``; the
keys are ``live:<session>:<i>``. The output is read by ``python -m bloonsim.opponent.fit`` (weight
``fit.LIVE_WEIGHT``). ``--replay``: each session's rush windows of ours through a fresh ``opponent.Belief`` (the
posterior after each window, against the live player's last recorded belief)."""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve()
OUT_DEFAULT = HERE.parents[1] / "bloonsim" / "opponent" / "live_rush_rows.json"
SCHEMA = "live_rush_rows/1"


def live_root() -> Path:
    """The first ``game_data/live_sessions`` above this file (a worktree finds the main checkout's)."""
    for p in HERE.parents:
        c = p / "game_data" / "live_sessions"
        if c.is_dir():
            return c
    raise FileNotFoundError("no game_data/live_sessions above " + str(HERE))


def arena_sessions(root: Path) -> list[Path]:
    return sorted(p for p in root.iterdir() if p.is_dir() and p.name.startswith("arena_"))


def trace_of(session: Path) -> Path:
    s = json.loads((session / "summary.json").read_text(encoding="utf-8"))
    p = Path(str(s.get("trace") or ""))
    if p.is_file():
        return p
    hits = sorted((session / "traces" / "validation").glob("*.btrace"))
    if not hits:
        raise FileNotFoundError(f"{session}: no trace")
    return hits[-1]


def local_slot(session: Path, rec: dict) -> int:
    s = json.loads((session / "summary.json").read_text(encoding="utf-8"))
    hm = (((s.get("guard") or {}).get("facts") or {}).get("header_match") or {})
    for v in (hm.get("local_slot"), rec.get("local_slot")):
        if v is not None:
            return int(v)
    raise ValueError(f"{session.name}: no local slot")


def act_sends(session: Path) -> int:
    """Our SendBloons the live loop verified (``act.jsonl`` ok rows)."""
    f = session / "act.jsonl"
    if not f.is_file():
        return 0
    n = 0
    for line in f.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            r = json.loads(line)
        except ValueError:
            continue
        n += r.get("kind") == "SendBloons" and bool(r.get("ok"))
    return n


def session_rows(session_dir: str) -> dict[str, Any]:
    """One session's rows (module docstring) and its counts; ``error`` on failure."""
    session = Path(session_dir)
    t0 = time.perf_counter()
    out: dict[str, Any] = {"session": session.name, "rows": [], "error": ""}
    try:
        from bloonsim.opponent import fit as F
        from bloonsim.trace import dataset as D
        from bloonsim.trace import dataset_tables as DT

        tr = trace_of(session)
        rec, _inputs = D.extract(tr, entries={})
        me = local_slot(session, rec)
        rows = F._rec_rows(rec, F._Prices(_gd_of(rec)))
        for i, r in enumerate(rows):
            r["key"] = f"live:{session.name}:{i}"
            r["source"] = "live"
            r["session"] = session.name
            r["attacker"] = "us" if int(r["sender"]) == me else "him"
        out["rows"] = rows
        out.update(local_slot=me, map=rec.get("map"), room=DT.room_text(rec), group=DT.group_of(rec),
                   room_class=F.room_class(rec), trace=tr.name,
                   our_sends_trace=sum(1 for s in rec["sends"] if int(s["p"]) == me),
                   our_sends_act=act_sends(session),
                   his_sends_trace=sum(1 for s in rec["sends"] if int(s["p"]) != me),
                   final_lives=(rec.get("result") or {}).get("final_lives"),
                   final_round=(rec.get("result") or {}).get("final_round"),
                   his_round_cells=dict(sorted(F.player_round_cells(rec, (1 - me,)).items())))
    except Exception as e:  # noqa: BLE001 - one bad session is a row with the reason
        import traceback

        out["error"] = f"{type(e).__name__}: {e} | {traceback.format_exc(limit=6)[-900:]}"
    out["wall_s"] = round(time.perf_counter() - t0, 1)
    return out


def _gd_of(rec: dict) -> Any:
    from bloonsim.data.gamedata import load_game_data

    return load_game_data(None, rec.get("mode"), rec.get("ruleset"))


def window_events(row: dict) -> list[Any]:
    """The belief events of one of our rush windows as the live player reads them (``belief.events_from``): his
    reactions with their delays since our first spawn (the first carries the latency term, the rest the family), or
    one silence of the whole window."""
    from bloonsim.opponent.belief import ObservedEvent
    from bloonsim.opponent.fit import KIND_OF

    fs, rnd, cls = int(row["first_spawn"]), int(row["round"]), row.get("cls")
    evs = [ObservedEvent(tick=fs + int(r["dt"]), kind=KIND_OF[r["family"]], family=r["family"],
                         delay_ticks=int(r["dt"]), round=rnd, cls=cls)
           for r in row.get("response") or () if r.get("family") in KIND_OF]
    if not evs:
        w = int(row["window"])
        evs = [ObservedEvent(tick=fs + w, kind="silence", delay_ticks=w, round=rnd, cls=cls)]
    return evs


def recorded_belief(session: Path) -> dict | None:
    """The last decision row's belief of the live session (what the live player held at the end)."""
    import gzip

    f = session / "dec.jsonl.gz"
    last = None
    if not f.is_file():
        return None
    with gzip.open(f, "rt", encoding="utf-8") as fh:
        for line in fh:
            r = json.loads(line)
            if r.get("type") == "search" and r.get("belief"):
                last = r["belief"]
    return last


def replay(doc: dict, types_path: Path | None = None) -> int:
    """Each session's rush windows (ours, by first spawn) through a fresh belief over the shipped types (the prior
    the live player starts from); one line per session: the top type and its weight after each window."""
    from bloonsim.opponent.belief import Belief
    from bloonsim.opponent.types import load_types

    types = load_types(types_path) if types_path else load_types()
    print("types: " + ", ".join(f"{t.name} {t.prior:.3f}" for t in types))
    by: dict[str, list[dict]] = {}
    for r in doc["rows"]:
        if r.get("attacker") == "us":
            by.setdefault(str(r["session"]), []).append(r)
    root = live_root()
    for m in doc["sessions"]:
        s = m["session"]
        b = Belief(types)
        steps = []
        for r in sorted(by.get(s, []), key=lambda x: int(x["first_spawn"])):
            b.update_all(window_events(r))
            steps.append(f"r{r['round']}:{r['first']}->{b.top()} {b.p[b.top()]:.2f}")
        rec = recorded_belief(root / s)
        live = "" if not rec else f" | live end {max(rec['p'], key=rec['p'].get)} {max(rec['p'].values()):.2f}"
        fin = ", ".join(f"{n} {v:.2f}" for n, v in sorted(b.p.items(), key=lambda kv: -kv[1])[:3])
        print(f"{s}: {len(steps)} windows: {' | '.join(steps) or '(no rush of ours)'} || final {fin}{live}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--sessions", nargs="*", type=Path, default=None)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--out", type=Path, default=OUT_DEFAULT)
    ap.add_argument("--replay", action="store_true",
                    help="no extraction: replay the rows file's rush windows through the belief (one line per session)")
    ap.add_argument("--types", type=Path, default=None, help="--replay: a defender_types.json (default the shipped)")
    a = ap.parse_args(argv)
    if a.replay:
        return replay(json.loads(a.out.read_text(encoding="utf-8")), a.types)
    sessions = a.sessions or arena_sessions(live_root())
    with ProcessPoolExecutor(max_workers=max(1, min(int(a.workers), len(sessions)))) as ex:
        res = list(ex.map(session_rows, [str(s) for s in sessions]))
    rows: list[dict] = []
    meta = []
    for r in res:
        if r["error"]:
            print(f"{r['session']}: ERROR {r['error']}", flush=True)
        ours = [x for x in r["rows"] if x["attacker"] == "us"]
        his = [x for x in r["rows"] if x["attacker"] == "him"]
        rows += r["rows"]
        m = {k: v for k, v in r.items() if k != "rows"}
        m.update(our_rushes=len(ours), his_rushes=len(his))
        meta.append(m)
        fam = Counter(x["first"] for x in ours)
        print(f"{r['session']}: our rushes {len(ours)} (his first response {dict(fam)}; died "
              f"{sum(1 for x in ours if x['died'])}), his rushes {len(his)}; our sends trace "
              f"{r.get('our_sends_trace')} / act.jsonl ok {r.get('our_sends_act')}; room {r.get('room')!r} "
              f"group {r.get('group')}; {r['wall_s']} s", flush=True)
    doc = {"schema": SCHEMA, "build": "tools/live_rush_rows.py", "sessions": meta, "rows": rows}
    a.out.write_text(json.dumps(doc, indent=0, default=str) + "\n", encoding="utf-8")
    print(f"wrote {a.out}: {sum(1 for x in rows if x['attacker'] == 'us')} our-rush rows, "
          f"{sum(1 for x in rows if x['attacker'] == 'him')} his-rush rows", flush=True)
    return 0 if not any(r["error"] for r in res) else 1


if __name__ == "__main__":
    sys.exit(main())
