"""The league's run loop and throughput measurement (``docs/league/DESIGN.md`` §4, §5, §6).

    tools/league.py run [--cores N] [--once]
    tools/league.py throughput --tier fast --games 8 --cores 8 [--version ID]

**Run.** All state is on disk (``champion.json``, ``queue/``, ``versions/``, ``games/``); the loop is:

1. read the cores (:func:`read_cores`); at 0 sleep 30 s;
2. no champion: every queued baseline version plays the first ``verdict.BASELINE_REACTING`` (24) reacting and the
   first ``verdict.BASELINE_SURVIVAL`` (16) survival fast fixtures of the schedule, 8 fixtures a batch, plus their
   confirm games; when all are played ``verdict.baseline_choice`` names champion 0 (on final scores when wins are
   trusted, else on survival scores) and every baseline leaves the queue;
3. else the oldest queue file: its stages run in order position, fast, full, scorecard (``verdict.py``). A paired
   stage's fixtures are the schedule in order up to its ``cap`` fixtures of the test kind (reacting when wins are
   trusted, with the survival fixtures between them; else survival only). Per batch it plays the next 8 of them where
   the champion or the challenger has no row at that tier (only survival fixtures when the verdict waits for the
   survival gate), then the confirm games, then computes the verdict; on a decision the version file is updated and
   on a failure (or the last stage's pass) the queue file is removed;
4. empty queue: the champion's fast rows are extended along the schedule, 8 fixtures at a time.

**League code** (``version.py``): before each step the code this runner runs from is hashed; a queued version that
carries other league code becomes ``stale``; with a champion whose league code differs, the runner says so and waits
for ``tools/league.py repin --worktree PATH``. ``--max-games N`` bounds a run: it stops once N games have finished,
stopping the games still in flight (no row: the next run plays them); ``--max-games 0`` shows one step and plays
nothing. With a manual crown (``tools/league.py crown``) every step says so, and queued baselines wait.

Each game is its own process, ``python3 -P -s <main>/tools/venv_run.py <version worktree> tools/league.py game --fid
FID --version ID --tier TIER`` with ``PYTHONHASHSEED=0`` (``version.game_cmd`` / ``game_env``; the interpreter
running the runner), started in its own process group, ``slots =
cores // TIERS[tier]["workers"]`` at a time; the game appends its own row. A game over its timeout (fast 20 min, full
60 min) is killed with its group and the runner writes a crash row; a process that exits without a row also gets a
crash row. A fixture with a row is never replayed, so a restart loses only the games in flight.

**Confirm games** (``docs/league/DESIGN_OPPONENT.md`` §2.5, §4 "§5 runner"). A reacting row for which
``scoring.needs_confirm`` holds (he died in one of the seat's trusted ``win_bands``) and that has no confirm row yet
is played once more, same fixture and seed, with ``--opp-kind pro_strongest`` into
``games/<version>/<tier>.confirm.jsonl``; the verdict waits for it. Every score comes from ``scoring.py`` through
``verdict.Context``.

**Versions run from their pinned worktree** (``version.py``): before each batch a version about to play is checked;
a pinned worktree that went missing (or lost its engine) is rebuilt (``version.ensure_pinned``); then
``version.worktree_ok``: a challenger or baseline that is not pinned (a version file from before pinning), or whose
pinned worktree moved or has uncommitted changes, becomes ``stale`` and leaves the queue; a champion that fails it
cannot play its missing rows, and the runner waits (it says so each cycle). Three crash rows in a version's first
three games: ``broken``, dropped. ``--once``: one step, its batch cut to one game. The run process calls
``os.nice(15)`` once; the game processes inherit it.

**Cores** (``game_data/league/cores``, read before every batch): one integer; absent: ``os.cpu_count() - 4``; ``0``
pauses the league (a live match). ``--cores N`` caps it (the file's value still applies when smaller, so 0 still
pauses).

**Throughput.** Plays the first N fixtures of the schedule with the champion (or ``--version ID``; with no champion,
the oldest queued version) into ``throughput/<stamp>-<id>-<tier>/games.jsonl`` (outside ``games/``: these rows never
count toward a verdict), then the first fixture once more into ``replay.jsonl`` and compares the two digests
(``REPLAY MISMATCH`` on a difference). Prints and appends to ``throughput.json`` (a JSON list): games per hour (the N
games over the wall time of their batch), mean forks and mean wall per game, the replay check. Wall times are
information only; nothing else here reads the clock.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import signal
import subprocess
import time
from pathlib import Path
from typing import Any, Mapping, Sequence

from bloonsim.league import paths
from bloonsim.league import pool as P
from bloonsim.league import queue as Q
from bloonsim.league import row as R
from bloonsim.league import scoring as SC
from bloonsim.league import verdict as VD
from bloonsim.league import version as V

#: champion 0: every baseline plays this many first fast fixtures (24 reacting, 16 survival)
BASELINE_FIXTURES = VD.BASELINE_REACTING + VD.BASELINE_SURVIVAL
#: fixtures per batch
BATCH = VD.BATCH
#: a game over this many seconds is killed and gets a crash row
TIMEOUT_S = {"fast": 20 * 60, "full": 60 * 60}
#: sleep while paused (cores 0) or idle
IDLE_SLEEP_S = 30.0
#: the runner polls its games this often
POLL_S = 1.0
#: cores held back from the league when there is no cores file
CORES_RESERVED = 4
#: the run process's niceness increment
NICE = 15
THROUGHPUT_FILE = "throughput.json"
THROUGHPUT_DIR = "throughput"
#: the tail of a game process's output kept in a runner-written crash row
OUT_TAIL = 600


def _say(msg: str) -> None:
    print(msg, flush=True)


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _safe(s: Any) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", str(s))


def _nice() -> None:
    try:
        os.nice(NICE)
    except OSError:
        pass


# ------------------------------------------------------------------------------------------------------------------
# state on disk
# ------------------------------------------------------------------------------------------------------------------
def read_cores(override: int | None = None) -> int:
    """The cores the league may use (module docstring)."""
    f = paths.path(paths.CORES)
    file_val: int | None = None
    if f.is_file():
        try:
            file_val = max(0, int(f.read_text(encoding="utf-8").strip()))
        except (OSError, ValueError):
            file_val = None
    if override is not None:
        o = max(0, int(override))
        return min(o, file_val) if file_val is not None else o
    if file_val is not None:
        return file_val
    return max(1, (os.cpu_count() or 1) - CORES_RESERVED)


def load_champion() -> dict[str, Any] | None:
    return V.load_champion()


def champion_version(champ: Mapping[str, Any]) -> dict[str, Any]:
    """The champion's version file, else the champion record itself (it carries the same fields)."""
    try:
        return V.load_version(str(champ["id"]))
    except (OSError, ValueError):
        return {**dict(champ), "status": "champion"}


