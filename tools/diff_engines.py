"""Engine vs engine: run the same inputs on the Python reference (``core="py"``) and the full-tick C++ engine
(``core="cpp_full"``, a ``bloonsim.fast.Rollout`` with native towers forced) and report the FIRST DIVERGENT TICK, entity
and field, in the style of ``bloonsim.trace.diff`` (``real`` = Python, ``sim`` = C++).  [C2/C6]

Usage (from the worktree root, through tools/venv_run.py)::

    diff_engines.py --zoo stage2a_park [--ticks 1200]           # a named scenario (--list-zoos; tests/fast/zoos.py)
    diff_engines.py --zoo tower:BombTower --tiers 2 --round 25 --map park
    diff_engines.py --match meta:meta --map park --rounds 15     # two ScriptedPlayers on Python, log replayed on both
    diff_engines.py --match meta:meta --rounds 15 --sample-digests [--digests-out d.json]   # CI: digests every 600
    diff_engines.py --replay run.json                            # a bloonsim replay (players.replay.ReplayLog)
    diff_engines.py --map park --loadout0 A,B,C --loadout1 A,B,C --max-ticks 6000           # idle players
    diff_engines.py --scenario pkg.module:function               # function(gd) -> MatchState (or (state, actions))

How it works
1. Both engines start from the same state; the input actions are submitted to both at their submit ticks in submit
   order (``Match.submit`` / ``Rollout.submit``: same ``seq`` numbers).
2. Every ``--every`` ticks (default 60) both states are compared by ``state_digest``. On a mismatch the run restarts
   from the last equal checkpoint (clones of both engines) and compares every tick, so the reported tick is exact.
3. A divergent tick is explained twice: both states exported to the trace view (``trace.sim_export`` +
   ``trace.view.canonical``, positions instead of ids; the frame of state tick T is trace tick T-1) and compared field
   by field (``trace.view.compare``); then a walk of both ``MatchState`` objects lists every differing field (the
   digest covers fields the trace view does not show: RNG streams, pending actions, events, stats ...).
4. ``--ignore GLOB`` drops generic paths in both lists (view paths like ``projectiles`` or ``bloons.*.x``; state paths
   like ``sides.*.tasks`` or ``events``); ``--ignore-label LABELGLOB::PATHGLOB`` drops a view field on matching
   entities; a tick whose differences are all ignored counts as equal. ``--scan`` runs to the end and lists the first
   occurrence of every distinct (slot, field, entity types) difference.
5. The C++ side runs with ``BLOONSIM_NATIVE_TOWERS=all`` (``--native-towers`` changes it): any tower whose spec and
   state the C++ engine supports runs natively. Ticks it still runs on Python are reported per reason
   (``--strict``: the first such tick is an error, exit 3).
Exit code: 0 = no divergence, 1 = divergence, 2 = usage / input error, 3 = strict run hit a Python fallback.
"""

from __future__ import annotations

import argparse
import dataclasses
import fnmatch
import json
import os
import re
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Sequence

_REPO = Path(__file__).resolve().parents[1]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.actions import StampedAction
    from bloonsim.match.state import MatchState
    from bloonsim.trace.view import Difference

_TYPE_RE = re.compile(r"\(([A-Za-z0-9_?]+)")
_IDX_RE = re.compile(r"\[[^\]]*\]")


# ------------------------------------------------------------------------------------------------------------------
# inputs
# ------------------------------------------------------------------------------------------------------------------

@dataclass
class Inputs:
    """What both engines run: a start state, ``(submit tick, StampedAction)`` in submit order, and the last tick."""

    state: "MatchState"
    actions: list[tuple[int, "StampedAction"]] = field(default_factory=list)
    end_tick: int = 0
    label: str = ""
    notes: list[str] = field(default_factory=list)


def inputs_from_log(log: Any, gd: "GameData", label: str = "") -> Inputs:
    """A ``players.replay.ReplayLog``: the config's fresh state and its actions at their submit ticks."""
    from bloonsim.match.match import new_state

    submit = log.submit_ticks or [sa.tick for sa in log.actions]
    acts = sorted(zip(submit, log.actions), key=lambda e: e[1].seq)
    end = log.end_tick if log.end_tick is not None else max([t for t, _ in acts] + [0]) + 600
    return Inputs(new_state(log.config, gd), list(acts), int(end), label or "replay log")


