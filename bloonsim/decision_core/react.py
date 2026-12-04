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
from dataclasses import dataclass, replace
from typing import Any, Sequence

from bloonsim.decision_core import plan as P
from bloonsim.decision_core.plan import DEFAULT, DEFEND_MARGIN, Params

HOLD_TICKS, THINK_TICKS, HOLD_N = DEFAULT.HOLD_TICKS, DEFAULT.THINK_TICKS, DEFAULT.HOLD_N
RUSH_TICKS, RUSH_N, KILL_MARGIN, KILL_AHEAD = DEFAULT.RUSH_TICKS, DEFAULT.RUSH_N, DEFAULT.KILL_MARGIN, DEFAULT.KILL_AHEAD
KILL_FORKS, KILL_LAG, CHUNK_TICKS = DEFAULT.KILL_FORKS, DEFAULT.KILL_LAG, DEFAULT.CHUNK_TICKS
#: our action lands this many ticks after it is decided (:func:`delay`): a send (and any action not in
#: :data:`PANEL_KINDS`) ``DELAY_TICKS``; an action issued through a panel ``PANEL_DELAY_TICKS`` (live, decision tick ->
#: game event: frame -> first input 7-9, the panel's inputs about 35 more; ``tools/live_measure.py``)
DELAY_TICKS = 9
PANEL_DELAY_TICKS = 50
PANEL_KINDS = frozenset({"PlaceTower", "UpgradeTower", "SellTower", "ActivatePower", "SetTargeting"})


def delay(a: Any) -> int:
    """The ticks from the decision of our action ``a`` to its landing."""
    return PANEL_DELAY_TICKS if type(a).__name__ in PANEL_KINDS else DELAY_TICKS


def landing(acts: Sequence[Any], at: int = 0) -> list[tuple[Any, int]]:
    """(action, the tick it lands) of ``acts`` decided at tick ``at`` and issued in order as the live transaction
    runs them: an action that is not a send after the one before has landed, a send with the sends beside it
    (:func:`delay` each)."""
    out, t = [], int(at)
    for a in acts:
        d = t + delay(a)
        t = t if type(a).__name__ == "SendBloons" else d
        out.append((a, d))
    return out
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


#: the state of :func:`defend`'s row when no line loses fewer lives than the fork with nothing bought
UNREDUCED = "the loss is one no purchase reduces"


def held(rows: Sequence[dict]) -> bool:
    """Whether the think that wrote ``rows`` (:func:`defend`) found the position holding as it is, or losing only
    what no purchase reduces (:data:`UNREDUCED`)."""
    return bool(rows) and (rows[0].get("state") == "holds" or any(r.get("state") == UNREDUCED for r in rows))


def unreduced(rows: Sequence[dict]) -> int:
    """The lives the fork with nothing bought of the think that wrote ``rows`` loses when no purchase reduces them
    (:data:`UNREDUCED`); else 0."""
    return next((int(r["lost"]) for r in rows if r.get("state") == UNREDUCED), 0)


def money_step(thought: bool, short: Any, think: Any, ok: Any) -> list | None:
    """The one rule of an economy purchase (``PlanPlayer._economy``): it is made only after a think that bought
    nothing and found the position holding, and only when ``ok()``, its fork to the end of the next round, holds
    (:func:`licensed`; :func:`next_end`). ``thought``: a think ran on this call (and bought nothing); ``short()``: the
    last think's position does not hold (until a think finds it holding, no economy purchase), or it is the round of
    our last farm sale (none until the next round starts); ``think()``: run a think now, its actions. None: make the
    purchase; else the actions played instead of it (the think's answer; []: the purchase waits)."""
    acts = [] if thought or short() else think()
    if acts or short():
        return acts
    return [] if not ok() else None


def next_end(state: Any, gd: Any, pr: Params = DEFAULT, rounds: int = 1) -> int:
    """The ticks from ``state`` to the end of the round ``rounds`` after the current one (at least
    :data:`HOLD_TICKS`)."""
    from bloonsim.economy.ledger import round_ticks

    rnd, into = P.clock(state)
    return max(pr.HOLD_TICKS, round_ticks(gd, max(1, rnd)) - into * (rnd > 0) +
               sum(round_ticks(gd, max(1, rnd) + k) for k in range(1, int(rounds) + 1)))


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


def end_of(f: tuple, me: int) -> tuple[int, int, bool]:
    """What :func:`within` reads of fork ``f`` (a :func:`run` result): (the lives we lost, of them those lost to his
    sent bloons, whether a regrow bloon of the round's own waves is alive on our track at its end)."""
    b = f[3].state.sides[int(me)].bloons
    n = int(b.n)
    return int(f[0]), int(f[5]), bool((b.regrow[:n] & b.alive[:n] & ~b.sent[:n]).any())


def within(e: tuple[int, int, bool], lives: int, start: int, pr: Params = DEFAULT) -> bool:
    """The one life budget of a fork's end ``e`` (:func:`end_of`) from our ``lives`` (``licensed``, ``defend``,
    ``reserve``): it loses no lives, or it leaves at least max(``LIFE_FLOOR``, ``LIFE_SHARE`` x ``lives``) lives
    after :data:`DEFEND_MARGIN` times its loss, no regrow bloon of the round's own waves is alive on our track at its
    end and its lives lost to his sent bloons are within the round's spare (``plan.past`` from our lives at the
    round's start, ``start``: :func:`round_lives`)."""
    lost, th, regrow = e
    return lost == 0 or (lives - math.ceil(lost * pr.DEFEND_MARGIN) if lost < lives else 0) >= \
        max(pr.LIFE_FLOOR, pr.LIFE_SHARE * lives) and not P.past(th, lives, start, pr) and not regrow


def licensed(state: Any, me: int, gd: Any, acts: Sequence[Any], steps: P.Plan, sold: Any,
             opening: tuple[int, int] | None = None, pr: Params = DEFAULT, floor: int = 0) -> bool:
    """Whether the fork of ``state`` with the economy purchase ``acts`` made now, to the end of the next round
    (:func:`next_end`), with the plan's defence followed, on while a bloon he sent is on our side, is within the life
    budget (:func:`within`; ``opening``: our lives at the round's start, :func:`round_lives`, None: our lives in
    ``state``) or loses at most ``floor`` lives (the loss no purchase reduces, :func:`unreduced`)."""
    f = run(state, me, gd, ours=acts, steps=steps, sold=sold, ticks=next_end(state, gd, pr), sent=True, pr=pr)
    return f[0] <= floor or \
        within(end_of(f, me), int(state.players[int(me)].lives), (opening or lives_now(state))[int(me)], pr)


def owed(issued: Sequence[tuple[Any, int]], ms: Any, me: int, gd: Any, now: int | None = None) -> float:
    """The cash the (action, the tick it lands) of ``issued`` still take on ``ms`` (``now``: those landing after it)."""
    return sum(c for a, t in issued if now is None or int(t) > now for c in (P.cost([a], ms, me, gd),) if c < math.inf)


def bananas(ms: Any, me: int) -> list[tuple[float, float]]:
    from bloonsim.engine.collectables import collectables_of

    return [(float(c.x), float(c.y)) for c in collectables_of(ms.sides[int(me)], int(me))]


