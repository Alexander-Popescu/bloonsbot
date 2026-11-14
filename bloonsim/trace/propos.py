"""Pro positions as a yardstick (ROADMAP D9 on the real-match dataset; pro yardstick, doc removed 2026-11-06):
positions of recorded pro matches whose state the simulator rebuilds, the human action and the recorded outcome that
followed, and the bot's decision-layer verdicts at the same state. Human data is a test set here, never training data.

    python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/pro_positions.py build [--all-rooms | --rooms ceramic]

**Records.** The real-match dataset (``bloonsim.trace.dataset``: ``matches.jsonl`` + ``inputs/<id>.json``). The pro
selection is the pro-tables rule (``dataset_tables.room_is_pro``: [zomg-only] the room named exactly ``ZOMG``,
``dataset_tables.PRO_ROOMS_EXACT``; never Card Battle or Defense); ``--all-rooms`` takes every human record that is not Card Battle (card ids are not towers) and drops
the duplicate twins (``dataset_tables.duplicates``); ``--rooms WORD`` the records whose room text holds WORD.

**Positions** (:func:`find_positions`), each at an engine tick ``S`` (the state after every tick before ``S``: an
action stamped at ``S`` is the decision taken there, ``trace.position_records.replay_to_tick``'s rule):

* ``rush``: every D5 rush event (``dataset_tables.rush_events``) on either side; ``S`` = the first send's stamp; the
  human action is the rush (its sends, cost, Bloon Boost) and the outcome its D5 window (``humanpos.find_events``);
* ``leak``: every leak episode of either defender not inside a rush window; ``S`` = 300 ticks before the first lost
  life (``humanpos.LEAK_LEAD_TICKS``); the action is the attacker's sends up to the episode's last drop (none: a
  natural-round leak);
* ``place`` / ``upgrade``: the human PlaceTower / UpgradeTower decisions of either player, at most ``per_match`` per
  match and kind, spread evenly over the match (index ``round(i * (n - 1) / (k - 1))``: deterministic, blind to
  fidelity); ``S`` = the action's stamp.

Every position stores both players' state summaries in the simulator at ``S`` (cash, income, lives, round, towers with
tiers and spots) next to the record's own samples, the human action, and the outcome over the next
:data:`OUTCOME_S` seconds from the record (lives lost and death per player, the opponent's actions, the defender's
reaction for a rush).

**Reconstruction** (:func:`replay_record`). The stored timed inputs of BOTH players are played forward in the Python
engine from tick 0 (``trace.diff._new_match``: placement-ordinal tower references resolved as placements are accepted,
late / tracker-only / rng-after inputs as the trace diff plays them), the state cloned at every position tick. [resync]
A replay record (``battles_tv_replay``) runs in spectator mode, seed 0, with the mirror inputs rebuilt from its own
samples (``replay.record.mirror_inputs``: HostStartRound at each round start, HostRoundScheduled at each host schedule
message, SetLives at each lives event, SetCash at each ~2 s GT sample of both players) and ``assist_auto_collect`` on
(the replay file carries no banana-collection clicks): purchases and sends are not refused for cash or a full queue
(the game accepted them), lives follow the record, cash is reset every sample. ``resync=False`` (``--no-resync``): the
2026-10-30 participant replay, where a send refused as ``queue_full`` is retried on the following ticks
(:data:`QUEUE_RETRY_TICKS`: the replay's stamps are the relay times mapped through the sender's last GT, a few ticks
off its clock, and pros buy at the first tick the sender's mirror frees a slot). A trace record replays its stored
mirror inputs in spectator mode (the trace file itself is not read).

**Fidelity** (:func:`fidelity`): the record's own cash / income / lives samples (``series``: every GT net tick, about
2 s, in a replay record) against the simulator at the same ticks. A position is ``low_fidelity`` when any of:

* the simulated match ended before ``S``;
* a PlaceTower / UpgradeTower / SellTower of either player was rejected before ``S`` (the boards differ from then on);
* one of the last :data:`FID_SAMPLES` samples at or before ``S`` of either player is off by more than
  ``max(LIVES_TOL, LIVES_TOL_REL x lives)`` lives or by more than ``max(CASH_TOL_ABS, CASH_TOL_REL x cash)`` cash
  (3 lives / 5 %, $150 / 10 %), each sample compared with
  the best-matching simulator tick within :data:`CLOCK_TICKS` of it (the sender's GT clock and the input stamps differ
  by a few ticks; without the window a payout landing on the other side of a sample is a whole income of "error").

Other rejected inputs before ``S`` (a send refused as ``queue_full`` / ``send_locked``, a power refused) are counted in
``fidelity.rejected_other`` but do not flag the position by themselves: their effect shows in the samples. Low-fidelity
positions are kept in the file (with the reasons) and left out of the verdict scores.

[resync] In spectator mode the samples are compared with the sim's ledger as if not synced at that sample (the drift
since the previous sample, ~2 s; one income either way is a payout on the other side of the sample), and the lives
check, which SetLives would make trivial, is the field's own leaks: the lives the sim's field leaked over the
:data:`LEAK_WINDOW_S` seconds before ``S`` vs the lives the record lost there, within the lives tolerance.

The verdict scores (the kill finder, the vulnerability finder and the old decision player at each position) were
deleted with those searches (W10); the positions and their fidelity stay.
"""

from __future__ import annotations

import dataclasses
import json
import math
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable, Sequence

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.config import MatchConfig
    from bloonsim.match.state import MatchState
    from bloonsim.trace.inputs import TimedAction

