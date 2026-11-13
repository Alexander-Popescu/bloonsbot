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
    champ = V.load_champion()
    ref, note = V.reference_league_code(champ)
    if note:
        print(note)
    if champ is not None and V.league_code_hash(V.code_root()) != ref["sha256"]:
        print(f"submit refused: the league code changed since the champion {champ['id']} was pinned; re-pin it first "
              "(tools/league.py repin --worktree PATH: a clean worktree with the champion's code merged with main)")
        return 2
    sub = V.league_code_hash(wt)
    if sub != ref["sha256"]:
        print(f"submit refused: {wt} does not contain the league's current code (its league code {sub[:12]}, the "
              f"league's {ref['sha256'][:12]} of commit {str(ref.get('commit'))[:7]}, {V.LEAGUE_CODE}): merge main "
              "into it first, commit, and submit again")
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
    pinned_sha = V.league_code_hash(v["worktree"])
    if pinned_sha != ref["sha256"]:
        print(f"submit refused: the commit {v['commit'][:7]} does not contain the league's current code (league code "
              f"{pinned_sha[:12]} at {v['worktree']}, the league's {ref['sha256'][:12]}; an uncommitted league file in "
              f"{wt}?): merge main first, commit, and submit again")
        return 2
    v["league_sha256"] = pinned_sha
    print(f"  league code {pinned_sha[:12]} = the league's ({V.LEAGUE_CODE}, commit {str(ref.get('commit'))[:7]})")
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


def _rows_text(vid: str, status: str | None = None) -> str:
    c = _rows_count(vid)
    s = ", ".join(f"{t} {n}" for t, n in c.items()) if c else "none"
    if c and status == "stale":
        s += " (not counted: the version is stale)"
    return s


def _league_text(v: Mapping[str, Any], ref: Mapping[str, Any] | None) -> str:
    sha = v.get("league_sha256")
    if not sha:
        return "league code not recorded"
    if ref is None:
        return f"league code {str(sha)[:12]}"
    return f"league code {str(sha)[:12]}" + ("" if sha == ref.get("sha256") else " DIFFERS from the league's "
                                                                                 "(run marks it stale)")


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


def _records_dataset_text() -> str:
    """[records-dataset] The pool's dataset and the records dataset (``pool.json`` ``dataset`` / ``records_dataset``)
    with their manifest hashes; the records dataset's manifest is hashed again now, so a rebuilt folder (or a changed
    ``paths.PRO_RECORDS_DATASET``) shows as CHANGED."""
    from bloonsim.league import pool as P

    try:
        pool = P.load_pool()
    except (OSError, ValueError) as e:
        return f"pool: none or unreadable ({e})"
    ds = pool.get("dataset") or {}
    head = f"pool dataset {ds.get('path')} (manifest sha256 {str(ds.get('manifest_sha256'))[:12]}); "
    rd = pool.get("records_dataset")
    now = paths.records_dataset_facts(list(pool.get("records") or ()))
    if rd is None:
        return head + (f"records dataset: not in pool.json (built before [records-dataset]); this checkout plays from "
                       f"{now['path'] or 'the pool dataset'}")
    text = head + P.records_dataset_line(pool)
    if (rd.get("path"), rd.get("manifest_sha256")) != (now["path"], now["manifest_sha256"]):
        text += (f"; CHANGED: this checkout plays from {now['path'] or 'the pool dataset'} (manifest sha256 "
                 f"{str(now['manifest_sha256'])[:12]}): rebuild the pool")
    return text


