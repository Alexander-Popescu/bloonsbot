"""A minimal two-field tick stepper for WS2 tests.  [WS2]

WS5's ``Match.step`` is not available yet. This harness runs the phases WS2 owns in ES order, plus the wave-1
seams it needs:

PRE: NETWORK (a local message queue standing in for ``match.network``) -> ROUND_START_TIMERS;
per slot (0 then 1, skipped when the player's game is over): BLOONS -> [TASKS stand-in: test callbacks] ->
ROUND_SPAWNING -> PROFILE (WS4 seam default: match clock) -> ROUND_END_CHECK.

``ms.tick`` counts completed steps: after ``step()`` returns, ``ms.tick`` is the number of ticks run. A phase
that runs "on tick N" in WORK_BREAKDOWN terms (1-based, as ``test_float32_tick_boundaries`` counts) runs while
``ctx.tick == N - 1``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from bloonsim.engine import bloons, spawning
from bloonsim.engine.phases import StepContext
from bloonsim.engine.state import SideState
from bloonsim.match import network, powers, rounds
from bloonsim.match.config import Loadout, MatchConfig
from bloonsim.match.state import MatchState, NetMessage, PlayerState
from bloonsim.rng import RngStreams
from bloonsim.unknowns import UnknownsConfig


@dataclass
class Posted:
    tick: int
    msg: NetMessage


@dataclass
class Harness:
    gd: Any
    ms: MatchState
    latency: float = 0.0
    inbox: list[Posted] = field(default_factory=list)
    #: called as fn(harness, ctx, slot) in the TASKS slot of each field (stand-in for WS3/WS4 damage)
    tasks: list[Callable[["Harness", StepContext, int], None]] = field(default_factory=list)
    last_ctx: StepContext | None = None

    # ---- network stand-in ----
    def post(self, ms: MatchState, ctx: StepContext, sender: int, kind: str, payload: dict[str, Any]) -> None:
        ms.net_seq += 1
        self.inbox.append(Posted(ctx.tick, NetMessage(deliver_at=ms.time + self.latency, seq=ms.net_seq,
                                                      sender=sender, kind=kind, payload=dict(payload))))

    def deliver(self, ctx: StepContext) -> None:
        ms = self.ms
        due = [p for p in self.inbox if p.tick < ctx.tick and p.msg.deliver_at <= ms.time + 1e-9]
        due.sort(key=lambda p: (p.msg.deliver_at, p.msg.seq))
        for p in due:
            self.inbox.remove(p)
            m = p.msg
            if m.kind == "round_complete":
                rounds.handle_round_complete(ms, self.gd, ctx, m)
            elif m.kind == "host_start_round":
                rounds.handle_host_start_round(ms, self.gd, ctx, m)
            elif m.kind == "sent_wave":
                spawning.enqueue_sent_wave(ms.sides[1 - m.sender], self.gd, ctx, m.payload["bloonset"],
                                           camo=m.payload.get("camo", False), regrow=m.payload.get("regrow", False),
                                           sender=m.sender)

    # ---- stepping ----
    def ctx(self, slot: int | None = None) -> StepContext:
        return StepContext(ms=self.ms, gd=self.gd, tick=self.ms.tick, slot=slot)

    def step(self, n: int = 1) -> None:
        prev = network.post
        network.post = self.post  # this harness's message queue (several harnesses may coexist in one test)
        try:
            self._step(n)
        finally:
            network.post = prev

    def _step(self, n: int) -> None:
        gd, ms = self.gd, self.ms
        for _ in range(n):
            ctx = StepContext(ms=ms, gd=gd, tick=ms.tick)
            self.last_ctx = ctx
            self.deliver(ctx)
            rounds.process_round_start_timers(ms, gd, ctx)
            for slot in (0, 1):
                if ms.players[slot].game_over:
                    continue
                ctx.slot = slot
                bloons.process_bloons(ms, gd, ctx)
                for fn in self.tasks:
                    fn(self, ctx, slot)
                spawning.process_spawning(ms, gd, ctx)
                powers.process_profile(ms, gd, ctx)
                rounds.process_round_end_check(ms, gd, ctx)
            ctx.slot = None
            ms.tick += 1

    def run_until(self, pred: Callable[["Harness"], bool], limit: int = 100_000) -> int:
        for _ in range(limit):
            if pred(self):
                return self.ms.tick
            self.step()
        raise AssertionError("condition not reached")

    def events(self, kind) -> list:
        return [e for e in self.ms.events.events if e.kind is kind]


def make_state(gd: Any, map_name: str = "park", *, seed: int = 0, unknowns: UnknownsConfig | None = None,
               sides: tuple[str, str] = ("left", "right")) -> MatchState:
    lo = Loadout(("DartMonkey",))
    cfg = MatchConfig(map_name=map_name, loadouts=(lo, lo), seed=seed, map_sides=sides,
                      unknowns=unknowns or UnknownsConfig())
    r = gd.rules
    players = [PlayerState(index=i, loadout=lo, cash=float(r.start_cash), income=float(r.give_cash_amount),
                           lives=int(r.start_lives)) for i in (0, 1)]
    side_states = [SideState(index=i, map_name=map_name, map_side=s) for i, s in enumerate(sides)]
    return MatchState(config=cfg, players=players, sides=side_states, rng=RngStreams(seed=seed))


def make_harness(gd: Any, monkeypatch, map_name: str = "park", *, latency: float = 0.0,
                 unknowns: UnknownsConfig | None = None, seed: int = 0) -> Harness:
    h = Harness(gd=gd, ms=make_state(gd, map_name, seed=seed, unknowns=unknowns), latency=latency)
    monkeypatch.setattr(network, "post", h.post)
    return h