SCHEMA = "bloonsim-pro-positions"
SCHEMA_VERSION = 1
POSITIONS_DIR = "positions"
POSITIONS_FILE = "positions.jsonl"
KINDS = ("rush", "leak", "place", "upgrade")
DECISION_KINDS = {"PlaceTower": "place", "UpgradeTower": "upgrade"}
#: outcome window after a position (record ticks, 60 per second)
OUTCOME_S = 30
#: decision positions per match and kind (``--per-match``)
PER_MATCH = 8
#: fidelity: the last samples at or before the position tick that must agree (about 6 s of GT samples)
FID_SAMPLES = 3
LIVES_TOL = 3
#: ... or this share of the recorded lives, whichever is larger (a few lives of leak-timing difference early on stay
#: in every later sample: lives never come back)
LIVES_TOL_REL = 0.05
CASH_TOL_ABS = 150.0
CASH_TOL_REL = 0.10
#: a record sample is compared with the simulator's ticks within this many ticks of it (the best match counts)
CLOCK_TICKS = 15
CORE_TYPES = ("PlaceTower", "UpgradeTower", "SellTower")
#: [resync] replay records replay in spectator mode with mirror inputs from their samples (``--no-resync``: False)
RESYNC = True
#: [resync] the leak check's window: the sim's leaked lives vs the record's lost lives over this many seconds before S
LEAK_WINDOW_S = 30
#: [queue-race] a participant replay retries a SendBloons refused as ``queue_full`` on the following ticks, up to this
#: many (the game accepted it: the stamp is a few ticks off the sender's clock, module docstring)
QUEUE_RETRY_TICKS = 60


# ------------------------------------------------------------------------------------------------------------------
# records
# ------------------------------------------------------------------------------------------------------------------

def is_pro(rec: dict[str, Any]) -> bool:
    """A human record of a pro room (``dataset_tables.room_is_pro``: [zomg-only] its room name is exactly one of
    ``PRO_ROOMS_EXACT``), not Card Battle / Defense."""
    from bloonsim.trace import dataset_tables as DT

    return (rec.get("kind") in DT.HUMAN_KINDS and rec.get("mode") not in DT.NON_PRO_MODES
            and bool(DT.room_is_pro(rec)))


def select_records(recs: Sequence[dict[str, Any]], rooms: str = "pro") -> tuple[list[dict[str, Any]], list[dict]]:
    """(records, skipped [{match_id, reason}]): ``rooms`` "pro" (module docstring: [zomg-only] the ZOMG room), "all"
    (every human record but Card Battle, duplicate twins dropped) or a word the room text must hold
    (case-insensitive; an explicit non-pro selection)."""
    from bloonsim.trace import dataset_tables as DT

    dups = DT.duplicates(list(recs)) if rooms != "pro" else {}
    out, skipped = [], []
    for r in sorted(recs, key=lambda r: r["match_id"]):
        mid = r["match_id"]
        if r.get("kind") not in DT.HUMAN_KINDS:
            continue
        if rooms == "pro":
            if is_pro(r):
                out.append(r)
            continue
        if r.get("mode") == "CardBattle":
            skipped.append({"match_id": mid, "reason": "Card Battle (card ids, not towers)"})
            continue
        if mid in dups:
            skipped.append({"match_id": mid, "reason": f"duplicate of {dups[mid]}"})
            continue
        if rooms == "all" or str(rooms).lower() in DT.room_text(r).lower():
            out.append(r)
    return out, skipped


def is_resync(rec: dict[str, Any], resync: bool | None = None) -> bool:
    """[resync] Whether a record replays in spectator mode with its mirror inputs rebuilt from its samples
    (``bloonsim.replay.record.mirror_inputs``): a replay record unless ``resync`` is False (``RESYNC`` default)."""
    from bloonsim.replay.record import KIND

    return rec.get("kind") == KIND and (RESYNC if resync is None else bool(resync))


def record_config(rec: dict[str, Any], gd: "GameData", *, resync: bool | None = None) -> "MatchConfig":
    """The match configuration of a record: map, loadouts (``powers_sim``), mode, ruleset, lottery; a replay record
    as a spectator with auto-collect ([resync], :func:`is_resync`; without it: a participant match with
    auto-collect), a spectating trace record as a spectator (module docstring)."""
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.trace import diff as D
    from bloonsim.unknowns import UnknownsConfig

    los = []
    notes: list[str] = []
    for p in rec["players"][:2]:
        powers = list(p.get("powers_sim") or p.get("powers") or [])
        powers = D._rules_powers(powers, gd, int(p.get("slot", 0)), notes)
        los.append(Loadout(tuple(p.get("towers") or ["DartMonkey"]), tuple(powers)))
    rs = is_resync(rec, resync)
    spect = bool(rec.get("spectating")) or rs
    if rs:
        unk = UnknownsConfig(round_timer_list=D.GAME_TIMER_LIST, assist_auto_collect=True)
    elif spect:
        unk = UnknownsConfig(round_timer_list=D.GAME_TIMER_LIST)
    else:
        unk = UnknownsConfig(assist_auto_collect=True)
    sides = tuple(rec.get("sides") or ("left", "right"))
    # [d9-aims] the replay of a real record plays the recorded aims only (hand_aim "off", trace.dataset.replay's
    # rule); fork_base switches to "auto" (humanpos.FORK_CONFIG) and the recorded aims stay (flags["hand_aimed"])
    return MatchConfig(map_name=str(rec["map"]), loadouts=(los[0], los[1]), seed=0, map_sides=sides,  # type: ignore
                       mode=str(rec.get("mode") or "Arena"), ruleset=str(rec.get("ruleset") or "Default"),
                       lottery_tower=bool(rec.get("lottery_tower")), spectator=spect, unknowns=unk, hand_aim="off")


def game_data(rec: dict[str, Any]) -> "GameData":
    from bloonsim.data.gamedata import load_game_data

    return load_game_data(None, str(rec.get("mode") or "Arena"), str(rec.get("ruleset") or "Default"))


# ------------------------------------------------------------------------------------------------------------------
# reconstruction
# ------------------------------------------------------------------------------------------------------------------