def main_status(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="tools/league.py status", description="The league's state.")
    ap.parse_args(list(argv) if argv is not None else None)
    from bloonsim.league import runner as RN
    from bloonsim.league import scoring as SC

    print(f"league: {paths.league_dir()}")
    cf = paths.path(paths.CORES)
    print(f"cores: {RN.read_cores()} ({'file ' + str(cf) if cf.is_file() else 'no cores file: cpu_count - 4'})")
    ref = V.load_league_code()
    own = V.league_code_hash(V.code_root())
    if ref is None:
        print(f"league code: no {V.LEAGUE_CODE} yet (written by the first submit or run); this checkout's {own[:12]}")
    else:
        print(f"league code: {ref['sha256'][:12]} ({V.LEAGUE_CODE}: {ref.get('source')}, commit "
              f"{str(ref.get('commit'))[:7]}); this checkout ({V.code_root()}) "
              + ("the same" if own == ref["sha256"] else f"{own[:12]}: DIFFERS (the league code changed)"))
    print("validity: " + SC.validity_text())
    print(_records_dataset_text())
    champ = RN.load_champion()
    if champ is None:
        print("champion: none (champion 0 is chosen from the queued baseline versions)")
    else:
        manual = (f" MANUAL CROWN by hand, not by the league's rule ({champ.get('reason')})"
                  if champ.get("manual") else "")
        print(f"champion: {champ['id']}{manual} (bot {champ.get('bot')}, commit {str(champ.get('commit'))[:7]}, "
              f"promoted {champ.get('promoted_at')}, previous {champ.get('previous')}); rows {_rows_text(champ['id'])}"
              f"; {_pin_text(RN.champion_version(champ))}")
    q = pending()
    print(f"queue: {len(q)}")
    for i, e in enumerate(q, 1):
        try:
            v = V.load_version(e["id"])
        except (OSError, ValueError) as ex:
            print(f"  {i}. {e['id']}: version file unreadable ({ex})")
            continue
        print(f"  {i}. {e['id']} queued {e['stamp']} bot {v.get('bot')}{' baseline' if v.get('baseline') else ''}"
              f" status {v.get('status')} stage {_stage_text(v)}; rows {_rows_text(e['id'], v.get('status'))}; "
              f"{_pin_text(v, queued=v.get('status') == 'queued')}; {_league_text(v, ref)}")
    vs = V.all_versions()
    print(f"versions: {len(vs)}")
    for v in vs:
        src = f" (source {v['source_worktree']})" if v.get("source_worktree") else ""
        print(f"  {v['id']}: {v.get('status')} stage {_stage_text(v)} bot {v.get('bot')}; {_pin_text(v)}{src}"
              f"; rows {_rows_text(v['id'], v.get('status'))}")
    tp = RN.load_throughput()
    if tp:
        t = tp[-1]
        print(f"throughput (last of {len(tp)}): {t.get('version')} {t.get('tier')} {t.get('games')} games on "
              f"{t.get('cores')} cores: {t.get('games_per_hour')} games/h, mean forks {t.get('mean_forks')}, mean "
              f"wall {t.get('mean_wall_s')} s; replay {(t.get('replay') or {}).get('verdict')}")
    else:
        print("throughput: none")
    hist = _history()
    print(f"promotions: {len(hist)}")
    for k, h in enumerate(hist):
        what = "MANUAL CROWN" if h.get("manual") else "re-pin" if h.get("repin") else "promotion"
        print(f"  {k}. {h.get('id')} {what} at {h.get('promoted_at') or h.get('repinned_at')} (previous "
              f"{h.get('previous')})")
    return 0


def _history() -> list[dict[str, Any]]:
    hf = paths.path(paths.HISTORY)
    out: list[dict[str, Any]] = []
    if hf.is_file():
        for ln in hf.read_text(encoding="utf-8").splitlines():
            try:
                x = json.loads(ln)
            except ValueError:
                continue
            if isinstance(x, dict):
                out.append(x)
    return out


def _write_history(lines: Sequence[Mapping[str, Any]]) -> None:
    hf = paths.path(paths.HISTORY)
    tmp = hf.with_name(hf.name + ".tmp")
    tmp.write_text("".join(json.dumps(dict(h), sort_keys=True, separators=(",", ":")) + "\n" for h in lines),
                   encoding="utf-8")
    tmp.replace(hf)


def _append_history(line: Mapping[str, Any]) -> None:
    hf = paths.path(paths.HISTORY)
    hf.parent.mkdir(parents=True, exist_ok=True)
    with open(hf, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(dict(line), sort_keys=True, separators=(",", ":")) + "\n")


