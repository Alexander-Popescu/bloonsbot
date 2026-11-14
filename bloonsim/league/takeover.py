"""Seat takeover and the play line (``docs/league/DESIGN.md`` §8, M1): the bot takes a pro's seat in the middle of
his recorded match and plays two rounds; the other seat keeps playing its recorded inputs.

    tools/league.py takeover build [--limit N] [--procs P] [--force] [--match MID ...]
    tools/league.py takeover list [--limit N]
    tools/league.py takeover run (--pid PID ... | --sample K) [--version ID|worktree] [--bot tables] [--tier fast]
                                 [--procs P] [--out FILE] [--rerun] [--cap SECONDS]
    tools/league.py takeover one --pid PID [--version ID|worktree] [--bot tables] [--tier fast] [--out FILE] [--no-b]
                                 [--decision-log FILE.jsonl[.gz]] [--allow-hash-seed] [--params JSON]
    tools/league.py takeover stage --champion ID --challenger ID [--n 60] [--no-play] [--procs 3]
    tools/league.py takeover rejudge --version ID [--tier fast]

A takeover result is a filter (verdict stage 1, :func:`position_stage`) and a report line; it is never a win or a
loss counted anywhere else.

**Positions** (:func:`build_positions`; files under ``positions/`` of the league dir). For every pool seat, the
``paths.POOL_POSITIONS`` rows of that seat at round starts (the row at the round's start tick + 1,
``trace.positions``) with ``fidelity.ok``, round :data:`MIN_ROUND` or later, whose window end ``E`` (the row at the
start of round + 2) exists, is ``fidelity.ok`` and lies before the record's last tick. Up to :data:`PER_WINNER` per
winner seat and :data:`PER_LOSER` per other seat, spread with ``propos._spread``. Per record one
``trace.positions.replay(rec, ..., want=[S...])`` (the replay the rows were read from: [base-replay] the base game when
the folder's index entry says ``replay: base``, else the resync replay of the v6 records and inputs). Before a state
is kept it is checked against the row at ``S`` for both players (cash, lives, income, towers with tiers): a difference drops the position (``start_mismatch``, printed). Each state is
stored with ``fork.pool.dumps`` as ``positions/states/<match>_<S>.bin`` (shared by both seats); the record's lines are
``positions/parts/<match>.jsonl`` (one ``record`` line, then one ``position`` line per position): ``{pid, match_id,
slot, won, S, E, round, band, map, ..., start: the seat at S, pro: {lives, income, cash, def_value, value, alive} at
E, lost: his lives lost S..E, next: the v6 row's next, first: his first move (below), self: the self check}``. One
process per record (``version.game_cmd``), ``--procs`` at a time. A forced rebuild (``--force``) removes the old
result rows of that record's positions (:func:`clear_results`).

**Usable positions** (coordinator 2026-11-12; :func:`unusable_reason`). Each position is also played at build with
the seat's OWN recorded inputs from ``S`` to ``E`` on the run's loop (no bot) and judged against his record at ``E``
like the bot (:func:`compare_pro`): the self check. A position is not usable when the self check fails or crashed (the
simulator does not reproduce that window: the pro himself would "lose" it), or when the seat's loadout holds a
tower of ``paths.POOL_EXCLUDE_TOWERS`` (the manual-aim towers: the live bot plays none). Unusable positions stay in the index with
the reason; they are in neither the fixed set nor a sample. The fixed filter set of the verdict
(:func:`fixed_set`) is :data:`FIXED_N` usable positions starting in rounds 1-15 (:data:`FIXED_BANDS`), even over the
three bands (round robin), each band in winner-weighted sha1 order (a winner's position draws
:data:`FIXED_WINNER_DRAWS` keys). Later positions are for ``run --sample`` only. The set is fixed only once every
record is built.

**Cap.** A position process over :data:`POSITION_CAP_S` seconds is stopped with its process group by the parent; its
row says ``timeout`` (``ok`` None, not dead) and is left out of the stage's comparison and counted in its note. A
SIGTERM to the parent stops its children the same way (:func:`run_procs`), without rows.

**A run** (:func:`run_position`). The state is loaded, ``propos.fork_base`` (a participant's configuration, auto-collect
off), the league's visibility preset ``memory`` and the C++ core; the seat's state is checked again against the
index line (cash, lives, income, towers; a difference is the row's ``start_diff`` and the row is a crash). It is
driven on a ``fast.Rollout`` with ``game.py``'s loop (the bot every :data:`game.BOT_PERIOD_TICKS` ticks, its actions
:data:`game.REACTION_DELAY_TICKS` later; the pro every tick, no delay). The bot (``bots.make_bot`` with the seat's
loadout, the version's bot and params, seed ``sha1(pid)``) takes ``slot``; the other slot is
:class:`TakeoverProPlayer`: his inputs from ``S`` on, his earlier placement ordinals bound at his first observation to
his standing towers of the same type within :data:`BIND_PX` px (latest placement first), the rest marked sold. Play to
``E`` (or a death).

**Compared with the pro at E** (his v6 row at ``E``; coordinator 2026-11-12: income bought is priced): ``ok`` when
the bot is alive if he was, its lives >= his - :data:`OK_LIVES_SLACK`, and its wealth >= :data:`OK_WEALTH_FRAC` x his,
``wealth = cash + every tower's sell value + income x expected remaining payouts`` (:func:`wealth_of`; the payouts
left after ``E`` = the seat-weighted mean of ``(game end - E) / payout interval`` over the pool's games that end after
``E``, :func:`remaining_payouts`; the interval is ``GiveCashTimer``, ``data/rules.py`` ``give_cash_timer``, paid in
``match/economy.py`` ``process_income``). The same formula for both, computed at compare time from a summary's cash,
towers and income (:func:`judge`), so older rows are judged by the current measure. The old cash + board value stays
in the row as ``value_board`` (report only). From a seat that did not win also ``survived``: alive at ``E`` where he lost :data:`SURVIVE_LOST` or more lives over ``S..E``
or died (else None).

**Play line.** A move is the first input of a type in :data:`MOVE_TYPES` (targeting changes and banana clicks are not
moves) within :data:`PLAY_WINDOW_TICKS` of ``S``, classed farm (an eco tower placed or upgraded) / tower / upgrade /
send / other, else hold. The bot's from its submissions; the pro's from his recorded actions (``first``; the v6 row's
``next`` is kept beside it but also counts targeting changes, which the bot's class never does). Same class = agree.
Where they differ a second run B: the seat's own recorded inputs (:class:`TakeoverProPlayer` on the seat) up to and
including the tick of his first move after ``S`` (any distance; none before ``E``: the whole window), then the bot
(reset at that tick); ``run`` only, never in the stage. A against B: better / equal / worse by lives, then by wealth
(equal within
:data:`EQUAL_FRAC`); ``clearly_worse`` = A dead where B lives, or A :data:`CLEARLY_WORSE_LIVES` or more lives below B.

**Result row** (``positions/results/<version id>/<tier>.jsonl``, one per pid, appended by the process that ran it):
``{schema, pid, version, tier, ok, survived, bot: {...}, pro: {...}, first_move: {bot, pro, agree, ...}, b, play,
clearly_worse, digest, start_diff, wall_s, crash}``. A crash (or a process without a row: the parent writes the crash
row) is ``ok: false`` with the bot dead.

**Stage** (:func:`position_stage`, design §6 stage 1): champion and challenger each play the fixed set at the fast
tier, run A only (missing rows only; :data:`STAGE_PROCS` processes, fewer when ``runner.read_cores() //
TIERS[tier]["workers"]`` is smaller); on the pids both have without a timeout, ``ok`` judged at compare time: fail
when the challenger's ``ok`` count is more than :data:`STAGE_OK_SLACK` below the champion's, or it dies in more than
:data:`STAGE_DEATH_SLACK` positions where the champion lived. No positions built: the stage passes.
``takeover rejudge --version ID`` judges a version's rows on disk by the current measure (no game).

Processes: ``version.game_cmd`` / ``game_env`` (``python3 -P -s``, ``PYTHONHASHSEED=0``); a position process refuses
to play (a crash row) when string hashes are not fixed (``game.hash_seed_problem``).
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import math
import os
import signal
import subprocess
import sys
import time
import traceback
from collections import Counter
from pathlib import Path
from typing import Any, Mapping, Sequence

from bloonsim.league import paths
from bloonsim.players.pro import ProReplayPlayer, _Series

SCHEMA_POSITION = "league-takeover-position/1"
SCHEMA_RESULT = "league-takeover/1"
#: positions/ sub-folders
PARTS = "parts"
STATES = "states"
RESULTS = "results"
#: a position starts at round MIN_ROUND or later and runs SPAN_ROUNDS rounds (E = the start of round + SPAN_ROUNDS)
MIN_ROUND = 3
SPAN_ROUNDS = 2
#: positions per winner's seat / per other seat
PER_WINNER = 3
PER_LOSER = 2
#: the verdict's fixed filter set: FIXED_N usable positions starting in FIXED_BANDS, even over the bands (round robin),
#: each band in winner-weighted sha1 order (:func:`fixed_set`); later positions are for ``run --sample`` only
FIXED_N = 60
FIXED_BANDS = ("1-5", "6-10", "11-15")
#: a winner's position gets this many draws in the weighted order (the pool's weights: winner 2, other 1)
FIXED_WINNER_DRAWS = 2
#: the pro's earlier placements bind to his standing towers of the same type within this distance (px)
BIND_PX = 1.0
#: compared with the pro at E
OK_LIVES_SLACK = 3
#: wealth (cash + sell values + income x expected remaining payouts) at least this share of his (the old value
#: check's tolerance)
OK_WEALTH_FRAC = 0.90
#: from a seat that did not win: "survived" is judged where he lost this many lives over S..E (or died)
SURVIVE_LOST = 20
#: play line: a move within this many ticks of S
PLAY_WINDOW_TICKS = 300
#: the input types that are moves (no targeting changes, no banana clicks)
MOVE_TYPES = ("PlaceTower", "UpgradeTower", "SellTower", "SendBloons", "ActivatePower", "UseAbility", "WithdrawBank")
#: eco towers (``trace.positions.ECO_TOWERS``)
ECO_TOWERS = ("BananaFarm", "MonkeyBank")
#: run A against run B: equal when income + value differ by at most this share of B's
EQUAL_FRAC = 0.01
CLEARLY_WORSE_LIVES = 10
#: stage 1 (design §6)
STAGE_OK_SLACK = 2
STAGE_DEATH_SLACK = 1
STAGE_TIER = "fast"
#: the stage plays this many positions at a time (each also runs the tier's lab workers), run A only
STAGE_PROCS = 3
#: a position process over this many seconds is stopped by the parent: its row says ``timeout`` (not ok, not dead,
#: left out of the comparison)
POSITION_CAP_S = 120
#: a build process over this many seconds is stopped
BUILD_TIMEOUT_S = 30 * 60
#: the parent polls its processes this often
POLL_S = 0.5
#: the start check's tolerance on cash / income (the v6 rows round to cents)
START_TOL = 0.5
CRASH_TAIL = 600


def _say(msg: str) -> None:
    print(msg, flush=True)


def _sha1(s: str) -> str:
    return hashlib.sha1(str(s).encode("utf-8")).hexdigest()


def _r2(x: Any) -> float | None:
    return None if x is None else round(float(x), 2)


def positions_dir() -> Path:
    return paths.path(paths.POSITIONS)


def part_path(mid: str) -> Path:
    return positions_dir() / PARTS / f"{mid}.jsonl"


def state_path(mid: str, S: int) -> Path:
    return positions_dir() / STATES / f"{mid}_{int(S)}.bin"


def results_path(vid: str, tier: str) -> Path:
    return positions_dir() / RESULTS / str(vid) / f"{tier}.jsonl"


def _write_lines(path: Path, lines: Sequence[Mapping[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text("".join(json.dumps(x, sort_keys=True, separators=(",", ":"), default=str) + "\n"
                           for x in lines), encoding="utf-8")
    os.replace(tmp, path)


def _read_lines(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    out = []
    with open(path, encoding="utf-8") as fh:
        for raw in fh:
            raw = raw.strip()
            if not raw:
                continue
            try:
                out.append(json.loads(raw))
            except ValueError:
                continue
    return out


# ------------------------------------------------------------------------------------------------------------------
# the dataset
# ------------------------------------------------------------------------------------------------------------------
def dataset_dir() -> Path:
    """The pool's dataset (``pool.json`` ``dataset.path``), else the default one."""
    from bloonsim.league import pool as P

    try:
        p = (P.load_pool().get("dataset") or {}).get("path")
    except (OSError, ValueError):
        p = None
    if p:
        return Path(p)
    from bloonsim.trace.dataset import default_dataset_dir

    return Path(default_dataset_dir())