@dataclass
class Recon:
    """One forward replay of a record: the states at the wanted engine ticks, the simulator's (cash, income, lives)
    at every sample tick of the record (record ticks), the rejected inputs, where the replay stopped."""

    states: dict[int, "MatchState"] = field(default_factory=dict)
    #: slot -> record tick -> the simulator's (cash, income, lives) at every tick within CLOCK_TICKS of it
    samples: dict[int, dict[int, list[tuple[float, float, int]]]] = field(default_factory=lambda: {0: {}, 1: {}})
    rejected: list[dict[str, Any]] = field(default_factory=list)
    end_tick: int = 0
    result: dict[str, Any] | None = None
    wall_s: float = 0.0
    offset: int = 0
    #: engine tick -> (lives 0, lives 1) of the replay at the probe ticks (the replay's own outcome windows); [resync]
    #: minus each field's leaked lives so far instead (a mirror's lives are the SetLives copies, ``leaked``)
    lives: dict[int, tuple[int, int]] = field(default_factory=dict)
    #: [resync] the replay ran in spectator mode with the record's mirror inputs
    resync: bool = False
    #: [resync] per engine tick (before its step): the lives each field's own leaks cost so far (``side.stats``
    #: leaked_rbe: what the field would have taken off its owner; a mirror's lives only follow SetLives)
    leaked: list[tuple[int, int]] = field(default_factory=list)
    #: [queue-race] participant replays: sends refused as queue_full and retried, [stamp, accepted tick or None]
    retried: list[list[int | None]] = field(default_factory=list)
    #: [withdrawals] the inferred bank withdrawals played (``trace.withdrawals`` sidecar): {tick, slot, tower,
    #: inferred, paid, accepted}; ``paid`` < ``inferred``: the sim's bank held less (it withdraws what is there)
    withdrawals: list[dict[str, Any]] = field(default_factory=list)
    #: [local-lives] (``replay_base``, coordinator 2026-11-13) the lives check of :func:`fidelity` is local: the lives
    #: each field lost over the LEAK_WINDOW_S seconds before the tick against the record's (``leaked``), not the
    #: cumulative total, whose difference is reported as ``lives_drift`` (a participant game keeps every earlier leak
    #: difference, and a 2-tick input shift moves a record's lives as much: OPEN_ISSUES 94)
    local_lives: bool = False


def _leaked(ms: "MatchState") -> tuple[int, int]:
    return (int(ms.sides[0].stats.get("leaked_rbe", 0)), int(ms.sides[1].stats.get("leaked_rbe", 0)))


