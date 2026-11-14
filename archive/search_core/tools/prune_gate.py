"""The behaviour gate of the repo prune (2026-11-07): a move must leave the live bot's decisions bit-identical.

    python tools/prune_gate.py run --label <name> [--sessions-root DIR] [--out DIR] [--ticks N] [--forks N]
                                   [--wall S] [--session NAME ...]
    python tools/prune_gate.py compare <labelA> <labelB> [--out DIR]

``run``: for every ``arena_*`` session under the sessions root, the recorded search decision ticks
(``dec.jsonl.gz``), at most ``--ticks`` of them evenly spaced over the session (first and last included), are
re-decided by ``search.root.decide`` exactly as ``tools/replay_session.py`` does (its :func:`decision_at`: the
position from ``trace.position.position_at``, forks in-process). The fork budget is fixed (48) and the wall cap
(1e5 s, ``WALL_S``: a 60 s cap still bound through the forks' tick cap) never binds, so the budget alone ends a
decision and the result does not depend on the machine's speed (a tick where the wall cut a fork is warned about and
its ``meta`` says ``wall_hit``). One JSON per session, ``<out>/<label>/<session>.json``: per tick the chosen candidate (id, kind,
``how``), its committed action rows, P1's death probability, the P3 flag and the ranking of every evaluated
candidate by score (a tick whose position cannot be rebuilt, or whose decision raises, records the error string).

``compare``: the two labels' files tick by tick; every difference is printed (session, tick, field, a, b) and the
exit status is 1 on any difference, 0 when identical. The ``meta`` block (timings) is not compared.

Ticks per session: 10 (``TICKS``). Measured at bbeff39a on one process: about 5.6 s a tick (most of it the position
rebuild; each decision's own wall at most ~12 s), 41-155 s a session, about 6 minutes for the whole run. Two runs
of the whole set, and the varying ticks run alone, compare identical. The two
2026-11-06 sessions (arena_20261106T040549Z, arena_20261106T043203Z) were played before the search root and hold no
``search`` decision rows: they give 0 ticks (an empty file, still compared).
"""

from __future__ import annotations

import argparse
import dataclasses
import importlib.util
import json
import math
import sys
import time
from pathlib import Path
from typing import Any

SESSIONS_ROOT = Path("/Users/alex/Documents/Programming Projects/bloonsBot/game_data/live_sessions")
OUT_ROOT = SESSIONS_ROOT / "_prune_gate"
TICKS = 10
FORKS = 48
#: the wall must never bind, and it binds well before the decision's own wall: ``evaluate.tick_cap_for`` caps every
#: fork at (remaining wall ms) x (the measured ticks per ms of the process's last forks, ``_RATES``) / (the batch's
#: forks) ticks whenever that is below ``horizon_max_ticks`` (4800). With 60 s the cap bound on late-game batches
#: and depended on the forks timed before (base run vs repeat at bbeff39a: arena_20261107T053406Z t12626 / t22308
#: scored differently). 1e5 s keeps the cap above 4800 ticks for any batch below ~10^4 forks at the rate floor
#: (0.5 ticks/ms)
WALL_S = 100000.0


def _replay() -> Any:
    """``tools/replay_session.py`` as a module (``tools`` is not a package)."""
    name = "_prune_gate_replay_session"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parent / "replay_session.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def pick_ticks(ticks: list[int], n: int) -> list[int]:
    """At most ``n`` of the sorted ``ticks``, evenly spaced, the first and the last included."""
    ts = sorted(set(int(t) for t in ticks))
    if len(ts) <= n:
        return ts
    if n <= 1:
        return ts[:max(0, n)]
    idx = sorted({round(i * (len(ts) - 1) / (n - 1)) for i in range(n)})
    return [ts[i] for i in idx]


def _num(x: Any) -> Any:
    try:
        f = float(x)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else repr(f)


def _plain(v: Any) -> Any:
    if isinstance(v, float):
        return _num(v)
    if isinstance(v, (str, int, bool)) or v is None:
        return v
    if isinstance(v, (list, tuple)):
        return [_plain(x) for x in v]
    if isinstance(v, dict):
        return {str(k): _plain(x) for k, x in v.items()}
    return repr(v)