def find_record(ds: Path, mid: str) -> tuple[dict[str, Any], Path]:
    """(the record, the dataset dir holding its inputs): [records-dataset] the ``paths.PRO_RECORDS_DATASET`` folder when
    it holds the record (``paths.records_dataset``), else the v6 re-extraction (``positions_v6/dataset``) before the
    main dataset, as ``trace.positions.load_records`` overlays them. Reads ``matches.jsonl`` line by line. The
    ``positions_v6`` rows the positions are checked against stay the pool dataset's (:func:`v6_rows`)."""
    from bloonsim.trace import dataset as DS
    from bloonsim.trace import positions as PS

    first = paths.records_dataset(ds, mid)
    dirs = [Path(ds) / PS.POSITIONS_V6 / PS.V6_DATASET, Path(ds)]
    if Path(first) != Path(ds):
        dirs.insert(0, Path(first))
    for d in dirs:
        f = d / DS.MATCHES
        if not f.is_file():
            continue
        with open(f, encoding="utf-8") as fh:
            for raw in fh:
                if mid not in raw:
                    continue
                r = json.loads(raw)
                if str(r.get("match_id")) == mid:
                    return r, d
    raise KeyError(f"record {mid} is in neither {Path(ds) / PS.POSITIONS_V6 / PS.V6_DATASET} nor {ds}")


def v6_rows(ds: Path, mid: str) -> dict[tuple[int, int], dict[str, Any]]:
    """(engine tick, player) -> the ``positions_v6`` row."""
    from bloonsim.trace import positions as PS

    f = Path(ds) / paths.POOL_POSITIONS / f"{mid}.jsonl"
    if not f.is_file():
        return {}
    return {(int(r["tick"]), int(r["player"])): r for r in PS.iter_rows(f)}


def _ok(row: Mapping[str, Any] | None) -> bool:
    return bool(row) and bool((row.get("fidelity") or {}).get("ok"))  # type: ignore[union-attr]


def move_class(typ: str | None, tower_type: str | None) -> str:
    """farm (an eco tower placed or upgraded) / tower / upgrade / send / other (module docstring)."""
    if typ == "PlaceTower":
        return "farm" if tower_type in ECO_TOWERS else "tower"
    if typ == "UpgradeTower":
        return "farm" if tower_type in ECO_TOWERS else "upgrade"
    if typ == "SendBloons":
        return "send"
    return "other"


def first_move(rec: Mapping[str, Any], slot: int, S: int, E: int) -> dict[str, Any]:
    """The seat's first recorded move at or after ``S`` (engine ticks): ``{type, tick, tower_type, class}`` with
    ``class`` "hold" when it is not within :data:`PLAY_WINDOW_TICKS` of ``S``; ``tick`` None when there is none
    before ``E``."""
    off = int(rec.get("tick_offset") or 0)
    best = None
    for a in rec.get("actions") or []:
        if int(a.get("p", -1)) != int(slot) or a.get("type") not in MOVE_TYPES:
            continue
        t = int(a["tick"]) - off
        if t < int(S) or t >= int(E):
            continue
        if best is None or t < best[0]:
            best = (t, a)
    if best is None:
        return {"type": None, "tick": None, "tower_type": None, "class": "hold"}
    t, a = best
    cls = move_class(a.get("type"), a.get("tower_type")) if t - int(S) <= PLAY_WINDOW_TICKS else "hold"
    return {"type": a.get("type"), "tick": int(t), "tower_type": a.get("tower_type"), "class": cls}


def value_of(s: Mapping[str, Any], gd: Any) -> float:
    """Cash + the board value of every tower (``reference.tower_value``, eco towers included) of a summary: the
    row's ``value_board`` (report only; ``ok`` reads :func:`wealth_of`)."""
    from bloonsim.league.reference import tower_value

    return float(s.get("cash") or 0.0) + sum(float(tower_value(gd, str(t[0]), int(t[1]), int(t[2])))
                                             for t in s.get("towers") or [])


def sell_value_of(gd: Any, typ: str, p1: int, p2: int) -> float:
    """What selling a tower ``[type, p1, p2]`` pays, from the tower list alone: ``trunc(spent x SellPriceModifier)``
    (``engine.towers.sell_value``) with ``spent`` = its base and bought tiers at game-data prices x
    ``PriceModifier`` (``reference.tower_value``; the round price term and discounts are not in a tower list)."""
    from bloonsim.league.reference import tower_value

    r = gd.rules
    spent = float(tower_value(gd, typ, p1, p2)) * float(getattr(r, "price_modifier", 1.0) or 1.0)
    return float(math.trunc(spent * float(getattr(r, "sell_price_modifier", 1.0) or 1.0)))


_ENDS: list[tuple[int, int]] = []


def game_ends() -> list[tuple[int, int]]:
    """(game-end engine tick, seat weight) of every pool seat (weight 2 a winner's seat, else 1, as the pool
    weighs them); the end tick is the record's last tick (``positions_v6/_index.json`` ``last_tick``)."""
    if not _ENDS:
        from bloonsim.league import pool as P
        from bloonsim.trace import positions as PS

        index = PS.load_index(dataset_dir() / paths.POOL_POSITIONS)
        for s in P.load_pool()["seats"]:
            e = (index.get(str(s["match_id"])) or {}).get("last_tick")
            if e is not None:
                _ENDS.append((int(e), int(s.get("weight") or 1)))
    return _ENDS


def payout_ticks(gd: Any) -> float:
    """The income payout interval in ticks: ``GiveCashTimer`` (``data/rules.py`` ``give_cash_timer``, read by
    ``match/economy.py`` ``process_income``) x the tick rate (``decision_core.value.payout_ticks``, the one
    definition)."""
    from bloonsim.decision_core.value import payout_ticks as _pt

    return _pt(gd)


def remaining_payouts(E: int, gd: Any) -> float:
    """Expected income payouts left after tick ``E``: the seat-weighted mean of ``(end - E) / payout interval`` over
    the pool's games that end after ``E`` (0 when none does)."""
    num = den = 0.0
    for end, w in game_ends():
        if end > int(E):
            num += w * (end - int(E))
            den += w
    per = payout_ticks(gd)
    return (num / den) / per if den > 0 and per > 0 else 0.0


def wealth_of(s: Mapping[str, Any], gd: Any, E: int) -> float:
    """``cash + every tower's sell value + income x expected remaining payouts at E`` (:func:`sell_value_of`,
    :func:`remaining_payouts`): the same formula for the pro and the bot; read from a summary's cash, towers and
    income."""
    sell = sum(sell_value_of(gd, str(t[0]), int(t[1]), int(t[2])) for t in s.get("towers") or [])
    return float(s.get("cash") or 0.0) + sell + float(s.get("income") or 0.0) * remaining_payouts(int(E), gd)