def replay_record(rec: dict[str, Any], actions: Sequence["TimedAction"], gd: "GameData", want: Iterable[int], *,
                  config: "MatchConfig | None" = None, until: int | None = None,
                  probes: Iterable[int] = (), resync: bool | None = None,
                  on_state: Any = None, withdrawals: Any = True, dataset: Any = None,
                  inject: Any = None, send_lag: int | None = None, send_rtt: Any = "paths") -> Recon:
    """Play ``actions`` (both players' stored inputs, placement-ordinal references) forward from tick 0 and clone the
    state at every engine tick of ``want`` (before that tick's inputs); stop after the last wanted or probe tick (or
    ``until``). ``samples`` holds the simulator's ledger at the record's ``series`` ticks, ``lives`` both players'
    lives at every ``probes`` tick.

    [resync] A replay record (:func:`is_resync`) runs in spectator mode with its mirror inputs
    (``replay.record.mirror_inputs``: round starts, tower reseeds, SetLives, SetCash every GT sample) applied before the
    players' inputs of the same tick; its ``samples`` are the ledger entering each sample's tick, before that sample's
    SetCash (the drift since the previous sample), and ``leaked`` / ``lives`` count each field's own leaks.
    [queue-race] A participant replay retries a send refused as ``queue_full`` on each following tick for up to
    :data:`QUEUE_RETRY_TICKS` (the game accepted it; the sim's queue frees a few ticks later); a retried refusal is
    not in ``rejected``.

    [positions-v6] ``on_state(tick, ms)``: called at every wanted tick with the LIVE state instead of cloning it
    (``states[tick]`` is then None, so :func:`fidelity` still sees the tick as reached); the callback must not change
    ``ms`` (clone it to fork).

    [withdrawals] A spectator record carries no ``WithdrawBank`` of the owner (the mirror never sees one), so the
    inferred withdrawals of :mod:`bloonsim.trace.withdrawals` (the sidecar ``<dataset>/withdrawals/<id>.json``,
    ``dataset`` default ``trace.dataset.default_dataset_dir()``) are played as inputs: ``withdrawals`` True (default)
    loads the sidecar when it exists, a sequence of ``(TimedAction, inferred amount)`` plays those, False none.
    ``Recon.withdrawals`` lists what each paid. ``inject(tick, ms, resolver)`` (the inference's hook): called at
    every tick before that tick's inputs; the ``TimedAction`` s it returns are submitted first (before the tick's
    SetCash).

    [send-lag] Every recorded ``SendBloons`` of ``actions`` is submitted ``send_lag`` ticks after its recorded tick (in
    the game the bloons reach the other field some ticks after the sender's click); None (default):
    ``league.paths.PRO_SEND_LAG_TICKS``; 0 off. The other inputs keep their ticks.
    [recv-tick] ``send_rtt``: an input of ``actions`` carrying ``tick_recv`` (replay records v7: a send or a cross-field
    power on the receiver's clock) is submitted at ``tick_recv + send_rtt`` instead (``trace.inputs.due_tick``);
    ``"paths"`` (default): ``league.paths.PRO_SEND_RTT_TICKS``; None: ignore ``tick_recv`` (``send_lag`` for every
    send)."""
    from bloonsim.match import actions as A
    from bloonsim.match.snapshot import clone_state
    from bloonsim.trace import diff as D
    from bloonsim.trace import inputs as I

    t0 = time.perf_counter()
    from bloonsim.replay.record import KIND as _REPLAY_KIND

    if rec.get("kind") == _REPLAY_KIND:
        actions = I.fill_aims(actions)  # [aim-fill] the Dartling cursor between the recorded samples (I.AIM_FILL)
    if send_lag is None:
        from bloonsim.league.paths import PRO_SEND_LAG_TICKS

        send_lag = int(PRO_SEND_LAG_TICKS)
    if isinstance(send_rtt, str):
        from bloonsim.league.paths import PRO_SEND_RTT_TICKS

        send_rtt = PRO_SEND_RTT_TICKS
    if int(send_lag) or send_rtt is not None:
        lag, rtt = int(send_lag), None if send_rtt is None else int(send_rtt)
        shifted = []
        for ta in actions:
            d = I.due_tick(ta, lag, rtt)
            shifted.append(ta if d == int(ta.tick) else dataclasses.replace(ta, tick=d))
        actions = shifted
    rs = is_resync(rec, resync) and (config is None or bool(config.spectator))
    cfg = config or record_config(rec, gd, resync=resync)
    off = int(rec.get("tick_offset") or 0)
    wanted = sorted({int(t) for t in want})
    pset = {int(t) for t in probes}
    stop = int(until) if until is not None else max(wanted + sorted(pset) + [0])
    if rs:
        from bloonsim.replay.record import mirror_inputs

        actions = list(mirror_inputs(rec)) + list(actions)  # mirror inputs first inside a tick (stable sort)
    wd: list[tuple[I.TimedAction, float]] = []
    if withdrawals is True:
        from bloonsim.trace import withdrawals as W

        wd = W.timed_actions(dataset, str(rec.get("match_id")))
    elif withdrawals:
        wd = [(ta, float(x)) for ta, x in withdrawals]
    wd_amount = {id(ta): x for ta, x in wd}
    if wd:
        actions = list(actions) + [ta for ta, _x in wd]
    match, _rr = D._new_match(cfg, gd, I.REF_ORDINAL, [a for a in actions if a.late],
                              [a for a in actions if a.rng_after])
    ms = match.state
    queue = sorted((a for a in actions if not a.late), key=lambda a: a.tick)
    sample_at: dict[int, list[tuple[int, int, float | None]]] = defaultdict(list)
    for s in (0, 1):
        for row in (rec.get("series") or {}).get(str(s), []):
            for t in range(int(row[0]) - off - CLOCK_TICKS, int(row[0]) - off + CLOCK_TICKS + 1):
                if 0 <= t <= stop:
                    sample_at[t].append((s, int(row[0]), None if row[1] is None else float(row[1])))
    #: [resync] (slot, record tick) -> the sim's cash entering the sample's tick (before its SetCash)
    pre_sync: dict[tuple[int, int], float] = {}
    out = Recon(offset=off, resync=rs)
    wset = set(wanted)
    qi = 0
    retry_ok = not cfg.spectator
    pending: list[tuple[I.TimedAction, int]] = []  # [queue-race] (input, its stamp) to submit again this tick
    tries: dict[int, tuple[I.TimedAction, int]] = {}  # seq -> (input, stamp) of a submitted send
    superseded: set[int] = set()
    wd_seq: dict[int, tuple[I.TimedAction, float]] = {}  # [withdrawals] seq -> (input, inferred amount)
    while ms.result is None and ms.tick <= stop:
        t = ms.tick
        lk = _leaked(ms)
        out.leaked.append(lk)
        if t in wset:
            if on_state is not None:
                on_state(t, ms)
                out.states[t] = None  # type: ignore[assignment]
            else:
                out.states[t] = clone_state(ms, drop_events=True)
        if t in pset:
            out.lives[t] = (-lk[0], -lk[1]) if rs else (int(ms.players[0].lives), int(ms.players[1].lives))
        for s, rt, rcash in sample_at.get(t, ()):
            p = ms.players[s]
            cash = float(p.cash)
            if rs and rcash is not None:
                # [resync] the sample's own SetCash lands at its tick: from there on the ledger is compared without
                # that jump (the sim's trajectory as if it had not been synced at this sample; the clock window of
                # the participant check, CLOCK_TICKS, on both sides of the sample)
                if t == rt - off:
                    pre_sync[(s, rt)] = cash
                elif t > rt - off and (s, rt) in pre_sync:
                    cash -= rcash - pre_sync[(s, rt)]
            out.samples[s].setdefault(rt, []).append((cash, float(p.income), int(p.lives)))
        due: list[tuple[I.TimedAction, int]] = pending
        pending = []
        if inject is not None:
            due.extend((ta, t) for ta in inject(t, ms, _rr) or ())
        while qi < len(queue) and queue[qi].tick <= t:
            due.append((queue[qi], int(queue[qi].tick)))
            qi += 1
        for ta, stamp in due:
            if ta.tracker_only:
                D.use_power_tracker(ms, ta)
                continue
            sas = match.submit(ta.player, [ta.action], at_tick=t)
            if retry_ok and isinstance(ta.action, A.SendBloons):
                for sa in sas:
                    tries[int(sa.seq)] = (ta, stamp)
            if id(ta) in wd_amount:
                for sa in sas:
                    wd_seq[int(sa.seq)] = (ta, wd_amount[id(ta)])
        if t == stop:
            break
        n0 = len(ms.action_results)
        match.step()
        if wd_seq:
            for res in ms.action_results[n0:]:
                got = wd_seq.pop(int(res.seq), None)
                if got is not None:
                    out.withdrawals.append({"tick": int(res.tick), "slot": int(res.player),
                                            "tower": I.ref_ordinal(got[0].action.tower_id),
                                            "inferred": float(got[1]), "accepted": bool(res.accepted),
                                            "paid": float((res.info or {}).get("cash", 0.0) or 0.0)})
        if tries:
            for res in ms.action_results[n0:]:
                k = int(res.seq)
                if k not in tries:
                    continue
                ta, stamp = tries.pop(k)
                if res.accepted:
                    if int(res.tick) != stamp:
                        out.retried.append([stamp, int(res.tick)])
                elif (res.reason is not None and res.reason.value == "queue_full"
                      and int(res.tick) + 1 <= stamp + QUEUE_RETRY_TICKS):
                    superseded.add(k)
                    pending.append((ta, stamp))
                elif int(res.tick) != stamp:
                    out.retried.append([stamp, None])
    out.end_tick = int(ms.tick)
    for t in pset:  # probes after the end: the final lives
        lk = _leaked(ms)
        out.lives.setdefault(t, (-lk[0], -lk[1]) if rs else (int(ms.players[0].lives), int(ms.players[1].lives)))
    if ms.result is not None:
        out.result = {"winner": ms.result.winner, "reason": ms.result.reason, "tick": int(ms.result.tick)}
    for res in ms.action_results:
        if not res.accepted and int(res.seq) not in superseded:
            out.rejected.append({"tick": int(res.tick), "player": int(res.player), "type": type(res.action).__name__,
                                 "reason": res.reason.value if res.reason else "?"})
    out.wall_s = time.perf_counter() - t0
    return out