def load_throughput() -> list[dict[str, Any]]:
    f = paths.path(THROUGHPUT_FILE)
    if not f.is_file():
        return []
    try:
        x = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return x if isinstance(x, list) else []


def games_file(vid: str, tier: str) -> Path:
    return paths.path(paths.GAMES, str(vid), f"{tier}.jsonl")


def rows_of(vid: str, tier: str) -> list[dict[str, Any]]:
    return R.read_rows(games_file(vid, tier))


def confirm_file(vid: str, tier: str) -> Path:
    """``games/<version>/<tier>.confirm.jsonl``: the confirm games (``--opp-kind pro_strongest``)."""
    return paths.path(paths.GAMES, str(vid), f"{tier}.confirm.jsonl")


def confirm_rows_of(vid: str, tier: str) -> list[dict[str, Any]]:
    return R.read_rows(confirm_file(vid, tier))


def have(vid: str, tier: str) -> set[str]:
    """The fixture ids with a row of ``vid`` at ``tier``."""
    return {k[0] for k in VD.by_key(rows_of(vid, tier), tier)}


def schedule_fids() -> list[str]:
    return [str(f["fid"]) for f in P.schedule(P.load_pool())]


def _workers(tier: str) -> int:
    from bloonsim.league.bots import TIERS

    return int(TIERS[tier]["workers"])


# ------------------------------------------------------------------------------------------------------------------
# games as processes
# ------------------------------------------------------------------------------------------------------------------
class _Running:
    def __init__(self, job: Mapping[str, Any], proc: subprocess.Popen, out_log: Path, fh: Any, out: Path) -> None:
        self.job = job
        self.proc = proc
        self.out_log = out_log
        self.fh = fh
        self.out = out
        self.t0 = time.monotonic()


def _start(job: Mapping[str, Any]) -> _Running:
    v, fid, tier = job["version"], str(job["fid"]), str(job["tier"])
    out = Path(job["out"]) if job.get("out") else games_file(v["id"], tier)
    args = ["tools/league.py", "game", "--fid", fid, "--version", str(v["id"]), "--tier", tier]
    if job.get("out"):
        args += ["--out", str(out)]
        if Path(out).parent == games_file(v["id"], tier).parent:
            # a confirm game writes under games/<version>/: its decision log goes under logs/<version>, not there
            args += ["--log-dir", str(paths.path(paths.LOGS, str(v["id"])))]
    if job.get("opp_kind"):
        args += ["--opp-kind", str(job["opp_kind"])]
    cmd = V.game_cmd(v["worktree"], *args)
    extra = f"__{job['opp_kind']}" if job.get("opp_kind") else ""
    log = paths.path(paths.LOGS, "runner", f"{_safe(v['id'])}__{_safe(fid)}__{tier}{extra}.out")
    log.parent.mkdir(parents=True, exist_ok=True)
    fh = open(log, "wb")
    proc = subprocess.Popen(cmd, stdout=fh, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                            start_new_session=True, env=V.game_env())
    return _Running(job, proc, log, fh, out)


def _kill(r: _Running) -> None:
    try:
        os.killpg(r.proc.pid, signal.SIGKILL)
    except (OSError, ProcessLookupError):
        try:
            r.proc.kill()
        except OSError:
            pass
    try:
        r.proc.wait(timeout=30)
    except subprocess.TimeoutExpired:
        pass


def _tail(p: Path, n: int) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")[-n:]
    except OSError:
        return ""