def action_row(offset: int, a: Any) -> dict[str, Any]:
    """One committed row: its offset, the action type and every field (tower / spot / tower id / path ...)."""
    row: dict[str, Any] = {"offset": int(offset), "type": type(a).__name__}
    if dataclasses.is_dataclass(a):
        for f in dataclasses.fields(a):
            row[f.name] = _plain(getattr(a, f.name))
    else:
        row["repr"] = repr(a)
    return row


def summarize(d: Any) -> dict[str, Any]:
    """The gate's fields of one :class:`search.root.Decision`."""
    e = d.chosen
    v = e.verdict if e is not None else None

    def skey(x: Any) -> tuple:
        s = float(x.score)
        return (-(s if math.isfinite(s) else -math.inf), str(x.candidate.id))

    ranked = sorted(d.evaluations, key=skey)
    return {"chosen": None if e is None else e.candidate.id, "kind": None if e is None else e.candidate.kind,
            "how": d.how, "lethal": bool(d.lethal),
            "commit": [action_row(o, a) for o, a in d.commit],
            "p_death": None if v is None else _num(v.p_death),
            "p3": None if e is None else bool(e.p3_ok),
            "ranking": [x.candidate.id for x in ranked],
            "scores": [_num(x.score) for x in ranked],
            "refusals": sorted({r.rule for r in d.refusals}),
            "flags": list(d.flags), "forks": int(d.forks)}


def gate_tick(trace: Path, tick: int, *, forks: int, wall: float,
              record: bool = False) -> tuple[dict[str, Any], dict[str, Any]]:
    """(result, meta) of one tick; the result is ``{"error": ...}`` when the position or the decision raises."""
    rs = _replay()
    t0 = time.perf_counter()
    try:
        d = rs.decision_at(trace, int(tick), forks=forks, wall=wall)
    except Exception as exc:  # noqa: BLE001 - the error is the tick's result
        return {"error": f"{type(exc).__name__}: {exc}"}, {"wall_s": round(time.perf_counter() - t0, 2)}
    # a fork cut by the wall's tick cap (``evaluate.tick_cap_for``) is ``truncated``: its result depends on speed
    truncated = sum(1 for ev in d.evaluations for o in ev.outcomes if getattr(o, "truncated", False))
    wall_hit = (any("wall" in ev.flags for ev in d.evaluations) or any("wall" in f for f in d.flags)
                or truncated > 0)
    meta = {"wall_s": round(time.perf_counter() - t0, 2), "decide_wall_s": round(float(d.wall_s), 2),
            "wall_hit": bool(wall_hit), "truncated": int(truncated)}
    if record:
        meta["record"] = _plain({k: v for k, v in d.record.items() if k not in ("wall_s", "wall_split")})
    return summarize(d), meta


def run_session(session: Path, *, ticks: int, forks: int, wall: float, record: bool = False,
                only_ticks: list[int] | None = None) -> dict[str, Any]:
    rs = _replay()
    t0 = time.perf_counter()
    chosen = pick_ticks(list(rs.recorded(session)), ticks)
    if only_ticks:
        chosen = [t for t in chosen if t in set(only_ticks)]
    out: dict[str, Any] = {"session": session.name, "forks": forks, "wall": wall, "ticks": {},
                           "meta": {"ticks": {}}}
    try:
        trace = rs.trace_of(session)
    except Exception as exc:  # noqa: BLE001
        for t in chosen:
            out["ticks"][str(t)] = {"error": f"{type(exc).__name__}: {exc}"}
        out["meta"]["wall_s"] = round(time.perf_counter() - t0, 2)
        return out
    for t in chosen:
        res, meta = gate_tick(trace, t, forks=forks, wall=wall, record=record)
        out["ticks"][str(t)] = res
        out["meta"]["ticks"][str(t)] = meta
        if meta.get("wall_hit"):
            print(f"  WARNING {session.name} t{t}: the wall cut a fork ({meta.get('truncated', 0)} truncated); the "
                  f"result depends on speed", flush=True)
    out["meta"]["wall_s"] = round(time.perf_counter() - t0, 2)
    return out


