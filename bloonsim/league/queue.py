"""The league's queue (``docs/league/DESIGN.md`` §5): ``queue/<UTC stamp>-<version id>.json`` (``{"id": ...}``), one
file per version waiting for or in its verdict; the oldest file is played first.

    tools/league.py submit --name N --worktree PATH [--bot tables|search] [--params FILE] [--baseline]
    tools/league.py status

``submit`` refuses a worktree with uncommitted changes to tracked files, reads its ``HEAD``, pins it: a detached
worktree of that commit at ``<main checkout>/wt/v-<version id>`` (``version.pin``: ``git worktree add --detach``,
then the engine built there), writes the version file (``worktree`` = the pinned path, ``source_worktree`` = PATH)
and the queue file. ``status`` prints the champion, the cores setting, the queue with each version's stage and rows
(and what ``run`` will do with a version that is not pinned or whose pinned worktree is missing), every version by
status with its pinned path, the last throughput run and the promotions.
"""

from __future__ import annotations

import argparse
import datetime
import json
from pathlib import Path
from typing import Any, Mapping, Sequence

from bloonsim.league import paths
from bloonsim.league import version as V


def _stamp() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


def queue_dir() -> Path:
    return paths.path(paths.QUEUE)


def queue_files() -> list[Path]:
    """The queue files, oldest first (by name: the UTC stamp leads)."""
    d = queue_dir()
    return sorted(d.glob("*.json")) if d.is_dir() else []


def pending() -> list[dict[str, Any]]:
    """The queue, oldest first: ``{id, queue_file, stamp}`` per file (a file without an id is skipped)."""
    out = []
    for f in queue_files():
        try:
            vid = json.loads(f.read_text(encoding="utf-8")).get("id")
        except (OSError, ValueError, AttributeError):
            continue
        if vid:
            out.append({"id": str(vid), "queue_file": str(f), "stamp": f.name.split("-", 1)[0]})
    return out


def queued_file(vid: str) -> Path | None:
    for q in pending():
        if q["id"] == vid:
            return Path(q["queue_file"])
    return None


def dequeue(vid: str) -> None:
    """Remove the queue file(s) of ``vid``."""
    for q in pending():
        if q["id"] == vid:
            try:
                Path(q["queue_file"]).unlink()
            except FileNotFoundError:
                pass


def submit(v: Mapping[str, Any], baseline: bool = False) -> Path:
    """Save the version (status ``queued``, ``baseline`` set) and queue it; a version already queued keeps its
    queue file (returned)."""
    v = dict(v)
    v["baseline"] = bool(baseline)
    v["status"] = "queued"
    v.setdefault("stage", None)
    v.setdefault("verdict", {})
    old = queued_file(str(v["id"]))
    if old is not None:
        # already queued: keep its place and progress, update only the baseline flag; a version file from before
        # pinning (or not queued any more) is replaced by the new, pinned one
        cur = V.load_version(str(v["id"])) if V.exists(str(v["id"])) else v
        if not V.is_pinned(cur) or cur.get("status") != "queued":
            cur = v
        cur["baseline"] = bool(baseline)
        V.save_version(cur)
        return old
    V.save_version(v)
    f = queue_dir() / f"{_stamp()}-{v['id']}.json"
    V.write_json(f, {"id": v["id"]})
    return f


# ------------------------------------------------------------------------------------------------------------------
def main_submit(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="tools/league.py submit", description="Queue a version for the league.")
    ap.add_argument("--name", required=True)
    ap.add_argument("--worktree", required=True, help="the repo root or a worktree under wt/")
    ap.add_argument("--bot", default="tables", choices=V.BOTS)
    ap.add_argument("--params", default=None, help='JSON file {"core": {...}, "runner_kw": {...}} (default {})')
    ap.add_argument("--baseline", action="store_true", help="a candidate for champion 0")
    a = ap.parse_args(list(argv) if argv is not None else None)
    try:
        wt = V.check_worktree_place(a.worktree)
    except ValueError as e:
        print(f"submit refused: {e}")
        return 2
    ch = V.git_changes(wt)
    if ch is None:
        print(f"submit refused: {wt}: git status failed")
        return 2
    if ch:
        print(f"submit refused: {wt} has uncommitted changes (commit them first):")
        for ln in ch[:20]:
            print(f"  {ln}")
        return 2
    try:
        v = V.make_version(a.name, wt, a.bot, a.params)
    except (ValueError, OSError) as e:
        print(f"submit refused: {e}")
        return 2
    if v["id"] == V.current_champion_id():
        print(f"submit refused: {v['id']} is the champion")
        return 2
    print(f"pinning {v['id']}: {V.pinned_path(v['id'])} at {v['commit'][:7]} (git worktree add --detach, then "
          "tools/build_core.py when the engine is missing) ...", flush=True)
    ok, msg = V.pin(v)
    if not ok:
        print(f"submit refused: {msg}")
        return 2
    print(f"  {msg}")
    f = submit(v, baseline=a.baseline)
    print(f"submitted {v['id']} (bot {v['bot']}, commit {v['commit'][:7]}, params {v['params_sha256'][:8]}"
          f"{', baseline' if a.baseline else ''}, parent {v['parent']})")
    print(f"  source  {v['source_worktree']}")
    print(f"  pinned  {v['worktree']}")
    print(f"  version {V.version_file(v['id'])}")
    print(f"  queue   {f}")
    return 0


