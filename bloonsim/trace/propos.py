"""Pro positions as a yardstick (ROADMAP D9 on the real-match dataset; ``docs/decision/PRO_YARDSTICK_2026-10-30.md``):
positions of recorded pro matches whose state the simulator rebuilds, the human action and the recorded outcome that
followed, and the bot's decision-layer verdicts at the same state. Human data is a test set here, never training data.

    python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/pro_positions.py build [--all-rooms | --rooms ceramic]
    python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/pro_positions.py score [--behaviour default]

**Records.** The real-match dataset (``bloonsim.trace.dataset``: ``matches.jsonl`` + ``inputs/<id>.json``). The pro
selection is the pro-tables rule (``dataset_tables.room_is_pro``: boss / ZOMG / BFB / tournament rooms, never Card
Battle or Defense); ``--all-rooms`` takes every human record that is not Card Battle (card ids are not towers) and drops
the duplicate twins (``dataset_tables.duplicates``); ``--rooms WORD`` the records whose room text holds WORD.

**Positions** (:func:`find_positions`), each at an engine tick ``S`` (the state after every tick before ``S``: an
action stamped at ``S`` is the decision taken there, ``decision.positions.replay_to_tick``'s rule):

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

**Scores** (:func:`score_position`, the decision layer's public entry points on the fork base of the rebuilt state,
:func:`humanpos.fork_state` with auto-collect off): ``rush`` -> ``killfinder.find_kill`` on the recorded plan
(``humanpos.recorded_plan``) from the attacker's side (predicted lethal / lives taken vs recorded death / lives lost)
and ``vulnfinder.find_vulnerabilities`` on it from the defender's side; ``leak`` -> ``find_vulnerabilities`` (the
recorded sends as the plan; none: the no-rush baseline's natural leaks); ``place`` / ``upgrade`` -> the
``SearchPlayer`` (the behaviour asked for, champion 0 by default) dropped into the actor's seat for
:data:`DECISION_WINDOW_S` seconds with the opponent idle: its first build action (tower type, spot distance, timing
delta) and the rank of the human action in its candidate rows.

[follow-loadout] ``follow_loadout=True`` (``score --follow-loadout``): the seat plays the actor's recorded loadout
(:func:`position_loadout`: the line's ``loadouts``, else the record's ``players[actor].towers``, first three) and the
pro line of ``(map, loadout)`` (``loadouts.follow`` on a ``Planner``, :func:`follow_seat`); a position without a
loadout keeps the bare seat and is counted ``no_loadout``. Default False: the bare seat playing its strategy's fixed
loadout (the committed 2026-10-31 numbers).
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
#: score budgets (forks per finder call; simulated seconds per fork)
KILL_FORKS = 6
VULN_FORKS = 8
FORK_SIM_S = 30.0
#: the SearchPlayer's window at a decision position and its decision period
DECISION_WINDOW_S = 15
DECISION_PERIOD = 6
#: the SearchPlayer's compute preset at a decision position (small budgets, in-process forks)
DECISION_PRESET = "selfplay"
MAX_POSITIONS = 200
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
    from bloonsim.trace import dataset_tables as DT

    return (rec.get("kind") in DT.HUMAN_KINDS and rec.get("mode") not in DT.NON_PRO_MODES
            and bool(DT.room_is_pro(rec)))


def select_records(recs: Sequence[dict[str, Any]], rooms: str = "pro") -> tuple[list[dict[str, Any]], list[dict]]:
    """(records, skipped [{match_id, reason}]): ``rooms`` "pro" (module docstring), "all" (every human record but
    Card Battle, duplicate twins dropped) or a word the room text must hold (case-insensitive)."""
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


def _leaked(ms: "MatchState") -> tuple[int, int]:
    return (int(ms.sides[0].stats.get("leaked_rbe", 0)), int(ms.sides[1].stats.get("leaked_rbe", 0)))


def replay_record(rec: dict[str, Any], actions: Sequence["TimedAction"], gd: "GameData", want: Iterable[int], *,
                  config: "MatchConfig | None" = None, until: int | None = None,
                  probes: Iterable[int] = (), resync: bool | None = None,
                  on_state: Any = None) -> Recon:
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
    ``ms`` (clone it to fork)."""
    from bloonsim.match import actions as A
    from bloonsim.match.snapshot import clone_state
    from bloonsim.trace import diff as D
    from bloonsim.trace import inputs as I

    t0 = time.perf_counter()
    rs = is_resync(rec, resync) and (config is None or bool(config.spectator))
    cfg = config or record_config(rec, gd, resync=resync)
    off = int(rec.get("tick_offset") or 0)
    wanted = sorted({int(t) for t in want})
    pset = {int(t) for t in probes}
    stop = int(until) if until is not None else max(wanted + sorted(pset) + [0])
    if rs:
        from bloonsim.replay.record import mirror_inputs

        actions = list(mirror_inputs(rec)) + list(actions)  # mirror inputs first inside a tick (stable sort)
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
        if t == stop:
            break
        n0 = len(ms.action_results)
        match.step()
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


