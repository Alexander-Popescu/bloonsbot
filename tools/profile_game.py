"""Where the wall time of one league game of the table core goes (facts only; nothing in the bot, the labs or the
engine is changed).

    python3 -I "<main>/tools/venv_run.py" "<worktree>" tools/profile_game.py --fixture DUEKMRR/1~s \
        [--max-ticks N] [--max-wall-s S] [--out DIR] [--tier fast] [--allow-hash-seed]

Runs ``bloonsim.league.game.run_game`` (the entry ``tools/league.py game`` uses: bot ``tables``, this worktree's code,
``--version worktree``) in this process under ``cProfile``, with two differences from a league game, both made here:

* the labs run in process (``bots.TIERS[tier]["workers"] = 0``: one process, one core; the fork count per decision
  is the tier's, and a fork's record does not depend on the executor, ``league/bots.py``), so the forks are in the
  profile;
* ``--max-ticks`` / ``--max-wall-s`` stop the game loop (``game._drive`` is wrapped; the match configuration is not
  touched): the first chunk that starts at or past the cap raises and the profile ends there.

Under ``python3 -I`` string hashes are random; like a league game the tool re-starts itself with
``PYTHONHASHSEED=0`` (``version.game_cmd`` / ``game_env``) unless ``--allow-hash-seed``.

**Buckets.** Besides the profile, the run keeps wall timers (``time.perf_counter``) on a few entry points, on one
stack, each timer's *own* time being its wall minus the timed calls inside it:

* ``fork``: ``fork.pool.run_job`` (one fork, the single code path of every executor);
* ``main_step`` / ``fork_engine`` / ``other_engine``: ``fast.Rollout.step`` on the main game's Rollout / inside a fork
  / elsewhere (the C++ ``Sim.step`` plus the method's Python; a Python fallback tick would count here too);
* ``copy_*``: ``Rollout.__init__`` and ``Rollout._attach`` (``bridge.to_sim``: also after ``Rollout.invalidate``, a
  fork's ``_restore_lives``), ``Rollout.clone`` (``Sim.clone``), ``snapshot.clone_state``;
  ``export_*``: ``Rollout._sync`` (``bridge.export_into``, the C++ state into its Python mirror); ``setup``:
  ``KillFinder.__init__`` / ``VulnForker.__init__`` (a forker built on a lab's root);
* ``lab``: ``league.bots.step_forks`` (the counted lab step) and ``LabRunner.on_state``;
* ``bot``: ``TablesPlayer.act`` (league subclass); ``opponent``: ``ProReplayPlayer.act``; ``sampler``:
  ``row.Sampler.sample``; ``main_observe_*``: ``Rollout.observe`` on the main Rollout;
* ``instr``: this tool's own root-hash reads (``Rollout.state_hash``), taken out of the shares.

The six shares: (a) ``fork_engine``; (b) ``copy_*`` + ``export_fork`` / ``export_other`` + ``setup``; (c) ``lab``
own time (Python in ``bloonsim/lab/``, ``decision_core/runner.py``, ``economy`` enumeration and what they call,
outside the timed calls); (d) ``main_step``; (e) ``bot`` own time (``decision_core`` rules and player); (f) the rest
(listed: ``fork`` own time = the forks' Python, ``other_engine``, ``opponent``, ``sampler``, ``main_observe_*``,
``export_main``, the loop). The same wall split by the profile's own time per file is written beside it.

**Repeated forks.** Each fork is tagged at dispatch (``LabScheduler._start`` wrapped) with its row (table, key), its
fork job key and its root's ``Rollout.state_hash()`` (the forker's ``base``, once per forker). A decision is one lab
step (``step_forks`` call). Counted per fork: forks whose (root hash, table, row key) was forked at the previous lab
step or at any earlier step (``pair_*``; a row's several forks share the pair, so same-step pairs are not counted per
fork); the same with the fork job key added (``full_*``, also within the same step). Per row dispatch
(``rows_pair_*``): the pair dispatched at the previous step, at any earlier step, earlier in the same step.

Writes ``<out>/<fixture>__cumulative.txt``, ``__own.txt``, ``__summary.json``, ``__summary.txt`` and ``__game.prof``
(default out: the main checkout's ``game_data/league/scan/profile/``).
"""

from __future__ import annotations