#: [base-replay] the imposed round start is checked every this many ticks (``validity.IMPOSE_EVERY_TICKS`` or less)
BASE_IMPOSE_EVERY = 15


def replay_base(rec: dict[str, Any], gd: "GameData", want: Iterable[int], *, dataset: Any = None,
                until: int | None = None, on_state: Any = None, slots_tick: Any = None) -> Recon:
    """[base-replay] The record replayed as the league's base game (``league.validity.RecordGame`` in mode "base":
    the C++ core, both seats ``ProReplayPlayer`` with the split sends at ``tick_recv`` + ``PRO_SEND_RTT_TICKS``, the
    recorded pickups, the inferred withdrawals and the power-stamp retry, the record's tower and round seeds and its
    round starts imposed, the configuration ending at the record's end), driven one tick at a time. The same
    :class:`Recon` as :func:`replay_record` with ``resync`` False: ``on_state(tick, ms)`` at every wanted tick with the
    LIVE state before that tick's inputs (``states[tick]`` None), ``samples`` the simulator's own (cash, income, lives)
    at the ticks within :data:`CLOCK_TICKS` of every record sample (no SetCash / SetLives: a participant game),
    ``leaked`` per tick each field's lives lost so far, ``rejected`` the recorded place / upgrade / sell inputs never
    played (the seats' ``core_misses``: refused, or dropped after waiting). Stops after ``until`` (default the last
    wanted tick) or at the game's end. ``dataset``: the pool's dataset (the record is read from
    ``paths.records_dataset``). ``slots_tick(tick, game)``: called after every tick (tools)."""
    from bloonsim.league import validity as V

    t0 = time.perf_counter()
    if dataset is None:
        from bloonsim.trace.dataset import default_dataset_dir

        dataset = default_dataset_dir()
    game = V.RecordGame(rec, "base", dataset, gd)
    r = game.r
    off = int(rec.get("tick_offset") or 0)
    wanted = sorted({int(t) for t in want})
    stop = int(until) if until is not None else max(wanted + [0])
    sample_at: dict[int, list[tuple[int, int]]] = defaultdict(list)
    for s in (0, 1):
        for row in (rec.get("series") or {}).get(str(s), []):
            for t in range(int(row[0]) - off - CLOCK_TICKS, int(row[0]) - off + CLOCK_TICKS + 1):
                if 0 <= t <= stop:
                    sample_at[t].append((s, int(row[0])))
    out = Recon(offset=off, resync=False, local_lives=True)
    wset = set(wanted)
    lost = [0, 0]
    prev = [int(r.lives(0)), int(r.lives(1))]
    while True:
        t = int(r.tick)
        for s in (0, 1):
            lv = int(r.lives(s))
            if lv < prev[s]:
                lost[s] += prev[s] - lv
            prev[s] = lv
        while len(out.leaked) < t:  # ticks the loop did not visit (none: one tick per pass)
            out.leaked.append(out.leaked[-1] if out.leaked else (0, 0))
        out.leaked.append((lost[0], lost[1]))
        if t in wset:
            if on_state is not None:
                on_state(t, r.state)
                out.states[t] = None  # type: ignore[assignment]
            else:
                from bloonsim.match.snapshot import clone_state

                out.states[t] = clone_state(r.state, drop_events=True)
        for s, rt in sample_at.get(t, ()):
            out.samples[s].setdefault(rt, []).append((float(r.cash(s)), float(r.income(s)), int(r.lives(s))))
        if t >= stop:
            break
        if not game.advance(1, edits=(t % BASE_IMPOSE_EVERY == 0)):
            break
        if slots_tick is not None:
            slots_tick(int(r.tick), game)
    out.end_tick = int(r.tick)
    res = r.result
    if res is not None:
        out.result = {"winner": res.winner, "reason": str(res.reason), "tick": int(res.tick)}
    for p in game.players:
        for tick, name, why in getattr(p, "core_misses", ()) or ():
            out.rejected.append({"tick": int(tick), "player": int(p.slot), "type": name, "reason": why})
    out.rejected.sort(key=lambda x: (x["tick"], x["player"]))
    out.wall_s = time.perf_counter() - t0
    return out