def fidelity(rec: dict[str, Any], recon: Recon, tick: int) -> dict[str, Any]:
    """The fidelity of the state at engine tick ``tick`` (module docstring): ``ok``, the reasons, the deviations of
    the last samples (sim - record) per player."""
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
        for row in rows:
            d = sample_dev(recon, s, row)
            if d is None:
                continue
            n += 1
            dl, dc = d
            if abs(dl) > abs(worst_l):
                worst_l = dl
            if abs(dc) > abs(worst_c):
                worst_c = dc
            if abs(dl) > lives_tol(row[3]):
                reasons.append(f"player {s} lives {int(row[3]) + dl} vs recorded {int(row[3])} at record tick "
                               f"{int(row[0])}")
            if abs(dc) > max(CASH_TOL_ABS, CASH_TOL_REL * abs(float(row[1]))):
                reasons.append(f"player {s} cash {float(row[1]) + dc:.0f} vs recorded {float(row[1]):.0f} at record "
                               f"tick {int(row[0])}")
        dev[str(s)] = {"samples": n, "lives": int(worst_l), "cash": round(worst_c, 1)}
    if recon.resync and recon.leaked:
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
# scores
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


def _plan(line: dict[str, Any], fs: "MatchState", gd: "GameData") -> Any:
    from bloonsim.trace.humanpos import recorded_plan

    ev = line.get("event")
    if not ev:
        return None
    return recorded_plan({**ev, "sends": fill_waves(ev.get("sends") or [], gd)}, fs, gd)


#: [dec-kill-human] the defender models of the kill question: "d9" the finder's default reactions at the first
#: spawn (the committed 2026-10-31 numbers), "human" the pro reaction model (``decision.humanreact``)
KILL_MODELS = ("d9", "human")


def kill_model_kwargs(model: str, line: dict[str, Any], plan: Any, gd: "GameData") -> dict[str, Any]:
    """``find_kill`` keyword arguments of the defender model ``model`` at a rush position (:data:`KILL_MODELS`)."""
    if model == "d9":
        return {}
    if model != "human":
        raise ValueError(f"unknown kill model {model!r} (one of {KILL_MODELS})")
    from bloonsim.decision import humanreact as HR

    d = int(line["event"]["defender"])
    lo = (line.get("loadouts") or [[], []])[d] or None
    return HR.finder_kwargs(HR.load_model(), cls=HR.threat_class(plan.sends, gd), loadout=lo, gd=gd)


