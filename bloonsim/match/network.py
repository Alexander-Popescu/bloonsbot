"""Cross-client messages (the two-client model of ES §1.3, §2.4, §8.2, §9.3).  [WS5]

The sim keeps both authoritative fields. Anything that, in the real game, reaches the other client over the
network is posted with :func:`post` and delivered ``UnknownsConfig.network_latency_s`` later, in phase NETWORK,
at the next tick boundary:

| kind | posted by | effect on delivery |
|---|---|---|
| ``sent_wave`` | ``match.sends.buy_send`` (sender already paid, eco applied) | ``engine.spawning.enqueue_sent_wave`` on the receiver's field |
| ``bloon_boost`` | ``match.powers`` (caster) | ``SpawnModifierInstance`` added to the receiver's field (window starts on arrival) |
| ``sabotage_power`` | ``match.powers`` (caster, category Sabotage) | the power's task tree runs on the receiver's field (``engine.tasks.powers_sabotage``, event 51) |
| ``round_complete`` | ``match.rounds`` (guest completed) | host schedules the +4.0 s timer (or 2.0 s logic) |
| ``host_start_round`` | ``match.rounds`` (host scheduled a timer) | guest-side start time ``max(0.0001, hostTime - myTime)``; with synced clocks it equals the host's |
| ``net_tick`` | ``match.economy`` every 2.0 s per player | receiver's ``PlayerState.synced_opponent_cash/income`` (what its mirror knows) |
| ``lives`` | ``match.economy.lose_lives`` (event 9) | receiver's ``PlayerState.synced_opponent_lives`` |

Messages of the same ``deliver_at`` are delivered in ``seq`` order. Messages posted during tick t are delivered at
the earliest in tick t+1, even with latency 0. That is a sim convention: the real game handles network events
between frames.

**Handlers.** Delivery dispatches on ``kind`` through :data:`HANDLERS` (``@register_handler(kind)``). WS5 ships
``sent_wave``, ``net_tick``, ``lives`` and a default ``bloon_boost`` (payload = the ``SpawnModifierInstance``
fields). The round messages belong to WS2 (``match.rounds`` registers ``round_complete`` / ``host_start_round``);
WS4 may replace ``bloon_boost`` with ``register_handler("bloon_boost", replace=True)``. A kind without a handler
is reported once as ``UNIMPLEMENTED`` (``net:<kind>``) and dropped.

``deliver_at`` is computed from the match clock (``MatchState.time``, the host profile clock) at posting time.
"""

from __future__ import annotations

from bisect import insort
from typing import TYPE_CHECKING, Any, Callable

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.engine.phases import StepContext
    from bloonsim.match.state import MatchState, NetMessage

NetHandler = Callable[["MatchState", "GameData", "StepContext", "NetMessage"], None]

HANDLERS: dict[str, NetHandler] = {}


def register_handler(kind: str, *, replace: bool = False) -> Callable[[NetHandler], NetHandler]:
    """Decorator: register the delivery handler of a message kind (duplicates need ``replace=True``)."""

    def deco(fn: NetHandler) -> NetHandler:
        if kind in HANDLERS and not replace:
            raise ValueError(f"net kind {kind!r} already handled by {HANDLERS[kind].__module__}")
        HANDLERS[kind] = fn
        return fn

    return deco


def _key(m: "NetMessage") -> tuple[float, int]:
    return (m.deliver_at, m.seq)


def transit_latency(transit_ticks: int) -> float:
    """[send-split] The latency (s) that delivers a message posted in tick t in the NETWORK phase of tick
    ``t + transit_ticks`` (>= 1; half a tick short of the whole ticks, so float time cannot push it one tick on)."""
    from bloonsim.constants import DT

    return (max(1, int(transit_ticks)) - 0.5) * DT


def post(ms: "MatchState", ctx: "StepContext", sender: int, kind: str, payload: dict[str, Any],
         latency: float | None = None) -> None:
    """Post a message delivered ``latency`` s later (None: ``UnknownsConfig.network_latency_s``)."""
    from bloonsim.match.state import NetMessage

    if latency is None:
        latency = float(ms.config.unknowns.network_latency_s)
    msg = NetMessage(deliver_at=ms.time + latency, seq=ms.net_seq, sender=sender, kind=kind,
                     payload=dict(payload), posted_tick=ctx.tick)
    ms.net_seq += 1
    insort(ms.network, msg, key=_key)


def in_flight(ms: "MatchState", kind: str, sender: int | None = None) -> list["NetMessage"]:
    """Messages of ``kind`` (optionally from ``sender``) not yet delivered, in delivery order."""
    return [m for m in ms.network if m.kind == kind and (sender is None or m.sender == sender)]