def _fixture_stub(fid: str) -> dict[str, Any]:
    try:
        f = P.fixture(P.load_pool(), fid)
        return {"fid": f["fid"], "seat": f.get("seat"), "seed": f.get("seed"), "opp_kind": f.get("opp_kind")}
    except (KeyError, OSError, ValueError):
        return {"fid": fid, "seat": SC.seat_of(fid), "seed": None, "opp_kind": SC.fixture_kind(fid)}


def _finish(r: _Running, rc: Any) -> dict[str, Any] | None:
    try:
        r.fh.close()
    except OSError:
        pass
    v, fid, tier = r.job["version"], str(r.job["fid"]), str(r.job["tier"])
    row = VD.by_key(R.read_rows(r.out), tier).get((fid, tier))
    wrote = False
    if row is None:
        if rc == "timeout":
            crash = f"Timeout: the game ran over {TIMEOUT_S[tier]} s and was stopped by the runner"
        else:
            crash = f"GameProcessError: the game process exited with code {rc} and wrote no row"
        crash += "\n" + _tail(r.out_log, OUT_TAIL)
        stub = _fixture_stub(fid)
        row = R.build_row(version=v, fixture=stub, tier=tier, wall_s=time.monotonic() - r.t0, crash=crash)
        # the crash row carries the kind of game that crashed (a confirm game: pro_strongest)
        row["opp_kind"] = r.job.get("opp_kind") or stub.get("opp_kind") or row.get("opp_kind")
        try:
            R.append_row(r.out, row)
            wrote = True
        except OSError as e:
            _say(f"  could not write the crash row of {fid} to {r.out}: {e}")
    lives = row.get("lives") or [None, None]
    kind = r.job.get("opp_kind") or SC.fixture_kind(fid)
    _say(f"  {v['id']} {tier} {fid} [{kind}]: {row.get('result')} ({row.get('reason')}) round "
         f"{row.get('end_round')} lives {lives[0]}-{lives[1]} forks {row.get('forks')} wall {row.get('wall_s')} s"
         + (" [runner crash row]" if wrote else "")
         + (f" crash: {str(row.get('crash')).splitlines()[0][:160]}" if row.get("crash") else ""))
    if not wrote and not row.get("crash"):
        try:
            r.out_log.unlink()
        except OSError:
            pass
    return row


class _Cap:
    """``run --max-games N``: the games this run may still finish (None: no bound)."""

    left: int | None = None
    total: int | None = None

    @classmethod
    def reached(cls) -> bool:
        return cls.left is not None and cls.left <= 0