def score_kill(line: dict[str, Any], fs: "MatchState", gd: "GameData", *, forks: int = KILL_FORKS,
               kill_model: str = "d9") -> dict[str, Any]:
    """``find_kill`` on the recorded rush from the attacker's side vs the recorded outcome of the rush window
    (``kill_model``: the defender model, :data:`KILL_MODELS`)."""
    from bloonsim.decision.killfinder import KillBudget, find_kill

    ev = line["event"]
    d = int(ev["defender"])
    plan = _plan(line, fs, gd)
    o = ev["outcome"]
    rec = {"died": bool(o["died"]), "lives_lost": o["lives_lost"], "lives_before": o["lives_before"]}
    if plan is None:
        return {"status": "unjudged", "why": "no recorded sends", "recorded": rec}
    cash = max(float(fs.players[1 - d].cash), float(plan.cost) + 1.0)
    res = find_kill(fs, d, [plan], KillBudget(max_forks=int(forks)), gd=gd, sim_s=FORK_SIM_S, attacker_cash=cash,
                    **kill_model_kwargs(kill_model, line, plan, gd))
    pv = res.evaluated[0] if res.evaluated else None
    out: dict[str, Any] = {"recorded": rec, "verdict": res.verdict, "forks": res.forks, "wall_s": round(res.wall_s, 3),
                           "plan": plan.key, "plan_cost": round(float(plan.cost), 1), "attacker_cash": round(cash, 1),
                           "replay_lost": _replay_lost(line, d)}
    if pv is None or pv.verdict in ("error", "unresolved", "pruned"):
        out.update(status="unjudged", why=f"fork {pv.verdict if pv else 'missing'}")
        return out
    out.update(fork_verdict=pv.verdict, lives_taken=int(pv.lives_taken), robust=pv.robust,
               fork_end=int(pv.end_tick), fork_leak=pv.leak_tick, fork_death=pv.death_tick,
               reactions=dict(pv.reactions), rejected=list(pv.rejected)[:4], note=pv.note)
    from bloonsim.trace.humanpos import _lost_until

    pred = res.verdict == "kill"
    out["predicted_lethal"] = pred
    out["status"] = "agree" if pred == rec["died"] else "disagree"
    out["leak_agree"] = (int(pv.lives_taken) > 0) == (int(rec["lives_lost"] or 0) > 0)
    # the recorded loss up to the fork's own end (the finder's horizon): the like-for-like lives comparison
    in_fork = _lost_until(ev, int(pv.end_tick))
    out["recorded_in_fork"] = in_fork
    out["lives_error"] = int(pv.lives_taken) - int(in_fork if in_fork is not None else rec["lives_lost"] or 0)
    out["lives_error_window"] = int(pv.lives_taken) - int(rec["lives_lost"] or 0)
    dt = o.get("death_tick")
    out["horizon_cut"] = bool(rec["died"] and dt is not None and int(dt) >= int(pv.end_tick))
    return out


def threat_keys(behaviour: Any) -> tuple[int, str, int | None]:
    """[dec-threat-classes] (vote size, vote rule, None or the round -> tolerance function's marker) of a behaviour
    name for :func:`score_vuln`: ``threat.rng_samples`` / ``threat.vote`` (``thinks.threat_vote``, default 1 /
    strict) and whether ``leak_tolerance.source`` is ``profile`` (1) or not (None). Champion 0: (1, "strict", None),
    today's score exactly."""
    if not behaviour:
        return 1, "strict", None
    from bloonsim.decision.behaviour import behaviour_source
    from bloonsim.decision.thinks import threat_vote

    b = behaviour_source(behaviour)
    k, rule = threat_vote(b, 1)
    return k, rule, (1 if str(b.get("leak_tolerance.source", "table")) == "profile" else None)


def _vuln_report(fs: "MatchState", d: int, plan: Any, gd: "GameData", *, forks: int, cash: float, tolerance: int,
                 k: int, rule: str) -> tuple[Any, dict[str, Any] | None]:
    """The finder's report on ``plan`` (None: the baseline only): a direct ``find_vulnerabilities`` with ``k`` 1, a
    THREAT query with the ``k``-sample vote otherwise (``queries._vote_threat``, ``rule``); (report, vote)."""
    from bloonsim.decision.reactions import ReactionConfig, ReactionPolicy
    from bloonsim.decision.vulnfinder import VulnBudget, find_vulnerabilities

    pol = ReactionPolicy(gd, d, ReactionConfig())
    plans = [plan] if plan is not None else []
    if int(k) <= 1:
        return find_vulnerabilities(fs, d, plans, pol, VulnBudget(max_forks=int(forks)), gd=gd, opp_cash=cash,
                                    tolerance=int(tolerance), sim_s=FORK_SIM_S), None
    from bloonsim.decision.queries import Budget, Query, QuerySpec

    params: dict[str, Any] = {"me": d, "plans": plans, "policy": pol, "opp_cash": cash, "tolerance": int(tolerance),
                              "sim_s": FORK_SIM_S}
    if rule != "strict":
        params["vote_rule"] = rule
    q = Query.run(fs, QuerySpec("THREAT", params, Budget(int(forks), VulnBudget().max_ticks), rng_samples=int(k)),
                  gd=gd)
    return q.answer, q.vote