def _summary(lives: int, income: Any, cash: float, board: Sequence[Sequence[Any]], gd: Any) -> dict[str, Any]:
    from bloonsim.league.reference import board_value

    dv = float(board_value(gd, board))
    s = {"lives": int(lives), "income": _r2(income or 0.0), "cash": _r2(cash), "def_value": _r2(dv),
         "alive": int(lives) > 0, "towers": sorted([str(t[0]), int(t[1]), int(t[2])] for t in board)}
    s["value_board"] = _r2(value_of(s, gd))
    return s


def seat_summary(row: Mapping[str, Any], gd: Any) -> dict[str, Any]:
    """A seat from its v6 row: lives, income, cash, defence value (eco towers left out), value (cash + every tower,
    :func:`value_of`), alive, towers ``[type, p1, p2]``."""
    return _summary(int((row.get("lives") or {}).get("me") or 0), (row.get("income") or {}).get("me"),
                    float((row.get("cash") or {}).get("me") or 0.0), (row.get("boards") or {}).get("me") or [], gd)


def state_summary(ms: Any, slot: int, gd: Any) -> dict[str, Any]:
    """The same fields read from a live state (``trace.positions._board``: towers of kind ``tower`` only)."""
    from bloonsim.trace.positions import _board

    p = ms.players[int(slot)]
    s = _summary(int(p.lives), p.income, float(p.cash), _board(ms, int(slot)), gd)
    s["alive"] = bool(s["alive"]) and not bool(getattr(p, "game_over", False))
    s["round"] = int(ms.round.current)
    return s


def start_diff(got: Mapping[str, Any], want: Mapping[str, Any]) -> list[str]:
    """Differences of a seat's state from its record row (cash, income, lives, towers with tiers)."""
    out = []
    for k in ("cash", "income"):
        if abs(float(got.get(k) or 0.0) - float(want.get(k) or 0.0)) > START_TOL:
            out.append(f"{k} {got.get(k)} != {want.get(k)}")
    if int(got.get("lives") or 0) != int(want.get("lives") or 0):
        out.append(f"lives {got.get('lives')} != {want.get('lives')}")
    if [list(t) for t in got.get("towers") or []] != [list(t) for t in want.get("towers") or []]:
        out.append(f"towers {got.get('towers')} != {want.get('towers')}")
    return out


def _band(rnd: int) -> str:
    from bloonsim.trace.positions import _band as band

    return band(int(rnd))


# ------------------------------------------------------------------------------------------------------------------
# building
# ------------------------------------------------------------------------------------------------------------------
def candidates(rec: Mapping[str, Any], rows: Mapping[tuple[int, int], Mapping[str, Any]], slot: int
               ) -> tuple[list[dict[str, Any]], Counter]:
    """The seat's candidate windows ``{S, E, round}`` (module docstring) and why the others were left out."""
    off = int(rec.get("tick_offset") or 0)
    last = int((rec.get("ticks") or [0, 0])[1]) - off
    starts: dict[int, int] = {}
    for r in rec.get("rounds") or []:
        s = (r.get("start") or [None])[0]
        if s is not None:
            starts[int(r["round"])] = int(s) - off + 1
    why: Counter = Counter()
    out = []
    for rnd in sorted(starts):
        if rnd < MIN_ROUND:
            continue
        S = starts[rnd]
        rs = rows.get((S, int(slot)))
        if rs is None:
            why["no v6 row at S"] += 1
            continue
        if not _ok(rs):
            why["S not fidelity.ok"] += 1
            continue
        if rs.get("native") is not None:
            why["S not native"] += 1
            continue
        E = starts.get(rnd + SPAN_ROUNDS)
        if E is None or E >= last:
            why["E after the record's end"] += 1
            continue
        re_ = rows.get((E, int(slot)))
        if re_ is None:
            why["no v6 row at E"] += 1
            continue
        if not _ok(re_):
            why["E not fidelity.ok"] += 1
            continue
        out.append({"S": int(S), "E": int(E), "round": int(rnd)})
    return out, why


def build_record(mid: str, seats: Sequence[Mapping[str, Any]], ds: Path) -> dict[str, Any]:
    """Build one record's positions (module docstring) and write its part file; returns the part's record line."""
    from bloonsim.fork.pool import dumps
    from bloonsim.trace import dataset as DS
    from bloonsim.trace import propos as PP

    t0 = time.perf_counter()
    rec, where = find_record(ds, mid)
    rows = v6_rows(ds, mid)
    gd = PP.game_data(rec)
    picks: list[dict[str, Any]] = []
    why: Counter = Counter()
    for seat in sorted(seats, key=lambda s: int(s["slot"])):
        slot = int(seat["slot"])
        cands, w = candidates(rec, rows, slot)
        why.update(w)
        k = PER_WINNER if seat.get("won") else PER_LOSER
        for i in PP._spread(len(cands), k):
            picks.append({**cands[i], "slot": slot, "seat": seat})
    head: dict[str, Any] = {"type": "record", "match_id": mid, "map": rec.get("map"), "positions": 0,
                            "candidates_left_out": dict(sorted(why.items())), "start_mismatch": [],
                            "inputs_dir": str(where)}
    lines: list[dict[str, Any]] = []
    if picks:
        from bloonsim.trace import positions as PS

        # [base-replay] the replay the rows were read from (the positions folder's index entry), so the states match
        base = PS.replay_of(PS.load_index(Path(ds) / paths.POOL_POSITIONS).get(mid))
        actions = None if base else DS.load_inputs(where, mid)[0]
        want = sorted({p["S"] for p in picks})
        recon = PS.replay(rec, actions, gd, want, base=base)
        head["replay_s"] = round(recon.wall_s, 2)
        for p in picks:
            S, E, slot = p["S"], p["E"], p["slot"]
            ms = recon.states.get(S)
            if ms is None:
                head["start_mismatch"].append(f"{mid}/{slot}@{S}: replay ended at {recon.end_tick}")
                continue
            diffs = []
            for s in (0, 1):
                d = start_diff(state_summary(ms, s, gd), seat_summary(rows[(S, s)], gd)) if (S, s) in rows else \
                    ["no v6 row"]
                diffs += [f"player {s} {x}" for x in d]
            if diffs:
                head["start_mismatch"].append(f"{mid}/{slot}@{S}: " + "; ".join(diffs))
                continue
            sp = state_path(mid, S)
            if not sp.is_file():
                sp.parent.mkdir(parents=True, exist_ok=True)
                tmp = sp.with_name(sp.name + ".tmp")
                tmp.write_bytes(dumps(ms, gd))
                os.replace(tmp, sp)
            rs, re_ = rows[(S, slot)], rows[(E, slot)]
            start = seat_summary(rs, gd)
            pro = seat_summary(re_, gd)
            seat = p["seat"]
            lines.append({
                "type": "position", "schema": SCHEMA_POSITION, "pid": f"{mid}/{slot}@{S}", "match_id": mid,
                "slot": slot, "seat": seat["seat"], "won": seat.get("won"), "S": S, "E": E, "round": p["round"],
                "band": _band(p["round"]), "map": rec.get("map"), "mode": rec.get("mode"),
                "ruleset": rec.get("ruleset"), "room": seat.get("room"), "side": seat.get("side"),
                "loadout": [str(t) for t in ms.config.loadouts[slot].towers],
                "state": str(sp.relative_to(positions_dir())), "inputs_dir": str(where),
                "start": start, "them_start": seat_summary(rows[(S, 1 - slot)], gd), "pro": pro,
                "lost": max(0, int(start["lives"]) - int(pro["lives"])),
                "next": rs.get("next"), "first": first_move(rec, slot, S, E)})
    # the self check: the seat's own recorded inputs from S to E on the same loop, against his record at E
    for x in lines:
        try:
            got = play_once(x, None, STAGE_TIER, handover=int(x["E"]))
            x["self"] = {**got["bot"], **compare_pro(got["bot"], x["pro"], gd, int(x["E"])),
                         "start_diff": got["start_diff"],
                         "seat_pro": got.get("seat_pro"), "opp": got.get("opp")}
        except Exception as e:  # noqa: BLE001 - recorded, the position stays
            x["self"] = {"ok": None, "crash": _crash_text(e)}
    head["positions"] = len(lines)
    head["wall_s"] = round(time.perf_counter() - t0, 2)
    _write_lines(part_path(mid), [head] + lines)
    return head


def load_index() -> list[dict[str, Any]]:
    """Every built position line, sorted by pid, with ``usable`` and ``unusable`` (the reason, None when usable:
    :func:`unusable_reason`) set."""
    d = positions_dir() / PARTS
    out: list[dict[str, Any]] = []
    if d.is_dir():
        for f in sorted(d.glob("*.jsonl")):
            out += [x for x in _read_lines(f) if x.get("type") == "position"]
    out.sort(key=lambda x: str(x["pid"]))
    for x in out:
        x["unusable"] = unusable_reason(x)
        x["usable"] = x["unusable"] is None
    return out


def by_pid(index: Sequence[Mapping[str, Any]] | None = None) -> dict[str, dict[str, Any]]:
    return {str(x["pid"]): dict(x) for x in (load_index() if index is None else index)}


_SEAT_TOWERS: dict[str, list[str]] = {}


def loadout_of(x: Mapping[str, Any]) -> list[str]:
    """The seat's loadout: the index line's ``loadout`` (the state's), else the pool seat's towers."""
    if x.get("loadout"):
        return [str(t) for t in x["loadout"]]
    if not _SEAT_TOWERS:
        from bloonsim.league import pool as P

        _SEAT_TOWERS.update({str(s["seat"]): list(s.get("towers_full") or s["towers"])
                             for s in P.load_pool()["seats"]})
    return list(_SEAT_TOWERS.get(str(x.get("seat")), []))


