"""The arena: one engine game between two player specs, both thinking live, from tick 0.

    tools/league.py game --a <spec.json | bot> --b <spec.json | bot> --map M --seed N [--max-round R]
    tools/league.py speed --map M [--seed N]

A spec is a plain dict: ``{"kind": "bot", "name", "params": {}, "plan": None}`` (the league bot,
``league.game.make_player``: ``PlanPlayer`` on ``BOT_TOWERS`` / ``BOT_POWERS``; ``plan``: a plan file's content,
``{"left": {"economy": [...], "defence": [...]}, "right": {...}}``, None: the map's plan file; ``params`` go to
``PlanPlayer.params`` as they are) or ``{"kind": "script", ...}`` (``league.script``'s docstring has the schema).
``bot`` on the command line is the bot spec with no params and the map's plan.

:func:`play` is ``league.game``'s construction with a spec in place of a pro seat (``make_opponent`` of a fixture
``{"spec", "seed"}``) for both slots, played by the ladder's loop (``ladder_lib.game.Driver``: the league's
``_drive`` with an exact stop at a round start). The rules are the plan search's (``ladder_lib.search.arena``: the
pool's first ladder seat's mode and ruleset), both seats on the league's slot settings (observed every
``BOT_PERIOD_TICKS``, actions landing ``react.delay`` later), memory visibility, no lives offset. Slot 0 is ``a``: the
left side for an even ``seed``, the right for an odd one; the engine's RNG seed is ``seed // 2``, so seeds 2k and
2k + 1 are the same game with the sides swapped. The game ends at a death (``why`` ``death``), at the start of
round ``max_round + 1`` (``cap``: more lives wins, then more cash plus tower sale values,
``ladder_lib.game.snapshot``'s ``liquid``; an exact tie goes to ``b``), or when a player raises (``error``: that
player loses; the error in ``errors``). Determinism: the seed is the only input that varies; the bot's live-only
wall-clock limits are off (``PlanPlayer.defend_s`` None, no ``KillJob``: ``make_plan_player`` alone sets them, the
result shows ``defend_s``); string hashes must be fixed (``league.game.hash_seed_problem``: :func:`play` refuses
otherwise, and :func:`main` re-runs itself through ``version.game_cmd`` / ``game_env`` when they are not).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Mapping, Sequence

BOT = {"kind": "bot", "name": "bot", "params": {}, "plan": None}
ROOT = Path(__file__).resolve().parents[2]


class _Out(Exception):
    """A player raised: the seat in ``args[0]``."""


class _Seat:
    """A player whose calls are timed and whose exception names its seat (:class:`_Out`)."""

    def __init__(self, player: Any, i: int, errors: list) -> None:
        self.player, self.i, self.errors, self.s = player, int(i), errors, 0.0

    def __getattr__(self, k: str) -> Any:
        return getattr(self.player, k)

    def _call(self, name: str, *a: Any) -> Any:
        from ladder_lib.game import crash_text

        t = time.perf_counter()
        try:
            return getattr(self.player, name)(*a)
        except Exception as e:  # noqa: BLE001 - the seat loses
            self.errors.append(f"seat {self.i} {name}: {crash_text(e)}")
            raise _Out(self.i) from e
        finally:
            self.s += time.perf_counter() - t

    def bind_match(self, view: Any, index: int) -> Any:
        return self._call("bind_match", view, index)

    def reset(self, info: Any) -> Any:
        return self._call("reset", info)

    def act(self, obs: Any) -> Any:
        return self._call("act", obs)


class _Timed:
    """The rollout as the loop sees it, its ``step`` and ``observe`` timed."""

    def __init__(self, r: Any) -> None:
        self.r, self.step_s, self.observe_s = r, 0.0, 0.0

    def __getattr__(self, k: str) -> Any:
        return getattr(self.r, k)

    def step(self, *a: Any, **kw: Any) -> Any:
        t = time.perf_counter()
        try:
            return self.r.step(*a, **kw)
        finally:
            self.step_s += time.perf_counter() - t

    def observe(self, *a: Any, **kw: Any) -> Any:
        t = time.perf_counter()
        try:
            return self.r.observe(*a, **kw)
        finally:
            self.observe_s += time.perf_counter() - t


def _loadout(spec: Mapping[str, Any], gd: Any) -> Any:
    from bloonsim.league import game as G
    from bloonsim.match.config import Loadout

    if spec.get("kind") == "bot":
        return Loadout(tuple(G.BOT_TOWERS), G.bot_powers_for(gd))
    pw = [p for p in spec.get("powers", G.BOT_POWERS) if p in gd.powers and p not in gd.rules.banned_powers]
    return Loadout(tuple(spec["loadout"]), tuple(pw))


def play(a: dict, b: dict, map_name: str, seed: int, max_round: int = 30) -> dict:
    """One game of ``a`` (slot 0) against ``b`` (slot 1) on ``map_name`` (module docstring). ``{"winner": 0 | 1
    (0: a), "why", "a_side", "tick", "round", "lives": [a, b], "money": [a, b], "seconds", "thinks": [a, b],
    "errors", "defend_s": [a, b], "time": {...}}``; ``time``: seconds in each seat's calls (its thinks and forks),
    in the main game's ``step`` and ``observe``, the slowest think per seat, the forks run."""
    from bloonsim.decision_core import react as R
    from bloonsim.fast import Rollout
    from bloonsim.league import game as G
    from bloonsim.match.config import MatchConfig, visibility_preset
    from bloonsim.match.match import new_state
    from bloonsim.match.runner import PlayerSlot, start_players

    from ladder_lib.game import Driver, crash_text, snapshot
    from ladder_lib.search import arena

    t0, seed = time.perf_counter(), int(seed)
    hs = G.hash_seed_problem()
    if hs is not None:
        raise RuntimeError(hs)
    gd, mode, ruleset = arena()
    a_side = "left" if seed % 2 == 0 else "right"
    cfg = MatchConfig(map_name=str(map_name), loadouts=(_loadout(a, gd), _loadout(b, gd)), seed=seed // 2,
                      map_sides=(a_side, "right" if a_side == "left" else "left"), mode=mode, ruleset=ruleset,
                      visibility=visibility_preset("memory"), core="cpp_full", round_complete_transit_ticks=G.rc_transit())
    errors: list[str] = []
    r = _Timed(Rollout(new_state(cfg, gd), gd, copy=False, require_native=False))
    seats: list[Any] = []
    f0, why, loser = R.FORKS[0], None, None
    try:
        for i, spec in enumerate((a, b)):
            try:
                seats.append(_Seat(G.make_opponent({"spec": spec, "seed": seed}, gd, i), i, errors))
            except Exception as e:  # noqa: BLE001
                errors.append(f"seat {i} make: {crash_text(e)}")
                raise _Out(i) from e
        slots = [PlayerSlot(s, decision_period_ticks=G.BOT_PERIOD_TICKS, reaction_delay_ticks=G.REACTION_DELAY_TICKS)
                 for s in seats]
        for i, s in enumerate(seats):
            s.bind_match(r.r, i)
        start_players(r.r, (slots[0], slots[1]))
        Driver(r, slots, -1, [], [], None, 20_000 * (int(max_round) + 2)).to_round(int(max_round) + 1)
    except _Out as e:
        why, loser = "error", int(e.args[0])
    except Exception as e:  # noqa: BLE001 - not a player's: recorded, the game judged as it stands
        errors.append(f"game: {crash_text(e)}")
        why = "error"
    ms = r.r.state
    snaps = [snapshot(ms, p, gd) for p in (0, 1)]
    res = ms.result
    if loser is not None:
        winner = 1 - loser
    elif res is not None and res.winner in (0, 1):
        winner, why = int(res.winner), "death"
    else:
        key = [(s["lives"], s["liquid"]) for s in snaps]
        winner, why = (0 if key[0] > key[1] else 1), why or "cap"
    get = lambda k, d=None: [getattr(getattr(s, "player", None), k, d) for s in seats] + [d] * (2 - len(seats))  # noqa: E731
    return {"winner": winner, "why": why, "a_side": a_side, "tick": int(ms.tick), "round": int(ms.round.current or 0),
            "lives": [snaps[0]["lives"], snaps[1]["lives"]], "money": [snaps[0]["liquid"], snaps[1]["liquid"]],
            "seconds": round(time.perf_counter() - t0, 2), "thinks": get("n_thinks", 0), "errors": errors,
            "defend_s": get("defend_s"),
            "time": {"seat_s": [round(s.s, 2) for s in seats], "step_s": round(r.step_s, 2),
                     "observe_s": round(r.observe_s, 2), "slowest_think_s": get("slowest_think_s"),
                     "forks": R.FORKS[0] - f0}}