def run(state: Any, me: int, gd: Any, *, ours: Sequence[Any] = (), his: Sequence[Any] = (), stream: Sequence[Any] = (),
        by: int | None = None, counter: Sequence[Any] = (), counter_lag: int = 0, start: int = 0,
        need: float | None = None,
        lag: int = 0, foe: bool = False,
        steps: P.Plan = P.Plan(), sold: Any = (), ticks: int | None = None,
        towers: Sequence[str] | None = None, late: Sequence[Any] = (),
        sales: bool = True, whole: bool = False, issued: Sequence[tuple[Any, int]] = (),
        answer: Any = None, zero: bool = False, rival: tuple[P.Plan, bool] | None = None, sent: bool = False,
        until_round: int | None = None, line: dict | None = None,
        opening: tuple[int, int] | None = None, pr: Params = DEFAULT) -> tuple[int, int, int, Any, None, int]:
    """One fork of ``state``: (lives we lost, lives he lost, ticks it ran: to the death when a side dies, the fork's
    rollout at its end, None; of the lives we lost, those lost to bloons he sent: the engine's counter,
    ``Rollout.sent_leaked``, the rest were lost to the round's own bloons).
    ``ours`` / ``his``: actions landing after the enact delay (ours ``start`` ticks later, one after another:
    :func:`landing`, as every action list a player of the fork issues); ``late``: ours, issued at
    the first chunk our cash covers them; ``stream``: player ``by``'s sends and Bloon Boost, from ``start`` plus
    ``lag`` ticks on, each send issued when the queue takes it; ``counter``: the other player's, from
    ``counter_lag`` ticks from now; every
    send of either stream when its sender's cash pays it too. ``foe``:
    the stream's target uses every defensive power he holds (:func:`powers`; ours: the bot's) as soon as the engine
    takes it from the end of the first chunk in which he has lost a life in the fork on. With a stream the fork ends
    when the streams are out and their bloons gone (``whole``: not then; it runs its ``ticks``, the plan followed
    and, with ``towers``, the defence thinking to its last chunk); with ``need`` (the race of a kill) also once he has lost ``need``
    lives or we have lost ours (no margin: a kill's start puts :data:`DEFEND_MARGIN` on the lives returned).
    ``steps`` / ``sold``: our plan and the steps it goes on without, followed as live (``plan.next``, a buy step's
    spot by ``plan.fit``): a due step at once, before any think; no economy purchase is made in a fork. In a fork
    with no ``towers`` no think runs (a think is forks of its own). ``towers``: our loadout; given, we
    defend in the fork as live (on every think the answer of :func:`defend` to what is on our side; a placement of
    it closes the plan step it plays, ``plan.claim``) and keep our real lives;
    ``sales`` False: no answer that sells is taken. ``issued``: (action, the tick it lands) of ours already issued
    and on their way, submitted after ``ours`` at that tick (now, if it has passed); no plan step is played before
    the last of them has landed, as live. ``answer(rollout, ticks run)``: called after every chunk (the
    stream's target buying his defence in a kill's fork, :func:`_answer`). ``zero``: the thinks' :func:`defend`
    holds only when its fork loses no lives. ``rival``: (his plan, his ``zero``): the other player plays it as we
    play ours, with ``towers`` his loadout and his own thinks, every chunk after ours. ``sent``: past ``ticks`` the fork runs on
    while a bloon he sent is on our track, in our queue or on its way to us, to :data:`RUSH_TICKS` at most, and on
    past our death: the lives we lost count the whole leak (the ticks it ran: to our death). ``until_round``: the
    fork ends at the first chunk that starts in that round. ``line``: ``{"dropped": set}``, the state the live player
    carries between calls, in place of ``sold`` and ``opening``: our plan's dropped steps are that set itself
    (``plan.next`` adds to it), and the lives at the round's start are :func:`round_lives` of it at the fork's
    start (the plan search's games, ``search.Game.fwd``). ``opening``: both players' lives at the start of the
    round (:func:`round_lives`; None: their lives in ``state``), every think of the fork's (``defend``) for its
    whole length, past a round's end too. ``pr``: the parameters, ours and the rival's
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
    for a, t in landing(ours, t0 + int(start)):
        r.submit(me, a, t)
    op = (opening or lives_now(state)) if line is None else round_lives(line, state)
    for a, t in issued:
        r.submit(me, a, max(t0, int(t)))
    for a in his:
        r.submit(him, a, t0 + DELAY_TICKS)
    # (sender, sends left, from)
    flows = [] if by is None else [(by, list(stream), t0 + int(start) + int(lag) + DELAY_TICKS)]
    if counter:
        flows.append((1 - by, list(counter), t0 + int(counter_lag) + DELAY_TICKS))
    hurt, was = 0, lives0[1]  # his losses summed by chunk: a life pickup that cuts his lives to the game's limit is none
    lost, ml, died = 0, lives0[0], None  # ours the same way; died: the ticks to our death

    def player(who: int, steps: P.Plan, sold: Any, wait: int, late: tuple, due: list, zero: bool) -> Any:
        """The chunk's play of player ``who`` as live: his plan and, with ``towers``, his thinks."""
        st = dict(steps=steps, sold=sold, wait=wait, late=late, think=0)

        def ponder(ms: Any, now: int) -> list:
            """A think of the defended fork: its answer's actions (the plan's spots fitted first, as live)."""
            st["steps"] = P.fit(st["steps"], ms, who, gd, st["sold"])[0]
            rows: list = []
            a = defend(ms, who, gd, towers, st["steps"], st["sold"], rows, sales, zero=zero, opening=op, pr=pr)
            st["think"] = now + pr.THINK_TICKS if a is None else \
                max((t for _x, t in landing(a.actions, now)), default=now + DELAY_TICKS) + 6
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
            thought = towers is not None and now >= st["think"] and nx is None  # a due step first
            play = ponder(ms, now) if thought else []
            spare = float(ms.players[who].cash) - owed(due, ms, who, gd, now) + 1e-6  # the cash nothing on its way takes
            if st["late"] and P.cost(st["late"], ms, who, gd) <= spare:
                for a, t in landing(st["late"], now):
                    r.submit(who, a, t)
                st["late"], st["wait"] = (), max(t for _a, t in landing(st["late"], now)) + 1
            if not play and nx is not None and now >= st["wait"] and P.cost(nx[1], ms, who, gd) <= spare:
                play = list(nx[1])
            for a, t in landing(play, now):
                r.submit(who, a, t)
            if play:
                st["wait"] = max(t for _a, t in landing(play, now)) + 1

        return act

    acts = [player(me, steps, set(sold) if line is None else line["dropped"],
                   max((int(t) + 1 for _a, t in issued), default=0), tuple(late),
                   landing(ours, t0 + int(start)) + list(issued), zero)]  # (due: not the plan's cash)
    acts += [] if rival is None else [player(him, rival[0], set(), 0, (), [], rival[1])]

    cap = t0 + (max(int(ticks), pr.RUSH_TICKS) if sent else int(ticks))
    while int(r.tick) < cap and not r.over \
            and (until_round is None or int(r.round) < until_round):
        now = int(r.tick)
        # with no think in the fork nothing reads the bloons of the chunk's state
        ms = r.state if towers is not None else r.light_state
        for act in acts:
            act(ms, now)
        out = bool(flows) and not any(q for _s, q, _t in flows)  # the streams were out before this chunk
        for s, q, t in flows:
            # our sends by the live rule (``PlanPlayer._send``: his queue as his side holds it), his by the game's
            room = SEND_QUEUE_SIZE - int(r.queue_len(1 - s) if s == me else r.queued_against(s))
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
        if answer is not None:
            answer(r, int(r.tick) - t0)
        hurt, was = hurt + (was - now if 0 < was - now < _EXTRA_LIVES // 2 else 0), now
        now = int(r.lives(me))
        lost, ml = lost + (ml - now if ml - now < _EXTRA_LIVES // 2 else 0), now
        if foe and (hurt if 1 - by == him else lost) > 0:
            from bloonsim.league.game import BOT_POWERS

            for a in powers(r.state, 1 - by, gd, BOT_POWERS if 1 - by == me else None):
                r.submit(1 - by, a.actions[0])
        elif foe and 1 - by == him and int(r.tick) - t0 >= pr.KILL_LAG + 60 and r.sent_alive(him):
            import numpy as np
            from bloonsim.decision_core.danger import bloon_rbe
            from bloonsim.match.sends import is_moab_class

            bh = r.state.sides[him].bloons
            nh = int(bh.n)
            mask = bh.alive[:nh] & bh.sent[:nh]
            sent_ids, counts = np.unique(bh.type_idx[:nh][mask], return_counts=True)
            sent_rbe = sum(bloon_rbe(gd.bloon_order[int(idx)])[0] * int(cnt) for idx, cnt in zip(sent_ids, counts))
            if sent_rbe >= 180 or any(is_moab_class(gd, gd.bloon_order[int(idx)]) for idx in sent_ids):
                for a in powers(r.state, him, gd, None):
                    r.submit(him, a.actions[0])
        died = died if died is not None or lost < real else int(r.tick) - t0
        if need is not None and (hurt >= need or lost >= real):
            break
    th = min(lost, r.sent_leaked(me) - theirs0)
    if sent and not r.over and int(r.tick) >= cap and r.sent_alive(me):
        from bloonsim.engine.bloons import remaining_rbe

        sd = r.state.sides[me]
        b = sd.bloons
        n = int(b.n)
        rem = int(math.ceil(sum(remaining_rbe(gd, sd, i) for i in range(n) if b.alive[i] and b.sent[i])))
        lost += rem
        th += rem
    return lost, hurt, int(r.tick) - t0 if died is None else died, r, None, th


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


def _tiers(t: Any) -> tuple[int, int]:
    return tuple(t.upgrade_seq).count(0), tuple(t.upgrade_seq).count(1)


def _core(typ: str, a: int, b: int, pr: Params = DEFAULT) -> bool:
    """Whether a ``typ`` at tiers ``a``/``b`` is at or on the way to a core tier (``pr.CORE_TIERS``)."""
    return any(t == typ and a <= ca and b <= cb for t, ca, cb in pr.CORE_TIERS)


def retained(ms: Any, side: int, gd: Any, pr: Params = DEFAULT) -> float:
    """What ``side``'s defence towers keep beyond their sale value in a fork end's order (``defend``; the
    economy, ``economy_of``, counts the sale value): each tower with both tiers at most 1 beyond the
    ``CLUTTER_FREE`` of its type that cost most keeps ``RETAIN_SPARE`` of its cumulative cost, any tower that
    has reached a core tier (``pr.CORE_TIERS``) keeps ``max(RETAIN_CORE, 0.92)``, any other tower on the way
    to a core tier (:func:`_core`) ``RETAIN_CORE``, any other its sale value; the sum of that less the sale value."""
    out, low = 0.0, {}
    core_exact = {(t, ca, cb) for t, ca, cb in pr.CORE_TIERS}
    for t in sorted(_defence(ms, side), key=lambda t: -float(t.total_spent)):
        (a, b), spent = _tiers(t), float(t.total_spent)
        low[t.type_name] = low.get(t.type_name, 0) + (a <= 1 and b <= 1)
        rate = pr.RETAIN_SPARE if a <= 1 and b <= 1 and low[t.type_name] > pr.CLUTTER_FREE else \
            max(pr.RETAIN_CORE, 0.92) if (t.type_name, a, b) in core_exact else \
            pr.RETAIN_CORE if _core(t.type_name, a, b, pr) else None
        out += 0.0 if rate is None else rate * spent - _sale(t, ms, side, gd)
    return out


def _strong(ms: Any, gd: Any, t: Any, a: int, b: int, pr: Params = DEFAULT) -> tuple:
    """(``SetTargeting(Strong)``,) for tower ``t`` at tiers ``a``/``b`` when they are at or past one of
    ``pr.STRONG_TIERS`` on both paths, it is not on Strong and the game lets it target Strong; else ()."""
    from bloonsim.match.actions import SetTargeting
    from bloonsim.match.match import allowed_target_modes

    return (SetTargeting(int(t.id), "Strong"),) if str(getattr(t, "targeting", "")) != "Strong" and any(
        x == t.type_name and a >= ca and b >= cb for x, ca, cb in pr.STRONG_TIERS) \
        and "Strong" in allowed_target_modes(ms, gd, t) else ()


def _coming(sd: Any, gd: Any, test: Any) -> bool:
    """Whether a bloon of a type for which ``test(type name)`` holds is on side ``sd``'s track or in a wave to
    come out."""
    import numpy as np

    b, n = sd.bloons, int(sd.bloons.n)
    names = {gd.bloon_order[int(i)] for i in np.unique(b.type_idx[:n][b.alive[:n]])} | \
        {w.bloon for w in (*sd.spawner.send_queue, *sd.spawner.natural_waves) if not w.finished}
    return any(test(x) for x in names)


def _step_costs(ms: Any, side: int, gd: Any, acts: Sequence[Any]) -> list[float] | None:
    """Incremental cash cost of each action in ``acts`` in order (None if ``price_actions`` refuses)."""
    from bloonsim.lab.answers import price_actions

    out, prev = [], 0.0
    for k in range(len(acts)):
        tot = price_actions(ms, side, gd, acts[:k + 1])
        if tot is None:
            return None
        out.append(max(0.0, float(tot) - prev))
        prev = float(tot)
    return out


def _paid(label: str, acts: Sequence[Any], c: float, cash: float, farms: Sequence[tuple[int, float, str]],
          group: int = 1, *, ms: Any = None, side: int | None = None, gd: Any = None) -> Answer:
    """Purchase ``acts`` (price ``c``) as an answer paid from ``cash`` and minimal ``farms``
    (:func:`_farm_sales` rows). When ``ms``, ``side``, ``gd`` are given, interleaves minimal farm sales
    immediately before each purchase that needs more cash (picking the smallest farm that covers the shortfall
    in one sale, else the largest remaining farm); otherwise sells upfront; ``short`` when all farms do not pay."""
    from bloonsim.match.actions import SellTower

    if cash + 1e-6 >= c:
        return Answer(label, tuple(acts), float(c), (), group)
    if cash + sum(x[1] for x in farms) + 1e-6 < c:
        return Answer(label, tuple(acts), float(c), (), group, True)
    costs = _step_costs(ms, int(side), gd, acts) if ms is not None and side is not None and gd is not None and acts else None
    if costs is None:
        sells: list[tuple[int, float, str]] = []
        while cash + sum(x[1] for x in sells) + 1e-6 < c and len(sells) < len(farms):
            sells.append(farms[len(sells)])
        return Answer(label, tuple(SellTower(x[0]) for x in sells) + tuple(acts), float(c),
                      tuple(x[2] for x in sells), group)
    bal, rem = float(cash), list(farms)
    sells_i: list[tuple[int, float, str]] = []
    ordered: list[Any] = []
    for a, sc in zip(acts, costs):
        while bal + 1e-6 < sc and rem:
            need = sc - bal
            idx = next((i for i, x in enumerate(rem) if x[1] + 1e-6 >= need), len(rem) - 1)
            f = rem.pop(idx)
            sells_i.append(f)
            ordered.append(SellTower(f[0]))
            bal += f[1]
        if bal + 1e-6 < sc:
            return Answer(label, tuple(acts), float(c), (), group, True)
        bal -= sc
        ordered.append(a)
    return Answer(label, tuple(ordered), float(c), tuple(x[2] for x in sells_i), group)


def _with_boost(acts: Sequence[Any], boost: Sequence[Any]) -> tuple:
    """Insert ``boost`` (e.g. Tower Boost) after the first standing tower's upgrades (and its targeting),
    or after the first placement if there are no upgrades, so boost covers upgraded towers rather than sales."""
    if not boost:
        return tuple(acts)
    first_tid = next((int(x.tower_id) for x in acts if type(x).__name__ == "UpgradeTower"), None)
    idx = None
    if first_tid is not None:
        for i, x in enumerate(acts):
            nm = type(x).__name__
            if nm in ("UpgradeTower", "SetTargeting") and int(x.tower_id) == first_tid:
                idx = i + 1
    else:
        for i, x in enumerate(acts):
            if type(x).__name__ == "PlaceTower":
                idx = i + 1
                break
    if idx is None:
        return tuple(boost) + tuple(acts)
    return tuple(acts[:idx]) + tuple(boost) + tuple(acts[idx:])


def _merge(ms: Any, side: int, gd: Any, parts: Sequence[Answer]) -> tuple | None:
    """The purchases of answers ``parts`` (their sales left out) as one, in this order: each standing tower's
    upgrades (path 0 first, else path 1 first: the first order the engine prices) with its targeting right after;
    powers and abilities; new towers; any remaining targeting orders. None: an upgrade order the engine does not
    take, or a new tower overlapping one before it."""
    from bloonsim.data.mask import footprints_overlap
    from bloonsim.engine.placement import footprint_of
    from bloonsim.engine.targeting import field_origin
    from bloonsim.lab.answers import price_actions
    from bloonsim.match.actions import UpgradeTower

    ups: dict[int, list[int]] = {}
    other: list = []
    for p in parts:
        for i, path in {(int(x.tower_id), int(x.path)) for x in p.actions if type(x).__name__ == "UpgradeTower"}:
            u = ups.setdefault(i, [0, 0])
            u[path] = max(u[path], sum(type(x).__name__ == "UpgradeTower" and (int(x.tower_id), int(x.path)) ==
                                       (i, path) for x in p.actions))
        other += [x for x in p.actions if type(x).__name__ not in ("UpgradeTower", "SellTower") and x not in other]
    kind = lambda x: type(x).__name__  # noqa: E731
    targets = [x for x in other if kind(x) == "SetTargeting"]
    placed_targets: set[int] = set()
    acts: list = []
    for i, (u0, u1) in ups.items():
        for seq in ([0] * u0 + [1] * u1, [1] * u1 + [0] * u0):
            if price_actions(ms, side, gd, tuple(acts) + tuple(UpgradeTower(i, p) for p in seq)) is not None:
                acts += [UpgradeTower(i, p) for p in seq]
                for t in targets:
                    if int(t.tower_id) == i:
                        acts.append(t)
                        placed_targets.add(i)
                break
        else:
            return None
    acts += [x for x in other if kind(x) in ("ActivatePower", "UseAbility")]
    new = [x for x in other if kind(x) == "PlaceTower"]
    org = field_origin(ms.sides[int(side)])
    if any(footprints_overlap(footprint_of(gd, x.tower), (x.x, x.y), footprint_of(gd, y.tower), (y.x, y.y), org)
           for j, x in enumerate(new) for y in new[:j]):
        return None
    return tuple(acts + new + [t for t in targets if int(t.tower_id) not in placed_targets])


def _bundles(ms: Any, side: int, gd: Any, singles: Sequence[Answer], pays: Any,
             pr: Params = DEFAULT) -> list[tuple[str, tuple, float]]:
    """The emergency bundles: (words, actions, price). The parts in order: each standing defence tower's chains to
    the core tiers it is on the way to (``pr.CORE_TIERS``, nearest first, on Strong when they reach one of
    ``pr.STRONG_TIERS``: :func:`_strong`; the towers in the order of the first of ``singles`` that upgrades them,
    the others after), then ``singles`` (in the order given); merged (:func:`_merge`) one after another, a part
    that does not merge with those before it, adds nothing to them, or whose bundle ``pays(price)`` refuses, left
    out. Of the bundles so made (the first k parts kept), ``pr.BUNDLE_N`` evenly spaced, the last the largest."""
    from bloonsim.lab.answers import price_actions
    from bloonsim.match.actions import UpgradeTower

    first: dict[int, int] = {}
    for k, s in enumerate(singles):
        for x in s.actions:
            if type(x).__name__ == "UpgradeTower":
                first.setdefault(int(x.tower_id), k)
    wave1: list[Answer] = []
    wave2: list[Answer] = []
    for t in sorted(_defence(ms, side), key=lambda t: first.get(int(t.id), len(singles))):
        (a0, b0), name = _tiers(t), P.NAMES.get(t.type_name, t.type_name)
        tiers = sorted((ca + cb, ca, cb) for x, ca, cb in pr.CORE_TIERS
                       if x == t.type_name and a0 <= ca and b0 <= cb and (ca, cb) != (a0, b0))
        low = [x for x in tiers if max(x[1], x[2]) <= 3]
        primary = low if low else tiers[:1]
        for group_out, seq in ((wave1, primary), (wave2, [x for x in tiers if x not in primary])):
            for _n, ca, cb in seq:
                group_out.append(Answer(f"{name} {ca}/{cb}", tuple(UpgradeTower(int(t.id), p) for p in
                                                                   [0] * (ca - a0) + [1] * (cb - b0))
                                        + _strong(ms, gd, t, ca, cb, pr), 0.0, (), 1))
    parts = wave1 + wave2
    out, chosen = [], []
    for s in [*parts, *singles]:
        acts = _merge(ms, side, gd, [*chosen, s])
        c = None if acts is None or (out and acts == out[-1][1]) else price_actions(ms, side, gd, acts)
        if c is None or not pays(c):
            continue
        chosen.append(s)
        out.append((" + ".join(x.label for x in chosen), acts, float(c)))
    n = len(out)
    return [out[i] for i in sorted({(j + 1) * n // pr.BUNDLE_N - 1 for j in range(pr.BUNDLE_N)})] \
        if n > pr.BUNDLE_N else out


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
    as occupied), if there is one; a map side ``spot_strength.json`` does not hold, or a type it has no spots of
    (his towers in a kill's fork): the same from the type's spots of ``map_spots.spots``, else from that side's
    defence spots of every type (none: the legal spot nearest the field's centre)."""
    from bloonsim import constants as C
    from bloonsim.data.mask import footprints_overlap
    from bloonsim.decision_core.map_spots import spots as map_spots
    from bloonsim.engine.placement import footprint_of
    from bloonsim.engine.targeting import field_origin
    from bloonsim.lab.answers import _spot_env
    from bloonsim.maps_ai.placement import can_place, measured_spots, nearest_legal

    env, sd = _spot_env(ms, side, gd, towers), ms.sides[int(side)]
    fp, org = footprint_of(gd, typ), field_origin(sd)
    try:
        spots = measured_spots(gd, str(sd.map_name), str(sd.map_side), typ)
    except ValueError:  # no measured spots for this map side
        spots = []
    # a type with no measured spots: its own of ``map_spots``, else the map side's defence spots of every type
    # (the track coverage spots), best first
    d = map_spots(gd, sd).defence if not spots else {}
    spots = spots or list(d.get(typ, ())) or [q for v in d.values() for q in v]
    best = spots[0] if spots else (C.SIDE_WIDTH / 2.0, C.SIDE_HEIGHT / 2.0)
    # Placement synergy: when placing MonkeyApprentice near a standing Bloonchipper (or vice versa),
    # include the best legal spot within Dragon's Breath / Chipper stall range (<= 110 px) of the
    # highest-spent partner tower so Dragon's Breath scorches bloons while Chipper stalls them.
    partner_type = "Bloonchipper" if typ == "MonkeyApprentice" else "MonkeyApprentice" if typ == "Bloonchipper" else None
    partners = sorted((t for t in _defence(ms, side) if t.type_name == partner_type),
                      key=lambda t: -float(t.total_spent)) if partner_type else []
    legal_cands: list[tuple[float, float]] = []
    cap_cands = max(pr.NEW_SPOTS * 3, 9) if partners else pr.NEW_SPOTS
    for q in spots:
        if can_place(env, typ, q[0], q[1]) and not any(footprints_overlap(footprint_of(gd, t), s, fp, q, org)
                                                       for t, s in keep):
            legal_cands.append(q)
            if len(legal_cands) >= cap_cands:
                break
    if partners and len(legal_cands) > 1:
        px, py = float(partners[0].x), float(partners[0].y)
        synergy = [q for q in legal_cands[1:] if math.hypot(q[0] - px, q[1] - py) <= 110.0]
        # Keep the #1 measured spot first, then the best synergy-paired spots near the partner tower
        out = ([legal_cands[0]] + synergy + [q for q in legal_cands[1:] if q not in synergy])[:pr.NEW_SPOTS]
    else:
        out = legal_cands[:pr.NEW_SPOTS]
    if not out and best is not None:
        q = nearest_legal(sd, gd, typ, float(best[0]), float(best[1]), avoid=keep)
        out = [q] if q is not None else []
    return out


def _camo(sd: Any) -> bool:
    """Whether a camo bloon is on side ``sd``'s track or in a wave to come out."""
    n = int(sd.bloons.n)
    return bool((sd.bloons.camo[:n] & sd.bloons.alive[:n]).any()) or any(
        w.camo for w in (*sd.spawner.send_queue, *sd.spawner.natural_waves))


def _regrow(sd: Any) -> bool:
    """Whether a regrow bloon is on side ``sd``'s track or in a wave to come out."""
    n = int(sd.bloons.n)
    return bool((sd.bloons.regrow[:n] & sd.bloons.alive[:n]).any()) or any(
        w.regrow for w in (*sd.spawner.send_queue, *sd.spawner.natural_waves))


def answers(ms: Any, side: int, gd: Any, towers: Sequence[str], steps: P.Plan = P.Plan(), sold: Any = (),
            only: Sequence[str] | None = None, spent: float = 0.0, pr: Params = DEFAULT,
            camo_threat: bool = False, core_n: int = 2) -> list[Answer]:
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
    cash counted is the rest). With (1): each standing tower's chain to the nearest core tier it is on the way to
    (``pr.CORE_TIERS``), as one answer; an upgrade answer that brings a tower to one of ``pr.STRONG_TIERS`` sets
    it on Strong targeting (:func:`_strong`), and such a standing tower not on Strong is an answer of its own
    (free) while a MOAB-class bloon is on the track or in a wave to come out; the first tower of each type whose
    ability is ready is an answer (free) while a bloon of at least a Rainbow's RBE is on the track or in a wave to
    come out (whether it helps is its fork's to say)."""
    from bloonsim.decision_core.danger import bloon_rbe
    from bloonsim.economy.sells import ECO_TOWERS
    from bloonsim.lab.answers import price_actions
    from bloonsim.loadout.loadouts import MANUAL_AIM_TOWERS
    from bloonsim.match.actions import PlaceTower, UpgradeTower, UseAbility

    side = int(side)
    buys: list[tuple[int, str, Any]] = []
    sd = ms.sides[side]
    camo = _camo(sd) or camo_threat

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
    for i in P.open_steps(steps, ms, side, sold):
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
    from bloonsim.engine.abilities import ability_status
    from bloonsim.match.sends import is_moab_class

    moab = _coming(sd, gd, lambda x: is_moab_class(gd, x))
    rainbow = bloon_rbe("Rainbow")[0]
    heavy = _coming(sd, gd, lambda x: bloon_rbe(x)[0] >= rainbow)
    able: set[str] = set()  # the types whose ability is listed (the live button fires the type's next ready one)
    up = lambda t, seq: tuple(UpgradeTower(int(t.id), p) for p in seq)  # noqa: E731
    regrow_now = _regrow(sd)
    for t in _defence(ms, side):
        (a0, b0), name, at = _tiers(t), P.NAMES.get(t.type_name, t.type_name), f"at {float(t.x):.0f},{float(t.y):.0f}"
        # each path's next tier (a camo-only tier: with the tier after it on its path), then the chain to the
        # nearest core tier the tower is on the way to, in the first order the engine prices
        seqs = [[p] if helps(t, p) else [p, p] for p in (0, 1)]
        core = sorted((ca + cb, ca, cb) for x, ca, cb in pr.CORE_TIERS
                      if x == t.type_name and a0 <= ca and b0 <= cb and (ca, cb) != (a0, b0))
        max_core_tier = 4 if (heavy or moab) else 3
        picks = core[:1] + [x for x in core[1:core_n] if max(x[1], x[2]) <= max_core_tier]
        for _n, ca, cb in picks:
            seqs += [s for s in ([0] * (ca - a0) + [1] * (cb - b0), [1] * (cb - b0) + [0] * (ca - a0))
                     if price_actions(ms, side, gd, up(t, s)) is not None][:1]
        for seq in seqs:
            acts = up(t, seq)
            if all(acts != tuple(x for x in b[2] if type(x).__name__ == "UpgradeTower") for b in buys):
                tiers = (a0 + seq.count(0), b0 + seq.count(1))
                # Never buy Whirlwind / Tempest Tornado (Apprentice 3+/x) against regrow bloons:
                # blowback creates regrow farms and permanently locks out 2/3 Dragon's Breath.
                if regrow_now and t.type_name == "MonkeyApprentice" and tiers[0] >= 3 and a0 < 3:
                    continue
                extra_ab: tuple = ()
                if (heavy or moab) and not bool(ms.players[side].stats.get("abilities_blocked")):
                    try:
                        sp_now = gd.resolved(t.type_name, tuple(t.upgrade_seq))
                        sp_new = gd.resolved(t.type_name, tuple(t.upgrade_seq) + tuple(seq))
                        old_ab = {i for i, w in enumerate(sp_now.weapons) if w is not None and bool(w.params.get("ManuallyFired"))}
                        if any(w is not None and bool(w.params.get("ManuallyFired")) and i not in old_ab
                               and not bool(w.params.get("StartsOnCooldown", False))
                               for i, w in enumerate(sp_new.weapons)):
                            extra_ab = (UseAbility(int(t.id)),)
                    except Exception:
                        pass
                label = f"{name} {tiers[0]}/{tiers[1]} {at}" + (" + ability" if extra_ab else "")
                buys.append((1, label, acts + _strong(ms, gd, t, *tiers, pr) + extra_ab))
        if moab and _strong(ms, gd, t, *_tiers(t), pr):
            buys.append((1, f"{name} {at} on Strong", _strong(ms, gd, t, *_tiers(t), pr)))
        if heavy and t.type_name not in able and any(left <= 0.0 for _s, left in ability_status(ms, gd, t)):
            able.add(t.type_name)
            buys.append((1, f"{name} ability {at}", (UseAbility(int(t.id)),)))
    from bloonsim.maps_ai.placement import legal

    # the plan's open buy steps whose spot is legal now (``plan.fit``'s view): a new tower leaves them legal
    keep = [(j, str(steps.all[j].tower), steps.all[j].spot) for j in P.open_steps(steps, ms, side, sold)
            if steps.all[j].kind == "buy" and legal(sd, gd, str(steps.all[j].tower), *steps.all[j].spot)]
    # Cap new 0-0 defense towers when:
    # (a) >= CLUTTER_FREE low-tier (<= 1/1) towers of that type already stand, OR
    # (b) >= CLUTTER_FREE towers of that type stand with at least one below tier 3 AND we are in
    #     mid/late game (round >= 15) where 2/3 Dragon's Breath / 3/2 Chipper should be prioritized over 3rd/4th spam.
    low_by_type: dict[str, int] = {}
    total_by_type: dict[str, int] = {}
    sub3_by_type: dict[str, int] = {}
    for t in _defence(ms, side):
        a0, b0 = _tiers(t)
        total_by_type[t.type_name] = total_by_type.get(t.type_name, 0) + 1
        if a0 <= 1 and b0 <= 1:
            low_by_type[t.type_name] = low_by_type.get(t.type_name, 0) + 1
        if max(a0, b0) < 3:
            sub3_by_type[t.type_name] = sub3_by_type.get(t.type_name, 0) + 1
    up_types = {t.type_name for t in _defence(ms, side)
                if any(b[0] == 1 and any(getattr(x, "tower_id", None) == int(t.id) for x in b[2]) for b in buys)}
    cur_rnd = int(ms.sides[int(side)].round.round)
    low_cap = 1 if cur_rnd <= 9 else pr.CLUTTER_FREE
    for typ in dict.fromkeys(towers):
        if typ in gd.towers and typ not in ECO_TOWERS and typ not in MANUAL_AIM_TOWERS:
            mine = next((j for j, t, _s in keep if t == typ), None)  # it claims that one
            if mine is None and typ in up_types and (
                low_by_type.get(typ, 0) >= low_cap
                or (cur_rnd >= 15 and total_by_type.get(typ, 0) >= pr.CLUTTER_FREE and sub3_by_type.get(typ, 0) >= 1)
            ):
                continue
            for xy in _spots(ms, side, gd, towers, typ, [(t, s) for j, t, s in keep if j != mine], pr):
                buys.append((4, f"new {P.NAMES.get(typ, typ)} at {xy[0]:.0f},{xy[1]:.0f}",
                             (PlaceTower(typ, xy[0], xy[1]),)))
    farms = _farm_sales(ms, side, gd)
    out: list[Answer] = []
    for group, label, a in buys:
        c = price_actions(ms, side, gd, a)
        if c is not None:
            out.append(_paid(label, a, c, cash, farms, group, ms=ms, side=side, gd=gd))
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


def _has_power(acts: Sequence[Any]) -> bool:
    """Whether ``acts`` activates a defensive power or tower ability."""
    return any(type(x).__name__ in ("ActivatePower", "UseAbility") for x in acts)


def defend(state: Any, me: int, gd: Any, towers: Sequence[str], steps: Sequence[P.Step], sold: Any, rows: list,
           sales: bool = True, pending: Sequence[tuple[Any, int]] = (), zero: bool = False,
           memo: dict | None = None, deadline: float | None = None,
           opening: tuple[int, int] | None = None, hold: int | None = None, pr: Params = DEFAULT) -> Answer | None:
    """Fork the position :data:`HOLD_TICKS` (``hold``: that many ticks) ahead, and on until every bloon he sent is popped or leaked (``run``'s
    ``sent``), with the plan's defence followed and no economy purchase made. A fork's lost lives are split by
    origin (``run``: those lost to bloons he sent, the rest to the round's own bloons). A line holds when it is
    within the life budget (:func:`within`: the lives it loses to his bloons, counted :data:`DEFEND_MARGIN` times,
    take at most what is left of the round's spare from ``opening``'s lives, :func:`round_lives`, None: our lives
    in ``state``) and loses no more lives to the round's own bloons than the fewest any line the cash buys now
    loses (the fork with no answer and each answer the cash pays, forked before any is weighed when the fork with
    no answer loses any); ``zero``: only when the fork loses no lives (the plan search's test
    opponent). Fork ends are ordered by ``plan.score`` of
    the lives left after that margin (from the think's lives) and the economy with what the board retains
    (:func:`retained`). An answer's actions land one after another (``run``'s ``ours``, :func:`landing`). When it does not hold, the plan's open defence steps the cash covers (:func:`answers`
    group 0: one, then it and the next, ...) are forked first, each as the base fork with them bought now; the
    first that holds is taken. Else fork every other answer the cash pays in their order (upgrades of standing
    towers, then new towers, each cheapest first; every fork with the plan step a placement plays closed by it,
    ``plan.claim``), of each resort (:func:`_resort`) until :data:`HOLD_N` of it hold; once one holds, no power and
    no purchase the cash does not pay is tried. When none of the answers the cash pays holds, each purchase the cash does not pay is forked as
    bought from cash as soon as the cash covers it (``late``), in
    the answers' order, until one holds: that one is the waiting fork (the purchase a think buys once the cash
    is there); when none holds, the one that loses fewest lives (its row's ``keep``: it loses fewer than the fork
    with no answer). When that waiting fork is past the life budget on lives alone (:func:`within` without its
    regrow clause: the life floor and the round's spare) and the fork with no answer
    loses lives to his sent bloons, each of the purchases forked so that farm sales pay (:func:`_paid`: the fewest)
    is forked bought now, its sales first, and the first that holds is taken; a wait within the budget keeps the
    farms.
    An answer that does not hold is bought only if its fork ends better than the waiting one.
    While a think finds the position not holding, no economy purchase is made (:func:`money_step`). A power (Red Hot
    Spikes, Tower Boost) is forked only when no answer the cash pays holds,
    the waiting fork does not hold and the best line without them (the fewest lives lost of the fork with no
    answer, the cash answers and the waiting forks of this think) ends below ``plan.HALF_LIVES`` counting the margin
    (``deep``); above that the bot buys from cash, waits for cash or takes the leak (the cash answers hold by the
    round's lives budget, ``plan.past``). The emergency bundles are forked when no answer or power holds, no power is
    good enough, no waiting fork holds and the fork with no answer loses lives to his sent bloons; not ``deep``, only
    when the waiting fork (none: the fork with no answer) is past the life budget on lives alone, and only a bundle
    that holds is taken.
    A power whose fork ends at or above half counting the margin is good enough (:data:`HOLD_N` of them
    per resort are forked): when no cash answer holds, the good-enough one whose fork ends with the most economy
    is taken, the earlier in the order on a tie. The emergency bundles: the
    purchases forked this think (the cash answers', the waiting forks'), fewest lives lost first, then the best
    end, merged k at a time (:func:`_bundles`, k up to ``BUNDLE_N``), each paid by our cash and the fewest farm
    sales that cover it (:func:`_paid`), forked bought now, without and then with Tower Boost before it (at most 2 x
    ``BUNDLE_N`` forks): the first that holds or (``deep``) ends at or above half is returned, one answer whose
    actions the player issues in one order; none, ``deep``: the bundle losing fewest lives (its farm sales in it) is
    the best line when it
    loses fewer than the best line without it; every bundle forked before the deadline: a row "no bundle holds" with
    ``dead``, whether the best line found loses all
    our lives (the player's desperation race, ``kill``'s ``race``). Of several cash answers that hold, the one whose
    fork to the next round's end ends best by ``plan.score`` is returned, the earlier in the order on a tie. When
    nothing holds and nothing is good enough: the one whose fork ends best by ``plan.score`` of doing nothing, each answer forked (a purchase the
    cash pays; below half, a power) and the waiting fork (nothing bought now); a power among
    them only when the best of the others ends below half after the margin and the power's fork ends at or above
    half or loses fewer lives. Of the lines that neither hold nor are good enough, only one whose fork loses fewer
    lives than the fork with no answer is weighed; when none of the forks run (answers, waits, powers, bundles)
    loses fewer, nothing is bought and a row :data:`UNREDUCED` says so (:func:`held`; not when the deadline cut a
    stage). An
    answer the engine refuses in its fork is a row and is not weighed. None:
    the position holds, or no answer helps. An answer is bought at the think that finds it. Every fork is a row of
    ``rows`` (the overlay's list). ``sales`` False: no bundle is tried. ``pending``:
    (action, the tick it lands) of ours issued and not yet resolved, in every fork as issued (``run``'s
    ``issued``); an answer's action equal to one of them is not in its fork again.

    ``deadline`` (live: a ``time.perf_counter`` value; None: every fork runs): once it has passed, no fork after
    the one with no answer is started, and the answer is chosen among the forks run; when it cut the forks of the
    cash answers that set the natural bar, nothing holds and the best by rank of the fork with no answer and the
    answers forked is returned. Then each stage's list (the cash answers of the natural bar; the plan's steps; the
    other purchases from cash; the waits; the powers) starts at
    ``memo``'s index of that stage, where the deadline last cut it (wrapping); ``memo`` (the caller's, kept from
    think to think) is emptied when the fork with no answer holds or its lives lost move by more than 2 from those
    of the think that filled it, and when an answer is returned, except the one returned when the deadline cut the
    cash answers of the natural bar (that stage resumes where it was cut). ``pr``: the parameters (every named
    number above is its field)."""
    lives, start = int(state.players[int(me)].lives), (opening or lives_now(state))[int(me)]  # start: the round's
    after = lambda lost: lives - math.ceil(lost * pr.DEFEND_MARGIN) if lost < lives else 0  # noqa: E731
    # f: a ``run`` result (f[0] the lives lost, f[5] those lost to his sent bloons)
    holds = lambda f: f[0] == 0 if zero else within(end_of(f, me), lives, start, pr) \
        and f[0] - f[5] <= nat0  # noqa: E731
    # a fork past the life budget on lives alone (the floor, the round's spare; no regrow clause): the farm-sale gate
    over = lambda f: not within((int(f[0]), int(f[5]), False), lives, start, pr)  # noqa: E731
    # the order of fork ends: ``plan.score`` of the lives left after the margin, from the round's start lives, and
    # the economy with what the board retains (:func:`retained`); dead, of the lives the fork's leak takes past
    # zero, then the ticks to the death
    worth = lambda r: economy_of(r.state, me, gd, pr) + retained(r.state, me, gd, pr)  # noqa: E731
    rank = lambda lost, r, n: P.score(worth(r) if after(lost) > 0 else 0.0,  # noqa: E731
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

    def fork(ours: Sequence[Any] = (), ticks: int | None = None) -> tuple[int, tuple, int, float, bool, int, tuple]:
        """(the lives left if the real game leaks ``DEFEND_MARGIN`` times the fork's, the rank of that end,
        the lives the fork lost, the economy) at the fork's end, whether the engine refused one of ``ours`` (a
        result of ours with one of their seqs: our first submissions in the fork, the lowest), the lives lost to
        his sent bloons, and the ``run`` result (``holds`` of it is read once ``nat0`` is set)."""
        n0, ours = len(state.action_results), new(ours)
        # In live mode (deadline is not None), model measured action-specific actuation latency from act.jsonl:
        # ActivatePower/UseAbility verify in ~24t (~400ms p50) vs UpgradeTower/PlaceTower in ~54t (~900ms p50).
        if deadline is not None and ours:
            act_delay = 24 if all(type(x).__name__ in ("ActivatePower", "UseAbility") for x in ours) else 54
        else:
            act_delay = 0
        f = run(state, me, gd, ours=ours, start=act_delay, steps=own(ours), sold=sold,
                ticks=hold if ticks is None else ticks, issued=pending, sent=True, pr=pr)
        lost, _his, n, r, _at, th = f
        left = after(lost)
        eco = worth(r) if left > 0 else 0.0
        seq0 = int(state.action_seq)  # the fork's first submissions: ours
        return left, rank(lost, r, n), lost, eco, any(not x.accepted for x in r.state.action_results[n0:]
                                                      if seq0 <= int(x.seq) < seq0 + len(ours)), th, f

    def row(kind: str, label: str, f: tuple, state: str | None = None, **kv: Any) -> None:
        rows.append({"kind": kind, "what": label, "lost": f[2], "his": f[5],
                     "state": state or ("holds" if holds(f[6]) else "does not hold"), **kv})

    from bloonsim.league.game import BOT_POWERS

    sd = state.sides[int(me)]
    bn = int(sd.bloons.n)
    sent_on_track = bool(bn and (sd.bloons.sent[:bn] & sd.bloons.alive[:bn]).any())
    spent = owed(pending, state, me, gd)
    base = fork()
    if abs(base[2] - memo.get("lost", base[2])) > 2:
        memo.clear()
    lethal_now = base[2] >= lives
    # an answer whose actions are all on their way would fork as the base: it is not one; timed powers and
    # abilities are offered whenever sent bloons are on our track OR natural bloons are lethal (base[2] >= lives)
    todo = [a for a in answers(state, me, gd, towers, steps, sold, BOT_POWERS, spent, pr)
            if new(a.actions) and (sent_on_track or lethal_now or not _has_power(a.actions))]
    nat0 = base[2] - base[5]  # the fewest lives lost to the round's own bloons by a line the cash buys now
    forked: dict[int, tuple] = {}  # id of an answer the cash pays -> its fork, when forked for ``nat0``
    cash = [a for a in todo if a.group not in (2, 3) and not (a.sells or a.short)]
    cash_perm = [a for a in cash if not _has_power(a.actions)]
    if not zero and nat0 > 0:
        for key, i, a in turn("nat", cash_perm):
            if late(key, i):  # the deadline: this stage goes on from here at the next think
                break
            forked[id(a)] = f = fork(a.actions)
            nat0 = nat0 if f[4] else min(nat0, f[2] - f[5])
            if nat0 == 0:
                break
    row("attack", "what is on our side", base, "does not hold: the deadline cut the cash answers' forks"
        if "nat" in cut else None)
    if holds(base[6]) and "nat" not in cut:
        memo.clear()
        return None
    memo.setdefault("lost", base[2])
    if "nat" in cut:  # the natural bar is not known: the best line forked so far by rank
        # an answer only when its fork loses fewer lives than the fork with nothing bought
        got = [(f[1], a) for a in cash_perm for f in [forked.get(id(a))] if f is not None and not f[4] and f[2] < base[2]]
        for _w, a in got:
            row("answer", a.label, forked[id(a)], "forked before the deadline", cost=a.cost, sells=[])
        pick = max([(base[1], None), *got], key=lambda x: x[0])[1]
        if pick is not None:
            rows.append({"kind": "answer", "what": pick.label, "state": "taken"})
        return pick
    held: list[Answer] = []
    good: list[tuple[float, Answer]] = []  # (the economy at its fork's end, a power or sale ending at or above half)
    # (rank, answer, lives lost, ticks to death) of the best non-power line, and non-holding power candidates
    best: tuple[Any, Answer | None, int, int] = (base[1], None, base[2], base[6][2])
    power_cands: list[tuple[Any, Answer, int, int, float]] = []
    least = base[2]
    # (lives lost, rank, answer) of each permanent purchase forked this think (a waiting fork's: bought once the
    # cash is there), the emergency bundles' parts
    singles: list[tuple[int, Any, Answer]] = []

    def weigh(a: Answer, f: tuple) -> bool:
        """Row and record of answer ``a``'s fork ``f``; False: the engine refused it (never weighed)."""
        if f[4]:
            row("answer", a.label, f, "refused by the engine in the fork", cost=a.cost, sells=list(a.sells))
            return False
        row("answer", a.label, f, cost=a.cost, sells=list(a.sells))
        if not _has_power(a.actions):
            singles.append((f[2], f[1], a))
        return True

    for key, i, a in turn("plan", [a for a in todo if a.group == 0 and not (a.sells or a.short)]):
        if late(key, i):  # the plan's defence list first
            break
        f = forked.get(id(a)) or fork(a.actions)
        if not weigh(a, f):
            continue
        if holds(f[6]):
            rows.append({"kind": "answer", "what": a.label, "state": "taken"})
            memo.clear()
            return a
        best = max(best, (f[1], a, f[2], f[6][2]), key=lambda x: x[0]) if f[2] < base[2] else best
        least = min(least, f[2])
    rest = [a for a in todo if a.group != 0 or a.sells or a.short]  # by stage: cash, powers, the rest (``answers``)
    for key, i, a in turn("cash", [a for a in rest if not (a.sells or a.short or a.group in (2, 3))]):
        if sum(_resort(h) == _resort(a) for h in held) == pr.HOLD_N:  # its holders
            continue
        if late(key, i):  # the deadline: no fork more; this stage goes on from here at the next think
            break
        f = forked.get(id(a)) or fork(a.actions)
        if not weigh(a, f):
            continue
        is_pow = _has_power(a.actions)
        if not is_pow:
            least = min(least, f[2])
        if holds(f[6]):
            held.append(a)
        elif is_pow:
            if f[2] < base[2]:
                power_cands.append((f[1], a, f[2], f[6][2], f[3]))
        elif f[1] > best[0] and f[2] < base[2]:
            best = (f[1], a, f[2], f[6][2])
    # deep: the best line without a power or a bundle (the fewest lives lost of the fork with no answer, the cash
    # answers and the waiting forks of this think) ends below half after the margin, and no wait holds
    deep = False
    if not held:  # the purchases the cash does not pay: a fork each that waits for its cash
        waits, waited = [], False
        base_end = base[6][3].state
        spent0 = sum(float(t.total_spent) for t in state.sides[int(me)].towers.values())
        spent1 = sum(float(t.total_spent) for t in base_end.sides[int(me)].towers.values())
        cash_cap = float(base_end.players[int(me)].cash) + max(0.0, spent1 - spent0) + 500.0
        seen_new: set[str] = set()
        wait_list: list[Answer] = []
        for b in todo:
            if not (b.sells or b.short):
                continue
            if b.short and b.cost > cash_cap:
                continue
            if b.group == 4:
                typ = next((str(x.tower) for x in b.actions if type(x).__name__ == "PlaceTower"), None)
                if typ is not None and typ in seen_new:
                    continue
                if typ is not None:
                    seen_new.add(typ)
            wait_list.append(b)
        # When facing overwhelming lethal damage (>= 2x lives) and we have farm-sale purchases available,
        # skip slow "wait for the cash" forks and jump straight to immediate farm-sale purchases + powers/bundles
        # so the live think deadline never cuts off 2/4 Summon Phoenix, 4/2 Chipper, or Tower Boost!
        skip_wait = lethal_now and base[2] >= lives * 2 and any(b.sells for b in wait_list)
        if not skip_wait:
            for wkey, j, b in turn("wait", wait_list):
                if late(wkey, j):
                    break
                buy = new(x for x in b.actions if type(x).__name__ != "SellTower")
                waits.append((run(state, me, gd, late=buy, steps=own(buy), sold=sold, issued=pending,
                                  sent=True, ticks=hold, pr=pr), b))
                singles.append((waits[-1][0][0], rank(*(waits[-1][0][k] for k in (0, 3, 2))), b))
                if holds(waits[-1][0]):  # the first in the order that holds: the one a think buys
                    break
        sell_list = ([b for b in wait_list if b.sells] if skip_wait else
                     [c for _w, c in waits if c.sells] if (waits and (base[5] > 0 or lethal_now) and over(waits[-1][0] if holds(waits[-1][0]) else min(waits, key=lambda x: x[0][0])[0])) else [])
        if waits:
            w0, b = waits[-1] if holds(waits[-1][0]) else \
                min(waits, key=lambda x: x[0][0])  # none holds: the one that leaks least
            lost, _his, n, r, _at, th = w0
            waited, least = holds(w0), min(least, lost)
        if sell_list:
            # Prefer high-impact upgrades (2/4 Summon Phoenix + ability, 4/2 Chipper, 2/3 DB, 3/2 Chipper) first
            sell_list = sorted(sell_list, key=lambda c: (0 if ("+ ability" in c.label or "2/4" in c.label or "4/2" in c.label) else 1 if ("2/3" in c.label or "3/2" in c.label) else 2, c.cost))
            for key, j, c in turn("sell", sell_list):
                if late(key, j):
                    break
                f = fork(c.actions)
                row("answer", c.label, f, "refused by the engine in the fork" if f[4] else None, cost=c.cost,
                    sells=list(c.sells), wait=lost if waits else base[2])
                if not f[4] and holds(f[6]):
                    rows.append({"kind": "answer", "what": c.label, "state": "taken"})
                    memo.clear()
                    return c
                if not f[4] and f[2] < best[2]:
                    best = (f[1], c, f[2], f[6][2])
                    least = min(least, f[2])
        deep = after(least) < pr.HALF_LIVES and not waited  # a power, then a bundle, only below half
        if waits:
            w = rank(lost, r, n)
            if w > best[0]:  # waiting ends better than the answers the cash pays now
                best = (w, None, lost, n)
            row("answer", "wait for the cash, then " + b.label, (after(lost), 0.0, lost, 0.0, False, th, w0),
                "below half: powers and bundles are tried" if deep else "nothing is sold", cost=b.cost,
                keep=lost < base[2])
        if deep:
            for _rk, pa, plost, _pd, peco in power_cands:
                if after(plost) >= pr.HALF_LIVES:
                    good.append((peco, pa))
    for key, i, a in turn("power", [a for a in rest if a.group in (2, 3) and deep]):
        if sum(_resort(h) == _resort(a) for h in [*held, *(g for _e, g in good)]) == pr.HOLD_N:
            continue
        if late(key, i):
            break
        f = fork(a.actions)
        if not weigh(a, f):
            continue
        least = min(least, f[2])
        if after(f[2]) >= pr.HALF_LIVES:  # good enough: ends at or above half
            good.append((f[3], a))
        elif holds(f[6]):
            held.append(a)
        elif f[2] < base[2]:
            power_cands.append((f[1], a, f[2], f[6][2], f[3]))
    bundled = sales and not held and not good and not waited and (base[5] > 0 or lethal_now) and \
        (deep or over(w0 if waits else base[6]))
    bestb: tuple[Any, Answer | None, int, int] | None = None  # best permanent bundle (no power/ability)
    if bundled:  # the emergency bundles (:func:`_bundles`) bought now in one order
        money, farms = float(state.players[int(me)].cash) - spent, _farm_sales(state, me, gd)
        boost = [b.actions for b in powers(state, me, gd, BOT_POWERS) if b.group == 3][:1] if (sent_on_track or lethal_now) else []
        abil = [a.actions for a in cash if _has_power(a.actions)][:1] if (sent_on_track or lethal_now) else []
        extras = [(), *abil, *boost]
        limit = len(extras) * pr.BUNDLE_N
        order = [s for _l, _w, s in sorted(singles, key=lambda x: (x[0], -x[1]))]
        n = 0
        for label, acts, c in _bundles(state, me, gd, order, lambda c: not _paid("", (), c, money, farms).short, pr):
            paid = _paid("bundle: " + label, acts, c, money, farms, ms=state, side=me, gd=gd)
            for extra in extras:  # permanent bundle first, then ability, then Tower Boost
                if n == limit or late("bundle", 0):
                    break
                suffix = "" if not extra else (" + Tower Boost" if type(extra[0]).__name__ == "ActivatePower"
                                               else " + ability")
                a, n = Answer(paid.label + suffix, _with_boost(paid.actions, extra), c,
                              paid.sells, 1), n + 1
                f = fork(a.actions)
                if not weigh(a, f):
                    continue
                if holds(f[6]) or deep and after(f[2]) >= pr.HALF_LIVES:
                    rows.append({"kind": "answer", "what": a.label, "state": "taken"})
                    memo.clear()
                    return a
                if deep and f[2] < base[2]:  # below half: permanent bundle vs gated power bundle
                    if extra:
                        power_cands.append((f[1], a, f[2], f[6][2], f[3]))
                    else:
                        bestb = min(bestb or (f[1], a, f[2], f[6][2]), (f[1], a, f[2], f[6][2]),
                                    key=lambda x: (x[2], -x[0]))
    if bestb is not None and bestb[2] < best[2]:  # no bundle holds: the permanent one losing fewest lives
        best = bestb
    # Free rechargeable tower abilities (UseAbility without ActivatePower, e.g. Summon Phoenix) should ALWAYS
    # be reused when dying and reducing leaks, rather than being gated like 3-charge Tower Boost.
    # For finite ActivatePower (Tower Boost), extend the imminent-death window from 720 -> 900 ticks (15 s)
    # so live actuation (~2-3 s) lands before bloons leak.
    _free_ab = lambda acts: (any(type(x).__name__ == "UseAbility" for x in acts)
                             and not any(type(x).__name__ == "ActivatePower" for x in acts))
    ok_p = [p[:4] for p in power_cands if p[2] < best[2] and after(best[2]) < pr.HALF_LIVES and (
        after(p[2]) >= pr.HALF_LIVES
        or (after(best[2]) <= 0 and after(p[2]) > 0)
        or (_free_ab(p[1].actions) and after(best[2]) <= 0)
        or (best[3] <= 900 and p[3] > best[3])
    )]
    if ok_p:
        # Prefer free rechargeable UseAbility over burning a finite ActivatePower when leaks are comparable
        best = min(ok_p, key=lambda x: (x[2], 0 if _free_ab(x[1].actions) else 1, -x[0]))
    if bundled and not cut:  # no bundle the cash and the farms pay holds (all forked): the race reads ``dead``
        rows.append({"kind": "answer", "what": "no bundle holds", "state": "no bundle holds", "cost": 0.0,
                     "lost": best[2], "dead": P.dead(best[0])})
    # the best line is bought only when its fork loses fewer lives than the fork with nothing bought
    pick = held[0] if held else max(good, key=lambda x: x[0])[1] if good else best[1]
    if not held and not good and not cut and not power_cands and min(least, base[2] if bestb is None else bestb[2]) >= base[2]:
        rows.append({"kind": "answer", "what": "nothing bought", "state": UNREDUCED, "cost": 0.0, "lost": base[2]})
    if len(held) > 1:
        far, ends = next_end(state, gd, pr), []
        for a in held:
            if late("far", 0):  # the deadline: the holders forked so far are compared (none: the first)
                break
            f = fork(a.actions, far)
            ends.append(f[1])
            row("answer", a.label, f, f"at the next round's end: economy {f[3]:,.0f}, lives {f[0]}", cost=a.cost,
                sells=list(a.sells))
        pick = held[max(range(len(ends)), key=lambda i: (ends[i], -i))] if ends else held[0]
    if pick is not None:
        rows.append({"kind": "answer", "what": pick.label, "state": "taken"})
        memo.clear()
    return pick


# ---- sends ----
def bloon_boost(ms: Any, gd: Any, side: int) -> str | None:
    """The Bloon Boost (or other offensive Bloon power such as QuickShot) player ``side`` holds; prefers a
    standard ``*Boost`` power when present, falling back to any other ``category == 'Bloon'`` power in
    ``gd.powers``; None: he holds none."""
    held = [str(p.power) for p in ms.players[int(side)].powers]
    bloon_ps = [p for p in held if p in gd.powers and gd.powers[p].category == "Bloon"]
    return next((p for p in bloon_ps if p.endswith("Boost")), bloon_ps[0] if bloon_ps else None)


def rushes(ms: Any, sender: int, gd: Any, budget: float, pr: Params = DEFAULT,
           rnd: int | None = None, sets_n: int | None = None) -> list[tuple[str, int, float, list]]:
    """(words, total RBE, cost, the stream) of the sends ``budget`` pays for ``sender``, the one candidate list of
    the test rush, the anticipated rush and our kill: as many of one unlocked bloon set as it buys and as the queue
    lets out within :data:`RUSH_TICKS` (a send takes its quantity times its interval), then Bloon Boost
    when it is ready; of the :data:`RUSH_N` sets with most RBE, and of the set with most RBE of each other damage
    immunity (the bloon's ``DamageImmunity``: lead, black, white, zebra, ceramic, the MOAB class), each plain,
    camo, regrow and camo regrow where the game sells it now (never for the MOAB class: the flags do nothing
    there). At most 4 rows a set; which one hurts most is for a fork to say. ``rnd``: the sends the game sells at
    the sender's round counter ``rnd`` (``quote``'s ``round``; None: now). ``sets_n``: the sets kept by most RBE in
    place of :data:`RUSH_N` (the kill's candidates: every unlocked set)."""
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
            q = quote(ms, gd, int(sender), s.name, camo, regrow, round=rnd)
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
    keep = pr.RUSH_N if sets_n is None else sets_n
    return [x for j, (imm, rows) in enumerate(sets) if j < keep or first[imm] == j for x in rows]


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
    ``times`` our cash plus every tower's sale pays (:func:`funds`, :func:`_candidates`) whose RBE is at least that
    damage: the bound that needs no fork)."""
    lives = _his(state, me, offset)
    need = lives * pr.KILL_MARGIN
    budget = (float(state.players[int(me)].cash) + funds(state, me, gd)[-1][1]) * times
    return lives, need, [c for c in _candidates(state, me, gd, budget, pr) if c[1] >= need] if lives > 0 else []


def _candidates(state: Any, me: int, gd: Any, budget: float, pr: Params = DEFAULT) -> list[tuple]:
    """The kill's sends ``budget`` pays, most RBE first: the rows of :func:`rushes` of every unlocked set, no camo
    row against a board whose every defence tower sees camo (``engine.weapons.tower_camo``)."""
    from bloonsim.engine.weapons import tower_camo

    tw = _defence(state, 1 - int(me))
    sees = bool(tw) and all(tower_camo(gd, t) for t in tw)
    return sorted((c for c in rushes(state, me, gd, budget, pr, sets_n=len(gd.sends))
                   if not (sees and " camo" in c[0])), key=lambda c: -c[1])


def _natural(gd: Any, rnd: int) -> float:
    """The RBE of round ``rnd``'s own bloons (the game's rounds table; past its end, its last round's)."""
    from bloonsim.decision_core.danger import bloon_rbe

    return sum(bloon_rbe(w.bloon)[0] * w.count for w in gd.rounds[min(max(0, int(rnd)), len(gd.rounds) - 1)].waves)


def _open(old: tuple | None, rbe: float, need: float, board: tuple, nat: float, cash: float,
          ready: int) -> str | None:
    """Why a kill candidate is forked now, in words (None: it is not). ``old``: what its last fork found, (the RBE
    sent, the damage of the fork that failed after his answer, the damage a kill needed, his towers, the RBE of the
    round's own bloons, his cash, whether that damage was above 0, his defensive powers ready, :func:`powers`).
    A fork is run only when its inputs moved so that "no kill" can have
    become "kill": a tower of his is gone; or fewer of his powers are ready (``ready``); or the gap can have closed:
    a unit of RBE more on his track, ours or the
    round's own, takes at most one more life, so the damage now is at most the old damage plus the RBE added, and
    that reaches what a kill needs now; or the candidate did damage through his answer, and he has less
    cash to answer with (the same towers)."""
    if old is None:
        return "a send not forked before"
    rbe0, dmg, need0, board0, nat0, cash0, deep, ready0 = old[:8]
    if not {i for i, _u in board0} <= {i for i, _u in board}:
        return "a tower of his is gone"
    if ready < ready0:
        return "a power of his is used"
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


def _race(state: Any, me: int, gd: Any, stream: Sequence[Any], need: float | None, lag: int,
          sales: Sequence[Any] = (), until: int = 0, pr: Params = DEFAULT) -> tuple[int, int, str, int]:
    """The one race of a kill's start (:func:`kill`, :func:`kill_holds`): (the lives we lose, the lives he loses,
    its inputs and results in words, the ticks it ran). The fork of the real position: the kill's
    ``sales`` now, our ``stream`` from ``lag`` ticks on, the strongest rush his money pays by ``until`` ticks from
    now (our last send's issue, :func:`_counter`: his farms sold now) sent at us as his cash pays each send,
    from our first send (``lag``) plus his answer's latency (:func:`_answer`'s) with ``pr.RACE_AFTER_OURS``, else
    from now, nothing else bought. ``need``: stopped once he has lost it or we our lives, at ``lag`` +
    :data:`RUSH_TICKS` at most. None (our survival, :func:`_starts`): he is kept alive (the kill failed) and the
    fork runs whole to the end of the next round (:func:`next_end`; at least ``lag`` + :data:`RUSH_TICKS`): our
    board after ``sales`` against this and the next round's own bloons and his rush."""
    from bloonsim.opponent.types import band_of

    him = 1 - int(me)
    words, counter = _counter(state, me, gd, sales, until, pr)
    wait = int(lag) + int(_human().latency_q(band_of(int(state.sides[him].round.round)), None, 0.5)) \
        if pr.RACE_AFTER_OURS else 0
    ticks = lag + pr.RUSH_TICKS if need is not None else max(lag + pr.RUSH_TICKS, next_end(state, gd, pr))
    lost, hurt, n = run(state, me, gd, ours=sales, his=_sold(_farm_sales(state, him, gd)) if counter else (),
                        stream=stream, by=int(me), lag=lag, counter=counter, counter_lag=wait,
                        need=need, whole=need is None, foe=True, ticks=ticks, pr=pr)[:3]
    lives = int(state.players[int(me)].lives)
    goal = "" if need is None else f" (needs {need:.0f})"
    return lost, hurt, (f"{words or 'none his cash pays'}: at t{int(state.tick)}, our lives {lives}, his cash "
                 f"{float(state.players[him].cash):,.0f}, {len(sales)} sold, our {len(stream)} sends from {lag} ticks, "
                 f"our towers {len(state.sides[int(me)].towers)}; after {n} ticks "
                 f"he has lost {hurt} lives{goal}, we {lost}"), n


def _starts(state: Any, me: int, gd: Any, stream: Sequence[Any], sales: Sequence[Any], until: int,
            need: float | None, pr: Params = DEFAULT) -> tuple[str | None, str]:
    """The start test of a kill, a liquidation or a bait (:func:`kill`, :func:`kill_holds`): (None: it starts, else
    why not in words; his rush in words). With ``need`` (a kill): :func:`_race` to ``need``, he has lost it before
    we have lost our lives times :data:`DEFEND_MARGIN`; when ``sales`` sell a defence tower of ours, also our
    survival. ``need`` None (a liquidation or a bait): our survival only. Our survival: :func:`_race` with no
    ``need`` (the kill failed) loses our lives times :data:`DEFEND_MARGIN` below our lives."""
    lives, words = int(state.players[int(me)].lives), ""
    if need is not None:
        lost, hurt, words, _n = _race(state, me, gd, stream, need, pr.KILL_LAG, sales=sales, until=until, pr=pr)
        if not (hurt >= need and lost * pr.DEFEND_MARGIN < lives):
            return "he is not dead before we are", words
        ids = {int(t.id) for t in _defence(state, me)}
        if not any(int(a.tower_id) in ids for a in sales):
            return None, words
    lost, _hurt, w, _n = _race(state, me, gd, stream, None, pr.KILL_LAG, sales=sales, until=until, pr=pr)
    return None if lost * pr.DEFEND_MARGIN < lives else "our board does not survive it failing", w if need is None \
        else words


def _crushes(state: Any, f: tuple, me: int, gd: Any, pr: Params = DEFAULT) -> bool:
    """The liquidation of a kill (:func:`kill`, :func:`kill_holds`): at the end of fork ``f`` (our send on his board
    with his all-in answer, :func:`_answer`) he has fewer farms than in ``state`` and our economy is above his
    (:func:`economy_of`)."""
    him, end = 1 - int(me), f[3].state
    return len(_farm_sales(end, him, gd)) < len(_farm_sales(state, him, gd)) and \
        economy_of(end, me, gd, pr) > economy_of(end, him, gd, pr)


def _bait(state: Any, me: int, gd: Any, his_towers: Sequence[str], stream: Sequence[Any], start: int,
          offset: int = 0, pr: Params = DEFAULT) -> tuple[bool, int]:
    """(Whether ``stream`` (sends only) is a boost-bait, the lives he loses with no power used: -1 not forked): on
    his board with his all-in answer (:func:`_answer`) and no power of his used he loses lives past the bot's own
    bar (:func:`_leaks`), and with his powers used (``run``'s ``foe``) the engine takes his Tower Boost (a power of
    the game's Tower category); paid from our cash and at most ``BAIT_SHARE`` of our net worth (cash and every
    tower's sale, :func:`funds`)."""
    him, cash = 1 - int(me), float(state.players[int(me)].cash)
    if not stream or any(type(a).__name__ != "SendBloons" for a in stream) or \
            P.cost(list(stream), state, me, gd) > min(cash, pr.BAIT_SHARE * (cash + funds(state, me, gd)[-1][1])):
        return False, -1
    tb = {str(p.power) for p in state.players[him].powers if str(p.power) in gd.powers
          and gd.powers[str(p.power)].category == "Tower"}

    def fork(foe: bool) -> tuple:
        return run(state, me, gd, stream=stream, by=me, lag=pr.KILL_LAG, foe=foe, ticks=pr.KILL_LAG + pr.RUSH_TICKS,
                   answer=_answer(him, gd, his_towers, pr.KILL_LAG + DELAY_TICKS, pr)[0], pr=pr)

    hurt = fork(False)[1]
    if not _leaks(state, me, hurt, start, offset, pr):
        return False, hurt
    r, t0 = fork(True)[3], int(state.tick)
    return any(int(x.player) == him and x.accepted and int(x.tick) >= t0 and type(x.action).__name__ ==
               "ActivatePower" and str(x.action.power) in tb for x in r.state.action_results), hurt


def _leaks(state: Any, me: int, hurt: float, start: int, offset: int = 0, pr: Params = DEFAULT) -> bool:
    """Whether his losing ``hurt`` lives goes past the bot's own bar (``plan.past`` of his lives without ``offset``,
    as :func:`_his`, and ``start``, his lives at the round's start, without it)."""
    return P.past(int(hurt), _his(state, me, offset), start - int(offset) * (start > int(offset) // 2), pr) > 0


def _counter(state: Any, me: int, gd: Any, sales: Sequence[Any] = (), until: int = 0,
             pr: Params = DEFAULT) -> tuple[str, list]:
    """(words, the stream) of the send his wealth pays (:func:`_threats`: his cash now, ``KILL_FARM_SHARE`` of his
    farms' sale and his income times the payouts in the next ``until`` ticks) that takes
    most lives from our board after ``sales``; ("", []) with none. A fork a candidate (his farms sold now, each send
    as his cash and its unlock round allow, to ``until`` plus :data:`RUSH_TICKS`). Kept in :data:`_COUNTER` per
    (state, tick, our side, ``pr``, defence ``sales``, threats): the entries of one think."""
    from bloonsim.engine.weapons import tower_camo

    him = 1 - int(me)
    def_tw = _defence(state, me)
    def_ids = {int(t.id) for t in def_tw}
    def_sales = tuple(a for a in sales if int(getattr(a, "tower_id", -1)) in def_ids)
    sold_ids = {int(a.tower_id) for a in def_sales}
    rem_tw = [t for t in def_tw if int(t.id) not in sold_ids]
    _n, cs = _threats(state, me, gd, until, pr)
    if rem_tw and all(tower_camo(gd, t) for t in rem_tw):
        cs = [c for c in cs if " camo" not in c[0]]
    if not cs:
        return "", []
    if not rem_tw:  # no defence towers left: every bloon leaks, highest-RBE rush is exact without forking
        top = max(cs, key=lambda c: c[1])
        return top[0], top[3]
    key = (id(state), int(state.tick), int(me), pr, tuple(repr(a) for a in def_sales), tuple(c[0] for c in cs))
    hit = _COUNTER.get(key)  # (the live decider and its kill job's thread both read it: no lookup after a fork)
    if hit is None:  # once a think, a funding level and a threat set: every candidate there reuses it
        if any(k[:4] != key[:4] for k in list(_COUNTER)):
            _COUNTER.clear()
        ranked = sorted(cs, key=lambda c: -c[1])
        picked: list[tuple] = []
        seen_mod: set[tuple[bool, bool]] = set()
        for c in ranked:
            mod = (" camo" in c[0], " regrow" in c[0])
            if mod not in seen_mod:
                seen_mod.add(mod)
                picked.append(c)
        for c in ranked:
            if len(picked) >= 6:
                break
            if c not in picked:
                picked.append(c)
        his = _sold(_farm_sales(state, him, gd))
        cticks = min(int(until) + pr.RUSH_TICKS, pr.KILL_LAG + pr.RUSH_TICKS)
        lives = int(state.players[int(me)].lives)
        best_c, best_dmg = ("", []), -1
        for c in picked:
            dmg = run(state, me, gd, ours=def_sales, his=his, stream=c[3], by=him, ticks=cticks, pr=pr)[0]
            if dmg > best_dmg:
                best_dmg, best_c = dmg, (c[0], c[3])
            if best_dmg >= 2 * lives:
                break
        hit = _COUNTER[key] = best_c
    return hit


def _threats(state: Any, me: int, gd: Any, until: int, pr: Params = DEFAULT) -> tuple[int, list]:
    """(his payouts in the next ``until`` ticks, ``plan.payouts``; the rows of :func:`rushes` from his side for his
    wealth, the one figure every rush of his is priced by: his cash now, ``KILL_FARM_SHARE`` of what his farms sell
    for and his income times those payouts, with the sends unlocked at his round ``until`` ticks from now, whose
    RBE times :data:`DEFEND_MARGIN` reaches our lives): :func:`_counter`'s and :func:`reserve`'s candidates, no
    fork. The wealth is rounded to the nearest power of ``pr.WEALTH_STEP`` (his wealth bucket: the rows change only
    when it does)."""
    him = 1 - int(me)
    lives = int(state.players[int(me)].lives)
    p = state.players[him]
    n = P.payouts(gd, float(p.income_timer), until)
    up = lambda m: pr.WEALTH_STEP ** round(math.log(m, pr.WEALTH_STEP)) if m >= 1.0 else m  # noqa: E731
    money = up(float(p.cash) + pr.KILL_FARM_SHARE * sum(v for _i, v, _w in _farm_sales(state, him, gd)) +
               float(p.income) * n)
    # his round counter ``until`` ticks from now (the rounds table's lengths): the sends unlocked by then
    rnd, into = P.clock(state)
    k, left = 0, P._length(gd, max(1, rnd)) - into * (rnd > 0)
    while until > left:
        k += 1
        left += P._length(gd, max(1, rnd) + k)
    then = int(state.sides[him].round.round) + k
    return n, [c for c in rushes(state, him, gd, money, pr, then) if c[1] * pr.DEFEND_MARGIN >= lives]


def _sold(farms: Sequence[tuple[int, float, str]]) -> tuple:
    """The sales of ``farms`` (:func:`_farm_sales` rows)."""
    from bloonsim.match.actions import SellTower

    return tuple(SellTower(i) for i, _v, _w in farms)


#: :func:`_counter`'s results of the think under way
_COUNTER: dict[tuple, tuple[str, list]] = {}


def _readiness_threats(state: Any, me: int, gd: Any, pr: Params = DEFAULT) -> list[tuple]:
    """Compact high-coverage threat candidates for :func:`reserve`: uses his current wealth bucket (no future
    income) with sends unlocked up to ``pr.AHEAD_ROUNDS`` rounds ahead, keeping at most 5 distinct threat shapes
    (max total RBE plain, max burst plain, max burst regrow, and when not every standing defence tower sees camo,
    max burst camo and max burst camo regrow)."""
    from bloonsim.engine.weapons import tower_camo

    him = 1 - int(me)
    lives = int(state.players[int(me)].lives)
    p = state.players[him]
    up = lambda m: pr.WEALTH_STEP ** round(math.log(m, pr.WEALTH_STEP)) if m >= 1.0 else m  # noqa: E731
    money = up(float(p.cash) + pr.KILL_FARM_SHARE * sum(v for _i, v, _w in _farm_sales(state, him, gd)))
    then = int(state.sides[him].round.round) + max(2, int(pr.AHEAD_ROUNDS))
    raw = [c for c in rushes(state, him, gd, money, pr, then) if c[1] * pr.DEFEND_MARGIN >= lives]
    if not raw:
        return []
    burst = lambda c: c[1] / max(1, sum(type(a).__name__ == "SendBloons" for a in c[3]))  # noqa: E731
    defs = _defence(state, me)
    all_camo = bool(defs) and all(tower_camo(gd, t) for t in defs)
    plain = [c for c in raw if " camo" not in c[0] and " regrow" not in c[0]]
    regrow = [c for c in raw if " camo" not in c[0] and " regrow" in c[0]]
    camo_only = [] if all_camo else [c for c in raw if " camo" in c[0] and " regrow" not in c[0]]
    camo_reg = [] if all_camo else [c for c in raw if " camo" in c[0] and " regrow" in c[0]]
    picked, seen = [], set()
    for c in (
        max(plain, key=lambda x: x[1], default=None),
        max(plain, key=burst, default=None),
        max(regrow, key=burst, default=None),
        max(camo_only, key=burst, default=None),
        max(camo_reg, key=burst, default=None),
    ):
        if c is not None and c[0] not in seen:
            seen.add(c[0])
            picked.append(c)
    return picked


def reserve(state: Any, me: int, gd: Any, towers: Sequence[str], steps: P.Plan, sold: Any,
            opening: tuple[int, int] | None = None, pr: Params = DEFAULT,
            memo: dict | None = None) -> tuple[float, tuple | None]:
    """The readiness check (``PlanPlayer._defense_reserve``): (the cash we keep now against his worst rush, forked
    to the end of the round ``AHEAD_ROUNDS`` after this one, the purchase bought before any economy purchase or None).
    The rush: of the compact threat shapes his current wealth pays up to ``AHEAD_ROUNDS`` rounds ahead
    (:func:`_readiness_threats`), the worst-damage rush our board as it stands does not hold (even with Tower Boost
    if ready: lethal threats ranked by fastest death, else most lives lost); (0, None) when there is none. Nothing
    of ours is sold outside a fork: the farm sales are in the fork, at his first send. Else our purchases
    (:func:`answers` that cost money, cheapest first), then the emergency bundles of them (:func:`_bundles`, fewest
    lives lost first, each without and with Tower Boost, at most 2 x ``BUNDLE_N`` forks), each forked issued at his
    first send (the first chunk a send of his is in our queue, on its way or on our track), its farm sales first
    (:func:`_paid` from our cash; a purchase our cash and farms do not pay: with its price in our cash), each action
    after the one before has landed (:func:`landing`): the first whose fork holds and whose price our cash and our
    farms' sales pay gives (its price less what our farms sell for, at least 0: the reserve is held in what can be
    sold; an eco send is not; None). None holds: of the purchases and bundles, only those whose fork loses fewer
    lives than the rush's fork with nothing bought (with Tower Boost alike) count; none: (0, None). Else the promote,
    the second term (its actions, its price; bought from cash, the caller's): of the upgrades of a standing tower
    that bring it to or on the way to a core tier (:func:`_core`), and of the new towers of a type of which no
    standing tower has a core tier ahead of it (or none stands), the one whose fork ends best by ``plan.score`` (the
    economy with :func:`retained`); the first term its price less the farms' sale value (at least 0); no such
    purchase: (the price of the one whose fork loses fewest lives less the farms' sale value, None). ``memo`` (the
    caller's, emptied when our towers and tiers, the round or his farms change): each fork's end kept by his stream,
    our purchase and Tower Boost, and the result kept by his rushes and our lives, so a call forks only what was not
    forked before. A call starts at most ``pr.READY_FORKS`` forks not in ``memo``; one more needed: the call returns
    the last result found (``memo``'s ``"last"``; none: (0, None)) and the next call goes on from the forks kept."""
    from bloonsim.engine.weapons import tower_camo
    from bloonsim.league.game import BOT_POWERS
    from bloonsim.match.sends import is_moab_class
    from bloonsim.match.snapshot import clone_state

    me, him, memo, new = int(me), 1 - int(me), {} if memo is None else memo, [0]
    threats = _readiness_threats(state, me, gd, pr)
    has_camo = any(" camo" in c[0] for c in threats)
    if "answers" not in memo or memo.get("camo_threat") != has_camo:
        memo["answers"] = sorted(
            (a for a in answers(state, me, gd, towers, steps, sold, (), 0.0, pr, camo_threat=has_camo, core_n=2)
             if a.cost > 0),
            key=lambda a: a.cost,
        )
        memo["camo_threat"] = has_camo
        memo["farms"] = _farm_sales(state, me, gd)
    todo, mine = memo["answers"], memo["farms"]
    farms = sum(v for _i, v, _w in mine)
    then = int(state.sides[him].round.round) + max(2, int(pr.AHEAD_ROUNDS))
    lives, start, cash = int(state.players[me].lives), (opening or lives_now(state))[me], float(state.players[me].cash)
    liquid = cash + farms
    key = (tuple(repr(c[3]) for c in threats), lives)
    if memo.get("out", (None,))[0] == key:
        return memo["out"][1]
    his = _sold(_farm_sales(state, him, gd))
    ready = any(a.group == 3 for a in powers(state, me, gd, BOT_POWERS))
    by_name = {s.name: s.bloon for s in gd.sends}
    any_moab = any(
        type(a).__name__ == "SendBloons" and is_moab_class(gd, by_name.get(a.bloonset, ""))
        for c in threats for a in c[3]
    )
    fork_cap = max(4, pr.READY_FORKS // 2) if any_moab else pr.READY_FORKS

    def fork(stream: Sequence[Any], buy: Sequence[Any] = (), boost: bool = False,
             cost: float = 0.0) -> tuple[bool, int, float, int]:
        """(whether it holds, the lives it loses, the rank of its end, ticks to death) of ``stream`` at our board
        with ``buy`` (price ``cost``) issued at his first send and Tower Boost (``boost``) once a bloon he sent is on
        our track."""
        k = (tuple(map(repr, stream)), tuple(map(repr, buy)), boost)
        if k not in memo:
            if new[0] >= fork_cap:
                raise _Late
            new[0] += 1
            ms, paid, at = clone_state(state), _paid("", buy, cost, cash, mine, ms=state, side=me, gd=gd), []
            if int(ms.sides[him].round.round) < then:
                ms.sides[him].round.round = then
            if paid.short:  # a readiness purchase beyond our money: its price in our cash
                ms.players[me].cash = max(cash, cost)

            def answer(r: Any, _n: int) -> None:
                if not at and paid.actions and not _gone(r, him):
                    at.append(int(r.tick))
                    for a, t in landing(paid.actions, at[0]):
                        r.submit(me, a, t)
                if boost and r.sent_alive(me):
                    for a in powers(r.state, me, gd, BOT_POWERS):
                        if a.group == 3:
                            r.submit(me, a.actions[0])
            moab = any(type(a).__name__ == "SendBloons" and is_moab_class(gd, by_name.get(a.bloonset, "")) for a in stream)
            horizon = min(pr.RUSH_TICKS, 1800) if moab else pr.HOLD_TICKS
            f = run(ms, me, gd, his=his, stream=stream, by=him, sent=False, ticks=horizon,
                    answer=answer, pr=pr)
            left = lives - math.ceil(f[0] * pr.DEFEND_MARGIN) if f[0] < lives else 0
            worth = economy_of(f[3].state, me, gd, pr) + retained(f[3].state, me, gd, pr) if left > 0 else 0.0
            memo[k] = end_of(f, me), P.score(worth, left if left > 0 else min(0, lives - f[0]), start, f[2], pr), int(f[2])
        return within(memo[k][0], lives, start, pr), memo[k][0][0], memo[k][1], memo[k][2]

    boosts = [False, True][:1 + ready]
    defs = _defence(state, me)
    no_camo = not any(tower_camo(gd, t) for t in defs)
    try:
        worst_key: tuple[int, int, int, int, int] | None = None
        rush = None
        for c in threats:
            ok, lost, _end, died = fork(c[3], boost=ready)
            if not ok:
                is_camo = int(" camo" in c[0])
                is_regrow = int(" regrow" in c[0])
                sev = (
                    int(no_camo and is_camo),
                    int(lost >= lives),
                    -(died // 60) if lost >= lives else lost,
                    is_regrow,
                    lost,
                )
                if worst_key is None or sev > worst_key:
                    worst_key, rush = sev, c[3]
        memo["out"] = key, _ready(state, me, gd, todo, rush, fork, boosts, farms, liquid, pr)
    except _Late:
        return memo.get("last", (0.0, None))
    memo["last"] = memo["out"][1]
    return memo["last"]


class _Late(Exception):
    """:func:`reserve`'s forks of one call are spent."""


def _ready(state: Any, me: int, gd: Any, todo: Sequence[Answer], rush: Sequence[Any] | None, fork: Any,
           boosts: Sequence[bool], farms: float, liquid: float, pr: Params = DEFAULT) -> tuple[float, tuple | None]:
    """:func:`reserve`'s answer to ``rush`` (None: our board holds every rush: (0, None)), forked by ``fork``."""
    if rush is None:
        return 0.0, None
    buy = lambda a: tuple(x for x in a.actions if type(x).__name__ != "SellTower")  # noqa: E731
    tw = state.sides[me].towers

    # the types of which a standing tower has a core tier ahead of it
    ahead = {t.type_name for t in _defence(state, me) for x, ca, cb in pr.CORE_TIERS
             if x == t.type_name and (ca, cb) != _tiers(t) and _tiers(t)[0] <= ca and _tiers(t)[1] <= cb}

    def scales(a: Answer) -> bool:  # a promote: core upgrades of standing towers, or a new tower of a type not ahead
        ups = [x for x in a.actions if type(x).__name__ == "UpgradeTower"]
        new = [x for x in a.actions if type(x).__name__ == "PlaceTower"]
        if new:
            return not ups and all(_core(x.tower, 0, 0, pr) and x.tower not in ahead for x in new)
        return bool(ups) and all(
            int(x.tower_id) in tw and _core(tw[int(x.tower_id)].type_name, *(
                _tiers(tw[int(x.tower_id)])[p] + sum(y.tower_id == x.tower_id and y.path == p for y in ups)
                for p in (0, 1)), pr) for x in ups)

    base = {b: fork(rush, boost=b)[1] for b in boosts}  # the lives the rush takes with nothing bought
    singles, cuts = [], []  # cuts: (lives lost, price) of the purchases that lose fewer lives than nothing bought
    for a in todo:  # one our cash and farms do not pay is forked only as a readiness purchase
        if a.cost > liquid + 1e-6 and not scales(a):
            continue
        ok, lost, end, _died = fork(rush, buy(a), cost=a.cost)
        if ok and a.cost <= liquid + 1e-6:
            return max(0.0, a.cost - farms), None
        singles.append((lost, end, a))
        cuts += [(lost, a.cost)] * (lost < base[False])
    n = 0
    for _label, acts, c in _bundles(state, me, gd, [a for _l, _w, a in sorted(singles, key=lambda x: (x[0], -x[1]))],
                                    lambda c: c <= liquid + 1e-6, pr):
        for b in boosts:
            n += 1
            if n <= 2 * pr.BUNDLE_N:
                ok, lost, _w, _died = fork(rush, acts, b, c)
                if ok:
                    return max(0.0, c - farms), None
                cuts += [(lost, c)] * (lost < base[b])
    if not cuts:  # no purchase or bundle loses fewer lives to the rush than nothing bought: no reserve, no promote
        return 0.0, None
    core = [(end, a) for lost, end, a in singles if scales(a) and lost < base[False]]
    if core:
        a = max(core, key=lambda x: x[0])[1]
        return max(0.0, a.cost - farms), (buy(a), a.cost)
    return max(0.0, min(cuts)[1] - farms), None


def _board(state: Any, me: int, gd: Any) -> tuple[tuple, float, float, list]:
    """What ``seen`` (:func:`kill`) keeps of his side: (his towers and tiers, the RBE of the round's own bloons, his
    cash, his defensive powers ready, :func:`powers`)."""
    him = 1 - int(me)
    his = tuple((i, tuple(t.upgrade_seq)) for i, t in sorted(state.sides[him].towers.items())
                if getattr(t, "kind", "tower") == "tower")
    return his, _natural(gd, P.clock(state)[0]), float(state.players[him].cash), powers(state, him, gd)


def failed(state: Any, me: int, gd: Any, rbe: float, offset: int = 0, pr: Params = DEFAULT) -> tuple:
    """The ``seen`` entry (:func:`kill`, :func:`_open`) of a kill candidate of ``rbe`` called off on ``state``:
    no damage on his board as it is now, so it is forked again only when that board or the gap moves."""
    his, nat, hcash, ready = _board(state, me, gd)
    return rbe, 0.0, _his(state, me, offset) * pr.KILL_MARGIN, his, nat, hcash, False, len(ready)


def behind(fc: tuple, t: int, lost: int) -> bool:
    """Whether a kill under way ``t`` ticks after its start, his ``lost`` lives lost since, is behind its forecast
    ``fc`` (:func:`kill`'s fourth term): at or past half the forecast's span, he has lost less than half of what
    its fork had him lose by the same tick."""
    curve = fc[2]
    if not curve or 2 * t < curve[-1][0]:
        return False
    return 2 * lost < max((h for n, h in curve if n <= t), default=0)


def kill(state: Any, me: int, gd: Any, his_towers: Sequence[str], rows: list, seen: dict, offset: int = 0,
         wait: bool = True, tally: dict | None = None,
         opening: tuple[int, int] | None = None, pr: Params = DEFAULT,
         race: bool = False, deadline: float | None = None) -> tuple[tuple, list, int, tuple | None] | None:
    """``race`` (the desperation race: our side does not hold and no emergency bundle holds, ``defend``'s row "no
    bundle holds"): each send our cash and our farms' sales pay whose RBE is at least his lives, the most RBE
    first, is forked by :func:`_race` alone (his rush to our first send's issue at us), at most
    :data:`KILL_FORKS` forks after the first and none after ``deadline`` (``time.perf_counter``) has passed; of
    those in which he has lost his lives before we have lost ours, the one that ends soonest: (the farm sales, its
    stream, 0, None); none: None.

    Else the guaranteed kill, if there is one: (our sales, the stream, 0, its forecast: (the candidate's name, its
    RBE, (ticks into the fork, the lives he has lost by then) of its damage fork after each chunk), None for a
    bait), or ((), [], the ticks to wait before the
    check is run again with ``wait`` False and ``seen`` emptied, None). ``seen``: what each candidate's last fork found;
    a candidate (:func:`_top`) is forked only when that can have changed (:func:`_open`; ``tally`` counts the
    reasons), so most calls fork nothing. The forks (:func:`run`) are of the real position, the round's own bloons
    on both tracks. The candidates (:func:`_candidates`: every unlocked set, no camo row against a board whose every
    defence tower sees camo) are forked most damage found first, then most RBE. A candidate's bloon set is forked
    starting now, paid by each level
    of :func:`funds` from the cheapest up (our cash only, then the farms sold, then every tower sold; at each level
    as many as it pays, a level whose sends have less RBE than the damage needed is skipped), and the first level
    that kills is returned: its damage, one figure for every row, is that against the board he
    has spending all he has on defence as a player can (:func:`_answer`: once he sees our bloons on his track, one
    order at a time, his cash, his farms' sales once landed and each payout when the fork pays it; his powers
    used), at least his lives times the margin; Bloon Boost
    is settled by two more forks on that board (not used, before the sends, after them: the most damage; not used
    when it adds none), and the start test (:func:`_starts`): he sends at us the strongest rush his cash pays
    (:func:`_counter`) while ours runs and we buy nothing, and he has lost the damage before we have lost our
    lives; when the level sells a defence tower of ours, also our survival: the kill fails (he is kept alive),
    our board after the sales against this and the next round's own bloons and his rush, we buy nothing, loses
    our lives times :data:`DEFEND_MARGIN` below our lives; a level that fails is skipped. When no level kills, the
    cash-only level is a liquidation when at its fork's end he has sold farms and our economy is above his
    (:func:`_crushes`) and our survival holds: returned as a kill. A candidate that does no damage at any
    level is forked once more with the sends
    :data:`KILL_AHEAD` times our money pays, everything sold, and when that is short too, that is what ``seen``
    keeps. Else, while his Tower Boost is ready, the boost-baits (the sends ``BAIT_SHARE`` of our cash and every
    tower's sale pays, from our cash, no Bloon Boost, cheapest first, :func:`_bait`, and our survival with nothing
    sold; each forked is kept in ``seen`` with his board and lives): the first is returned as a kill with no sales. When no
    candidate does the damage starting now, the one with most damage found so far, if
    it did any, is forked starting at the next round's start (``wait`` False: not; kept in ``seen`` and forked
    again by the same rule); when it does the damage there, that start is returned as the wait. At
    most :data:`KILL_FORKS` forks are run in one call: a candidate after the first is started only when the most
    forks it can need (each level: his answer's, Bloon Boost's two, the survival race's and his rushes not yet
    forked this think, :func:`_threats`; the liquidation's race; the fork past our money) fit in what is left, a
    bait only when its two do; a kill is started only from a candidate whose forks all ran. The candidates forked past the
    first fork are rows of ``rows``. No kill is called against a board whose defence is more than half, by sale
    value, towers played by flight or pointer inputs (``pool.REPORTED_TOWERS``): the forks make none of those inputs.
    No kill either when, before any candidate is forked, the fork of the position without our sends
    (:data:`KILL_LAG` + :data:`RUSH_TICKS` ticks, his all-in answer from now) does not hold for him by the bot's own
    bar (``plan.past`` of the lives he loses there, his lives and his lives at the round's start, ``opening``'s:
    :func:`round_lives`, None: his lives in ``state``): the forks' model of his board fails against
    bloons it does not stop without us, or he goes down without us.
    ``offset``: the lives of his in ``state`` that are not his (a harness that keeps a recorded seat alive). ``pr``:
    the parameters (every named number above is its field)."""
    import time

    from bloonsim.economy.ledger import round_ticks
    from bloonsim.league.pool import REPORTED_TOWERS
    from bloonsim.match.actions import SellTower
    from bloonsim.match.snapshot import clone_state

    me, him = int(me), 1 - int(me)
    lives, need, top = _top(state, me, gd, offset, pr=pr)
    rnd, into = P.clock(state)
    his, nat, hcash, held_now = _board(state, me, gd)
    worth = [(_sale(t, state, him, gd), t.type_name in REPORTED_TOWERS) for t in _defence(state, him)]
    if lives <= 0 or 2 * sum(v for v, steered in worth if steered) > sum(v for v, _s in worth):
        return None
    if race:  # our side does not hold: no margin, no ``seen``, no wait; his lives' RBE, paid with our farms sold
        level, f0, won = funds(state, me, gd)[:2][-1], forks_here(), []
        sales = tuple(SellTower(i) for i in level[0])
        for k, c in enumerate(sorted((c for c in rushes(state, me, gd, float(state.players[me].cash) + level[1], pr)
                                      if c[1] >= lives), key=lambda c: -c[1])):
            if k and (forks_here() - f0 >= pr.KILL_FORKS or deadline is not None and time.perf_counter() > deadline):
                break
            lost, hurt, words, n = _race(state, me, gd, c[3], lives, pr.KILL_LAG, sales=sales, until=pr.KILL_LAG,
                                         pr=pr)
            ok = hurt >= lives and lost < int(state.players[me].lives)
            rows.append({"kind": "kill", "what": c[0], "cost": c[2], "sells": level[2], "lives": lives,
                         "need": lives, "start": 0, "why": ["our side does not hold"], "damage": hurt,
                         "his_rush": words, "state": "RACE KILL" if ok else "no kill: he is not dead before we are"})
            won += [(n, sales, c[3])] if ok else []
        return min(won, key=lambda x: x[0])[1:] + (0, None) if won else None
    cash, levels = float(state.players[me].cash), funds(state, me, gd)
    ready = len(held_now)
    # the boost-baits not forked on this board and these lives: his Tower Boost ready, paid from our cash
    tower_ready = any(gd.powers[a.actions[0].power].category == "Tower" for a in held_now)
    # (one forked before on the same board and lives: only when it did not take him past his bar there and its RBE
    # added can, a unit of RBE at most a life, as :func:`_open`)
    o = (opening or lives_now(state))[him]
    old = lambda c: seen.get(("bait", _name(c)), (None, None, 0.0, 0))  # noqa: E731
    baits = sorted((c for c in rushes(state, me, gd, pr.BAIT_SHARE * (cash + levels[-1][1]), pr) if c[2] <= cash and (
        old(c)[:2] != (his, lives) or not _leaks(state, me, old(c)[3], o, offset, pr) and
        _leaks(state, me, old(c)[3] + max(0.0, c[1] - old(c)[2]), o, offset, pr))),
                   key=lambda c: c[2]) if tower_ready else []
    # the damage of its last fork after his answer
    found = lambda c: seen[_name(c)][1] if _name(c) in seen else math.inf  # noqa: E731
    why = {_name(c): _open(seen.get(_name(c)), c[1], need, his, nat, hcash, ready) for c in top}
    opened = sorted((c for c in top if why[_name(c)]), key=lambda c: (-found(c), -c[1]))
    f0 = forks_here()

    def count(w: str) -> None:
        if tally is not None:
            tally[w] = tally.get(w, 0) + 1

    nxt = max(0, round_ticks(gd, max(1, rnd)) - into * (rnd > 0))  # 0: the round runs past its length
    starts = (0, nxt) if wait and nxt else (0,)
    if opened or baits or top and len(starts) > 1:  # his board without our sends, once a call: none when it fails
        # cache baseline hold verdict while opponent's board, round, cash bucket, and our lives/opening are unchanged
        # (recomputed whenever his board/round/cash changes, or if he has sent bloons currently alive on his track)
        his_sent_on_him = bool(int(state.sides[him].bloons.n) and (
            state.sides[him].bloons.sent[:int(state.sides[him].bloons.n)]
            & state.sides[him].bloons.alive[:int(state.sides[him].bloons.n)]
        ).any())
        bh_key = (his, rnd, int(hcash // 100), lives, o, ready)
        bh_cached = None if his_sent_on_him else seen.get("_base_hold")
        if bh_cached is not None and bh_cached[0] == bh_key:
            lost = bh_cached[1]
        else:
            # early-exit as soon as his natural leaks exceed the bar (no need to simulate all 4050 ticks past failure)
            his_lives_real = _his(state, me, offset)
            his_start_real = o - int(offset) * (o > int(offset) // 2)
            # binary/exact threshold: smallest hurt where P.past(hurt, his_lives_real, his_start_real, pr) > 0
            bar = max(1, his_lives_real - max(pr.LIFE_FLOOR, int(pr.LIFE_SHARE * his_start_real)))
            bh_need = max(1.0, float(math.ceil(bar / max(1e-6, pr.DEFEND_MARGIN))) + 1.0)
            lost = run(state, me, gd, by=me, whole=True, ticks=pr.KILL_LAG + pr.RUSH_TICKS,
                       answer=_answer(him, gd, his_towers, 0, pr, see=False)[0], need=bh_need, pr=pr)[1]
            if not his_sent_on_him:
                seen["_base_hold"] = (bh_key, lost)
        if _leaks(state, me, lost, o, offset, pr):
            return None

    sold = lambda level: tuple(SellTower(i) for i in level[0])  # noqa: E731
    fork = lambda level, c, start=0, board=state, **kw: run(  # noqa: E731
        board, me, gd, ours=sold(level), stream=c[3], by=me, start=start, lag=pr.KILL_LAG, foe=True,
        ticks=start + pr.KILL_LAG + pr.RUSH_TICKS, pr=pr, **kw)
    deep = lambda start=0: _answer(him, gd, his_towers, start + pr.KILL_LAG + DELAY_TICKS, pr)  # noqa: E731

    def note(c: tuple, rbe: float, dmg: float) -> None:
        """What ``seen`` keeps of ``c``: the damage after his answer of the last fork that failed."""
        seen[_name(c)] = (rbe, dmg, need, his, nat, hcash, dmg > 0, ready)

    def lay(c: tuple, mode: int) -> tuple:
        """``c`` with its Bloon Boost not used (0), before the sends (1) or after them (2)."""
        sends = [a for a in c[3] if type(a).__name__ == "SendBloons"]
        boost = [a for a in c[3] if type(a).__name__ != "SendBloons"]
        return (*c[:3], sends if mode == 0 else boost + sends if mode == 1 else sends + boost)

    def check(level: tuple, c: tuple, start: int = 0) -> tuple[int, dict, tuple, tuple]:
        """A row of ``rows``: (the damage of send ``c`` paid with ``level``'s sales and started in ``start`` ticks
        on the board he has with his all-in (:func:`_answer`), the row, the fork, its forecast: the kill's
        fourth term)."""
        row = {"kind": "kill", "what": c[0], "cost": c[2], "sells": level[2], "lives": lives, "need": need,
               "start": int(start), "why": [w for w in (why.get(_name(c)), why.get("later") if start else None) if w]}
        rows.append(row)
        buy, words = deep(start)
        top0, curve = int(state.players[him].lives) + _EXTRA_LIVES, []

        def answer(r: Any, n: int) -> None:  # his answer, and the lives he has lost after each chunk
            buy(r, n)
            curve.append((n, top0 - int(r.lives(him))))
        f = fork(level, c, start, answer=answer)
        row.update(damage=f[1], his_answer=" + ".join(words), state="no kill: short of the margin")
        return f[1], row, f, (_name(c), c[1], tuple(curve))

    def first(level: tuple, c: tuple, row: dict, until: int, goal: float | None = None) -> str | None:
        """:func:`_starts` of send ``c`` with ``level``'s sales (``goal``: the damage a kill needs, None: a
        liquidation or a bait; our first send :data:`KILL_LAG` ticks out, his money to ``until``: our last send's
        issue): None when it starts, else why not."""
        no, row["his_rush"] = _starts(state, me, gd, c[3], sold(level), until, goal, pr)
        return no

    full, ahead = levels[-1], None
    threats = len(_threats(state, me, gd, pr.KILL_LAG + pr.RUSH_TICKS, pr)[1]) if opened else 0  # his rushes: at most
    for k, c in enumerate(opened):
        xs = [(level, c if level is full else next((x for x in _candidates(state, me, gd, cash + level[1], pr)
                                                    if _name(x) == _name(c) and x[1] >= need), None))
              for level in levels]
        xs = [(level, x) for level, x in xs if x is not None]
        most = 2 + sum(3 + 2 * (type(x[3][-1]).__name__ != "SendBloons") + threats * all(
            q[:5] != (id(state), int(state.tick), me, pr, tuple(map(repr, sold(level)))) for q in _COUNTER)
            for level, x in xs)
        if k and forks_here() - f0 + most > pr.KILL_FORKS:  # the rest at the next thinks
            break
        count(why[_name(c)])
        best, liq = 0.0, None  # the most damage after his all-in; the liquidation paid from our cash
        for level, x in xs:  # cash only, then the farms sold, then every tower: the first level that kills
            dmg, row, f, fc = check(level, x)
            best, until = max(best, dmg), _issued(f[3], me, int(state.tick))
            # Require +25% overkill margin before liquidating farms for a kill (competent humans boost/upgrade)
            req_need = need * 1.25 if level[0] else need
            if dmg < req_need:
                if not level[0] and _crushes(state, f, me, gd, pr):
                    liq = x, row, until, fc
                continue
            mode = 2
            if type(x[3][-1]).__name__ != "SendBloons":
                dmgs = [fork(level, lay(x, m), answer=deep()[0])[1] for m in (0, 1)] + [dmg]
                mode = max((0, 1, 2), key=lambda m: (dmgs[m], -m))
                row["boost"] = ("no Bloon Boost: it adds no damage", "Bloon Boost before the sends",
                                "Bloon Boost after the sends")[mode] + f" (damage without / before / after: {dmgs})"
            no = first(level, lay(x, mode), row, until, need)
            row["state"] = "GUARANTEED KILL" if no is None else "no kill: " + no
            if no is None:
                return sold(level), lay(x, mode)[3], 0, fc
        if liq is not None:  # no kill at any level: he liquidates and ends below us, our board survives
            x, row, until, fc = liq
            no = first(levels[0], x, row, until)
            row["state"] = "LIQUIDATION: he sells farms, our economy ends above his" if no is None else \
                "no liquidation: " + no
            if no is None:
                return (), x[3], 0, fc
        note(c, c[1], best)
        if best <= 0:  # no damage says nothing of how far off it is: once more with more than our money pays
            ahead = ahead or {_name(x): x for x in _top(state, me, gd, offset, pr.KILL_AHEAD, pr)[2]}
            p = ahead.get(_name(c))
            if p is not None and p[1] > c[1]:
                rich = clone_state(state)
                rich.players[me].cash = float(rich.players[me].cash) + p[2] - c[2]
                dmg = fork(full, p, board=rich, answer=deep()[0])[1]
                if dmg < need and p[1] - dmg > c[1]:
                    note(c, p[1], dmg)
    for c in baits:  # cheapest first: he leaks past his bar unless he uses Tower Boost
        if forks_here() - f0 + 3 > pr.KILL_FORKS:
            break
        sends = [a for a in c[3] if type(a).__name__ == "SendBloons"]
        row = {"kind": "kill", "what": c[0], "cost": c[2], "sells": [], "lives": lives, "need": need, "start": 0,
               "why": ["his Tower Boost is ready"], "damage": None}
        rows.append(row)
        ok, hurt = _bait(state, me, gd, his_towers, sends, o, offset, pr)
        row["damage"] = hurt
        seen[("bait", _name(c))] = (his, lives, c[1], hurt)  # offered again only when his board or lives change
        no = first(levels[0], (*c[:3], sends), row, pr.KILL_LAG) if ok else None
        if ok and no is None:
            row["state"] = "BOOST BAIT"
            return (), sends, 0, None
        row["state"] = "no bait: " + (no if ok else "he holds it without Tower Boost" if not _leaks(
            state, me, hurt, o, offset, pr) else "his Tower Boost is not taken")
    known = [c for c in top if _name(c) in seen]
    c = max(known, key=found, default=None)  # the most damage found so far: its later starts
    if c is None or found(c) <= 0 or len(starts) < 2:
        return None
    nat1 = _natural(gd, rnd + 1)
    why["later"] = _open(seen.get(("later", _name(c))), c[1], need, his, nat1, hcash, ready)
    if not why["later"]:
        return None
    count(why["later"] + " (a later start)")
    later = max(((check(full, c, s)[:2], s) for s in starts[1:]), key=lambda x: (x[0][0], -x[1]))
    seen[("later", _name(c))] = (c[1], later[0][0], need, his, nat1, hcash, later[0][0] > 0, ready)
    if later[0][0] >= need:
        later[0][1]["state"] = "waits: the start with most damage"
        return (), [], later[1], None
    return None


def kill_holds(state: Any, me: int, gd: Any, his_towers: Sequence[str], sales: Sequence[Any], stream: Sequence[Any],
               offset: int = 0, pr: Params = DEFAULT, opening: tuple[int, int] | None = None) -> bool:
    """Whether a kill :func:`kill` found on an earlier state (our ``sales``, the ``stream``) is still one on
    ``state``, by the tests of its start only (:func:`_starts`, his money to our last send's issue): started now,
    it does his lives times :data:`KILL_MARGIN` on the board he has spending all he has on defence (:func:`_answer`)
    and passes the kill's start test; or, with nothing of ours sold, he liquidates (:func:`_crushes`) and our board
    survives it; or, with nothing sold, it is a boost-bait (:func:`_bait`; ``opening``: both players' lives at the
    round's start, None: now) and our board survives it."""
    me, him = int(me), 1 - int(me)
    lives = _his(state, me, offset)
    need = lives * pr.KILL_MARGIN
    if lives <= 0:
        return False
    f = run(state, me, gd, ours=sales, stream=stream, by=me, lag=pr.KILL_LAG, foe=True,
            ticks=pr.KILL_LAG + pr.RUSH_TICKS, answer=_answer(him, gd, his_towers, pr.KILL_LAG + DELAY_TICKS, pr)[0],
            pr=pr)
    until = _issued(f[3], me, int(state.tick))
    if f[1] >= need and _starts(state, me, gd, stream, sales, until, need, pr)[0] is None:
        return True
    if sales:
        return False
    if f[1] < need and _crushes(state, f, me, gd, pr) and _starts(state, me, gd, stream, (), until, None, pr)[0] is None:
        return True
    return _bait(state, me, gd, his_towers, stream, (opening or lives_now(state))[him], offset, pr)[0] and \
        _starts(state, me, gd, stream, (), pr.KILL_LAG, None, pr)[0] is None


def _sees_camo(gd: Any, typ: str, p0: int, p1: int) -> bool:
    """Whether ``typ`` at tiers ``p0``/``p1`` (or its aircraft) detects camo."""
    try:
        r = gd.resolved(typ, (0,) * int(p0) + (1,) * int(p1))
    except Exception:  # noqa: BLE001
        return False
    ac = getattr(r, "aircraft", None)
    return bool(r.can_target_camo or (ac is not None and ac.can_target_camo))


def _camo_step(ms: Any, side: int, gd: Any, a: Answer) -> int:
    """2 if ``a`` immediately grants camo sight, 1 if an upgrade of ``a`` is one tier away from camo sight, else 0."""
    tw = ms.sides[int(side)].towers
    ups: dict[int, list[int]] = {}
    for x in a.actions:
        kind = type(x).__name__
        if kind == "PlaceTower":
            if _sees_camo(gd, str(x.tower), 0, 0):
                return 2
        elif kind == "UpgradeTower":
            tid = int(x.tower_id)
            if tid in tw:
                u = ups.setdefault(tid, [0, 0])
                u[int(x.path)] += 1
    best = 0
    for tid, (d0, d1) in ups.items():
        t = tw[tid]
        a0, b0 = _tiers(t)
        na, nb = a0 + d0, b0 + d1
        if _sees_camo(gd, t.type_name, na, nb):
            return 2
        if (d0 and _sees_camo(gd, t.type_name, na + 1, nb)) or (d1 and _sees_camo(gd, t.type_name, na, nb + 1)):
            best = 1
    return best


def _answer(him: int, gd: Any, towers: Sequence[str], at: int, pr: Params = DEFAULT,
            see: bool = True) -> tuple[Any, list[str]]:
    """(the ``answer`` of :func:`run`, the words it fills) by which ``him`` defends with all he has: from the first
    chunk at or after ``at`` ticks into the fork in which a bloon we sent is on his track, his first order the
    median latency of the fitted defender type (:func:`_human`) for the round band later (``see`` False: at that
    first chunk, bloons of ours or not) and then one order every :data:`ANSWER_PACE_TICKS` ticks. With his first
    order he sells his farms, least in it first, while their sales pay at most :data:`KILL_FARM_SHARE` of what all
    of them pay (that cash counts once the sales have landed). When camo is present (:func:`_camo`) and no standing
    defence tower sees camo, he first buys the cheapest affordable camo detection (or cheapest upgrade one tier from
    camo); otherwise each order is the costliest answer of his list (:func:`answers` on the fork's board, no sale, no
    tower ordered on in the same chunk) that his cash pays; his income comes as the fork pays it. The list is made
    again only when an order is due and his towers or the camo on his side (:func:`_camo`) changed. One the engine
    refuses is not tried again. His powers (Tower Boost among them) are not used here: he uses them once he has lost
    a life in the fork (:func:`run` with ``foe``)."""
    from bloonsim.engine.weapons import tower_camo
    from bloonsim.match.actions import SellTower
    from bloonsim.opponent.types import band_of

    pr_ans = replace(pr, NEW_SPOTS=1) if pr.NEW_SPOTS != 1 else pr
    human = _human()
    refused: list[tuple] = []
    said: list[str] = []
    last: list = []  # (the actions, the words, the tick) of the orders submitted after the last chunk
    have: list = []  # (his board and camo, his answers listed on it)
    due: list[int] = []  # the tick of his next order, from the chunk he first sees our bloons
    orders: list[int] = []  # the tick of his first order, once given

    def buy(r: Any, t: int) -> None:
        if t < at:
            return
        ms, now, him_ = r.state, int(r.tick), int(him)
        if not due:
            if see and not r.sent_alive(him_):
                return
            due.append(now + human.latency_q(band_of(int(ms.sides[him_].round.round)), None, 0.5) * see)
        for acts, label, t0 in last:
            res = [x for x in reversed(ms.action_results[-64:]) if int(x.player) == him_ and int(x.tick) >= t0
                   and x.action in acts]
            (refused.append(acts) if any(not x.accepted for x in res) else said.append(label))
        last.clear()
        if due[0] >= now + pr.CHUNK_TICKS:
            return
        cash, used = float(ms.players[him_].cash), set()
        sd = ms.sides[him_]
        camo_now = _camo(sd)
        def_his = _defence(ms, him_)
        key = (tuple((int(t.id), tuple(t.upgrade_seq)) for t in def_his), camo_now)
        if not have or have[0] != key:
            have[:] = key, answers(ms, him_, gd, towers, only=(), spent=-1e9, pr=pr_ans)
        need_camo = camo_now and not any(tower_camo(gd, t) for t in def_his)
        while due[0] < now + pr.CHUNK_TICKS:  # the orders due before the next chunk, one at a time
            when = max(now, due[0])
            due[0] += pr.ANSWER_PACE_TICKS
            if not orders:  # his farms sold with his first order
                orders.append(when)
                farms, got = _farm_sales(ms, him_, gd), 0.0
                cap = pr.KILL_FARM_SHARE * sum(v for _i, v, _w in farms) + 1e-6
                sells = [(i, w) for i, v, w in farms if (got := got + v) <= cap]
                if sells:
                    last.append((tuple(SellTower(i) for i, _w in sells), "sells " + ", ".join(w for _i, w in sells),
                                 when))
                    for y in last[-1][0]:
                        r.submit(him_, y, when)
            avail = [a for a in have[1] if not (a.sells or a.short or a.actions in refused or a.cost > cash + 1e-6)
                     and _key(a) not in used]
            a = None
            if need_camo and avail:
                direct = [x for x in avail if _camo_step(ms, him_, gd, x) == 2]
                if direct:
                    a = min(direct, key=lambda x: x.cost)
                    need_camo = False
                else:
                    step1 = [x for x in avail if _camo_step(ms, him_, gd, x) == 1]
                    if step1:
                        a = min(step1, key=lambda x: x.cost)
            if a is None:
                a = max(avail, key=lambda x: x.cost, default=None)
            if a is None:
                continue
            used.add(_key(a))
            cash -= a.cost
            last.append((a.actions, a.label, when))
            for y in a.actions:
                r.submit(him_, y, when)

    return buy, said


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
           "bananas", "defend", "economy_of", "funds", "held", "kill", "licensed", "money_step", "reserve", "row_words",
           "run", "rushes", "within"]