def score_vuln(line: dict[str, Any], fs: "MatchState", gd: "GameData", *, forks: int = VULN_FORKS,
               behaviour: Any = None) -> dict[str, Any]:
    """``find_vulnerabilities`` from the defender's side on the recorded sends (none: the no-rush baseline) vs the
    recorded lives lost (tolerance 0: any life lost is a leak). [dec-threat-classes] ``behaviour``: its
    ``threat.rng_samples`` / ``threat.vote`` vote the verdict (:func:`threat_keys`); with ``leak_tolerance.source =
    profile`` the row also carries ``tol``: the same question at the profile's tolerance of the position's round
    (predicted: the finder breaks beyond it; recorded: the defender lost more than it)."""
    ev = line["event"]
    d = int(ev["defender"])
    plan = _plan(line, fs, gd)
    o = ev["outcome"]
    leaked = int(o["lives_lost"] or 0) > 0
    rec = {"leaked": leaked, "lives_lost": o["lives_lost"], "died": bool(o["died"])}
    k, rule, prof = threat_keys(behaviour if behaviour not in (None, "default") else None)
    cash = max(float(fs.players[1 - d].cash), (float(plan.cost) + 1.0) if plan is not None else 0.0)
    rep, vote = _vuln_report(fs, d, plan, gd, forks=forks, cash=cash, tolerance=0, k=k, rule=rule)
    out = _vuln_row(rep, plan, rec, leaked, line, d, o)
    if vote is not None:
        out["vote"] = {"samples": vote.get("samples"), "rule": vote.get("rule", "strict"),
                       "changed": list(vote.get("changed") or [])}
    if prof is not None:
        from bloonsim.decision.profiles import load_profile

        tol = int(_tolerance_at(load_profile().tolerance_table(), int(line.get("round") or 0)))
        rep_t = rep if tol == 0 else _vuln_report(fs, d, plan, gd, forks=forks, cash=cash, tolerance=tol, k=k,
                                                  rule=rule)[0]
        lost = int(o["lives_lost"] or 0)
        row_t = _vuln_row(rep_t, plan, {**rec, "leaked": lost > tol}, lost > tol, line, d, o, tolerance=tol)
        out["tol"] = {"tolerance": tol, "status": row_t.get("status"),
                      "predicted_leak": row_t.get("predicted_leak"), "recorded_leak": lost > tol,
                      "verdict": row_t.get("verdict")}
    return out


def _tolerance_at(table: str, round_: int) -> int:
    from bloonsim.decision.config import leak_tolerance

    return leak_tolerance(table, round_)


def _vuln_row(rep: Any, plan: Any, rec: dict[str, Any], leaked: bool, line: dict[str, Any], d: int,
              o: dict[str, Any], tolerance: int = 0) -> dict[str, Any]:
    """One vulnerability score row of a report (``score_vuln``; ``tolerance``: the baseline's natural leaks above it
    are a predicted leak)."""
    out: dict[str, Any] = {"recorded": rec, "forks": rep.forks, "wall_s": round(rep.wall_s, 3),
                           "baseline_lost": int(rep.baseline_lost), "already": bool(rep.already),
                           "plan": plan.key if plan is not None else None, "replay_lost": _replay_lost(line, d)}
    if plan is None:
        pred = bool(rep.already or rep.baseline_lost > int(tolerance))
        out.update(predicted_leak=pred, predicted_leak_bare=pred, verdict="baseline",
                   lives_pred=int(rep.baseline_lost))
    else:
        v = rep.vulns[0] if rep.vulns else None
        if v is None or v.verdict not in ("held", "broken", "dead"):
            out.update(status="unjudged", why=f"verdict {v.verdict if v else 'missing'}")
            return out
        base = v.base
        o2 = v.outcome or v.base
        out.update(verdict=v.verdict, held_by=v.held_by,
                   predicted_leak=v.verdict in ("broken", "dead"),
                   predicted_leak_bare=bool(base is not None and (base.lives_lost > int(tolerance)
                                                                  or base.verdict != "held")),
                   lives_pred=int(o2.lives_lost) if o2 is not None else None,
                   lives_pred_bare=int(base.lives_lost) if base is not None else None)
    out["status"] = "agree" if out["predicted_leak"] == leaked else "disagree"
    out["bare_agree"] = out["predicted_leak_bare"] == leaked
    if out.get("lives_pred_bare", out.get("lives_pred")) is not None:
        out["lives_error"] = int(out.get("lives_pred_bare", out.get("lives_pred"))) - int(o["lives_lost"] or 0)
    return out