import argparse
import cProfile
import functools
import io
import json
import os
import pstats
import re
import subprocess
import sys
import time
from collections import Counter, OrderedDict, defaultdict
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

TOP_N = 60


class _Stop(BaseException):
    """Raised by the wrapped ``_drive`` at the cap (a BaseException: ``run_game``'s ``except Exception`` lets it
    through, its ``finally`` closes the bot)."""


# ------------------------------------------------------------------------------------------------------------------
# wall timers on one stack
# ------------------------------------------------------------------------------------------------------------------
class Timers:
    def __init__(self) -> None:
        self.incl: dict[str, float] = defaultdict(float)
        self.own: dict[str, float] = defaultdict(float)
        self.calls: Counter = Counter()
        self.stack: list[list[Any]] = []  # [name, child time]
        self.fork_depth = 0
        self.main: Any = None

    def run(self, name: str, fn: Callable, *a: Any, **k: Any) -> Any:
        st = self.stack
        st.append([name, 0.0])
        t0 = time.perf_counter()
        try:
            return fn(*a, **k)
        finally:
            dt = time.perf_counter() - t0
            fr = st.pop()
            self.incl[name] += dt
            self.own[name] += dt - fr[1]
            self.calls[name] += 1
            if st:
                st[-1][1] += dt

    def wrap(self, fn: Callable, name: "str | Callable[..., str | None]") -> Callable:
        run = self.run

        @functools.wraps(fn)
        def w(*a: Any, **k: Any) -> Any:
            n = name(*a, **k) if callable(name) else name
            if n is None:
                return fn(*a, **k)
            return run(n, fn, *a, **k)

        w.__wrapped_orig__ = fn  # type: ignore[attr-defined]
        return w

    def where(self, obj: Any) -> str:
        if obj is not None and obj is self.main:
            return "main"
        return "fork" if self.fork_depth else "other"


# ------------------------------------------------------------------------------------------------------------------
# repeated forks
# ------------------------------------------------------------------------------------------------------------------
class Repeats:
    def __init__(self, timers: Timers) -> None:
        self.t = timers
        self.step = 0  # lab steps so far (one per decision call that stepped the labs)
        self.pending: dict[int, tuple] = {}
        self.roots: "OrderedDict[int, tuple[Any, Any]]" = OrderedDict()
        self.prev: set = set()
        self.cur: set = set()
        self.seen: set = set()
        self.prev_f: set = set()
        self.cur_f: set = set()
        self.seen_f: set = set()
        self.rprev: set = set()
        self.rcur: set = set()
        self.rseen: set = set()
        self.kprev: set = set()
        self.kcur: set = set()
        self.c = Counter()
        self.per_table = defaultdict(Counter)

    def new_step(self) -> None:
        # "any earlier" = an earlier lab step (the current step's pairs join the seen sets when the next one starts)
        self.rseen |= self.rcur
        self.seen |= self.cur
        self.seen_f |= self.cur_f
        self.rprev, self.rcur = self.rcur, set()
        self.kprev, self.kcur = self.kcur, set()
        self.prev, self.cur = self.cur, set()
        self.prev_f, self.cur_f = self.cur_f, set()
        self.step += 1

    def root_hash(self, forker: Any) -> Any:
        if forker is None:
            return None
        e = self.roots.get(id(forker))
        if e is not None and e[0] is forker:
            self.roots.move_to_end(id(forker))
            return e[1]

        def h() -> Any:
            base = getattr(forker, "base", None)
            fn = getattr(base, "state_hash", None)
            try:
                return ("hash", int(fn())) if callable(fn) else ("tick0", getattr(forker, "tick0", None))
            except Exception as ex:  # noqa: BLE001 - no hash: say so in the key
                return ("nohash", type(ex).__name__, getattr(forker, "tick0", None))

        v = self.t.run("instr", h)
        self.roots[id(forker)] = (forker, v)
        while len(self.roots) > 256:
            self.roots.popitem(last=False)
        return v

    def dispatched(self, fl: Any) -> None:
        from bloonsim.lab.store import freeze

        job = fl.entry.job
        try:
            rk = freeze(job.key)
            hash(rk)
        except Exception:  # noqa: BLE001
            rk = repr(job.key)
        forker = getattr(fl.session, "forker", None) if fl.session is not None else None
        rh = self.root_hash(forker) if fl.jobs else None
        if fl.jobs:  # rows (one dispatch may carry several forks)
            pair = (rh, str(job.table), rk)
            c = self.c
            c["rows"] += 1
            if pair in self.rprev:
                c["rows_pair_prev_step"] += 1
            if pair in self.rseen:
                c["rows_pair_any_earlier"] += 1
            if pair in self.rcur:
                c["rows_pair_same_step"] += 1
            if pair[1:] in self.kprev:  # the same row (table, key) at the previous step, whatever its root
                c["rows_key_prev_step"] += 1
            self.rcur.add(pair)
            self.kcur.add(pair[1:])
        for j in fl.jobs:
            try:
                jk = hash(j.key)
            except Exception:  # noqa: BLE001
                jk = hash(repr(j.key))
            self.pending[id(j)] = (rh, str(job.table), rk, jk, j)

    def ran(self, job: Any) -> None:
        e = self.pending.pop(id(job), None)
        if e is None or e[4] is not job:
            self.c["untagged"] += 1
            return
        rh, table, rk, jk, _j = e
        pair = (rh, table, rk)
        full = pair + (jk,)
        c = self.c
        c["forks"] += 1
        pt = self.per_table[table]
        pt["forks"] += 1
        if pair in self.prev:
            c["pair_prev_step"] += 1
            pt["pair_prev_step"] += 1
        if pair in self.seen:
            c["pair_any_earlier"] += 1
            pt["pair_any_earlier"] += 1
        if full in self.prev_f:
            c["full_prev_step"] += 1
            pt["full_prev_step"] += 1
        if full in self.seen_f:
            c["full_any_earlier"] += 1
            pt["full_any_earlier"] += 1
        if full in self.cur_f:
            c["full_same_step"] += 1
        if (None, table, rk) == pair:
            c["no_root"] += 1
        self.cur.add(pair)
        self.cur_f.add(full)


