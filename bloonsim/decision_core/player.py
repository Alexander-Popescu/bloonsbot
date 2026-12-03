"""The bot: :class:`PlanPlayer` plays its map's plan and leaves it only on a trigger
(``docs/ARCHITECTURE.md``).

Every call (:meth:`PlanPlayer.act`): bananas are collected; then

1. on a **think** (whether or not an action of ours is still on its way: those are in every fork as issued, and
   an answer equal to one is not issued again) (every :data:`PERIOD_TICKS`, sooner when the danger trigger fires) the triggers are read:
   * **an attack**: the real position is forked to the end of the next round (and on until his sent bloons are
     gone) with the plan's defence followed in it and no economy purchase (:func:`~.react.defend`); the trigger is a
     fork past the life budget (``react.within``) or whose lives lost to his bloons, counted ``plan.DEFEND_MARGIN``
     times, are more than ``plan.spare`` (``plan.past`` above 0). The danger trigger (:mod:`~.danger`: a leak, or
     sent bloons deep on our side) brings this fork forward. When no emergency bundle holds and the best line
     loses all our lives, the desperation race (``react.kill``'s ``race``, inline, never called off).
     Against a rush that is not on our side only the readiness purchase is bought (below);
   * **an opening to kill** (on a think in which our side holds as it is; a candidate is forked only when what
     its last fork found can have changed, :meth:`PlanPlayer._kill`): a send our cash and our sales pay, forked
     on his side with the round's own bloons, against the board he has after spending all he has on defence and
     against his own strongest rush at us, with a margin (:func:`~.react.kill`). Live (:func:`make_plan_player`)
     this search runs as a :class:`KillJob` beside the decider on a copy of the think's state, one at a time; the
     think that finds it finished takes its kill only when ``react.kill_holds`` passes it on the state then (:meth:`PlanPlayer._kill_live`). Elsewhere it runs in the think;
   A trigger's reaction: the first of the plan's own defence steps that holds; else of the answers that hold,
   the one with fewest lives past ``plan.past``'s bar, then back on the plan soonest (:func:`~.react.defend`); or
   the kill's sales and sends;
2. else, when nothing of ours is still on its way, the send stream of a kill under way (until it is out, no plan step is played, the defence spends only
   the cash beyond the stream's; the kill is carried to its last send and called off only when the think's fork of
   what is on our side (``react.defend``'s first row) loses all our lives: that think's defence then has the whole
   cash; no new kill in the round of a call-off); else **the
   plan**: what :func:`~.plan.next` plays now (a due defence step, read before the think and played instead of
   it); else **the readiness purchase** (``react.reserve``'s second term: his rush to come is held by no bundle
   our cash and farms pay) once the cash covers it, no economy purchase before it; else **the economy**
   (:meth:`PlanPlayer._economy`): the farm step or eco send of shortest payback (:meth:`PlanPlayer._choose_eco_action`) paid from the cash above the
   defence reserve (:meth:`PlanPlayer._defense_reserve`: what defence needs less our farms' sale value), made when its fork is within the life budget
   or loses no more than the last think's loss that no purchase reduces (``react.licensed``, ``react.unreduced``:
   such a think counts as holding, for the kill too). What is done is read from the board.

What it shows (the overlay, the decision log's ``plan`` records, :meth:`report`): :attr:`queue`, the plan's next
steps and the last economy choice in words, and :attr:`weighing`, every fork of the last think (rows of
:mod:`~.react`).
"""

from __future__ import annotations

import math
from types import SimpleNamespace
from typing import Any, Callable, Iterable, Iterator, Sequence

from bloonsim.decision_core import plan as P
from bloonsim.decision_core import react as R

SCHEMA = "plan/1"
#: the defaults of the player's numbers (``plan.Params``; the player reads its own ``params``): a think every
#: ``PERIOD_TICKS`` (``THINK_TICKS``); when the danger trigger fires, the next think comes ``URGENT_TICKS`` after the
#: last (after a reaction: the answer's landing delay, ``react.delay``, plus 6); an action of ours whose result is
#: accepted / ok and whose effect is not seen ``RETRY_TICKS`` after that result is taken as lost; an action with no
#: result yet is never re-issued; a ``failed`` one (live: its effect not seen in the verification bound;
#: ``tools/live_measure.py late``: every live placement and upgrade landed before its last input was done) is
#: decided again at the next decision
PERIOD_TICKS, URGENT_TICKS, RETRY_TICKS = P.DEFAULT.THINK_TICKS, P.DEFAULT.URGENT_TICKS, P.DEFAULT.RETRY_TICKS
#: the kinds whose effect :meth:`PlanPlayer._landed` reads on the board: accepted / ok, they stay pending until it
#: does or :data:`RETRY_TICKS` pass after that result
LANDED_KINDS = ("PlaceTower", "UpgradeTower", "SellTower", "ActivatePower")
#: a buy step whose placement is refused this many times is dropped (each retry clear of every refused spot)
PLACE_TRIES = 3
#: the queue shows this many steps
QUEUE_N = 6
#: the engine's refusals that will not change: such a plan step is dropped
REFUSED_FOR_GOOD = ("not_in_loadout", "no_such_tower", "max_tier", "illegal_crosspath",
                    "invalid_target_mode", "power_no_uses", "power_invalid_target", "unknown_send", "invalid_argument")
#: defaults (``plan.Params``): a planned placement is issued at most ``JITTER_PX`` (each axis) off its spot, inside
#: the field, where legal; a placed tower is looked for ``MOVED_PX`` from its issued spot (``live.actuate``:
#: ``place_move_max`` 6 px a step of its grid, plus its jitter); banana collection (``players.scripted.BananaPolicy``'s
#: rule: settled or about to expire)
JITTER_PX, MOVED_PX = P.DEFAULT.JITTER_PX, P.DEFAULT.MOVED_PX
SETTLE_PX, EXPIRY_MARGIN_S = P.DEFAULT.SETTLE_PX, P.DEFAULT.EXPIRY_MARGIN_S
RECLICK_TICKS, CLICK_RADIUS = P.DEFAULT.RECLICK_TICKS, P.DEFAULT.CLICK_RADIUS


# ------------------------------------------------------------------------------------------------------------------
# plan tokens (the enactor guard: ``live/loop.py _guard_verdict`` submits a guarded action only with a valid token)
# ------------------------------------------------------------------------------------------------------------------

#: id(action) -> (token, action): the action is held so its id is never reused while stamped (actions are frozen
#: slots dataclasses: no attribute can be added and no weak reference taken)
_TOKENS: dict[int, tuple[str, Any]] = {}


def _bare(items: Iterable[Any]) -> Iterator[Any]:
    for a in items:
        if isinstance(a, tuple) and len(a) == 2 and isinstance(a[0], int):
            yield a[1]
        else:
            yield a


def stamp(actions: Iterable[Any], token: str) -> tuple[Any, ...]:
    """Stamp each action (or the action of each ``(offset, action)``) with ``token``; returns the actions."""
    out = tuple(_bare(actions))
    for a in out:
        _TOKENS[id(a)] = (str(token), a)
    return out


def token_of(action: Any) -> str | None:
    hit = _TOKENS.get(id(action))
    if hit is None or hit[1] is not action:
        return None
    return hit[0]


def verify(action: Any, token: str) -> bool:
    """The action is this very object, stamped with ``token``."""
    t = token_of(action)
    return t is not None and t == str(token)


def clear_tokens(keep: str | None = None) -> None:
    """Drop every stamp, e.g. when a new decision supersedes the last; ``keep``: only the stamps of its owner (the
    token's part before ``@``: a plan player's ``plan<side>``), except those of ``keep`` itself."""
    own = None if keep is None else keep.split("@", 1)[0]
    for k in [k for k, (t, _) in _TOKENS.items() if keep is None or (t != keep and t.split("@", 1)[0] == own)]:
        del _TOKENS[k]


class _SinkLog:
    """``player.log`` for the owners that close it (``eval.players.Recorder``, ``live.run._close_player``)."""

    def __init__(self, sink: Any) -> None:
        self.sink = sink
        self.n_decisions = 0
        self._closed = False

    def close(self) -> None:
        """The log's ``summary`` row (the decision count), then the sink is closed. Idempotent."""
        if self._closed:
            return
        self._closed = True
        try:
            self.sink.write({"type": "summary", "decisions": int(self.n_decisions)})
        except Exception:  # noqa: BLE001 - a closed / failing sink: nothing more to write
            pass
        close = getattr(self.sink, "close", None)
        if callable(close):
            close()