def _rows_count(vid: str) -> dict[str, int]:
    d = paths.path(paths.GAMES, vid)
    out: dict[str, int] = {}
    if d.is_dir():
        for f in sorted(d.glob("*.jsonl")):
            with open(f, encoding="utf-8") as fh:
                out[f.stem] = sum(1 for ln in fh if ln.strip())
    return out


def _rows_text(vid: str) -> str:
    c = _rows_count(vid)
    return ", ".join(f"{t} {n}" for t, n in c.items()) if c else "none"


def _stage_text(v: Mapping[str, Any]) -> str:
    st = v.get("stage") or "-"
    vd = (v.get("verdict") or {}).get(st) if v.get("stage") else None
    if isinstance(vd, dict):
        bits = []
        if vd.get("pairs") is not None:
            bits.append(f"{vd['pairs']} pairs")
        if vd.get("wdl"):
            w = vd["wdl"]
            bits.append(f"W-D-L {w.get('w')}-{w.get('d')}-{w.get('l')}")
        if vd.get("sprt") and vd["sprt"].get("llr") is not None:
            s = vd["sprt"]
            bits.append(f"LLR {s['llr']:+.2f} [{s['lower']:+.2f}, {s['upper']:+.2f}]")
        if vd.get("decision"):
            bits.append(str(vd["decision"]))
        if vd.get("note"):
            bits.append(str(vd["note"]))
        return f"{st} ({'; '.join(bits)})" if bits else st
    return st


def _pin_text(v: Mapping[str, Any], queued: bool = False) -> str:
    """The version's worktree: its pinned path and state, or why it is not pinned (and, ``queued``, what ``run``
    does about it)."""
    wt = Path(str(v.get("worktree") or ""))
    if not V.is_pinned(v):
        what = "; run marks it stale and drops it from the queue" if queued else ""
        return f"NOT PINNED (worktree {wt}, submitted before versions were pinned{what})"
    if not wt.is_dir():
        return f"pinned {wt} MISSING (run rebuilds it at {str(v.get('commit'))[:7]})"
    head = V.git_head(wt)
    if head != v.get("commit"):
        return f"pinned {wt} at {str(head)[:7]}, NOT at {str(v.get('commit'))[:7]}" + (
            " (run marks it stale)" if queued else "")
    eng = "" if V.engine_built(wt) else ", engine missing (run builds it)"
    return f"pinned {wt} at {str(v.get('commit'))[:7]}{eng}"


def main_status(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="tools/league.py status", description="The league's state.")
    ap.parse_args(list(argv) if argv is not None else None)
    from bloonsim.league import runner as RN

    print(f"league: {paths.league_dir()}")
    cf = paths.path(paths.CORES)
    print(f"cores: {RN.read_cores()} ({'file ' + str(cf) if cf.is_file() else 'no cores file: cpu_count - 4'})")
    champ = RN.load_champion()
    if champ is None:
        print("champion: none (champion 0 is chosen from the queued baseline versions)")
    else:
        print(f"champion: {champ['id']} (bot {champ.get('bot')}, commit {str(champ.get('commit'))[:7]}, promoted "
              f"{champ.get('promoted_at')}, previous {champ.get('previous')}); rows {_rows_text(champ['id'])}; "
              f"{_pin_text(RN.champion_version(champ))}")
    q = pending()
    print(f"queue: {len(q)}")
    for i, e in enumerate(q, 1):
        try:
            v = V.load_version(e["id"])
        except (OSError, ValueError) as ex:
            print(f"  {i}. {e['id']}: version file unreadable ({ex})")
            continue
        print(f"  {i}. {e['id']} queued {e['stamp']} bot {v.get('bot')}{' baseline' if v.get('baseline') else ''}"
              f" status {v.get('status')} stage {_stage_text(v)}; rows {_rows_text(e['id'])}; "
              f"{_pin_text(v, queued=v.get('status') == 'queued')}")
    vs = V.all_versions()
    print(f"versions: {len(vs)}")
    for v in vs:
        src = f" (source {v['source_worktree']})" if v.get("source_worktree") else ""
        print(f"  {v['id']}: {v.get('status')} stage {_stage_text(v)} bot {v.get('bot')}; {_pin_text(v)}{src}"
              f"; rows {_rows_text(v['id'])}")
    tp = RN.load_throughput()
    if tp:
        t = tp[-1]
        print(f"throughput (last of {len(tp)}): {t.get('version')} {t.get('tier')} {t.get('games')} games on "
              f"{t.get('cores')} cores: {t.get('games_per_hour')} games/h, mean forks {t.get('mean_forks')}, mean "
              f"wall {t.get('mean_wall_s')} s; replay {(t.get('replay') or {}).get('verdict')}")
    else:
        print("throughput: none")
    hf = paths.path(paths.HISTORY)
    n = 0
    if hf.is_file():
        with open(hf, encoding="utf-8") as fh:
            n = sum(1 for ln in fh if ln.strip())
    print(f"promotions: {n}")
    return 0


__all__ = ["dequeue", "main_status", "main_submit", "pending", "queue_files", "queued_file", "submit"]
