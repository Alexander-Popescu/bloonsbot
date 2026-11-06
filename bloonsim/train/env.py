"""The macro environment (branch ``train-macro``; G4 plan §3.7 ``MacroEnv``): play a self-play job in process, and
branch a position on a forced first margin choice (``train-value``'s rank check).

    env = MacroEnv(gd)
    outcome, shards = env.play(job)
    rows = env.branch(position, streams, side=0, forced="bank:3", horizon_s=120.0, seeds=(1, 2, 3, 4))

``branch``: the position's state is rebuilt by ``positions.replay_to_tick`` (the stream named by
``position.source["match_id"]`` / ``index``, or the only stream); per seed the per-tower RNG is redrawn with
``queries.perturb_rng(state, seed)`` (seed 0 = the replayed state itself); two ``selfplay``-preset decision players
(the margin arbiter in ``act`` mode with the priority policy, or the behaviour ``policy`` names) are bound and reset
on that state (their beliefs start late: ``train-belief-start``), ``side``'s first boundary takes ``forced``
(``MarginArbiter.force_next``; when the option is not valid there, the policy's choice and ``forced_taken`` False),
and the match runs ``horizon_s`` (or to its end). A :class:`BranchResult` has both sides' lives, cash and income,
``dead`` (the side lost), and the planner's eco value ``cash + ECO_PAYOUTS x income`` (``planner.ECO_PAYOUTS``).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Sequence

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData


@dataclass(frozen=True)
class BranchResult:
    seed: int
    forced: str
    forced_taken: bool
    start_tick: int
    end_tick: int
    lives: tuple[int, int]
    cash: tuple[float, float]
    income: tuple[float, float]
    dead: bool
    eco_value: float  # side's cash + ECO_PAYOUTS x income at the end
    over: bool

    def as_dict(self) -> dict[str, Any]:
        return {"seed": self.seed, "forced": self.forced, "forced_taken": self.forced_taken,
                "start_tick": self.start_tick, "end_tick": self.end_tick, "lives": list(self.lives),
                "cash": [round(c, 2) for c in self.cash], "income": [round(c, 2) for c in self.income],
                "dead": self.dead, "eco_value": round(self.eco_value, 2), "over": self.over}


class MacroEnv:
    def __init__(self, gd: "GameData | None" = None, *, preset: str = "selfplay", period: int = 6) -> None:
        if gd is None:
            from bloonsim.data.gamedata import load_game_data

            gd = load_game_data()
        self.gd = gd
        self.preset = preset
        self.period = int(period)

    # ---- a whole job ----
    def play(self, job: Any) -> tuple[Any, list[str]]:
        """``job`` (a ``match.pool.MatchJob``, e.g. from ``selfplay.build_jobs``) in this process: the outcome and
        the shard paths its learners wrote."""
        from bloonsim.match.pool import run_job

        out = run_job(job, self.gd)
        shards = [str(r["selfplay"]["shard"]) for r in out.reports if r and "shard" in r.get("selfplay", {})]
        return out, shards

    # ---- a branch ----
    def _player(self, policy: str) -> Any:
        from bloonsim.decision.decider import Decider
        from bloonsim.train.selfplay import margin_behaviour

        b = margin_behaviour("default" if policy == "priority" else policy)
        return Decider.from_preset(self.preset, behaviour=b).build(self.gd)

    def branch(self, position: Any, streams: Sequence[Any], side: int, forced: str, horizon_s: float = 120.0,
               seeds: Sequence[int] = (1, 2, 3, 4), policy: str = "priority") -> list[BranchResult]:
        from bloonsim.decision.planner import ECO_PAYOUTS
        from bloonsim.decision.positions import replay_to_tick
        from bloonsim.decision.queries import perturb_rng

        stream = _stream_of(position, streams)
        tick = int(position.tick)
        base = replay_to_tick(stream.config, stream.actions, tick, self.gd)
        if base is None:
            raise ValueError(f"the stream ended before tick {tick}")
        out: list[BranchResult] = []
        for s in seeds:
            st = perturb_rng(base, int(s)) if int(s) else base
            out.append(self._run(st, int(side), str(forced), float(horizon_s), int(s), policy, ECO_PAYOUTS))
        return out

    def _run(self, state: Any, side: int, forced: str, horizon_s: float, seed: int, policy: str,
             eco_payouts: float) -> BranchResult:
        from bloonsim.fast import Rollout
        from bloonsim.match.match import match_info
        from bloonsim.match.snapshot import clone_state

        gd = self.gd
        r = Rollout(clone_state(state, drop_events=True), gd, copy=False, require_native=True)
        players = [self._player(policy), self._player(policy)]
        for i, p in enumerate(players):
            p.bind_match(r, i)
        st0 = r.state
        vis = st0.config.visibility
        start = int(st0.tick)
        last = [start, start]
        nxt = [start, start]
        for i, p in enumerate(players):
            p.reset(match_info(st0, gd, i))
        arb = getattr(players[side], "arbiter", None)  # the margin arbiter was deleted (overhaul v2): no forcing
        if arb is not None:
            arb.force_next = forced
        end = start + int(round(horizon_s * 60.0))
        while not r.over and r.tick < end:
            t = r.tick
            for i, p in enumerate(players):
                if t < nxt[i]:
                    continue
                obs = r.observe(i, vis[i], last[i], native=True)
                last[i] = t
                for a in p.act(obs) or ():
                    r.submit(i, a, at_tick=t)
                nxt[i] = t + self.period
            r.step(max(1, min(min(nxt), end) - t))
        ft = getattr(arb, "forced_taken", None)  # no arbiter (deleted, overhaul v2): never forced
        taken = ft is not None and ft[1] == forced
        fin = r.state
        lives = (int(fin.players[0].lives), int(fin.players[1].lives))
        cash = (float(fin.players[0].cash), float(fin.players[1].cash))
        inc = (float(fin.players[0].income), float(fin.players[1].income))
        return BranchResult(seed=seed, forced=forced, forced_taken=bool(taken), start_tick=start, end_tick=int(r.tick),
                            lives=lives, cash=cash, income=inc, dead=lives[side] <= 0,
                            eco_value=cash[side] + float(eco_payouts) * inc[side], over=bool(r.over))


def _stream_of(position: Any, streams: Sequence[Any]) -> Any:
    src = dict(getattr(position, "source", {}) or {})
    if "index" in src and 0 <= int(src["index"]) < len(streams):
        return streams[int(src["index"])]
    mid = src.get("match_id") or src.get("tag")
    if mid is not None:
        for s in streams:
            if s.tag == mid:
                return s
    if len(streams) == 1:
        return streams[0]
    raise KeyError(f"no stream for position source {src!r}")


__all__ = ["BranchResult", "MacroEnv"]