def strategy(name: str) -> Any:
    from bloonsim.players.scripted import load_strategy

    p = _REPO / "tests" / "ws7" / "strategies" / f"{name}.json"
    return load_strategy(p if p.is_file() else name)


def record_match(gd: "GameData", map_name: str, s0: str, s1: str, *, rounds: int | None, seed: int = 13,
                 max_ticks: int | None = None, decision_ticks: int = 6) -> Any:
    """Scripted ``s0`` vs ``s1`` on the Python engine (decisions every ``decision_ticks``, as the golden matches)
    until round ``rounds`` ends (or ``max_ticks``); returns the finished Match (``action_log``, final digest)."""
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players
    from bloonsim.players.scripted import ScriptedPlayer

    a, b = strategy(s0), strategy(s1)
    cfg = MatchConfig(map_name=map_name, loadouts=(Loadout(tuple(a.towers)), Loadout(tuple(b.towers))), seed=seed,
                      max_round=rounds, core="py")
    m = Match.new(cfg, gd)
    slots = (PlayerSlot(ScriptedPlayer(a, gd=gd), decision_period_ticks=decision_ticks),
             PlayerSlot(ScriptedPlayer(b, gd=gd), decision_period_ticks=decision_ticks))
    start_players(m, slots)
    while m.result is None and (max_ticks is None or m.tick < max_ticks):
        drive(m, slots, 600 if max_ticks is None else min(600, max_ticks - m.tick))
    return m


def inputs_from_match(m: Any, label: str) -> Inputs:
    """Replay inputs of a recorded Match (its config's fresh state, its ``action_log``, its end tick)."""
    from bloonsim.players.replay import ReplayLog

    inp = inputs_from_log(ReplayLog.from_match(m), m.gd, label)
    inp.end_tick = m.tick
    return inp


def inputs_from_zoo(gd: "GameData", name: str, *, ticks: int | None = None, **override: Any) -> Inputs:
    from tests.fast.zoos import get_zoo, zoo_actions, zoo_state

    z = get_zoo(gd, name, **override)
    st = zoo_state(gd, z)
    return Inputs(st, zoo_actions(z, st.tick, gd), st.tick + (ticks or z.ticks),
                  f"zoo {name}: towers {','.join(z.towers) or '-'} tiers {z.tiers} round {z.round} map {z.map}"
                  + (" + Bloon Boost" if z.boost else ""))


# ------------------------------------------------------------------------------------------------------------------
# engines
# ------------------------------------------------------------------------------------------------------------------

class PyEngine:
    """The reference: ``Match`` with ``core="py"``."""

    name = "py"

    def __init__(self, state: "MatchState", gd: "GameData", *, _m: Any = None) -> None:
        from bloonsim.match.match import Match
        from bloonsim.match.snapshot import clone_state

        if _m is None:
            ms = clone_state(state)
            ms.config = dataclasses.replace(ms.config, core="py")
            _m = Match.from_state(ms, gd)
        self.m = _m

    tick = property(lambda self: self.m.tick)
    state = property(lambda self: self.m.state)
    over = property(lambda self: self.m.result is not None)

    def submit(self, sa: "StampedAction") -> None:
        self.m.submit(sa.player, [sa.action], at_tick=sa.tick)

    def step(self, n: int) -> None:
        self.m.step(n)

    def clone(self) -> "PyEngine":
        return PyEngine(None, self.m.gd, _m=self.m.fork())  # type: ignore[arg-type]


class CppEngine:
    """The full-tick C++ engine: a ``Rollout`` (the state stays in C++; exported for comparisons)."""

    name = "cpp_full"

    def __init__(self, state: "MatchState", gd: "GameData", *, strict: bool = False, _r: Any = None) -> None:
        from bloonsim.fast import Rollout
        from bloonsim.match.snapshot import clone_state

        if _r is None:
            ms = clone_state(state)
            ms.config = dataclasses.replace(ms.config, core="cpp_full")
            _r = Rollout(ms, gd, copy=False, require_native=strict)
        self.r = _r

    tick = property(lambda self: self.r.tick)
    state = property(lambda self: self.r.state)
    over = property(lambda self: self.r.over)

    def submit(self, sa: "StampedAction") -> None:
        self.r.submit(sa.player, sa.action, at_tick=sa.tick)

    def step(self, n: int) -> None:
        self.r.step(n)

    def clone(self) -> "CppEngine":
        return CppEngine(None, self.r.gd, _r=self.r.clone())  # type: ignore[arg-type]