def fidelity(rec: dict[str, Any], recon: Recon, tick: int) -> dict[str, Any]:
    """The fidelity of the state at engine tick ``tick`` (module docstring): ``ok``, the reasons, the deviations of
    the last samples (sim - record) per player (``lives_drift``: the last sample's cumulative lives difference).
    [local-lives] (``Recon.local_lives``, the base replay) the lives are checked over the leak window only, as the
    resync check does; the cumulative difference is reported, never a reason."""
    off = int(recon.offset)
    reasons: list[str] = []
    if tick not in recon.states:
        why = f"sim ended at tick {recon.end_tick}" + (f" ({recon.result['reason']}, winner "
                                                       f"{recon.result['winner']})" if recon.result else "")
        reasons.append(why)
    rej = [r for r in recon.rejected if r["type"] in CORE_TYPES and r["tick"] < tick]
    if rej:
        r = rej[0]
        reasons.append(f"{len(rej)} core input(s) rejected before S, first tick {r['tick']} player {r['player']} "
                       f"{r['type']} {r['reason']}")
    dev: dict[str, Any] = {}
    for s in (0, 1):
        rows = [row for row in (rec.get("series") or {}).get(str(s), []) if int(row[0]) - off <= tick]
        rows = rows[-FID_SAMPLES:]
        worst_l = worst_c = 0.0
        n = 0
        drift = None
        for row in rows:
            d = sample_dev(recon, s, row)
            if d is None:
                continue
            n += 1
            dl, dc = d
            drift = int(dl)
            if abs(dl) > abs(worst_l):
                worst_l = dl
            if abs(dc) > abs(worst_c):
                worst_c = dc
            if not recon.local_lives and abs(dl) > lives_tol(row[3]):
                reasons.append(f"player {s} lives {int(row[3]) + dl} vs recorded {int(row[3])} at record tick "
                               f"{int(row[0])}")
            if abs(dc) > max(CASH_TOL_ABS, CASH_TOL_REL * abs(float(row[1]))):
                reasons.append(f"player {s} cash {float(row[1]) + dc:.0f} vs recorded {float(row[1]):.0f} at record "
                               f"tick {int(row[0])}")
        dev[str(s)] = {"samples": n, "lives": int(worst_l), "cash": round(worst_c, 1), "lives_drift": drift}
    if (recon.resync or recon.local_lives) and recon.leaked:
        # [resync] a mirror's lives are the record's (SetLives): the check is the field's own leaks instead, the
        # lives the sim's field leaked over the last LEAK_WINDOW_S seconds vs the lives the record lost there
        from bloonsim.replay.record import _lives_at

        b = max(0, int(tick) - LEAK_WINDOW_S * 60)
        e = min(int(tick), len(recon.leaked) - 1)
        b = min(b, e)
        for s in (0, 1):
            lv = (rec.get("lives") or {}).get(str(s)) or []
            l_b, l_e = _lives_at(lv, b + off), _lives_at(lv, e + off)
            if l_b is None or l_e is None:
                continue
            rec_lost = max(0, int(l_b) - int(l_e))
            sim_lost = int(recon.leaked[e][s]) - int(recon.leaked[b][s])
            dev[str(s)]["leak_window"] = [sim_lost, rec_lost]
            if abs(sim_lost - rec_lost) > lives_tol(l_e):
                reasons.append(f"player {s} leaked {sim_lost} vs recorded {rec_lost} lives over the "
                               f"{LEAK_WINDOW_S} s before S")
    # one reason per kind and player is enough
    seen: set[str] = set()
    short = []
    for r in reasons:
        k = " ".join(r.split()[:3])
        if k not in seen:
            seen.add(k)
            short.append(r)
    other = [r for r in recon.rejected if r["type"] not in CORE_TYPES and r["tick"] < tick]
    return {"ok": not reasons, "reasons": short, "deviation": dev,
            "rejected_other": dict(Counter(f"{r['type']}:{r['reason']}" for r in other))}


def fork_base(ms: "MatchState") -> "MatchState":
    """The fork base of a rebuilt state: ``humanpos.fork_state`` (a participant's configuration) with auto-collect
    off (the bot's own forks never collect automatically)."""
    from bloonsim.trace.humanpos import fork_state

    fs = fork_state(ms)
    unk = fs.config.unknowns
    if getattr(unk, "assist_auto_collect", False):
        fs.config = dataclasses.replace(fs.config, unknowns=dataclasses.replace(unk, assist_auto_collect=False))
    return fs


def summary(ms: "MatchState", slot: int) -> dict[str, Any]:
    """A player's state at a position: cash, income, lives, round, towers ``[type, [t0, t1], x, y]``."""
    from bloonsim.trace import diff as D

    p = ms.players[slot]
    towers = []
    for t in D.listed_sim_towers(ms.sides[slot]):
        seq = tuple(getattr(t, "upgrade_seq", ()) or ())
        towers.append([t.type_name, [seq.count(0), seq.count(1)], round(float(t.x), 1), round(float(t.y), 1)])
    return {"cash": round(float(p.cash), 1), "income": round(float(p.income), 1), "lives": int(p.lives),
            "round": int(ms.round.current), "towers": towers}


# ------------------------------------------------------------------------------------------------------------------
# positions
# ------------------------------------------------------------------------------------------------------------------

def _sample_rows(rec: dict[str, Any], slot: int, frame: int) -> dict[str, Any] | None:
    rows = [r for r in (rec.get("series") or {}).get(str(slot), []) if int(r[0]) <= frame]
    if not rows:
        return None
    r = rows[-1]
    return {"tick": int(r[0]), "cash": r[1], "income": r[2], "lives": r[3]}


def window_outcome(rec: dict[str, Any], frame: int, seconds: int = OUTCOME_S) -> dict[str, Any]:
    """The record over ``(frame, frame + seconds]`` (record ticks): per player lives before / lost / died / death
    tick, and per player the decisions made (counts by type, send cost)."""
    from bloonsim.trace.humanpos import outcome

    off = int(rec.get("tick_offset") or 0)
    f1 = int(frame) + int(seconds) * 60
    per = []
    for s in (0, 1):
        o = outcome(rec["lives"][str(s)], int(frame), f1, off)
        acts = [a for a in rec["actions"] if int(a["p"]) == s and int(frame) < int(a["tick"]) <= f1]
        per.append({"lives_before": o["lives_before"], "lives_lost": o["lives_lost"], "died": o["died"],
                    "death_tick": o["death_tick"],
                    "actions": dict(Counter(a["type"] for a in acts)),
                    "send_cost": round(sum(float(a.get("cost") or 0.0) for a in acts if a["type"] == "SendBloons"),
                                       1)})
    return {"window_s": int(seconds), "players": per}


def _spread(n: int, k: int) -> list[int]:
    if n <= 0 or k <= 0:
        return []
    if n <= k:
        return list(range(n))
    if k == 1:
        return [0]
    return sorted({int(round(i * (n - 1) / (k - 1))) for i in range(k)})


