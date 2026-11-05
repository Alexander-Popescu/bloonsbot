"""[T11] Targeting modes and flight paths chosen by the engine (decision overhaul T11; owner 2026-11-05: "you take
into account best targeting modes for each tower in its placement / type / upgrades right including pathing for
ace?").

Before this module a targeting change came only from a pro line's step or the book's pick, and the Ace's spot was
scored on its default figure-8 (``DefaultFlightPath`` 0) only.

* :func:`best_mode`: for one placed tower, fork each of its options against the current field (our bloons on the
  field, the waves queued against us, the natural round for ``horizon_s``; the opponent sends nothing more) with the
  real engine (``fast.rollout.Rollout``, in-process, native), and pick the one that loses the fewest lives, then
  pops the most (the least RBE left on our field at the horizon, ``features.bloon_rbe``: every fork spawns the same
  bloons, so the difference is what was popped; the cash gain is no measure: it was equal to the dollar in every
  fork on the m6 positions). Options: the tower's targeting modes (``match.allowed_target_modes``: the
  mode list the targeting box cycles) and, for a plane that follows a path (the Ace: ``engine.aircraft.unit_paths``
  0 = vertical figure-8, 1 = horizontal figure-8, 2 = circle), its three flight paths (``TowerCommand
  flight_path <delta>``, the Ace's path button). Paths first (with the current mode), then the modes on the best
  path: at most ``max_forks`` forks (the current setting is the first). A tie keeps the current setting (or the
  ``prefer_path`` of the spot planner, when the forks cannot tell the paths apart, e.g. an empty field).
* :func:`path_offsets` / :func:`path_coverage_offsets`: the pattern offsets of each flight path, so the spot scorer
  (``players.scripted.SpotPlanner.pattern_coverage``) takes the best path per spot and records it.
* :class:`AutoTargeting`: the player's hook (``SearchPlayer._targeting_pending``, behaviour ``targeting.auto``):
  after a placement or an upgrade shows in the State (a new tower id, new tiers), :func:`best_mode` on the belief;
  a different best -> one ``SetTargeting`` (the live enactor clicks the targeting box until it reads the mode; the
  cycle direction and count are logged) and / or one ``TowerCommand flight_path`` (simulator only: the live
  enactor has no input for it, ``live.enact.UNSUPPORTED``; live, :func:`best_mode` ranks no paths at all, so a path
  change never wins a live choice). At most once per round per tower; one log line each.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Sequence

import numpy as np

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.state import MatchState

#: fork horizon (s) and fork cap of one tower's evaluation
HORIZON_S = 20.0
MAX_FORKS = 6
#: a different setting must leave less than this much less RBE on our field at the horizon (same lives) to replace
#: the current one
TIE_RBE = 0.5
#: towers whose targeting does nothing for the defence
NO_TARGET_TYPES = frozenset({"BananaFarm", "MonkeyVillage"})


# ---------------------------------------------------------------------------------------------- flight paths

def n_paths() -> int:
    from bloonsim.engine import aircraft as air

    return len(air.unit_paths())


def _resampled(idx: int, radius: float, step: float) -> np.ndarray:
    """The unit path ``idx`` scaled by ``radius``, resampled uniformly in path length (``maps_ai.spots.aircraft_reach``
    does the same for ``DefaultFlightPath``)."""
    from bloonsim.engine import aircraft as air

    p = air.unit_paths()[idx]
    pts = np.asarray(p.pts, dtype=np.float64) * radius
    cum = np.asarray(p.cum, dtype=np.float64) * radius
    n = max(8, int(math.ceil(cum[-1] / step)))
    d = (np.arange(n) + 0.5) * (cum[-1] / n)
    return np.stack([np.interp(d, cum, pts[:, 0]), np.interp(d, cum, pts[:, 1])], axis=1)


def _unit_norm(idx: int) -> float:
    from bloonsim.engine import aircraft as air

    pts = np.asarray(air.unit_paths()[idx].pts, dtype=np.float64)
    return float(np.hypot(pts[:, 0], pts[:, 1]).max())


def path_offsets(ar: Any) -> tuple[tuple[int, np.ndarray], ...]:
    """Per flight path ``(index, offsets)`` of the plane ``ar`` (``maps_ai.spots.AircraftReach``) around its runway,
    index order. A plane that follows no path (Heli: FollowPlayer) has one entry, ``(-1, ar.offsets)``. The radius is
    recovered from ``ar``: the default path is the unit path whose resampling at ``pattern_radius / its max norm``
    reproduces ``ar.offsets``."""
    from bloonsim.maps_ai.spots import AIRCRAFT_PATTERN_STEP

    offs = np.asarray(ar.offsets, dtype=np.float64)
    if ar.mode != "FollowPath" or float(ar.pattern_radius) <= 0.0:
        return ((-1, offs),)
    n = n_paths()
    radius = None
    for d in range(n):
        r = float(ar.pattern_radius) / _unit_norm(d)
        cand = _resampled(d, r, AIRCRAFT_PATTERN_STEP)
        if cand.shape == offs.shape and np.allclose(cand, offs, atol=1e-6):
            radius = r
            break
    if radius is None:
        return ((-1, offs),)
    return tuple((i, _resampled(i, radius, AIRCRAFT_PATTERN_STEP)) for i in range(n))


# ---------------------------------------------------------------------------------------------- the forks

@dataclass
class ModeChoice:
    """One tower's evaluation. ``table``: ``(label, lives lost, RBE left on our field at the horizon)`` per fork, the
    current setting first.
    ``mode`` / ``path``: the best (equal to ``cur_mode`` / ``cur_path`` when nothing beats them; ``path`` None for a
    tower without a flight path)."""

    tower_id: int
    type_name: str
    cur_mode: str | None
    cur_path: int | None
    mode: str | None
    path: int | None
    table: list[tuple[str, int, float]] = field(default_factory=list)
    forks: int = 0
    wall_ms: float = 0.0
    reason: str = ""
    modes: tuple[str, ...] = ()

    @property
    def changed(self) -> bool:
        return self.mode != self.cur_mode or self.path != self.cur_path

    def actions(self, *, paths: bool = True) -> list[Any]:
        """The actions that reach the best setting from the current one (a path change first)."""
        from bloonsim.match.actions import SetTargeting, TowerCommand

        out: list[Any] = []
        if paths and self.path is not None and self.cur_path is not None and self.path != self.cur_path:
            out.append(TowerCommand(self.tower_id, "flight_path", ((self.path - self.cur_path) % n_paths(),)))
        if self.mode is not None and self.mode != self.cur_mode:
            out.append(SetTargeting(self.tower_id, self.mode))
        return out

    def cycle(self) -> tuple[str, int]:
        """The targeting box presses from the current mode to the best one: ("next" | "prev", count), the shorter way
        round the mode list (``PrevTargetMode`` / ``NextTargetMode``)."""
        ms = list(self.modes)
        if self.mode is None or self.cur_mode not in ms or self.mode not in ms or self.mode == self.cur_mode:
            return ("next", 0)
        fwd = (ms.index(self.mode) - ms.index(self.cur_mode)) % len(ms)
        back = len(ms) - fwd
        return ("next", fwd) if fwd <= back else ("prev", back)

    def line(self) -> str:
        rows = ", ".join(f"{lb} {lost}/{left:.0f}" for lb, lost, left in self.table)
        mode = f"{self.cur_mode}->{self.mode}" if self.mode != self.cur_mode else f"{self.cur_mode}"
        path = "" if self.path is None else (f" path {self.cur_path}->{self.path}" if self.path != self.cur_path
                                             else f" path {self.path}")
        d, k = self.cycle()
        cyc = f" ({k}x {d})" if k else ""
        return (f"targeting {self.type_name}#{self.tower_id}: {mode}{cyc}{path} [{self.reason}; lives lost / RBE left: "
                f"{rows}; {self.forks} forks {self.wall_ms:.0f} ms]")


def _owner(state: "MatchState", tower_id: int) -> int:
    for i, sd in enumerate(state.sides):
        if tower_id in sd.towers:
            return i
    raise KeyError(f"no tower {tower_id}")


def _plane(state: "MatchState", side: int, t: Any) -> Any:
    """The tower's first path-following aircraft (the Ace's plane), else None."""
    from bloonsim.engine import aircraft as air

    sd = state.sides[side]
    for cid in getattr(t, "children", ()) or ():
        c = sd.towers.get(cid)
        if c is None or c.kind != "aircraft":
            continue
        st = air.state(c)
        if st is not None and st.mode == air.FOLLOW_PATH and st.custom_path is None and not st.use_target_path:
            return st
        return None
    return None


def tower_options(state: "MatchState", gd: "GameData", tower_id: int) -> tuple[tuple[str, ...], int | None]:
    """The tower's targeting modes (empty when it has one mode or no say) and its plane's current path (None: no
    path to choose)."""
    from bloonsim.match.match import allowed_target_modes

    me = _owner(state, tower_id)
    t = state.sides[me].towers[tower_id]
    modes: tuple[str, ...] = ()
    if t.type_name not in NO_TARGET_TYPES:
        modes = tuple(str(m) for m in allowed_target_modes(state, gd, t))
        if len(modes) < 2:
            modes = ()
    st = _plane(state, me, t)
    return modes, (int(st.path_index) if st is not None else None)


def best_mode(state: "MatchState", tower_id: int, horizon_s: float = HORIZON_S, *, gd: "GameData | None" = None,
              max_forks: int = MAX_FORKS, prefer_path: int | None = None, paths: bool = True) -> ModeChoice:
    """The best targeting mode / flight path of ``tower_id`` on ``state`` (see the module doc). ``gd`` defaults to
    the shipped game data. Forks run in-process on the native engine (a Python fallback is slower, not wrong).
    ``paths`` False: the flight paths are not ranked (the live bot: no enactable flight path input), only the
    modes on the current path."""
    from bloonsim.fast.rollout import Rollout
    from bloonsim.match.actions import SetTargeting, TowerCommand

    if gd is None:
        from bloonsim.data.gamedata import load_game_data

        gd = load_game_data()
    t0 = time.perf_counter()
    me = _owner(state, tower_id)
    t = state.sides[me].towers[tower_id]
    modes, cur_path = tower_options(state, gd, tower_id)
    cur_mode = str(t.targeting) if t.targeting is not None else None
    ch = ModeChoice(tower_id=int(tower_id), type_name=str(t.type_name), cur_mode=cur_mode, cur_path=cur_path,
                    mode=cur_mode, path=cur_path, modes=modes)
    if not modes and (cur_path is None or not paths):
        ch.reason = "no choice"
        ch.wall_ms = (time.perf_counter() - t0) * 1000.0
        return ch
    ticks = max(1, int(round(float(horizon_s) * 60.0)))
    from bloonsim.decision.features import bloon_rbe

    base = Rollout(state, gd, require_native=False)
    lives0 = int(base.lives(me))

    def fork(label: str, actions: Sequence[Any]) -> tuple[int, float] | None:
        r = base.clone()
        seqs = {r.submit(me, a).seq for a in actions}
        r.poll_results()
        r.step(ticks)
        if seqs and any(seq in seqs and not acc for seq, acc, _ in r.poll_results()):
            ch.table.append((label + " refused", 0, 0.0))
            ch.forks += 1
            return None
        ob = r.observe(me)
        left = sum(bloon_rbe(b.type_name)[0] for b in (ob.my_board.bloons or ()))
        res = (lives0 - int(r.lives(me)), -float(left))
        ch.table.append((label, res[0], float(left)))
        ch.forks += 1
        return res

    def better(a: tuple[int, float], b: tuple[int, float]) -> bool:
        return a[0] < b[0] or (a[0] == b[0] and a[1] > b[1] + TIE_RBE)

    cur_label = f"{cur_mode}" + ("" if cur_path is None else f"/p{cur_path}")
    best = fork(cur_label + " (current)", ())
    if best is None:  # cannot happen without actions; keep the type checker honest
        ch.reason = "fork error"
        return ch
    best_path_act: list[Any] = []
    reasons: list[str] = []
    if cur_path is not None and paths:
        tied: list[int] = []
        for p in range(n_paths()):
            if p == cur_path or ch.forks >= max_forks:
                continue
            act = [TowerCommand(tower_id, "flight_path", ((p - cur_path) % n_paths(),))]
            res = fork(f"{cur_mode}/p{p}", act)
            if res is None:
                continue
            if better(res, best):
                best, ch.path, best_path_act = res, p, act
            elif not better(best, res):
                tied.append(p)
        if ch.path == cur_path and prefer_path is not None and prefer_path != cur_path and prefer_path in tied:
            ch.path = prefer_path
            best_path_act = [TowerCommand(tower_id, "flight_path", ((prefer_path - cur_path) % n_paths(),))]
            reasons.append(f"paths tie: the spot's path {prefer_path}")
        elif ch.path != cur_path:
            reasons.append(f"path {ch.path} beats {cur_path}")
    for m in _mode_order(modes):
        if m == cur_mode or ch.forks >= max_forks:
            continue
        res = fork(m + ("" if ch.path is None else f"/p{ch.path}"), best_path_act + [SetTargeting(tower_id, m)])
        if res is not None and better(res, best):
            best, ch.mode = res, m
    if ch.mode != cur_mode:
        reasons.append(f"{ch.mode} beats {cur_mode}")
    ch.reason = "; ".join(reasons) if reasons else "the current setting is best (ties keep it)"
    ch.wall_ms = (time.perf_counter() - t0) * 1000.0
    return ch


#: the order modes are tried in when the fork cap cuts the list
MODE_PREFERENCE = ("Strong", "First", "Last", "Close")


def _mode_order(modes: Sequence[str]) -> list[str]:
    pref = [m for m in MODE_PREFERENCE if m in modes]
    return pref + [m for m in modes if m not in pref]


# ---------------------------------------------------------------------------------------------- the player's hook

@dataclass
class AutoTargeting:
    """The hook's memory: per tower id the (type, tiers) last evaluated, the round of its last evaluation."""

    key: Any = None
    seen: dict[int, tuple] = field(default_factory=dict)
    last_round: dict[int, int] = field(default_factory=dict)
    log: list[tuple[int, str]] = field(default_factory=list)
    forks: int = 0
    wall_ms: float = 0.0
    per_decision: int = 2
    #: the one 'flight paths not ranked live' line is out
    path_noted: bool = False

    def step(self, player: Any, obs: Any) -> list[Any]:
        """Actions for the towers whose placement / upgrade the State now shows (see the module doc)."""
        gd = player._gd_()
        rnd = int(obs.round)
        due = []
        for tv in player._my_towers(obs):
            if tv.kind != "tower" or tv.type_name in NO_TARGET_TYPES:
                continue
            sig = (tv.type_name, int(tv.p1), int(tv.p2))
            # once per round per tower, except right after an upgrade (a new sig): [E10 match 8] the Sub's Submerge
            # upgrade set it to Submerged (no darts) in the same round the mode had been chosen, and nothing switched
            # it back
            if self.seen.get(tv.id) == sig or (self.last_round.get(tv.id) == rnd and tv.id in self.seen
                                               and self.seen[tv.id][0] == sig[0]
                                               and self.seen[tv.id][1:] == sig[1:]):
                continue
            due.append((tv, sig))
        if not due:
            return []
        belief = player._belief()
        if player._native_refusal(belief) is not None:
            return []
        out: list[Any] = []
        live = getattr(player, "early_submit", None) is not None
        for tv, sig in due[:self.per_decision]:
            self.seen[tv.id] = sig
            self.last_round[tv.id] = rnd
            if tv.id not in belief.sides[obs.player].towers:
                continue
            prefer = None
            planner = getattr(player, "planner", None)
            if planner is not None and hasattr(planner, "best_path"):
                prefer = planner.best_path(tv.type_name, (float(tv.x), float(tv.y)))
            ch = best_mode(belief, tv.id, float(player.behaviour.get("targeting.horizon_s", HORIZON_S) or HORIZON_S),
                           gd=gd, max_forks=int(player.behaviour.get("targeting.max_forks", MAX_FORKS) or MAX_FORKS),
                           prefer_path=prefer, paths=not live)
            self.forks += ch.forks
            self.wall_ms += ch.wall_ms
            acts = ch.actions(paths=not live)
            line = f"t{obs.tick} r{rnd} {ch.line()}"
            if live and ch.cur_path is not None and not self.path_noted:
                # E10 match 11 (t3487 / t14911 / t15436): the Ace's path change won 3 times and could not be enacted
                # (no verified flight path input: the panel's NextFlightMode is a never_click row and the live
                # reader has no path field to verify it); the live bot ranks the modes on the current path only
                self.path_noted = True
                note = (f"t{obs.tick} r{rnd} targeting: flight paths not ranked live (sim-only: no verified "
                        f"flight path input)")
                self.log.append((int(obs.tick), note))
                player.orders.append(note)
            self.log.append((int(obs.tick), line))
            player.orders.append(line)
            out.extend(acts)
        return out
