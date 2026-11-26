"""What the bot does off its plan: forks of the real position (:func:`run`), the defensive answers in their order
(:func:`answers`), the one that holds and is back on the plan soonest (:func:`defend`), the sends a player can pay
for (:func:`rushes`) and the guaranteed kill (:func:`kill`).

Every question is one fork: a copy of the real position stepped on the engine with our plan followed in it (the same
:mod:`~bloonsim.decision_core.plan` functions the live player uses), bananas collected, and optionally a list of our
actions, a list of his, and a stream of sends by one side. A fork returns the lives each side lost and when the
plan's checkpoint was reached. Nothing here has a price.

Every number the decisions here read is a field of ``plan.Params``, passed as ``pr`` (default ``plan.DEFAULT``);
the module-level names of the same name are its defaults. :data:`DELAY_TICKS` and :data:`PANEL_DELAY_TICKS` (the
game's input latency, the harness's too) are not parameters.
"""

from __future__ import annotations

import math
import threading
from dataclasses import dataclass
from typing import Any, Sequence

from bloonsim.decision_core import plan as P
from bloonsim.decision_core.plan import DEFAULT, DEFEND_MARGIN, Params

HOLD_TICKS, THINK_TICKS, HOLD_N, GOAL_N = DEFAULT.HOLD_TICKS, DEFAULT.THINK_TICKS, DEFAULT.HOLD_N, DEFAULT.GOAL_N
RUSH_TICKS, RUSH_N, KILL_MARGIN, KILL_AHEAD = DEFAULT.RUSH_TICKS, DEFAULT.RUSH_N, DEFAULT.KILL_MARGIN, DEFAULT.KILL_AHEAD
KILL_FORKS, KILL_LAG, CHUNK_TICKS = DEFAULT.KILL_FORKS, DEFAULT.KILL_LAG, DEFAULT.CHUNK_TICKS
#: our action lands this many ticks after it is decided (:func:`delay`): a send (and any action not in
#: :data:`PANEL_KINDS`) ``DELAY_TICKS``; an action issued through a panel ``PANEL_DELAY_TICKS`` (live, decision tick ->
#: game event: frame -> first input 7-9, the panel's inputs about 35 more; ``tools/live_measure.py``)
DELAY_TICKS = 9
PANEL_DELAY_TICKS = 50
PANEL_KINDS = frozenset({"PlaceTower", "UpgradeTower", "SellTower", "ActivatePower"})


def delay(a: Any) -> int:
    """The ticks from the decision of our action ``a`` to its landing."""
    return PANEL_DELAY_TICKS if type(a).__name__ in PANEL_KINDS else DELAY_TICKS
#: lives added to the receiver of our stream, so the damage past his death is counted
_EXTRA_LIVES = 1_000_000
#: the forks run in this process (the players report their share)
FORKS = [0]
#: the forks run on each thread (:func:`forks_here`: a live kill job's count is its own)
_HERE = threading.local()


def forks_here() -> int:
    """The forks :func:`run` has started on this thread."""
    return getattr(_HERE, "n", 0)


def gate(ev: Any) -> None:
    """Every :func:`run` on this thread first waits until ``ev`` (a ``threading.Event``) is set."""
    _HERE.gate = ev


@dataclass(frozen=True)
class Answer:
    """One answer: its actions in order (sales first), the cash its purchase takes (never a term of the score),
    what it sells (words), its place in the order (0 a step of the plan, 1 an upgrade of a standing tower, 2 Red
    Hot Spikes, 3 Tower Boost, 4 a tower the plan does not have; one paid by farm sales comes after all of
    those)."""

    label: str
    actions: tuple
    cost: float
    sells: tuple[str, ...] = ()
    group: int = 0
    short: bool = False  # the cash and every farm sale together do not pay it: it can only be waited for


def held(rows: Sequence[dict]) -> bool:
    """Whether the think that wrote ``rows`` (:func:`defend`) found the position holding as it is."""
    return bool(rows) and rows[0].get("state") == "holds"


def money_step(thought: bool, short: Any, think: Any, ok: Any = None) -> list | None:
    """The one rule of an economy step of the plan (``plan.next``), for the live player and every fork
    (:func:`run`): it is played only after a think that bought nothing and found the position holding, and
    (``ok`` given: where thinks run) only when ``ok()``, the step's fork to the end of the next round, holds
    (:func:`licensed`; :func:`next_end`). ``thought``: a think ran on this call (and bought nothing); ``short()``: the last think's
    position does not hold (until a think finds it holding, no economy step), or it is the round of our last farm
    sale (no economy step until the next round starts); ``think()``: run a think now, its actions. None: play
    the step; else the actions played instead of it (the think's answer; []: the step waits)."""
    acts = [] if thought or short() else think()
    if acts or short():
        return acts
    return [] if ok is not None and not ok() else None


def next_end(state: Any, gd: Any, pr: Params = DEFAULT) -> int:
    """The ticks from ``state`` to the end of the next round (at least :data:`HOLD_TICKS`)."""
    from bloonsim.economy.ledger import round_ticks

    rnd, into = P.clock(state)
    return max(pr.HOLD_TICKS, round_ticks(gd, max(1, rnd)) - into * (rnd > 0) + round_ticks(gd, max(1, rnd) + 1))


def lives_now(state: Any) -> tuple[int, int]:
    """Both players' lives in ``state``."""
    return int(state.players[0].lives), int(state.players[1].lives)


def round_lives(line: dict, state: Any) -> tuple[int, int]:
    """Both players' lives at the start of the current round, the one value every lives budget of the bot is read
    from (``plan.past``'s ``start``): ``line["opening"]``, recorded from ``state`` (with ``line["round"]``) when its
    round number (``plan.clock``) differs from the one recorded. ``line``: the state the live player carries from
    call to call (the live player's, ``run``'s ``line``)."""
    rnd = P.clock(state)[0]
    if line.get("round") != rnd:
        line["round"], line["opening"] = rnd, lives_now(state)
    return line["opening"]


def licensed(state: Any, me: int, gd: Any, acts: Sequence[Any], steps: P.Plan, sold: Any,
             issued: Sequence[tuple[Any, int]] = (), zero: bool = False, hush: int = -1,
             opening: tuple[int, int] | None = None, pr: Params = DEFAULT) -> bool:
    """Whether the fork of ``state`` with the economy step's ``acts`` bought now, to the end of the next round
    (:func:`next_end`), with the plan's defence followed and no economy step played (``run``'s ``money`` False), on
    while a bloon he sent is on our side, loses no lives to the round's own bloons and its lives lost to his sent
    bloons are within the round's spare (``plan.past`` from our lives at the round's start, ``opening``:
    :func:`round_lives`, None: our lives in ``state``); ``zero``: loses no lives."""
    for x in acts:
        steps = P.claim(steps, state, me, x, sold)[0]
    f = run(state, me, gd, ours=acts, steps=steps, sold=sold, ticks=next_end(state, gd, pr), issued=issued,
            money=False, sent=True, hush=hush, pr=pr)
    lives = int(state.players[int(me)].lives)
    return f[0] == 0 if zero else f[0] == f[5] and P.past(f[5], lives, (opening or lives_now(state))[int(me)], pr) == 0


def owed(issued: Sequence[tuple[Any, int]], ms: Any, me: int, gd: Any, now: int | None = None) -> float:
    """The cash the (action, the tick it lands) of ``issued`` still take on ``ms`` (``now``: those landing after it)."""
    return sum(c for a, t in issued if now is None or int(t) > now for c in (P.cost([a], ms, me, gd),) if c < math.inf)


def bananas(ms: Any, me: int) -> list[tuple[float, float]]:
    from bloonsim.engine.collectables import collectables_of

    return [(float(c.x), float(c.y)) for c in collectables_of(ms.sides[int(me)], int(me))]