class KillJob:
    """Live: one kill job at a time on a thread of its own, so the decider's thinks never wait for it: a search for
    a new kill (``PlanPlayer._kill``) or a found kill's re-check before its start (``react.kill_holds``), each on a
    copy of the think's state; its result is a tuple tagged ``"search"`` / ``"holds"``. The engine runs one fork at a time across threads
    (``cpp/full/fullsim.cpp`` ``g_engine_mx``, taken per chunk of at most 4096 ticks with the GIL released), so
    the job starts a fork only while :attr:`free` is set (``PlanPlayer.act`` clears it while it runs:
    ``react.run`` waits on it on the job's thread): a decision waits at most for the job's fork in flight. Counts:
    jobs started, finished, kills re-checked and passed / failed, jobs failed."""

    def __init__(self) -> None:
        import threading

        self.free = threading.Event()
        self.free.set()
        self.thread: Any = None
        self.out: tuple | None = None  # the finished job's tagged result, taken once
        self.stale = False  # a think since the job's start did not take the kill check (``PlanPlayer._think``)
        self.started = self.finished = self.passed = self.failed = self.errors = 0

    def busy(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    def take(self) -> tuple | None:
        out, self.out = self.out, None
        return out

    def start(self, fn: Callable[[], tuple]) -> None:
        import threading

        def go() -> None:
            R.gate(self.free)
            try:
                self.out = fn()
            except Exception:  # noqa: BLE001 - a failed search is no kill; counted
                self.errors += 1
            self.finished += 1

        self.started += 1
        self.stale = False
        self.thread = threading.Thread(target=go, name="PlanPlayer-kill", daemon=True)
        self.thread.start()

    def report(self) -> dict[str, int]:
        return {"started": self.started, "finished": self.finished, "passed": self.passed, "failed": self.failed,
                "errors": self.errors}


class PlanPlayer:
    """Module docstring; the ``Player`` protocol (``players/base.py``) plus the ``LivePlayer`` hooks
    (``bind_match``, ``warm_up``, ``act(obs, urgent=)``). ``towers``: our loadout; ``log_sink``: the decision log
    (``plan`` records); ``echo``: a line per change of the two lists; ``own_schedule`` False = live (actions are
    stamped for the loop's guard either way). ``params``: every number it decides by (``plan.Params``; None: the
    defaults), passed to every ``react`` / ``plan`` / ``danger`` call that reads one."""

    name = "plan"
    #: lives a harness added to the opponent to keep a recorded seat alive; the kill is judged without them
    his_extra_lives = 0

    def __init__(self, gd: Any = None, *, log_sink: Any = None, seed: int = 1,
                 echo: Callable[[str], None] | None = None, towers: Sequence[str] = (),
                 own_schedule: bool = True, params: P.Params | None = None,
                 plan: dict[str, Any] | None = None) -> None:
        self.pr = P.DEFAULT if params is None else params
        #: a plan file's content played instead of the map's plan file (``plan.load``'s ``doc``); None: the file
        self.plan_doc = plan
        self._fresh: list[str] = []  # the notes not yet in a ``plan`` record
        self.gd = gd
        self.log_sink = log_sink
        self.log = None  # eval.players.Recorder closes ``log`` when set, else the sink
        self.log_match_id: str | None = None
        self.seed = int(seed)
        self.echo = echo
        self.own_schedule = bool(own_schedule)
        #: ``eval.players.loadout`` reads ``cfg.towers`` (the harness's default loadout of this player)
        self.follow_loadout(towers)
        self.view: Any = None
        self.index: int | None = None
        self.info: Any = None
        #: live (:func:`make_plan_player`): the search for a new kill runs as a :class:`KillJob` beside the decider;
        #: None (every caller without the live loop): inline in the think
        self.kill_job: KillJob | None = None
        #: live: no defence fork is started this many wall seconds after a think began (``react.defend``'s
        #: deadline); None: every fork runs
        self.defend_s: float | None = None
        self._reset_match()
        self._new_match()

    def _reset_match(self) -> None:
        self.transaction: Any = None
        self.tx_cancel: str | None = None
        self.notes: list[str] = []
        self._collect_prev: dict[int, tuple[float, float]] = {}
        self._clicked: dict[int, int] = {}

    def bind_match(self, view: Any, index: int) -> None:
        """The fork base: ``view.state`` (a Match / Rollout in the harness, the loop's importer fork live)."""
        self.view = view
        self.index = int(index)

    def follow_loadout(self, towers: Sequence[str]) -> None:
        """Our towers: those of ``towers`` (the match's loadout, the harness's ``loadout=map``) in the bot's
        loadout ``league.game.BOT_TOWERS`` (the lobby's slot the bot does not pick is never ours to place)."""
        from bloonsim.league.game import BOT_TOWERS

        self.cfg = SimpleNamespace(towers=tuple(t for t in towers if t in BOT_TOWERS))

    def _fork_state(self) -> Any:
        st = getattr(self.view, "state", None)
        if st is None:
            return None
        return st() if callable(st) else st

    def _bananas(self, obs: Any) -> list[Any]:
        from bloonsim.match.actions import CollectAt

        cols = getattr(getattr(obs, "my_board", None), "collectables", None) or ()
        seen: dict[int, tuple[float, float]] = {}
        clicks: list[tuple[float, float]] = []
        pr = self.pr
        for c in sorted(cols, key=lambda c: (c.expires_in, c.id)):
            seen[c.id] = (c.x, c.y)
            p = self._collect_prev.get(c.id)
            settled = p is not None and math.hypot(c.x - p[0], c.y - p[1]) <= pr.SETTLE_PX
            if not (settled or c.expires_in <= pr.EXPIRY_MARGIN_S):
                continue
            last = self._clicked.get(c.id)
            if last is not None and int(obs.tick) - last < pr.RECLICK_TICKS:
                continue
            self._clicked[c.id] = int(obs.tick)
            if any(math.hypot(c.x - x, c.y - y) <= pr.CLICK_RADIUS for x, y in clicks):
                continue
            clicks.append((c.x, c.y))
        self._collect_prev = seen
        self._clicked = {cid: t for cid, t in self._clicked.items() if cid in seen}
        return [CollectAt(x, y) for x, y in clicks]

    def _note(self, msg: str) -> None:
        """A note (a plan step dropped, a placement moved): kept for :meth:`report` and written in the next ``plan``
        record's ``notes``."""
        if len(self.notes) < 500:
            self.notes.append(msg)
        self._fresh.append(msg)

    def _new_match(self) -> None:
        self.steps: P.Plan | None = None  # loaded at the first call (the map side is the state's)
        self.dropped: set[int] = set()  # the plan steps the plan goes on without (refused, not playable)
        self.hush = -1  # the round our last sale was seen done on the board: no economy purchase in it
        self._no_eco: tuple | None = None  # what ``licensed`` last refused (:meth:`_economy`'s key)
        self._reserve: tuple | None = None  # (its inputs, its forks' memo) (:meth:`_defense_reserve`)
        self._farm_opt: tuple | None = None  # (its inputs, the farm steps) (:meth:`_farm_steps`)
        self._farm_no: set[tuple[float, float]] = set()  # farm spots the engine refused
        self.economy_words = ""  # the last economy choice in words (:attr:`queue`)
        self._round: dict = {}  # the round and both players' lives at its start (``react.round_lives``)
        self.opening: tuple[int, int] | None = None  # those lives, every lives budget's start (read in :meth:`act`)
        self._spot0: dict[int, tuple[float, float]] = {}  # a buy step's planned spot (its steps follow the issued one)
        # the buy steps refused -> the refused spots: issued next at the legal spot nearest clear of them all
        self._refused: dict[int, list[tuple[float, float]]] = {}
        self._placing: dict[tuple, int] = {}  # (tower, x, y) of a placement issued -> its buy step
        self._issued: dict[int, tuple[float, float]] = {}  # a buy step's issued spot until its tower is seen
        self._failed: dict[int, tuple[float, float]] = {}  # a buy step -> the spot of its last failed verify
        self._cleared: list[Any] = []  # the last actions a result matched (:meth:`enact_results`)
        self._refusals: dict[Any, tuple[int, int]] = {}  # plan step / action -> (refusals in a row, tick of the last)
        self._at = 0  # the tick of the last call
        self.queue: list[str] = []
        self.weighing: list[dict[str, Any]] = []
        self._kill_rows: list[dict[str, Any]] = []
        self._answer: list[Any] = []  # the last think's reaction answer (urgent live: ``tx_cancel``)
        self._final: dict[int, int] = {}  # id of a pending action -> the tick of its final result (the retry clock)
        # (action, tick, plan step, its mark: :meth:`_mark`) with no result yet
        self._pending: list[tuple[Any, int, int | None, Any]] = []
        self._of: dict[int, int] = {}  # id of an action of this call -> the plan step it plays
        self._stream: list[Any] = []  # the sends of a kill under way
        self._sales: list[Any] = []  # the sales of the kill under way not issued yet, the one with least in it first
        self._held: tuple | None = None  # live: the kill a :class:`KillJob` re-checks; its cash is held (:meth:`_spare`)
        self._kill_sent: set[int] = set()  # ids of the kill's sends and sales issued (an unsent one goes back)
        self._off_round = -1  # the round a kill was called off in: no new kill in it
        self._racing = False  # the kill under way is a desperation race (never called off)
        self._think_at = self._last_think = 0
        self._kept: tuple | None = None  # :meth:`_key` after the last think
        self._kill_seen: dict = {}  # what the last fork of each kill candidate found (``react.kill``)
        # the kill under way: (the tick its first send was accepted, None before; his lives at its start; its forecast)
        self._forecast: tuple | None = None
        self._sp: tuple | None = None  # (a state, its copy with the kill's cash taken out): :meth:`_spare`
        self._defend_memo: dict = {}  # live: where ``react.defend``'s deadline last cut each stage
        self._kill_at: int | None = None  # the tick of the start a kill waits for
        self.kill_checks = self.kill_forks = 0
        self.kill_triggers: dict[str, int] = {}  # the kill candidates forked, by the change that asked for it
        self._lives: int | None = None
        self._short = False  # the last think found the position not holding: no economy step until one holds
        self._floor = 0  # the lives the last think's fork loses that no purchase reduces (``react.unreduced``)
        self.slowest_think_s = 0.0
        self.kill_think_s = [0.0, 0.0]  # the slowest think with no kill fork, with one
        self._shown: Any = None
        self.n_thinks = self.reactions = self.kills = self.steps_played = 0
        self.thinks_pending = 0  # the thinks that ran with an action of ours on its way
        self._forks0 = R.FORKS[0]

    def reset(self, info: Any) -> None:
        self.info = info
        self._reset_match()
        self._new_match()
        if self.gd is None:
            from bloonsim.data.gamedata import load_game_data

            self.gd = load_game_data()
        if not self.cfg.towers and getattr(info, "my_towers", None):
            self.follow_loadout(info.my_towers)
        self.log = _SinkLog(self.log_sink) if self.log_sink is not None else None
        self._write({"type": "header", "schema": SCHEMA, "player": self.name,
                     "match": {"match_id": self.log_match_id, "side": getattr(info, "player", None),
                               "map": getattr(info, "map_name", None), "seed": self.seed}})

    def warm_up(self, obs: Any) -> None:
        pass

    def close(self) -> None:
        if self.log is not None:
            self.log.close()

    # ---- one call ----
    def act(self, obs: Any, urgent: bool = False) -> Sequence[Any]:
        """:meth:`_act`; live, a kill job starts no fork while it runs (:class:`KillJob`)."""
        j = self.kill_job
        if j is None:
            return self._act(obs, urgent)
        j.free.clear()
        try:
            return self._act(obs, urgent)
        finally:
            j.free.set()

    def _act(self, obs: Any, urgent: bool = False) -> Sequence[Any]:
        from bloonsim.decision_core.danger import in_danger, obs_deep_rbe

        self.transaction = self.tx_cancel = None
        out: list[Any] = self._bananas(obs)
        st = self._fork_state()
        if st is None or bool(getattr(obs, "match_over", False)):
            return out
        tick, me = int(obs.tick), int(getattr(obs, "player", self.index or 0))
        self._begin(obs, st, tick, me)
        lives = int(st.players[me].lives)
        leak, self._lives = self._lives is not None and lives < self._lives, lives
        if urgent or in_danger(obs_deep_rbe(obs, self.pr.REACT_PROGRESS), leak, self.pr.REACT_PROGRESS_RBE):
            self._think_at = min(self._think_at, self._last_think + self.pr.URGENT_TICKS)
        acts: list[Any] = []
        self._of = {}
        self._answer = []
        sp = self._spare(st, me)  # a kill under way: its cash is not the plan's or the economy's
        nx = P.next(self.steps, sp, me, self.gd, self.dropped)
        # a due defence step the cash covers is played before any think (with an action on its way it waits)
        thought = tick >= self._think_at and (nx is None or bool(self._pending))
        # nothing the last think depends on changed and PERIOD_TICKS have not passed: its verdict and rows stand
        fresh = thought and not (tick - self._last_think < self.pr.THINK_TICKS and self._key(st, me) == self._kept)
        if fresh:
            acts = self._think(st, me, tick)
            if self._spare(st, me) is not sp:  # a kill this think found holds its cash from here
                sp = self._spare(st, me)
                nx = P.next(self.steps, sp, me, self.gd, self.dropped)
        if not self._pending:  # a kill under way: plan steps and the economy from the cash beyond its own
            acts = acts or self._send(st, me) or (
                self._step(sp, me, tick, nx) if nx is not None else self._economy(sp, me, tick, thought))
        self._issue(st, me, tick, acts)
        if fresh:
            self._kept = self._key(st, me)
        self._show(st, me, tick, acts)
        return out + acts

    def _begin(self, obs: Any, st: Any, tick: int, me: int) -> None:
        """Every call's bookkeeping before a decision: the round's opening lives, the plan loaded (first call), the
        results of our actions (:meth:`enact_results`), the plan following the board (:meth:`_follow`,
        :meth:`_fit`), the actions on their way whose effect is seen dropped (a sale: the round is hushed)."""
        self._at = tick
        self.opening = R.round_lives(self._round, st)
        if self.steps is None:
            sd = st.sides[me]
            self.steps = P.load(str(sd.map_name), str(sd.map_side), self.plan_doc)
            self._note(f"plan {sd.map_name} {sd.map_side}: {len(self.steps.defence)} defence steps")
            # a step of a tower the match's loadout lacks (a lobby pick that did not take) is never playable
            off = [i for i, s in enumerate(self.steps.all) if s.tower and self.cfg.towers
                   and s.tower not in self.cfg.towers]
            if off:
                self.dropped.update(off)
                self._note(f"plan steps {off} dropped: their towers are not in the loadout {list(self.cfg.towers)}")
        self.enact_results(getattr(obs, "action_results", None) or ())
        self._follow(st, me)
        self._fit(st, me)
        # the retry clock of an action starts at its final result (:meth:`enact_results`); until then it stays pending
        landed = [x for x in self._pending if self._landed(st, me, x)]
        if any(type(x[0]).__name__ == "SellTower" for x in landed):  # a sale seen done: the round is hushed
            self.hush = P.clock(st)[0]
        self._pending = [x for x in self._pending if tick - self._final.get(id(x[0]), tick) <= self.pr.RETRY_TICKS
                         and not any(x is y for y in landed)]
        self._final = {k: v for k, v in self._final.items() if any(id(x[0]) == k for x in self._pending)}

    def _issue(self, st: Any, me: int, tick: int, acts: Sequence[Any]) -> None:
        """``acts`` issued now: stamped for the loop's guard, on their way (:attr:`_pending`, each with its mark and
        plan step); a reaction answer among them cancels a running plan transaction (``tx_cancel``)."""
        if acts:
            token = f"plan{me}@{tick}"  # the side in it: two players in one process keep their own stamps
            clear_tokens(keep=token)
            stamp(acts, token)
            for a in acts:  # an upgrade's mark counts the same upgrades on their way (two in one answer: 1, 2)
                m = self._mark(st, me, a)
                if m is not None and type(a).__name__ == "UpgradeTower":
                    m += sum(1 for x in self._pending if type(x[0]).__name__ == "UpgradeTower" and x[0] == a)
                self._pending.append((a, tick, self._of.get(id(a)), m))
                if type(a).__name__ == "PlaceTower" and self._of.get(id(a)) is not None:
                    self._placing[(a.tower, float(a.x), float(a.y))] = self._of[id(a)]
            if any(a is b for a in acts for b in self._answer):  # live: it cancels a running plan transaction
                self.tx_cancel = "reaction answer"

    def urgency_of(self, action: Any) -> dict[str, Any] | None:
        """The live loop's urgency tag of an action of the last call (``live.loop.LivePlayer.urgency_of``): urgent
        when it is the reaction's answer (:attr:`_answer`: a defence purchase, a power, a sale of ``react.defend``);
        plan steps, economy sends and kill sends: None (untagged: routine)."""
        return {"urgency": "urgent", "why": "react"} if any(action is a for a in self._answer) else None

    def _key(self, st: Any, me: int) -> tuple:
        """What a think depends on: our towers, their tiers, targeting and whether an ability of theirs is ready;
        the sends in our queue, on their way and whether a
        sent bloon is on our track; the round; how many answer prices of the last think the cash covers; the
        actions on their way; the powers the engine takes now; the kill stream."""
        from bloonsim.engine.abilities import ability_status
        from bloonsim.lab.answers import power_refused_now
        from bloonsim.league.game import BOT_POWERS

        sd, cash, b = st.sides[me], float(st.players[me].cash), st.sides[me].bloons
        n = int(b.n)
        return (tuple((i, t.type_name, tuple(t.upgrade_seq), getattr(t, "targeting", None),
                       any(left <= 0.0 for _s, left in ability_status(st, self.gd, t)))
                      for i, t in sorted(sd.towers.items())),
                tuple((w.bloonset or w.bloon, w.camo, w.regrow, w.queued_tick) for w in sd.spawner.send_queue),
                sum(m.kind == "sent_wave" and m.sender == 1 - me for m in st.network),
                bool(n and (b.sent[:n] & b.alive[:n]).any()), int(st.round.current or 0),
                sum(float(r["cost"]) <= cash + 1e-6 for r in self.weighing if r.get("cost") is not None),
                tuple(repr(x[0]) for x in self._pending), len(self._stream),
                tuple(power_refused_now(st, self.gd, me, p) is None for p in BOT_POWERS))

    def enact_results(self, results: Sequence[Any]) -> None:
        """Results of our actions (the harness's observation, the live enactor): they are no longer on their way (an
        accepted / ok one of :data:`LANDED_KINDS` stays pending until the state seen shows its effect,
        :meth:`_landed`, or :data:`RETRY_TICKS` after this result; a ``failed`` one is decided again at the next
        decision, except a plan step's placement whose verify failed before at the same spot: a refusal of the spot,
        below; an action with no result yet stays pending). A
        plan step the engine refuses for good (:data:`REFUSED_FOR_GOOD`) is dropped from the plan. A placement is
        issued only where the legality check passes (:meth:`_place`), so its refusal is a fault of that check: one
        note with the spot and the reason, the step stays the plan's open step and is issued next at the legal spot
        nearest its planned spot clear of every refused one (``nearest_legal``'s ``avoid``); the :data:`PLACE_TRIES`-th
        refusal drops it from the plan (a placement whose decision the loop forgot is matched to its step by
        :attr:`_placing`). A farm placement of the economy refused as ``invalid_placement``: its spot is dropped
        (:attr:`_farm_no`). Any other refusal: the action (a plan step's: the step) is issued again at once after its
        first refusal, after a second and each later one at most once per :data:`RETRY_TICKS` (:meth:`_wait`)."""
        from bloonsim.economy.sells import ECO_TOWERS

        for r in results:
            a = getattr(r, "action", None)
            # the action itself first; an equal one only for a result whose action is not one a result cleared
            # already (live, the enactor's result and its Observation copy carry the same action: one send, not two)
            j = next((i for i, x in enumerate(self._pending) if x[0] is a), None)
            if j is None and not any(a is y for y in self._cleared):
                j = next((i for i, x in enumerate(self._pending) if x[0] == a), None)
            place = type(a).__name__ == "PlaceTower"
            if j is None:
                # live: the loop forgets a decision whose transaction sent nothing (:meth:`not_enacted`) before its
                # result comes; a placement's result still counts for the buy step it was issued for
                i = self._placing.pop((a.tower, float(a.x), float(a.y)), None) if place else None
                if i is None or getattr(r, "status", "") == "ok" or bool(getattr(r, "accepted", False)):
                    continue
                self._pending.append((a, self._at, i, None))
                j = len(self._pending) - 1
            self._cleared = (self._cleared + [self._pending[j][0]])[-64:]
            i = self._pending[j][2]
            k = a if i is None else i
            if bool(getattr(r, "accepted", False)) or getattr(r, "status", "") == "ok":
                self._refusals.pop(k, None)
                fc = self._forecast  # the kill's first send accepted: its forecast's clock starts
                if fc is not None and fc[0] is None and type(a).__name__ == "SendBloons" \
                        and id(self._pending[j][0]) in self._kill_sent:
                    self._forecast = (self._at, *fc[1:])
            # live, a ``failed`` result also comes as the Observation's ``action_results`` copy (``live.actuate
            # ScreenActuator._result``): accepted False with no RejectReason (the engine always names its refusal)
            unverified = getattr(r, "accepted", None) is False and getattr(r, "reason", "") is None
            if type(a).__name__ in LANDED_KINDS and (bool(getattr(r, "accepted", False))
                                                     or getattr(r, "status", "") == "ok"):
                # pending until the state seen shows it (:meth:`_landed`) or RETRY_TICKS after this final result
                self._final.setdefault(id(self._pending[j][0]), self._at)
                continue
            x = self._pending.pop(j)[0]
            if unverified or getattr(r, "status", "") == "failed":
                # live: its effect not seen in the verification bound: lost, decided again; not a refusal. A plan
                # step's placement failed a second time at the same spot: the game refuses the spot
                if i is None or type(a).__name__ != "PlaceTower" or self._failed.get(i) != (a.x, a.y):
                    if i is not None and type(a).__name__ == "PlaceTower":
                        self._failed[i] = (a.x, a.y)
                    continue
                why = "invalid_placement"
            else:
                # the engine's RejectReason; a live ``enact.ActionResult``: the enactor's game-rule check's, in its
                # detail
                why = str(getattr(getattr(r, "reason", None), "value", None) or (getattr(r, "detail", None) or {})
                          .get("rejected") or "")
            if getattr(r, "accepted", None) is False or getattr(r, "status", "") == "refused":
                self._refusals[k] = (self._refusals.get(k, (0, 0))[0] + 1, self._at)
                if id(x) in self._kill_sent and type(x).__name__ == "SendBloons":  # a send of the kill under way
                    if why in REFUSED_FOR_GOOD:  # never taken: the kill ends
                        self._stream, self._sales = [], []
                        self._kill_sent.clear()
                    else:  # back to the front of its stream: sent again once the cash for it is in hand
                        self._stream.insert(0, x)
            if i is not None and why == "invalid_placement":
                self._issued.pop(i, None)
                at = f"{getattr(a, 'x', None)},{getattr(a, 'y', None)}"
                spots = self._refused.setdefault(i, [])
                spots.append((float(a.x), float(a.y)))
                if len(spots) < PLACE_TRIES:
                    self._note(f"plan step {i} ({P.words(self.steps, i)}) refused at {at}: {why}; the legality "
                               f"check passed it; issued next at the legal spot nearest it clear of {spots}")
                else:
                    self.dropped.add(i)
                    self._note(f"plan step {i} ({P.words(self.steps, i)}) refused {len(spots)} times, last at {at}: "
                               f"{why}; the plan goes on without it")
            elif i is not None and why in REFUSED_FOR_GOOD:
                self.dropped.add(i)
                self._note(f"plan step {i} ({P.words(self.steps, i)}) refused: {why}; the plan goes on without it")
            elif place and why == "invalid_placement" and a.tower in ECO_TOWERS:  # an economy farm's spot: dropped
                self._farm_no.add((float(a.x), float(a.y)))
                self._note(f"farm spot {a.x:.0f},{a.y:.0f} refused: {why}; dropped")

    def not_enacted(self, token: str, actions: Sequence[Any] | None = None) -> list[str]:
        """The live loop did not send our actions stamped ``token`` (``actions``: only these; the loop's transaction
        held behind a running one, or ended with them unsent): they are no longer pending, so the next call decides
        again; the sends of the kill under way go back to the front of its stream (none once it has ended). Returns the actions undone (words)."""
        out = [x for x in self._pending if str(token).rsplit("@", 1)[-1] == str(x[1])
               and (actions is None or any(x[0] is a for a in actions))]
        self._pending = [x for x in self._pending if not any(x is y for y in out)]
        back = [x[0] for x in out if id(x[0]) in self._kill_sent]  # the kill's own sends and sales only
        self._stream[:0] = [a for a in back if type(a).__name__ != "SellTower"]
        self._sales[:0] = [a for a in back if type(a).__name__ == "SellTower"]
        if out:
            self._note(f"{len(out)} actions of {token} not sent by the loop: decided again")
        return [repr(x[0]) for x in out]

    @staticmethod
    def _mark(st: Any, me: int, a: Any) -> Any:
        """What :meth:`_landed` compares on the board, read when ``a`` is issued: an upgrade's tier count on its path,
        a power's uses; else None."""
        name = type(a).__name__
        if name == "UpgradeTower":
            t = st.sides[me].towers.get(int(a.tower_id))
            return None if t is None else tuple(t.upgrade_seq).count(int(a.path))
        if name == "ActivatePower":
            return next((int(p.uses) for p in st.players[me].powers if str(p.power) == str(a.power)), None)
        return None

    def _landed(self, st: Any, me: int, x: tuple) -> bool:
        """Whether pending action ``x``'s effect is on the board already (its result not seen yet): a tower of the
        placement's type within :data:`MOVED_PX` of its spot; the upgrade's tier above its mark; the sold tower
        gone; the power's uses changed. A send is never read as landed (its result clears it)."""
        a, mark, name, tw = x[0], x[3], type(x[0]).__name__, st.sides[me].towers
        if name == "PlaceTower":
            return any(t.type_name == a.tower and math.dist((float(t.x), float(t.y)), (float(a.x), float(a.y)))
                       <= self.pr.MOVED_PX for t in tw.values())
        if name == "UpgradeTower":
            t = tw.get(int(a.tower_id))
            return t is not None and mark is not None and tuple(t.upgrade_seq).count(int(a.path)) > mark
        if name == "SellTower":
            return int(a.tower_id) not in tw
        return name == "ActivatePower" and mark != PlanPlayer._mark(st, me, a)

    def not_run(self, token: str, actions: Sequence[Any]) -> list[str]:
        return self.not_enacted(token, actions)

    # ---- the plan ----
    def _step(self, st: Any, me: int, tick: int, nx: tuple) -> list[Any]:
        """The due plan step ``plan.next`` plays now (``nx``), a placement at :meth:`_place`'s spot (none legal: the
        step is dropped)."""
        if self._wait(nx[0], tick):
            return []
        i, acts = nx
        if self.steps.all[i].kind == "buy":
            a = self._place(st, me, i)
            if a is None:
                self.dropped.add(i)
                self._note(f"plan step {i} ({P.words(self.steps, i)}) has no legal spot; the plan goes on without it")
                return []
            acts = (a,)
            self._issued[i] = self._respot(i, (float(a.x), float(a.y)))  # the tower's later steps follow it
        self.steps_played += 1
        self._of = {id(a): i for a in acts}
        return list(acts)

    def _economy(self, st: Any, me: int, tick: int, thought: bool) -> list[Any]:
        """The economy purchase of this call: :meth:`_choose_eco_action`'s, made by the one rule of an
        economy purchase (``react.money_step``: after a think that bought nothing and found the position holding;
        ``react.licensed``: its fork within the life budget). A refusal of ``licensed`` is not asked again while
        what the think depends on (:meth:`_key`), our lives and the purchase's first action are the same. The
        readiness purchase (``react.reserve``'s second term, the promote, priced on the board now) in its place while
        our cash pays it now or within two payouts of our income (the farm step's hold): bought from cash, by
        ``money_step`` alone and in the round of a sale too (it is defence: no ``licensed`` fork); further off (or
        no longer priced on this board), the economy goes on with no reserve held for it."""
        from bloonsim.decision_core.map_spots import FARM
        from bloonsim.economy.ledger import farm_rate
        from bloonsim.lab.answers import price_actions

        reserve, promote = self._defense_reserve(st, me)
        cash, income = float(st.players[me].cash), float(st.players[me].income)
        if promote is not None:
            farms = [(FARM, tuple(t.upgrade_seq).count(0), tuple(t.upgrade_seq).count(1))
                     for t in st.sides[me].towers.values()
                     if getattr(t, "kind", "tower") == "tower" and t.type_name == FARM]
            rt = max(60.0, float(P._length(self.gd, max(1, P.clock(st)[0]))))
            rate_6s = income + (self.pr.FARM_COLLECT * float(farm_rate(self.gd, farms)) * (360.0 / rt) if farms else 0.0)
            # Proactive R11+ promote lookahead when opponent floats >= $3,000 rush cash or non-standard Bloon power
            rnd_now = P.clock(st)[0]
            opp_cash = float(st.players[1 - me].cash)
            opp_bp = R.bloon_boost(st, self.gd, 1 - me)
            payouts = 3 if rnd_now >= 11 and (opp_cash >= 3000.0 or (opp_bp is not None and not opp_bp.endswith("Boost"))) else 2
            budget = cash + payouts * rate_6s + 1e-6
            acts_p = promote[0]
            c = price_actions(st, me, self.gd, acts_p)
            if len(acts_p) > 1 and (c is None or c > cash + 1e-6):
                c0 = price_actions(st, me, self.gd, acts_p[:1])
                if c0 is not None and c0 <= budget:
                    acts_p, c = acts_p[:1], c0
            promote, reserve = (None, 0.0) if c is None or c > budget else ((acts_p, c), reserve)
        if promote is not None:
            self.economy_words = f"readiness purchase {promote[0][0]} ${promote[1]:,.0f}"
        acts = self._choose_eco_action(st, me, reserve) if promote is None else \
            promote[0] if promote[1] <= cash + 1e-6 else ()
        if not acts:
            return []
        key = (self._key(st, me), int(st.players[me].lives), repr(acts[0]))
        if key == self._no_eco:
            return []

        def ok() -> bool:
            if promote is not None:
                return True
            v = R.licensed(st, me, self.gd, acts, self.steps, self.dropped, opening=self.opening, pr=self.pr,
                           floor=self._floor)
            self._no_eco = None if v else key
            return v
        # a kill the think run here found holds cash this choice was made without (:meth:`_spare`): it waits
        ans = R.money_step(thought, lambda: self._short or (promote is None and P.clock(st)[0] == self.hush)
                           or self._spare(st, me) is not st, lambda: self._think(st, me, tick), ok)
        return list(acts) if ans is None else ans

    def _choose_eco_action(self, st: Any, me: int, reserve: float) -> tuple:
        """The economy actions of shortest payback now; ():
        none. Payback ``T`` = cost / cash a second it adds: an eco send (:func:`~.plan.eco_set`) its income change
        over the income period; a farm step (:meth:`_farm_steps`) the best prefix of its upgrade chain.
        Every move with a positive gain is a candidate, ranked by payback: this is called only while the last think
        found the position holding (``react.money_step``), so no end of the match is in sight. The surplus is the
        cash above ``reserve`` (:meth:`_economy`'s: :meth:`_defense_reserve`'s, the defence money his rush needs
        less what our farms sell for, 0 when it is a promote out of reach); for a farm step ``n`` is the
        payouts until the surplus covers it. The farm steps that pay back sooner than the send, shortest first: the
        first the surplus covers is bought, unless one before it has ``n`` 1 or 2 (nothing: the cash is held for
        that one); else as many sends as the surplus pays and the queue takes; else the farm step of shortest
        payback the surplus covers."""
        from bloonsim.match.actions import SendBloons
        from bloonsim.match.sends import quote

        gd, pl, inf = self.gd, st.players[me], math.inf
        cash, income, tau = float(pl.cash), float(pl.income), float(gd.rules.give_cash_timer)
        opts = list(self._farm_steps(st, me))
        name = P.eco_set(st, me, gd) if P._room(st, me) > 0 else None
        q = None if name is None else quote(st, gd, me, name, False, False)
        cs = inf if q is None or not q.unlocked or float(q.income_change) <= 0 else float(q.cost)
        ts = inf if cs == inf else tau * cs / float(q.income_change)
        if cash + 1e-6 < min([c for _t, _a, c in opts] + [cs]):
            return ()
        surplus = cash - reserve
        out, what = None, "nothing"
        for t, a, c in opts:
            if t >= ts:
                break
            n = 0 if c <= surplus + 1e-6 else math.ceil((c - surplus) / income) if income > 0 else inf
            if n == 0:
                out, what = a, f"farm step {a[0]}"
                break
            if n <= 2:
                out, what = (), f"cash held for farm step {a[0]}"
                break
        k = 0 if cs == inf else min(P._room(st, me), int((surplus + 1e-6) // cs))
        if out is None and k > 0:
            out, what = tuple(SendBloons(name) for _ in range(k)), f"eco {name}"
        if out is None:
            out = next((a for _t, a, c in opts if c <= surplus + 1e-6), ())
            what = f"farm step {out[0]}" if out else what
        self.economy_words = f"{what} (reserve {cash - surplus:,.0f}, eco payback {ts:.0f} s" + (
            f", farm step payback {opts[0][0]:.0f} s)" if opts else ")")
        return out

    def _farm_steps(self, st: Any, me: int) -> list[tuple[float, tuple, float]]:
        """(payback seconds, actions, cost) of each farm step, shortest payback first: a new farm at the first spot
        of ``map_spots.spots`` that ``placement.legal`` passes and the engine has not refused, and the next tier of
        each standing farm. A step is ranked by the best prefix of its tower's upgrade chain (path 1 to its last
        tier, then path 2 while the game's tier combinations allow): sum of prices / sum of ``FARM_COLLECT`` x the
        bananas a round each adds over the round's length (``plan._length``). Kept until our towers or the round
        change."""
        from bloonsim.decision_core.map_spots import FARM, spots
        from bloonsim.economy.ledger import farm_rate
        from bloonsim.lab.answers import NEW_TOWER, price_actions
        from bloonsim.maps_ai.placement import legal
        from bloonsim.match.actions import PlaceTower, UpgradeTower

        gd, sd, rnd = self.gd, st.sides[me], max(1, P.clock(st)[0])
        key = (tuple((i, t.type_name, tuple(t.upgrade_seq)) for i, t in sorted(sd.towers.items())), rnd,
               len(self._farm_no))
        if self._farm_opt is not None and self._farm_opt[0] == key:
            return self._farm_opt[1]
        td, per_s = gd.towers[FARM], self.pr.FARM_COLLECT / (P._length(gd, rnd) / 60.0)
        rows = [(int(t.id), tuple(t.upgrade_seq).count(0), tuple(t.upgrade_seq).count(1), ())
                for t in sd.towers.values() if getattr(t, "kind", "tower") == "tower" and t.type_name == FARM]
        q = next((q for q in spots(gd, sd).farms if q not in self._farm_no and legal(sd, gd, FARM, *q)), None)
        rows += [] if q is None else [(NEW_TOWER, 0, 0, (PlaceTower(FARM, float(q[0]), float(q[1])),))]
        out = []
        for tid, a, b, first in rows:
            acts, tiers = list(first), [(a, b)]
            while (a + 1, b) in td.legal_combos:
                a += 1
                acts, tiers = acts + [UpgradeTower(tid, 0)], tiers + [(a, b)]
            while (a, b + 1) in td.legal_combos:
                b += 1
                acts, tiers = acts + [UpgradeTower(tid, 1)], tiers + [(a, b)]
            base = 0.0 if first else farm_rate(gd, [(FARM, *tiers[0])])
            ts = [c / g for k in range(1, len(acts) + 1) for c in [price_actions(st, me, gd, tuple(acts[:k]))]
                  for g in [(farm_rate(gd, [(FARM, *tiers[k - bool(first)])]) - base) * per_s] if c is not None and g > 0]
            if ts:
                out.append((min(ts), (acts[0],), float(price_actions(st, me, gd, tuple(acts[:1])))))
        self._farm_opt = (key, sorted(out, key=lambda o: o[0]))
        return self._farm_opt[1]

    def _defense_reserve(self, st: Any, me: int) -> tuple[float, tuple | None]:
        """(the cash kept for defence, the readiness purchase or None) (``react.reserve``), once a call; its answers
        and forks are kept (its ``memo``) while our towers and tiers, the plan steps dropped, whether a camo bloon is
        on our side (``react.answers``' camo tiers), the round and his farms are the same; a new memo keeps the last
        result found (the reserve with its promote: :meth:`_economy` prices the promote on the board now) until the
        check has run on the new board."""
        from bloonsim.loadout.loadouts import MANUAL_AIM_TOWERS

        key = (tuple((i, t.type_name, tuple(t.upgrade_seq)) for i, t in sorted(st.sides[me].towers.items())),
               len(self.dropped), R._camo(st.sides[me]), P.clock(st)[0],
               tuple(i for i, _v, _w in R._farm_sales(st, 1 - me, self.gd)))
        if self._reserve is None or self._reserve[0] != key:
            self._reserve = (key, {"last": (0.0, None) if self._reserve is None else self._reserve[1].get("last", (0.0, None))})
        memo = self._reserve[1]
        if memo.get("at") != (self._at, id(st)):
            towers = tuple(t for t in self.cfg.towers if t not in MANUAL_AIM_TOWERS)
            memo["at"], memo["call"] = (self._at, id(st)), R.reserve(st, me, self.gd, towers, self.steps, self.dropped,
                                                                     self.opening, self.pr, memo)
        return memo["call"]

    def _wait(self, k: Any, tick: int) -> bool:
        """Plan step / action ``k`` was refused twice or more in a row, the last less than :data:`RETRY_TICKS` ago."""
        n, t = self._refusals.get(k, (0, 0))
        return n >= 2 and tick - t < self.pr.RETRY_TICKS

    def _own(self, st: Any, me: int, a: Any) -> Any:
        """An answer's action as it is issued: a placement plays the plan step ``plan.claim`` gives it (a buy step
        at its spot goes out as that step's, :meth:`_place`: its offset; a tower of a type the defence list still
        has open as a placement closes that step at its own spot); :attr:`_issued`: the tower is followed; its
        result is the step's. Any other action as it is."""
        plan, i = P.claim(self.steps, st, me, a, self.dropped)
        if i is None:
            return a
        if math.dist(self.steps.all[i].spot, (float(a.x), float(a.y))) <= P.SPOT_PX:
            a = self._place(st, me, i) or a
        else:
            self.steps = plan
            self._spot0[i] = (float(a.x), float(a.y))
        self._issued[i] = self._respot(i, (float(a.x), float(a.y)))
        self._of[id(a)] = i
        return a

    def _respot(self, i: int, q: tuple[float, float]) -> tuple[float, float]:
        """Buy step ``i`` and its tower's later steps now have spot ``q`` (``plan.respot``); returns it."""
        self.steps = P.respot(self.steps, i, q)
        return q

    def _fit(self, st: Any, me: int) -> None:
        """A buy step not done whose spot a standing tower has made illegal moves to the legal spot nearest it
        (``plan.fit``, the rule of the forks too), so the answers and the plan place it there; a step whose
        placement is on its way is left."""
        old = self.steps.all
        self.steps, moved = P.fit(self.steps, st, me, self.gd, self.dropped, skip=self._issued)
        for i, q in moved:
            self._spot0[i] = q
            if math.dist(old[i].spot, q) >= 1.0:  # a move under 1 px is not noted
                self._note(f"plan step {i} ({P.words(self.steps, i)}): its spot is not legal on the board, moved "
                           f"to {q[0]:.0f},{q[1]:.0f}")

    def _follow(self, st: Any, me: int) -> None:
        """An issued placement whose tower stands elsewhere (the live enactor moves a spot that lacks room): the
        plan follows the position the game reports, the tower of the step's type nearest the issued spot within
        :data:`MOVED_PX` that is no other step's."""
        import math

        for i, q in list(self._issued.items()):
            s = self.steps.all[i]
            if P.tower_at(st, me, s.tower, q) is None:
                spots = [x.spot for x in self.steps.all if x.kind == "buy" and x.tower == s.tower and x is not s]
                near = [(math.dist((float(t.x), float(t.y)), q), float(t.x), float(t.y))
                        for t in st.sides[me].towers.values() if t.type_name == s.tower
                        and not any(math.dist((float(t.x), float(t.y)), p) <= P.SPOT_PX for p in spots)]
                d, x, y = min(near, default=(math.inf, 0.0, 0.0))
                if d > self.pr.MOVED_PX:
                    continue  # not placed yet
                self._respot(i, (x, y))
                self._note(f"plan step {i} ({P.words(self.steps, i)}): the tower stands at {x:.0f},{y:.0f}, "
                           f"issued at {q[0]:.0f},{q[1]:.0f}")
            del self._issued[i]

    def _place(self, st: Any, me: int, i: int) -> Any:
        """Buy step ``i``'s placement, at a spot the engine's legality check passes (``maps_ai.placement.legal``): its
        planned spot plus a random offset of at most :data:`JITTER_PX` each axis (a step in :attr:`_refused`: the
        legal spot nearest the planned one clear of the refused spot), inside the field (the generator
        seeded by the map side and the step, so a game replays the same). The offset is taken only where every
        other buy step of the plan not done whose spot is legal now stays legal with this tower there; else half
        of it, else none. Where none of those is legal, the legal spot nearest the planned one
        (``nearest_legal``). None: no legal spot."""
        import math
        import random

        from bloonsim import constants as C
        from bloonsim.data.mask import footprints_overlap
        from bloonsim.engine.placement import footprint_of
        from bloonsim.engine.targeting import field_origin
        from bloonsim.maps_ai.placement import legal, nearest_legal
        from bloonsim.match.actions import PlaceTower

        s, sd, gd = self.steps.all[i], st.sides[me], self.gd
        x, y = self._spot0.setdefault(i, s.spot)
        if i in self._refused:
            q = nearest_legal(sd, gd, str(s.tower), x, y, avoid=tuple((str(s.tower), p) for p in self._refused[i]))
            return None if q is None else PlaceTower(str(s.tower), *q)
        rng = random.Random(f"{sd.map_name}/{sd.map_side}/{i}")
        j = self.pr.JITTER_PX
        dx, dy = rng.uniform(-j, j), rng.uniform(-j, j)
        fp, origin = footprint_of(gd, str(s.tower)), field_origin(sd)
        later = [(footprint_of(gd, str(v.tower)), v.spot) for j, v in enumerate(self.steps.all)
                 if v.kind == "buy" and j != i and math.dist(v.spot, s.spot) > P.SPOT_PX
                 and not P.done(self.steps, j, st, me, self.dropped) and legal(sd, gd, str(v.tower), *v.spot)]
        for k in (1.0, 0.5, 0.0):
            q = (min(max(x + k * dx, 0.0), C.SIDE_WIDTH - 1.0), min(max(y + k * dy, 0.0), C.SIDE_HEIGHT - 1.0))
            if legal(sd, gd, str(s.tower), *q) and not any(footprints_overlap(f, p, fp, q, origin) for f, p in later):
                return PlaceTower(str(s.tower), *q)
        q = nearest_legal(sd, gd, str(s.tower), x, y)
        return None if q is None else PlaceTower(str(s.tower), *q)

    # ---- the triggers and their reactions ----
    def _spare(self, st: Any, me: int) -> Any:
        """``st`` with the cash the kill under way still takes taken out (its sends' price less what its sales not
        issued yet pay, at least 0 left), and in the same way that of a kill in re-check (:attr:`_held`); ``st``
        itself with neither or when it is that copy already. One copy per state, tick, cash and kill left
        (:attr:`_sp`)."""
        sales, stream = (self._sales, self._stream) if self._stream or self._held is None else self._held[:2]
        if not stream or self._sp is not None and st is self._sp[1]:
            return st
        key = (id(st), int(st.tick), float(st.players[me].cash), len(stream), len(sales), id(stream))
        if self._sp is not None and self._sp[0] == key:
            return self._sp[1]
        from bloonsim.match.snapshot import clone_state

        gd = self.gd
        c = P.cost([a for a in stream if type(a).__name__ == "SendBloons"] or stream, st, me, gd)
        tw = st.sides[me].towers  # the kill's sales not issued yet pay their share of it
        owed = sum(R._sale(tw[int(a.tower_id)], st, me, gd) for a in sales if int(a.tower_id) in tw)
        sp = clone_state(st)
        sp.players[me].cash = max(0.0, float(st.players[me].cash) + owed - (c if c < float("inf") else 0.0))
        self._sp = (key, sp)
        return sp

    def _think(self, st: Any, me: int, tick: int) -> list[Any]:
        import time

        t0 = time.perf_counter()
        from bloonsim.loadout.loadouts import MANUAL_AIM_TOWERS

        # the match's loadout as the game reports it (live: the trace's; a lobby whose pick did not take gives other
        # towers), without the manual-aim ones (the live bot cannot aim them)
        gd, towers, rows = self.gd, tuple(t for t in self.cfg.towers if t not in MANUAL_AIM_TOWERS), []
        self.n_thinks += 1
        self._last_think = tick
        off: list = []
        # each call's actions land one after another (``react.landing``), from the tick they were issued at
        pend = [y for at in dict.fromkeys(x[1] for x in self._pending)
                for y in R.landing([x[0] for x in self._pending if x[1] == at], at)]
        his = R._his(st, me, self.his_extra_lives)
        if self._stream and his <= 0:
            self._stream, self._sales = [], []  # he is dead: the kill has succeeded
            self._kill_sent.clear()  # its sends the loop did not send stay unsent (``not_enacted``)
            off = [{"kind": "answer", "what": "the kill has succeeded: his lives are 0", "state": "taken"}]
        fc, sd = self._forecast, st.sides[1 - me]
        b = sd.bloons  # a bloon we sent on his track, in his queue or on its way to him: its damage is still to come
        coming = bool((b.sent[:int(b.n)] & b.alive[:int(b.n)]).any()) or bool(sd.spawner.send_queue) or any(
            m.kind == "sent_wave" and m.sender == me for m in st.network)
        if self._stream and fc is not None and fc[0] is not None and not coming \
                and R.behind(fc[2], tick - fc[0], fc[1] - his):
            # behind its forecast (its clock from its first send's acceptance), none of its bloons left to do damage:
            # called off, its candidate failed on his board as it is now
            self._kill_seen[fc[2][0]] = R.failed(st, me, gd, fc[2][1], self.his_extra_lives, self.pr)
            self._stream, self._sales, self._forecast = [], [], None
            self._kill_sent.clear()
            off = [{"kind": "answer", "what": f"the kill is called off: {tick - fc[0]} ticks in he has lost "
                    f"{fc[1] - his} lives, its fork had him lose more than twice that by then", "state": "taken"}]
        # the cash the kill's sends still take is not the defence's; a kill in re-check holds none from it
        spare = self._spare(st, me) if self._stream else st
        self.thinks_pending += bool(self._pending)

        def defend(s: Any) -> Any:
            # the defence the round's bloons to the next round's end need, bought before they come
            return R.defend(s, me, gd, towers, self.steps, self.dropped, rows, pending=pend, memo=self._defend_memo,
                            deadline=None if self.defend_s is None else t0 + self.defend_s, opening=self.opening,
                            hold=R.next_end(st, gd, self.pr), pr=self.pr)

        ans = defend(spare)
        lost, lives = (rows[0]["lost"] if rows else 0), int(st.players[me].lives)
        self._racing = self._racing and bool(self._stream)
        if self._stream and lost >= lives and not self._racing:  # what is on our side kills us: the kill's cash goes to the answer
            self._stream, self._sales, self._off_round = [], [], P.clock(st)[0]  # no new kill this round
            self._kill_sent.clear()  # its sends the loop did not send stay unsent (``not_enacted``)
            rows.clear()
            ans = defend(st)
            off = [{"kind": "answer", "what": f"the kill is called off: what is on our side takes {lost} of our "
                    f"{lives} lives", "state": "taken"}]
        rows += off
        # no economy step until a think finds the position holding, or losing only what no purchase reduces (the
        # economy's fork may lose as much: ``_floor``)
        self._short, self._floor = not R.held(rows), R.unreduced(rows)
        acts = [self._own(st, me, a) for a in ans.actions if all(a != x[0] for x in self._pending)] \
            if ans is not None else []
        held = [a for a in acts if self._wait(self._of.get(id(a), a), tick)]  # refused again and again: it waits
        for a in held:
            self._issued.pop(self._of.pop(id(a), None), None)
        acts = [a for a in acts if not any(a is b for b in held)]
        # the reaction's answer: urgent live (:meth:`act`, ``tx_cancel``)
        self._answer = list(acts) if ans is not None else []
        self._kill_rows = []
        f0 = self.kill_forks
        # the desperation race: no emergency bundle holds and the best line found dies (``react.defend``'s row),
        # no kill under way; inline (live too), its kill never called off
        race = not self._stream and any(r.get("state") == "no bundle holds" and r.get("dead") for r in rows)
        k = None
        if race:
            f1, ks = R.forks_here(), st
            if pend:  # the cash our actions on their way take is not the race's
                from bloonsim.match.snapshot import clone_state

                ks = clone_state(st)
                ks.players[me].cash = max(0.0, float(st.players[me].cash) - R.owed(pend, st, me, gd))
            k = R.kill(ks, me, gd, tuple(st.config.loadouts[1 - me].towers), self._kill_rows, {},
                       self.his_extra_lives, False, None, self.opening, self.pr, race=True,
                       deadline=None if self.defend_s is None else t0 + self.defend_s)  # the think's own deadline
            self.kill_forks += R.forks_here() - f1
            self._racing = k is not None
        # our side holds as it is or loses only what no purchase reduces (``react.held``), no kill called off in this
        # think or this round, none under way
        if not race and R.held(rows) and not off and not self._stream and not self._pending \
                and P.clock(st)[0] != self._off_round:
            k = self._kill(st, me, tick, self._kill_rows) if self.kill_job is None else self._kill_live(st, me, tick)
        elif self.kill_job is not None:  # this think left the position a kill job's re-check is of: not taken
            self.kill_job.stale, self._held = True, None  # and its cash is no longer held
        if k is not None:
            self.kills += 1
            self._sales, self._stream = list(k[0]), list(k[1])  # each sale only when a send needs it (_send)
            # its clock starts when its first send is accepted (:meth:`enact_results`)
            self._forecast = None if k[3] is None else (None, R._his(st, me, self.his_extra_lives), k[3])
            # the plan goes on without the steps of the towers the kill sells
            gone = {int(a.tower_id) for a in k[0]}
            self.dropped.update(i for i, s in enumerate(self.steps.all)
                                if getattr(P.tower_at(st, me, s.tower, s.spot), "id", None) in gone)
            self._note(f"t{tick}: {'race ' * race}kill started: {len(k[1])} actions, {len(k[0])} sales, our lives "
                       f"{int(st.players[me].lives)}, his {R._his(st, me, self.his_extra_lives)}")
            acts = self._send(st, me)
            self._answer = []  # the kill's sends and sales are not the reaction's answer
        self.reactions += bool(acts)
        self.weighing = rows + self._kill_rows
        # the next think once the answer's last action has landed (``react.landing``)
        self._think_at = max(t for _a, t in R.landing(acts, tick)) + 6 if acts else tick + self.pr.THINK_TICKS
        dt = time.perf_counter() - t0
        self.slowest_think_s = max(self.slowest_think_s, dt)
        k = self.kill_forks > f0  # slowest think that forked for a kill, and slowest that did not
        self.kill_think_s[k] = max(self.kill_think_s[k], round(dt, 3))
        return acts

    def _kill(self, st: Any, me: int, tick: int, rows: list) -> tuple | None:
        """The kill check of this think: (our sales, the stream) of a guaranteed kill (``react.kill``; its rows in
        ``rows``). A candidate is forked only when what its last fork found (:attr:`_kill_seen`) can have changed
        (``react._open``), so most thinks fork nothing. When the stream does the damage only started later (the
        check's wait), every candidate is forked again at that tick."""
        due = self._kill_at is not None and tick >= self._kill_at
        if due:
            self._kill_at = None
            self._kill_seen.clear()
        f0 = R.forks_here()
        k = R.kill(st, me, self.gd, tuple(st.config.loadouts[1 - me].towers), rows, self._kill_seen,
                   self.his_extra_lives, not due, self.kill_triggers, self.opening, self.pr)
        self.kill_checks += R.forks_here() > f0
        self.kill_forks += R.forks_here() - f0
        if k is not None and k[2]:
            self._kill_at = tick + k[2]
            return None
        return k

    def _kill_live(self, st: Any, me: int, tick: int) -> tuple | None:
        """Live, the kill check of this think without its search or re-check: a finished :class:`KillJob` search's
        kill (its rows shown) is re-checked by ``react.kill_holds`` on a copy of this state on the job's thread, and
        started at the think that takes a passing re-check, when our lives are not below those of its copy; while the
        re-check runs its cash is held from the plan steps and the economy (:attr:`_held`, :meth:`_spare`), until its
        result is taken or a think leaves its position. Then, with no job running and no kill taken, a search is
        started on a copy of this state (:meth:`_kill`, its own rows)."""
        from bloonsim.match.snapshot import clone_state

        j, k = self.kill_job, None
        out = None if j.busy() else j.take()
        if out is not None and out[0] == "search":
            r, self._kill_rows = out[1], out[2]
            if r is not None:  # its cash is held while the re-check runs: no economy purchase takes it (:meth:`_spare`)
                self._held = r
                snap, his = clone_state(st), tuple(st.config.loadouts[1 - me].towers)
                j.start(lambda: ("holds", r, R.kill_holds(snap, me, self.gd, his, r[0], r[1], self.his_extra_lives,
                                                          self.pr, self.opening), int(snap.players[me].lives)))
                return None
        elif out is not None and out[0] == "holds":
            self._held = None
            j.passed += bool(out[2])
            j.failed += not out[2]
            # a re-check of a state before a life of ours was lost, or of a position a think since left, does not
            # start it
            k = out[1] if out[2] and int(st.players[me].lives) >= out[3] and not j.stale else None
            why = "fails" if not out[2] else "passes, not taken: a think since left its position" if j.stale else \
                "passes, not taken: our lives fell since" if k is None else "passes: started"
            self._kill_rows = [{"kind": "answer", "what": f"the kill found ({len(out[1][1])} actions)", "cost": 0.0,
                                "lost": 0, "state": f"re-checked: {why}"}]
        if k is None and not j.busy():
            snap, rows, self._held = clone_state(st), [], None  # no re-check runs (one that failed to run included)
            j.start(lambda: ("search", self._kill(snap, me, tick, rows), rows))
        return k

    def _send(self, st: Any, me: int) -> list[Any]:
        """The next sends of the kill under way: as many as his queue takes and the cash in hand pays (our cash
        less what our actions on their way take); Bloon Boost once every send before it is out and accepted (a send
        the game refuses goes back to the stream, :meth:`enact_results`); and, when the cash left does not pay the
        stream's next send, the kill's next sale (the one with least in it first), one a call, put first (the live
        transaction runs a send after the step before it, so the sale's cash is there for the sends), only when the
        cash left and what the engine pays for each of the kill's towers still to sell cover the sends left."""
        from bloonsim.constants import SEND_QUEUE_SIZE

        gd, room = self.gd, SEND_QUEUE_SIZE - len(st.sides[1 - me].spawner.send_queue)
        cash = float(st.players[me].cash) - R.owed([x[:2] for x in self._pending], st, me, gd)
        sent = any(id(x[0]) in self._kill_sent and type(x[0]).__name__ == "SendBloons" for x in self._pending)
        out: list[Any] = []
        while self._stream and (room > 0 or type(self._stream[0]).__name__ != "SendBloons"):
            send = type(self._stream[0]).__name__ == "SendBloons"
            c = P.cost(self._stream[:1], st, me, gd) if send else 0.0
            if c > cash + 1e-6 or not send and (sent or out):
                break
            cash -= c
            room -= send
            out.append(self._stream.pop(0))
        sends = [a for a in self._stream if type(a).__name__ == "SendBloons"]
        tw = st.sides[me].towers
        worth = sum(R._sale(tw[int(a.tower_id)], st, me, gd) for a in self._sales if int(a.tower_id) in tw)
        if self._sales and sends and P.cost(sends[:1], st, me, gd) > cash + 1e-6 \
                and cash + worth + 1e-6 >= P.cost(sends, st, me, gd):
            out.insert(0, self._sales.pop(0))  # first: the live transaction runs the sends after it
        self._kill_sent.update(map(id, out))
        return out

    # ---- what it shows ----
    def _show(self, st: Any, me: int, tick: int, acts: Sequence[Any]) -> None:
        pl = self.steps or P.Plan()
        rnd = int(st.round.current or 0)
        self.queue = [f"economy: {self.economy_words or 'nothing yet'}"] + [
            f"defence: {P.words(pl, i)}" for i in P.open_steps(pl, st, me, self.dropped)[:QUEUE_N - 1]]
        words = [R.row_words(r) for r in self.weighing]
        if (self.queue, words) == self._shown and not acts and not self._fresh:
            return
        self._shown = (list(self.queue), words)
        notes, self._fresh = self._fresh, []
        pl = st.players
        # his lives without the lives a harness added (:attr:`his_extra_lives`): his real lives, below 0 once dead
        side = lambda p: {"cash": round(float(pl[p].cash), 1), "income": round(float(pl[p].income), 1),  # noqa: E731
                          "lives": int(pl[p].lives) - (self.his_extra_lives if p != me else 0)}
        # "think": the tick of the think whose rows these are (a record between thinks repeats them)
        self._write({"type": "plan", "schema": SCHEMA, "tick": tick, "round": rnd, "queue": list(self.queue),
                     "think": self._last_think, "weighing": words, "rows": self.weighing,
                     "acts": [repr(a) for a in acts], "notes": notes,
                     "state": {"tick": tick, "round": rnd, "me": side(me), "them": side(1 - me)}})
        if self.echo is not None:
            self.echo(f"t{tick} r{rnd} plan: " + " | ".join(self.queue[:3]))
            for w in words:
                self.echo(f"t{tick} r{rnd} weighing (think t{self._last_think}): {w}")

    def _write(self, rec: dict[str, Any]) -> None:
        if self.log_sink is None:
            return
        try:
            self.log_sink.write(rec)
            if self.log is not None and rec["type"] == "plan":
                self.log.n_decisions += 1
        except Exception as e:  # noqa: BLE001 - a log failure never stops the match
            self._note(f"log: {type(e).__name__}: {e}")

    def report(self) -> dict[str, Any]:
        return {"decisions": self.n_thinks, "thinks_pending": self.thinks_pending, "reactions": self.reactions,
                "kills": self.kills,
                "steps_played": self.steps_played, "plan_steps": len(self.steps.all if self.steps else ()),
                "kill_checks": self.kill_checks, "kill_forks": self.kill_forks, "kill_triggers": dict(self.kill_triggers),
                "kill_think_s": {"without a kill fork": self.kill_think_s[0], "with": self.kill_think_s[1]},
                "kill_jobs": None if self.kill_job is None else self.kill_job.report(),
                "forks_run": R.FORKS[0] - self._forks0, "slowest_think_s": round(self.slowest_think_s, 3), "queue": list(self.queue),
                "weighing": [R.row_words(r) for r in self.weighing], "notes": list(self.notes[-20:])}

    def eval_report(self) -> dict[str, Any]:
        return {"plan": self.report()}


def make_plan_player(gd: Any, index: int, info: Any, *, log_sink: Any = None, match_id: str | None = None,
                     seed: int | None = None, echo: Callable[[str], None] | None = print,
                     params: P.Params | None = None, net: str | None = None) -> Any:
    """The live loop's player: a :class:`PlanPlayer` (``params``: its parameters, None: the defaults) in a
    ``live.loop.LivePlayer``, reset with ``info``. ``net``: a network's weights file (``random``: random moves) played
    by ``net_player.NetLivePlayer`` instead."""
    from bloonsim.live.loop import LivePlayer

    kw = dict(log_sink=log_sink, seed=int(seed or 1), echo=echo, own_schedule=False, params=params)
    if net is None:
        p = PlanPlayer(gd, **kw)
    else:
        from bloonsim.decision_core.net_player import NetLivePlayer

        p = NetLivePlayer(gd, weights=None if net == "random" else net, **kw)
    p.kill_job, p.defend_s = KillJob(), 1.0
    p.log_match_id = match_id
    lp = LivePlayer(p, index)
    lp.echo = echo
    lp.reset(info)
    return lp


__all__ = ["PERIOD_TICKS", "PlanPlayer", "SCHEMA", "make_plan_player"]
