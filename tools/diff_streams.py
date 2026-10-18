"""Bot-shaped action streams on both engines: the Python reference records, the full-tick C++ engine replays, the
state digests must be equal on every sampled tick.  [C6]

Streams (``StreamSpec.kind``):

* ``meta``: two ScriptedPlayers (``load_strategy("meta")`` for both, decisions every 6 ticks, as the golden matches)
  on a competitive map;
* ``random``: two :class:`RandomActionPlayer` (seeded; every 6 ticks, with probability ``p_act``, one action drawn
  from the whole catalogue: placements, upgrades, sales, targeting, aim points, abilities, tower commands, powers,
  sends, collection, bank withdrawals; bogus ids and illegal spots included, so rejected actions are exercised too).
  Loadouts: two random native tower types plus one random type from ``gd.player_towers`` per player; cash and lives
  raised so the stream keeps building.

How a stream runs (:func:`run_stream`):

1. Record on Python (``core="py"`` Match + ``runner.drive``, one tick at a time), keeping ``state_digest`` at every
   ``every``-th tick, at every tick right after an action was submitted (its apply tick), and at the last tick.
2. Replay the action log on the C++ engine (a ``fast.Rollout`` from the same start state; ``--native-towers``,
   default: the production native set) and compare the digest at every sampled tick.
3. On the first mismatch, ``tools/diff_engines.diff_engines`` reruns the inputs on both engines up to that tick and
   explains it (first divergent tick, slot, entity, field, real = py, sim = cpp). If that rerun finds no divergence,
   the Python replay of the log does not reproduce the recording (a replay problem, not an engine one).
4. The Rollout's fallback reasons (ticks it ran on Python) are checked against the allowlist
   ``tests/ci/known_fallbacks.json``: a reason no entry matches is NEW (a failure in ``tests/ci``); an entry recorded
   for a stream that ran but matched nothing is STALE (a warning: refresh the allowlist).

CLI (from the worktree root, through tools/venv_run.py)::

    diff_streams.py                                   # meta on the six competitive maps, seed 1, 6 rounds
    diff_streams.py --maps park,mine --seeds 1,2,3 --rounds 20 --every 60
    diff_streams.py --kind random --maps park,the_rift --seeds 1 --max-ticks 3000
    diff_streams.py --preset fast|slow                # exactly what tests/ci/test_engine_diff_streams.py runs
    diff_streams.py --preset fast --update-allowlist  # rewrite tests/ci/known_fallbacks.json from the runs

Prints one row per stream (ticks, actions accepted / submitted, samples, native-tick share, fallback ticks, result)
and the fallback reasons with their allowlist status. Exit: 0 all equal and no new reason, 1 a divergence, 4 a new
fallback reason (only divergences count with ``--no-allowlist``), 2 usage error.
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import fnmatch
import json
import os
import random
import re
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterator, Sequence

_REPO = Path(__file__).resolve().parents[1]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))
_TOOLS = Path(__file__).resolve().parent
if str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import diff_engines as de  # noqa: E402

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.match import Match

#: the competitive map pool (Battles ranked rotation)
COMPETITIVE_MAPS = ("park", "hydro_dam", "mine", "interchange", "swamp", "the_rift")
ALLOWLIST = _REPO / "tests" / "ci" / "known_fallbacks.json"
#: random streams: power categories activated from the start; the others (Track / Tower powers: Python only until
#: package 8) only in the late part of the stream, with the tower types outside the native set. Widen when they land.
EARLY_POWER_CATEGORIES = ("Bloon",)


# ------------------------------------------------------------------------------------------------------------------
# streams
# ------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class StreamSpec:
    kind: str  # "meta" | "random"
    map: str
    seed: int
    rounds: int | None = None  # MatchConfig.max_round
    max_ticks: int | None = None
    every: int = 60
    decision_ticks: int = 6
    p_act: float = 0.6  # random: chance that a decision submits an action

    @property
    def id(self) -> str:
        return f"{self.kind}:{self.map}:s{self.seed}:r{self.rounds or '-'}:t{self.max_ticks or '-'}"


#: tests/ci/test_engine_diff_streams.py runs these (fast: tools/ci_local.py; slow: -m slow)
PRESETS: dict[str, list[StreamSpec]] = {
    "fast": [StreamSpec("meta", m, 1, rounds=6) for m in COMPETITIVE_MAPS]
    # seeds whose loadouts stay mostly native (park 3: 77.5 %, the_rift 5: 97.8 % of the C++-side ticks after the
    # sweep's PACKAGE9 types joined the native set; random_loadout draws from the native set, so a set change re-rolls
    # the loadouts: the_rift 2 became Cobra-heavy, 1.2 %)
    + [StreamSpec("random", m, s, max_ticks=2400) for m, s in (("park", 3), ("the_rift", 5))],
    "slow": [StreamSpec("meta", m, s, rounds=18) for m in COMPETITIVE_MAPS for s in (1, 2, 3)]
    + [StreamSpec("random", m, s, max_ticks=9000) for m in ("park", "the_rift") for s in (1, 2, 3)],
}


class RandomActionPlayer:
    """A seeded random player that sees the recording Match (test harness, not a fair player): every decision it
    submits, with probability ``p_act``, one action from the whole catalogue. Placements try a few random spots and
    keep the first legal one (else an illegal one); about 5 % of tower ids are bogus."""

    def __init__(self, m: "Match", side: int, gd: "GameData", seed: int, p_act: float = 0.6,
                 late_after: int = 0) -> None:
        self.m, self.side, self.gd, self.p_act = m, side, gd, p_act
        #: before this tick, placements use only the loadout's native tower types and powers only
        #: EARLY_POWER_CATEGORIES (what the C++ engine refuses outright joins in the last part of the stream)
        self.late_after = late_after
        self.rng = random.Random(seed * 1009 + side)

    def reset(self, info: Any) -> None:
        pass

    def act(self, obs: Any) -> list[Any]:
        if self.rng.random() >= self.p_act:
            return []
        return [self._one()]

    # ---- helpers ----
    def _xy(self) -> tuple[float, float]:
        from bloonsim import constants as C

        return (round(self.rng.uniform(4.0, C.SIDE_WIDTH - 4.0), 1), round(self.rng.uniform(4.0, C.SIDE_HEIGHT - 4.0), 1))

    def _towers(self) -> list[Any]:
        side = self.m.state.sides[self.side]
        return [t for t in side.towers.values() if t.kind == "tower" and t.owner == self.side]

    def _tid(self, towers: list[Any]) -> int:
        if not towers or self.rng.random() < 0.05:
            return 9999 + self.rng.randrange(50)
        return self.rng.choice(towers).id

    def _one(self) -> Any:
        from bloonsim.engine.placement import can_place
        from bloonsim.match import actions as A

        rng, ms, gd = self.rng, self.m.state, self.gd
        towers = self._towers()
        roll = rng.random()
        if roll < 0.20 or not towers:
            lo = ms.config.loadouts[self.side].towers
            if ms.tick < self.late_after:  # types outside the native set join in the last part of the stream
                from bloonsim.fast import bridge

                lo = tuple(t for t in lo if bridge.tower_type_native(t)) or lo
            typ = rng.choice(lo)
            x, y = self._xy()
            for _ in range(10):
                if can_place(ms.sides[self.side], gd, ms.config.map_name, typ, x, y).ok:
                    break
                x, y = self._xy()
            return A.PlaceTower(typ, x, y)
        if roll < 0.42:
            return A.UpgradeTower(self._tid(towers), rng.randrange(2))
        if roll < 0.49:
            tid = self._tid(towers)
            t = ms.sides[self.side].towers.get(tid)
            td = gd.towers.get(t.type_name) if t is not None else None
            modes = tuple(getattr(td, "available_target_modes", ()) or ()) or ("First", "Last", "Close", "Strong")
            return A.SetTargeting(tid, rng.choice(modes + ("Bogus",)) if rng.random() < 0.95 else "Bogus")
        if roll < 0.52:
            x, y = self._xy()
            return A.SetAimPoint(self._tid(towers), x, y)
        if roll < 0.60:
            tid = self._tid(towers)
            if rng.random() < 0.3:
                return A.UseAbility(tid, target_tower_id=self._tid(towers))
            return A.UseAbility(tid)
        if roll < 0.62:
            tid = self._tid(towers)
            if rng.random() < 0.5:
                return A.TowerCommand(tid, "flight_mode", (rng.choice(("FollowPlayer", "LockInPlace", "Patrol",
                                                                        "Pursuit")),))
            x, y = self._xy()
            return A.TowerCommand(tid, "move_target", (x, y))
        if roll < 0.66 and ms.tick > 900:
            return A.SellTower(self._tid(towers))
        if roll < 0.72:
            powers = tuple(gd.rules.forced_powers or ()) or tuple(gd.powers)
            if ms.tick < self.late_after:  # non-Bloon powers (Python only until package 8) join late
                powers = tuple(p for p in powers if getattr(gd.powers.get(p), "category", "") in EARLY_POWER_CATEGORIES
                               ) or powers
            name = rng.choice(powers)
            pd = gd.powers.get(name)
            mode = getattr(pd, "placement_mode", "")
            if mode == "Tower":
                x, y = self._xy()
                return A.ActivatePower(name, x, y)
            if mode == "TargetTower":
                return A.ActivatePower(name, target_tower_id=self._tid(towers))
            return A.ActivatePower(name)
        if roll < 0.74:
            x, y = self._xy()
            return rng.choice((A.CollectAt, A.HoverCollect, A.SetCursor))(x, y)
        if roll < 0.75:
            return A.WithdrawBank(self._tid(towers))
        s = rng.choice(gd.sends)
        return A.SendBloons(s.name, camo=rng.random() < 0.15, regrow=rng.random() < 0.15)


def random_loadout(gd: "GameData", rng: random.Random) -> tuple[str, ...]:
    """Two native tower types and one from the whole catalogue (``gd.player_towers``), distinct."""
    from bloonsim.fast import bridge

    allt = sorted(gd.player_towers) or sorted(gd.towers)
    native = [t for t in allt if bridge.tower_type_native(t)] or allt
    lo = rng.sample(native, min(2, len(native)))
    rest = [t for t in allt if t not in lo]
    if rest:
        lo.append(rng.choice(rest))
    return tuple(lo)


@dataclass
class Recording:
    spec: StreamSpec
    match: Any
    start: Any  # the start MatchState (clone)
    actions: list[tuple[int, Any]]  # (submit tick, StampedAction) in seq order
    digests: dict[int, str]
    seconds: float


def record(gd: "GameData", spec: StreamSpec) -> Recording:
    """Step 1: the stream on the Python reference, digests at the sample ticks."""
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players
    from bloonsim.match.snapshot import clone_state

    t0 = time.perf_counter()
    if spec.kind == "meta":
        from bloonsim.players.scripted import ScriptedPlayer

        a = b = de.strategy("meta")
        cfg = MatchConfig(map_name=spec.map, loadouts=(Loadout(tuple(a.towers)), Loadout(tuple(b.towers))),
                          seed=spec.seed, max_round=spec.rounds, core="py")
        m = Match.new(cfg, gd)
        players: tuple[Any, Any] = (ScriptedPlayer(a, gd=gd), ScriptedPlayer(b, gd=gd))
    elif spec.kind == "random":
        rng = random.Random(spec.seed)
        lo = (random_loadout(gd, rng), random_loadout(gd, rng))
        cfg = MatchConfig(map_name=spec.map, loadouts=(Loadout(lo[0]), Loadout(lo[1])), seed=spec.seed,
                          max_round=spec.rounds, core="py")
        m = Match.new(cfg, gd)
        for p in m.state.players:
            p.lives = 10 ** 6
            p.cash = 12000.0
        late = int(0.6 * spec.max_ticks) if spec.max_ticks else 6000
        players = (RandomActionPlayer(m, 0, gd, spec.seed, spec.p_act, late),
                   RandomActionPlayer(m, 1, gd, spec.seed, spec.p_act, late))
    else:
        raise ValueError(f"unknown stream kind {spec.kind!r} (meta | random)")
    start = clone_state(m.state)
    slots = (PlayerSlot(players[0], decision_period_ticks=spec.decision_ticks),
             PlayerSlot(players[1], decision_period_ticks=spec.decision_ticks))
    start_players(m, slots)
    every = max(1, spec.every)
    digests: dict[int, str] = {}
    end = spec.max_ticks
    while m.result is None and (end is None or m.tick < end):
        n0 = len(m.action_log)
        drive(m, slots, 1)
        if len(m.action_log) != n0 or m.tick % every == 0:
            digests[m.tick] = m.digest()
    digests[m.tick] = m.digest()
    acts = sorted(m.action_log, key=lambda e: e[1].seq)
    return Recording(spec, m, start, acts, digests, time.perf_counter() - t0)


@contextlib.contextmanager
def native_towers_env(native_towers: str | None) -> Iterator[None]:
    """``BLOONSIM_NATIVE_TOWERS`` for the C++ side: ``"default"`` = unset (the production native set), None / "env" =
    leave the environment, anything else = that value (``all``, ``none``, ``A,B``)."""
    from bloonsim.fast import bridge

    key = bridge.NATIVE_TOWERS_ENV
    old = os.environ.get(key)
    if native_towers not in (None, "env"):
        if native_towers == "default":
            os.environ.pop(key, None)
        else:
            os.environ[key] = native_towers
    try:
        yield
    finally:
        if native_towers not in (None, "env"):
            if old is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old


@dataclass
class StreamResult:
    spec: StreamSpec
    ticks: int = 0
    start_tick: int = 0
    actions: int = 0
    accepted: int = 0
    action_kinds: Counter = field(default_factory=Counter)
    samples: int = 0
    mismatch: int | None = None  # first sampled state.tick whose digests differ
    report: str = ""  # diff_engines breakdown of the divergence
    fallback: Counter = field(default_factory=Counter)  # FallbackReason -> Python ticks on the C++ side
    python_ticks: int = 0
    seconds_py: float = 0.0
    seconds_cpp: float = 0.0
    loadouts: tuple = ()

    @property
    def ran(self) -> int:
        return self.ticks - self.start_tick

    @property
    def native_share(self) -> float:
        return (self.ran - self.python_ticks) / self.ran if self.ran else 1.0

    @property
    def ok(self) -> bool:
        return self.mismatch is None


def replay_cpp(gd: "GameData", rec: Recording, res: StreamResult, *, native_towers: str | None = "default",
               explain: bool = True) -> None:
    """Step 2-3: replay the log on the C++ engine, compare the sampled digests, explain the first mismatch."""
    from bloonsim import fast

    fast.require_extension()
    t0 = time.perf_counter()
    with native_towers_env(native_towers):
        lane = de._Lane(de.CppEngine(rec.start, gd), rec.actions)
        for T in sorted(rec.digests):
            lane.advance(T)
            res.samples += 1
            e = lane.eng
            if e.tick != T or e.r.digest() != rec.digests[T]:
                res.mismatch = T
                break
        r = lane.eng.r
        res.fallback = Counter(r.fallback_counts)
        res.python_ticks = r.python_ticks
        res.seconds_cpp = time.perf_counter() - t0
        if res.mismatch is not None and explain:
            inp = de.Inputs(rec.start, list(rec.actions), res.mismatch, f"stream {rec.spec.id}")
            rep = de.diff_engines(inp, gd, every=rec.spec.every, native_towers=None)
            txt = rep.format(30)
            if not rep.diverged:
                txt += ("\nthe C++ replay differs from the RECORDED digests at state.tick "
                        f"{res.mismatch}, but a fresh Python replay of the log matches the C++ engine: the action "
                        "log does not reproduce the recording (a replay problem, not an engine one)")
            res.report = txt


def run_stream(gd: "GameData", spec: StreamSpec, *, native_towers: str | None = "default",
               explain: bool = True) -> StreamResult:
    rec = record(gd, spec)
    m = rec.match
    res = StreamResult(spec, ticks=m.tick, start_tick=rec.start.tick, actions=len(rec.actions),
                       seconds_py=rec.seconds, loadouts=tuple(lo.towers for lo in m.state.config.loadouts))
    for ar in m.state.action_results:
        res.action_kinds[(type(ar.action).__name__, bool(ar.accepted))] += 1
        res.accepted += bool(ar.accepted)
    replay_cpp(gd, rec, res, native_towers=native_towers, explain=explain)
    return res


# ------------------------------------------------------------------------------------------------------------------
# allowlist
# ------------------------------------------------------------------------------------------------------------------

def load_allowlist(path: Path = ALLOWLIST) -> list[dict[str, Any]]:
    """The entries of ``known_fallbacks.json`` (``{"kind", "detail" (fnmatch glob), "streams", "note"}``)."""
    if not path.is_file():
        return []
    return list(json.loads(path.read_text()).get("entries", []))


def entry_matches(e: dict[str, Any], reason: Any) -> bool:
    kind = getattr(reason, "kind", "?")
    detail = getattr(reason, "detail", str(reason))
    return e.get("kind") == kind and fnmatch.fnmatchcase(detail, e.get("detail", "*"))


def classify(counts: "Counter[Any]", allow: Sequence[dict[str, Any]]) -> tuple[dict[Any, int], set[int]]:
    """(reasons no entry matches -> ticks, indices of the entries that matched something)."""
    new: dict[Any, int] = {}
    used: set[int] = set()
    for r, n in counts.items():
        hit = [i for i, e in enumerate(allow) if entry_matches(e, r)]
        if hit:
            used.update(hit)
        else:
            new[r] = n
    return new, used


def stale_entries(allow: Sequence[dict[str, Any]], results: Sequence[StreamResult]) -> list[dict[str, Any]]:
    """Entries recorded for a stream that ran here, matched by no fallback reason of any run."""
    ran = {r.spec.id for r in results}
    used: set[int] = set()
    for r in results:
        used |= classify(r.fallback, allow)[1]
    return [e for i, e in enumerate(allow) if i not in used and ran & set(e.get("streams", ()))]


def _glob_escape(s: str) -> str:
    return "".join(f"[{c}]" if c in "*?[]" else c for c in s)


def allow_pattern(kind: str, detail: str) -> str:
    """The allowlist glob for a new reason: the detail escaped; a ``spec`` reason's upgrade sequence becomes ``(*)``
    (``BombTower(1, 1, 1, 0): task:TimerFire`` -> ``BombTower(*): task:TimerFire``: one entry per tower type and
    cause, whatever order the stream bought the tiers in)."""
    pat = _glob_escape(detail)
    if kind == "spec":
        pat = re.sub(r"^(\w+)\([0-9, ]*\)", r"\1(*)", pat)
    return pat


def update_allowlist(results: Sequence[StreamResult], path: Path = ALLOWLIST) -> list[dict[str, Any]]:
    """Rewrite the allowlist from ``results``: every reason seen gets an entry (existing matching entries keep their
    glob and note) with the streams it showed up in; entries of streams that did not run here are kept; an entry
    whose streams all ran without it is dropped, and so are stream ids no preset has any more."""
    allow = load_allowlist(path)
    ran = {r.spec.id for r in results}
    seen: dict[int, set[str]] = {}
    new: dict[tuple[str, str], set[str]] = {}
    for res in results:
        for reason in res.fallback:
            hit = [i for i, e in enumerate(allow) if entry_matches(e, reason)]
            if hit:
                for i in hit:
                    seen.setdefault(i, set()).add(res.spec.id)
            else:
                new.setdefault((reason.kind, allow_pattern(reason.kind, reason.detail)), set()).add(res.spec.id)
    preset_ids = {s.id for v in PRESETS.values() for s in v} | ran
    out = []
    for i, e in enumerate(allow):
        streams = ((set(e.get("streams", ())) & preset_ids) - ran) | seen.get(i, set())
        if streams:
            out.append({**e, "streams": sorted(streams)})
    for (kind, detail), streams in sorted(new.items()):
        out.append({"kind": kind, "detail": detail, "streams": sorted(streams), "note": ""})
    out.sort(key=lambda e: (e["kind"], e["detail"]))
    doc = {"about": "Fallback reasons (C++-side ticks run on Python) still expected in the CI engine-diff streams "
                    "(tests/ci/test_engine_diff_streams.py, tools/diff_streams.py). kind = FallbackReason.kind, "
                    "detail = fnmatch glob on FallbackReason.detail, streams = StreamSpec ids it was seen in. A reason "
                    "no entry matches fails the tests; an entry whose streams ran without it is reported stale. "
                    "Refresh: tools/diff_streams.py --preset fast --update-allowlist (and --preset slow).",
           "entries": out}
    path.write_text(json.dumps(doc, indent=1) + "\n")
    return out


# ------------------------------------------------------------------------------------------------------------------
# report
# ------------------------------------------------------------------------------------------------------------------

def format_table(results: Sequence[StreamResult], allow: Sequence[dict[str, Any]] | None = None) -> str:
    L = [f"{'stream':34s} {'ticks':>6s} {'acts ok/all':>11s} {'samples':>7s} {'native':>7s} {'py ticks':>8s} "
         f"{'py s':>6s} {'cpp s':>6s}  result"]
    for r in results:
        L.append(f"{r.spec.id:34s} {r.ran:6d} {r.accepted:5d}/{r.actions:<5d} {r.samples:7d} {r.native_share:7.1%} "
                 f"{r.python_ticks:8d} {r.seconds_py:6.1f} {r.seconds_cpp:6.1f}  "
                 + ("equal" if r.ok else f"DIVERGED at state.tick {r.mismatch}"))
    by_map: dict[str, list[int]] = {}
    for r in results:
        a = by_map.setdefault(f"{r.spec.kind}:{r.spec.map}", [0, 0])
        a[0] += r.ran
        a[1] += r.python_ticks
    L.append("native-tick share per map: " + ", ".join(
        f"{k} {(n - p) / n if n else 1:.1%}" for k, (n, p) in by_map.items()))
    total: Counter = Counter()
    where: dict[Any, set[str]] = {}
    for r in results:
        for reason, n in r.fallback.items():
            total[reason] += n
            where.setdefault(reason, set()).add(r.spec.id)
    if total:
        L.append("fallback reasons (Python ticks on the C++ side):")
        for reason, n in sorted(total.items(), key=lambda kv: -kv[1]):
            st = ""
            if allow is not None:
                st = "known" if any(entry_matches(e, reason) for e in allow) else "NEW"
            L.append(f"  {n:7d}  [{st}] {getattr(reason, 'label', reason)}  ({len(where[reason])} streams)")
    else:
        L.append("fallback reasons: none (every C++-side tick native)")
    if allow is not None:
        for e in stale_entries(allow, results):
            L.append(f"  allowlist stale: {e['kind']}: {e['detail']} (expected in {', '.join(e.get('streams', []))})")
    return "\n".join(L)


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="diff_streams.py", description=__doc__.split("\n")[0])
    ap.add_argument("--preset", choices=sorted(PRESETS), help="the stream set of tests/ci (overrides the others)")
    ap.add_argument("--kind", choices=("meta", "random"), default="meta")
    ap.add_argument("--maps", default=",".join(COMPETITIVE_MAPS))
    ap.add_argument("--seeds", default="1")
    ap.add_argument("--rounds", type=int, default=6, help="MatchConfig.max_round (0 = none)")
    ap.add_argument("--max-ticks", type=int, default=0, help="stop recording at this tick (0 = none; random: 3000)")
    ap.add_argument("--every", type=int, default=60, help="digest sample period (plus every action tick)")
    ap.add_argument("--native-towers", default="default",
                    help="C++ side: default (production set) | all | none | A,B | env")
    ap.add_argument("--allowlist", default=str(ALLOWLIST))
    ap.add_argument("--no-allowlist", action="store_true", help="do not judge fallback reasons")
    ap.add_argument("--update-allowlist", action="store_true", help="rewrite the allowlist from these runs")
    a = ap.parse_args(argv)

    from bloonsim import fast
    from bloonsim.data.gamedata import load_game_data

    if not fast.available():
        print(f"diff_streams: {fast.LOAD_ERROR}")
        return 2
    if a.preset:
        specs = list(PRESETS[a.preset])
    elif a.update_allowlist:
        print("diff_streams: --update-allowlist needs --preset (the allowlist records the tests/ci streams)")
        return 2
    else:
        maps = de._split(a.maps)
        bad = [m for m in maps if not m]
        if bad or not maps:
            print("diff_streams: --maps is empty")
            return 2
        mt = a.max_ticks or (3000 if a.kind == "random" else 0)
        specs = [StreamSpec(a.kind, m, int(s), rounds=a.rounds or None, max_ticks=mt or None, every=a.every)
                 for m in maps for s in de._split(a.seeds)]
    gd = load_game_data()
    results = []
    for sp in specs:
        r = run_stream(gd, sp, native_towers=a.native_towers)
        print(f"{sp.id}: {r.ran} ticks, {'equal' if r.ok else f'DIVERGED at {r.mismatch}'}, native "
              f"{r.native_share:.1%}; loadouts {' | '.join(','.join(lo) for lo in r.loadouts)}"
              + (f"; fallback: {fast.format_counts(r.fallback, 6)}" if r.fallback else ""), flush=True)
        results.append(r)
    path = Path(a.allowlist)
    allow = None if a.no_allowlist else load_allowlist(path)
    print(format_table(results, allow))
    for r in results:
        if not r.ok:
            print(f"\n==== {r.spec.id} ====\n{r.report}")
    if a.update_allowlist:
        out = update_allowlist(results, path)
        print(f"allowlist rewritten: {path} ({len(out)} entries)")
        allow = out
    if any(not r.ok for r in results):
        return 1
    if allow is not None and any(classify(r.fallback, allow)[0] for r in results):
        return 4
    return 0


if __name__ == "__main__":
    sys.exit(main())