class _Lane:
    """One engine plus its action cursor."""

    def __init__(self, eng: Any, actions: Sequence[tuple[int, "StampedAction"]], ai: int = 0) -> None:
        self.eng = eng
        self.actions = actions
        self.ai = ai

    def advance(self, target: int) -> None:
        e, acts = self.eng, self.actions
        while e.tick < target and not e.over:
            while self.ai < len(acts) and acts[self.ai][0] <= e.tick:
                e.submit(acts[self.ai][1])
                self.ai += 1
            nxt = acts[self.ai][0] if self.ai < len(acts) else target
            e.step(max(1, min(target, nxt) - e.tick))

    def clone(self) -> "_Lane":
        return _Lane(self.eng.clone(), self.actions, self.ai)


# ------------------------------------------------------------------------------------------------------------------
# comparison
# ------------------------------------------------------------------------------------------------------------------

def generic_path(path: str) -> str:
    """``sides[0].bloons.x[3]`` -> ``sides.*.bloons.x.*`` (for ``--ignore``)."""
    return _IDX_RE.sub(".*", path).replace("..", ".")


def state_diffs(a: Any, b: Any, *, limit: int = 200, ignore: Sequence[str] = ()) -> list[tuple[str, Any, Any, str]]:
    """Every differing leaf of two states as ``(path, py value, cpp value, label)`` (bit-exact floats, numpy arrays
    element by element with the bloon id as label), up to ``limit``; ``ignore`` globs on the generic path."""
    import enum

    import numpy as np

    from bloonsim.trace.view import ignored

    out: list[tuple[str, Any, Any, str]] = []

    def add(path: str, x: Any, y: Any, label: str = "") -> None:
        if len(out) < limit and not ignored(generic_path(path), ignore):
            out.append((path, x, y, label))

    def walk(x: Any, y: Any, path: str, ids: Any = None, lab: str = "") -> None:
        if len(out) >= limit or (path and ignored(generic_path(path), ignore)):
            return
        if type(x) is not type(y):
            add(path, x, y, lab)
            return
        if isinstance(x, np.ndarray):
            if x.dtype != y.dtype or x.shape != y.shape:
                add(path, f"{x.dtype}{x.shape}", f"{y.dtype}{y.shape}", lab)
                return
            if x.tobytes() == y.tobytes():
                return
            if x.ndim != 1:
                add(path, x.tolist(), y.tolist(), lab)
                return
            xb = x.view(np.uint8).reshape(len(x), -1) if len(x) else x
            yb = y.view(np.uint8).reshape(len(y), -1) if len(y) else y
            for i in np.flatnonzero((xb != yb).any(axis=1)):
                rl = f"row {i}, bloon id {int(ids[i])}" if ids is not None and i < len(ids) else lab
                add(f"{path}[{i}]", x[i].item(), y[i].item(), rl)
            return
        if isinstance(x, float):
            if x.hex() != y.hex():
                add(path, x, y, lab)
            return
        if x is None or isinstance(x, (bool, int, str, bytes, enum.Enum, np.generic)):
            if x != y:
                add(path, x, y, lab)
            return
        if dataclasses.is_dataclass(x):
            arr_ids = getattr(x, "id", None)
            arr_ids = arr_ids if isinstance(arr_ids, np.ndarray) else None
            for f in dataclasses.fields(x):
                if f.metadata.get("digest", True) is False:
                    continue
                walk(getattr(x, f.name), getattr(y, f.name), f"{path}.{f.name}" if path else f.name, arr_ids, lab)
            return
        if isinstance(x, dict):
            kx, ky = list(x), list(y)
            if kx != ky and set(kx) == set(ky):
                add(f"{path}.<key order>", kx[:8], ky[:8], lab)
            for k in kx:
                if k in y:
                    walk(x[k], y[k], f"{path}[{k!r}]", None, _entity(x[k], k) or lab)
                else:
                    add(f"{path}[{k!r}]", x[k], "<missing>", _entity(x[k], k) or lab)
            for k in ky:
                if k not in x:
                    add(f"{path}[{k!r}]", "<missing>", y[k], _entity(y[k], k) or lab)
            return
        if isinstance(x, (list, tuple)):
            for i, (u, v) in enumerate(zip(x, y)):
                walk(u, v, f"{path}[{i}]", None, _entity(u, None) or lab)
            if len(x) != len(y):
                extra = x[len(y)] if len(x) > len(y) else y[len(x)]
                add(f"{path}.length", len(x), len(y), f"first unmatched: {extra!r}"[:200])
            return
        if isinstance(x, (set, frozenset)):
            if x != y:
                add(path, sorted(map(repr, x - y))[:8], sorted(map(repr, y - x))[:8], lab)
            return
        d = getattr(x, "__dict__", None)
        if d is not None:
            for k in d:
                walk(d[k], getattr(y, k, "<missing>"), f"{path}.{k}", None, lab)
            return
        slots = getattr(type(x), "__slots__", None)
        if slots:
            for k in slots:
                if hasattr(x, k):
                    walk(getattr(x, k), getattr(y, k, "<missing>"), f"{path}.{k}", None, lab)
            return
        if x != y:
            add(path, x, y, lab)

    walk(a, b, "")
    return out