def _replay_lost(line: dict[str, Any], defender: int) -> int | None:
    """Lives the defender lost in the forward replay of the recorded inputs over the event's window (the engine with
    the human's own play: separates an engine difference from a finder difference)."""
    so = (line.get("sim_outcome") or {}).get("event")
    return None if so is None else int(so[int(defender)])


class _Recorder:
    """Wraps the SearchPlayer: records every non-empty ``act`` result with its tick."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.emitted: list[tuple[int, list[Any]]] = []

    def reset(self, info: Any) -> None:
        self.inner.reset(info)

    def act(self, obs: Any) -> Sequence[Any]:
        acts = list(self.inner.act(obs) or ())
        if acts:
            self.emitted.append((int(obs.tick), acts))
        return acts


class _Idle:
    def reset(self, info: Any) -> None:
        pass

    def act(self, obs: Any) -> Sequence[Any]:
        return ()


def human_key(action: dict[str, Any]) -> tuple[str, str]:
    """(kind, tower type) of a recorded decision."""
    return ("place" if action["type"] == "PlaceTower" else "upgrade", str(action.get("tower_type")))


def _cand_type(c: dict[str, Any]) -> str:
    return " ".join(str(c.get(k) or "") for k in ("kind", "key", "label", "source"))


def position_loadout(line: dict[str, Any], rec: dict[str, Any] | None = None) -> tuple[str, ...] | None:
    """[follow-loadout] The actor's loadout at a position: the first ``loadouts.SELECTABLE`` towers the recorded
    player chose (a longer list's extra tower is the lobby's lottery roll), from the position line's ``loadouts``
    (written by :func:`position_line`) or, for a file built before that field, the record's ``players[actor].towers``.
    None = the record has no such loadout (fewer towers)."""
    from bloonsim.decision.loadouts import SELECTABLE

    me = int(line["actor"])
    los = line.get("loadouts")
    towers: Sequence[Any] = ()
    if los and me < len(los) and los[me]:
        towers = los[me]
    elif rec is not None:
        ps = [p for p in rec.get("players") or () if int(p.get("slot", -1)) == me] or \
            list(rec.get("players") or ())[me:me + 1]
        towers = (ps[0].get("towers") or ()) if ps else ()
    out = tuple(str(t) for t in towers)[:SELECTABLE]
    return out if len(out) == SELECTABLE else None


def follow_seat(player: Any, towers: Sequence[str]) -> bool:
    """[follow-loadout] Make the seated decision player play ``towers`` and the pro line of ``(map, towers)``
    (``loadouts.follow``; call before ``reset``). A player without a ``Planner`` gets one of its base strategy first
    (as ``loadouts.follow`` builds it), also when its strategy already brings that loadout: the yardstick asks what
    the pro line plays (``Planner.line_for(map, towers)``), and ``follow`` alone would leave such a player on its
    strategy's build order."""
    from bloonsim.decision.loadouts import follow

    if getattr(player, "line_planner", None) is None:
        from bloonsim.decision.planner import Planner

        player.line_planner = Planner(fallback=str(player.scfg.base))
    return follow(player, towers)


