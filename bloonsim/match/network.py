"""Cross-client messages (the two-client model of ES §1.3, §2.4, §8.2, §9.3).  [WS5]

The sim keeps both authoritative fields. Anything that, in the real game, reaches the other client over the
network is posted with :func:`post` and delivered ``UnknownsConfig.network_latency_s`` later, in phase NETWORK,
at the next tick boundary:

| kind | posted by | effect on delivery |
|---|---|---|
| ``sent_wave`` | ``match.sends.buy_send`` (sender already paid, eco applied) | ``engine.spawning.enqueue_sent_wave`` on the receiver's field |
| ``bloon_boost`` | ``match.powers`` (caster) | ``SpawnModifierInstance`` added to the receiver's field (window starts on arrival) |
| ``round_complete`` | ``match.rounds`` (guest completed) | host schedules the +4.0 s timer (or 2.0 s logic) |
| ``host_start_round`` | ``match.rounds`` (host scheduled a timer) | guest-side start time ``max(0.0001, hostTime - myTime)``; with synced clocks it equals the host's |
| ``net_tick`` | ``match.economy`` every 2.0 s per player | receiver's ``PlayerState.synced_opponent_cash/income`` (what its mirror knows) |

Messages of the same ``deliver_at`` are delivered in ``seq`` order. Messages posted during tick t are delivered at
the earliest in tick t+1, even with latency 0. That is a sim convention: the real game handles network events
between frames.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.engine.phases import StepContext
    from bloonsim.match.state import MatchState


def post(ms: "MatchState", ctx: "StepContext", sender: int, kind: str, payload: dict[str, Any]) -> None:
    raise NotImplementedError("WS5")


def deliver_messages(ms: "MatchState", gd: "GameData", ctx: "StepContext") -> None:
    """Phase NETWORK: deliver every message with ``deliver_at <= now`` posted before this tick."""
    raise NotImplementedError("WS5")