def _entity(v: Any, key: Any) -> str:
    """A label for a container entry: towers (type, id), tasks / projectiles (kind, id, owner), events, actions."""
    tn = getattr(v, "type_name", None)
    if isinstance(tn, str):
        return f"tower {getattr(v, 'id', key)} ({tn}{tuple(getattr(v, 'upgrade_seq', ()))})"
    kind = getattr(v, "kind", None)
    if kind is not None and hasattr(v, "owner_tower"):
        return f"task {getattr(v, 'id', key)} ({kind}, owner tower {v.owner_tower})"
    if kind is not None and hasattr(v, "tick"):
        return f"event {getattr(kind, 'value', kind)} tick {v.tick}"
    act = getattr(v, "action", None)
    if act is not None and hasattr(v, "seq"):
        return f"action seq {v.seq} {type(act).__name__} tick {getattr(v, 'tick', '?')}"
    return ""


@dataclass
class Comparer:
    """Trace-view and state comparison of the two engines' current states."""

    gd: "GameData"
    tol: float = 0.0
    ignore: Sequence[str] = ()
    label_ignore: Sequence[tuple[str, str]] = ()
    state_limit: int = 200

    def __post_init__(self) -> None:
        from bloonsim.trace.sim_export import SimExporter

        self.ex = {"py": SimExporter(self.gd), "cpp": SimExporter(self.gd)}

    def view_diffs(self, py_ms: "MatchState", cpp_ms: "MatchState") -> dict[int, list["Difference"]]:
        from bloonsim.trace.sim_export import sim_frames
        from bloonsim.trace.view import Names, canonical, compare

        views = {}
        for k, ms in (("py", py_ms), ("cpp", cpp_ms)):
            ex = self.ex[k]
            frames = {fr.slot: fr for fr in sim_frames(ex, ms, (0, 1))}
            names = Names(ex.tower_names, ex.power_names, 0, 1)
            views[k] = {s: canonical(fr, names) for s, fr in frames.items()}
        out: dict[int, list[Difference]] = {}
        for s in (0, 1):
            diffs = [d for d in compare(views["py"][s], views["cpp"][s], tol=self.tol, ignore=self.ignore)
                     if not any(fnmatch.fnmatchcase(d.label or "", lg) and fnmatch.fnmatchcase(d.generic, pg)
                                for lg, pg in self.label_ignore)]
            if diffs:
                out[s] = diffs
        return out

    def explain(self, py: Any, cpp: Any) -> tuple[dict[int, list["Difference"]], list[tuple[str, Any, Any, str]]]:
        """(view differences per slot, state differences); both empty = equal up to the ignores."""
        if py.tick != cpp.tick or py.over != cpp.over:
            return {}, [("tick / result", (py.tick, py.state.result), (cpp.tick, cpp.state.result), "")]
        pms, cms = py.state, cpp.state
        return self.view_diffs(pms, cms), state_diffs(pms, cms, limit=self.state_limit, ignore=self.ignore)


# ------------------------------------------------------------------------------------------------------------------
# report
# ------------------------------------------------------------------------------------------------------------------