# ------------------------------------------------------------------------------------------------------------------
# instrumentation (tool only: attributes replaced in this process)
# ------------------------------------------------------------------------------------------------------------------
def instrument(t: Timers, rep: Repeats, state: dict[str, Any]) -> None:
    import bloonsim.fork.pool as pool_mod
    import bloonsim.league.bots as bots
    import bloonsim.league.game as game
    import bloonsim.match.snapshot as snap
    from bloonsim.decision_core.runner import LabRunner
    from bloonsim.fast.rollout import Rollout
    from bloonsim.fork.killfinder import KillFinder
    from bloonsim.fork.vulnfinder import VulnForker
    from bloonsim.lab.scheduler import LabScheduler
    from bloonsim.league import row as R
    from bloonsim.players.pro import ProReplayPlayer

    # the labs in process (one process, one core)
    bots.TIERS[state["tier"]]["workers"] = 0

    # the cap: stop the loop at the first chunk at / past it
    orig_drive = game._drive
    cap = state["max_ticks"]
    wall_cap = state["max_wall_s"]

    def drive(r: Any, slots: Any, n: int, bot: int, log: Any) -> None:
        if t.main is None:
            t.main = r
            state["setup_s"] = time.perf_counter() - state["t0"]
        state["last_tick"] = int(r.tick)
        if cap is not None and r.tick >= cap:
            state["stopped"] = f"max-ticks {cap} (tick {r.tick})"
            raise _Stop()
        if wall_cap is not None and time.perf_counter() - state["t0"] >= wall_cap:
            state["stopped"] = f"max-wall-s {wall_cap} (tick {r.tick})"
            raise _Stop()
        return orig_drive(r, slots, n, bot, log)

    game._drive = drive

    # the bot (kept for its counters)
    orig_make = bots.make_bot

    def make_bot(*a: Any, **k: Any) -> Any:
        b = orig_make(*a, **k)
        state["bot"] = b
        return b

    bots.make_bot = make_bot

    # forks
    orig_run_job = pool_mod.run_job

    def run_job(forker: Any, job: Any) -> Any:
        rep.ran(job)
        t.fork_depth += 1
        try:
            return t.run("fork", orig_run_job, forker, job)
        finally:
            t.fork_depth -= 1

    pool_mod.run_job = run_job

    orig_start = LabScheduler._start

    def start(self: Any, e: Any, mark: int) -> Any:
        fl = orig_start(self, e, mark)
        rep.dispatched(fl)
        return fl

    LabScheduler._start = start

    # the lab step (one per decision call) and the runner's state hand-over
    orig_step_forks = bots.step_forks

    def step_forks(runner: Any, max_forks: int, **kw: Any) -> Any:
        rep.new_step()
        return t.run("lab", orig_step_forks, runner, max_forks, **kw)

    bots.step_forks = step_forks
    LabRunner.on_state = t.wrap(LabRunner.on_state, "lab")

    # the engine
    Rollout.step = t.wrap(Rollout.step, lambda self, *a, **k: {"main": "main_step", "fork": "fork_engine",
                                                                "other": "other_engine"}[t.where(self)])
    Rollout.clone = t.wrap(Rollout.clone, lambda self, *a, **k: "copy_" + t.where(self))
    Rollout.__init__ = t.wrap(Rollout.__init__, lambda self, *a, **k: "copy_" + t.where(None))
    # the Python state into a new C++ Sim (bridge.to_sim): Rollout.__init__ and Rollout.invalidate (a fork's
    # _restore_lives) both reach it through _attach
    Rollout._attach = t.wrap(Rollout._attach, lambda self, *a, **k: "copy_" + t.where(self)
                             if self._sim is None and self.native else None)
    Rollout._sync = t.wrap(Rollout._sync, lambda self, *a, **k: "export_" + t.where(self) if self._dirty else None)
    Rollout.observe = t.wrap(Rollout.observe, lambda self, player, *a, **k: (
        ("main_observe_bot" if int(player) == state.get("bot_slot", -1) else "main_observe_pro")
        if self is t.main else "observe_" + t.where(self)))
    orig_clone_state = snap.clone_state
    new_clone_state = t.wrap(orig_clone_state, lambda *a, **k: "copy_" + t.where(None))
    for m in list(sys.modules.values()):  # module-level imports of clone_state too
        if m is not None and getattr(m, "__name__", "").startswith("bloonsim") \
                and getattr(m, "clone_state", None) is orig_clone_state:
            m.clone_state = new_clone_state
    KillFinder.__init__ = t.wrap(KillFinder.__init__, "setup")
    if "__init__" in VulnForker.__dict__:
        VulnForker.__init__ = t.wrap(VulnForker.__init__, "setup")

    # the players and the sampler
    lt = bots.LeagueTablesPlayer
    lt.act = t.wrap(lt.act, "bot")
    ProReplayPlayer.act = t.wrap(ProReplayPlayer.act, "opponent")
    R.Sampler.sample = t.wrap(R.Sampler.sample, "sampler")