def score_decision(line: dict[str, Any], fs: "MatchState", gd: "GameData", *, behaviour: str = "default",
                   window_s: int | None = None, preset_name: str = DECISION_PRESET, follow_loadout: bool = False,
                   towers: Sequence[str] | None = None) -> dict[str, Any]:
    """The SearchPlayer (``behaviour``) in the actor's seat at the position for ``window_s`` seconds (None:
    :data:`DECISION_WINDOW_S`), the opponent idle: its first build action vs the human's, and where the human's tower
    type sits in its candidate rows.

    [follow-loadout] ``follow_loadout``: the seat plays the actor's recorded loadout (``towers``, else
    :func:`position_loadout` of the line) and its pro line (:func:`follow_seat`, before the player's ``reset``); the
    row's ``loadout`` says what was followed (``towers`` None: the position has no loadout, the seat plays its
    strategy's fixed loadout as with ``follow_loadout`` False). False (default): the bare seat, rows unchanged."""
    from bloonsim.decision.config import preset
    from bloonsim.decision.declog import MemorySink
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.match import actions as A
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players
    from bloonsim.match.snapshot import clone_state

    t0 = time.perf_counter()
    me = int(line["actor"])
    act = line["action"]
    scfg = dataclasses.replace(preset(preset_name), behaviour=str(behaviour))
    sink = MemorySink()
    p = SearchPlayer(scfg, gd=gd, log_sink=sink)
    p.log_match_id = line["pid"]
    lo: dict[str, Any] | None = None
    if follow_loadout:
        tw = tuple(towers) if towers else position_loadout(line)
        lo = {"towers": list(tw) if tw else None, "following": bool(tw) and follow_seat(p, tw)}
    rec = _Recorder(p)
    m = Match.from_state(clone_state(fs), gd)
    p.bind_match(m, me)
    players: list[Any] = [_Idle(), _Idle()]
    players[me] = rec
    slots = tuple(PlayerSlot(player=x, decision_period_ticks=DECISION_PERIOD) for x in players)
    start_players(m, slots)  # type: ignore[arg-type]
    if lo is not None:
        lo["line"] = getattr(p.line_planner, "source", None) if p.line_planner is not None else None
    S = int(m.state.tick)
    end = S + int(DECISION_WINDOW_S if window_s is None else window_s) * 60
    first = None
    while m.result is None and m.state.tick < end and first is None:
        drive(m, slots, DECISION_PERIOD)  # type: ignore[arg-type]
        for tick, acts in rec.emitted:
            for a in acts:
                if isinstance(a, (A.PlaceTower, A.UpgradeTower)):
                    first = (tick, a)
                    break
            if first is not None:
                break
    if p.log is not None:
        p.log.close()
    out: dict[str, Any] = {"human": {"kind": human_key(act)[0], "tower": human_key(act)[1], "x": act.get("x"),
                                     "y": act.get("y"), "path": act.get("path"), "tick": S},
                           "wall_s": None}
    if lo is not None:
        out["loadout"] = lo
    if first is None:
        out["bot"] = None
    else:
        tick, a = first
        if isinstance(a, A.PlaceTower):
            bot = {"kind": "place", "tower": a.tower, "x": round(float(a.x), 1), "y": round(float(a.y), 1),
                   "tick": tick}
        else:
            tw = fs.sides[me].towers.get(int(a.tower_id))
            if tw is None:  # placed by the bot inside the window
                tw = m.state.sides[me].towers.get(int(a.tower_id))
            bot = {"kind": "upgrade", "tower": tw.type_name if tw is not None else None, "path": int(a.path),
                   "tick": tick, "x": round(float(tw.x), 1) if tw is not None else None,
                   "y": round(float(tw.y), 1) if tw is not None else None}
        out["bot"] = bot
    h = out["human"]
    b = out["bot"]
    out["same_kind"] = bool(b and b["kind"] == h["kind"])
    out["same_tower"] = bool(b and b["tower"] == h["tower"])
    out["timing_delta_s"] = round((b["tick"] - S) / 60.0, 2) if b else None
    if b and b["kind"] == "place" and h["kind"] == "place" and h["x"] is not None:
        out["spot_px"] = round(math.hypot(b["x"] - float(h["x"]), b["y"] - float(h["y"])), 1)
    if b and b["kind"] == "upgrade" and h["kind"] == "upgrade":
        out["same_path"] = b.get("path") == h.get("path")
    # the human's tower type in the candidate rows of the decisions in the window (first decision that lists it)
    rank = None
    n_dec = 0
    first_rows: list[dict[str, Any]] = []
    for r in sink.records:
        if r.get("type") != "decision":
            continue
        rows = r.get("candidates") or []
        if not rows:
            continue
        n_dec += 1
        if not first_rows:
            first_rows = rows
        for c in rows:
            if h["tower"] and h["tower"] in _cand_type(c) and (h["kind"] == "place") == ("place" in _cand_type(c)
                                                                                         or "new" in _cand_type(c)):
                rank = int(c.get("rank", 0))
                break
        if rank is not None:
            break
    out["decisions"] = n_dec
    out["candidates_first"] = [{k: c.get(k) for k in ("kind", "key", "rank", "open")} for c in first_rows[:12]]
    out["in_candidates"] = rank is not None
    out["candidate_rank"] = rank
    out["status"] = "agree" if out["same_tower"] and out["same_kind"] else ("unjudged" if b is None else "disagree")
    out["wall_s"] = round(time.perf_counter() - t0, 2)
    return out