@dataclass
class ScanEntry:
    tick: int
    slot: int  # -1 = a state field (not in the trace view)
    path: str
    py: Any
    cpp: Any
    label: str
    count: int = 1
    last: int = 0


@dataclass
class EngineDiffReport:
    diverged: bool = False
    tick: int | None = None  # state.tick of the first divergent state (trace frame tick = tick - 1)
    slot: int | None = None  # first slot whose trace view differs (None: only state fields differ)
    view: dict[int, list["Difference"]] = field(default_factory=dict)
    state: list[tuple[str, Any, Any, str]] = field(default_factory=list)
    label: str = ""
    start_tick: int = 0
    last_tick: int = 0  # last state.tick compared
    checks: int = 0
    every: int = 0
    notes: list[str] = field(default_factory=list)
    scan: dict[tuple[int, str, tuple[str, ...]], ScanEntry] = field(default_factory=dict)
    fallback: Counter = field(default_factory=Counter)
    python_ticks: int = 0
    native_towers: str = ""
    strict_error: str = ""
    samples: list[tuple[int, str, str]] = field(default_factory=list)
    seconds: float = 0.0

    @property
    def differences(self) -> list["Difference"]:
        return self.view.get(self.slot, []) if self.slot is not None else []

    @property
    def first(self) -> "Difference | None":
        d = self.differences
        return d[0] if d else None

    def format(self, show: int = 20) -> str:
        from bloonsim.fast import format_counts

        L = [f"inputs: {self.label}",
             f"engines: real = py (Python reference), sim = cpp_full (C++ Rollout, native towers: {self.native_towers})",
             f"ticks {self.start_tick}..{self.last_tick}; {self.checks} checks (every {self.every} ticks, a mismatch "
             f"is bisected to the exact tick); {self.seconds:.1f}s"]
        L += [f"note: {n}" for n in self.notes]
        ran = self.last_tick - self.start_tick
        if self.python_ticks:
            L.append(f"cpp side: {ran - self.python_ticks} native ticks, {self.python_ticks} on Python: "
                     + format_counts(self.fallback))
        else:
            L.append(f"cpp side: all {ran} ticks native")
        if self.strict_error:
            L.append(f"STRICT: {self.strict_error}")
        if self.samples:
            bad = [s for s in self.samples if s[1] != s[2]]
            L.append(f"digest samples: {len(self.samples)} compared, {len(bad)} differ"
                     + (f" (first at state.tick {bad[0][0]})" if bad else ""))
        if not self.diverged:
            L.append("NO DIVERGENCE")
        else:
            L.append(f"FIRST DIVERGENCE: state.tick {self.tick} (after tick {self.tick - 1} ran; trace frame tick "
                     f"{self.tick - 1})" + (f", slot {self.slot}" if self.slot is not None else
                                            ", trace views identical (state fields only)"))
            f = self.first
            if f is not None:
                L.append(f"  entity: {f.label or f.path.split('.')[0]}")
                L.append(f"  field:  {f.path}")
                L.append(f"  real(py)={f.real!r}  sim(cpp)={f.sim!r}")
            elif self.state:
                p, a, b, lab = self.state[0]
                L.append(f"  field:  {p}" + (f"  [{lab}]" if lab else ""))
                L.append(f"  real(py)={a!r}  sim(cpp)={b!r}")
            n_view = sum(len(v) for v in self.view.values())
            if n_view:
                L.append(f"all differences in that frame ({n_view}):")
                k = 0
                for s in sorted(self.view):
                    for d in self.view[s]:
                        if k < show:
                            L.append(f"  s{s} {d}")
                        k += 1
                if n_view > show:
                    L.append(f"  ... {n_view - show} more")
            if self.state:
                L.append(f"state fields that differ ({len(self.state)}{'+' if len(self.state) >= 200 else ''}; "
                         "real=py sim=cpp):")
                for p, a, b, lab in self.state[:show]:
                    L.append(f"  {p}: real={_short(a)} sim={_short(b)}" + (f"  [{lab}]" if lab else ""))
                if len(self.state) > show:
                    L.append(f"  ... {len(self.state) - show} more")
        if self.scan:
            L.append(f"scan: {len(self.scan)} distinct differences (first tick, slot, field, count, last tick):")
            for e in self.scan.values():
                sl = f"s{e.slot}" if e.slot >= 0 else "st"
                L.append(f"  {e.tick:6d} {sl} {e.path}: real={_short(e.py)} sim={_short(e.cpp)} [{e.label}] "
                         f"n={e.count} last={e.last}")
        return "\n".join(L)