def _spec(s: str) -> dict:
    return dict(BOT) if s == "bot" else json.loads(Path(s).read_text(encoding="utf-8"))


def main(argv: Sequence[str]) -> int:
    """``game`` / ``speed`` (module docstring): the result as one JSON line (``speed``: also its time in words).
    Without fixed string hashes the command runs again in a game process (``version.game_cmd``, ``game_env``)."""
    from bloonsim.league import game as G
    from bloonsim.league import version as V

    cmd, rest = argv[0], list(argv[1:])
    ap = argparse.ArgumentParser(prog=f"tools/league.py {cmd}")
    if cmd == "game":
        ap.add_argument("--a", required=True)
        ap.add_argument("--b", required=True)
        ap.add_argument("--max-round", type=int, default=30)
    ap.add_argument("--map", required=True)
    ap.add_argument("--seed", type=int, default=0)
    o = ap.parse_args(rest)
    if G.hash_seed_problem() is not None:
        p = subprocess.run(V.game_cmd(ROOT, "tools/league.py", cmd, *rest), capture_output=True, text=True,
                           env=V.game_env(), check=False)
        print((p.stdout + p.stderr).strip())
        return p.returncode
    if cmd == "game":
        res = play(_spec(o.a), _spec(o.b), o.map, o.seed, o.max_round)
    else:
        res = play(dict(BOT), dict(BOT), o.map, o.seed, 12)
        t = res["time"]
        print(f"speed {o.map} seed {o.seed} to round 12: {res['seconds']} s, {res['tick']} ticks, thinks "
              f"{res['thinks']}, slowest think {t['slowest_think_s']} s, in the seats' calls {t['seat_s']} s "
              f"(their forks: {t['forks']}), main game step {t['step_s']} s, observe {t['observe_s']} s, rest "
              f"{res['seconds'] - sum(t['seat_s']) - t['step_s'] - t['observe_s']:.2f} s")
    print(json.dumps(res, sort_keys=True))
    return 0


__all__ = ["BOT", "main", "play"]