def unusable_reason(x: Mapping[str, Any]) -> str | None:
    """Why a position is not usable, None when it is: the seat's loadout holds a tower of
    ``paths.POOL_EXCLUDE_TOWERS`` (the manual-aim towers: the live bot plays none, and their recorded aims replayed
    open loop pop far less than the real game); the self check crashed or failed (the seat's own recorded inputs do
    not reach his record at ``E`` on the run's loop, :func:`compare_pro` computed here from the stored summaries: the
    simulator does not reproduce that window, so the position measures nothing about the bot)."""
    # [pool-roles] a position replays the seat's own recorded play: the simulated uses' switch
    manual = [t for t in loadout_of(x) if t in paths.POOL_EXCLUDE_TOWERS_AS_OPPONENT]
    if manual:
        return f"manual-aim tower in the loadout ({', '.join(manual)})"
    s = x.get("self") or {}
    if s.get("crash") or "lives" not in s or not x.get("pro"):
        return "self check crashed or missing"
    if not compare_pro(s, x["pro"], game_data_of(x), int(x["E"]))["ok"]:
        return "self check failed"
    return None


def usable(x: Mapping[str, Any]) -> bool:
    """:func:`unusable_reason` is None (read from the line when :func:`load_index` set it)."""
    if "usable" in x:
        return bool(x["usable"])
    return unusable_reason(x) is None


def _weighted_order(xs: Sequence[Mapping[str, Any]]) -> list[str]:
    """pids in winner-weighted sha1 order: a winner's position draws :data:`FIXED_WINNER_DRAWS` keys
    ``sha1(pid#k)``, another one key; ordered by each pid's smallest key."""
    keyed = []
    for x in xs:
        pid = str(x["pid"])
        n = FIXED_WINNER_DRAWS if x.get("won") else 1
        keyed.append((min(_sha1(f"{pid}#{k}") for k in range(n)), pid))
    return [p for _k, p in sorted(keyed)]


def fixed_set(index: Sequence[Mapping[str, Any]] | None = None, n: int = FIXED_N) -> list[str]:
    """The verdict's filter set: ``n`` usable pids starting in :data:`FIXED_BANDS`, even over the bands (round robin
    over the bands, each in :func:`_weighted_order`; a band that runs out leaves its turns to the others)."""
    xs = [x for x in (load_index() if index is None else index) if usable(x) and str(x.get("band")) in FIXED_BANDS]
    lists = [_weighted_order([x for x in xs if str(x["band"]) == b]) for b in FIXED_BANDS]
    out: list[str] = []
    i = 0
    while len(out) < max(0, int(n)) and any(i < len(l) for l in lists):
        for l in lists:
            if i < len(l) and len(out) < int(n):
                out.append(l[i])
        i += 1
    return out


def sample_by_band(index: Sequence[Mapping[str, Any]], k: int) -> list[str]:
    """``k`` usable pids spread over round bands: round robin over the bands (lowest first), each band in
    ``sha1(pid)`` order."""
    bands: dict[str, list[str]] = {}
    for x in index:
        if not usable(x):
            continue
        bands.setdefault(str(x["band"]), []).append(str(x["pid"]))
    order = sorted(bands, key=lambda b: int(b.split("-")[0]))
    for b in order:
        bands[b].sort(key=lambda p: (_sha1(p), p))
    out: list[str] = []
    i = 0
    while len(out) < k and any(i < len(bands[b]) for b in order):
        for b in order:
            if i < len(bands[b]) and len(out) < k:
                out.append(bands[b][i])
        i += 1
    return out


class _Proc:
    def __init__(self, key: Any, proc: subprocess.Popen, log: Path, fh: Any) -> None:
        self.key, self.proc, self.log, self.fh = key, proc, log, fh
        self.t0 = time.monotonic()


def _kill(p: _Proc) -> None:
    try:
        os.killpg(p.proc.pid, signal.SIGKILL)
    except (OSError, ProcessLookupError):
        try:
            p.proc.kill()
        except OSError:
            pass
    try:
        p.proc.wait(timeout=30)
    except subprocess.TimeoutExpired:
        pass


def _tail(p: Path, n: int = CRASH_TAIL) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")[-n:]
    except OSError:
        return ""


def run_procs(jobs: Sequence[tuple[Any, list[str], Path]], procs: int, timeout_s: float,
              done: Any = None) -> dict[Any, Any]:
    """Run ``(key, cmd, log)`` jobs ``procs`` at a time (``version.game_env``, own process groups); returns key ->
    exit code (``"timeout"`` for a stopped one). ``done(key, rc, log)`` is called as each ends."""
    from bloonsim.league import version as V

    todo = list(jobs)
    running: list[_Proc] = []
    out: dict[Any, Any] = {}
    old_term: Any = None
    try:  # a SIGTERM to this process stops its children too (the ``finally`` below)
        old_term = signal.signal(signal.SIGTERM, _on_term)
    except ValueError:  # not the main thread
        old_term = None
    try:
        while todo or running:
            while todo and len(running) < max(1, int(procs)):
                key, cmd, log = todo.pop(0)
                log.parent.mkdir(parents=True, exist_ok=True)
                fh = open(log, "wb")
                p = subprocess.Popen(cmd, stdout=fh, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                     start_new_session=True, env=V.game_env())
                running.append(_Proc(key, p, log, fh))
            time.sleep(POLL_S)
            for p in list(running):
                rc: Any = p.proc.poll()
                if rc is None and time.monotonic() - p.t0 > timeout_s:
                    _kill(p)
                    rc = "timeout"
                if rc is None:
                    continue
                running.remove(p)
                try:
                    p.fh.close()
                except OSError:
                    pass
                out[p.key] = rc
                if done is not None:
                    done(p.key, rc, p.log)
    finally:
        for p in running:
            _kill(p)
            try:
                p.fh.close()
            except OSError:
                pass
        if old_term is not None:
            try:
                signal.signal(signal.SIGTERM, old_term)
            except ValueError:
                pass
    return out


def _on_term(_sig: int, _frame: Any) -> None:
    raise SystemExit(143)


def _seats_by_match() -> dict[str, list[dict[str, Any]]]:
    from bloonsim.league import pool as P

    out: dict[str, list[dict[str, Any]]] = {}
    for s in P.load_pool()["seats"]:
        out.setdefault(str(s["match_id"]), []).append(s)
    return out


def build_positions(workers: int, limit: int | None = None, force: bool = False,
                    matches: Sequence[str] | None = None) -> list[dict[str, Any]]:
    """Build the positions of the pool's records (module docstring), ``workers`` processes at a time; records are
    taken in ``sha1(match_id)`` order (``limit``: the first N; ``matches``: these only); a record with a part file is
    skipped unless ``force``. Returns the record lines of the records built now."""
    from bloonsim.league import version as V
    from bloonsim.league.game import repo_root

    seats = _seats_by_match()
    mids = sorted(seats, key=lambda m: (_sha1(m), m))
    if matches:
        want = set(matches)
        mids = [m for m in mids if m in want]
    if limit is not None:
        mids = mids[: max(0, int(limit))]
    todo = [m for m in mids if force or not part_path(m).is_file()]
    _say(f"takeover build: {len(mids)} record(s) chosen, {len(mids) - len(todo)} already built, {len(todo)} to build, "
         f"{workers} at a time")
    logs = positions_dir() / "logs"
    root = repo_root()
    jobs = [(m, V.game_cmd(root, "tools/league.py", "takeover", "build-one", "--match", m), logs / f"build_{m}.out")
            for m in todo]
    heads: list[dict[str, Any]] = []

    def done(mid: str, rc: Any, log: Path) -> None:
        head = next((x for x in _read_lines(part_path(mid)) if x.get("type") == "record"), None)
        if rc != 0 or head is None:
            _say(f"  {mid}: FAILED (exit {rc}): {_tail(log, 400).strip()}")
            return
        heads.append(head)
        _say(f"  {mid} {head.get('map')}: {head['positions']} position(s), replay {head.get('replay_s')} s, wall "
             f"{head.get('wall_s')} s" + (f"; START MISMATCH {head['start_mismatch']}" if head.get("start_mismatch")
                                          else ""))

    rebuilt = [m for m in todo if part_path(m).is_file()]
    if rebuilt:
        n = clear_results(rebuilt)
        _say(f"takeover build: {len(rebuilt)} record(s) rebuilt; {n} old result row(s) of their positions removed")
    t0 = time.monotonic()
    run_procs(jobs, workers, BUILD_TIMEOUT_S, done)
    _say(f"takeover build: {len(todo)} record(s) in {time.monotonic() - t0:.0f} s")
    for line in index_summary(load_index()):
        _say(line)
    return heads


def clear_results(mids: Sequence[str]) -> int:
    """Remove the result rows of every version whose pid belongs to one of ``mids`` (a rebuilt record's positions
    may differ); returns how many rows went."""
    d = positions_dir() / RESULTS
    if not d.is_dir():
        return 0
    pre = tuple(f"{m}/" for m in mids)
    n = 0
    for f in sorted(d.glob("*/*.jsonl")):
        rows = _read_lines(f)
        keep = [r for r in rows if not str(r.get("pid")).startswith(pre)]
        if len(keep) != len(rows):
            n += len(rows) - len(keep)
            _write_lines(f, keep)
    return n