def score_position(line: dict[str, Any], ms: "MatchState", gd: "GameData", *, behaviour: str = "default",
                   follow_loadout: bool = False, towers: Sequence[str] | None = None,
                   kill_model: str = "d9") -> dict[str, Any]:
    """Every verdict of one position (module docstring "Scores"); errors are results. [follow-loadout]
    ``follow_loadout`` / ``towers``: :func:`score_decision`'s; a decision position without a loadout is scored with
    the bare seat and marked ``no_loadout``."""
    fs = fork_base(ms)
    out: dict[str, Any] = {"pid": line["pid"], "kind": line["kind"]}
    if follow_loadout and line["kind"] in DECISION_KINDS.values():
        towers = tuple(towers) if towers else position_loadout(line)
        if not towers:
            out["no_loadout"] = True
    t0 = time.perf_counter()
    try:
        if line["kind"] == "rush":
            out["kill"] = score_kill(line, fs, gd, kill_model=kill_model)
            out["vuln"] = score_vuln(line, fs, gd, behaviour=behaviour)
        elif line["kind"] == "leak":
            out["vuln"] = score_vuln(line, fs, gd, behaviour=behaviour)
        else:
            out["decision"] = score_decision(line, fs, gd, behaviour=behaviour, follow_loadout=follow_loadout,
                                             towers=towers)
    except Exception as e:  # noqa: BLE001 - one position's failure is a result
        import traceback

        out["error"] = f"{type(e).__name__}: {e}"
        out["traceback"] = traceback.format_exc()[-1500:]
    out["wall_s"] = round(time.perf_counter() - t0, 2)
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


def choose(lines: Sequence[dict[str, Any]], max_positions: int) -> list[dict[str, Any]]:
    """The scored subset: the high-fidelity, natively forkable positions, at most ``max_positions``, shared evenly
    over the kinds (a kind's unused share goes to the others), spread over each kind's list (match, tick order)."""
    ok = [x for x in lines if x.get("low_fidelity") is False and x.get("native") is None]
    by: dict[str, list[dict[str, Any]]] = {k: [x for x in ok if x["kind"] == k] for k in KINDS}
    quota = {k: 0 for k in KINDS}
    left = int(max_positions)
    while left > 0 and any(quota[k] < len(by[k]) for k in KINDS):
        for k in KINDS:
            if left > 0 and quota[k] < len(by[k]):
                quota[k] += 1
                left -= 1
    out = []
    for k in KINDS:
        out += [by[k][i] for i in _spread(len(by[k]), quota[k])]
    return sorted(out, key=lambda x: (x["match_id"], x["tick"], x["pid"]))


# ------------------------------------------------------------------------------------------------------------------
# report
# ------------------------------------------------------------------------------------------------------------------

def _pr(rows: Sequence[tuple[bool, bool]]) -> dict[str, Any]:
    """precision / recall / accuracy of (predicted, recorded) booleans."""
    tp = sum(1 for p, r in rows if p and r)
    fp = sum(1 for p, r in rows if p and not r)
    fn = sum(1 for p, r in rows if not p and r)
    tn = sum(1 for p, r in rows if not p and not r)
    n = len(rows)
    return {"n": n, "tp": tp, "fp": fp, "fn": fn, "tn": tn,
            "precision": round(tp / (tp + fp), 3) if tp + fp else None,
            "recall": round(tp / (tp + fn), 3) if tp + fn else None,
            "accuracy": round((tp + tn) / n, 3) if n else None}


def _mean(xs: Iterable[float | None]) -> float | None:
    v = [float(x) for x in xs if x is not None]
    return round(sum(v) / len(v), 2) if v else None