def find_positions(rec: dict[str, Any], per_match: int = PER_MATCH) -> list[dict[str, Any]]:
    """The positions of one record without states (module docstring "Positions"): ``kind``, ``id``, ``tick`` (engine),
    ``frame`` (the record tick before it), ``round``, the actor, the human action / event and the outcomes."""
    from bloonsim.trace import dataset as DS
    from bloonsim.trace import humanpos as H

    off = int(rec.get("tick_offset") or 0)
    out: list[dict[str, Any]] = []
    for e in H.find_events(rec):
        kind = e["event"]
        out.append({"kind": kind, "id": f"{kind}{len([x for x in out if x['kind'] == kind]):02d}",
                    "tick": int(e["tick"]), "frame": int(e["frame"]), "round": int(e["round"]),
                    "actor": int(e["attacker"]), "defender": int(e["defender"]), "event": e,
                    "outcome": window_outcome(rec, int(e["frame"]))})
    starts = {int(r["round"]): int(r["start"][0]) for r in rec.get("rounds", []) if r["start"][0] is not None}
    for typ, kind in DECISION_KINDS.items():
        acts = [a for a in rec["actions"] if a["type"] == typ and int(a["tick"]) - off >= 1]
        for k, i in enumerate(_spread(len(acts), int(per_match))):
            a = acts[i]
            t = int(a["tick"]) - off
            act = {k2: a.get(k2) for k2 in ("type", "p", "tick", "tower", "tower_type", "x", "y", "path", "tier",
                                             "tiers", "upgrade", "r", "dt") if a.get(k2) is not None}
            out.append({"kind": kind, "id": f"{kind}{k:02d}", "tick": t, "frame": int(a["tick"]) - 1,
                        "round": int(DS.round_of(starts, int(a["tick"]))[0]) if starts else int(a.get("r") or 0),
                        "actor": int(a["p"]), "defender": None, "action": act,
                        "outcome": window_outcome(rec, int(a["tick"]) - 1)})
    out.sort(key=lambda x: (x["tick"], KINDS.index(x["kind"]), x["id"]))
    return out


def position_line(rec: dict[str, Any], pos: dict[str, Any], recon: Recon | None, gd: "GameData | None"
                  ) -> dict[str, Any]:
    """One file line: the position, the rebuilt players' summaries, the record's samples, fidelity, native support."""
    from bloonsim.trace.humanpos import native_reason

    S = int(pos["tick"])
    line: dict[str, Any] = {
        "type": "position", "pid": f"{rec['match_id']}:{pos['id']}", "match_id": rec["match_id"],
        "map": rec.get("map"), "mode": rec.get("mode"), "ruleset": rec.get("ruleset"),
        "room": (rec.get("room") or {}).get("name"), "pro": is_pro(rec), "record_kind": rec.get("kind"),
        **{k: v for k, v in pos.items()},
        "recorded": [_sample_rows(rec, s, int(pos["frame"]) + 1) for s in (0, 1)],
        "lottery": [p.get("lottery") for p in rec["players"][:2]],
        "loadouts": [[str(t) for t in (p.get("towers") or ())] for p in rec["players"][:2]],
        "names": [p.get("name") for p in rec["players"][:2]],
        "winner": (rec.get("result") or {}).get("winner"),
    }
    if recon is None:
        line.update(players=None, fidelity=None, low_fidelity=None, native=None)
        return line
    fid = fidelity(rec, recon, S)
    line["fidelity"] = fid
    line["low_fidelity"] = not fid["ok"]
    ms = recon.states.get(S)
    line["players"] = [summary(ms, s) for s in (0, 1)] if ms is not None else None
    line["sim_outcome"] = None
    if ms is not None:
        l0 = (int(ms.players[0].lives), int(ms.players[1].lives))
        if recon.resync and S < len(recon.leaked):  # [resync] lives = minus the field's own leaks (Recon.lives)
            l0 = (-recon.leaked[S][0], -recon.leaked[S][1])
        so: dict[str, Any] = {}
        for name, t in probe_ticks(pos).items():
            lv = recon.lives.get(t)
            if lv is not None:
                so[name] = [max(0, l0[s] - lv[s]) for s in (0, 1)]
                if recon.resync:  # a field's leaks go on after its owner's death on a mirror: at most the lives
                    so[name] = [min(so[name][s], max(0, int(ms.players[s].lives))) for s in (0, 1)]
        line["sim_outcome"] = so
    line["native"] = None
    if ms is not None and gd is not None:
        line["native"] = native_reason(fork_base(ms), gd)
    return line


def probe_ticks(pos: dict[str, Any]) -> dict[str, int]:
    """The engine ticks where the replay's own lives are read for a position: ``window`` (S + OUTCOME_S) and, for an
    event, ``event`` (the end of its D5 outcome window)."""
    S = int(pos["tick"])
    out = {"window": S + OUTCOME_S * 60}
    ev = pos.get("event")
    if ev:
        out["event"] = int(ev["outcome"]["window"][1]) + 1
    return out


