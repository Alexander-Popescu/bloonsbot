"""Buying sends (ES §8.1-8.2; research/bloon_sends.md).  [WS5]

``CBloonSpawningScreen::SendBloons`` on the sender's client:
1. Refuse if the target's queue is full. The real client checks its *mirror* of the opponent's queue; the sim
   approximates it per ``UnknownsConfig.sender_queue_check``.
2. Require ``cost <= cash``.
3. ``RemoveMoney(cost)`` and ``UpdateIncome(eco)`` on the sender, immediately.
4. Post a ``sent_wave`` message (``match.network``). It enters the receiver's authoritative queue one network
   latency later (``engine.spawning.enqueue_sent_wave``). No ``BloonSpawnTimeMul``/``GapMul`` is applied to sends.

* cost = ``Cost * prod(general cost factors) * (camo ? CamoCostMod * prod(camo factors) : 1)
  * (regrow ? RegenCostMod * prod(regrow factors) : 1)``. Camo/regrow are not offered for MOAB-class. Costs are
  floats (camo BlueGroup1 = 92.4); float32 vs float64 arithmetic: ``UnknownsConfig.send_cost_arithmetic``.
* eco = ``IncomeChange * BloonSpawnIncomeMul * (MonkeyTown: x(1 + m) if > 0 else x(1 - m)) * power factors``;
  camo/regrow don't change it. Monkey Town ownership: ``UnknownsConfig.monkey_town_upgrade``.
* unlocked iff ``round >= max(0, trunc((UnlockRound + offset) * mult) - N)``. Camo needs CamoUnlockRound and regrow
  needs RegenUnlockRound (offset: ``UnknownsConfig.camo_regrow_unlock_offset_applies``).
* The round is the sender's own round counter (``SideState.round.round``, ``CRoundManager+0x28``).
* Bloon Boost does **not** attach to the purchase. It acts on the receiving field when the bloons spawn
  (``engine.bloons.add_bloon``).
* Power cost/eco factors (Budget Bloons, Camo/Regrow Efficiency, eco powers) do not exist in Boosts Only; they are
  1 here until a workstream implements those powers.

Rejection order: unknown send, unlock round, camo/regrow availability (the menu buttons), queue full, cash
(``SendBloons`` checks the queue before the cash).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

from bloonsim.constants import BLOON_TYPE_FLAGS, MOAB_CLASS_MIN_FLAG, SEND_QUEUE_SIZE
from bloonsim.f32 import f32

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.data.sends import BloonSetDef
    from bloonsim.engine.phases import StepContext
    from bloonsim.match.actions import ActionResult, SendBloons
    from bloonsim.match.state import MatchState


@dataclass(frozen=True, slots=True)
class SendQuote:
    bloonset: str
    camo: bool
    regrow: bool
    cost: float
    income_change: float
    unlocked: bool
    modifiers_allowed: bool  # camo/regrow allowed for this send at this round


def find_send(gd: "GameData", name: str) -> "BloonSetDef | None":
    for s in gd.sends:
        if s.name == name:
            return s
    return None


def is_moab_class(gd: "GameData", bloon: str) -> bool:
    """MOAB-class by the CONFIRMED type flag (``CalculateSetCost`` skips camo/regrow for types > 0xFFF)."""
    flag = BLOON_TYPE_FLAGS.get(bloon)
    if flag is not None:
        return flag >= MOAB_CLASS_MIN_FLAG
    return bool(gd.bloons[bloon].is_moab_class)


def unlock_round(gd: "GameData", d: "BloonSetDef", reducers: int = 0) -> int:
    """``SBloonSetInfo::CalculateUnlockRound`` minus the profile reducer list (``CheckAvailability``)."""
    r = gd.rules
    return max(0, math.trunc((d.unlock_round_file + r.bloon_unlock_round_offset) * r.bloon_unlock_round_multiplier)
               - reducers)


def modifier_unlock_rounds(ms: "MatchState", gd: "GameData") -> tuple[int, int]:
    """(camo, regrow) unlock rounds; the +offset is a knob (bloon_sends.md OQ 2)."""
    r = gd.rules
    off = r.bloon_unlock_round_offset if ms.config.unknowns.camo_regrow_unlock_offset_applies else 0
    return r.camo_unlock_round + off, r.regen_unlock_round + off


def owns_monkey_town(ms: "MatchState", gd: "GameData", player: int) -> bool:
    tower_type, path, tier = ms.config.unknowns.monkey_town_upgrade
    for t in ms.sides[player].towers.values():
        if t.type_name == tower_type and t.upgrade_seq.count(path) >= tier:
            return True
    return False


def _mul(a: float, b: float, use_f32: bool) -> float:
    return f32(a * b) if use_f32 else a * b


def quote(ms: "MatchState", gd: "GameData", player: int, bloonset: str, camo: bool, regrow: bool) -> SendQuote:
    """Price/eco/unlock of a send for ``player`` right now (also used by observations and the UI)."""
    d = find_send(gd, bloonset)
    if d is None:
        raise KeyError(f"unknown bloonset {bloonset!r}")
    rules = gd.rules
    u = ms.config.unknowns
    rnd = ms.sides[player].round.round
    unlocked = bool(rules.can_send_bloons) and rnd >= unlock_round(gd, d, ms.players[player].send_unlock_reducers)

    moab = is_moab_class(gd, d.bloon)
    camo_round, regrow_round = modifier_unlock_rounds(ms, gd)
    camo_ok = not moab and rnd >= camo_round
    regrow_ok = not moab and not rules.disable_regen_bloons and rnd >= regrow_round
    modifiers_allowed = (not camo or camo_ok) and (not regrow or regrow_ok)

    use_f32 = u.send_cost_arithmetic == "float32"
    cost = f32(d.cost) if use_f32 else float(d.cost)
    if camo and not moab:
        cost = _mul(cost, rules.camo_cost_mod, use_f32)
    if regrow and not moab:
        cost = _mul(cost, rules.regen_cost_mod, use_f32)

    eco = float(d.income_change) * float(rules.bloon_spawn_income_mul)
    if eco != 0.0 and owns_monkey_town(ms, gd, player):
        m = float(rules.monkey_town_income_multiplier)
        eco *= (1.0 + m) if eco > 0 else (1.0 - m)
    return SendQuote(bloonset=bloonset, camo=camo, regrow=regrow, cost=cost, income_change=eco,
                     unlocked=unlocked, modifiers_allowed=modifiers_allowed)


def queued_against(ms: "MatchState", sender: int) -> int:
    """Sender-side view of the receiver's queue size (``UnknownsConfig.sender_queue_check``)."""
    from bloonsim.match import network

    receiver = 1 - sender
    queued = len(ms.sides[receiver].spawner.send_queue)
    in_flight = len(network.in_flight(ms, "sent_wave", sender))
    return queued + in_flight


