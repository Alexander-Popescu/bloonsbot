"""Buying sends (ES §8.1-8.2; research/bloon_sends.md).  [WS5]

``CBloonSpawningScreen::SendBloons`` on the sender's client:
1. Refuse if the target's queue is full. The real client checks its *mirror* of the opponent's queue (CONFIRMED,
   :func:`queued_against`, ``UnknownsConfig.sender_queue_check`` "mirror"): each wave enters it at its purchase
   ([send-mirror] ``PlayerState.mirror_lag``); the receiver never refuses a wave.
2. Require ``cost <= cash``.
3. ``RemoveMoney(cost)`` and ``UpdateIncome(eco)`` on the sender, immediately.
4. Post a ``sent_wave`` message (``match.network``). It enters the receiver's authoritative queue one network
   latency later (``engine.spawning.enqueue_sent_wave``). No ``BloonSpawnTimeMul``/``GapMul`` is applied to sends.

* cost = ``Cost * prod(general cost factors) * (camo ? CamoCostMod * prod(camo factors) : 1)
  * (regrow ? RegenCostMod * prod(regrow factors) : 1)``. [RE-BLOONS] CONFIRMED float32 in the order of
  CalculateSetCost (``UnknownsConfig.send_cost_arithmetic = "float32"``).
* [fix-sends] CONFIRMED: a MOAB-class send accepts camo/regrow (the toggles are global): its price ignores them
  (type > 0xfff) and its bloons get neither status (MOAB-class StatusImmunity lists Camo and Regen).
* eco = ``IncomeChange * BloonSpawnIncomeMul * (MonkeyTown: x(1 + m) if IncomeChange >= 0 else x(1 - m)) * power
  factors`` ([RE-BLOONS] CONFIRMED float32 result of double math); camo/regrow don't change it. Monkey Town
  ownership: ``UnknownsConfig.monkey_town_upgrade`` (CONFIRMED MonkeyVillage path 0 tier >= 3).
* unlocked iff ``round >= max(0, trunc(f32(max(UnlockRound + offset, 0) * mult)) - N)``. Camo needs CamoUnlockRound
  and regrow needs RegenUnlockRound, raw (CONFIRMED: ``UnknownsConfig.camo_regrow_unlock_offset_applies = False``).
* The round is the sender's own round counter (``SideState.round.round``, ``CRoundManager+0x28``).
* Bloon Boost does **not** attach to the purchase. It acts on the receiving field when the bloons spawn
  (``engine.bloons.add_bloon``).
* Power cost factors: every spawn modifier of the sender's own field (``CalculateSetCost``; [pw-bloon]
  ``engine.tasks.powers_bloon.send_cost_multiplier``: Camo Regrow Efficiency, Budget Bloons' BloonCostMultiplier).
* [pw-eco] Power eco factors come from the spawn modifiers in the sender's own field
  (``SideState.spawn_modifiers[*].params``: IncomeNegativeMultiplier, IncomePositiveMultiplier; 1.0 in Boosts
  Only).

Rejection order: unknown send, unlock round, camo/regrow availability (the menu buttons), queue full, cash
(``SendBloons`` checks the queue before the cash).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

from bloonsim.constants import BLOON_TYPE_FLAGS, DT, MOAB_CLASS_MIN_FLAG, SEND_QUEUE_SIZE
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
    """``SBloonSetInfo::CalculateUnlockRound`` minus the profile reducer list (``CheckAvailability``).

    [RE-BLOONS] CONFIRMED @0x1000c1cec: v = max(offset (rules+0x30c) + file, 0) (signed int);
    r = trunc(f32(float(v) * mult (rules+0x31c))) - reducers, clamped at 0."""
    r = gd.rules
    v = max(int(d.unlock_round_file) + int(r.bloon_unlock_round_offset), 0)
    return max(0, math.trunc(f32(f32(float(v)) * f32(r.bloon_unlock_round_multiplier))) - reducers)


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


def quote(ms: "MatchState", gd: "GameData", player: int, bloonset: str, camo: bool, regrow: bool, *,
          round: int | None = None) -> SendQuote:  # noqa: A002
    """Price/eco/unlock of a send for ``player`` right now (also used by observations and the UI).

    ``round``: quote as if the sender's round counter were ``round`` (unlocks only; price and eco do not depend
    on the round). Everything else (Monkey Town, reducers, rules) is read from ``ms`` as is. Never mutates."""
    d = find_send(gd, bloonset)
    if d is None:
        raise KeyError(f"unknown bloonset {bloonset!r}")
    rules = gd.rules
    u = ms.config.unknowns
    rnd = ms.sides[player].round.round if round is None else int(round)
    unlocked = bool(rules.can_send_bloons) and rnd >= unlock_round(gd, d, ms.players[player].send_unlock_reducers)

    moab = is_moab_class(gd, d.bloon)
    camo_round, regrow_round = modifier_unlock_rounds(ms, gd)
    # [fix-sends] the toggles are global (UpdateAvailability: round only); a MOAB-class send accepts them: the price
    # skips them (CalculateSetCost: type <= 0xfff only, @0x1004b4543) and the Camo/Regen statuses that
    # CBloonWave::SpawnBloon adds (@0x10034adb7 / @0x10034ade6) are refused by StatusImmunity (AddStatusEffect
    # @0x100172b53). Swamp trace 31189-32826: 17 ZOMGGroup1 with camo and regen, the ZOMG (31348) has neither status.
    camo_ok = rnd >= camo_round
    regrow_ok = not rules.disable_regen_bloons and rnd >= regrow_round
    modifiers_allowed = (not camo or camo_ok) and (not regrow or regrow_ok)

    side = ms.sides[player]
    # [pw-eco] the sender's own CBloonManager (SendBloons sys+0xe0); analysis views may be bare namespaces
    mods = getattr(side, "spawn_modifiers", ())
    if u.send_cost_arithmetic == "float32":
        # [RE-BLOONS] CONFIRMED CBloonSpawningScreen::CalculateSetCost @0x1004b43b0 (float32, this order): m = 1.0
        # (@0x100b0dfb0) x spawn-modifier cost mults (none here); type <= 0xfff only: m = f32(m * CamoCostMod
        # rules+0x34c), then m = f32(m * RegenCostMod rules+0x35c); cost = f32(m * Cost(set+0x40)).
        # [pw-bloon] the spawn-modifier cost mults of the sender's own field (Camo Regrow Efficiency, Budget Bloons):
        # engine.tasks.powers_bloon.send_cost_multiplier (identical to the plain product without modifiers)
        if hasattr(side, "spawn_modifiers"):
            from bloonsim.engine.tasks.powers_bloon import send_cost_multiplier

            m = send_cost_multiplier(side, rules, camo=camo, regrow=regrow, moab=moab)
        else:
            m = 1.0
            if camo and not moab:
                m = f32(m * f32(rules.camo_cost_mod))
            if regrow and not moab:
                m = f32(m * f32(rules.regen_cost_mod))
        cost = f32(m * f32(d.cost))
    else:
        cost = float(d.cost)
        if camo and not moab:
            cost = _mul(cost, rules.camo_cost_mod, False)
        if regrow and not moab:
            cost = _mul(cost, rules.regen_cost_mod, False)

    # [RE-BLOONS] CONFIRMED CBloonSpawningScreen::CalculateIncomeChange @0x1004b4056: mul = rules+0xac (float32);
    # Monkey Town owned (GetNumberOfUpgradedTowers(0x2000, (3, 0)) @0x1004b4236): in double,
    # f32((1 +/- MTIM(double rules+0x160)) * base * mul) with the sign test on base (>= 0 -> 1 + MTIM, 1.0 @0x100b0dab0);
    # else f32(mul * base); then x the spawn-modifier income mults (none here).
    base = f32(d.income_change)
    mul = f32(rules.bloon_spawn_income_mul)
    if owns_monkey_town(ms, gd, player):
        mt = float(rules.monkey_town_income_multiplier)
        eco = f32(((1.0 + mt) if base >= 0.0 else (1.0 - mt)) * base * mul)
    else:
        eco = f32(mul * base)
    if mods:
        # [pw-eco] CONFIRMED CalculateIncomeChange 0x1004b40f5-0x1004b41ef / 0x1004b4295-0x1004b42da: A = prod
        # IncomeNegativeMultiplier (+0xe8), B = prod IncomePositiveMultiplier (+0xf8) over the sender's own spawn
        # modifiers (float32); eco = f32(eco * (eco < 0 ? A : B)). Budget Bloons: IncomeNegativeMultiplier 0.5.
        neg = pos = 1.0
        for sm in mods:
            neg = f32(neg * f32(float(sm.params.get("IncomeNegativeMultiplier", 1.0))))
            pos = f32(pos * f32(float(sm.params.get("IncomePositiveMultiplier", 1.0))))
        eco = f32(eco * (neg if eco < 0.0 else pos))
    return SendQuote(bloonset=bloonset, camo=camo, regrow=regrow, cost=cost, income_change=eco,
                     unlocked=unlocked, modifiers_allowed=modifiers_allowed)


def _arrival_tick(deliver_at: float, now: float, tick: int, posted_tick: int) -> int:
    """The tick whose phase NETWORK delivers a message (``match.network``: ``deliver_at <= time``, one ``DT`` per
    tick, never the posting tick; the rounding of ``analysis.sends.sender_view``). Mirrored in ``fs_round.cpp``."""
    return max(tick + max(0, math.ceil((deliver_at - now) / DT - 1e-9)), posted_tick + 1)


def _receiver_finishes(ms: "MatchState", sender: int, gd: "GameData | None") -> list[int | None]:
    """The tick the last bloon of each of ``sender``'s waves the receiver still holds spawns on the receiver's field
    (queue, then the waves in flight; None: an in-flight wave costed without ``gd``), oldest first."""
    from bloonsim.engine.spawning import sent_wave_runtime, wave_remaining_ticks
    from bloonsim.match import network

    side = ms.sides[1 - sender]
    now = ms.time
    t = ms.tick
    cursor = t  # first tick the next wave can tick (the head ticks in this tick's ROUND_SPAWNING)
    out: list[int | None] = []
    for w in side.spawner.send_queue:
        finish = cursor + wave_remaining_ticks(w) - 1
        cursor = finish + 1
        out.append(finish)
    for m in network.in_flight(ms, "sent_wave", sender):
        if gd is None:
            out.append(None)
            continue
        a = _arrival_tick(m.deliver_at, now, t, m.posted_tick)
        w = sent_wave_runtime(gd, m.payload["bloonset"], camo=False, regrow=False, sender=sender,
                              modifiers=side.spawn_modifiers)
        finish = max(a, cursor) + wave_remaining_ticks(w) - 1  # empty queue on arrival: ticks at once (G4)
        cursor = finish + 1
        out.append(finish)
    return out


def _mirror_aligned(ms: "MatchState", sender: int, gd: "GameData | None") -> tuple[list[int | None], list[int]]:
    """[send-mirror] (per wave of ``sender`` the receiver still holds, oldest first: its finish on the sender's mirror;
    the lags used). A wave's mirror finish = its finish on the receiver now - its lag (``PlayerState.mirror_lag``:
    how much later the receiver runs it, fixed at its purchase), so a spawn modifier that reaches the queued waves
    later (Jam Packed's IntervalMult on the receiver's queue, DUDOOYY t6526) moves both copies alike. A wave gone from
    the receiver is gone from the mirror (each wave enters the mirror at its purchase, the receiver at its arrival,
    both in order: the mirror never runs later), so the lags are the receiver's newest waves'; an older wave with no
    lag (a state built from a snapshot) keeps its receiver finish."""
    fr = _receiver_finishes(ms, sender, gd)
    lag = [int(x) for x in getattr(ms.players[sender], "mirror_lag", None) or ()]
    k = min(len(lag), len(fr))
    lag = [0] * (len(fr) - k) + lag[len(lag) - k:]
    return [None if f is None else f - g for f, g in zip(fr, lag)], lag


def queued_against(ms: "MatchState", sender: int, gd: "GameData | None" = None,
                   latency: float | None = None) -> int:
    """[send-mirror] The sender's mirror of the receiver's queue size, counted at this tick: the sender's waves whose
    last bloon spawns on the mirror after this tick. ``SendBloons`` @0x1004b4bcc tests ``IsBloonSendQueueFull``
    @0x100157302 (``size(rm+0x48) >= CGameRules+0x3a4``) on the sender's local mirror of the opponent's field
    (@0x1004b4bf8), which got each earlier send at its purchase (``SendBloonWave(sendNet=1)`` @0x1004b4da2) and runs
    the same head-only queue: each wave finishes there at max(purchase, previous finish + 1) + duration - 1
    (:func:`_mirror_aligned`); [send-head] the head (the wave still spawning, last bloon at or after this tick) is not
    counted, only the waves behind it (``UnknownsConfig.sender_queue_check``). The receiver's own queue never decides: it got each wave one transit later
    and holds it longer when earlier waves had longer transits. ``latency`` is kept for the callers (it no longer
    changes the count). "queue_plus_in_flight": the old approximation (no head subtraction)."""
    if ms.config.unknowns.sender_queue_check == "queue_plus_in_flight":
        from bloonsim.match import network

        return len(ms.sides[1 - sender].spawner.send_queue) + len(network.in_flight(ms, "sent_wave", sender))
    t = ms.tick
    # [send-head] the head (the wave spawning now) is not in the counted queue: size(rm+0x48) holds the waves behind
    # it. Swamp trace tick 1457: accepted with the receiver at 5 waves, head 1 bloon left (either rule); frame 3659: a
    # field holding 6 waves (this rule). The game accepted DUDOLAO 7869 / 8015 (the mirror's head last spawns 5 / 3
    # ticks later) and 12838 (5 waves behind a LeadSpaced1 head bought at 12555), all refused with the head counted;
    # over the 89 ZOMG probe records the queue-full refusals fall from 11 in 5 records to 2 in 2 (DUDOLAO 12841,
    # DUDLYPA PinkGroup1), the records with no input departure through rounds 11-15 / 16-20 / 21+ from 64 / 34 / 18
    # to 68 / 37 / 20. Accepted sends cannot show a rule too loose: the record holds no refused click.
    alive = sum(1 for f in _mirror_aligned(ms, sender, gd)[0] if f is None or f >= t)
    return max(0, alive - 1)


def mirror_record(ms: "MatchState", gd: "GameData", sender: int, bloonset: str, camo: bool, regrow: bool,
                  latency: float | None) -> None:
    """[send-mirror] A purchase now: its wave enters the sender's mirror in this tick (it ticks in this tick's
    ROUND_SPAWNING) and the receiver's queue at its arrival (``latency``: this purchase's transit, None: the network
    latency); the difference of the two finishes is appended to ``PlayerState.mirror_lag``, trimmed to the receiver's
    waves."""
    from bloonsim.engine.spawning import sent_wave_runtime, wave_remaining_ticks

    p = ms.players[sender]
    mf, lag = _mirror_aligned(ms, sender, gd)
    fr = _receiver_finishes(ms, sender, gd)
    t = ms.tick
    now = ms.time
    lat = float(ms.config.unknowns.network_latency_s) if latency is None else float(latency)
    arrive = _arrival_tick(now + lat, now, t, t)
    w = sent_wave_runtime(gd, bloonset, camo=camo, regrow=regrow, sender=sender,
                          modifiers=ms.sides[1 - sender].spawn_modifiers)
    d = wave_remaining_ticks(w)
    m_prev = max([f for f in mf if f is not None] or [t - 1])
    r_prev = max([f for f in fr if f is not None] or [arrive - 1])
    m_fin = max(t, m_prev + 1) + d - 1
    r_fin = max(arrive, r_prev + 1) + d - 1
    p.mirror_lag = lag + [max(0, int(r_fin - m_fin))]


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
    if ms.config.unknowns.sender_queue_check not in ("mirror", "queue_plus_in_flight"):
        ctx.report_unknown("sender_queue_check", f"unsupported value {ms.config.unknowns.sender_queue_check!r}")
    from bloonsim.match.client import is_local, is_mirror

    # [spectator] a Battles TV spectator never runs SendBloons: a send reaches it as network event 18
    # (HandleSentBloonWave, no queue test), already accepted by the real sender's mirror check; [client] the same
    # for the mirror field's owner (the opponent's send arrives as event 18 on the local field)
    local = is_local(ms.config, player)
    # [send-split] a recorded send's own transit to the receiver's queue (None: the network latency)
    tt = getattr(action, "transit_ticks", None)
    from bloonsim.match.network import transit_latency

    lat = None if tt is None or local else transit_latency(int(tt))
    if not is_mirror(ms.config, player):
        if local:
            # [client] the local player's SendBloons tests IsBloonSendQueueFull on its own mirror of the opponent's
            # field (@0x1004b4bf8), which the sim's other slot is: its queue size as it stands before the tick
            full = len(ms.sides[1 - player].spawner.send_queue) >= SEND_QUEUE_SIZE
        else:
            full = queued_against(ms, player, gd, lat) >= SEND_QUEUE_SIZE
        if full:
            return reject(RejectReason.QUEUE_FULL)
    if not economy.spend(ms, ctx, player, q.cost):
        return reject(RejectReason.INSUFFICIENT_CASH, cost=q.cost)
    economy.update_income(ms, gd, ctx, player, q.income_change)
    payload = {"bloonset": action.bloonset, "camo": bool(action.camo), "regrow": bool(action.regrow)}
    if ms.config.unknowns.sender_queue_check == "mirror":
        mirror_record(ms, gd, player, action.bloonset, bool(action.camo), bool(action.regrow), lat)
    if local:
        # [client] SendBloonWave(sendNet = 1) @0x1004b4da2 on the local mirror of the opponent's field, in the
        # purchase tick, before CRoundManager::Process (session P frame 1551: cash 1150 -> 1125, income 251 and the
        # wave already at timer -Interval + dt on the mirror's queue in the same frame); the real receiver gets event
        # 18 one latency later, which this sim does not simulate (the other field is that mirror)
        network.deliver_sent_wave(ms, gd, ctx, player, payload, posted_tick=ctx.tick)
    else:
        network.post(ms, ctx, player, "sent_wave", payload, latency=lat)
    st = ms.players[player].stats
    st["sends"] = st.get("sends", 0) + 1
    st["send_cost"] = st.get("send_cost", 0.0) + q.cost
    st["send_eco"] = st.get("send_eco", 0.0) + q.income_change
    ctx.emit(Event(kind=EventKind.SEND_PURCHASED, tick=ctx.tick, player=player, side=1 - player,
                   data={"bloonset": action.bloonset, "camo": bool(action.camo), "regrow": bool(action.regrow),
                         "cost": q.cost, "income_change": q.income_change}))
    return ActionResult(tick=ctx.tick, player=player, seq=seq, action=action, accepted=True,
                        info={"cost": q.cost, "income_change": q.income_change})
