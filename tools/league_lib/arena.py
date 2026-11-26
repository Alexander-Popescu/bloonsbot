"""The arena: one engine game between two player specs, both thinking live, from tick 0 (freeze check).

    tools/league.py game --a <spec.json | FILE#NAME | bot> --b <...> --map M --seed N [N ...] [--max-round R]

A spec is a plain dict: ``{"kind": "bot", "name", "params": {}, "plan": None}`` (the league bot,
``league.game.make_player``: ``PlanPlayer`` on ``BOT_TOWERS`` / ``BOT_POWERS``; ``plan``: a plan file's content,
``{"left": {"economy": [...], "defence": [...]}, "right": {...}}``, None: the map's plan file; ``params`` go to
``PlanPlayer.params`` as they are) or ``{"kind": "script", ...}`` (``league.script``'s docstring has the schema).
``bot`` on the command line is the bot spec with no params and the map's plan. A spec's ``max_round`` is the
command line's default ``--max-round`` (the lowest of the two; none: 30); :func:`play` takes it as an argument.

:func:`play` is ``league.game``'s construction with a spec in place of a pro seat (``make_opponent`` of a fixture
``{"spec", "seed"}``) for both slots, played by the ladder's loop (``ladder_lib.game.Driver``: the league's
``_drive`` with an exact stop at a round start). The rules are the plan search's (``ladder_lib.search.arena``: the
pool's first ladder seat's mode and ruleset), both seats on the league's slot settings (observed every
``BOT_PERIOD_TICKS``, actions landing ``react.delay`` later), memory visibility, no lives offset. Each seat's fork
base (:class:`_View`) is the game's state without the other seat's actions on their way (``pending_actions``): a
submission changes nothing else before the next step, so both seats of a tick think on the same state whichever
acts first. The process-global caches of the decision code are emptied at the start of each game (:func:`_fresh`).

The seed places ``a``: its slot is ``seed % 2`` (slot 0 is the host, ``UnknownsConfig.host_slot``: its field's end
schedules the next round, ``match.rounds.handle_round_end``; each slot has its own RNG streams,
``side{slot}.*``), its side the left when ``(seed // 2) % 2`` is 0, else the right; the engine's RNG seed is
``seed // 4``. Seeds 2k and 2k + 1 put ``a`` on the same side with the host swapped.

A script spec's ``lottery`` list (:func:`_rolled`) gives it a fourth tower drawn by the seed (the game's lottery
slot, ``MatchConfig.lottery_tower``); the bot keeps its three. A spec's ``extra_lives`` (default 0) is added to its seat's lives at the start (``net_lib.data.PASSIVE``: an
opponent nothing sent kills). The game ends at a death (``why`` ``death``: the living seat wins), at the start of round ``max_round + 1``
(``cap``: the higher ``score`` wins; equal: ``winner`` None), or when a player raises in its own code (``error``:
that player loses; the error in ``errors``); an exception of the harness or the engine propagates. ``score``: per
seat ``plan.score`` of its end (``react.economy_of``, its lives, from the starting lives) with ``plan``'s
constants: its economy while the lives lost are inside the spare, every life lost past it ranking before any
economy, a dead seat below every living one. ``rounds``: ``[round, its start tick, lives a, lives b]`` at each round
start. Determinism: the seed is the only input that varies; the bot's live-only wall-clock limits are off
(``PlanPlayer.defend_s`` None, no ``KillJob``: ``make_plan_player`` alone sets them, the result shows
``defend_s``); string hashes must be fixed (``league.game.hash_seed_problem``: :func:`play` refuses otherwise, and
:func:`main` re-runs itself through ``version.game_cmd`` / ``game_env`` when they are not).

**Seat games.** A ``{"kind": "seat", "name", "record", "slot"}`` spec (``league.game.make_player``: the pool
record's player as the league's ``pro_reacting`` fixture plays him; with ``"inputs"`` a real session's opponent,
open-loop) is tied to its record (``league.game.seat_facts``): when either player is a seat, the map, mode and
ruleset are the record's (``map_name`` is not read; the game data of that mode and ruleset), the seat sits in his
recorded slot and side, the other player in the other ones, the engine's RNG seed is ``seed``, the seat is observed
every tick and his actions land at once (the league's pro slot) and is bound to the live rollout (the reacting
seat's clone readings), and ``max_round`` None is the recording's last round. Alive at the cap is a draw (``winner``
None; the score rule is not used). :func:`seat_game` is that call. ``tools/humans.py`` lists the seats.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import time
from pathlib import Path
from typing import Any, Mapping, Sequence

BOT = {"kind": "bot", "name": "bot", "params": {}, "plan": None}
ROOT = Path(__file__).resolve().parents[2]


class _Out(Exception):
    """A player raised: the seat in ``args[0]``."""


class _Seat:
    """A player whose calls are timed and whose exception names its seat (:class:`_Out`)."""

    def __init__(self, player: Any, i: int, errors: list, who: str) -> None:
        self.player, self.i, self.errors, self.who, self.s = player, int(i), errors, who, 0.0

    def __getattr__(self, k: str) -> Any:
        return getattr(self.player, k)

    def _call(self, name: str, *a: Any) -> Any:
        t = time.perf_counter()
        try:
            return getattr(self.player, name)(*a)
        except Exception as e:  # noqa: BLE001 - the seat loses
            raise _lost(self.errors, self.who, self.i, name, e) from e
        finally:
            self.s += time.perf_counter() - t

    def bind_match(self, view: Any, index: int) -> Any:
        return self._call("bind_match", view, index)

    def reset(self, info: Any) -> Any:
        return self._call("reset", info)

    def act(self, obs: Any) -> Any:
        return self._call("act", obs)


def _lost(errors: list, who: str, slot: int, what: str, e: BaseException) -> _Out:
    from ladder_lib.game import crash_text

    errors.append(f"{who} (slot {slot}) {what}: {crash_text(e)}")
    return _Out(slot)


class _View:
    """Seat ``i``'s fork base (``bind_match``): the game's state without the other seat's ``pending_actions``."""

    def __init__(self, r: Any, i: int) -> None:
        self.r, self.i = r, int(i)

    @property
    def state(self) -> Any:
        import copy

        ms = self.r.state
        v = copy.copy(ms)
        v.pending_actions = [x for x in ms.pending_actions if int(x.player) == self.i]
        return v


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