def buy_send(ms: "MatchState", gd: "GameData", ctx: "StepContext", player: int, action: "SendBloons",
             seq: int) -> "ActionResult":
    """Validate, charge, change income, post the ``sent_wave`` message to the opponent."""
    from bloonsim.match import economy, network
    from bloonsim.match.actions import ActionResult, RejectReason
    from bloonsim.match.events import Event, EventKind

    def reject(reason: RejectReason, **info: object) -> ActionResult:
        return ActionResult(tick=ctx.tick, player=player, seq=seq, action=action, accepted=False, reason=reason,
                            info=dict(info))

    if find_send(gd, action.bloonset) is None:
        return reject(RejectReason.UNKNOWN_SEND)
    q = quote(ms, gd, player, action.bloonset, action.camo, action.regrow)
    if not q.unlocked:
        return reject(RejectReason.SEND_LOCKED)
    if not q.modifiers_allowed:
        return reject(RejectReason.MODIFIER_LOCKED)
    if ms.config.unknowns.sender_queue_check != "queue_plus_in_flight":
        ctx.report_unknown("sender_queue_check", f"unsupported value {ms.config.unknowns.sender_queue_check!r}")
    if queued_against(ms, player) >= SEND_QUEUE_SIZE:
        return reject(RejectReason.QUEUE_FULL)
    if not economy.spend(ms, ctx, player, q.cost):
        return reject(RejectReason.INSUFFICIENT_CASH, cost=q.cost)
    economy.update_income(ms, gd, ctx, player, q.income_change)
    network.post(ms, ctx, player, "sent_wave",
                 {"bloonset": action.bloonset, "camo": bool(action.camo), "regrow": bool(action.regrow)})
    st = ms.players[player].stats
    st["sends"] = st.get("sends", 0) + 1
    st["send_cost"] = st.get("send_cost", 0.0) + q.cost
    st["send_eco"] = st.get("send_eco", 0.0) + q.income_change
    ctx.emit(Event(kind=EventKind.SEND_PURCHASED, tick=ctx.tick, player=player, side=1 - player,
                   data={"bloonset": action.bloonset, "camo": bool(action.camo), "regrow": bool(action.regrow),
                         "cost": q.cost, "income_change": q.income_change}))
    return ActionResult(tick=ctx.tick, player=player, seq=seq, action=action, accepted=True,
                        info={"cost": q.cost, "income_change": q.income_change})