def main_repin(argv: Sequence[str] | None = None) -> int:
    """``tools/league.py repin --worktree PATH``: the champion again, at the commit of PATH (a clean worktree that
    carries the champion's decision code and the league's current code): the same name, bot and params, a new commit
    and so a new version id, pinned at ``wt/v-<new id>``; ``champion.json`` and ``league_code.json`` point at it, a
    ``history.jsonl`` line marked ``"repin": true`` is added, the old version is ``retired`` and keeps its rows under
    its own id (the new id has none: the runner plays the champion's rows again as they are needed)."""
    ap = argparse.ArgumentParser(prog="tools/league.py repin", description="Re-pin the champion at a new commit.")
    ap.add_argument("--worktree", required=True, help="a clean worktree under wt/ (or the repo root)")
    a = ap.parse_args(list(argv) if argv is not None else None)
    champ = V.load_champion()
    if champ is None:
        print("repin refused: no champion (champion.json)")
        return 2
    try:
        wt = V.check_worktree_place(a.worktree)
    except ValueError as e:
        print(f"repin refused: {e}")
        return 2
    ch = V.git_changes(wt)
    if ch is None or ch:
        print(f"repin refused: {wt} " + ("git status failed" if ch is None else "has uncommitted changes"))
        return 2
    own = V.league_code_hash(V.code_root())
    sub = V.league_code_hash(wt)
    if sub != own:
        print(f"repin refused: {wt} carries league code {sub[:12]}, this command runs {own[:12]} "
              f"({V.code_root()}): the champion must be re-pinned at a commit with the league code the runner runs")
        return 2
    try:
        cv = V.load_version(str(champ["id"]))
    except (OSError, ValueError):
        cv = {**dict(champ), "status": "champion", "name": str(champ["id"]).rsplit("-", 2)[0]}
    commit = V.git_head(wt)
    if commit is None:
        print(f"repin refused: {wt}: git rev-parse HEAD failed")
        return 2
    if commit == cv.get("commit"):
        V.save_league_code(sub, str(cv.get("worktree") or wt), "champion")
        print(f"repin: the champion {cv['id']} is already at {commit[:7]}; league_code.json recorded ({sub[:12]})")
        return 0
    name = str(cv.get("name") or str(cv["id"]).rsplit("-", 2)[0])
    psha = str(cv.get("params_sha256") or V.params_sha256(cv.get("params") or {}))
    nv = {**dict(cv), "id": V.version_id(name, commit, psha), "name": name, "commit": commit, "worktree": str(wt),
          "source_worktree": str(wt), "parent": cv["id"], "repinned_from": cv["id"], "status": "champion",
          "league_sha256": sub}
    if isinstance(nv.get("manual_crown"), dict):  # a manual champion stays one (crown --remove queues the new id)
        nv["manual_crown"] = {**nv["manual_crown"], "queue_file": None}
    print(f"repin {cv['id']} -> {nv['id']}: pinning {V.pinned_path(nv['id'])} at {commit[:7]} ...", flush=True)
    ok, msg = V.pin(nv)
    if not ok:
        print(f"repin refused: {msg}")
        return 2
    print(f"  {msg}")
    pinned = V.league_code_hash(nv["worktree"])
    if pinned != own:
        print(f"repin refused: the commit {commit[:7]} carries league code {pinned[:12]}, not {own[:12]}")
        return 2
    V.save_version(nv)
    old = dict(cv)
    old["status"] = "retired"
    old["verdict"] = {**(old.get("verdict") or {}), "retired": {"note": f"re-pinned as {nv['id']}",
                                                                "at": champ.get("promoted_at")}}
    if V.exists(str(old["id"])):
        V.save_version(old)
    import datetime

    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    nc = {**dict(champ), "id": nv["id"], "commit": commit, "worktree": nv["worktree"], "previous": cv["id"],
          "repinned_from": cv["id"], "repinned_at": now, "league_sha256": pinned}
    V.write_json(paths.path(paths.CHAMPION), nc)
    _append_history({**nc, "repin": True})
    rec = V.save_league_code(pinned, nv["worktree"], "champion")
    print(f"champion re-pinned: {nv['id']} (from {cv['id']}, whose rows stay under its id); league code "
          f"{rec['sha256'][:12]} at {commit[:7]}; the runner plays the champion's rows again as they are needed")
    return 0