def _preload() -> None:
    """Import the modules the game uses, so the clone_state scan reaches their module-level imports."""
    import importlib
    import pkgutil

    import bloonsim

    for pkg in ("lab", "fork", "decision_core", "economy", "fast", "match", "league", "opponent", "search"):
        name = f"bloonsim.{pkg}"
        try:
            mod = importlib.import_module(name)
        except Exception:  # noqa: BLE001
            continue
        for info in pkgutil.iter_modules(getattr(mod, "__path__", []), name + "."):
            try:
                importlib.import_module(info.name)
            except Exception:  # noqa: BLE001 - an optional module
                pass
    _ = bloonsim


# ------------------------------------------------------------------------------------------------------------------
# reading the profile
# ------------------------------------------------------------------------------------------------------------------
def _label(func: tuple) -> str:
    fn, line, name = func
    if fn == "~":
        return name
    p = Path(fn)
    try:
        rel = p.resolve().relative_to(ROOT)
        s = str(rel)
    except ValueError:
        m = re.search(r"(python3\.\d+/(?:site-packages/)?.*)$", str(p))
        s = m.group(1) if m else str(p)
    return f"{s}:{line}({name})"


def _table(ps: pstats.Stats, key: str, total: float, n: int) -> str:
    rows = []
    for func, (cc, nc, tt, ct, _callers) in ps.stats.items():
        if str(func[0]).endswith("profile_game.py"):
            continue  # this tool's timer wrappers (their own time is in the header)
        rows.append((tt if key == "own" else ct, func, cc, nc, tt, ct))
    rows.sort(key=lambda x: -x[0])
    out = [f"{'ncalls':>12} {'own_s':>10} {'own%':>6} {'cum_s':>10} {'cum%':>6}  function"]
    for _v, func, cc, nc, tt, ct in rows[:n]:
        calls = f"{nc}/{cc}" if nc != cc else str(nc)
        out.append(f"{calls:>12} {tt:10.2f} {100 * tt / total:6.2f} {ct:10.2f} {100 * ct / total:6.2f}  {_label(func)}")
    return "\n".join(out)