def index_summary(idx: Sequence[Mapping[str, Any]]) -> list[str]:
    """Printed lines: positions, usable, unusable by reason and the fixed set per round band; start mismatches."""
    fx = set(fixed_set(idx))
    bands = sorted({str(x["band"]) for x in idx}, key=lambda b: int(b.split("-")[0]))
    out = [f"takeover index: {len(idx)} position(s) in {len({x['match_id'] for x in idx})} record(s), "
           f"{sum(1 for x in idx if usable(x))} usable, {len(fx)} in the fixed set (bands {', '.join(FIXED_BANDS)})"]
    for b in bands:
        xs = [x for x in idx if str(x["band"]) == b]
        why = Counter(str(unusable_reason(x) if "unusable" not in x else x["unusable"]) for x in xs
                      if not usable(x))
        why_s = ", ".join(f"{k} {v}" for k, v in sorted(why.items())) or "-"
        out.append(f"  band {b}: {len(xs)} position(s), {sum(1 for x in xs if usable(x))} usable, "
                   f"{sum(1 for x in xs if str(x['pid']) in fx)} fixed; dropped: {why_s}")
    mism: list[str] = []
    d = positions_dir() / PARTS
    for f in sorted(d.glob("*.jsonl")) if d.is_dir() else []:
        for x in _read_lines(f):
            if x.get("type") == "record":
                mism += list(x.get("start_mismatch") or [])
    out.append(f"  start mismatches: {len(mism)}" + (f": {mism}" if mism else ""))
    return out


# ------------------------------------------------------------------------------------------------------------------
# the players
# ------------------------------------------------------------------------------------------------------------------
class TakeoverProPlayer(ProReplayPlayer):
    """A pro seat joined at ``start_tick`` (module docstring): his inputs before it are dropped; at his first
    observation each earlier placement ordinal binds (latest first) to a standing own tower of that type within
    :data:`BIND_PX` px; an ordinal with none is marked sold (later inputs on it are dropped as ``sold``)."""

    def __init__(self, *args: Any, start_tick: int, **kw: Any) -> None:
        super().__init__(*args, **kw)
        self.start_tick = int(start_tick)
        self._pre: list[Any] = []
        self._bound = False
        self.n_bound = self.n_gone = 0

    def reset(self, info: Any) -> None:
        super().reset(info)
        S = self.start_tick
        self._pre = [it for it in self._todo if it.tick < S and it.ordinal is not None]
        self._todo = [it for it in self._todo if it.tick >= S]
        # (i) re-path bursts: those before S are gone; a later burst whose series began before S heads a new series
        kept = []
        renamed: dict[int, Any] = {}
        for b in self._bursts:
            if b.tick < S:
                continue
            if id(b.series) in renamed:
                b.series = renamed[id(b.series)]
            if b.prev is not None and b.prev.tick < S:
                new = _Series()
                renamed[id(b.series)] = new
                b.series, b.prev, b.fired = new, None, b.tick
                self._todo.extend(b.items)
            kept.append(b)
        self._bursts = kept
        self._todo.sort(key=lambda it: (it.tick, it.idx))
        self._n_actions = len(self._todo) + sum(len(b.items) for b in self._bursts if b.prev is not None)
        self._bound = False
        self.n_bound = self.n_gone = 0

    def _bind_board(self, obs: Any) -> None:
        used: set[int] = set()
        for it in sorted(self._pre, key=lambda x: -int(x.ordinal)):
            a = it.action
            best, dist = None, BIND_PX
            for t in obs.my_board.towers or ():
                if t.kind != "tower" or t.type_name != a.tower or int(t.id) in used:
                    continue
                d = math.hypot(float(t.x) - float(a.x), float(t.y) - float(a.y))
                if d <= dist:
                    best, dist = int(t.id), d
            k = int(it.ordinal)
            if best is None:
                self._placed[k] = None
                self._sold.add(k)
                self.n_gone += 1
            else:
                self._placed[k] = best
                used.add(best)
                self.n_bound += 1

    def act(self, obs: Any) -> Sequence[Any]:
        if not self._bound and not obs.match_over:
            self._bind_board(obs)
            self._bound = True
        return super().act(obs)

    def stats(self) -> dict[str, Any]:
        return {**super().stats(), "bound": self.n_bound, "gone": self.n_gone, "start_tick": self.start_tick}


# ------------------------------------------------------------------------------------------------------------------
# one run
# ------------------------------------------------------------------------------------------------------------------
def _load_state(pos: Mapping[str, Any], gd: Any) -> Any:
    """The stored state of a position as the fork base of a run (module docstring "A run")."""
    from bloonsim.fork.pool import loads
    from bloonsim.match.config import visibility_preset
    from bloonsim.trace import propos as PP

    ms = loads((positions_dir() / str(pos["state"])).read_bytes(), gd)
    fs = PP.fork_base(ms)
    fs.config = dataclasses.replace(fs.config, visibility=visibility_preset("memory"), core="cpp_full")
    return fs


def _seed(pid: str) -> int:
    return int(_sha1(pid)[:8], 16)


def _bot_class(r: Any, slot: int, a: Any) -> tuple[str, str | None]:
    name = type(a).__name__
    tt = None
    if name == "PlaceTower":
        tt = a.tower
    elif name == "UpgradeTower":
        t = r.state.sides[int(slot)].towers.get(int(a.tower_id))
        tt = getattr(t, "type_name", None)
    return move_class(name, tt), tt


def play_once(pos: Mapping[str, Any], version: Mapping[str, Any], tier: str, handover: int | None = None,
              decision_log: str | Path | None = None) -> dict[str, Any]:
    """One run of a position: the bot in the seat from ``S`` (``handover`` None, run A) or the seat's recorded
    inputs until ``handover`` and the bot after it (run B); the other seat as recorded. Returns the bot seat at ``E``
    (:func:`state_summary`), its first move, digest and counters. Raises on failure. ``decision_log``: a ``.jsonl`` /
    ``.jsonl.gz`` path the bot's decision records are written to (``row.ForecastSink``, as ``league.py game`` keeps
    them); None (the stage): no sink."""
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.fast import Rollout
    from bloonsim.league.bots import close_bot, make_bot
    from bloonsim.league.game import BOT_PERIOD_TICKS, REACTION_DELAY_TICKS
    from bloonsim.league.row import ForecastSink
    from bloonsim.match.match import match_info
    from bloonsim.match.runner import PlayerSlot, start_players

    gd = load_game_data(None, str(pos["mode"]), str(pos["ruleset"]))
    fs = _load_state(pos, gd)
    slot, other = int(pos["slot"]), 1 - int(pos["slot"])
    S, E = int(pos["S"]), int(pos["E"])
    diff = start_diff(state_summary(fs, slot, gd), pos["start"])
    from bloonsim.trace.dataset import load_inputs

    actions, _ref = load_inputs(Path(str(pos["inputs_dir"])), str(pos["match_id"]))
    pro = TakeoverProPlayer(actions, slot=other, gd=gd, match_id=str(pos["match_id"]), side=None, start_tick=S)
    sink: Any = None
    if version is None:  # the seat's own inputs to E (the position's self check): no bot
        if handover is None or int(handover) < E:
            raise ValueError("play_once without a version needs handover >= E")
        bot: Any = None
    else:
        sink = ForecastSink(decision_log) if decision_log is not None else None
        bot = make_bot(str(version.get("bot") or "tables"), gd, tuple(fs.config.loadouts[slot].towers), tier,
                       _seed(str(pos["pid"])), version.get("params") or {}, sink)
        bot.log_match_id = f"takeover:{pos['pid']}"
    seat_pro = None
    if handover is not None:
        seat_pro = TakeoverProPlayer(actions, slot=slot, gd=gd, match_id=str(pos["match_id"]), side=None,
                                     start_tick=S)
    r = Rollout(fs, gd, copy=False, require_native=False)
    slots = [PlayerSlot(pro, decision_period_ticks=1, reaction_delay_ticks=0) for _ in (0, 1)]
    if seat_pro is None:
        slots[slot] = PlayerSlot(bot, decision_period_ticks=BOT_PERIOD_TICKS, reaction_delay_ticks=REACTION_DELAY_TICKS)
    else:
        slots[slot] = PlayerSlot(seat_pro, decision_period_ticks=1, reaction_delay_ticks=0)
    for i, s in enumerate(slots):
        bind = getattr(s.player, "bind_match", None)
        if bind is not None:
            bind(r, i)
    if seat_pro is not None and bot is not None and hasattr(bot, "bind_match"):
        bot.bind_match(r, slot)
    start_players(r, (slots[0], slots[1]))
    bot_on = seat_pro is None
    handed = S if bot_on else None
    first: dict[str, Any] | None = None
    n_bot = 0
    vis = r.config.visibility
    try:
        while r.tick < E and not r.over:
            t = r.tick
            if not bot_on and handover is not None and t > int(handover):
                bot.reset(match_info(r.state, gd, slot))
                slots[slot] = PlayerSlot(bot, decision_period_ticks=BOT_PERIOD_TICKS,
                                         reaction_delay_ticks=REACTION_DELAY_TICKS, next_decision_tick=t,
                                         last_observed_tick=t)
                bot_on, handed = True, t
            for i, s in enumerate(slots):
                if t < s.next_decision_tick:
                    continue
                obs = r.observe(i, vis[i], s.last_observed_tick)
                s.last_observed_tick = t
                acts = s.player.act(obs)
                if acts:
                    at = t + max(0, s.reaction_delay_ticks)
                    for a in acts:
                        r.submit(i, a, at_tick=at)
                        if i == slot and bot_on and s.player is bot and type(a).__name__ in MOVE_TYPES:
                            n_bot += 1
                            if first is None:
                                cls, tt = _bot_class(r, slot, a)
                                first = {"type": type(a).__name__, "tick": int(at), "tower_type": tt,
                                         "class": cls if at - S <= PLAY_WINDOW_TICKS else "hold"}
                s.next_decision_tick = t + max(1, s.decision_period_ticks)
            nxt = min(min(s.next_decision_tick for s in slots), E)
            if not bot_on and handover is not None:
                nxt = min(nxt, int(handover) + 1)
            r.step(max(1, nxt - t))
        ms = r.state
        out = {"bot": state_summary(ms, slot, gd), "tick": int(ms.tick), "over": bool(r.over),
               "first": first or {"type": None, "tick": None, "tower_type": None, "class": "hold"},
               "moves": n_bot, "handover": handed, "digest": r.digest(), "start_diff": diff,
               "opp": pro.stats(), "native": bool(r.is_native), "python_ticks": int(r.python_ticks)}
        if seat_pro is not None:
            out["seat_pro"] = seat_pro.stats()
        rep = bot.report() if bot is not None and hasattr(bot, "report") else {}
        out["forks"] = (rep or {}).get("forks_run")
        return out
    finally:
        if bot is not None:
            close_bot(bot)
        if sink is not None:
            sink.close()