def _short(v: Any, n: int = 160) -> str:
    s = repr(v)
    return s if len(s) <= n else s[: n - 3] + "..."


# ------------------------------------------------------------------------------------------------------------------
# the run
# ------------------------------------------------------------------------------------------------------------------

def _digest(e: Any) -> str:
    from bloonsim.match.snapshot import state_digest

    return state_digest(e.state)


def diff_engines(inp: Inputs, gd: "GameData", *, every: int = 60, scan: bool = False, tol: float = 0.0,
                 ignore: Sequence[str] = (), label_ignore: Sequence[tuple[str, str]] = (), strict: bool = False,
                 native_towers: str | None = "all", sample_every: int = 0,
                 progress: Callable[[str], None] | None = None) -> EngineDiffReport:
    """Run ``inp`` on both engines and compare (see the module docstring). ``native_towers`` sets
    ``BLOONSIM_NATIVE_TOWERS`` for the run (None = leave the environment alone). ``sample_every``: also record the
    two digests every that many ticks (``EngineDiffReport.samples``; checks then happen at those ticks)."""
    from bloonsim import fast
    from bloonsim.fast import NativeRequired, bridge

    fast.require_extension()
    env_key = bridge.NATIVE_TOWERS_ENV
    old_env = os.environ.get(env_key)
    if native_towers is not None:
        os.environ[env_key] = native_towers
    t0 = time.perf_counter()
    every = max(1, int(sample_every or every))
    rep = EngineDiffReport(label=inp.label, start_tick=inp.state.tick, every=every, notes=list(inp.notes),
                           native_towers=os.environ.get(env_key) or ",".join(sorted(bridge.NATIVE_TOWER_TYPES))
                           or "none")
    cmp = Comparer(gd, tol=tol, ignore=ignore, label_ignore=label_ignore)
    try:
        py = _Lane(PyEngine(inp.state, gd), inp.actions)
        cpp = _Lane(CppEngine(inp.state, gd, strict=strict), inp.actions)
        ck = (py.clone(), cpp.clone())

        def equal_now(a: _Lane, b: _Lane) -> bool | tuple[dict, list]:
            if a.eng.tick == b.eng.tick and a.eng.over == b.eng.over and _digest(a.eng) == _digest(b.eng):
                return True
            v, s = cmp.explain(a.eng, b.eng)
            return True if (not v and not s) else (v, s)

        def record(v: dict, s: list, tick: int) -> None:
            rep.diverged, rep.tick, rep.view, rep.state = True, tick, v, s
            rep.slot = min(v) if v else None

        def scan_add(v: dict, s: list, tick: int) -> None:
            items = [(sl, d.generic, d.path, d.real, d.sim, d.label) for sl, ds in v.items() for d in ds]
            items += [(-1, generic_path(p), p, a, b, lab) for p, a, b, lab in s]
            for sl, gen, path, a, b, lab in items:
                types = tuple(_TYPE_RE.findall(lab or "")) if not gen.endswith(".length") else ()
                key = (sl, gen, types)
                e = rep.scan.get(key)
                if e is None:
                    rep.scan[key] = ScanEntry(tick, sl, path, a, b, lab, last=tick)
                else:
                    e.count += 1
                    e.last = tick

        end = inp.end_tick
        try:
            while True:
                tgt = min(end, (py.eng.tick // every + 1) * every)
                py.advance(tgt)
                cpp.advance(tgt)
                rep.checks += 1
                rep.last_tick = max(py.eng.tick, cpp.eng.tick)
                if sample_every:
                    rep.samples.append((rep.last_tick, _digest(py.eng), _digest(cpp.eng)))
                res = equal_now(py, cpp)
                if res is not True:
                    if not rep.diverged:  # bisect from the last equal checkpoint, tick by tick
                        a, b = ck[0].clone(), ck[1].clone()
                        while True:
                            nt = a.eng.tick + 1
                            a.advance(nt)
                            b.advance(nt)
                            r2 = equal_now(a, b)
                            if r2 is not True:
                                record(*r2, max(a.eng.tick, b.eng.tick))
                                break
                            if a.eng.tick >= py.eng.tick or a.eng.over or b.eng.over:
                                record(*res, rep.last_tick)  # pragma: no cover - the window always reproduces
                                break
                        if scan:
                            scan_add(rep.view, rep.state, rep.tick)
                    if scan:
                        if rep.last_tick != rep.tick:
                            scan_add(*res, rep.last_tick)
                    else:
                        break
                elif not rep.diverged:
                    ck = (py.clone(), cpp.clone())
                if progress is not None:
                    progress(f"tick {rep.last_tick}")
                if py.eng.tick >= end or py.eng.over or cpp.eng.over:
                    break
        except NativeRequired as e:
            rep.strict_error = str(e)
        r = cpp.eng.r
        rep.fallback = Counter(r.fallback_counts)
        rep.python_ticks = r.python_ticks
    finally:
        if native_towers is not None:
            if old_env is None:
                os.environ.pop(env_key, None)
            else:
                os.environ[env_key] = old_env
    rep.seconds = time.perf_counter() - t0
    return rep


# ------------------------------------------------------------------------------------------------------------------
# CLI
# ------------------------------------------------------------------------------------------------------------------

def _split(s: str | None) -> list[str]:
    return [x.strip() for x in (s or "").split(",") if x.strip()]


def _build_inputs(a: argparse.Namespace, gd: "GameData") -> tuple[Inputs, Any]:
    """The run's inputs; the second value is the recorded Python match of ``--match`` (else None)."""
    if a.zoo:
        return inputs_from_zoo(gd, a.zoo, ticks=a.ticks, tiers=a.tiers, round=a.round, map=a.map), None
    if a.replay:
        from bloonsim.players.replay import ReplayLog

        log = ReplayLog.load(Path(a.replay))
        if log.data_fingerprint and log.data_fingerprint != gd.fingerprint:
            raise SystemExit(f"{a.replay}: recorded with different game data")
        inp = inputs_from_log(log, gd, f"replay {a.replay}")
        if a.max_ticks:
            inp.end_tick = min(inp.end_tick, a.max_ticks)
        return inp, None
    if a.match:
        s0, _, s1 = a.match.partition(":")
        m = record_match(gd, a.map or "park", s0, s1 or s0, rounds=a.rounds, seed=a.seed, max_ticks=a.max_ticks)
        if a.save_log:
            from bloonsim.players.replay import ReplayLog

            ReplayLog.from_match(m).save(Path(a.save_log))
        inp = inputs_from_match(m, f"match {s0} vs {s1 or s0} on {a.map or 'park'} seed {a.seed} rounds<={a.rounds} "
                                   f"({len(m.action_log)} actions, {m.tick} ticks, recorded on Python)")
        return inp, m
    if a.scenario:
        from bloonsim.engine.phases import resolve

        got = resolve(a.scenario)(gd)
        st, acts = got if isinstance(got, tuple) else (got, [])
        return Inputs(st, list(acts), st.tick + (a.ticks or 600), f"scenario {a.scenario}"), None
    if a.loadout0 or a.loadout1:
        from bloonsim.match.config import Loadout, MatchConfig
        from bloonsim.match.match import new_state

        l0 = _split(a.loadout0) or _split(a.loadout1)
        l1 = _split(a.loadout1) or l0
        cfg = MatchConfig(map_name=a.map or "park", loadouts=(Loadout(tuple(l0), tuple(_split(a.powers0))),
                                                              Loadout(tuple(l1), tuple(_split(a.powers1)))),
                          seed=a.seed, max_round=a.rounds)
        st = new_state(cfg, gd)
        return Inputs(st, [], a.max_ticks or 6000, f"idle players on {cfg.map_name}: {l0} | {l1}"), None
    raise SystemExit("give one of --zoo, --match, --replay, --scenario, --loadout0/--loadout1 (or --list-zoos)")


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="diff_engines.py", description=__doc__.split("\n")[0])
    src = ap.add_argument_group("inputs")
    src.add_argument("--zoo", help="named scenario (tests/fast/zoos.py; --list-zoos)")
    src.add_argument("--list-zoos", action="store_true")
    src.add_argument("--match", metavar="S0:S1", help="scripted strategies recorded on Python, e.g. meta:meta")
    src.add_argument("--replay", help="bloonsim replay JSON (players.replay.ReplayLog)")
    src.add_argument("--scenario", metavar="MODULE:FUNCTION", help="function(gd) -> MatchState or (state, actions)")
    src.add_argument("--loadout0")
    src.add_argument("--loadout1")
    src.add_argument("--powers0")
    src.add_argument("--powers1")
    src.add_argument("--map", help="map (default park; overrides a zoo's map)")
    src.add_argument("--seed", type=int, default=13)
    src.add_argument("--rounds", type=int, default=15, help="--match / idle: MatchConfig.max_round (default 15)")
    src.add_argument("--tiers", type=int, help="zoo: upgrade tiers per tower")
    src.add_argument("--round", type=int, help="zoo: natural round")
    src.add_argument("--ticks", type=int, help="zoo / scenario: ticks to run (default: the zoo's)")
    src.add_argument("--max-ticks", type=int, help="stop after this state tick")
    src.add_argument("--save-log", metavar="JSON", help="--match: save the recorded replay log")
    cmp_ = ap.add_argument_group("comparison")
    cmp_.add_argument("--every", type=int, default=60, help="compare digests every N ticks (bisected on a mismatch)")
    cmp_.add_argument("--sample-digests", nargs="?", type=int, const=600, default=0, metavar="N",
                      help="CI: compare and list the digests every N ticks (default 600)")
    cmp_.add_argument("--digests-out", metavar="JSON", help="with --sample-digests: write {tick: [py, cpp]}")
    cmp_.add_argument("--scan", action="store_true", help="run to the end; list every distinct difference")
    cmp_.add_argument("--ignore", action="append", default=[], help="glob on generic view / state paths")
    cmp_.add_argument("--ignore-label", action="append", default=[], metavar="LABELGLOB::PATHGLOB")
    cmp_.add_argument("--tol", type=float, default=0.0, help="relative float tolerance in the trace view (0 = exact)")
    cmp_.add_argument("--native-towers", default="all", help="BLOONSIM_NATIVE_TOWERS for the C++ side (all | none | "
                                                             "A,B; 'env' keeps the environment)")
    cmp_.add_argument("--strict", action="store_true", help="a Python fallback tick on the C++ side is an error")
    cmp_.add_argument("--show", type=int, default=20)
    a = ap.parse_args(argv)

    from bloonsim import fast
    from bloonsim.data.gamedata import load_game_data

    gd = load_game_data()
    if a.list_zoos:
        from tests.fast.zoos import zoo_names

        print("\n".join(zoo_names(gd)))
        return 0
    if not fast.available():
        print(f"diff_engines: {fast.LOAD_ERROR}")
        return 2
    label_ignore = []
    for spec in a.ignore_label:
        if "::" not in spec:
            print(f"--ignore-label {spec!r}: expected LABELGLOB::PATHGLOB")
            return 2
        label_ignore.append(tuple(spec.split("::", 1)))
    try:
        inp, recorded = _build_inputs(a, gd)
    except (KeyError, ValueError, FileNotFoundError) as e:
        print(f"diff_engines: {e}")
        return 2
    if a.max_ticks:
        inp.end_tick = min(inp.end_tick, a.max_ticks)
    if recorded is not None:  # the action log must reproduce the recorded run on Python
        from bloonsim.match.snapshot import state_digest

        chk = _Lane(PyEngine(inp.state, gd), inp.actions)
        chk.advance(inp.end_tick)
        same = state_digest(chk.eng.state) == state_digest(recorded.state)
        inp.notes.append(f"replaying the log on Python reproduces the recorded run: {'yes' if same else 'NO'}")
        if not same:
            print("\n".join(f"note: {n}" for n in inp.notes))
            print("the action log does not reproduce the recorded Python run (a replay problem, not an engine one)")
            return 2
    rep = diff_engines(inp, gd, every=a.every, scan=a.scan, tol=a.tol, ignore=a.ignore, label_ignore=label_ignore,
                       strict=a.strict, native_towers=None if a.native_towers == "env" else a.native_towers,
                       sample_every=a.sample_digests)
    print(rep.format(a.show))
    if a.digests_out and rep.samples:
        Path(a.digests_out).write_text(json.dumps({str(t): [p, c] for t, p, c in rep.samples}, indent=1))
    if rep.strict_error:
        return 3
    return 1 if rep.diverged else 0


if __name__ == "__main__":
    sys.exit(main())