def run(state: Any, me: int, gd: Any, *, ours: Sequence[Any] = (), his: Sequence[Any] = (), stream: Sequence[Any] = (),
        by: int | None = None, counter: Sequence[Any] = (), start: int = 0, need: float | None = None,
        lag: int = 0, foe: bool = False,
        steps: P.Plan = P.Plan(), sold: Any = (), ticks: int | None = None,
        towers: Sequence[str] | None = None, goal: int | None = None, least: int = 0, late: Sequence[Any] = (),
        sales: bool = True, whole: bool = False, issued: Sequence[tuple[Any, int]] = (), money: bool = True,
        answer: Any = None, zero: bool = False, rival: tuple[P.Plan, bool] | None = None, sent: bool = False,
        hush: int = -1, until_round: int | None = None, line: dict | None = None,
        opening: tuple[int, int] | None = None, pr: Params = DEFAULT) -> tuple[int, int, int, Any, int | None, int]:
    """One fork of ``state``: (lives we lost, lives he lost, ticks it ran: to the death when a side dies, the fork's
    rollout at its end, the ticks after which every step of ``steps.all`` up to index ``goal`` was done: None, not within
    ``ticks``; of the lives we lost, those lost to bloons he sent: the engine's counter, ``Rollout.sent_leaked``, the
    rest were lost to the round's own bloons). With ``goal`` the fork ends once that is reached and ``least`` ticks have run.
    ``ours`` / ``his``: actions landing after the enact delay (ours ``start`` ticks later); ``late``: ours, issued at
    the first chunk our cash covers them; ``stream``: player ``by``'s sends and Bloon Boost, from ``start`` plus
    ``lag`` ticks on, each send issued when the queue takes it; ``counter``: the other player's, from now; every
    send of either stream when its sender's cash pays it too. ``foe``:
    the stream's target uses every defensive power he holds (:func:`powers`; ours: the bot's) as soon as the engine
    takes it while sent bloons are on his track. With a stream the fork ends
    when the streams are out and their bloons gone (``whole``: not then; it runs its ``ticks``, the plan followed
    and, with ``towers``, the defence thinking to its last chunk); with ``need`` (the race of a kill) also once he has lost ``need``
    lives or we have lost ours (no margin: a kill's start puts :data:`DEFEND_MARGIN` on the lives returned).
    ``steps`` / ``sold``: our plan and the steps it goes on without, followed as live (``plan.next``, a buy step's
    spot by ``plan.fit``): a due defence step at once, before any think; an economy step by the one rule
    (:func:`money_step`): in a fork with no ``towers`` no think runs (a think is forks of its own), so it is the
    line in which no later think buys, and the step waits only for ``late``. ``towers``: our loadout; given, we
    defend in the fork as live (on every think the answer of :func:`defend` to what is on our side, played before
    any economy step; a placement of it closes the plan step it plays, ``plan.claim``) and keep our real lives;
    ``sales`` False: no answer that sells is taken. ``issued``: (action, the tick it lands) of ours already issued
    and on their way, submitted after ``ours`` at that tick (now, if it has passed); no plan step is played before
    the last of them has landed, as live. ``money`` False: no economy step of the plan is played (the position
    without economy: :func:`defend`'s hold forks). ``answer(rollout, ticks run)``: called after every chunk (the
    stream's target buying his defence in a kill's fork, :func:`_answer`). ``zero``: the thinks' :func:`defend`
    holds only when its fork loses no lives. ``rival``: (his plan, his ``zero``): the other player plays it as we
    play ours, with ``towers`` his loadout and his own thinks, every chunk after ours. ``sent``: past ``ticks`` the fork runs on
    while a bloon he sent is on our track, in our queue or on its way to us, to :data:`RUSH_TICKS` at most, and on
    past our death: the lives we lost count the whole leak (the ticks it ran: to our death). ``hush``: the round in
    which our last farm sale was made (-1: none); in that round no economy step is played, as live. The fork sets it
    itself when a sale of ours is in it (``ours``, ``issued`` or a think's answer) and passes it to its thinks (the
    rival's own, from -1). ``until_round``: the fork ends at the first chunk that starts in that round. ``line``:
    ``{"dropped": set, "hush": int}``, the state the live player carries between calls, in place of ``sold``,
    ``hush`` and ``opening``: our plan's dropped steps are that set itself (``plan.next`` adds to it), our ``hush``
    at the end is written back, and the lives at the round's start are :func:`round_lives` of it at the fork's
    start (the plan search's games, ``search.Game.fwd``). ``opening``: both players' lives at the start of the
    round (:func:`round_lives`; None: their lives in ``state``), every think of the fork's (``defend``,
    ``licensed``) for its whole length, past a round's end too. ``pr``: the parameters, ours and the rival's
    thinks' (``ticks`` None: ``pr.HOLD_TICKS``)."""
    from bloonsim.constants import SEND_QUEUE_SIZE
    from bloonsim.fast.rollout import Rollout
    from bloonsim.match.actions import CollectAt
    from bloonsim.match.snapshot import clone_state

    g = getattr(_HERE, "gate", None)
    if g is not None:
        g.wait()
    FORKS[0] += 1
    _HERE.n = forks_here() + 1
    me, him = int(me), 1 - int(me)
    ticks = pr.HOLD_TICKS if ticks is None else ticks
    ms = clone_state(state)
    real = int(ms.players[me].lives)
    if by is not None and towers is None:
        ms.players[1 - by].lives += _EXTRA_LIVES
    if sent:
        ms.players[me].lives += _EXTRA_LIVES
    lives0 = (int(ms.players[me].lives), int(ms.players[him].lives))
    r = Rollout(ms, gd, copy=False, require_native=False)
    t0, theirs0 = int(r.tick), r.sent_leaked(me)
    for a in ours:
        r.submit(me, a, t0 + int(start) + delay(a))
    hush = hush if line is None else int(line["hush"])
    op = (opening or lives_now(state)) if line is None else round_lives(line, state)
    hush = P.clock(ms)[0] if any(type(a).__name__ == "SellTower" for a in [*ours, *(a for a, _t in issued)]) else hush
    for a, t in issued:
        r.submit(me, a, max(t0, int(t)))
    for a in his:
        r.submit(him, a, t0 + DELAY_TICKS)
    # (sender, sends left, from)
    flows = [] if by is None else [(by, list(stream), t0 + int(start) + int(lag) + DELAY_TICKS)]
    if counter:
        flows.append((1 - by, list(counter), t0 + DELAY_TICKS))
    hurt, was = 0, lives0[1]  # his losses summed by chunk: a life pickup that cuts his lives to the game's limit is none
    lost, ml, died = 0, lives0[0], None  # ours the same way; died: the ticks to our death

    def player(who: int, steps: P.Plan, sold: Any, wait: int, late: tuple, due: list, zero: bool,
               hush: int) -> tuple[Any, dict]:
        """(the chunk's play of player ``who`` as live: his plan and, with ``towers``, his thinks; his state)."""
        st = dict(steps=steps, sold=sold, wait=wait, late=late, think=0, short=False, hush=hush)

        def ponder(ms: Any, now: int) -> list:
            """A think of the defended fork: its answer's actions (the plan's spots fitted first, as live)."""
            st["steps"] = P.fit(st["steps"], ms, who, gd, st["sold"])[0]
            rows: list = []
            a = defend(ms, who, gd, towers, st["steps"], st["sold"], rows, sales, zero=zero, hush=st["hush"],
                       opening=op, pr=pr)
            st["short"] = not held(rows)
            st["hush"] = P.clock(ms)[0] if a is not None and a.sells else st["hush"]
            st["think"] = now + (pr.THINK_TICKS if a is None else max(map(delay, a.actions), default=DELAY_TICKS) + 6)
            for x in () if a is None else a.actions:
                st["steps"] = P.claim(st["steps"], ms, who, x, st["sold"])[0]
            return [] if a is None else list(a.actions)

        def act(ms: Any, now: int) -> None:
            steps, sold = st["steps"], st["sold"]
            for x, y in bananas(ms, who):
                r.submit(who, CollectAt(x, y))
            nx = P.next(steps, ms, who, gd, sold) if steps.all and now >= st["wait"] else None
            if nx is not None and steps.all[nx[0]].kind == "buy":  # a spot a tower of the fork has made illegal
                st["steps"] = steps = P.fit(steps, ms, who, gd, sold, only=nx[0])[0]
                nx = nx[0], P.actions(steps.all[nx[0]], ms, who, gd)
            econ = nx is not None and nx[0] < len(steps.economy)
            if econ and not money:
                nx, econ = None, False
            thought = towers is not None and now >= st["think"] and (nx is None or econ)  # a due defence step first
            play = ponder(ms, now) if thought else []  # the think's answer comes before any economy step, as live
            spare = float(ms.players[who].cash) - owed(due, ms, who, gd, now) + 1e-6  # the cash nothing on its way takes
            if st["late"] and P.cost(st["late"], ms, who, gd) <= spare:
                for a in st["late"]:
                    r.submit(who, a, now + delay(a))
                st["late"], st["wait"] = (), now + max(map(delay, st["late"])) + 1
            if not play and nx is not None and now >= st["wait"] and P.cost(nx[1], ms, who, gd) <= spare:
                hold = money_step(thought or towers is None,
                                  lambda: st["short"] or bool(st["late"]) or P.clock(ms)[0] == st["hush"],
                                  lambda: ponder(ms, now),
                                  None if towers is None else lambda: licensed(
                                      ms, who, gd, tuple(nx[1]), st["steps"], st["sold"], zero=zero,
                                      hush=st["hush"], opening=op, pr=pr)) if econ else None
                play = list(nx[1]) if hold is None else hold
            for a in play:
                r.submit(who, a, now + delay(a))
            if play:
                st["wait"] = now + max(map(delay, play)) + 1

        return act, st

    ours_act, mine = player(me, steps, set(sold) if line is None else line["dropped"],
                            max((int(t) + 1 for _a, t in issued), default=0), tuple(late),
                            [(a, t0 + int(start) + delay(a)) for a in ours] + list(issued), zero, hush)  # (due: not the plan's cash)
    acts = [ours_act] + ([] if rival is None else [player(him, rival[0], set(), 0, (), [], rival[1], -1)[0]])
    at = None

    while int(r.tick) < t0 + (max(int(ticks), pr.RUSH_TICKS) if sent else int(ticks)) and not r.over \
            and (until_round is None or int(r.round) < until_round):
        now = int(r.tick)
        # with no think in the fork nothing reads the bloons of the chunk's state
        ms = r.state if towers is not None else r.light_state
        if goal is not None:
            if at is None and all(P.done(mine["steps"], j, ms, me, mine["sold"]) for j in range(goal + 1)):
                at = now - t0
            if at is not None and now - t0 >= least:
                break
        for act in acts:
            act(ms, now)
        out = bool(flows) and not any(q for _s, q, _t in flows)  # the streams were out before this chunk
        for s, q, t in flows:
            room = SEND_QUEUE_SIZE - int(r.queued_against(s))
            # each send waits for its sender's cash (income and sales as the fork pays them), as live (``_send``)
            while q and now >= t and (room > 0 or type(q[0]).__name__ != "SendBloons") and \
                    P.cost(q[:1], r.state, s, gd) <= float(r.state.players[s].cash) + 1e-6:
                room -= type(q[0]).__name__ == "SendBloons"
                r.submit(s, q.pop(0))
        if out and not whole and all(_gone(r, s) for s, _q, _t in flows) or \
                sent and now - t0 >= int(ticks) and _gone(r, him):
            break
        r.step(pr.CHUNK_TICKS)
        now = int(r.lives(him))
        if foe and r.sent_alive(1 - by):
            from bloonsim.league.game import BOT_POWERS

            for a in powers(r.state, 1 - by, gd, BOT_POWERS if 1 - by == me else None):
                r.submit(1 - by, a.actions[0])
        if answer is not None:
            answer(r, int(r.tick) - t0)
        hurt, was = hurt + (was - now if 0 < was - now < _EXTRA_LIVES // 2 else 0), now
        now = int(r.lives(me))
        lost, ml = lost + (ml - now if ml - now < _EXTRA_LIVES // 2 else 0), now
        died = died if died is not None or lost < real else int(r.tick) - t0
        if need is not None and (hurt >= need or lost >= real):
            break
    if line is not None:
        line["hush"] = mine["hush"]
    return lost, hurt, int(r.tick) - t0 if died is None else died, r, at, min(lost, r.sent_leaked(me) - theirs0)


def _gone(r: Any, s: int) -> bool:
    """Whether no bloon sent by ``s`` is on the other track, in its queue or on its way there in rollout ``r``."""
    return not (r.sent_alive(1 - s) or r.queue_len(1 - s) or r.inflight_sends(s))


def economy_of(ms: Any, side: int, gd: Any, pr: Params = DEFAULT) -> float:
    """``plan.economy`` of ``side`` on ``ms``: its cash, what every tower sells for, its bananas on the ground, its
    income and its farms (what they still drop this round, their bananas a round)."""
    from bloonsim.economy.ledger import farm_left, farm_rate
    from bloonsim.economy.sells import ECO_TOWERS
    from bloonsim.engine.collectables import collectables_of

    side = int(side)
    tw = [t for t in ms.sides[side].towers.values() if getattr(t, "kind", "tower") == "tower"]
    pl = ms.players[side]
    eco = [t for t in tw if t.type_name in ECO_TOWERS]
    farms = [(str(t.type_name), tuple(t.upgrade_seq).count(0), tuple(t.upgrade_seq).count(1)) for t in eco]
    ground = sum(float(c.value) * float(c.money_multiplier) for c in collectables_of(ms.sides[side], side))
    return P.economy(float(pl.cash) + sum(_sale(t, ms, side, gd) for t in tw), float(pl.income),
                     farm_rate(gd, farms), farm_left(gd, eco), ground, P.clock(ms)[0], gd,
                     int(round(float(ms.time) * 60.0)), float(pl.income_timer), pr)


# ---- the answers ----
def _defence(ms: Any, side: int) -> list[Any]:
    from bloonsim.economy.sells import ECO_TOWERS

    return [t for _i, t in sorted(ms.sides[int(side)].towers.items())
            if getattr(t, "kind", "tower") == "tower" and t.type_name not in ECO_TOWERS]


def _farm_sales(ms: Any, side: int, gd: Any) -> list[tuple[int, float, str]]:
    """(tower id, what its sale pays, words) of ``side``'s eco towers, the one with the least in it first."""
    from bloonsim.economy.sells import sell_values

    tw = ms.sides[int(side)].towers
    return [(int(i), float(v), f"{P.NAMES.get(tw[i].type_name, tw[i].type_name)} +${v:,.0f}")
            for i, v in sorted(sell_values(ms, gd, int(side)), key=lambda x: (x[1], x[0]))]


NEW_SPOTS = DEFAULT.NEW_SPOTS


def _spots(ms: Any, side: int, gd: Any, towers: Sequence[str], typ: str,
           keep: Sequence[tuple[str, tuple[float, float]]] = (), pr: Params = DEFAULT) -> list[tuple[float, float]]:
    """A new ``typ``'s spots: the first :data:`NEW_SPOTS` of ``placement.measured_spots`` (best measured first)
    that ``can_place`` on the board and overlap no spot of ``keep`` ((tower, spot) of the plan's open buy steps);
    none: the legal spot nearest the best measured spot that leaves them all legal (``nearest_legal`` with ``keep``
    as occupied), if there is one; a map side ``spot_strength.json`` does not hold: the legal spot nearest the
    field's centre (``league.script``'s rule)."""
    from bloonsim import constants as C
    from bloonsim.data.mask import footprints_overlap
    from bloonsim.engine.placement import footprint_of
    from bloonsim.engine.targeting import field_origin
    from bloonsim.lab.answers import _spot_env
    from bloonsim.maps_ai.placement import can_place, measured_spots, nearest_legal

    env, sd = _spot_env(ms, side, gd, towers), ms.sides[int(side)]
    fp, org = footprint_of(gd, typ), field_origin(sd)
    try:
        spots = measured_spots(gd, str(sd.map_name), str(sd.map_side), typ)
        best = spots[0] if spots else None
    except ValueError:  # no measured spots for this map side
        spots, best = [], (C.SIDE_WIDTH / 2.0, C.SIDE_HEIGHT / 2.0)
    out: list[tuple[float, float]] = []
    for q in spots:
        if can_place(env, typ, q[0], q[1]) and not any(footprints_overlap(footprint_of(gd, t), s, fp, q, org)
                                                       for t, s in keep):
            out.append(q)
            if len(out) == pr.NEW_SPOTS:
                break
    if not out and best is not None:
        q = nearest_legal(sd, gd, typ, float(best[0]), float(best[1]), avoid=keep)
        out = [q] if q is not None else []
    return out


def _camo(sd: Any) -> bool:
    """Whether a camo bloon is on side ``sd``'s track or in a wave to come out."""
    n = int(sd.bloons.n)
    return bool((sd.bloons.camo[:n] & sd.bloons.alive[:n]).any()) or any(
        w.camo for w in (*sd.spawner.send_queue, *sd.spawner.natural_waves))


def answers(ms: Any, side: int, gd: Any, towers: Sequence[str], steps: P.Plan = P.Plan(), sold: Any = (),
            only: Sequence[str] | None = None, spent: float = 0.0, pr: Params = DEFAULT) -> list[Answer]:
    """The answers of ``side`` in the order they are tried: (0) the open defence steps of its plan (``steps``) in
    list order, one, then it and the next, as far as the cash covers them (the first alone also paid by farm
    sales), cut at a step that cannot be played now (a tier of a tower not standing); (1) the
    next tier of each standing defence tower, cheapest first; (4) a new tower of each defence type of ``towers`` at
    the map's spot; (2) Red Hot Spikes; (3) Tower Boost (:func:`powers`, of the names ``only``); then the
    purchases of (0), (1) and (4) the cash does not cover, paid by farm sales, in the same order; one the
    cash and every farm sale together do not pay is listed among them as ``short`` (it is only waited for). A tier
    that gives a tower camo targeting and nothing else (Apprentice x/2, Monkey Sense) is an answer alone only while a
    camo bloon is on the track or in a wave to come out; else it is offered with the tier after it on its path (a
    standing tower's (1)). ``spent``: the cash our actions on their way take (the
    cash counted is the rest)."""
    from bloonsim.economy.sells import ECO_TOWERS
    from bloonsim.lab.answers import price_actions
    from bloonsim.loadout.loadouts import MANUAL_AIM_TOWERS
    from bloonsim.match.actions import PlaceTower, SellTower, UpgradeTower

    side = int(side)
    buys: list[tuple[int, str, Any]] = []
    sd = ms.sides[side]
    camo = _camo(sd)

    def helps(t: Any, path: int) -> bool:
        """Whether the next tier of ``path`` can help tower ``t`` against what is on the track: not a tier that
        gives it camo targeting and nothing else (the resolved tower's weapons, slots and other fields as before)
        while no camo bloon is on the track or in a wave to come out."""
        try:
            a, b = (gd.resolved(t.type_name, tuple(t.upgrade_seq) + p) for p in ((), (int(path),)))
        except Exception:  # noqa: BLE001 - no such tier: the engine has no price for it either
            return True
        rest = lambda r: {k: v for k, v in r.tower_fields.items() if k != "CanTargetCamo"}  # noqa: E731
        return camo or b.can_target_camo == a.can_target_camo or \
            (a.weapons, a.active_slots, rest(a)) != (b.weapons, b.active_slots, rest(b))

    cash = float(ms.players[side].cash) - float(spent)
    acts: list = []
    more: dict[tuple[int, int], int] = {}  # the tiers the prefix adds to a tower path
    for i in P.open_steps(steps, ms, side, sold, defence=True):
        s, p = steps.all[i], int(steps.all[i].path or 0)
        t = P.tower_at(ms, side, s.tower, s.spot)
        if s.kind == "upgrade" and (t is None or tuple(t.upgrade_seq).count(p) + more.get((int(t.id), p), 0)
                                    != int(s.tier or 0) - 1 or not (more.get((int(t.id), p)) or helps(t, p))):
            break
        if s.kind == "upgrade":
            more[(int(t.id), p)] = more.get((int(t.id), p), 0) + 1
        acts.append(P.actions(s, ms, side, gd)[0] if s.kind == "buy" else UpgradeTower(int(t.id), p))
        if len(acts) > 1 and (price_actions(ms, side, gd, tuple(acts)) or math.inf) > cash:
            break
        buys.append((0, "plan step " + P.words(steps, i) if len(acts) == 1 else buys[-1][1] + " + " + P.words(steps, i),
                     tuple(acts)))
    for t in _defence(ms, side):
        for path in (0, 1):
            tiers = [tuple(t.upgrade_seq).count(0), tuple(t.upgrade_seq).count(1)]
            a = UpgradeTower(int(t.id), path)
            acts = (a,) if helps(t, path) else (a, a)  # a camo-only tier: with the tier after it on its path
            tiers[path] += len(acts)
            if all(acts != b[2] for b in buys):
                buys.append((1, f"{P.NAMES.get(t.type_name, t.type_name)} {tiers[0]}/{tiers[1]} at "
                                f"{float(t.x):.0f},{float(t.y):.0f}", acts))
    from bloonsim.maps_ai.placement import legal

    # the plan's open buy steps whose spot is legal now (``plan.fit``'s view): a new tower leaves them legal
    keep = [(j, str(steps.all[j].tower), steps.all[j].spot) for j in P.open_steps(steps, ms, side, sold)
            + P.open_steps(steps, ms, side, sold, defence=True)
            if steps.all[j].kind == "buy" and legal(sd, gd, str(steps.all[j].tower), *steps.all[j].spot)]
    for typ in dict.fromkeys(towers):
        if typ in gd.towers and typ not in ECO_TOWERS and typ not in MANUAL_AIM_TOWERS:
            mine = next((j for j, t, _s in keep if t == typ and j >= len(steps.economy)), None)  # it claims that one
            for xy in _spots(ms, side, gd, towers, typ, [(t, s) for j, t, s in keep if j != mine], pr):
                buys.append((4, f"new {P.NAMES.get(typ, typ)} at {xy[0]:.0f},{xy[1]:.0f}",
                             (PlaceTower(typ, xy[0], xy[1]),)))
    farms = _farm_sales(ms, side, gd)
    out: list[Answer] = []
    for group, label, a in buys:
        c = price_actions(ms, side, gd, a)
        if c is None:
            continue
        sells: list[tuple[int, float, str]] = []
        while cash + sum(x[1] for x in sells) < c and len(sells) < len(farms):
            sells.append(farms[len(sells)])
        if cash + sum(x[1] for x in sells) >= c:
            out.append(Answer(label, tuple(SellTower(x[0]) for x in sells) + a, float(c),
                              tuple(x[2] for x in sells), group))
        else:
            out.append(Answer(label, a, float(c), (), group, True))
    out += powers(ms, side, gd, only)
    # stable: (0) in plan order; the purchases from cash, then the powers, then the rest
    return sorted(out, key=lambda x: (2 if x.sells or x.short else x.group in (2, 3), x.group, x.cost * (x.group != 0)))


def powers(ms: Any, side: int, gd: Any, only: Sequence[str] | None = None) -> list[Answer]:
    """The defensive powers ``side`` holds and the engine takes now, as answers (group 2 Red Hot Spikes, 3 the
    others); ``only``: of these names (ours: the bot's three, whatever the match's loadout gives). A power of the
    towers (Tower Boost: every tower's cooldown, a farm's too) is one only while a defence tower stands."""
    from bloonsim.lab.answers import power_refused_now
    from bloonsim.match.actions import ActivatePower
    from bloonsim.opponent.instant import DEFENSIVE_CATEGORIES, track_point

    side, out = int(side), []
    sd = ms.sides[side]
    for name in [str(t.power) for t in ms.players[side].powers]:
        pd = gd.powers.get(name)
        if pd is None or pd.category not in DEFENSIVE_CATEGORIES or pd.targeting_side not in ("Self", "") \
                or pd.placement_mode not in ("Tower", "InstantUse", "") or power_refused_now(ms, gd, side, name) \
                or (only is not None and name not in only) or (pd.category == "Tower" and not _defence(ms, side)):
            continue
        xy = track_point(gd, sd.map_name, sd.map_side, name) if pd.placement_mode == "Tower" else None
        if pd.placement_mode != "Tower" or xy is not None:
            a = ActivatePower(name) if xy is None else ActivatePower(name, float(xy[0]), float(xy[1]))
            out.append(Answer(P.NAMES.get(name, name.split("_", 1)[-1]), (a,), 0.0,
                              group=2 + int(name != "TrackPower_RedHotSpikes")))
    return out


def _resort(a: Answer) -> tuple:
    """The resort ``a`` belongs to, in the order they are gone through: plan steps and upgrades from cash; a new
    tower from cash; Red Hot Spikes; Tower Boost; plan steps and upgrades paid by farm sales; a new tower paid by
    farm sales (the powers' bar: :func:`defend`)."""
    return bool(a.sells), max(a.group, 1)


def defend(state: Any, me: int, gd: Any, towers: Sequence[str], steps: Sequence[P.Step], sold: Any, rows: list,
           sales: bool = True, pending: Sequence[tuple[Any, int]] = (), zero: bool = False, hush: int = -1,
           memo: dict | None = None, deadline: float | None = None,
           opening: tuple[int, int] | None = None, hold: int | None = None, pr: Params = DEFAULT) -> Answer | None:
    """Fork the position :data:`HOLD_TICKS` (``hold``: that many ticks) ahead, and on until every bloon he sent is popped or leaked (``run``'s
    ``sent``), with the plan's defence followed and no economy step played (the position without economy,
    ``run``'s ``money``). A fork's lost lives are split by origin (``run``: those lost to bloons he sent, the rest
    to the round's own bloons). A line holds when it loses no more lives to the round's own bloons than the fewest
    any line the cash buys now loses (the fork with no answer and each answer the cash pays, forked before any is
    weighed when the fork with no answer loses any) and the lives it loses to his bloons take at most what is left
    of the round's spare (``plan.past``: the lives above our lives at the round's start, ``opening``'s
    (:func:`round_lives`; None: our lives in ``state``), less ``plan.spare`` of them), counting
    :data:`DEFEND_MARGIN` times those lives; a line that loses lives and ends below ``plan.HALF_LIVES`` after the
    margin never holds; ``zero``: only when the fork loses no lives (the plan search's test opponent). Fork ends are ordered by ``plan.score`` of
    the lives left after that margin (from the think's lives) and the economy. When it does not hold, the plan's open defence steps the cash covers (:func:`answers`
    group 0: one, then it and the next, ...) are forked first, each as the base fork with them bought now; the
    first that holds is taken. Else fork every other answer the cash pays in their order (upgrades of standing
    towers, then new towers, each cheapest first; every fork with the plan step a placement plays closed by it,
    ``plan.claim``), of each resort (:func:`_resort`) until :data:`HOLD_N` of it hold; once one holds, no power and
    no purchase the cash does not pay is tried. When none of the answers the cash pays holds, each purchase the cash does not pay is forked as
    bought from cash as soon as the cash covers it (``late``, no money step of the plan played before it), in
    the answers' order, until one holds: that one is the waiting fork (the purchase a think buys once the cash
    is there); when none holds, the one that loses fewest lives (its row's ``keep``: it loses fewer than the fork
    with no answer). An answer that does not hold is bought only if its fork ends better than the waiting one.
    While a think finds the position not holding, no economy step is played (:func:`money_step`). A power (Red Hot
    Spikes, Tower Boost), then the answers paid by farm sales, are forked only when no answer the cash pays holds,
    the waiting fork does not hold and the best line without them (the fewest lives lost of the fork with no
    answer, the cash answers and the waiting forks of this think) ends below ``plan.HALF_LIVES`` counting the margin;
    above that the bot buys from cash, waits for cash or takes the leak (the cash answers hold by the round's lives
    budget, ``plan.past``). The answers paid by farm sales also only while each power's fork ends below half too.
    A power or a sale whose fork ends at or above half counting the margin is good enough (:data:`HOLD_N` of them
    per resort are forked): when no cash answer holds, the good-enough one whose fork ends with the most economy
    (``economy_of``) is taken, the earlier in the order on a tie. Cash answers that hold are forked on with the plan
    played after the answer as the bot plays it (``plan.next``) until every open plan step up to the checkpoint is
    done: the next :data:`GOAL_N` open economy steps. A fork runs at least to the next round's end
    and at most to the end of the round after it. The answer returned is the one with fewest lives past the hold bar (``plan.past``), then
    the one that reaches the checkpoint soonest; of those that do not reach it, the one with most checkpoint steps
    done, then most cash; dead is last (the least leaked, the forks run on past the death, then the longest
    survival; ``plan.score`` too); the earlier in the order on a tie. With no open plan
    step (no plan: the search's test rush) they are compared by ``plan.score`` at the next round's end. When nothing
    holds and nothing is good enough: the one whose fork ends best by ``plan.score`` of doing nothing, each answer forked (a purchase the
    cash pays; below half, a power and a sale) and the waiting fork (nothing bought now); a power among
    them only when the best of the others ends below half after the margin and the power's fork ends at or above
    half or loses fewer lives. An
    answer the engine refuses in its fork is a row and is not weighed. None:
    the position holds, or no answer helps. An answer is bought at the think that finds it. Every fork is a row of
    ``rows`` (the overlay's list). ``sales`` False: the answers paid by farm sales are not tried. ``pending``:
    (action, the tick it lands) of ours issued and not yet resolved, in every fork as issued (``run``'s
    ``issued``); an answer's action equal to one of them is not in its fork again. ``hush``: the round of our last
    farm sale (:func:`run`): the checkpoint forks follow it.

    ``deadline`` (live: a ``time.perf_counter`` value; None: every fork runs): once it has passed, no fork after
    the one with no answer is started, and the answer is chosen among the forks run; when it cut the forks of the
    cash answers that set the natural bar, nothing holds and the best by rank of the fork with no answer and the
    answers forked is returned. Then each stage's list (the cash answers of the natural bar; the plan's steps; the
    other purchases from cash; the waits; the powers; the purchases paid by sales) starts at
    ``memo``'s index of that stage, where the deadline last cut it (wrapping); ``memo`` (the caller's, kept from
    think to think) is emptied when the fork with no answer holds or its lives lost move by more than 2 from those
    of the think that filled it, and when an answer is returned, except the one returned when the deadline cut the
    cash answers of the natural bar (that stage resumes where it was cut). ``pr``: the parameters (every named number above
    is its field)."""
    from bloonsim.economy.ledger import round_ticks

    lives, start = int(state.players[int(me)].lives), (opening or lives_now(state))[int(me)]  # start: the round's
    after = lambda lost: lives - math.ceil(lost * pr.DEFEND_MARGIN) if lost < lives else 0  # noqa: E731
    nat0 = 0  # the fewest lives lost to the round's own bloons by a line the cash buys now (set below)
    # lost: the fork's lives lost, th: those lost to his sent bloons
    # a line that loses lives and ends below half after the margin never holds
    holds = lambda lost, th: lost == 0 if zero else (lost == 0 or after(lost) >= pr.HALF_LIVES) \
        and lost - th <= nat0 and P.past(th, lives, start, pr) == 0  # noqa: E731
    # the order of fork ends: ``plan.score`` of the lives left after the margin, from the round's start lives, and
    # the economy; dead, of the lives the fork's leak takes past zero, then the ticks to the death
    rank = lambda lost, r, n: P.score(economy_of(r.state, me, gd, pr) if after(lost) > 0 else 0.0,  # noqa: E731
                                      after(lost) if after(lost) > 0 else min(0, lives - lost), start, n, pr)
    new = lambda acts: tuple(x for x in acts if all(x != y for y, _t in pending))  # noqa: E731 - not on its way

    def own(acts: Sequence[Any]) -> P.Plan:
        """The plan in the fork of ``acts``: the plan step each placement plays closed by it (``plan.claim``)."""
        pl = steps
        for x in acts:
            pl = P.claim(pl, state, me, x, sold)[0]
        return pl

    import time

    memo = {} if memo is None or deadline is None else memo
    cut: set = set()  # the stages the deadline cut in this call

    def late(key: str, i: int) -> bool:
        """The deadline has passed (no fork is started from here on); the first time, stage ``key`` is noted to
        start at index ``i`` at the next think."""
        if deadline is None or (not cut and time.perf_counter() < deadline):
            return False
        if not cut:
            memo[key] = i
        cut.add(key)
        return True

    def turn(key: str, xs: list) -> list[tuple[str, int, Any]]:
        """``xs`` from ``memo``'s index of stage ``key`` on, wrapping: (stage, index, item)."""
        k = memo.get(key, 0) % len(xs) if xs else 0
        return [(key, (k + i) % len(xs), xs[(k + i) % len(xs)]) for i in range(len(xs))]

    def fork(ours: Sequence[Any] = (), ticks: int | None = None) -> tuple[int, tuple, int, float, bool, int]:
        """(the lives left if the real game leaks ``DEFEND_MARGIN`` times the fork's, the rank of that end,
        the lives the fork lost, the economy) at the fork's end, whether the engine refused one of ``ours``
        (they are our first submissions in the fork: the lowest seqs), and the lives lost to his sent bloons."""
        n0, ours = len(state.action_results), new(ours)
        lost, _his, n, r, _at, th = run(state, me, gd, ours=ours, steps=own(ours), sold=sold,
                                        ticks=hold if ticks is None else ticks, issued=pending, money=False,
                                        sent=True, pr=pr)
        left = after(lost)
        eco = economy_of(r.state, me, gd, pr) if left > 0 else 0.0
        res = sorted((x for x in r.state.action_results[n0:] if int(x.player) == int(me)), key=lambda x: int(x.seq))
        return left, rank(lost, r, n), lost, eco, any(not x.accepted for x in res[:len(ours)]), th

    def row(kind: str, label: str, f: tuple, state: str | None = None, **kv: Any) -> None:
        rows.append({"kind": kind, "what": label, "lost": f[2], "his": f[5],
                     "state": state or ("holds" if holds(f[2], f[5]) else "does not hold"), **kv})

    from bloonsim.league.game import BOT_POWERS

    spent = owed(pending, state, me, gd)
    # an answer whose actions are all on their way would fork as the base: it is not one
    todo = [a for a in answers(state, me, gd, towers, steps, sold, BOT_POWERS, spent, pr) if new(a.actions)]
    base = fork()
    if abs(base[2] - memo.get("lost", base[2])) > 2:
        memo.clear()
    nat0 = base[2] - base[5]
    forked: dict[int, tuple] = {}  # id of an answer the cash pays -> its fork, when forked for ``nat0``
    cash = [a for a in todo if a.group not in (2, 3) and not (a.sells or a.short)]
    if not zero and nat0 > 0:
        for key, i, a in turn("nat", cash):
            if late(key, i):  # the deadline: this stage goes on from here at the next think
                break
            forked[id(a)] = f = fork(a.actions)
            nat0 = nat0 if f[4] else min(nat0, f[2] - f[5])
    row("attack", "what is on our side", base, "does not hold: the deadline cut the cash answers' forks"
        if "nat" in cut else None)
    if holds(base[2], base[5]) and "nat" not in cut:
        memo.clear()
        return None
    memo.setdefault("lost", base[2])
    if "nat" in cut:  # the natural bar is not known: the best line forked so far by rank
        got = [(f[1], a) for a in cash for f in [forked.get(id(a))] if f is not None and not f[4]]
        for _w, a in got:
            row("answer", a.label, forked[id(a)], "forked before the deadline", cost=a.cost, sells=[])
        pick = max([(base[1], None), *got], key=lambda x: x[0])[1]
        if pick is not None:
            rows.append({"kind": "answer", "what": pick.label, "state": "taken"})
        return pick
    held: list[Answer] = []
    good: list[tuple[float, Answer]] = []  # (the economy at its fork's end, a power or sale ending at or above half)
    # (rank, answer, lives lost) of the best line without a power, and of the best power that does not hold
    best: tuple[Any, Answer | None, int] = (base[1], None, base[2])
    bestp: tuple[Any, Answer | None, int] | None = None
    # deep: the best line without a power or a sale (the fewest lives lost of the fork with no answer, the cash
    # answers and the waiting forks of this think) ends below half after the margin, and no wait holds
    deep: bool | None = None
    least = base[2]
    for key, i, a in turn("plan", [a for a in todo if a.group == 0 and not (a.sells or a.short)]):
        if late(key, i):  # the plan's defence list first
            break
        f = forked.get(id(a)) or fork(a.actions)
        if f[4]:
            row("answer", a.label, f, "refused by the engine in the fork", cost=a.cost)
            continue
        row("answer", a.label, f, cost=a.cost, sells=[])
        if holds(f[2], f[5]):
            rows.append({"kind": "answer", "what": a.label, "state": "taken"})
            memo.clear()
            return a
        best, least = max(best, (f[1], a, f[2]), key=lambda x: x[0]), min(least, f[2])
    rest = [a for a in todo if a.group != 0 or a.sells or a.short]  # by stage: cash, powers, the rest (``answers``)
    stage = lambda a: 2 if a.sells or a.short else int(a.group in (2, 3))  # noqa: E731
    for key, i, a in [x for s, key in enumerate(("cash", "power", "sale"))
                      for x in turn(key, [a for a in rest if stage(a) == s])]:
        power, beyond = a.group in (2, 3), bool(a.sells) or a.short  # beyond: the cash does not pay it
        if held and (power or beyond):
            break
        if sum(_resort(h) == _resort(a) for h in [*held, *(g for _e, g in good)]) == pr.HOLD_N:  # its holders
            continue
        if (power or beyond) and deep is None:  # the purchases the cash does not pay: a fork each that waits for its cash
            waits, waited = [], False
            for wkey, j, b in turn("wait", [b for b in todo if b.sells or b.short]):
                if late(wkey, j):
                    break
                buy = new(x for x in b.actions if type(x).__name__ != "SellTower")
                waits.append((run(state, me, gd, late=buy, steps=own(buy), sold=sold, issued=pending, money=False,
                                  sent=True, ticks=hold, pr=pr), b))
                if holds(waits[-1][0][0], waits[-1][0][5]):  # the first in the order that holds: the one a think buys
                    break
            if waits:
                (lost, _his, n, r, _at, th), b = waits[-1] if holds(waits[-1][0][0], waits[-1][0][5]) else \
                    min(waits, key=lambda x: x[0][0])  # none holds: the one that leaks least
                waited, least = holds(lost, th), min(least, lost)
            deep = after(least) < pr.HALF_LIVES and not waited  # a power, then a farm sale, only below half
            if waits:
                w = rank(lost, r, n)
                if w > best[0]:  # waiting ends better than the answers the cash pays now
                    best = (w, None, lost)
                row("answer", "wait for the cash, then " + b.label, (after(lost), 0.0, lost, 0.0, False, th),
                    "below half: powers and farm sales are tried" if deep else "nothing is sold", cost=b.cost,
                    keep=lost < base[2])
        if (power or a.sells) and not (deep and (sales or power)):
            if power:
                continue
            break
        if a.sells and after(least) >= pr.HALF_LIVES:  # a power's line ends at or above half: no farm is sold
            break
        if a.short:
            continue
        if late(key, i):  # the deadline: no fork more; this stage goes on from here at the next think
            break
        f = forked.get(id(a)) or fork(a.actions)
        if f[4]:  # never weighed as if it had been made
            row("answer", a.label, f, "refused by the engine in the fork", cost=a.cost, sells=list(a.sells))
            continue
        ok = holds(f[2], f[5])
        row("answer", a.label, f, cost=a.cost, sells=list(a.sells))
        if not a.sells:
            least = min(least, f[2])
        if (power or a.sells) and after(f[2]) >= pr.HALF_LIVES:  # good enough: ends at or above half
            good.append((f[3], a))
        elif ok:
            held.append(a)
        elif power:
            bestp = max(bestp or (f[1], a, f[2]), (f[1], a, f[2]), key=lambda x: x[0])
        elif f[1] > best[0]:
            best = (f[1], a, f[2])
    # a power that does not hold: only when the best line without it ends below half and the power's ends at or
    # above half, or loses fewer lives
    if bestp is not None and after(best[2]) < pr.HALF_LIVES and (after(bestp[2]) >= pr.HALF_LIVES or bestp[2] < best[2]):
        best = bestp
    pick = held[0] if held else max(good, key=lambda x: x[0])[1] if good else best[1]
    if len(held) > 1:
        rnd, far = P.clock(state)[0], next_end(state, gd, pr)
        todo = P.open_steps(steps, state, me, sold)
        goal = todo[:pr.GOAL_N][-1] if todo else None
        ends = []
        for a in held:
            if late("far", 0):  # the deadline: the holders forked so far are compared (none: the first)
                break
            if goal is None:
                f = fork(a.actions, far)
                ends.append((f[1],))
                said = f"at the next round's end: economy {f[3]:,.0f}, lives {f[0]}"
            else:
                lost, _his, n, r, at, th = run(state, me, gd, ours=new(a.actions), steps=own(a.actions), sold=sold,
                                               goal=goal, least=far, ticks=far + round_ticks(gd, max(1, rnd) + 2),
                                               issued=pending, sent=True, hush=hush, pr=pr)
                f = (after(lost), 0.0, lost, 0.0, False, th)
                k = sum(P.done(steps, i, r.state, me, sold) for i in todo if i <= goal)
                cash = float(r.state.players[int(me)].cash)
                ends.append((0, -lost, n) if f[0] <= 0 else
                            (1, -P.past(th, lives, start, pr), at is not None, -(at or 0), k, cash))
                said = "dead" if f[0] <= 0 else f"lives {f[0]}, " + (
                    f"back on the plan after {at} ticks" if at is not None else
                    f"not back on the plan in {n} ticks ({k} of {sum(i <= goal for i in todo)} steps, cash {cash:,.0f})")
            row("answer", a.label, f, said, cost=a.cost, sells=list(a.sells))
        pick = held[max(range(len(ends)), key=lambda i: (ends[i], -i))] if ends else held[0]
    if pick is not None:
        rows.append({"kind": "answer", "what": pick.label, "state": "taken"})
        memo.clear()
    return pick


# ---- sends ----
def bloon_boost(ms: Any, gd: Any, side: int) -> str | None:
    """The Bloon Boost power player ``side`` holds (the bot: the Bloon one of ``league.game.BOT_POWERS``): his
    power of the game's Bloon category that speeds sent bloons up (its data file's weapon: the engine's multiplier
    and duration); None: he holds none."""
    held = [str(p.power) for p in ms.players[int(side)].powers]
    return next((p for p in held if p in gd.powers and gd.powers[p].category == "Bloon" and p.endswith("Boost")), None)


def rushes(ms: Any, sender: int, gd: Any, budget: float, pr: Params = DEFAULT) -> list[tuple[str, int, float, list]]:
    """(words, total RBE, cost, the stream) of the sends ``budget`` pays for ``sender``, the one candidate list of
    the test rush, the anticipated rush and our kill: as many of one unlocked bloon set as it buys and as the queue
    lets out within :data:`RUSH_TICKS` (a send takes its quantity times its interval), then Bloon Boost
    when it is ready; of the :data:`RUSH_N` sets with most RBE, and of the set with most RBE of each other damage
    immunity (the bloon's ``DamageImmunity``: lead, black, white, zebra, ceramic, the MOAB class), each plain,
    camo, regrow and camo regrow where the game sells it now (never for the MOAB class: the flags do nothing
    there). At most 4 rows a set; which one hurts most is for a fork to say."""
    from bloonsim.constants import TICK_RATE_HZ
    from bloonsim.decision_core.danger import bloon_rbe
    from bloonsim.lab.answers import power_refused_now
    from bloonsim.match.actions import ActivatePower, SendBloons
    from bloonsim.match.sends import is_moab_class, quote

    sets = []
    b = bloon_boost(ms, gd, sender)
    boost = [ActivatePower(b)] if b is not None and power_refused_now(ms, gd, int(sender), b) is None else []
    for s in gd.sends:
        rows = []
        for camo, regrow in ((False, False), (True, False), (False, True), (True, True)):
            if (camo or regrow) and is_moab_class(gd, s.bloon):
                break
            q = quote(ms, gd, int(sender), s.name, camo, regrow)
            n = int(budget // float(q.cost)) if q.unlocked and q.modifiers_allowed and float(q.cost) > 0 else 0
            n = min(n, max(1, int(pr.RUSH_TICKS / TICK_RATE_HZ / max(1e-9, int(s.quantity) * float(s.interval)))))
            if n > 0:
                rows.append((f"{n}x {s.name}" + " camo" * camo + " regrow" * regrow,
                             n * int(s.quantity) * float(bloon_rbe(s.bloon)[0]), n * float(q.cost),
                             [SendBloons(s.name, camo=camo, regrow=regrow) for _ in range(n)] + boost))
        if rows:
            sets.append((gd.bloons[s.bloon].damage_immunity, rows))
    sets.sort(key=lambda v: -v[1][0][1])
    first = {imm: j for j, (imm, _rows) in reversed(list(enumerate(sets)))}  # the largest set of each immunity
    return [x for j, (imm, rows) in enumerate(sets) if j < pr.RUSH_N or first[imm] == j for x in rows]


def funds(state: Any, me: int, gd: Any) -> list[tuple[tuple, float, list]]:
    """What a player can add to his cash for a send, least first: (the towers sold, what the sales pay, words) with
    nothing sold, with the farms sold, with every tower sold: the funding levels of our kill (:func:`kill`,
    :func:`_top`)."""
    farms = _farm_sales(state, me, gd)
    rest = [(int(t.id), _sale(t, state, me, gd), P.NAMES.get(t.type_name, t.type_name)) for t in _defence(state, me)]
    out = [((), 0.0, [])]
    if farms:
        out.append((tuple(x[0] for x in farms), sum(x[1] for x in farms), [x[2] for x in farms]))
    if rest:
        out.append((out[-1][0] + tuple(x[0] for x in rest), out[-1][1] + sum(x[1] for x in rest),
                    out[-1][2] + [f"{x[2]} +${x[1]:,.0f}" for x in rest]))
    return out


def _name(c: tuple) -> str:
    """The bloon set of a row of :func:`rushes`, its flags and whether Bloon Boost goes with it."""
    return c[0].split("x ", 1)[1] + " + boost" * (type(c[3][-1]).__name__ != "SendBloons")


def _his(state: Any, me: int, offset: int) -> int:
    """His lives without the ``offset`` a harness added: the engine value less the offset when it is above half the
    offset (his real lives at or below 0 leave it just under the offset; a life pickup that cut his raised lives to
    the game's limit leaves it far below: no offset)."""
    lives = int(state.players[1 - int(me)].lives)
    return lives - int(offset) * (lives > int(offset) // 2)


def _top(state: Any, me: int, gd: Any, offset: int, times: float = 1.0,
         pr: Params = DEFAULT) -> tuple[int, float, list]:
    """(his lives, the damage a kill needs: his lives times :data:`KILL_MARGIN`, the kill's candidates: the sends
    ``times`` our cash plus every tower's sale pays (:func:`funds`, :func:`rushes`) whose RBE is at least that
    damage: the bound that needs no fork)."""
    lives = _his(state, me, offset)
    need = lives * pr.KILL_MARGIN
    budget = (float(state.players[int(me)].cash) + funds(state, me, gd)[-1][1]) * times
    return lives, need, [c for c in rushes(state, me, gd, budget, pr) if c[1] >= need] if lives > 0 else []


def _natural(gd: Any, rnd: int) -> float:
    """The RBE of round ``rnd``'s own bloons (the game's rounds table; past its end, its last round's)."""
    from bloonsim.decision_core.danger import bloon_rbe

    return sum(bloon_rbe(w.bloon)[0] * w.count for w in gd.rounds[min(max(0, int(rnd)), len(gd.rounds) - 1)].waves)


def _open(old: tuple | None, rbe: float, need: float, board: tuple, nat: float, cash: float) -> str | None:
    """Why a kill candidate is forked now, in words (None: it is not). ``old``: what its last fork found, (the RBE
    sent, the damage of the fork that failed, the damage a kill needed, his towers, the RBE of the round's own
    bloons, his cash, whether it did the damage on his board as it stood, the damage there). A fork is run only
    when its inputs moved so that "no kill" can have
    become "kill": a tower of his is gone; or the gap can have closed: a unit of RBE more on his track, ours or the
    round's own, takes at most one more life, so the damage now is at most the old damage plus the RBE added, and
    that reaches what a kill needs now; or the candidate did the damage and failed on his answer, and he has less
    cash to answer with (the same towers)."""
    if old is None:
        return "a send not forked before"
    rbe0, dmg, need0, board0, nat0, cash0, deep = old[:7]
    if not {i for i, _u in board0} <= {i for i, _u in board}:
        return "a tower of his is gone"
    if dmg + max(0.0, rbe - rbe0 + max(0.0, nat - nat0)) >= need:
        for w, hit in (("his lives are lower", need < need0), ("our money pays more of it", rbe > rbe0),
                       ("the round's own bloons are heavier", nat > nat0)):
            if hit:
                return w
    return "he has less cash to answer with" if deep and board == board0 and cash < cash0 - 1e-6 else None


def _issued(r: Any, s: int, t0: int) -> int:
    """The ticks from ``t0`` to the last send of player ``s`` the engine took in rollout ``r`` (0: none)."""
    return max((int(x.tick) - int(t0) for x in r.state.action_results if int(x.player) == int(s) and x.accepted
                and int(x.tick) >= int(t0) and type(x.action).__name__ == "SendBloons"), default=0)


def _race(state: Any, me: int, gd: Any, stream: Sequence[Any], need: float, lag: int,
          sales: Sequence[Any] = (), until: int = 0, pr: Params = DEFAULT) -> tuple[int, int, str]:
    """The one race of a kill's start (:func:`kill`, :func:`kill_holds`): (the lives we lose, the lives he loses,
    stopped once he has lost ``need``, its inputs and results in words). The fork of the real position: the kill's
    ``sales`` now, our ``stream`` from ``lag`` ticks on, the strongest rush his money pays by ``until`` ticks from
    now (our last send's issue, :func:`_counter`: his farms sold now) sent at us from now as his cash pays each
    send, nothing else bought."""
    him = 1 - int(me)
    words, counter = _counter(state, me, gd, sales, until, pr)
    lost, hurt, n = run(state, me, gd, ours=sales, his=_sold(_farm_sales(state, him, gd)) if counter else (),
                        stream=stream, by=int(me), lag=lag, counter=counter,
                        need=need, foe=True, ticks=lag + pr.RUSH_TICKS, pr=pr)[:3]
    lives = int(state.players[int(me)].lives)
    return lost, hurt, (f"{words or 'none his cash pays'}: at t{int(state.tick)}, our lives {lives}, his cash "
                 f"{float(state.players[him].cash):,.0f}, {len(sales)} sold, our {len(stream)} sends from {lag} ticks, "
                 f"our towers {len(state.sides[int(me)].towers)}; after {n} ticks "
                 f"he has lost {hurt} lives (needs {need:.0f}), we {lost}")


def _counter(state: Any, me: int, gd: Any, sales: Sequence[Any] = (), until: int = 0,
             pr: Params = DEFAULT) -> tuple[str, list]:
    """(words, the stream) of the send his money pays (:func:`_threats`: for his cash now and for it with his farms
    sold now and his income times the payouts in the next ``until`` ticks) that takes most lives from our board
    after ``sales``; ("", []) with none. A fork a candidate. Kept in :data:`_COUNTER` per (state, tick, our side,
    ``pr``, ``sales``, payouts): the entries of one think."""
    him = 1 - int(me)
    n, cs = _threats(state, me, gd, until, pr)
    key = (id(state), int(state.tick), int(me), pr, tuple(repr(a) for a in sales), n)
    if key not in _COUNTER:  # once a think, a funding level and a payout count: every candidate there reuses it
        if any(k[:4] != key[:4] for k in _COUNTER):
            _COUNTER.clear()
        farms = _sold(_farm_sales(state, him, gd))
        _COUNTER[key] = max(((c[0], c[3]) for c in cs), default=("", []),
                            key=lambda c: run(state, me, gd, ours=sales, his=farms, stream=c[1], by=him,
                                              ticks=pr.RUSH_TICKS, pr=pr)[0])
    return _COUNTER[key]


def _threats(state: Any, me: int, gd: Any, until: int, pr: Params = DEFAULT) -> tuple[int, list]:
    """(his payouts in the next ``until`` ticks, ``plan.payouts``; the rows of :func:`rushes` from his side for his
    cash now and for his cash now, his farms sold now and his income times those payouts, the union, whose RBE
    times :data:`DEFEND_MARGIN` reaches our lives): :func:`_counter`'s candidates, no fork."""
    him = 1 - int(me)
    lives = int(state.players[int(me)].lives)
    p = state.players[him]
    n = P.payouts(gd, float(p.income_timer), until)
    money = float(p.cash) + sum(v for _i, v, _w in _farm_sales(state, him, gd)) + float(p.income) * n
    rows = {c[0]: c for m in (float(p.cash), money) for c in rushes(state, him, gd, m, pr)
            if c[1] * pr.DEFEND_MARGIN >= lives}
    return n, list(rows.values())


def _sold(farms: Sequence[tuple[int, float, str]]) -> tuple:
    """The sales of ``farms`` (:func:`_farm_sales` rows)."""
    from bloonsim.match.actions import SellTower

    return tuple(SellTower(i) for i, _v, _w in farms)


#: :func:`_counter`'s results of the think under way
_COUNTER: dict[tuple, tuple[str, list]] = {}


def kill(state: Any, me: int, gd: Any, his_towers: Sequence[str], rows: list, seen: dict, offset: int = 0,
         wait: bool = True, tally: dict | None = None,
         opening: tuple[int, int] | None = None, pr: Params = DEFAULT) -> tuple[tuple, list, int] | None:
    """The guaranteed kill, if there is one: (our sales, the stream, 0), or ((), [], the ticks to wait before the
    check is run again with ``wait`` False and ``seen`` emptied). ``seen``: what each candidate's last fork found;
    a candidate (:func:`_top`) is forked only when that can have changed (:func:`_open`; ``tally`` counts the
    reasons), so most calls fork nothing. The forks (:func:`run`) are of the real position, the round's own bloons
    on both tracks. A candidate's bloon set is forked starting now, on his board as it stands, paid by each level
    of :func:`funds` from the cheapest up (our cash only, then the farms sold, then every tower sold; at each level
    as many as it pays, a level whose sends have less RBE than the damage needed is skipped), and the first level
    that kills is returned: its damage is at least his lives times the margin, it still is against the board he
    has spending all he has on defence as a player can (:func:`_answer`: once he sees our bloons on his track, one
    order at a time, his cash, his farms' sales once landed and each payout when the fork pays it), Bloon Boost
    is settled by two more forks on that board (not used, before the sends, after them: the most damage; not used
    when it adds none), and his other answer is forked: he sends at us the strongest rush his cash pays
    (:func:`_counter`) while ours runs and we buy nothing; it is a kill when he has lost the damage before we have
    lost our lives. A candidate that does no damage at any level is forked once more with the sends
    :data:`KILL_AHEAD` times our money pays, everything sold, and when that is short too, that is what ``seen``
    keeps. When no
    candidate does the damage starting now, the one with most damage found so far on his board as it stood, if
    it did any, is forked starting at the next round's start (``wait`` False: not; kept in ``seen`` and forked
    again by the same rule); when it does the damage there on both boards, that start is returned as the wait. At
    most :data:`KILL_FORKS` forks are run in one call: a candidate after the first is started only when the most
    forks it can need (each level: its fork, his answer's, Bloon Boost's two, the race's and his rushes not yet
    forked this think, :func:`_threats`; the fork past our money) fit in what is left; a kill is started only from
    a candidate whose forks all ran. The candidates forked past the
    first fork are rows of ``rows``. No kill is called against a board whose defence is more than half, by sale
    value, towers played by flight or pointer inputs (``pool.REPORTED_TOWERS``): the forks make none of those inputs.
    No kill either when, before any candidate is forked, the fork of the position without our sends
    (:data:`KILL_LAG` + :data:`RUSH_TICKS` ticks, his all-in answer from now) does not hold for him by the bot's own
    bar (``plan.past`` of the lives he loses there, his lives and his lives at the round's start, ``opening``'s:
    :func:`round_lives`, None: his lives in ``state``): the forks' model of his board fails against
    bloons it does not stop without us, or he goes down without us.
    ``offset``: the lives of his in ``state`` that are not his (a harness that keeps a recorded seat alive). ``pr``:
    the parameters (every named number above is its field)."""
    from bloonsim.economy.ledger import round_ticks
    from bloonsim.league.pool import REPORTED_TOWERS
    from bloonsim.match.actions import SellTower
    from bloonsim.match.snapshot import clone_state

    me, him = int(me), 1 - int(me)
    lives, need, top = _top(state, me, gd, offset, pr=pr)
    rnd, into = P.clock(state)
    his = tuple((i, tuple(t.upgrade_seq)) for i, t in sorted(state.sides[him].towers.items())
                if getattr(t, "kind", "tower") == "tower")
    nat, hcash = _natural(gd, rnd), float(state.players[him].cash)
    if not top:
        return None
    worth = [(_sale(t, state, him, gd), t.type_name in REPORTED_TOWERS) for t in _defence(state, him)]
    if 2 * sum(v for v, steered in worth if steered) > sum(v for v, _s in worth):
        return None
    # the damage of its last fork on his board as it stood
    found = lambda c: seen[_name(c)][-1] if _name(c) in seen else math.inf  # noqa: E731
    why = {_name(c): _open(seen.get(_name(c)), c[1], need, his, nat, hcash) for c in top}
    opened = sorted((c for c in top if why[_name(c)]), key=lambda c: -found(c))
    f0 = forks_here()

    def count(w: str) -> None:
        if tally is not None:
            tally[w] = tally.get(w, 0) + 1

    cash, levels = float(state.players[me].cash), funds(state, me, gd)
    nxt = max(0, round_ticks(gd, max(1, rnd)) - into * (rnd > 0))  # 0: the round runs past its length
    starts = (0, nxt) if wait and nxt else (0,)
    if opened or len(starts) > 1:  # his board without our sends, once a call: no kill when it does not hold
        lost = run(state, me, gd, by=me, whole=True, ticks=pr.KILL_LAG + pr.RUSH_TICKS,
                   answer=_answer(him, gd, his_towers, 0, pr, see=False)[0], pr=pr)[1]
        o = (opening or lives_now(state))[him]
        if P.past(lost, lives, o - int(offset) * (o > int(offset) // 2), pr) > 0:  # without the offset, as :func:`_his`
            return None

    sold = lambda level: tuple(SellTower(i) for i in level[0])  # noqa: E731
    fork = lambda level, c, start=0, board=state, **kw: run(  # noqa: E731
        board, me, gd, ours=sold(level), stream=c[3], by=me, start=start, lag=pr.KILL_LAG, foe=True,
        ticks=start + pr.KILL_LAG + pr.RUSH_TICKS, pr=pr, **kw)

    def note(c: tuple, rbe: float, dmg: float, deep: bool = False, stood: float | None = None) -> None:
        """What ``seen`` keeps of ``c``: the damage of the last fork that failed (``deep``: on his board after
        his answer; ``stood``: the damage on his board as it stood)."""
        seen[_name(c)] = (rbe, dmg, need, his, nat, hcash, deep, dmg if stood is None else stood)

    def lay(c: tuple, mode: int) -> tuple:
        """``c`` with its Bloon Boost not used (0), before the sends (1) or after them (2)."""
        sends = [a for a in c[3] if type(a).__name__ == "SendBloons"]
        boost = [a for a in c[3] if type(a).__name__ != "SendBloons"]
        return (*c[:3], sends if mode == 0 else boost + sends if mode == 1 else sends + boost)

    def check(level: tuple, c: tuple, start: int = 0, f: tuple | None = None) -> tuple[int, dict]:
        """A row of ``rows``: (the damage of send ``c`` paid with ``level``'s sales and started in ``start`` ticks,
        on his board as it stands (``f``: that fork) and, when it is there, with his all-in (:func:`_answer`); the
        row)."""
        row = {"kind": "kill", "what": c[0], "cost": c[2], "sells": level[2], "lives": lives, "need": need,
               "start": int(start), "why": [w for w in (why.get(_name(c)), why.get("later") if start else None) if w]}
        rows.append(row)
        f = f or fork(level, c, start)
        dmg = f[1]
        if dmg >= need:
            buy, words = _answer(him, gd, his_towers, start + pr.KILL_LAG + DELAY_TICKS, pr)
            dmg = fork(level, c, start, answer=buy)[1]
            row["his_answer"] = " + ".join(words)
        row.update(damage=dmg, state="no kill: short of the margin")
        return dmg, row

    def first(level: tuple, c: tuple, row: dict, until: int) -> bool:
        """Whether he has lost the damage before we have lost our lives when he answers send ``c`` with his own
        rush and we buy nothing (:func:`_race` with ``level``'s sales, our first send :data:`KILL_LAG` ticks out,
        his money to ``until``: our last send's issue), with the margins: the damage needed and our lives lost
        times :data:`DEFEND_MARGIN` below our lives."""
        lost, hurt, row["his_rush"] = _race(state, me, gd, c[3], need, pr.KILL_LAG, sales=sold(level), until=until,
                                            pr=pr)
        won = hurt >= need and lost * pr.DEFEND_MARGIN < int(state.players[me].lives)
        row["state"] = "GUARANTEED KILL" if won else "no kill: he is not dead before we are"
        return won

    full, ahead = levels[-1], None
    threats = len(_threats(state, me, gd, pr.KILL_LAG + pr.RUSH_TICKS, pr)[1]) if opened else 0  # his rushes: at most
    for k, c in enumerate(opened):
        xs = [(level, c if level is full else next((x for x in rushes(state, me, gd, cash + level[1], pr)
                                                    if _name(x) == _name(c) and x[1] >= need), None))
              for level in levels]
        xs = [(level, x) for level, x in xs if x is not None]
        most = 1 + sum(3 + 2 * (type(x[3][-1]).__name__ != "SendBloons") + threats * all(
            q[:5] != (id(state), int(state.tick), me, pr, tuple(map(repr, sold(level)))) for q in _COUNTER)
            for level, x in xs)
        if k and forks_here() - f0 + most > pr.KILL_FORKS:  # the rest at the next thinks
            break
        count(why[_name(c)])
        stood, deep = 0.0, None  # the most damage on his board as it stood; after his all-in, when it was reached
        for level, x in xs:  # cash only, then the farms sold, then every tower: the first level that kills
            f = fork(level, x)
            stood = max(stood, f[1])
            dmg, row = check(level, x, 0, f)
            if f[1] >= need:
                deep = max(deep or 0.0, dmg)
            if dmg < need:
                continue
            mode = 2
            if type(x[3][-1]).__name__ != "SendBloons":
                dmgs = [fork(level, lay(x, m), answer=_answer(him, gd, his_towers, pr.KILL_LAG + DELAY_TICKS, pr)[0])[1]
                        for m in (0, 1)] + [dmg]
                mode = max((0, 1, 2), key=lambda m: (dmgs[m], -m))
                row["boost"] = ("no Bloon Boost: it adds no damage", "Bloon Boost before the sends",
                                "Bloon Boost after the sends")[mode] + f" (damage without / before / after: {dmgs})"
            if first(level, lay(x, mode), row, _issued(f[3], me, int(state.tick))):
                return sold(level), lay(x, mode)[3], 0
        note(c, c[1], stood if deep is None else deep, deep is not None, stood)
        if stood <= 0:  # no damage says nothing of how far off it is: once more with more than our money pays
            ahead = ahead or {_name(x): x for x in _top(state, me, gd, offset, pr.KILL_AHEAD, pr)[2]}
            p = ahead.get(_name(c))
            if p is not None and p[1] > c[1]:
                rich = clone_state(state)
                rich.players[me].cash = float(rich.players[me].cash) + p[2] - c[2]
                dmg = fork(full, p, board=rich)[1]
                if dmg < need and p[1] - dmg > c[1]:
                    note(c, p[1], dmg)
    known = [c for c in top if _name(c) in seen]
    c = max(known, key=found, default=None)  # the most damage found so far: its later starts
    if c is None or found(c) <= 0 or len(starts) < 2:
        return None
    nat1 = _natural(gd, rnd + 1)
    why["later"] = _open(seen.get(("later", _name(c))), c[1], need, his, nat1, hcash)
    if not why["later"]:
        return None
    count(why["later"] + " (a later start)")
    later = max(((check(full, c, s), s) for s in starts[1:]), key=lambda x: (x[0][0], -x[1]))
    seen[("later", _name(c))] = (c[1], later[0][0], need, his, nat1, hcash, False, 0)
    if later[0][0] >= need:
        later[0][1]["state"] = "waits: the start with most damage"
        return (), [], later[1]
    return None


def kill_holds(state: Any, me: int, gd: Any, his_towers: Sequence[str], sales: Sequence[Any], stream: Sequence[Any],
               offset: int = 0, pr: Params = DEFAULT) -> bool:
    """Whether a kill :func:`kill` found on an earlier state (our ``sales``, the ``stream``) is still one on
    ``state``, by the last two tests of its start only: started now, it does his lives times :data:`KILL_MARGIN` on
    the board he has spending all he has on defence (:func:`_answer`), and he has lost that before we have lost our
    lives times :data:`DEFEND_MARGIN` when he answers with his own rush (:func:`_race`, his money to our last send's
    issue)."""
    me, him = int(me), 1 - int(me)
    lives = _his(state, me, offset)
    need = lives * pr.KILL_MARGIN
    if lives <= 0:
        return False
    f = run(state, me, gd, ours=sales, stream=stream, by=me, lag=pr.KILL_LAG, foe=True,
            ticks=pr.KILL_LAG + pr.RUSH_TICKS, answer=_answer(him, gd, his_towers, pr.KILL_LAG + DELAY_TICKS, pr)[0],
            pr=pr)
    if f[1] < need:
        return False
    lost, hurt, _w = _race(state, me, gd, stream, need, pr.KILL_LAG, sales=sales,
                           until=_issued(f[3], me, int(state.tick)), pr=pr)
    return hurt >= need and lost * pr.DEFEND_MARGIN < int(state.players[me].lives)


def _answer(him: int, gd: Any, towers: Sequence[str], at: int, pr: Params = DEFAULT,
            see: bool = True) -> tuple[Any, list[str]]:
    """(the ``answer`` of :func:`run`, the words it fills) by which ``him`` defends as a recorded human does
    (:data:`ANSWER_MODEL` "human", the fitted defender type of :func:`_human`): from the first chunk at or after
    ``at`` ticks into the fork in which a bloon we sent is on his track, his first order the type's median latency
    for the round band later (``see`` False: at that first chunk, bloons of ours or not) and then one order every
    :data:`ANSWER_PACE_TICKS` ticks: the first answer of his list (:func:`answers` on the fork's board, no sale, no
    tower ordered on in the same chunk) that the type's median spend share of what he has had (his cash now plus
    what he has spent) less what he has spent pays, else the sale of one of his farms (its cash counts once the
    sale has landed; a kill's forks give him this answer only where the fork without it takes more than his lives:
    below half, where a recorded human sells); his income comes as the fork pays it. The list is made again only when his towers or the camo on his side (:func:`_camo`) changed,
    or his cash now pays one it did not pay when listed. One the engine refuses is not tried again. His powers are
    not used here: he uses them when the bloons are on his track (:func:`run` with ``foe``)."""
    from bloonsim.match.actions import SellTower
    from bloonsim.opponent.types import band_of

    model = ANSWER_MODEL
    human = _human() if model == "human" else None
    frac = human.spend_draw(0.5) if human is not None else 1.0
    refused: list[tuple] = []
    said: list[str] = []
    last: list = []  # (the actions, the words, the tick) of the orders submitted after the last chunk
    have: list = []  # (his board and camo, his answers listed on it)
    due: list[int] = []  # the tick of his next order, from the chunk he first sees our bloons
    spent = [0.0]

    def buy(r: Any, t: int) -> None:
        if t < at:
            return
        ms, now, him_ = r.state, int(r.tick), int(him)
        if not due:
            if see and model != "instant" and not r.sent_alive(him_):
                return
            lat = human.latency_q(band_of(int(ms.sides[him_].round.round)), None, 0.5) if human is not None \
                else pr.ANSWER_SEE_TICKS
            due.append(now + lat * (see and model != "instant"))
            if model == "instant":
                for i, _v, w in _farm_sales(ms, him_, gd):
                    r.submit(him_, SellTower(i))
                    said.append(f"sells {w}")
        for acts, label, t0 in last:
            res = [x for x in reversed(ms.action_results[-64:]) if int(x.player) == him_ and int(x.tick) >= t0
                   and x.action in acts]
            (refused.append(acts) if any(not x.accepted for x in res) else said.append(label))
        last.clear()
        held = float(ms.players[him_].cash)
        cash, used = min(held, frac * (held + spent[0]) - spent[0]), set()  # the share of what he has had
        sd = ms.sides[him_]
        key = (tuple((i, tuple(t.upgrade_seq)) for i, t in sorted(sd.towers.items())), _camo(sd))
        if not have or have[0] != key or any((a.sells or a.short) and a.cost <= cash + 1e-6 for a in have[1]):
            have[:] = key, answers(ms, him_, gd, towers, only=(), pr=pr)  # listed again: his board or what he affords moved
        farms = [(i, w) for i, _v, w in _farm_sales(ms, him_, gd)] if model != "instant" else []
        while due[0] < now + pr.CHUNK_TICKS:  # the orders due before the next chunk, one at a time
            when = max(now, due[0])
            if model != "instant":
                due[0] += pr.ANSWER_PACE_TICKS
            a = next((a for a in have[1] if not (a.sells or a.short or a.actions in refused or a.cost > cash + 1e-6)
                      and _key(a) not in used), None)
            if a is not None:
                used.add(_key(a))
                cash -= a.cost
                spent[0] += a.cost
                acts, label = a.actions, a.label
            elif farms:
                i, w = farms.pop(0)
                acts, label = (SellTower(i),), f"sells {w}"
            elif model == "instant":
                break
            else:
                continue
            last.append((acts, label, when))
            for y in acts:
                r.submit(him_, y, when)

    return buy, said


#: his answer in the kill forks (:func:`_answer`): "human" (the room prior's most likely fitted defender type),
#: "paced" (every order as soon as the pace allows, all his cash), "instant" (every farm sold and everything bought
#: at the first chunk); set by ``tools/kill_probe.py --models``
ANSWER_MODEL = "human"


def _human() -> Any:
    """The fitted defender type (``opponent.types``) most likely in a ZOMG room (``room_prior``)."""
    from bloonsim.opponent.types import load_types, room_prior

    if not _HUMAN:
        ts = load_types()
        p = room_prior(ts, "ZOMG")
        _HUMAN.append(max(ts, key=lambda t: p[t.name]))
    return _HUMAN[0]


_HUMAN: list = []


def _key(a: Answer) -> Any:
    """The tower (or the spot) an answer orders on."""
    x = a.actions[0] if a.actions else None
    return getattr(x, "tower_id", None) if hasattr(x, "tower_id") else (getattr(x, "x", None), getattr(x, "y", None))


def _sale(t: Any, ms: Any, side: int, gd: Any) -> float:
    from bloonsim.engine.towers import sale_proceeds

    return float(sale_proceeds(t, gd, int(ms.sides[int(side)].round.round), unknowns=ms.config.unknowns))


def row_words(r: dict) -> str:
    """One row of the weighing list as a person reads it."""
    sells = f", sells {' and '.join(r['sells'])}" if r.get("sells") else ""
    if r["kind"] == "attack":
        return f"{r['what']}: {r['state']}" + (f" ({r['lost']} lives lost in the fork)" if r["lost"] > 0 else "")
    if r["kind"] == "answer":
        if r["state"] == "taken":
            return f"answer {r['state']}: {r['what']}"
        return f"answer {r['what']} ${r['cost']:,.0f}{sells}: {r['state']}" + (f" ({r['lost']} lost)" if r["lost"] > 0 else "")
    dmg = "" if r["damage"] is None else f": damage {r['damage']} against {r['lives']} lives (needs {r['need']:.0f})"
    his = f", he answers with {r['his_answer']}" if r.get("his_answer") else ""
    his += f", {r['boost']}" if r.get("boost") else ""
    his += f", his rush {r['his_rush']}" if r.get("his_rush") else ""
    start = f" started in {r['start']} ticks" if r.get("start") else ""
    why = f" [checked for: {', '.join(r['why'])}]" if r.get("why") else ""
    return f"send {r['what']} ${r['cost']:,.0f}{sells}{start}{dmg}: {r['state']}{his}{why}"


__all__ = ["Answer", "HOLD_N", "HOLD_TICKS", "KILL_AHEAD", "KILL_MARGIN", "RUSH_N", "RUSH_TICKS", "answers",
           "bananas", "defend", "economy_of", "funds", "held", "kill", "money_step", "row_words",
           "run", "rushes"]