def compare_pro(bot: Mapping[str, Any], pro: Mapping[str, Any], gd: Any, E: int) -> dict[str, Any]:
    """``ok`` and its parts (module docstring): alive if he was, lives >= his - :data:`OK_LIVES_SLACK`, wealth
    (:func:`wealth_of` at ``E``) >= :data:`OK_WEALTH_FRAC` x his; computed here from each summary's cash, towers and
    income. ``values`` = [bot, pro] ``value_board`` (:func:`value_of`, report only)."""
    alive_ok = bool(bot["alive"]) or not bool(pro["alive"])
    lives_ok = int(bot["lives"]) >= int(pro["lives"]) - OK_LIVES_SLACK
    wb, wp = wealth_of(bot, gd, E), wealth_of(pro, gd, E)
    wealth_ok = wb >= OK_WEALTH_FRAC * wp
    return {"ok": alive_ok and lives_ok and wealth_ok, "wealth": [_r2(wb), _r2(wp)],
            "values": [_r2(value_of(bot, gd)), _r2(value_of(pro, gd))],
            "parts": {"alive": alive_ok, "lives": lives_ok, "wealth": wealth_ok}}


_GD: dict[tuple[str, str], Any] = {}


def game_data_of(pos: Mapping[str, Any]) -> Any:
    """The position's game data (``load_game_data(None, mode, ruleset)``, cached per process)."""
    key = (str(pos.get("mode") or "Arena"), str(pos.get("ruleset") or "Default"))
    if key not in _GD:
        from bloonsim.data.gamedata import load_game_data

        _GD[key] = load_game_data(None, key[0], key[1])
    return _GD[key]


def compare_runs(a: Mapping[str, Any], b: Mapping[str, Any], gd: Any, E: int) -> tuple[str, bool]:
    """(better / equal / worse of run A against run B by lives, then wealth at ``E``; clearly worse)."""
    la, lb = int(a["lives"]) if a["alive"] else 0, int(b["lives"]) if b["alive"] else 0
    clearly = (not a["alive"] and bool(b["alive"])) or la <= lb - CLEARLY_WORSE_LIVES
    if la != lb:
        return ("better" if la > lb else "worse"), clearly
    va = wealth_of(a, gd, E)
    vb = wealth_of(b, gd, E)
    if abs(va - vb) <= EQUAL_FRAC * max(1.0, abs(vb)):
        return "equal", clearly
    return ("better" if va > vb else "worse"), clearly


def _crash_text(e: BaseException) -> str:
    return f"{type(e).__name__}: {e}"[:300] + "\n" + traceback.format_exc()[-CRASH_TAIL:]


def result_row(pos: Mapping[str, Any], version: Mapping[str, Any], tier: str, **kw: Any) -> dict[str, Any]:
    row = {"schema": SCHEMA_RESULT, "pid": pos.get("pid"), "version": version.get("id"),
           "commit": version.get("commit"), "bot": version.get("bot"), "tier": tier, "match_id": pos.get("match_id"),
           "slot": pos.get("slot"), "won": pos.get("won"), "map": pos.get("map"), "mode": pos.get("mode"),
           "ruleset": pos.get("ruleset"), "round": pos.get("round"),
           "band": pos.get("band"), "S": pos.get("S"), "E": pos.get("E"), "pro": pos.get("pro"), "ok": False,
           "parts": None, "survived": None, "bot_end": None, "first_move": None, "b": None, "play": None,
           "clearly_worse": None, "digest": None, "start_diff": None, "wall_s": None, "crash": None}
    row.update(kw)
    return row


def _log_b(path: str | Path) -> Path:
    """Run B's decision log next to run A's: ``x.jsonl(.gz)`` -> ``x.b.jsonl(.gz)``."""
    p = Path(path)
    name = p.name
    for ext in (".jsonl.gz", ".jsonl"):
        if name.endswith(ext):
            return p.with_name(name[: -len(ext)] + ".b" + ext)
    return p.with_name(name + ".b")


def run_position(pos: dict, version: dict, tier: str, run_b: bool = True,
                 decision_log: str | Path | None = None) -> dict:
    """Run one position for ``version`` at ``tier`` (run A; with ``run_b``, run B where the first moves differ) and
    return its result row (module docstring); never raises (a failure is a crash row: ``ok`` False, the bot dead).
    ``wall_a_s`` is run A's wall time alone. ``decision_log``: run A's decision log (run B's: :func:`_log_b`); None
    (the stage): none."""
    t0 = time.perf_counter()
    try:
        a = play_once(pos, version, tier, decision_log=decision_log)
        wall_a = round(time.perf_counter() - t0, 1)
        if a["start_diff"]:
            raise RuntimeError(f"StartMismatch: the seat at S differs from its record row: {a['start_diff']}")
        gd = game_data_of(pos)
        E = int(pos["E"])
        bot, pro = dict(a["bot"]), dict(pos["pro"])
        pro.pop("value", None)
        pro["value_board"] = _r2(value_of(pro, gd))
        cmp = compare_pro(bot, pro, gd, E)
        bot["wealth"], pro["wealth"] = cmp["wealth"]
        survived = None
        if not pos.get("won") and (int(pos.get("lost") or 0) >= SURVIVE_LOST or not pro["alive"]):
            survived = bool(bot["alive"])
        pf = dict(pos.get("first") or {})
        bf = a["first"]
        agree = pf.get("class") == bf.get("class")
        b = None
        play = clearly = None
        if not agree and run_b:
            hand = pf.get("tick")
            hand = int(hand) if hand is not None and int(hand) < E else E
            rb = play_once(pos, version, tier, handover=hand,
                           decision_log=_log_b(decision_log) if decision_log is not None else None)
            play, clearly = compare_runs(bot, rb["bot"], gd, E)
            b = {"bot_end": rb["bot"], "handover": rb["handover"], "first": rb["first"], "digest": rb["digest"],
                 "seat_pro": rb.get("seat_pro"), "forks": rb.get("forks")}
        return result_row(pos, version, tier, pro=pro, ok=cmp["ok"], parts=cmp["parts"], survived=survived, bot_end=bot,
                          first_move={"bot": bf, "pro": pf, "pro_next_v6": pos.get("next"), "agree": agree},
                          b=b, play=play, clearly_worse=clearly, digest=a["digest"], start_diff=a["start_diff"],
                          opp=a["opp"], forks=a.get("forks"), moves=a["moves"], end_tick=a["tick"],
                          native=a["native"], python_ticks=a["python_ticks"], run_b=bool(run_b),
                          self_ok=usable(pos), wall_a_s=wall_a, wall_s=round(time.perf_counter() - t0, 1))
    except Exception as e:  # noqa: BLE001 - a crash row
        return result_row(pos, version, tier, bot_end={"alive": False}, crash=_crash_text(e),
                          wall_s=round(time.perf_counter() - t0, 1))


def bot_alive(row: Mapping[str, Any]) -> bool:
    return bool(not row.get("crash") and (row.get("bot_end") or {}).get("alive"))


def judge(row: Mapping[str, Any], pos: Mapping[str, Any] | None = None) -> bool:
    """``ok`` of a result row by the current measure (:func:`compare_pro`), from the row's end state (cash, towers,
    income, lives) and the pro's; False for a crash, a timeout or a row without an end state."""
    b, p = row.get("bot_end") or {}, row.get("pro") or {}
    if row.get("crash") or timed_out(row) or "lives" not in b or "lives" not in p:
        return False
    src = pos if pos is not None else row
    return bool(compare_pro(b, p, game_data_of(src), int(row.get("E") or src["E"]))["ok"])


def timed_out(row: Mapping[str, Any] | None) -> bool:
    """A row the parent wrote when the position ran over its cap: not ok, not dead, left out of comparisons."""
    return bool(row) and bool(row.get("timeout"))  # type: ignore[union-attr]


def results_of(vid: str, tier: str) -> dict[str, dict[str, Any]]:
    """pid -> the first result row of ``vid`` at ``tier``."""
    out: dict[str, dict[str, Any]] = {}
    for x in _read_lines(results_path(vid, tier)):
        out.setdefault(str(x.get("pid")), x)
    return out