def main_crown(argv: Sequence[str] | None = None) -> int:
    """``tools/league.py crown --version ID --reason TEXT`` / ``crown --remove``: name a champion by hand, for a check
    only (``champion.json`` and a ``history.jsonl`` line marked ``"manual": true``; ``status`` and the report show it as
    a manual crown), and take it back. ``--remove`` deletes ``champion.json`` (only a manual one), removes the manual
    lines from ``history.jsonl``, restores the version's status, stage and queue file, and clears the verdicts that
    queued challengers got against the manual champion (they are judged again against champion 0)."""
    from bloonsim.league import verdict as VD

    ap = argparse.ArgumentParser(prog="tools/league.py crown", description="Name or remove a manual champion.")
    ap.add_argument("--version", default=None)
    ap.add_argument("--reason", default=None)
    ap.add_argument("--remove", action="store_true")
    a = ap.parse_args(list(argv) if argv is not None else None)
    champ = V.load_champion()
    if a.remove:
        if champ is None:
            print("crown --remove: no champion.json; nothing to remove")
            return 0
        if not champ.get("manual"):
            print(f"crown --remove refused: the champion {champ['id']} was named by the league, not by hand")
            return 2
        cid = str(champ["id"])
        paths.path(paths.CHAMPION).unlink()
        hist = _history()
        keep = [h for h in hist if not h.get("manual")]
        _write_history(keep)
        print(f"removed the manual crown of {cid}: champion.json deleted; {len(hist) - len(keep)} manual line(s) "
              f"removed from history.jsonl ({len(keep)} left)")
        if V.exists(cid):
            v = V.load_version(cid)
            mc = v.pop("manual_crown", None) or {}
            v["status"] = mc.get("status_before") or "queued"
            v["stage"] = mc.get("stage_before")
            V.save_version(v)
            qf = mc.get("queue_file")
            if v["status"] == "queued" and queued_file(cid) is None:
                f = queue_dir() / (qf or f"{_stamp()}-{cid}.json")
                V.write_json(f, {"id": cid})
                print(f"  {cid}: status {v['status']}, stage {v['stage']}, queue file {f.name} restored")
            else:
                print(f"  {cid}: status {v['status']}, stage {v['stage']}")
        for e in pending():
            try:
                v = V.load_version(e["id"])
            except (OSError, ValueError):
                continue
            vd = v.get("verdict") or {}
            judged = [s for s, x in vd.items() if isinstance(x, dict) and x.get("champion") == cid]
            if judged:
                v["verdict"] = {s: x for s, x in vd.items() if s not in judged}
                v["stage"] = None
                V.save_version(v)
                print(f"  {v['id']}: verdicts against the manual champion cleared ({', '.join(judged)}); stage reset")
        return 0
    if not a.version or not a.reason:
        print("crown: --version ID and --reason TEXT (or --remove)")
        return 2
    if champ is not None:
        print(f"crown refused: a champion exists ({champ['id']}{', manual' if champ.get('manual') else ''}); "
              "crown --remove first")
        return 2
    try:
        v = V.load_version(a.version)
    except (OSError, ValueError) as e:
        print(f"crown refused: {e}")
        return 2
    why = V.worktree_ok(v)
    if why is not None:
        print(f"crown refused: {v['id']}: {why}")
        return 2
    qf = queued_file(v["id"])
    v["manual_crown"] = {"reason": a.reason, "status_before": v.get("status"), "stage_before": v.get("stage"),
                         "queue_file": qf.name if qf is not None else None}
    V.save_version(v)
    dequeue(v["id"])
    verdict = {"stage": "manual", "decision": "pass", "manual": True, "note": f"MANUAL CROWN: {a.reason}"}
    c = VD.promote(V.load_version(v["id"]), verdict, manual=True, reason=a.reason)
    print(f"MANUAL CROWN: {c['id']} is the champion by hand ({a.reason}); champion.json and history.jsonl marked "
          "\"manual\": true; undo with tools/league.py crown --remove")
    return 0


__all__ = ["dequeue", "main_crown", "main_repin", "main_status", "main_submit", "pending", "queue_files",
           "queued_file", "submit"]