def _group(func: tuple) -> str:
    fn, _line, name = func
    if fn == "~":
        if "_cfull" in name or "_ccore" in name:
            return "C++ (bloonsim._cfull / _ccore)"
        return "builtins (other)"
    s = str(fn)
    if "/bloonsim/" in s:
        return "bloonsim/" + s.split("/bloonsim/", 1)[1]
    if "/tools/" in s and s.endswith("profile_game.py"):
        return "tools/profile_game.py (instrumentation)"
    return "stdlib / site-packages"


def _by_file(ps: pstats.Stats) -> list[tuple[str, float]]:
    acc: dict[str, float] = defaultdict(float)
    for func, (_cc, _nc, tt, _ct, _callers) in ps.stats.items():
        acc[_group(func)] += tt
    return sorted(acc.items(), key=lambda x: -x[1])


def _by_package(by_file: list[tuple[str, float]]) -> list[tuple[str, float]]:
    acc: dict[str, float] = defaultdict(float)
    for f, v in by_file:
        if f.startswith("bloonsim/"):
            parts = f.split("/")
            k = "/".join(parts[:2]) if len(parts) > 2 else f
            if f == "bloonsim/decision_core/runner.py":
                k = "bloonsim/decision_core/runner.py (LabRunner)"
        else:
            k = f
        acc[k] += v
    return sorted(acc.items(), key=lambda x: -x[1])


def _cpp_methods(ps: pstats.Stats, total: float) -> list[tuple[str, int, float, float]]:
    out = []
    for func, (_cc, nc, tt, _ct, _callers) in ps.stats.items():
        if func[0] == "~" and ("_cfull" in func[2] or "_ccore" in func[2]):
            out.append((func[2], nc, round(tt, 2), round(100 * tt / total, 2)))
    return sorted(out, key=lambda x: -x[2])