def _median(xs: Iterable[float | None]) -> float | None:
    v = sorted(float(x) for x in xs if x is not None)
    if not v:
        return None
    n = len(v)
    return round(v[n // 2] if n % 2 else 0.5 * (v[n // 2 - 1] + v[n // 2]), 2)


def metrics(scored: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """The per-kind metrics of a list of score rows."""
    kill = [s["kill"] for s in scored if s.get("kill") and s["kill"].get("status") in ("agree", "disagree")]
    vuln_r = [s["vuln"] for s in scored if s["kind"] == "rush" and s.get("vuln")
              and s["vuln"].get("status") in ("agree", "disagree")]
    vuln_l = [s["vuln"] for s in scored if s["kind"] == "leak" and s.get("vuln")
              and s["vuln"].get("status") in ("agree", "disagree")]
    out: dict[str, Any] = {}
    out["kill"] = {"lethal": _pr([(k["predicted_lethal"], k["recorded"]["died"]) for k in kill]),
                   "leak": _pr([(k["lives_taken"] > 0, int(k["recorded"]["lives_lost"] or 0) > 0) for k in kill]),
                   "lives_mae": _mean(abs(k["lives_error"]) for k in kill),
                   "lives_bias": _mean(k["lives_error"] for k in kill),
                   "horizon_cut": sum(1 for k in kill if k.get("horizon_cut") and not k["predicted_lethal"]),
                   "unjudged": sum(1 for s in scored if s.get("kill") and s["kill"].get("status") == "unjudged")}
    allv = vuln_r + vuln_l
    out["vuln"] = {"with_reactions": _pr([(v["predicted_leak"], v["recorded"]["leaked"]) for v in allv]),
                   "bare": _pr([(v["predicted_leak_bare"], v["recorded"]["leaked"]) for v in allv]),
                   "rush_positions": _pr([(v["predicted_leak"], v["recorded"]["leaked"]) for v in vuln_r]),
                   "leak_positions_recall": _pr([(v["predicted_leak"], v["recorded"]["leaked"]) for v in vuln_l]),
                   "lives_mae_bare": _mean(abs(v["lives_error"]) for v in allv if v.get("lives_error") is not None),
                   "unjudged": sum(1 for s in scored if s.get("vuln") and s["vuln"].get("status") == "unjudged")}
    # [dec-threat-classes] the behaviour's profile tolerance (score_vuln "tol"): breaks beyond it vs lost more than it
    tolv = [s["vuln"]["tol"] for s in scored if s.get("vuln") and (s["vuln"].get("tol") or {}).get("status")
            in ("agree", "disagree")]
    if tolv:
        out["vuln"]["profile_tolerance"] = _pr([(t["predicted_leak"], t["recorded_leak"]) for t in tolv])
    voted = [s["vuln"]["vote"] for s in scored if s.get("vuln") and s["vuln"].get("vote")]
    if voted:
        out["vuln"]["vote"] = {"samples": voted[0].get("samples"), "rule": voted[0].get("rule"),
                               "changed": sum(1 for v in voted if v.get("changed"))}
    for kind in ("place", "upgrade"):
        d = [x for s, x in ((s, s.get("decision")) for s in scored) if x and s["kind"] == kind]
        acted = [x for x in d if x.get("bot")]
        out[kind] = {"n": len(d), "bot_acted": len(acted),
                     "same_kind": _rate([x["same_kind"] for x in acted]),
                     "same_tower": _rate([x["same_tower"] for x in acted]),
                     "spot_px_median": _median(x.get("spot_px") for x in acted if x["same_tower"]),
                     "spot_px_mean": _mean(x.get("spot_px") for x in acted if x["same_tower"]),
                     "timing_delta_s_median": _median(x["timing_delta_s"] for x in acted),
                     "in_candidates": _rate([x["in_candidates"] for x in d]),
                     "candidate_rank_median": _median(x["candidate_rank"] for x in d if x["candidate_rank"] is not None)}
        if kind == "upgrade":
            out[kind]["same_path"] = _rate([x.get("same_path") for x in acted if x["same_tower"]
                                            and x.get("same_path") is not None])
    out["errors"] = sum(1 for s in scored if s.get("error"))
    return out


def _rate(xs: Sequence[Any]) -> dict[str, Any]:
    v = [bool(x) for x in xs if x is not None]
    return {"n": len(v), "rate": round(sum(v) / len(v), 3) if v else None}