def run_positions(pids: Sequence[str], version: Mapping[str, Any], tier: str, procs: int,
                  out: Path | None = None, cap_s: float = POSITION_CAP_S,
                  run_b: bool = True) -> dict[str, dict[str, Any]]:
    """Run ``pids`` for ``version`` in its worktree, ``procs`` processes at a time; each process appends its row to
    ``out`` (default :func:`results_path`). A process over ``cap_s`` seconds is stopped with its process group (the
    path a SIGTERM to this process also takes, :func:`run_procs`) and gets a ``timeout`` row (``ok`` None, not dead);
    a process that ends without a row gets a crash row. Returns pid -> row (this call's)."""
    from bloonsim.league import version as V
    from bloonsim.league.row import append_row

    out = Path(out) if out is not None else results_path(str(version["id"]), tier)
    idx = by_pid()
    vid = str(version["id"])
    logs = positions_dir() / "logs" / _safe(vid)
    jobs = []
    # the working-tree version (``game.worktree_version``) is named "worktree" to the child, which builds it again
    wt = version.get("status") == "worktree"
    for pid in pids:
        args = ["tools/league.py", "takeover", "one", "--pid", pid, "--version", "worktree" if wt else vid,
                "--tier", tier, "--out", str(out)]
        if wt and version.get("bot"):
            args += ["--bot", str(version["bot"])]
        if not run_b:
            args += ["--no-b"]
        jobs.append((pid, V.game_cmd(str(version["worktree"]), *args), logs / f"{_safe(pid)}__{tier}.out"))
    got: dict[str, dict[str, Any]] = {}

    def done(pid: str, rc: Any, log: Path) -> None:
        row = None
        for x in _read_lines(out):
            if str(x.get("pid")) == pid and x.get("version") == vid and x.get("tier") == tier:
                row = x
        if row is None and rc == "timeout":
            row = result_row(idx.get(pid, {"pid": pid}), version, tier, ok=None, timeout=True,
                             wall_s=round(float(cap_s), 1), note=f"stopped by the parent at the {cap_s:g} s cap")
            append_row(out, row)
        elif row is None:
            row = result_row(idx.get(pid, {"pid": pid}), version, tier, bot_end={"alive": False},
                             crash=f"ProcessError: exit {rc} without a row\n" + _tail(log))
            append_row(out, row)
        got[pid] = row
        _say(line_of(row))

    run_procs(jobs, procs, cap_s, done)
    return got


def _safe(s: str) -> str:
    import re

    return re.sub(r"[^A-Za-z0-9_.-]+", "_", str(s))


def line_of(row: Mapping[str, Any]) -> str:
    """One printed line of a result row."""
    if row.get("crash"):
        return f"  {row.get('pid')} {row.get('map')} r{row.get('round')}: CRASH {str(row['crash']).splitlines()[0][:200]}"
    if timed_out(row):
        return f"  {row.get('pid')} {row.get('map')} r{row.get('round')}: TIMEOUT ({row.get('note')})"
    b, p = row.get("bot_end") or {}, row.get("pro") or {}
    fm = row.get("first_move") or {}
    s = (f"  {row.get('pid')} {row.get('map')} r{row.get('round')}-{int(row.get('round') or 0) + SPAN_ROUNDS} "
         f"{'winner' if row.get('won') else 'loser'}: pro lives {p.get('lives')} cash {p.get('cash')} income "
         f"{p.get('income')} wealth {p.get('wealth')} | bot lives {b.get('lives')} cash {b.get('cash')} income "
         f"{b.get('income')} wealth {b.get('wealth')}{'' if b.get('alive') else ' DEAD'} | ok {row.get('ok')} "
         f"{''.join(k[0] if v else '-' for k, v in (row.get('parts') or {}).items())}"
         + (f" survived {row.get('survived')}" if row.get("survived") is not None else "")
         + f" | first bot {(fm.get('bot') or {}).get('class')} pro {(fm.get('pro') or {}).get('class')}"
         + (f" B: {row.get('play')}{' CLEARLY WORSE' if row.get('clearly_worse') else ''}" if row.get("b") else "")
         + f" | pro self check {row.get('self_ok')} | wall {row.get('wall_s')} s")
    return s