def play(jobs: Sequence[Mapping[str, Any]], cores: int) -> list[dict[str, Any]]:
    """Run ``jobs`` (``{version, fid, tier, out?}``, all of one tier) as game processes, ``cores //
    TIERS[tier]["workers"]`` at a time; returns their rows in finishing order. Under ``--max-games`` (:class:`_Cap`)
    the batch stops when the bound is reached: games still running are stopped and leave no row (the next run plays
    them again), games not started are not started."""
    if not jobs:
        return []
    tier = str(jobs[0]["tier"])
    slots = max(1, int(cores) // _workers(tier))
    todo = list(jobs)
    running: list[_Running] = []
    rows: list[dict[str, Any]] = []
    if _Cap.reached():
        _say(f"--max-games {_Cap.total} reached: {len(jobs)} {tier} game(s) not started")
        return []
    _say(f"batch: {len(jobs)} {tier} game(s), {slots} at a time ({cores} cores)")
    try:
        while todo or running:
            while todo and len(running) < slots:
                running.append(_start(todo.pop(0)))
            time.sleep(POLL_S)
            for r in list(running):
                rc: Any = r.proc.poll()
                if rc is None and time.monotonic() - r.t0 > TIMEOUT_S.get(tier, TIMEOUT_S["full"]):
                    _kill(r)
                    rc = "timeout"
                if rc is None:
                    continue
                running.remove(r)
                row = _finish(r, rc)
                if row is not None:
                    rows.append(row)
                if _Cap.left is not None:
                    _Cap.left -= 1
            if _Cap.reached() and (running or todo):
                inflight = ", ".join(f"{r.job['version']['id']} {r.job['fid']}"
                                     + (f" [{r.job['opp_kind']}]" if r.job.get("opp_kind") else "") for r in running)
                _say(f"--max-games {_Cap.total} reached mid-batch: {len(running)} game(s) in flight stopped without "
                     f"a row ({inflight or '-'}), {len(todo)} not started; the next run plays them")
                break
    finally:
        for r in running:
            _kill(r)
            try:
                r.fh.close()
            except OSError:
                pass
    return rows


# ------------------------------------------------------------------------------------------------------------------
# the loop's steps
# ------------------------------------------------------------------------------------------------------------------
def _rebuild_pinned(v: dict[str, Any]) -> str | None:
    """A pinned version whose worktree went missing (or lost its engine) is rebuilt (``version.ensure_pinned``);
    None when it is usable or not pinned (``worktree_ok`` then names why), else why the rebuild failed."""
    if not V.is_pinned(v):
        return None
    wt = Path(str(v["worktree"]))
    if wt.is_dir() and V.engine_built(wt):
        return None
    _say(f"{v['id']}: pinned worktree {wt} missing or without its engine: rebuilding it at "
         f"{str(v.get('commit'))[:7]} ...")
    ok, msg = V.ensure_pinned(v)
    _say(f"{v['id']}: {msg}")
    return None if ok else f"its pinned worktree could not be rebuilt: {msg}"


def _stale_or_broken(v: dict[str, Any]) -> bool:
    """Drop a queued version that is not pinned, or whose pinned worktree moved or cannot be rebuilt (``stale``),
    or that crashed in its first three games (``broken``); True when dropped."""
    why = _rebuild_pinned(v) or V.worktree_ok(v)
    status = None
    if why is not None:
        status = "stale"
    else:
        first = rows_of(v["id"], "fast")[:3]
        if len(first) == 3 and all(r.get("crash") for r in first):
            status, why = "broken", "crash rows in its first three games"
    if status is None:
        return False
    _mark(v, status, str(why))
    return True


def _mark(v: dict[str, Any], status: str, why: str) -> None:
    """Set ``status`` (with the reason in ``verdict[status]``) and remove the version from the queue."""
    v["status"] = status
    v["verdict"] = {**(v.get("verdict") or {}), status: {"note": why, "at": _now()}}
    V.save_version(v)
    Q.dequeue(v["id"])
    _say(f"{v['id']}: {status} ({why}); removed from the queue")


def _drop_unpinned() -> int:
    """Queued versions that are not pinned (version files from before pinning) become ``stale`` and leave the
    queue; returns how many."""
    n = 0
    for _q, v in _queued_versions():
        if not V.is_pinned(v):
            _mark(v, "stale", str(V.worktree_ok(v)))
            n += 1
    return n


def _batch(fids: Sequence[str], want: Sequence[dict[str, Any]], tier: str) -> list[dict[str, Any]]:
    """Jobs of the first :data:`BATCH` fixtures of ``fids`` where a version of ``want`` has no row at ``tier``."""
    has = {v["id"]: have(v["id"], tier) for v in want}
    jobs: list[dict[str, Any]] = []
    n = 0
    for fid in fids:
        miss = [v for v in want if fid not in has[v["id"]]]
        if not miss:
            continue
        jobs += [{"version": v, "fid": fid, "tier": tier} for v in miss]
        n += 1
        if n >= BATCH:
            break
    return jobs


def _of_kind(fids: Sequence[str], kind: str) -> list[str]:
    return [f for f in fids if SC.fixture_kind(f) == kind]


def _stage_fixtures(sched: Sequence[str], cap: int, kind: str) -> list[str]:
    """A paired stage's fixtures: the schedule in order until ``cap`` fixtures of ``kind`` (the test kind); with
    ``kind`` reacting the survival fixtures between them are kept (the survival gate's), with ``kind`` survival only
    survival fixtures."""
    out: list[str] = []
    n = 0
    for f in sched:
        k = SC.fixture_kind(f)
        if kind == SC.RECORDED and k != SC.RECORDED:
            continue
        out.append(f)
        if k == kind:
            n += 1
            if n >= cap:
                break
    return out


def _confirm_jobs(versions: Sequence[dict[str, Any]], fids: Sequence[str], tier: str,
                  ctx: VD.Context) -> list[dict[str, Any]]:
    """Confirm games still to play: reacting rows of ``fids`` with ``scoring.needs_confirm`` and no confirm row."""
    fset = set(fids)
    jobs: list[dict[str, Any]] = []
    for v in versions:
        rows = VD.by_key(rows_of(v["id"], tier), tier)
        done = VD.by_key(confirm_rows_of(v["id"], tier), tier)
        for (fid, t), row in rows.items():
            if fid in fset and (fid, t) not in done and SC.needs_confirm(row, ctx.seat(row)):
                jobs.append({"version": v, "fid": fid, "tier": tier, "out": confirm_file(v["id"], tier),
                             "opp_kind": SC.STRONGEST})
    jobs.sort(key=lambda j: (fids.index(j["fid"]) if j["fid"] in fset else 1 << 30, j["version"]["id"]))
    return jobs


def _play_confirms(versions: Sequence[dict[str, Any]], fids: Sequence[str], tier: str, cores: int, once: bool,
                   ctx: VD.Context, champ_id: str | None = None) -> int:
    """Play the confirm games of :func:`_confirm_jobs` (the champion's only while its worktree is playable);
    returns how many were played."""
    jobs = _confirm_jobs(versions, fids, tier, ctx)
    if champ_id is not None and any(j["version"]["id"] == champ_id for j in jobs):
        cv = next(j["version"] for j in jobs if j["version"]["id"] == champ_id)
        if not _champion_playable(cv):
            jobs = [j for j in jobs if j["version"]["id"] != champ_id]
    if not jobs:
        return 0
    if once:
        jobs = jobs[:1]
    _say(f"confirm games: {len(jobs)} kill(s) in a trusted band played again against {SC.STRONGEST}")
    play(jobs, cores)
    return len(jobs)


def _queued_versions() -> list[tuple[dict[str, Any], dict[str, Any]]]:
    out = []
    for q in Q.pending():
        try:
            v = V.load_version(q["id"])
        except (OSError, ValueError) as e:
            _say(f"queue file {q['queue_file']}: {e}; removed")
            Q.dequeue(q["id"])
            continue
        if v.get("status") != "queued":
            _say(f"{v['id']}: status {v.get('status')}, not queued; removed from the queue")
            Q.dequeue(q["id"])
            continue
        out.append((q, v))
    return out


def baseline_fixtures(sched: Sequence[str]) -> tuple[list[str], list[str], list[str]]:
    """(the baseline fixtures in schedule order, their reacting ones, their survival ones): the first
    ``verdict.BASELINE_REACTING`` reacting and ``verdict.BASELINE_SURVIVAL`` survival fixtures."""
    rx = _of_kind(sched, SC.REACTING)[: VD.BASELINE_REACTING]
    sx = _of_kind(sched, SC.RECORDED)[: VD.BASELINE_SURVIVAL]
    keep = set(rx) | set(sx)
    return [f for f in sched if f in keep], rx, sx


def baseline_progress(bases: Sequence[Mapping[str, Any]], sched: Sequence[str], ctx: VD.Context) -> list[str]:
    """Lines: per baseline its rows on the champion-0 fixtures by kind, the kills waiting for a confirm game, and the
    provisional scores (``verdict.baseline_choice`` on the rows so far, a missing row scoring 0)."""
    fx, rx, sx = baseline_fixtures(sched)
    out = []
    if not bases:
        return ["champion 0: no baseline version queued"]
    done = True
    for v in bases:
        h = have(v["id"], "fast")
        nr, ns = sum(1 for f in rx if f in h), sum(1 for f in sx if f in h)
        pend = len(_confirm_jobs([v], fx, "fast", ctx))
        done = done and nr == len(rx) and ns == len(sx) and not pend
        out.append(f"champion 0: {v['id']} has {nr} of {len(rx)} reacting and {ns} of {len(sx)} survival rows; "
                   f"{pend} kill(s) wait for a confirm game")
    order = {q["id"]: i for i, q in enumerate(Q.pending())}
    win, vd = VD.baseline_choice(bases, {v["id"]: rows_of(v["id"], "fast") for v in bases},
                                 {v["id"]: confirm_rows_of(v["id"], "fast") for v in bases}, rx, sx, order, ctx)
    what = "final" if ctx.wins_trusted else "survival"
    out.append(f"champion 0 {'would be' if done else 'NOT named yet (rows missing); provisional leader'} {win['id']} "
               f"on {what} scores {vd['scores']} (final {vd['final_scores']}; survival {vd['survival_scores']}): "
               f"{vd['note']}")
    return out


def _baseline_step(sched: Sequence[str], cores: int, once: bool, ctx: VD.Context) -> str:
    qv = _queued_versions()
    bases = [v for _q, v in qv if v.get("baseline")]
    bases = [v for v in bases if not _stale_or_broken(v)]
    for _q, v in qv:
        if not v.get("baseline"):
            _say(f"{v['id']}: waits: no champion yet, nothing to pair it with (champion 0 is named from the queued "
                 "baselines first)")
    if not bases:
        _say("no champion and no baseline version queued: nothing to play (tools/league.py submit --baseline)")
        return "idle"
    fx, rx, sx = baseline_fixtures(sched)
    for v in bases:
        if v.get("stage") != "baseline":
            v["stage"] = "baseline"
            V.save_version(v)
    for line in baseline_progress(bases, sched, ctx):
        _say(line)
    # kills first: the choice waits for their confirm games
    if _play_confirms(bases, fx, "fast", cores, once, ctx):
        return "played"
    jobs = _batch(fx, bases, "fast")
    if jobs:
        if once:
            jobs = jobs[:1]
        _say(f"champion 0: {len(bases)} baseline version(s) on the first {len(rx)} reacting and {len(sx)} survival "
             f"fast fixtures")
        play(jobs, cores)
        if not once:
            _play_confirms(bases, fx, "fast", cores, once, ctx)
        for v in bases:
            _stale_or_broken(V.load_version(v["id"]))
        return "played"
    order = {q["id"]: i for i, q in enumerate(Q.pending())}
    win, verdict = VD.baseline_choice(bases, {v["id"]: rows_of(v["id"], "fast") for v in bases},
                                      {v["id"]: confirm_rows_of(v["id"], "fast") for v in bases}, rx, sx, order, ctx)
    scores = verdict["scores"]
    for v in bases:
        v = V.load_version(v["id"])
        v["verdict"] = {**(v.get("verdict") or {}), "baseline": verdict}
        if v["id"] != win["id"]:
            v["status"] = "not_chosen"
        V.save_version(v)
        Q.dequeue(v["id"])
    champ = VD.promote(V.load_version(win["id"]), verdict)
    _say(f"champion 0: {champ['id']} (scores {scores})")
    return "decided"


def _champion_playable(champ_v: Mapping[str, Any]) -> bool:
    cv = dict(champ_v)
    why = _rebuild_pinned(cv) or V.worktree_ok(cv)
    if why is not None:
        _say(f"champion {champ_v['id']}: {why}: its missing rows cannot be played (pin it at "
             f"{str(champ_v.get('commit'))[:7]})")
        return False
    return True


def _extend_champion(champ_v: dict[str, Any], sched: Sequence[str], cores: int, once: bool,
                     ctx: VD.Context) -> str:
    jobs = _batch(sched, [champ_v], "fast")
    conf = _confirm_jobs([champ_v], sched, "fast", ctx)
    if not jobs and not conf:
        _say(f"queue empty; the champion {champ_v['id']} has a fast row on every fixture")
        return "idle"
    if not _champion_playable(champ_v):
        return "blocked"
    if conf:
        _play_confirms([champ_v], sched, "fast", cores, once, ctx)
        if once:
            return "played"
    if jobs:
        if once:
            jobs = jobs[:1]
        _say(f"queue empty: extending the champion {champ_v['id']}'s fast rows")
        play(jobs, cores)
        if not once:
            _play_confirms([champ_v], sched, "fast", cores, once, ctx)
    return "played"


def _next_stage(stage: str) -> str | None:
    i = VD.STAGES.index(stage)
    return VD.STAGES[i + 1] if i + 1 < len(VD.STAGES) else None


def _record(v: dict[str, Any], stage: str, res: Mapping[str, Any]) -> str:
    """Store the stage verdict; advance, drop or promote. Returns the step's outcome."""
    v = V.load_version(v["id"])
    v["verdict"] = {**(v.get("verdict") or {}), stage: dict(res)}
    d = res.get("decision")
    if d == "fail":
        v["status"] = "dropped"
        v["stage"] = stage
        V.save_version(v)
        Q.dequeue(v["id"])
        _say(f"{v['id']}: dropped at {stage} ({res.get('note')})")
        return "decided"
    if d != "pass":
        v["stage"] = stage
        V.save_version(v)
        return "played"
    nxt = _next_stage(stage)
    if nxt is None:
        v["stage"] = stage
        V.save_version(v)
        champ = VD.promote(v, v["verdict"])
        Q.dequeue(v["id"])
        _say(f"{v['id']}: promoted (previous champion {champ['previous']})")
        return "decided"
    v["stage"] = nxt
    V.save_version(v)
    _say(f"{v['id']}: passed {stage} ({res.get('note')}); next {nxt}")
    return "decided"


def _paired_now(champ_v: Mapping[str, Any], v: Mapping[str, Any], stage: str, fx: Sequence[str],
                ctx: VD.Context) -> dict[str, Any]:
    """The stage's verdict on the rows on disk (``verdict.paired`` with both sides' confirm rows)."""
    has_a, has_b = have(champ_v["id"], stage), have(v["id"], stage)
    left = any(f not in has_a or f not in has_b for f in _of_kind(fx, SC.RECORDED))
    return VD.paired(rows_of(champ_v["id"], stage), rows_of(v["id"], stage), stage, order=fx, ctx=ctx,
                     champ_confirm=confirm_rows_of(champ_v["id"], stage),
                     chal_confirm=confirm_rows_of(v["id"], stage), survival_left=left)


def _challenger_step(champ_v: dict[str, Any], v: dict[str, Any], sched: Sequence[str], cores: int,
                     once: bool, ctx: VD.Context) -> str:
    if _stale_or_broken(v):
        return "decided"
    stage = v.get("stage") or VD.STAGES[0]
    if stage not in VD.STAGES:
        stage = VD.STAGES[0]
    if stage == "position":
        return _record(v, stage, VD.position(champ_v, v))
    if stage in VD.PAIRED:
        fx = _stage_fixtures(sched, int(VD.PAIRED[stage]["cap"]), ctx.test_kind)
        if _play_confirms([champ_v, v], fx, stage, cores, once, ctx, champ_id=champ_v["id"]) and once:
            return "played"
        res = _paired_now(champ_v, v, stage, fx, ctx)
        if res["decision"] is None:
            todo = _of_kind(fx, SC.RECORDED) if res.get("want") == SC.RECORDED else fx
            jobs = _batch(todo, [champ_v, v], stage)
            if jobs:
                if any(j["version"]["id"] == champ_v["id"] for j in jobs) and not _champion_playable(champ_v):
                    return "blocked"
                if once:
                    jobs = jobs[:1]
                _say(f"{v['id']} against the champion {champ_v['id']}: stage {stage} ({ctx.test_kind} test"
                     + (", survival fixtures for the gate" if todo is not fx else "") + ")")
                play(jobs, cores)
                if _stale_or_broken(V.load_version(v["id"])):
                    return "decided"
                if not once:
                    _play_confirms([champ_v, v], fx, stage, cores, once, ctx, champ_id=champ_v["id"])
                res = _paired_now(champ_v, v, stage, fx, ctx)
        res["champion"] = champ_v["id"]
        _say(f"{v['id']} {stage} against {champ_v['id']}: {VD.verdict_text(res)}")
        return _record(v, stage, res)
    # scorecard
    champ_rows = rows_of(champ_v["id"], "fast") + rows_of(champ_v["id"], "full")
    chal_rows = rows_of(v["id"], "fast") + rows_of(v["id"], "full")
    return _record(v, stage, VD.scorecard(champ_rows, chal_rows))


def _league_code(champ: Mapping[str, Any] | None) -> str | None:
    """The league-code check (``version.py`` module docstring): None when play may go on, else ``"blocked"`` (the
    league code changed and the champion is not re-pinned yet). Queued versions that carry other league code become
    ``stale``."""
    ref, note = V.reference_league_code(champ)
    if note:
        _say(note)
    own = V.league_code_hash(V.code_root())
    if champ is not None and own != ref["sha256"]:
        cv = champion_version(champ)
        if V.version_league_hash(cv) == own:
            V.save_league_code(own, str(cv["worktree"]), "champion")
            _say(f"the champion's worktree already carries {own[:12]}: league_code.json updated")
            return None
        _say(f"the champion {champ['id']} must be re-pinned at a commit that carries the league code this runner runs "
             f"({own[:12]}): tools/league.py repin --worktree PATH (a clean worktree: the champion's code merged with "
             "main); the runner waits, and then plays the champion's rows again under its new id as they are needed")
        return "blocked"
    for _q, v in _queued_versions():
        if champ is not None and v["id"] == champ.get("id"):
            continue
        sha = V.version_league_hash(v, save=True)
        if sha is not None and sha != ref["sha256"]:
            _mark(v, "stale", f"it carries league code {sha[:12]}, the league runs {ref['sha256'][:12]} (merge main "
                              "into its worktree and submit it again)")
    return None


def step(cores: int, once: bool = False) -> str:
    """One step of the loop: ``played``, ``decided``, ``idle`` or ``blocked``."""
    if _drop_unpinned():
        return "decided"
    champ = load_champion()
    if _league_code(champ) == "blocked":
        return "blocked"
    sched = schedule_fids()
    ctx = VD.Context()
    if not ctx.wins_trusted:
        _say("wins not trusted (no validity.json, or bands 1-5, 6-10, 11-15 not all trusted): the verdict runs on "
             "survival games")
    if champ is None:
        return _baseline_step(sched, cores, once, ctx)
    if champ.get("manual"):
        _say(f"MANUAL CROWN: the champion {champ['id']} was named by hand ({champ.get('reason')}), not by the "
             "league's rule")
    champ_v = champion_version(champ)
    qv = []
    for q, v in _queued_versions():
        if v["id"] == champ_v["id"]:
            _say(f"{v['id']} is the champion; removed from the queue")
            Q.dequeue(v["id"])
        elif v.get("baseline"):
            _say(f"{v['id']}: a baseline waits (baselines are judged only for champion 0, and the champion was "
                 + ("named by hand)" if champ.get("manual") else "named)"))
        else:
            qv.append((q, v))
    if not qv:
        return _extend_champion(champ_v, sched, cores, once, ctx)
    return _challenger_step(champ_v, qv[0][1], sched, cores, once, ctx)


def run(cores: int | None, once: bool = False, max_games: int | None = None) -> None:
    """The run loop (module docstring); ``once``: one step with its batch cut to one game; ``max_games``: stop once
    that many games have finished (games in flight then are stopped without a row; ``0``: one step that plays
    nothing, showing what the runner would do)."""
    _nice()
    _Cap.left = _Cap.total = None if max_games is None else max(0, int(max_games))
    while True:
        c = read_cores(cores)
        if c <= 0:
            _say(f"cores 0: the league is paused ({paths.path(paths.CORES)})")
            if once or max_games is not None:
                return
            time.sleep(IDLE_SLEEP_S)
            continue
        st = step(c, once)
        if once:
            return
        if _Cap.reached():
            _say(f"--max-games {_Cap.total}: {_Cap.total - int(_Cap.left or 0)} game(s) finished; the run stops")
            return
        if st in ("idle", "blocked"):
            if max_games is not None:
                _say(f"{st}: the bounded run (--max-games {max_games}) stops")
                return
            time.sleep(IDLE_SLEEP_S)


# ------------------------------------------------------------------------------------------------------------------
# throughput
# ------------------------------------------------------------------------------------------------------------------
def _throughput_version(version_id: str | None) -> dict[str, Any]:
    if version_id:
        return V.load_version(version_id)
    champ = load_champion()
    if champ is not None:
        return champion_version(champ)
    for _q, v in _queued_versions():
        _say(f"no champion: measuring the oldest queued version {v['id']}")
        return v
    raise SystemExit("throughput: no champion, no queued version and no --version")


def _mean(xs: Sequence[float]) -> float | None:
    return round(sum(xs) / len(xs), 2) if xs else None


def throughput(tier: str, games: int, cores: int, version_id: str | None = None, kind: str = "all") -> dict:
    """Play the first ``games`` fixtures (of ``kind``: ``reacting``, ``survival`` or ``all``) and the first once more
    (module docstring); returns the entry appended to ``throughput.json``."""
    _nice()
    v = _throughput_version(version_id)
    why = _rebuild_pinned(v) or V.worktree_ok(v)
    if why is not None:
        raise SystemExit(f"throughput: {v['id']}: {why}")
    sched = schedule_fids()
    if kind != "all":
        sched = _of_kind(sched, SC.REACTING if kind == "reacting" else SC.RECORDED)
    fids = sched[: max(1, int(games))]
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    d = paths.path(THROUGHPUT_DIR, f"{stamp}-{_safe(v['id'])}-{tier}")
    out, out_replay = d / "games.jsonl", d / "replay.jsonl"
    t0 = time.monotonic()
    play([{"version": v, "fid": f, "tier": tier, "out": out} for f in fids], cores)
    wall = time.monotonic() - t0
    rows = VD.by_key(R.read_rows(out), tier)
    got = [rows[(f, tier)] for f in fids if (f, tier) in rows]
    _say(f"replay check: {fids[0]} once more")
    play([{"version": v, "fid": fids[0], "tier": tier, "out": out_replay}], cores)
    rep = VD.by_key(R.read_rows(out_replay), tier).get((fids[0], tier))
    a = (rows.get((fids[0], tier)) or {}).get("digest")
    b = (rep or {}).get("digest")
    if a is None or b is None:
        rv = "no digest (crash)"
    elif a == b:
        rv = "match"
    else:
        rv = "REPLAY MISMATCH"
    slots = max(1, int(cores) // _workers(tier))
    forks = [float(r["forks"]) for r in got if r.get("forks") is not None]
    walls = [float(r["wall_s"]) for r in got if r.get("wall_s") is not None]
    mw = _mean(walls)
    entry = {"at": _now(), "version": v["id"], "commit": v.get("commit"), "bot": v.get("bot"), "tier": tier,
             "kind": kind, "games": len(got), "cores": int(cores), "slots": slots, "batch_wall_s": round(wall, 1),
             "games_per_hour": round(len(got) / wall * 3600.0, 1) if wall > 0 and got else None,
             "games_per_hour_slots": round(slots * 3600.0 / mw, 1) if mw else None,
             "mean_forks": _mean(forks), "mean_wall_s": mw,
             "crashes": sum(1 for r in got if r.get("crash")),
             "results": {k: sum(1 for r in got if r.get("result") == k) for k in ("win", "draw", "loss")},
             "replay": {"fid": fids[0], "digest_a": a, "digest_b": b, "verdict": rv},
             "rows": str(out)}
    tp = load_throughput()
    tp.append(entry)
    V.write_json(paths.path(THROUGHPUT_FILE), tp)
    _say(f"throughput {v['id']} {tier} ({kind} fixtures): {entry['games']} games on {cores} cores ({slots} at a time) "
         f"in {entry['batch_wall_s']} s: {entry['games_per_hour']} games/h by the batch wall, "
         f"{entry['games_per_hour_slots']} games/h as slots / mean game wall; mean forks {entry['mean_forks']}, mean "
         f"wall {entry['mean_wall_s']} s per game; {entry['crashes']} crash(es); results {entry['results']}")
    if rv == "REPLAY MISMATCH":
        _say(f"REPLAY MISMATCH: {fids[0]} digests {a} vs {b}")
    else:
        _say(f"replay check {fids[0]}: {rv}" + (f" ({a})" if rv == "match" else ""))
    _say(f"appended to {paths.path(THROUGHPUT_FILE)}")
    return entry


# ------------------------------------------------------------------------------------------------------------------
def main(argv: Sequence[str] | None = None) -> int:
    """``run`` / ``throughput`` (the dispatcher passes the subcommand name first)."""
    args = list(argv or [])
    cmd = args.pop(0) if args and args[0] in ("run", "throughput") else "run"
    if cmd == "run":
        ap = argparse.ArgumentParser(prog="tools/league.py run", description="The league's run loop.")
        ap.add_argument("--cores", type=int, default=None, help="cap on the cores (the cores file still applies)")
        ap.add_argument("--once", action="store_true", help="one step, its batch cut to one game")
        ap.add_argument("--max-games", type=int, default=None,
                        help="stop once this many games have finished (games in flight are stopped without a row and "
                             "played by the next run); 0: one step that plays nothing")
        a = ap.parse_args(args)
        try:
            run(a.cores, a.once, a.max_games)
        except KeyboardInterrupt:
            _say("stopped")
        return 0
    from bloonsim.league.bots import TIERS

    ap = argparse.ArgumentParser(prog="tools/league.py throughput", description="Measure games per hour.")
    ap.add_argument("--tier", default="fast", choices=sorted(TIERS))
    ap.add_argument("--games", type=int, default=8)
    ap.add_argument("--cores", type=int, default=None, help="default: the cores file / cpu_count - 4")
    ap.add_argument("--version", default=None, help="a version id (default: the champion)")
    ap.add_argument("--kind", default="all", choices=("all", "reacting", "survival"),
                    help="the fixtures: the schedule's first N of this kind")
    a = ap.parse_args(args)
    cores = int(a.cores) if a.cores is not None else read_cores()
    throughput(a.tier, a.games, max(1, cores), a.version, a.kind)
    return 0


__all__ = ["BASELINE_FIXTURES", "TIMEOUT_S", "baseline_fixtures", "confirm_file", "confirm_rows_of", "games_file",
           "load_champion", "load_throughput", "main", "play", "read_cores", "rows_of", "run", "step", "throughput"]