# ------------------------------------------------------------------------------------------------------------------
def _relaunch(argv: list[str]) -> int:
    from bloonsim.league import version as V

    cmd = V.game_cmd(ROOT, "tools/profile_game.py", *argv)
    print(f"profile_game: string hashes are random here (python -I): re-started with PYTHONHASHSEED=0", flush=True)
    return subprocess.run(cmd, env=V.game_env(), check=False).returncode


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    ap = argparse.ArgumentParser(prog="tools/profile_game.py", description=__doc__.split("\n\n")[0])
    ap.add_argument("--fixture", required=True, help="a pool fixture id, e.g. DUEKMRR/1~s")
    ap.add_argument("--max-ticks", type=int, default=None, help="stop the loop at the first chunk at / past this tick")
    ap.add_argument("--max-wall-s", type=float, default=None, help="stop the loop at the first chunk past this wall")
    ap.add_argument("--out", default=None, help="output dir (default <main>/game_data/league/scan/profile)")
    ap.add_argument("--tier", default="fast")
    ap.add_argument("--allow-hash-seed", action="store_true", help="profile with random string hashes")
    a = ap.parse_args(args)
    if sys.flags.hash_randomization and not a.allow_hash_seed:
        return _relaunch(args)

    from bloonsim.league import game as G
    from bloonsim.league import paths
    from bloonsim.league import pool as P
    from bloonsim.league import row as R

    out_dir = Path(a.out) if a.out else paths.path("scan", "profile")
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", a.fixture)

    pool = P.load_pool()
    fixture = dict(P.fixture(pool, a.fixture))
    fixture["dataset"] = (pool.get("dataset") or {}).get("path")
    fixture["opp_kind"] = R.opp_kind_of_fixture(fixture)
    fixture.setdefault("seat", R.seat_of_fid(a.fixture))
    version = G.worktree_version("tables")
    bot_slot = 1 - int(fixture["seat_row"]["slot"])

    _preload()
    t = Timers()
    rep = Repeats(t)
    state: dict[str, Any] = {"tier": a.tier, "max_ticks": a.max_ticks, "max_wall_s": a.max_wall_s,
                             "bot_slot": bot_slot, "stopped": None, "last_tick": None}
    instrument(t, rep, state)

    prof = cProfile.Profile()
    print(f"profile_game: {a.fixture} ({fixture['opp_kind']}, {fixture['seat_row']['map']}), tier {a.tier} in "
          f"process, cap ticks {a.max_ticks} wall {a.max_wall_s}, hash_randomization {sys.flags.hash_randomization}",
          flush=True)
    row = None
    err = None
    state["t0"] = time.perf_counter()
    prof.enable()
    try:
        row = t.run("game", G.run_game, fixture, version, a.tier, None)
    except _Stop:
        pass
    except Exception as e:  # noqa: BLE001
        err = f"{type(e).__name__}: {e}"
    finally:
        prof.disable()
    total = time.perf_counter() - state["t0"]
    if row is not None and row.get("crash"):
        err = "crash row: " + str(row["crash"]).splitlines()[0]
        state["stopped"] = state["stopped"] or "the game ended (crash)"
    elif row is not None:
        state["stopped"] = state["stopped"] or f"the game ended ({row.get('reason')}, tick {row.get('end_tick')})"

    bot = state.get("bot")
    decisions = held = None
    forks_sched = None
    if bot is not None:
        decisions = int(getattr(bot, "decisions", 0) or 0)
        held = int(getattr(bot, "held_back", 0) or 0)
        try:
            forks_sched = int((bot.report() or {}).get("forks_run"))
        except Exception:  # noqa: BLE001
            forks_sched = None
    forks = int(t.calls["fork"])

    prof_path = out_dir / f"{stem}__game.prof"
    prof.dump_stats(str(prof_path))
    ps = pstats.Stats(prof)
    ptotal = max(1e-9, sum(v[2] for v in ps.stats.values()))

    own = dict(t.own)
    instr = own.get("instr", 0.0)
    wall = total - instr
    g = lambda *ks: sum(own.get(k, 0.0) for k in ks)  # noqa: E731
    a_ = g("fork_engine")
    b_ = g("copy_fork", "copy_other", "copy_main", "export_fork", "export_other", "setup")
    c_ = g("lab")
    d_ = g("main_step")
    e_ = g("bot")
    f_ = wall - (a_ + b_ + c_ + d_ + e_)
    rest = {k: round(v, 2) for k, v in sorted(own.items(), key=lambda x: -x[1])
            if k not in ("fork_engine", "copy_fork", "copy_other", "copy_main", "export_fork", "export_other",
                         "setup", "lab", "main_step", "bot", "instr")}
    if "game" in rest and state.get("setup_s") is not None:  # the game's own time: set-up before the loop, the loop
        su = float(state["setup_s"])
        rest["game_setup_before_loop"] = round(su, 2)
        rest["game_loop_own"] = round(rest.pop("game") - su, 2)
    tool_own = sum(v[2] for f, v in ps.stats.items() if str(f[0]).endswith("profile_game.py"))
    pct = lambda v: round(100.0 * v / wall, 2) if wall > 0 else None  # noqa: E731
    shares = {"a_engine_in_forks": [round(a_, 2), pct(a_)], "b_copy_and_fork_setup": [round(b_, 2), pct(b_)],
              "c_lab_python": [round(c_, 2), pct(c_)], "d_main_game_stepping": [round(d_, 2), pct(d_)],
              "e_decision_core_rules_and_player": [round(e_, 2), pct(e_)], "f_rest": [round(f_, 2), pct(f_)]}
    by_file = _by_file(ps)
    summary = {
        "fixture": a.fixture, "tier": a.tier, "workers": 0, "worktree": str(ROOT), "commit": version.get("commit"),
        "hash_randomization": sys.flags.hash_randomization, "stopped": state["stopped"], "error": err,
        "last_tick": state["last_tick"], "wall_s": round(total, 2), "wall_s_without_instr": round(wall, 2),
        "instr_s": round(instr, 3), "profile_own_sum_s": round(ptotal, 2),
        "decisions": decisions, "held_back": held, "lab_steps": rep.step, "forks": forks,
        "forks_scheduler": forks_sched,
        "forks_per_decision": round(forks / decisions, 2) if decisions else None,
        "forks_per_lab_step": round(forks / rep.step, 2) if rep.step else None,
        "wall_per_fork_ms": round(1000.0 * wall / forks, 3) if forks else None,
        "fork_incl_per_fork_ms": round(1000.0 * t.incl.get("fork", 0.0) / forks, 3) if forks else None,
        "shares_s_pct": shares,
        "rest_breakdown_s": rest,
        "timers": {k: {"calls": int(t.calls[k]), "incl_s": round(t.incl[k], 3), "own_s": round(t.own[k], 3)}
                   for k in sorted(t.incl)},
        "repeats": dict(rep.c), "repeats_by_table": {k: dict(v) for k, v in rep.per_table.items()},
        "profile_own_by_package_s": [[k, round(v, 2), round(100 * v / ptotal, 2)] for k, v in _by_package(by_file)],
        "profile_own_by_file_s": [[k, round(v, 2), round(100 * v / ptotal, 2)] for k, v in by_file[:40]],
        "cpp_methods_own": _cpp_methods(ps, ptotal),
        "buckets_how": {
            "a": "own time of Rollout.step on a Rollout inside fork.pool.run_job (C++ Sim.step + the method)",
            "b": "own time of Rollout.__init__ (to_sim), Rollout.clone (Sim.clone), snapshot.clone_state, "
                 "Rollout._sync on fork / lab Rollouts (export_into), KillFinder/VulnForker.__init__",
            "c": "own time of league.bots.step_forks + LabRunner.on_state (lab Python: build, on_result, "
                 "enumeration, scheduler, store) outside the timed calls",
            "d": "own time of Rollout.step on the main game's Rollout",
            "e": "own time of LeagueTablesPlayer.act outside the lab, copies and forks (rules core, player, log)",
            "f": "the rest: wall minus a-e minus instr (rest_breakdown_s: fork = the forks' own Python, "
                 "other_engine, opponent, sampler, main_observe_*, export_main, game = the loop)"},
    }
    (out_dir / f"{stem}__summary.json").write_text(json.dumps(summary, indent=1, default=str) + "\n",
                                                   encoding="utf-8")
    summary["tool_wrappers_own_s"] = round(tool_own, 2)
    head = (f"profile of {a.fixture}, tier {a.tier} in process; {state['stopped']}; wall {total:.1f} s "
            f"(profile own-time sum {ptotal:.1f} s; this tool's timer wrappers {tool_own:.1f} s, left out of the "
            f"tables below)\n")
    (out_dir / f"{stem}__cumulative.txt").write_text(
        head + f"top {TOP_N} by cumulative time (% of wall)\n" + _table(ps, "cum", total, TOP_N) + "\n",
        encoding="utf-8")
    (out_dir / f"{stem}__own.txt").write_text(
        head + f"top {TOP_N} by own time (% of wall)\n" + _table(ps, "own", total, TOP_N) + "\n", encoding="utf-8")

    lines = [head.rstrip(),
             f"decisions {decisions} (held back {held}), lab steps {rep.step}, forks {forks} "
             f"(scheduler {forks_sched}), forks/decision {summary['forks_per_decision']}, "
             f"forks/lab step {summary['forks_per_lab_step']}",
             f"wall per fork {summary['wall_per_fork_ms']} ms (inside run_job {summary['fork_incl_per_fork_ms']} ms)",
             "shares of wall (s, %):"]
    for k, (s, p) in shares.items():
        lines.append(f"  {k:36s} {s:10.2f} {p:7.2f}")
    lines.append("  (f) breakdown: " + ", ".join(f"{k} {v}" for k, v in rest.items()))
    lines.append(f"repeats: {dict(rep.c)}")
    lines.append("profile own time by package:")
    for k, v in _by_package(by_file)[:20]:
        lines.append(f"  {k:60s} {v:10.2f} {100 * v / ptotal:7.2f}")
    if err:
        lines.append(f"error: {err}")
    text = "\n".join(lines) + "\n"
    (out_dir / f"{stem}__summary.txt").write_text(text, encoding="utf-8")
    print(text + f"-> {out_dir}/{stem}__*", flush=True)
    return 0 if err is None else 1


if __name__ == "__main__":
    sys.exit(main())