def _fresh() -> None:
    """The decision code's process-global caches emptied (``react._COUNTER``, ``plan._ECO``, ``plan._TICKS``, the
    action stamps ``player._TOKENS``)."""
    from bloonsim.decision_core import plan as P
    from bloonsim.decision_core import player as PL
    from bloonsim.decision_core import react as R

    R._COUNTER.clear()
    P._ECO.clear()
    P._TICKS.clear()
    PL.clear_tokens()


def _loadout(spec: Mapping[str, Any], gd: Any) -> Any:
    from bloonsim.league import game as G
    from bloonsim.match.config import Loadout
    from bloonsim.trace.diff import _rules_powers

    if spec.get("kind") in ("bot", "net"):
        return Loadout(tuple(G.BOT_TOWERS), G.bot_powers_for(gd))
    if spec.get("kind") == "seat":  # his loadout as played, his powers made legal for the rules (the league's)
        f = G.seat_facts(spec)
        return Loadout(tuple(f["towers"]), tuple(_rules_powers(list(f["powers"]), gd, int(f["slot"]), [])))
    pw = [p for p in spec.get("powers", G.BOT_POWERS) if p in gd.powers and p not in gd.rules.banned_powers]
    return Loadout(tuple(spec["loadout"]), tuple(pw))


def _rolled(spec: dict, seed: int) -> dict:
    """A script spec with ``"lottery": [towers]``: its fourth tower drawn from that list by ``seed // 2`` (both hosts
    of a seed pair draw the same), added to its loadout and named ``lottery_tower`` (``league.script``'s
    ``"place": "lottery"``); any other spec as it is."""
    import random

    pool = [t for t in spec.get("lottery") or () if t not in spec.get("loadout", ())]
    if spec.get("kind") != "script" or not pool:
        return spec
    t = random.Random(int(seed) // 2).choice(pool)
    return {**spec, "loadout": list(spec["loadout"]) + [t], "lottery_tower": t}


def seat_game(x: dict, seat: dict, seed: int, max_round: int | None = None) -> dict:
    """One game of ``x`` against the ``seat`` spec on the seat's record (module docstring, "Seat games")."""
    return play(x, seat, None, seed, max_round)


def play(a: dict, b: dict, map_name: str | None, seed: int, max_round: int | None = 30) -> dict:
    """One game of ``a`` against ``b`` on ``map_name`` (module docstring). ``{"winner": 0 (a) | 1 (b) | None,
    "why", "a_side", "a_host", "tick", "round", "lives": [a, b], "money": [a, b], "score": [a, b], "seconds",
    "thinks": [a, b], "errors", "defend_s": [a, b], "rounds", "time": {...}}``; ``money``: cash plus tower sale
    values; ``time``: seconds in each seat's calls (its thinks and forks), in the main game's ``step`` and
    ``observe``, the slowest think per seat, the forks run."""
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.decision_core import plan as P
    from bloonsim.decision_core import react as R
    from bloonsim.fast import Rollout
    from bloonsim.league import game as G
    from bloonsim.match.config import MatchConfig, visibility_preset
    from bloonsim.match.match import new_state
    from bloonsim.match.runner import PlayerSlot, start_players

    from ladder_lib.game import Driver, snapshot
    from ladder_lib.search import arena

    t0, seed = time.perf_counter(), int(seed)
    a, b = _rolled(a, seed), _rolled(b, seed)
    hs = G.hash_seed_problem()
    if hs is not None:
        raise RuntimeError(hs)
    _fresh()
    seat = next((s for s in (a, b) if s.get("kind") == "seat"), None)
    if seat is None:
        gd, mode, ruleset = arena()
        sa, a_side = seed % 2, ("left", "right")[(seed // 2) % 2]  # a's slot and side
        eseed, max_round = seed // 4, 30 if max_round is None else max_round
    else:  # a seat game: the record's map, mode and rules, the seat in his recorded slot and side
        f = G.seat_facts(seat)
        map_name, mode, ruleset = f["map"], f["mode"], f["ruleset"]
        gd = load_game_data(None, mode, ruleset)
        mine = seat is a
        sa = int(f["slot"]) if mine else 1 - int(f["slot"])
        a_side = f["side"] if mine else ("right" if f["side"] == "left" else "left")
        eseed, max_round = seed, int(f["last_round"]) if max_round is None else max_round
    other = "right" if a_side == "left" else "left"
    specs, sides = ((a, b), (a_side, other)) if sa == 0 else ((b, a), (other, a_side))  # by slot
    ab = lambda xs: [xs[sa], xs[1 - sa]]  # noqa: E731 - by slot -> [a, b]
    errors: list[str] = []
    seats: list[Any] = [None, None]
    f0, why, loser, rounds = R.FORKS[0], None, None, []
    r = None
    try:
        los = []
        for i, spec in enumerate(specs):
            try:
                los.append(_loadout(spec, gd))
                seats[i] = _Seat(G.make_opponent({"spec": spec, "seed": seed}, gd, i), i, errors, "ab"[i != sa])
            except Exception as e:  # noqa: BLE001 - a spec that cannot be made: its seat loses
                raise _lost(errors, "ab"[i != sa], i, "make", e) from e
        lottery = any(len(lo.towers) > int(getattr(gd.rules, "selectable_tower_count", 3) or 3) for lo in los)
        cfg = MatchConfig(map_name=str(map_name), loadouts=(los[0], los[1]), seed=eseed, map_sides=sides,
                          mode=mode, ruleset=ruleset, visibility=visibility_preset("memory"), core="cpp_full",
                          lottery_tower=lottery, round_complete_transit_ticks=G.rc_transit())
        ms0 = new_state(cfg, gd)
        for i, spec in enumerate(specs):  # a spec's "extra_lives": nothing sent ends its game (a passive opponent)
            ms0.players[i].lives = int(ms0.players[i].lives) + int(spec.get("extra_lives") or 0)
        r = _Timed(Rollout(ms0, gd, copy=False, require_native=False))
        rec = [s.get("kind") == "seat" for s in specs]  # a seat plays as the league's pro: every tick, no delay
        slots = [PlayerSlot(s, decision_period_ticks=1 if rec[i] else G.BOT_PERIOD_TICKS,
                            reaction_delay_ticks=0 if rec[i] else G.REACTION_DELAY_TICKS) for i, s in enumerate(seats)]
        for i, s in enumerate(seats):
            s.bind_match(r.r if rec[i] else _View(r.r, i), i)
        start_players(r.r, (slots[0], slots[1]))
        drv = Driver(r, slots, -1, [], [], None, 20_000 * (int(max_round) + 2))
        for m in range(2, int(max_round) + 2):
            if not drv.to_round(m):
                break
            rounds.append([m, int(r.r.tick)] + ab([int(r.r.lives(0)), int(r.r.lives(1))]))
    except _Out as e:
        why, loser = "error", int(e.args[0])
    out = {"why": why, "map": map_name, "a_side": a_side, "a_host": sa == 0, "errors": errors, "rounds": rounds,
           "lottery": [a.get("lottery_tower"), b.get("lottery_tower")], "mode": mode, "ruleset": ruleset,
           "thinks": ab([getattr(getattr(s, "player", None), "n_thinks", 0) for s in seats]),
           "defend_s": ab([getattr(getattr(s, "player", None), "defend_s", None) for s in seats])}
    if r is None:  # a spec could not be made
        return {**out, "winner": 0 if loser != sa else 1, "seconds": round(time.perf_counter() - t0, 2)}
    ms = r.r.state
    start = int(new_state(cfg, gd).players[0].lives)
    snaps = [snapshot(ms, p, gd) for p in (0, 1)]
    score = [P.score(R.economy_of(ms, p, gd), snaps[p]["lives"], start, int(ms.tick)) for p in (0, 1)]
    res = ms.result
    if loser is not None:
        win = 1 - loser
    elif res is not None and res.winner in (0, 1):
        win, out["why"] = int(res.winner), "death"
    else:  # a seat game alive at the recording's last round: a draw
        win = None if seat is not None or score[0] == score[1] else int(score[1] > score[0])
        out["why"] = out["why"] or "cap"
    return {**out, "winner": None if win is None else int(win != sa), "tick": int(ms.tick),
            "round": int(ms.round.current or 0), "lives": ab([s["lives"] for s in snaps]),
            "money": ab([s["liquid"] for s in snaps]), "score": ab([round(x, 1) for x in score]),
            "seconds": round(time.perf_counter() - t0, 2),
            "stats": ab([s.player.stats() if s is not None and hasattr(s.player, "stats") else None for s in seats]),
            "time": {"seat_s": ab([round(s.s, 2) if s else 0.0 for s in seats]), "step_s": round(r.step_s, 2),
                     "observe_s": round(r.observe_s, 2),
                     "slowest_think_s": ab([getattr(getattr(s, "player", None), "slowest_think_s", None)
                                            for s in seats]), "forks": R.FORKS[0] - f0}}


def _spec(s: str) -> dict:
    """``bot``, a spec file, or ``FILE#NAME``: the player named NAME of a league file (``{"players": [spec]}``)."""
    if s == "bot":
        return dict(BOT)
    f, _, name = s.partition("#")
    d = json.loads(Path(f).read_text(encoding="utf-8"))
    return next(p for p in d["players"] if p["name"] == name) if name else d


def main(argv: Sequence[str]) -> int:
    """``game`` (module docstring): one JSON line per seed, the seeds played in this one process. Without fixed
    string hashes the command runs again in a game process (``version.game_cmd``, ``game_env``)."""
    from bloonsim.league import game as G
    from bloonsim.league import version as V

    ap = argparse.ArgumentParser(prog="tools/league.py game", allow_abbrev=False)
    ap.add_argument("--a", required=True)
    ap.add_argument("--b", required=True)
    ap.add_argument("--map", default=None, help="the map (a seat game: the seat's record's)")
    ap.add_argument("--seed", type=int, nargs="+", required=True)
    ap.add_argument("--max-round", type=int, default=None)
    o = ap.parse_args(list(argv[1:]))
    if G.hash_seed_problem() is not None:
        p = subprocess.run(V.game_cmd(ROOT, "tools/league.py", *argv), capture_output=True, text=True,
                           env=V.game_env(), check=False)
        print((p.stdout + p.stderr).strip())
        return p.returncode
    a, b = _spec(o.a), _spec(o.b)
    mr = o.max_round or min([int(s["max_round"]) for s in (a, b) if s.get("max_round")] or [None])
    for seed in o.seed:
        print(json.dumps(play(a, b, o.map, seed, mr), sort_keys=True), flush=True)
    return 0


__all__ = ["BOT", "main", "play", "seat_game"]