def build_record(rec: dict[str, Any], actions: Sequence["TimedAction"], *, per_match: int = PER_MATCH,
                 replay: bool = True, resync: bool | None = None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """(file lines, per-match summary) of one record."""
    t0 = time.perf_counter()
    positions = find_positions(rec, per_match)
    recon = None
    gd = None
    info: dict[str, Any] = {"match_id": rec["match_id"], "map": rec.get("map"), "room": (rec.get("room") or {})
                            .get("name"), "kind": rec.get("kind"), "positions": len(positions)}
    if replay and positions:
        gd = game_data(rec)
        recon = replay_record(rec, actions, gd, [p["tick"] for p in positions],
                              probes=[t for p in positions for t in probe_ticks(p).values()], resync=resync)
        info.update(sim_end=recon.end_tick, sim_result=recon.result, replay_s=round(recon.wall_s, 2),
                    resync=recon.resync,
                    rejected_core=sum(1 for r in recon.rejected if r["type"] in CORE_TYPES),
                    first_core_reject=next((r for r in recon.rejected if r["type"] in CORE_TYPES), None),
                    rejected_other=dict(Counter(f"{r['type']}:{r['reason']}" for r in recon.rejected
                                                if r["type"] not in CORE_TYPES)),
                    queue_retried=len(recon.retried),
                    queue_retry_failed=sum(1 for x in recon.retried if x[1] is None),
                    first_bad_sample=first_bad_sample(rec, recon))
    lines = [position_line(rec, p, recon, gd) for p in positions]
    info["low_fidelity"] = sum(1 for x in lines if x.get("low_fidelity"))
    info["wall_s"] = round(time.perf_counter() - t0, 2)
    return lines, info


def first_bad_sample(rec: dict[str, Any], recon: Recon) -> dict[str, Any] | None:
    """The first record sample (either player) outside the tolerances ([resync]: the cash drift since the previous
    sample; the lives are the record's own there)."""
    best = None
    for s in (0, 1):
        for row in (rec.get("series") or {}).get(str(s), []):
            if int(row[0]) - int(recon.offset) > recon.end_tick:
                break
            d = sample_dev(recon, s, row)
            if d is None:
                continue
            bad = abs(d[0]) > lives_tol(row[3]) or abs(d[1]) > max(CASH_TOL_ABS, CASH_TOL_REL * abs(float(row[1])))
            if bad:
                if best is None or int(row[0]) < best["tick"]:
                    best = {"tick": int(row[0]), "player": s, "lives_dev": d[0], "cash_dev": round(d[1], 1),
                            "record": [row[1], row[3]]}
                break
    return best


def lives_tol(recorded_lives: Any) -> float:
    """The lives tolerance of a sample: ``max(LIVES_TOL, LIVES_TOL_REL x recorded lives)``."""
    return max(float(LIVES_TOL), LIVES_TOL_REL * float(recorded_lives or 0))


def sample_dev(recon: Recon, slot: int, row: Sequence[Any]) -> tuple[int, float] | None:
    """(lives, cash) deviation sim - record of one record sample: the smallest over the simulator's ticks within
    :data:`CLOCK_TICKS` of the sample's tick (the sender's clock and the stamps differ by a few ticks: a payout or a
    purchase on the other side of the sample would otherwise count as a whole income / price of difference)."""
    sims = recon.samples[slot].get(int(row[0]))
    if not sims or row[1] is None or row[3] is None:
        return None
    dl = min((x[2] - int(row[3]) for x in sims), key=abs)
    dc = min((x[0] - float(row[1]) for x in sims), key=abs)
    if recon.resync and row[2] is not None:
        # [resync] the mirror field pays its income on the sim's own timer, whose phase is not the owner's (the
        # record's payouts land more than CLOCK_TICKS from the sim's; the SetCash at each sample hides it until the
        # next one): one income either way is the payout on the other side of the sample, as in the window above
        inc = float(row[2])
        dc = min((dc, dc - inc, dc + inc), key=abs)
    return int(dl), float(dc)


def write_positions(path: str | Path, header: dict[str, Any], lines: Sequence[dict[str, Any]]) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "header", "schema": SCHEMA, "version": SCHEMA_VERSION, **header},
                            sort_keys=True, default=_json) + "\n")
        for x in lines:
            fh.write(json.dumps(x, sort_keys=True, default=_json) + "\n")
    return p


def read_positions(path: str | Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    header: dict[str, Any] = {}
    lines = []
    with open(path, encoding="utf-8") as fh:
        for raw in fh:
            if not raw.strip():
                continue
            d = json.loads(raw)
            if d.get("type") == "header":
                header = d
            elif d.get("type") == "position":
                lines.append(d)
    return header, lines


def _json(o: Any) -> Any:
    if isinstance(o, (set, tuple)):
        return list(o)
    if hasattr(o, "item"):
        return o.item()
    if isinstance(o, float) and not math.isfinite(o):
        return None
    return str(o)


# ------------------------------------------------------------------------------------------------------------------
# recorded sends, stored-state check
# ------------------------------------------------------------------------------------------------------------------

def fill_waves(sends: Sequence[dict[str, Any]], gd: "GameData") -> list[dict[str, Any]]:
    """The recorded sends with the receiver queue's head / end ticks estimated where the record has none (a replay
    record: no receiver queue): the sender's waves leave one after another, wave i starting at ``max(its stamp + 1,
    the previous wave's end)`` and spawning ``quantity`` bloons ``interval`` s apart (the send definition). Without
    the estimate a recorded plan has no spawn ticks and the finders' horizon (last spawn + the crossing tail) ends
    before the rush has spawned."""
    out = []
    prev_end = None
    for s in sends:
        s = dict(s)
        if s.get("head") is None or s.get("end") is None:
            try:
                sd = gd.send(str(s["bloonset"]))
                n, iv = int(sd.quantity), float(sd.interval)
            except Exception:  # noqa: BLE001 - an unknown set: one bloon
                n, iv = 1, 0.0
            head = int(s["tick"]) + 1 if prev_end is None else max(int(s["tick"]) + 1, int(prev_end))
            s["head"] = head
            s["end"] = head + int(round(max(0, n - 1) * iv * 60)) + 1
            s["estimated"] = True
        prev_end = s["end"]
        out.append(s)
    return out


def state_check(line: dict[str, Any], ms: "MatchState") -> list[str]:
    """Differences between a rebuilt state and the summary stored at build time (a stale build or a changed engine)."""
    want = line.get("players")
    if not want:
        return []
    diffs = []
    for s in (0, 1):
        got = summary(ms, s)
        for k in ("cash", "lives", "income"):
            if abs(float(got[k]) - float(want[s][k])) > 1e-6:
                diffs.append(f"player {s} {k} {got[k]} != {want[s][k]}")
        if len(got["towers"]) != len(want[s]["towers"]):
            diffs.append(f"player {s} towers {len(got['towers'])} != {len(want[s]['towers'])}")
    return diffs