# ------------------------------------------------------------------------------------------------------------------
# the verdict's stage 1
# ------------------------------------------------------------------------------------------------------------------
def position_stage(champ: dict, chal: dict, *, n: int = FIXED_N, play: bool = True, tier: str = STAGE_TIER,
                   procs: int | None = None) -> dict:
    """Design §6 stage 1 (module docstring); returns ``{pass, note, ...}`` (``verdict.position`` reads ``pass``).
    ``play`` False: judge the rows on disk only (a check by hand)."""
    from bloonsim.league import version as V
    from bloonsim.league.bots import TIERS

    idx = load_index()
    if not idx:
        return {"pass": True, "note": "no takeover positions built (tools/league.py takeover build): the stage passes"}
    pids = fixed_set(idx, n)
    notes = []
    if play:
        from bloonsim.league.runner import read_cores

        procs = max(1, min(int(procs if procs is not None else STAGE_PROCS),
                           read_cores() // int(TIERS[tier]["workers"])))
        for v in (champ, chal):
            have = results_of(str(v["id"]), tier)
            miss = [p for p in pids if p not in have]
            if not miss:
                continue
            why = V.worktree_ok(v) if v.get("status") != "worktree" else None
            if why is not None:
                notes.append(f"{v['id']} cannot play its {len(miss)} missing position(s): {why}")
                continue
            _say(f"position stage: {v['id']} plays {len(miss)} takeover position(s), run A only, {procs} at a time")
            run_positions(miss, v, tier, procs, run_b=False)
    ra, rb = results_of(str(champ["id"]), tier), results_of(str(chal["id"]), tier)
    both = [p for p in pids if p in ra and p in rb]
    timeouts = [sum(1 for p in pids if timed_out(r.get(p))) for r in (ra, rb)]
    # a timeout on either side leaves the position out of the comparison
    common = [p for p in both if not timed_out(ra[p]) and not timed_out(rb[p])]
    bp = by_pid(idx)
    # ok is judged here, at compare time, from each row's end state (:func:`judge`): rows written under an older
    # measure are judged by the current one
    ja = {p: judge(ra[p], bp.get(p)) for p in common}
    jb = {p: judge(rb[p], bp.get(p)) for p in common}
    ok_a = sum(1 for p in common if ja[p])
    ok_b = sum(1 for p in common if jb[p])
    deaths = [p for p in common if bot_alive(ra[p]) and not bot_alive(rb[p])]
    crashes = [sum(1 for p in common if r[p].get("crash")) for r in (ra, rb)]
    differ = [p for p in common if ja[p] != jb[p] or bot_alive(ra[p]) != bot_alive(rb[p])]
    fail_ok = ok_b < ok_a - STAGE_OK_SLACK
    fail_dead = len(deaths) > STAGE_DEATH_SLACK
    passed = bool(common) and not (fail_ok or fail_dead)
    if not common:
        passed = True
        notes.append("no position has rows of both versions: the stage passes")
    note = (f"takeover on {len(common)} of {len(pids)} fixed positions: ok {ok_b} (champion {ok_a}, fail below "
            f"{ok_a - STAGE_OK_SLACK}); dead where the champion lived {len(deaths)} (fail above {STAGE_DEATH_SLACK}); "
            f"crashes champion {crashes[0]} challenger {crashes[1]}; timeouts champion {timeouts[0]} challenger "
            f"{timeouts[1]} (left out); positions that differ (ok or alive) {len(differ)}"
            + ("; " + "; ".join(notes) if notes else ""))
    return {"pass": passed, "note": note, "positions": len(pids), "common": len(common), "ok_champion": ok_a,
            "ok_challenger": ok_b, "deaths_where_champion_lived": deaths, "crashes": crashes, "timeouts": timeouts,
            "differ": differ, "tier": tier}


def rejudge(vid: str, tier: str = STAGE_TIER) -> dict[str, Any]:
    """Judge the result rows of ``vid`` on disk by the current measure (:func:`judge`, no game) and print: rows,
    ok as stored and as judged now, the rows that failed on the old value check and how many pass now, the rows in
    the current fixed set, and the stage's expected wall from the rows' run-A times at :data:`STAGE_PROCS`."""
    rows = list(results_of(vid, tier).values())
    bp = by_pid()
    fx = set(fixed_set())
    rows = [r for r in rows if not r.get("crash") and not timed_out(r)]
    now = {str(r["pid"]): judge(r, bp.get(str(r["pid"]))) for r in rows}
    old_ok = [r for r in rows if r.get("ok")]
    old_value_fail = [r for r in rows if (r.get("parts") or {}).get("value") is False]
    pass_now = [r for r in old_value_fail if now[str(r["pid"])]]
    lost = [str(r["pid"]) for r in old_ok if not now[str(r["pid"])]]
    a_only = [float(r["wall_s"]) for r in rows if not r.get("b") and r.get("wall_s") is not None]
    a_known = [float(r.get("wall_a_s") or 0) for r in rows if r.get("wall_a_s") is not None]
    mean_a = (sum(a_known) / len(a_known)) if a_known else (sum(a_only) / len(a_only) if a_only else None)
    n_fixed = len(fx)
    _say(f"rejudge {vid} {tier}: {len(rows)} row(s) (crashes and timeouts left out)")
    _say(f"  ok as stored (old measure: lives, income, cash + board value): {len(old_ok)}")
    _say(f"  ok now (lives, wealth = cash + sell values + income x expected remaining payouts): "
         f"{sum(1 for v in now.values() if v)}")
    _say(f"  failed on the old value check: {len(old_value_fail)}; of those ok now: {len(pass_now)}"
         + (f" ({', '.join(str(r['pid']) for r in pass_now)})" if pass_now else ""))
    _say(f"  ok before, not ok now: {len(lost)}" + (f" ({', '.join(lost)})" if lost else ""))
    _say(f"  rows in the current fixed set: {sum(1 for r in rows if str(r['pid']) in fx)} of {n_fixed}")
    if mean_a is not None:
        src = "wall_a_s" if a_known else f"the {len(a_only)} rows without run B (wall = run A)"
        _say(f"  run A wall per position: mean {mean_a:.1f} s (from {src}); the stage's {FIXED_N} positions at "
             f"{STAGE_PROCS} at a time: about {FIXED_N * mean_a / STAGE_PROCS / 60:.1f} min per version")
    return {"rows": len(rows), "ok_old": len(old_ok), "ok_now": sum(1 for v in now.values() if v),
            "value_failed": len(old_value_fail), "value_failed_ok_now": len(pass_now), "lost": lost}


# ------------------------------------------------------------------------------------------------------------------
def _resolve(vid: str, bot: str | None) -> dict[str, Any]:
    from bloonsim.league.game import resolve_version

    return resolve_version(vid, bot)


def main(argv: Sequence[str] | None = None) -> int:
    """``tools/league.py takeover {build,build-one,list,run,one,stage} ...`` (module docstring)."""
    from bloonsim.league.bots import TIERS

    args = list(argv or [])
    cmd = args.pop(0) if args else "list"
    if cmd == "build":
        ap = argparse.ArgumentParser(prog="tools/league.py takeover build")
        ap.add_argument("--limit", type=int, default=None, help="the first N records by sha1(match_id)")
        ap.add_argument("--procs", type=int, default=8)
        ap.add_argument("--force", action="store_true", help="rebuild records already built")
        ap.add_argument("--match", action="append", default=None)
        a = ap.parse_args(args)
        build_positions(a.procs, a.limit, a.force, a.match)
        return 0
    if cmd == "build-one":
        ap = argparse.ArgumentParser(prog="tools/league.py takeover build-one")
        ap.add_argument("--match", required=True)
        a = ap.parse_args(args)
        seats = _seats_by_match().get(a.match)
        if not seats:
            print(f"{a.match}: no pool seat", file=sys.stderr)
            return 1
        head = build_record(a.match, seats, dataset_dir())
        print(json.dumps(head, sort_keys=True, default=str))
        return 0
    if cmd == "list":
        ap = argparse.ArgumentParser(prog="tools/league.py takeover list")
        ap.add_argument("--limit", type=int, default=20)
        a = ap.parse_args(args)
        idx = load_index()
        fx = set(fixed_set(idx))
        bp = by_pid(idx)
        for line in index_summary(idx):
            _say(line)
        order = [p for p in fixed_set(idx)] + sorted((p for p in bp if p not in fx), key=lambda p: (_sha1(p), p))
        _say(f"positions (F: the fixed set, in its order; then the rest in sha1 order), first {a.limit}:")
        for pid in order[: a.limit]:
            x = bp[pid]
            gd = game_data_of(x)
            sf = x.get("self") or {}
            _say(f"  {'F' if pid in fx else ' '} {pid} {x['map']} round {x['round']} band {x['band']} "
                 f"{'winner' if x.get('won') else 'loser'} "
                 f"pro at E: lives {x['pro']['lives']} income {x['pro']['income']} value "
                 f"{value_of(x['pro'], gd):.0f} first move {x['first'].get('class')} | self check lives "
                 f"{sf.get('lives')} income {sf.get('income')} value "
                 f"{value_of(sf, gd) if 'towers' in sf else None}"
                 + ("" if x["usable"] else f" | NOT USABLE: {x['unusable']}"))
        return 0
    if cmd in ("run", "one"):
        ap = argparse.ArgumentParser(prog=f"tools/league.py takeover {cmd}")
        ap.add_argument("--pid", action="append", default=None)
        ap.add_argument("--version", default="worktree")
        ap.add_argument("--bot", default=None, choices=("tables", "search"))
        ap.add_argument("--tier", default=STAGE_TIER, choices=sorted(TIERS))
        ap.add_argument("--out", default=None)
        if cmd == "run":
            ap.add_argument("--sample", type=int, default=None, help="K positions spread over round bands")
            ap.add_argument("--procs", type=int, default=None, help="default: cores // the tier's workers")
            ap.add_argument("--rerun", action="store_true", help="also positions with a row already")
            ap.add_argument("--cap", type=float, default=POSITION_CAP_S,
                            help="seconds per position before the parent stops it (a timeout row)")
        else:
            ap.add_argument("--allow-hash-seed", action="store_true",
                            help="play although string hashes are not fixed (under python3 -I); for reading only: "
                                 "needs --out outside positions/results/")
            ap.add_argument("--no-b", action="store_true", help="run A only (the stage)")
            ap.add_argument("--decision-log", default=None,
                            help="write the bot's decision records (.jsonl or .jsonl.gz) here; run B's to <name>.b.jsonl")
            ap.add_argument("--params", default=None,
                            help="with --version worktree: the version params as JSON ({\"core\": {...}}); for reading "
                                 "only: needs --out outside positions/results/")
        a = ap.parse_args(args)
        if cmd == "one":
            from bloonsim.league.game import hash_seed_problem, worktree_version
            from bloonsim.league.row import append_row

            version: dict[str, Any] = {"id": a.version, "bot": a.bot}
            pos: dict[str, Any] = {"pid": (a.pid or ["?"])[0]}
            hs = hash_seed_problem()
            reading_only = (hs is not None and a.allow_hash_seed) or a.params is not None
            if reading_only:
                res_dir = (positions_dir() / RESULTS).resolve()
                outp = Path(a.out).resolve() if a.out else None
                if outp is None or outp == res_dir or res_dir in outp.parents:
                    print("takeover one: a reading-only run (--allow-hash-seed with unfixed hashes, or --params) "
                          f"needs --out outside {res_dir}", file=sys.stderr)
                    return 1
            try:
                if hs is not None and not a.allow_hash_seed:
                    raise RuntimeError(hs)
                if a.params is not None:
                    if a.version != "worktree":
                        raise ValueError("--params only with --version worktree")
                    version = worktree_version(a.bot or "tables", json.loads(a.params))
                else:
                    version = _resolve(a.version, a.bot)
                pos = by_pid()[pos["pid"]]
                if a.decision_log:
                    Path(a.decision_log).parent.mkdir(parents=True, exist_ok=True)
                row = run_position(pos, version, a.tier, run_b=not a.no_b, decision_log=a.decision_log)
            except Exception as e:  # noqa: BLE001 - a crash row
                row = result_row(pos, version, a.tier, bot_end={"alive": False}, crash=_crash_text(e))
            if reading_only:
                row["reading_only"] = True
            out = Path(a.out) if a.out else results_path(str(version.get("id")), a.tier)
            append_row(out, row)
            print(line_of(row))
            return 0
        version = _resolve(a.version, a.bot)
        idx = load_index()
        if a.sample:
            pids = sample_by_band(idx, int(a.sample))
        else:
            pids = list(a.pid or [])
        unknown = [p for p in pids if p not in by_pid(idx)]
        if unknown or not pids:
            print(f"takeover run: unknown or no pid(s) {unknown} (tools/league.py takeover list)", file=sys.stderr)
            return 2
        out = Path(a.out) if a.out else results_path(str(version["id"]), a.tier)
        if not a.rerun:
            have = {str(x.get("pid")) for x in _read_lines(out) if x.get("version") == version["id"]}
            skip = [p for p in pids if p in have]
            if skip:
                _say(f"already run (--rerun plays them again): {skip}")
            pids = [p for p in pids if p not in have]
        if a.procs is None:
            from bloonsim.league.runner import read_cores

            procs = max(1, read_cores() // int(TIERS[a.tier]["workers"]))
        else:
            procs = max(1, int(a.procs))
        _say(f"takeover run: {version['id']} ({version.get('bot')}, {version['worktree']}) {a.tier} on {len(pids)} "
             f"position(s), {procs} at a time -> {out}")
        t0 = time.monotonic()
        got = run_positions(pids, version, a.tier, procs, out, cap_s=a.cap)
        _say(f"takeover run: {len(pids)} position(s) in {time.monotonic() - t0:.0f} s; "
             f"{sum(1 for r in got.values() if r.get('timeout'))} timeout(s) (cap {a.cap:g} s), "
             f"{sum(1 for r in got.values() if r.get('crash'))} crash(es)")
        return 0
    if cmd == "rejudge":
        ap = argparse.ArgumentParser(prog="tools/league.py takeover rejudge",
                                     description="Judge a version's result rows on disk by the current measure (no game)")
        ap.add_argument("--version", required=True, help="the results folder's version id, as written")
        ap.add_argument("--tier", default=STAGE_TIER, choices=sorted(TIERS))
        a = ap.parse_args(args)
        rejudge(a.version, a.tier)
        return 0
    if cmd == "stage":
        ap = argparse.ArgumentParser(prog="tools/league.py takeover stage")
        ap.add_argument("--champion", required=True)
        ap.add_argument("--challenger", required=True)
        ap.add_argument("--n", type=int, default=FIXED_N)
        ap.add_argument("--no-play", action="store_true", help="judge the rows on disk only")
        ap.add_argument("--procs", type=int, default=None, help="default: cores // the tier's workers")
        a = ap.parse_args(args)
        t0 = time.monotonic()
        def ver(vid: str) -> dict[str, Any]:
            try:
                return _resolve(vid, None)
            except (OSError, ValueError):
                if a.no_play:  # judging rows on disk: a results folder's id is enough
                    return {"id": vid, "status": "rows"}
                raise

        res = position_stage(ver(a.champion), ver(a.challenger), n=a.n, play=not a.no_play, procs=a.procs)
        _say(json.dumps(res, sort_keys=True, default=str))
        _say(f"takeover stage: wall {time.monotonic() - t0:.0f} s")
        return 0
    print(f"takeover: unknown subcommand {cmd!r} (build, build-one, list, run, one, stage)", file=sys.stderr)
    return 2


__all__ = ["FIXED_N", "TakeoverProPlayer", "build_positions", "build_record", "candidates", "compare_pro",
           "compare_runs", "first_move", "fixed_set", "load_index", "main", "play_once", "position_stage",
           "results_of", "run_position", "run_positions", "sample_by_band"]