def run(label: str, sessions_root: Path, out_root: Path, *, ticks: int, forks: int, wall: float,
        only: list[str] | None = None, record: bool = False, only_ticks: list[int] | None = None) -> int:
    dest = out_root / label
    dest.mkdir(parents=True, exist_ok=True)
    sessions = sorted(p for p in sessions_root.glob("arena_*") if p.is_dir())
    if only:
        sessions = [p for p in sessions if p.name in set(only)]
    t0 = time.perf_counter()
    for s in sessions:
        res = run_session(s, ticks=ticks, forks=forks, wall=wall, record=record, only_ticks=only_ticks)
        (dest / f"{s.name}.json").write_text(json.dumps(res, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        errs = sum(1 for r in res["ticks"].values() if "error" in r)
        print(f"{s.name}: {len(res['ticks'])} ticks, {errs} errors, {res['meta']['wall_s']:.1f} s", flush=True)
    print(f"total {time.perf_counter() - t0:.1f} s, {len(sessions)} sessions -> {dest}", flush=True)
    return 0


def compare_dirs(a: Path, b: Path) -> list[tuple[str, str, str, Any, Any]]:
    """Every (session, tick, field, a, b) difference of two label directories ('-' for a missing session/tick)."""
    diffs: list[tuple[str, str, str, Any, Any]] = []
    fa = {p.stem: p for p in a.glob("*.json")}
    fb = {p.stem: p for p in b.glob("*.json")}
    for s in sorted(set(fa) | set(fb)):
        if s not in fa or s not in fb:
            diffs.append((s, "-", "session", s in fa, s in fb))
            continue
        ja = json.loads(fa[s].read_text(encoding="utf-8"))
        jb = json.loads(fb[s].read_text(encoding="utf-8"))
        for k in ("forks", "wall"):
            if ja.get(k) != jb.get(k):
                diffs.append((s, "-", k, ja.get(k), jb.get(k)))
        ta, tb = ja.get("ticks", {}), jb.get("ticks", {})
        for t in sorted(set(ta) | set(tb), key=lambda x: int(x)):
            if t not in ta or t not in tb:
                diffs.append((s, t, "tick", t in ta, t in tb))
                continue
            ra, rb = ta[t], tb[t]
            for f in sorted(set(ra) | set(rb)):
                if ra.get(f) != rb.get(f):
                    diffs.append((s, t, f, ra.get(f), rb.get(f)))
    return diffs


def compare(label_a: str, label_b: str, out_root: Path) -> int:
    a, b = out_root / label_a, out_root / label_b
    for p in (a, b):
        if not p.is_dir():
            print(f"no label directory {p}")
            return 2
    diffs = compare_dirs(a, b)
    for s, t, f, va, vb in diffs:
        print(f"DIFF {s} t{t} {f}: {json.dumps(va)} != {json.dumps(vb)}")
    print(f"{len(diffs)} differences ({label_a} vs {label_b})")
    return 1 if diffs else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--label", required=True)
    r.add_argument("--sessions-root", type=Path, default=SESSIONS_ROOT)
    r.add_argument("--out", type=Path, default=OUT_ROOT)
    r.add_argument("--ticks", type=int, default=TICKS)
    r.add_argument("--forks", type=int, default=FORKS)
    r.add_argument("--wall", type=float, default=WALL_S)
    r.add_argument("--session", action="append", default=None, help="only this session (repeatable)")
    r.add_argument("--tick", type=int, action="append", default=None,
                   help="only this one of the chosen ticks (repeatable; a diagnosis run)")
    r.add_argument("--record", action="store_true",
                   help="also keep each decision's search/1 record in the meta block (not compared; a diagnosis)")
    c = sub.add_parser("compare")
    c.add_argument("label_a")
    c.add_argument("label_b")
    c.add_argument("--out", type=Path, default=OUT_ROOT)
    a = ap.parse_args(argv)
    if a.cmd == "run":
        return run(a.label, a.sessions_root, a.out, ticks=a.ticks, forks=a.forks, wall=a.wall, only=a.session,
                   record=a.record, only_ticks=a.tick)
    return compare(a.label_a, a.label_b, a.out)


if __name__ == "__main__":
    sys.exit(main())