def deliver_messages(ms: "MatchState", gd: "GameData", ctx: "StepContext") -> None:
    """Phase NETWORK: deliver every message with ``deliver_at <= now`` posted before this tick."""
    now = ms.time
    net = ms.network
    while net:
        m = net[0]
        # The list is sorted by (deliver_at, seq); a message posted this tick has deliver_at >= now and the
        # highest seqs, so the first undeliverable message ends the pass.
        if m.deliver_at > now or m.posted_tick >= ctx.tick:
            break
        net.pop(0)
        handler = HANDLERS.get(m.kind)
        if handler is None:
            ctx.report_unimplemented(f"net:{m.kind}")
            continue
        handler(ms, gd, ctx, m)


# ---- built-in handlers ----

@register_handler("net_tick")
def _on_net_tick(ms: "MatchState", gd: "GameData", ctx: "StepContext", m: "NetMessage") -> None:
    """``CGameScreen::HandleGameNetTick``: the receiver's mirror takes the sender's cash and income."""
    rx = ms.players[1 - m.sender]
    rx.synced_opponent_cash = float(m.payload["cash"])
    rx.synced_opponent_income = float(m.payload["income"])


@register_handler("lives")
def _on_lives(ms: "MatchState", gd: "GameData", ctx: "StepContext", m: "NetMessage") -> None:
    """Network event 9: sets the opponent's lives on the receiver's mirror."""
    ms.players[1 - m.sender].synced_opponent_lives = int(m.payload["lives"])


@register_handler("sent_wave")
def _on_sent_wave(ms: "MatchState", gd: "GameData", ctx: "StepContext", m: "NetMessage") -> None:
    """``CGameScreen::HandleSentBloonWave``: ``SendBloonWave(..., sendNet=0)`` on the receiver's own field."""
    deliver_sent_wave(ms, gd, ctx, m.sender, m.payload, posted_tick=m.posted_tick)


def deliver_sent_wave(ms: "MatchState", gd: "GameData", ctx: "StepContext", sender: int, payload: dict[str, Any],
                      *, posted_tick: int) -> bool:
    """Enqueue a sent wave on ``1 - sender``'s field now (the ``sent_wave`` delivery; [client] also the local
    player's purchase entering its own mirror of the opponent's queue in the purchase tick, ``match.sends``)."""
    from bloonsim.engine import spawning
    from bloonsim.match.events import Event, EventKind

    receiver = 1 - sender
    p = payload
    ok = spawning.enqueue_sent_wave(ms.sides[receiver], gd, ctx, p["bloonset"], camo=bool(p["camo"]),
                                    regrow=bool(p["regrow"]), sender=sender)
    if bool(getattr(gd.rules, "bloon_spawn_send_to_self", False)):
        # [pwf] Play With Fire: the same wave also enters the sender's own field (its second queue), same tick
        spawning.enqueue_self_wave(ms.sides[sender], gd, ctx, p["bloonset"], camo=bool(p["camo"]),
                                   regrow=bool(p["regrow"]), sender=sender)
    ctx.emit(Event(kind=EventKind.SEND_QUEUED, tick=ctx.tick, player=sender, side=receiver,
                   data={"bloonset": p["bloonset"], "camo": bool(p["camo"]), "regrow": bool(p["regrow"]),
                         "accepted": bool(ok), "posted_tick": posted_tick}))
    return bool(ok)


@register_handler("bloon_boost")
def _on_bloon_boost(ms: "MatchState", gd: "GameData", ctx: "StepContext", m: "NetMessage") -> None:
    """Default Bloon Boost arrival (ES §9.3): add a ``SpawnModifierInstance`` to the receiver's field. The payload
    carries the instance fields (``source``, ``remaining``, ``affects``, optional multipliers/params); its window
    starts now. WS4 may replace this handler (e.g. to also run ``ApplyModifierToWaves``)."""
    from bloonsim.engine.state import SpawnModifierInstance
    from bloonsim.f32 import f32

    p = dict(m.payload)
    inst = SpawnModifierInstance(
        id=ctx.new_id(), source=str(p.pop("source")), owner_player=m.sender, remaining=f32(p.pop("remaining")),
        affects=int(p.pop("affects")), speed_multiplier=float(p.pop("speed_multiplier", 1.0)),
        interval_multiplier=float(p.pop("interval_multiplier", 1.0)),
        health_multiplier=float(p.pop("health_multiplier", 1.0)),
        affects_children=bool(p.pop("affects_children", True)), persists=int(p.pop("persists", -1)),
        params=dict(p.pop("params", {})))
    ms.sides[1 - m.sender].spawn_modifiers.append(inst)
