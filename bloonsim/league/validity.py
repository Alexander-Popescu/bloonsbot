"""The opponent validity run: pro against pro, no bot (``docs/league/DESIGN_OPPONENT.md`` §3, brief R-B).

    python3 -I "<main>/tools/venv_run.py" "<worktree>" tools/league.py validity [--limit N] [--workers W] [--out FILE]
        [--detail K] [--game-timeout S]

**Games.** For every pool record (``pool.json`` ``records``, taken in the order their first fixture appears in
``pool.schedule``: the pool's deterministic order, any prefix a spread sample; without the records holding a tower of
``paths.POOL_EXCLUDE_TOWERS``, :func:`pool_records`) three games on the recorded map, sides, loadouts (a lottery tower
included, :func:`record_match_config`) and rules, to the record's end (``ticks[1] - tick_offset +
game.END_PAD_TICKS``), in the league's own loop (``game._drive`` in ``game.CHUNK_TICKS`` chunks with a
``row.Sampler`` after each, on a ``fast.Rollout``):

| mode | slot 0 | slot 1 |
|---|---|---|
| A | reacting | recorded |
| B | recorded | reacting |
| base | recorded | recorded |

Both seats are built by ``game.make_opponent`` (``pro_reacting`` with ``withhold=True``: his recorded defence purchases
and defensive power uses inside a recorded rush window against him wait for the model; ``pro_recorded``: the open-loop
``ProReplayPlayer``, his real lives). Seeds: the match configuration's seed is ``int(sha1(match_id)[:8], 16)`` in all
three modes (only the reacting seat differs between A / B and base); the reacting seat's stream seed is its pool
fixture's (``"<match>/<slot>#0"``, ``pool._fx``).

**The record** (:func:`recorded_rounds`): per round of the seat, lives at the round start (``round_state``) and at the
next round's start (the record's last lives for the final round), and the defence value (``reference.board_value``,
the game's GameData) of the board rebuilt from his record ``actions`` (placements, upgrades, sales) at the round start
and at the next round's start. The sim's round row (``row.Sampler``: the last 60-tick sample of the round) is the
round's end: it is compared with the record's next-round-start values.

**Cells** (:func:`seat_cells`; §3 "Unit"): a seat in a round band (``dataset_tables.ROUND_BUCKETS``), bands in order
while the record has rounds in them, stopping after the first band where sim and record disagree on alive / dead, after
the band of the recorded death, or at a censored band. A band is

* a *death* cell when the record died in it: agreement = the sim died within :data:`DEATH_ROUNDS` rounds of the real
  round; the sim still alive at the game's end (time ran out, or the other seat died at or after the real round +
  :data:`DEATH_ROUNDS`) is "survived what killed him";
* else a *survive* cell: agreement = the sim alive at the end of the band's last recorded round; a sim death inside the
  band is "died early", except within :data:`DEATH_ROUNDS` rounds before a recorded death (then the death cell judges
  it);
* *censored* (not counted) when the sim game ended before the band could be judged and the seat was alive: the other
  seat died first (``other_died``) or the sim's rounds ran behind the record's (``rounds_behind``).

On survive cells with the sim alive at the band's end: ``lives error`` = |record lives lost in the band's rounds - sim
lives lost in them (``LIVES_LOST`` events)|; ``spend`` = sim defence value at the end of the band's last round / the
record's at the same point (skipped when the record's is 0).

**Table** (:func:`measure`; §3): per band over the reacting seats (slot 0 of A, slot 1 of B): ``survive_agreement``,
``death_agreement``, ``lives_error`` (mean), ``spend_ratio`` (median), the same two agreements of the ``base`` games
over the same seats (both slots), ``not_worse_than_base`` (each agreement at least the base's minus :data:`BASE_TOL`).
Pass levels: :data:`SURVIVE_MIN`, :data:`DEATH_MIN`, :data:`LIVES_ERROR_MAX`, :data:`SPEND_LO`-:data:`SPEND_HI`. A
line with no cells is not judged (``pass`` None; its count is in ``counts``). A band is judged at
:data:`MIN_SEAT_BANDS` counted cells or more, and **trusted** when judged, its survive line is judged and passes, and
every other judged line passes. ``counts.fail`` counts the band's seats by failure kind. A failing band names
what to fix (``fix``: survive agreement low = under-defends; death agreement low = over-defends for the seats that
survived what killed him, under-defends for those that died more than :data:`DEATH_ROUNDS` rounds early (both counted);
spend above the range = over-defends; below = under-spends) and its :data:`WORST_N` worst seats with what went wrong
(``worst``).

**Seats.** A seat's ``win_bands``: the trusted bands in which its reacting game agreed with its record on alive / dead
and, on a survive cell, kept its lives error within :data:`LIVES_ERROR_MAX`.

**validity.json layout** (the one ``scoring.py`` reads; written atomically, ``sort_keys``, no clock in it):
``{schema, params, dataset, records, games, crashes, bands: {<band>: {seat_bands, survive_agreement, death_agreement,
lives_error, spend_ratio, base_survive_agreement, base_death_agreement, not_worse_than_base, judged, trusted, pass,
counts, fix, worst}}, base: {bands: {<band>: {seat_bands, survive_agreement, death_agreement, lives_error,
spend_ratio, counts}}}, seats: {"<match>/<slot>": {win_bands, type, type_source, cells}}, detail: [one compact row per
game]}``. Bands are ``dataset_tables.round_bucket`` labels. Not written: ``trusted_bands``, a top-level
``win_bands`` or ``wins_trusted`` (``scoring.wins_trusted`` derives it from ``bands``).

**Workers.** Games run in ``--workers`` worker processes (this module with ``--worker``: one JSON job per stdin line,
one result per line on its own copy of stdout), started without ``-I`` and with ``PYTHONHASHSEED=0`` and no other
``PYTHON*`` variable, so string hashing is fixed; jobs are handed out as workers free up, results are ordered by job
before anything is measured, so the file does not depend on the scheduling. A game past ``--game-timeout`` seconds is
killed and listed as a crash. Wall times are printed, never written.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import queue
import statistics
import subprocess
import sys
import threading
import time
import traceback
from collections import deque
from pathlib import Path
from typing import Any, Mapping, Sequence

from bloonsim.league import paths

SCHEMA = "league-validity/1"
MODES = ("A", "B", "base")
#: the reacting slot of each mode (None: both recorded)
REACT_SLOT = {"A": 0, "B": 1, "base": None}
#: pass levels (§3; ``DESIGN_OPPONENT.md`` §7.6: set from the oracle figures, revisit after the first full run)
SURVIVE_MIN = 0.90
DEATH_MIN = 0.75
LIVES_ERROR_MAX = 20.0
SPEND_LO = 0.8
SPEND_HI = 1.3
BASE_TOL = 0.05
#: ``not_worse_than_base`` allows this many cells of difference when that is more than BASE_TOL (small bands)
BASE_TOL_MIN_CELLS = 1
#: a sim death within this many rounds of the recorded one agrees
DEATH_ROUNDS = 2
#: a band is judged at this many counted seat-bands
MIN_SEAT_BANDS = 30
#: the worst seats printed (and kept) per band
WORST_N = 3
#: the round rows printed per detailed record (``--detail``)
DETAIL_RECORDS = 3
#: a game running longer than this (s) is killed and listed as a crash
GAME_TIMEOUT_S = 1800.0
#: the crash text kept per game
CRASH_TAIL = 600


# ------------------------------------------------------------------------------------------------------------------
# small helpers
# ------------------------------------------------------------------------------------------------------------------
def _sha_seed(s: str) -> int:
    return int(hashlib.sha1(s.encode("utf-8")).hexdigest()[:8], 16)


def match_seed(match_id: str) -> int:
    """The configuration seed of all three games of a record."""
    return _sha_seed(str(match_id))


def seat_seed(match_id: str, slot: int) -> int:
    """The reacting seat's stream seed: its pool fixture ``"<match>/<slot>#0"``'s seed (``pool._fx``)."""
    return _sha_seed(f"{match_id}/{int(slot)}#0")


def bands() -> list[tuple[str, int, int]]:
    """``[(label, lo, hi)]`` of ``dataset_tables.ROUND_BUCKETS`` (labels ``round_bucket``'s)."""
    from bloonsim.trace.dataset_tables import ROUND_BUCKETS, round_bucket

    return [(round_bucket(lo), int(lo), int(hi)) for lo, hi in ROUND_BUCKETS]


def _band_rank(label: str) -> int:
    for i, (b, _lo, _hi) in enumerate(bands()):
        if b == label:
            return i
    return 1 << 20


def _r(x: Any, nd: int = 3) -> Any:
    if x is None:
        return None
    v = float(x)
    return round(v, nd) if math.isfinite(v) else None


def _lives_at(timeline: Sequence[Sequence[int]], tick: int) -> int | None:
    v = None
    for t, n in timeline:
        if int(t) <= tick:
            v = int(n)
        else:
            break
    return v


def _crash_text(e: BaseException) -> str:
    return f"{type(e).__name__}: {e}"[:300] + "\n" + traceback.format_exc()[-CRASH_TAIL:]


# ------------------------------------------------------------------------------------------------------------------
# the record
# ------------------------------------------------------------------------------------------------------------------
def _gd_of(rec: Mapping[str, Any]) -> Any:
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.players.pro import record_slot

    row = record_slot(dict(rec), 0)
    return load_game_data(None, str(row["mode"]), str(row["ruleset"]))


def recorded_rounds(rec: Mapping[str, Any], slot: int, gd: Any = None) -> list[dict[str, Any]]:
    """Per recorded round of seat ``slot`` (round_state rounds from 1, in order): ``{r, tick, lives, def_value,
    lives_end, def_value_end, lost}``. ``lives`` from ``round_state`` at the round start (the ``lives`` timeline when
    missing); ``*_end`` at the next round's start (the final round: the record's last lives and board at its last
    tick); ``def_value`` = ``reference.board_value`` (``gd``: the game's GameData, default the record's rules) of the
    board rebuilt from his record ``actions`` (PlaceTower / UpgradeTower / SellTower by placement ordinal) at that
    tick."""
    from bloonsim.league.reference import board_value

    gd = _gd_of(rec) if gd is None else gd
    slot = int(slot)
    rs = (rec.get("round_state") or {}).get(str(slot)) or {}
    tl = (rec.get("lives") or {}).get(str(slot)) or []
    end_tick = int((rec.get("ticks") or [0, 0])[1])
    starts = sorted((int(r), v) for r, v in rs.items() if int(r) >= 1 and v is not None and v.get("tick") is not None)
    acts = sorted((a for a in rec.get("actions") or () if int(a.get("p", -1)) == slot),
                  key=lambda a: int(a["tick"]))
    board: dict[int, list[Any]] = {}
    ai = 0

    def advance(t: int) -> float:
        nonlocal ai
        while ai < len(acts) and int(acts[ai]["tick"]) <= t:
            a = acts[ai]
            ai += 1
            k = a.get("tower")
            if k is None:
                continue
            k = int(k)
            typ = a.get("type")
            if typ == "PlaceTower":
                board[k] = [str(a.get("tower_type")), 0, 0]
            elif typ == "UpgradeTower" and k in board and a.get("path") in (0, 1):
                board[k][1 + int(a["path"])] += 1
            elif typ == "SellTower":
                board.pop(k, None)
        return float(board_value(gd, [v for _k, v in sorted(board.items())]))

    out: list[dict[str, Any]] = []
    final_lives = _lives_at(tl, end_tick)
    if final_lives is None:
        fl = (rec.get("result") or {}).get("final_lives") or []
        final_lives = int(fl[slot]) if len(fl) > slot and fl[slot] is not None else None
    vals = []
    for i, (r, st) in enumerate(starts):
        t0 = int(st["tick"])
        lives = st.get("lives")
        lives = int(lives) if lives is not None else _lives_at(tl, t0)
        vals.append((r, t0, lives, advance(t0)))
    for i, (r, t0, lives, dv) in enumerate(vals):
        if i + 1 < len(vals):
            lives_end, dv_end = vals[i + 1][2], vals[i + 1][3]
        else:
            lives_end, dv_end = final_lives, advance(end_tick)
        lost = max(0, int(lives) - int(lives_end)) if lives is not None and lives_end is not None else None
        out.append({"r": r, "tick": t0, "lives": lives, "def_value": _r(dv, 1), "lives_end": lives_end,
                    "def_value_end": _r(dv_end, 1), "lost": lost})
    return out


def record_outcome(rec: Mapping[str, Any], slot: int, rounds: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """``{died, death_round, final_round, ended}`` of seat ``slot`` in the record: died = a round ends at 0 lives or
    the match ended by lives with the other seat the winner; the death round is the first round ending at 0 lives,
    else the last recorded round."""
    res = rec.get("result") or {}
    w = res.get("winner")
    died_r = next((int(x["r"]) for x in rounds if x.get("lives_end") is not None and int(x["lives_end"]) <= 0), None)
    died = died_r is not None or (res.get("ended") == "lives" and w is not None and int(w) != int(slot))
    last = int(rounds[-1]["r"]) if rounds else 0
    return {"died": bool(died), "death_round": (died_r if died_r is not None else last) if died else None,
            "final_round": last, "ended": res.get("ended")}


# ------------------------------------------------------------------------------------------------------------------
# one game
# ------------------------------------------------------------------------------------------------------------------
def _react_summary(react: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if not react:
        return None
    bursts = react.get("bursts") or []
    return {"type": react.get("type"), "type_source": react.get("type_source"), "model": react.get("model"),
            "withheld": react.get("withheld"),
            "withheld_left": react.get("withheld_left"), "withheld_released": react.get("withheld_released"),
            "parked": react.get("parked"), "parked_left": react.get("parked_left"),
            "redraws": react.get("redraws"), "redraw_earlier": react.get("redraw_earlier"),
            "triggers": len(react.get("triggers") or []),
            "trigger_kinds": dict(sorted(_count(str(t[1]) for t in react.get("triggers") or []).items())),
            "bursts": len(bursts), "bursts_spent": sum(1 for b in bursts if b.get("cost")),
            "spent": sum(float(b.get("cost") or 0) for b in bursts),
            "burst_list": [[b.get("tick"), b.get("round"), b.get("reading"), b.get("lost_full"), b.get("cost"),
                            len(b.get("bought") or []), len(b.get("sold") or []), b.get("menu", False)]
                           for b in bursts],
            "threats": len(react.get("threats") or []),
            "threat_list": [list(t) for t in react.get("threats") or []],
            "trigger_first": [list(t) for t in (react.get("triggers") or [])[:8]],
            "held_eco": react.get("held_eco"),
            "eco_waiting": react.get("eco_waiting"), "sold": react.get("sold"), "forks": react.get("forks"),
            "clone_ok": react.get("clone_ok"), "fallback": react.get("fallback")}


def _count(xs: Any) -> dict[str, int]:
    out: dict[str, int] = {}
    for x in xs:
        out[x] = out.get(x, 0) + 1
    return out


def _pro_summary(st: Mapping[str, Any]) -> dict[str, Any]:
    return {k: st.get(k) for k in ("actions", "submitted", "accepted", "dropped", "dropped_by", "refused",
                                   "refused_by", "unplayed", "retimed", "retime_shift_p50", "retime_shift_max")}


def record_end_tick(rec: Mapping[str, Any]) -> int | None:
    """[end-tick] The engine tick a record that ended by surrender or disconnect stopped at: ``result.end_tick``
    (replay extractor v12: the message that ended the match) minus ``tick_offset``; None for a death (its lives
    timeline is the end, :func:`record_death`: the end message is stamped on another client's clock and the loser's
    last lives events land up to ~50 ticks after it) and for a record without the field. DUEKWGM: the surrender at
    171, both clients' GTs go on to 469 without round 1's payout. A disconnect ends at the leaver's (the loser's)
    last own message, his last action or lives step: the other client's messages go on after he is gone (DUEKCRA:
    seat 1's last message at 14419, the end message at 16819)."""
    res = rec.get("result") or {}
    if res.get("end_tick") is None or res.get("ended") == "lives":
        return None
    end = int(res["end_tick"])
    if res.get("ended") == "disconnect" and res.get("winner") is not None:
        s = 1 - int(res["winner"])
        own = [int(a["tick"]) for a in rec.get("actions") or () if int(a.get("p", -1)) == s]
        own += [int(t) for t, _n in (rec.get("lives") or {}).get(str(s)) or ()]
        if own:
            end = min(end, max(own))
    return end - int(rec.get("tick_offset") or 0)


def record_death(rec: Mapping[str, Any]) -> dict[str, int] | None:
    """[end-at-death] When the record ended by lives: ``{slot, tick, round, offset}`` of the first seat whose recorded
    lives reach 0 (engine ticks; ``round`` the last record round started at or before it, ``offset`` the ticks since
    that start); None otherwise (or no lives step to 0 in the record)."""
    from bloonsim.players.pro import record_round_starts

    if (rec.get("result") or {}).get("ended") != "lives":
        return None
    off = int(rec.get("tick_offset") or 0)
    best: tuple[int, int] | None = None
    for s in (0, 1):
        for t, n in sorted((int(a), int(b)) for a, b in ((rec.get("lives") or {}).get(str(s)) or ()) if b is not None):
            if n <= 0:
                if best is None or t - off < best[0]:
                    best = (t - off, s)
                break
    if best is None:
        return None
    rst = sorted(record_round_starts(dict(rec)).items(), key=lambda x: x[1])
    prior = [(r, t0) for r, t0 in rst if t0 <= best[0]]
    if not prior:
        return {"slot": best[1], "tick": best[0], "round": 0, "offset": 0}
    r, t0 = prior[-1]
    return {"slot": best[1], "tick": best[0], "round": int(r), "offset": best[0] - int(t0)}


def retimed_limit(death: Mapping[str, int] | None, players: Sequence[Any], pad: int) -> int | None:
    """[end-at-death] with [retime]: the tick the game ends at = the simulator's start of the recorded death round (as
    the replayed seats observed it) + the death's offset into that round + ``pad``; None while that round has not
    started (or no recorded death)."""
    if death is None or int(death["round"]) <= 0:
        return None
    for p in players:
        st = (getattr(p, "_rstart", None) or {}).get(int(death["round"]))
        if st is not None:
            return int(st) + int(death["offset"]) + int(pad)
    return None


def record_round_seeds(rec: Mapping[str, Any]) -> dict[int, int]:
    """[seeds] ``round r -> seed`` of the record's ``HostStartingARound`` messages (``host_schedule`` 4th column,
    replay extractor v6): the seed of the first message scheduling round r, i.e. the round-factory seed the host held
    from the start of round r - 1 (``match.rounds.start_round``: round r is generated from it and the spawns of round
    r - 1 adjust with it). Key 1 is the first message's seed (the seed held before round 1). {} without seeds."""
    out: dict[int, int] = {}
    for row in rec.get("host_schedule") or ():
        if len(row) > 3 and row[3] is not None:
            out.setdefault(int(row[1]), int(row[3]))
    if out:
        out.setdefault(1, out[min(out)])
    return out


def apply_round_seed(r: Any, seeds: Mapping[int, int], done: set[int]) -> None:
    """[seeds] In a base game (``MatchConfig.recorded_seeds``) the round-factory seed is the record's: before round 1
    the seed of key 1, and once round r has started the seed scheduled with round r + 1 (``RoundState.round_seed``;
    the "constant" round-seed model keeps a seed once set). Called between ticks / chunks by the driver; ``done``
    holds the rounds already applied. The state is edited only when the seed differs (most records hold one seed)."""
    if not seeds:
        return
    cur = int(r.round or 0)
    key = 1 if cur <= 0 else cur + 1
    if key in done:
        return
    done.add(key)
    want = seeds.get(key)
    if want is None:
        return
    ms = r.state
    if int(ms.round.round_seed) == int(want):
        return
    ms.round.round_seed = int(want)
    r.invalidate()


#: [impose] a base game checks the next round's timer at least this often (ticks); a round-start timer is never
#: shorter than 2 s (120 ticks: the host's +2.0 s), so a timer of the simulator's own is replaced before it fires
IMPOSE_EVERY_TICKS = 60


def impose_round_start(r: Any, starts: Mapping[int, int], done: dict[int, int]) -> bool:
    """[impose] In a base game the host's ``HostStartingARound`` is an input of the replay: the next round starts at
    the record's start tick (``players.pro.record_round_starts``). The round-start timers of the next round are
    replaced by one that fires at that tick (``RoundTimer`` reason "failsafe", so the simulator's own scheduling
    events, ``round_scheduled``, still show when its fields cleared). ``done``: round -> tick already imposed. Returns
    whether the state was edited. Call at least every :data:`IMPOSE_EVERY_TICKS` ticks."""
    from bloonsim.constants import DT
    from bloonsim.match.state import RoundTimer

    ms = r.state
    nxt = int(ms.round.current) + 1
    T = starts.get(nxt)
    if T is None:
        return False
    mine = [t for t in ms.round.timers if t.round == nxt]
    if done.get(nxt) == T and len(mine) == 1:
        return False
    n = max(1, int(T) - int(r.tick) + 1)
    ms.round.timers = [t for t in ms.round.timers if t.round != nxt]
    ms.round.timers.append(RoundTimer(threshold=(n - 0.5) * DT, elapsed=0.0, round=nxt, reason="failsafe"))
    done[nxt] = int(T)
    r.invalidate()
    return True


def record_match_config(rec: Mapping[str, Any], gd: Any, *, seed: int | None = None,
                        lottery: bool | None = None, retime: bool | None = None,
                        seeds: bool = False) -> tuple[Any, list[dict[str, Any]]]:
    """(``MatchConfig``, the two ``record_slot`` rows) of a record's validity game: the recorded map, sides, rules and
    powers; each seat's loadout as played (``pool.record_towers``: his lottery tower included, under
    ``MatchConfig.lottery_tower``; ``lottery=False``: the three of ``record_slot`` only, the counterfactual); seed
    :func:`match_seed` unless given; to the record's end plus ``game.END_PAD_TICKS``. [end-at-death] A record that
    ended by lives (:func:`record_death`) ends at its recorded death tick plus the same pad instead (the trace may go
    on long after it); with ``retime`` (None: ``paths.PRO_PHASE_RETIME``) the configuration keeps the record's end and
    the game loop stops at :func:`retimed_limit` (the pad after the simulator's start of the death round + the death's
    offset). ``seeds``: ``MatchConfig.recorded_seeds`` (a base game, both seats replayed: the recorded tower seeds; the
    driver adds the round seeds with :func:`apply_round_seed`)."""
    from bloonsim.league import game as G
    from bloonsim.league.pool import record_towers
    from bloonsim.match.config import Loadout, MatchConfig, visibility_preset
    from bloonsim.players.pro import record_slot
    from bloonsim.trace.diff import _rules_powers

    mid = str(rec["match_id"])
    seats = [record_slot(dict(rec), s) for s in (0, 1)]
    if lottery is False:
        towers = [tuple(seats[s]["towers"]) for s in (0, 1)]
    else:
        towers = [tuple(record_towers(dict(rec), s)) for s in (0, 1)]
    n = int(getattr(gd.rules, "selectable_tower_count", 3) or 3)
    lot = any(len(t) > n for t in towers)
    los = tuple(Loadout(towers[s], tuple(_rules_powers(list(seats[s]["powers"]), gd, s, []))) for s in (0, 1))
    end_tick = int((rec.get("ticks") or [0, 0])[1]) - int(rec.get("tick_offset") or 0)
    rend = record_end_tick(rec)
    if rend is not None:
        end_tick = min(end_tick, rend)
    rt =bool(getattr(paths, "PRO_PHASE_RETIME", False)) if retime is None else bool(retime)
    death = record_death(rec)
    if death is not None and not rt:
        end_tick = min(end_tick, int(death["tick"]))
    # the pad lets a recorded death land; a surrender / disconnect has nothing recorded after its end
    max_ticks = max(0, end_tick) + (0 if rend is not None else G.END_PAD_TICKS)
    cfg = MatchConfig(map_name=str(seats[0]["map"]), loadouts=(los[0], los[1]),
                      seed=match_seed(mid) if seed is None else int(seed),
                      map_sides=(str(seats[0]["side"]), str(seats[1]["side"])), mode=str(seats[0]["mode"]),
                      ruleset=str(seats[0]["ruleset"]), visibility=visibility_preset("memory"),
                      max_ticks=max_ticks, core="cpp_full", lottery_tower=lot, recorded_seeds=bool(seeds),
                      round_complete_transit_ticks=G.rc_transit())
    return cfg, seats


class RecordGame:
    """One validity game of a record, built and driven (``run_match``'s game; also the replay of the positions
    dataset, ``trace.propos.replay_base``, which drives the "base" mode one tick at a time): the configuration of
    :func:`record_match_config`, both seats from ``game.make_opponent`` (``pro_recorded``: ``ProReplayPlayer`` with
    the split sends at ``tick_recv`` + ``paths.PRO_SEND_RTT_TICKS``, the recorded pickups, the inferred withdrawals,
    the power-stamp retry; ``pro_reacting`` for the reacting slot of A / B) on a ``fast.Rollout`` (the C++ core). In
    the base mode (both seats replayed) also [seeds] the record's tower and round seeds (:func:`apply_round_seed`),
    [impose] its round starts (:func:`impose_round_start`) and the inputs on their recorded ticks; the configuration
    ends at the record's end ([end-tick] :func:`record_end_tick`, [end-at-death] :func:`record_death`) plus
    ``game.END_PAD_TICKS``."""

    def __init__(self, rec: Mapping[str, Any], mode: str, dataset: str | Path, gd: Any = None) -> None:
        from bloonsim.fast import Rollout
        from bloonsim.league import game as G
        from bloonsim.match.match import new_state
        from bloonsim.match.runner import PlayerSlot, start_players
        from bloonsim.players.pro import record_round_starts

        if mode not in MODES:
            raise ValueError(f"mode {mode!r} is not one of {MODES}")
        self.rec, self.mode = rec, mode
        mid = str(rec["match_id"])
        self.react_slot = rs = REACT_SLOT[mode]
        self.gd = gd = gd if gd is not None else _gd_of(rec)
        # [seeds] both seats replayed: the record's tower and round seeds; [impose] and the record's round starts, the
        # inputs on their recorded ticks (PRO_PHASE_RETIME off for this mode only)
        base = rs is None
        self.retime = retime = False if base else bool(getattr(paths, "PRO_PHASE_RETIME", False))
        self.cfg, self.seats = record_match_config(rec, gd, seeds=base, retime=retime)
        self.rseeds = record_round_seeds(rec) if base else {}
        self.rdone: set[int] = set()
        self.rstarts = record_round_starts(dict(rec)) if base else {}
        self.idone: dict[int, int] = {}
        self.players: list[Any] = []
        for s in (0, 1):
            kind = "pro_reacting" if s == rs else "pro_recorded"
            fx = {"fid": f"{mid}/{s}#0", "seat": f"{mid}/{s}", "seed": seat_seed(mid, s), "opp_kind": kind,
                  "withhold": True, "seat_row": {**self.seats[s], "match_id": mid}, "retime": retime}
            self.players.append(G.make_opponent(fx, gd, s, str(dataset)))
        self.slots = [PlayerSlot(p, decision_period_ticks=1, reaction_delay_ticks=0) for p in self.players]
        self.r = r = Rollout(new_state(self.cfg, gd), gd, copy=False, require_native=False)
        for i, sl in enumerate(self.slots):
            bind = getattr(sl.player, "bind_match", None)
            if bind is not None:
                bind(r, i)
        start_players(r, (self.slots[0], self.slots[1]))
        self.cap = int(self.cfg.max_ticks) + G.CHUNK_TICKS
        # [end-at-death] with [retime]: the game ends the pad after the recorded death, re-timed like the inputs
        self.death = record_death(rec) if retime else None
        self.lim: int | None = None

    def advance(self, n: int, *, edits: bool = True) -> bool:
        """Play up to ``n`` ticks; False (nothing played) once the game is over, at its cap or at the [end-at-death]
        limit. The round seed is applied first (base mode); ``edits``: also the imposed round start (the base mode; a
        caller stepping one tick at a time passes it at least every :data:`IMPOSE_EVERY_TICKS` ticks)."""
        from bloonsim.league import game as G

        r = self.r
        if r.over or r.tick >= self.cap:
            return False
        if self.death is not None and self.lim is None:
            self.lim = retimed_limit(self.death, self.players, G.END_PAD_TICKS)
        if self.lim is not None and r.tick >= self.lim:
            return False
        apply_round_seed(r, self.rseeds, self.rdone)
        if edits and self.rstarts:
            impose_round_start(r, self.rstarts, self.idone)
        G._drive(r, self.slots, int(n) if self.lim is None else min(int(n), self.lim - int(r.tick)), -1, [])
        return True


def run_match(rec: Mapping[str, Any], mode: str, dataset: str | Path) -> dict[str, Any]:
    """Play one validity game of ``rec`` (``mode`` in :data:`MODES`) and return ``{match_id, mode, react_slot, seed,
    end: {reason, winner, round, tick}, lives, rounds: [per slot [[r, lives, lost, def_value, cash, income, tick], ...]],
    record: {slot: {rounds, died, death_round, final_round, ended}}, react, pro, digest, native, wall_s, crash}``.
    Never raises: a failure is ``crash`` (the record part is still filled when it could be)."""
    from bloonsim.league import game as G

    t_start = time.perf_counter()
    if mode not in MODES:
        raise ValueError(f"mode {mode!r} is not one of {MODES}")
    mid = str(rec["match_id"])
    rs = REACT_SLOT[mode]
    out: dict[str, Any] = {"match_id": mid, "mode": mode, "react_slot": rs, "seed": match_seed(mid), "end": None,
                           "lives": None, "rounds": [[], []], "record": {}, "react": None, "pro": [None, None],
                           "digest": None, "native": None, "wall_s": None, "crash": None}
    players: list[Any] = []
    try:
        from bloonsim.league.row import Sampler

        gd = _gd_of(rec)
        for s in (0, 1):
            rr = recorded_rounds(rec, s, gd)
            out["record"][str(s)] = {"rounds": rr, **record_outcome(rec, s, rr)}
        game = RecordGame(rec, mode, dataset, gd)
        players = game.players
        r = game.r
        out["native"] = bool(r.is_native)
        sampler = Sampler(gd, 0)
        # the seed and the imposed round start every chunk (G.CHUNK_TICKS <= IMPOSE_EVERY_TICKS)
        while game.advance(G.CHUNK_TICKS):
            sampler.sample(r.state)
        lim = game.lim
        ms = r.state
        res = ms.result
        lives = [int(ms.players[0].lives), int(ms.players[1].lives)]
        out["lives"] = lives
        out["end_limit"] = lim
        if res is None:
            why = "limit" if lim is not None and int(ms.tick) >= lim else "cap"
            out["end"] = {"reason": why, "winner": None, "round": int(ms.round.current or 0), "tick": int(ms.tick)}
        else:
            out["end"] = {"reason": str(res.reason), "winner": None if res.winner is None else int(res.winner),
                          "round": int(res.round), "tick": int(res.tick)}
        rows = sampler.rounds()
        for s, pre in ((0, "b_"), (1, "o_")):
            out["rounds"][s] = [[int(x["r"]), x[pre + "lives"], x[pre + "lost"], x[pre + "def_value"],
                                 x[pre + "cash"], x[pre + "income"], int(x["tick"])] for x in rows]
        out["digest"] = r.digest()
    except Exception as e:  # noqa: BLE001 - a validity game never raises: a crash entry
        out["crash"] = _crash_text(e)
    for s, p in enumerate(players):
        try:
            st = dict(p.stats())
        except Exception:  # noqa: BLE001
            continue
        react = st.pop("react", None)
        out["pro"][s] = _pro_summary(st)
        if s == rs:
            out["react"] = _react_summary(react)
    out["wall_s"] = round(time.perf_counter() - t_start, 2)
    return out


# ------------------------------------------------------------------------------------------------------------------
# cells and the table
# ------------------------------------------------------------------------------------------------------------------
def _spend_pair(rrows: Mapping[int, Mapping[str, Any]], sim: Mapping[int, Sequence[Any]], last: int,
                sim_last: int) -> tuple[Any, Any, str | None]:
    """(record defence value, sim defence value, where) at the same point of round ``last``: its end (the record's
    next round start, the sim's round row) when both games went on past it; else its start (the record's round start,
    the sim's previous round row), since a game's final round ends at different ticks in the record and in the sim."""
    rec_final = max(rrows)
    if last < rec_final and sim_last > last and last in sim:
        return rrows[last].get("def_value_end"), sim[last][3], "end"
    if (last - 1) in sim and last in rrows:
        return rrows[last].get("def_value"), sim[last - 1][3], "start"
    return None, None, None


def seat_cells(res: Mapping[str, Any], slot: int) -> list[dict[str, Any]]:
    """The band cells of seat ``slot`` in game ``res`` (module docstring "Cells"); [] for a crashed game."""
    if res.get("crash") or not res.get("end"):
        return []
    rec = (res.get("record") or {}).get(str(slot))
    if not rec or not rec.get("rounds"):
        return []
    rrows = {int(x["r"]): x for x in rec["rounds"]}
    sim = {int(x[0]): x for x in (res.get("rounds") or [[], []])[slot]}
    end = res["end"]
    lives = res.get("lives") or [None, None]
    sim_died = lives[slot] is not None and int(lives[slot]) <= 0
    sim_dr = int(end["round"]) if sim_died else None
    other_died = lives[1 - slot] is not None and int(lives[1 - slot]) <= 0 and not sim_died
    sim_last = int(end["round"])
    by_time = end.get("reason") in ("limit", "cap")
    rec_died, rec_dr = bool(rec.get("died")), rec.get("death_round")
    matched = rec_died and sim_died and abs(int(sim_dr) - int(rec_dr)) <= DEATH_ROUNDS  # type: ignore[arg-type]
    cells: list[dict[str, Any]] = []
    for label, lo, hi in bands():
        rb = [r for r in sorted(rrows) if lo <= r <= hi]
        if not rb:
            break
        last = rb[-1]
        c: dict[str, Any] = {"band": label, "rounds": [rb[0], last]}
        if rec_died and lo <= int(rec_dr) <= hi:
            c["kind"] = "death"
            c["rec_dr"] = int(rec_dr)
            if sim_died:
                c["sim_dr"] = sim_dr
                c["agree"] = bool(matched)
                c["why"] = None if matched else ("died early" if sim_dr < rec_dr else "survived what killed him")
            elif by_time or sim_last >= int(rec_dr) + DEATH_ROUNDS:
                c["agree"] = False
                c["why"] = "survived what killed him"
            else:
                c["censored"] = "other_died" if other_died else "rounds_behind"
            cells.append(c)
            break
        c["kind"] = "survive"
        if sim_died and int(sim_dr) <= last:  # type: ignore[arg-type]
            c["sim_dr"] = sim_dr
            if matched:
                c["agree"] = True
                c["why"] = None
                c["note"] = f"died round {sim_dr}, within {DEATH_ROUNDS} of the recorded death (round {rec_dr})"
            else:
                c["agree"] = False
                c["why"] = "died early"
            cells.append(c)
            break
        if sim_last < last:
            c["censored"] = "other_died" if other_died else "rounds_behind"
            cells.append(c)
            break
        c["agree"] = True
        c["why"] = None
        rl = [rrows[r]["lost"] for r in rb]
        rec_lost = sum(int(x) for x in rl if x is not None)
        sim_lost = sum(int(sim[r][2] or 0) for r in rb if r in sim)
        c["rec_lost"], c["sim_lost"] = rec_lost, sim_lost
        c["lives_err"] = abs(rec_lost - sim_lost)
        rec_def, sim_def, at = _spend_pair(rrows, sim, last, sim_last)
        c["rec_def"], c["sim_def"], c["spend_at"] = rec_def, sim_def, at
        c["spend"] = _r(float(sim_def) / float(rec_def)) if (rec_def and sim_def is not None) else None
        cells.append(c)
    return cells


#: sim and record part at the first round where the lives lost so far differ by more than this ...
PART_LIVES = 10


def part_round(g: Mapping[str, Any], slot: int) -> dict[str, Any] | None:
    """The first round where seat ``slot``'s sim and record part: lives lost so far differ by more than
    :data:`PART_LIVES`, or the defence value at the round end is outside :data:`SPEND_LO`-:data:`SPEND_HI` of the
    record's (not checked in the record's final round); with what he had bought by then (defence value, and the
    reacting seat's bursts up to that round's last sample). None: they never part while both games run."""
    if g.get("crash") or not g.get("end"):
        return None
    rr = ((g.get("record") or {}).get(str(slot)) or {}).get("rounds") or []
    sim = {int(x[0]): x for x in (g.get("rounds") or [[], []])[slot]}
    bursts = (g.get("react") or {}).get("burst_list") or [] if g.get("react_slot") == slot else []
    last = rr[-1]["r"] if rr else None
    rc = sc = 0
    for x in rr:
        r = int(x["r"])
        if r not in sim:
            return None
        rc += int(x["lost"] or 0)
        sc += int(sim[r][2] or 0)
        rd, sd = x.get("def_value_end"), sim[r][3]
        why = []
        if abs(rc - sc) > PART_LIVES:
            why.append(f"lives lost so far {sc} vs record {rc}")
        if r != last and rd and sd is not None and not SPEND_LO <= float(sd) / float(rd) <= SPEND_HI:
            why.append(f"defence {sd} vs record {rd}")
        if why:
            tick = sim[r][6] if len(sim[r]) > 6 else None
            mine = [b for b in bursts if tick is None or (b[0] is not None and int(b[0]) <= int(tick))]
            return {"r": r, "why": why, "rec_lost": rc, "sim_lost": sc, "rec_def": rd, "sim_def": sd,
                    "bursts": len(mine), "burst_spent": sum(float(b[4] or 0) for b in mine)}
    return None


def _what(c: Mapping[str, Any]) -> list[str]:
    out = []
    if c.get("agree") is False:
        if c.get("why") == "died early":
            out.append(f"died early (sim died round {c.get('sim_dr')}"
                       + (f", record died round {c['rec_dr']})" if c.get("rec_dr") else ", record survived the band)"))
        else:
            out.append(f"survived what killed him (record died round {c.get('rec_dr')}"
                       + (f", sim died round {c['sim_dr']})" if c.get("sim_dr") else ", sim alive)"))
    sp = c.get("spend")
    if sp is not None and sp > SPEND_HI:
        out.append(f"over-spent (defence {c.get('sim_def')} vs record {c.get('rec_def')}, ratio {sp})")
    elif sp is not None and sp < SPEND_LO:
        out.append(f"under-spent (defence {c.get('sim_def')} vs record {c.get('rec_def')}, ratio {sp})")
    le = c.get("lives_err")
    if le is not None and le > LIVES_ERROR_MAX:
        out.append(f"lives off by {le} (record lost {c.get('rec_lost')}, sim {c.get('sim_lost')})")
    return out


def _badness(c: Mapping[str, Any]) -> float:
    b = 1e6 if c.get("agree") is False else 0.0
    b += float(c.get("lives_err") or 0.0)
    sp = c.get("spend")
    if sp:
        b += 50.0 * abs(math.log(max(float(sp), 1e-3)))
    elif sp == 0:
        b += 300.0
    return b


def _agg(cells: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The §3 measures of one band's counted cells."""
    sv = [c for c in cells if c["kind"] == "survive"]
    dd = [c for c in cells if c["kind"] == "death"]
    le = [float(c["lives_err"]) for c in sv if c.get("lives_err") is not None]
    sp = [float(c["spend"]) for c in sv if c.get("spend") is not None]
    return {"seat_bands": len(cells),
            "survive_agreement": _r(sum(1 for c in sv if c["agree"]) / len(sv)) if sv else None,
            "death_agreement": _r(sum(1 for c in dd if c["agree"]) / len(dd)) if dd else None,
            "lives_error": _r(sum(le) / len(le), 2) if le else None,
            "spend_ratio": _r(statistics.median(sp)) if sp else None,
            "counts": {"survive": len(sv), "survive_agree": sum(1 for c in sv if c["agree"]), "died": len(dd),
                       "died_agree": sum(1 for c in dd if c["agree"]),
                       "died_early": sum(1 for c in dd if c.get("why") == "died early"),
                       "survived_kill": sum(1 for c in dd if c.get("why") == "survived what killed him"),
                       "lives": len(le), "spend": len(sp)}}


def measure(results: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The §3 table per band (``bands``), the base games' table (``base.bands``), each seat's cells and
    ``win_bands`` (``seats``), from :func:`run_match` results (any order; module docstring)."""
    res = sorted(results, key=lambda x: (str(x["match_id"]), MODES.index(str(x["mode"]))))
    tested: dict[str, list[dict[str, Any]]] = {}
    base: dict[str, list[dict[str, Any]]] = {}
    censored: dict[str, dict[str, int]] = {}
    seats: dict[str, dict[str, Any]] = {}
    crashes = []
    for g in res:
        if g.get("crash"):
            crashes.append(f"{g['match_id']}/{g['mode']}")
        if g["mode"] == "base":
            for s in (0, 1):
                for c in seat_cells(g, s):
                    if "censored" not in c:
                        base.setdefault(c["band"], []).append({**c, "seat": f"{g['match_id']}/{s}"})
            continue
        s = int(g["react_slot"])
        seat = f"{g['match_id']}/{s}"
        cells = seat_cells(g, s)
        rx = g.get("react") or {}
        seats[seat] = {"type": rx.get("type"), "type_source": rx.get("type_source"), "cells": cells,
                       "crash": bool(g.get("crash")), "part": part_round(g, s),
                       "withheld": rx.get("withheld"), "withheld_released": rx.get("withheld_released"),
                       "bursts": rx.get("bursts"), "spent": rx.get("spent"),
                       "model": "none" if rx.get("model") == "none" else "reacting"}
        if rx.get("model") == "none":  # never reacts: not withheld, out of the model's lines (still in base's)
            continue
        for c in cells:
            if "censored" in c:
                d = censored.setdefault(c["band"], {})
                d[c["censored"]] = d.get(c["censored"], 0) + 1
                continue
            tested.setdefault(c["band"], []).append({**c, "seat": seat})
    out_bands: dict[str, dict[str, Any]] = {}
    for label in sorted(set(tested) | set(base) | set(censored), key=_band_rank):
        cells = tested.get(label, [])
        a = _agg(cells)
        b = _agg(base.get(label, []))
        a["counts"]["censored"] = dict(sorted(censored.get(label, {}).items()))
        a["base_survive_agreement"] = b["survive_agreement"]
        a["base_death_agreement"] = b["death_agreement"]

        def nw(x: Any, y: Any, n: int) -> bool | None:
            # the tolerance is never finer than one cell: with 10 deaths in a band one seat is 0.10, and a
            # 0.05 rule would fail the band on a single seat (BASE_TOL_MIN_CELLS; 0 restores the plain rule)
            if x is None or y is None:
                return None
            tol = max(BASE_TOL, BASE_TOL_MIN_CELLS / n) if n > 0 else BASE_TOL
            return bool(float(x) >= float(y) - tol - 1e-9)

        nws = [v for v in (nw(a["survive_agreement"], b["survive_agreement"], a["counts"]["survive"]),
                           nw(a["death_agreement"], b["death_agreement"], a["counts"]["died"])) if v is not None]
        a["not_worse_than_base"] = all(nws) if nws else None
        pz = {"survive": None if a["survive_agreement"] is None else a["survive_agreement"] >= SURVIVE_MIN - 1e-9,
              "death": None if a["death_agreement"] is None else a["death_agreement"] >= DEATH_MIN - 1e-9,
              "lives_error": None if a["lives_error"] is None else a["lives_error"] <= LIVES_ERROR_MAX + 1e-9,
              "spend": None if a["spend_ratio"] is None else SPEND_LO - 1e-9 <= a["spend_ratio"] <= SPEND_HI + 1e-9,
              "not_worse_than_base": a["not_worse_than_base"]}
        a["pass"] = pz  # None: the line is not judged (no cells)
        a["judged"] = a["seat_bands"] >= MIN_SEAT_BANDS
        a["trusted"] = bool(a["judged"] and pz["survive"] is True and all(v is not False for v in pz.values()))
        cn = a["counts"]
        cn["fail"] = {"died_early": sum(1 for c in cells if c.get("why") == "died early"),
                      "survived_kill": sum(1 for c in cells if c.get("why") == "survived what killed him"),
                      "over_spent": sum(1 for c in cells if c.get("spend") is not None and c["spend"] > SPEND_HI),
                      "under_spent": sum(1 for c in cells if c.get("spend") is not None and c["spend"] < SPEND_LO),
                      "lives_error": sum(1 for c in cells if (c.get("lives_err") or 0) > LIVES_ERROR_MAX)}
        fix = []
        if not a["judged"]:
            fix.append(f"not judged: {a['seat_bands']} seat-bands, {MIN_SEAT_BANDS} needed")
        if pz["survive"] is None:
            fix.append("survive line not judged (no survive cells)")
        if pz["survive"] is False:
            fix.append(f"survive agreement {a['survive_agreement']} < {SURVIVE_MIN}: the model under-defends")
        if pz["death"] is False:
            cn = a["counts"]
            fix.append(f"death agreement {a['death_agreement']} < {DEATH_MIN}: "
                       f"{cn['survived_kill']} survived what killed him (the model over-defends), "
                       f"{cn['died_early']} died more than {DEATH_ROUNDS} rounds early (it under-defends)")
        if pz["spend"] is False:
            fix.append(f"spend ratio {a['spend_ratio']} "
                       + (f"> {SPEND_HI}: the model over-defends" if a["spend_ratio"] > SPEND_HI
                          else f"< {SPEND_LO}: the model under-spends"))
        if pz["lives_error"] is False:
            fix.append(f"lives error {a['lives_error']} > {LIVES_ERROR_MAX}")
        if pz["not_worse_than_base"] is False:
            fix.append(f"worse than base (survive {a['survive_agreement']} vs {b['survive_agreement']}, death "
                       f"{a['death_agreement']} vs {b['death_agreement']})")
        a["fix"] = fix
        worst = sorted(cells, key=lambda c: (-_badness(c), c["seat"]))
        a["worst"] = [{"seat": c["seat"], "what": _what(c) or ["within the pass levels"],
                       "kind": c["kind"], "agree": c["agree"], "lives_err": c.get("lives_err"),
                       "spend": c.get("spend")} for c in worst[:WORST_N] if _badness(c) > 0]
        out_bands[label] = a
    for label, a in out_bands.items():  # died-early seats by cause (their reacting game's bursts)
        cause = {"no_bursts": 0, "bursts_too_little": 0, "other": 0}
        for c in tested.get(label, []):
            if c.get("why") != "died early":
                continue
            e = seats.get(c["seat"]) or {}
            if not e.get("bursts"):
                cause["no_bursts"] += 1
            elif float(e.get("spent") or 0) > 0:
                cause["bursts_too_little"] += 1
            else:
                cause["other"] += 1
        a["counts"]["died_early_cause"] = cause
    base_bands = {label: _agg(base[label]) for label in sorted(base, key=_band_rank)}
    trusted = {k for k, v in out_bands.items() if v["trusted"]}
    for seat, e in seats.items():
        wb = []
        for c in e["cells"]:
            if "censored" in c or not c.get("agree") or c["band"] not in trusted:
                continue
            if c.get("lives_err") is not None and c["lives_err"] > LIVES_ERROR_MAX:
                continue
            wb.append(c["band"])
        e["win_bands"] = wb
    return {"bands": out_bands, "base": {"bands": base_bands},
            "seats": {k: seats[k] for k in sorted(seats)}, "crashes": crashes}


# ------------------------------------------------------------------------------------------------------------------
# records and workers
# ------------------------------------------------------------------------------------------------------------------
def pool_records(pool: Mapping[str, Any]) -> list[str]:
    """The pool's records in the order their first fixture appears in ``pool.schedule``, without the records where
    either seat's loadout as played holds a tower of ``paths.POOL_EXCLUDE_TOWERS`` (``pool.excluded_towers``, read from
    the dataset's records: a pool built before the switch still holds them)."""
    from bloonsim.league.pool import excluded_towers, schedule

    seen: list[str] = []
    have: set[str] = set()
    recs = set(pool.get("records") or ())
    if paths.POOL_EXCLUDE_TOWERS and recs:
        from bloonsim.players.pro import load_records

        ds = str((pool.get("dataset") or {}).get("path") or "")
        if not ds:
            from bloonsim.trace.dataset import default_dataset_dir

            ds = str(default_dataset_dir())
        def _rec(m: str) -> Mapping[str, Any] | None:  # [records-dataset] the record the games play
            return load_records(str(paths.records_dataset(ds, m))).get(m)

        recs = {m for m in recs if (r := _rec(m)) is None or not excluded_towers(dict(r))}
    for f in schedule(dict(pool)):
        mid = str(f["seat"]).rsplit("/", 1)[0]
        if mid in recs and mid not in have:
            have.add(mid)
            seen.append(mid)
    seen += [m for m in sorted(recs) if m not in have]
    return seen


def _worker() -> int:
    """``--worker``: one JSON job ``{i, match_id, mode, dataset}`` per stdin line -> one ``{i, result}`` line on a
    private copy of stdout (anything else printed goes to stderr)."""
    from bloonsim.players.pro import load_records

    res_fd = os.dup(1)
    os.dup2(2, 1)
    out = os.fdopen(res_fd, "w", buffering=1, encoding="utf-8")
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        job = json.loads(line)
        try:
            # [records-dataset] the record from the records dataset; run_match's seats resolve theirs the same way
            rec = load_records(str(paths.records_dataset(job["dataset"], str(job["match_id"]))))[str(job["match_id"])]
            res = run_match(rec, str(job["mode"]), str(job["dataset"]))
        except Exception as e:  # noqa: BLE001
            res = {"match_id": job["match_id"], "mode": job["mode"], "crash": _crash_text(e)}
        out.write(json.dumps({"i": job["i"], "result": res}, default=str, separators=(",", ":")) + "\n")
        out.flush()
    return 0


def _worker_cmd() -> list[str]:
    from bloonsim.league.game import repo_root

    return [sys.executable, "-s", str(paths.main_checkout() / "tools" / "venv_run.py"), str(repo_root()),
            "tools/league.py", "validity", "--worker"]


def _worker_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
    env["PYTHONHASHSEED"] = "0"
    return env


class _W:
    def __init__(self, wid: int, gen: int, q: "queue.Queue[tuple[int, int, str | None]]") -> None:
        self.wid, self.gen = wid, gen
        self.proc = subprocess.Popen(_worker_cmd(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=_worker_env(),
                                     text=True, encoding="utf-8", bufsize=1)
        self.job: dict[str, Any] | None = None
        self.t0 = 0.0
        threading.Thread(target=self._read, args=(q,), daemon=True).start()

    def _read(self, q: "queue.Queue[tuple[int, int, str | None]]") -> None:
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            q.put((self.wid, self.gen, line))
        q.put((self.wid, self.gen, None))

    def give(self, job: dict[str, Any] | None) -> None:
        self.job = job
        assert self.proc.stdin is not None
        if job is None:
            try:
                self.proc.stdin.close()
            except OSError:
                pass
            return
        self.t0 = time.monotonic()
        try:
            self.proc.stdin.write(json.dumps(job) + "\n")
            self.proc.stdin.flush()
        except OSError:  # the worker died: its reader reports the exit and the job becomes a crash
            pass

    def kill(self) -> None:
        try:
            self.proc.kill()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            pass


def run_jobs(jobs: Sequence[dict[str, Any]], workers: int, game_timeout: float, log: Any = print) -> list[dict]:
    """Run ``jobs`` (``{i, match_id, mode, dataset}``) in ``workers`` worker processes; the results in job order."""
    q: "queue.Queue[tuple[int, int, str | None]]" = queue.Queue()
    pending = deque(jobs)
    results: dict[int, dict[str, Any]] = {}
    gen = 0
    ws: dict[int, _W] = {}
    t_all = time.monotonic()

    def crash(job: Mapping[str, Any], text: str) -> dict[str, Any]:
        return {"match_id": job["match_id"], "mode": job["mode"], "crash": text, "wall_s": None}

    def done(job: Mapping[str, Any], r: dict[str, Any]) -> None:
        results[int(job["i"])] = r
        end = r.get("end") or {}
        lv = r.get("lives") or [None, None]
        rx = r.get("react") or {}
        log(f"[{len(results)}/{len(jobs)} {time.monotonic() - t_all:6.0f}s] {job['match_id']} {job['mode']:4s}: "
            f"{end.get('reason')} r{end.get('round')} lives {lv[0]}-{lv[1]} wall {r.get('wall_s')}s"
            + (f" react {rx.get('type')} trig {rx.get('triggers')} bursts {rx.get('bursts')} spent "
               f"{rx.get('spent')}" if rx else "")
            + (f" CRASH {str(r['crash']).splitlines()[0][:160]}" if r.get("crash") else ""))

    def start(wid: int) -> None:
        nonlocal gen
        gen += 1
        ws[wid] = _W(wid, gen, q)
        ws[wid].give(pending.popleft() if pending else None)

    for wid in range(max(1, min(int(workers), len(jobs)))):
        start(wid)
    while len(results) < len(jobs):
        try:
            wid, g, line = q.get(timeout=5.0)
        except queue.Empty:
            now = time.monotonic()
            for wid2, w in list(ws.items()):
                if w.job is not None and now - w.t0 > game_timeout:
                    job = w.job
                    w.kill()
                    done(job, crash(job, f"timeout: killed after {game_timeout:.0f} s"))
                    w.job = None
                    if pending:
                        start(wid2)
            continue
        w = ws.get(wid)
        if w is None or w.gen != g:
            continue
        if line is None:  # the worker exited
            if w.job is not None:
                job = w.job
                w.job = None
                done(job, crash(job, f"worker exited (rc {w.proc.wait()})"))
                if pending:
                    start(wid)
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        job = w.job
        if job is None or int(msg.get("i", -1)) != int(job["i"]):
            continue
        done(job, msg["result"])
        w.give(pending.popleft() if pending else None)
    for w in ws.values():
        if w.job is None:
            try:
                w.proc.wait(timeout=60)
            except subprocess.TimeoutExpired:
                w.kill()
    return [results[int(j["i"])] for j in jobs]


# ------------------------------------------------------------------------------------------------------------------
# output
# ------------------------------------------------------------------------------------------------------------------
def _f(x: Any) -> str:
    if x is None:
        return "-"
    if isinstance(x, bool):
        return "yes" if x else "no"
    if isinstance(x, float):
        return f"{x:.2f}"
    return str(x)


def band_table(m: Mapping[str, Any]) -> list[str]:
    """The printed band table, the base table and each band's worst seats."""
    out = [f"band table (reacting seats; pass: survive >= {SURVIVE_MIN}, death >= {DEATH_MIN}, lives error <= "
           f"{LIVES_ERROR_MAX:g}, spend {SPEND_LO}-{SPEND_HI}, within {BASE_TOL} of base; judged at "
           f"{MIN_SEAT_BANDS} seat-bands):",
           f"  {'band':6s} {'n':>4s} {'surv':>9s} {'death':>9s} {'lives_err':>9s} {'spend':>6s} "
           f"{'base_surv':>9s} {'base_death':>10s} {'nwb':>4s} {'judged':>6s} {'trusted':>7s} censored"]
    for label, a in m["bands"].items():
        c = a["counts"]
        out.append(f"  {label:6s} {a['seat_bands']:4d} "
                   f"{_f(a['survive_agreement']):>5s}/{c['survive']:<3d} {_f(a['death_agreement']):>5s}/{c['died']:<3d} "
                   f"{_f(a['lives_error']):>9s} {_f(a['spend_ratio']):>6s} {_f(a['base_survive_agreement']):>9s} "
                   f"{_f(a['base_death_agreement']):>10s} {_f(a['not_worse_than_base']):>4s} {_f(a['judged']):>6s} "
                   f"{_f(a['trusted']):>7s} {c.get('censored') or '-'}")
    out.append("base (both seats as recorded, the simulator's ceiling):")
    out.append(f"  {'band':6s} {'n':>4s} {'surv':>9s} {'death':>9s} {'lives_err':>9s} {'spend':>6s}")
    for label, b in m["base"]["bands"].items():
        c = b["counts"]
        out.append(f"  {label:6s} {b['seat_bands']:4d} {_f(b['survive_agreement']):>5s}/{c['survive']:<3d} "
                   f"{_f(b['death_agreement']):>5s}/{c['died']:<3d} {_f(b['lives_error']):>9s} "
                   f"{_f(b['spend_ratio']):>6s}")
    out.append("reacting seats by failure kind (a seat-band can count under several):")
    out.append(f"  {'band':6s} {'died_early':>10s} {'survived_kill':>13s} {'over_spent':>10s} {'under_spent':>11s} "
               f"{'lives_error':>11s}")
    for label, a in m["bands"].items():
        f = a["counts"].get("fail") or {}
        dc = a["counts"].get("died_early_cause") or {}
        out.append(f"  {label:6s} {f.get('died_early', 0):10d} {f.get('survived_kill', 0):13d} "
                   f"{f.get('over_spent', 0):10d} {f.get('under_spent', 0):11d} {f.get('lives_error', 0):11d}"
                   f"   died early: no bursts {dc.get('no_bursts', 0)}, bursts too little "
                   f"{dc.get('bursts_too_little', 0)}, other (bursts bought nothing) {dc.get('other', 0)}")
    nn = sum(1 for s in m["seats"].values() if s.get("model") == "none")
    out.append(f"seats with model: none (type never reacts; not withheld, out of the model's lines): {nn}")
    for label, a in m["bands"].items():
        if a["trusted"]:
            continue
        out.append(f"band {label} not trusted: " + "; ".join(a["fix"] or ["-"]))
        for w in a["worst"]:
            out.append(f"    {w['seat']}: " + "; ".join(w["what"]))
    return out


def type_lines(m: Mapping[str, Any]) -> list[str]:
    """Per defender type of the reacting seats: seats, seats with a died-early / survived-the-kill cell, seats with a
    win band, mean withheld and released-by-delay inputs, mean bursts and burst spend."""
    by: dict[str, list[Mapping[str, Any]]] = {}
    for e in m["seats"].values():
        by.setdefault(str(e.get("type")), []).append(e)
    out = ["reacting seats by defender type:",
           f"  {'type':18s} {'seats':>5s} {'died_early':>10s} {'surv_kill':>9s} {'win_band':>8s} {'withheld':>8s} "
           f"{'released':>8s} {'bursts':>6s} {'spent':>7s}"]

    def mean(es: Sequence[Mapping[str, Any]], k: str) -> float:
        xs = [float(e.get(k) or 0) for e in es]
        return sum(xs) / len(xs) if xs else 0.0

    for t in sorted(by, key=lambda k: (-len(by[k]), k)):
        es = by[t]
        de = sum(1 for e in es if any(c.get("why") == "died early" for c in e["cells"]))
        sk = sum(1 for e in es if any(c.get("why") == "survived what killed him" for c in e["cells"]))
        wb = sum(1 for e in es if e.get("win_bands"))
        out.append(f"  {t:18s} {len(es):5d} {de:10d} {sk:9d} {wb:8d} {mean(es, 'withheld'):8.1f} "
                   f"{mean(es, 'withheld_released'):8.1f} {mean(es, 'bursts'):6.1f} {mean(es, 'spent'):7.0f}")
    return out


def example_lines(m: Mapping[str, Any], k_bands: int = 2, n: int = 5) -> list[str]:
    """For the ``k_bands`` bands with the most failing reacting seats, ``n`` of them (worst first): what went wrong,
    the round where sim and record part (:func:`part_round`) and what he had bought by then against the record."""
    bad: dict[str, list[tuple[str, Mapping[str, Any]]]] = {}
    for seat, e in m["seats"].items():
        for c in e["cells"]:
            if "censored" not in c and _what(c):
                bad.setdefault(c["band"], []).append((seat, c))
    out = []
    for b in sorted(bad, key=lambda x: (-len(bad[x]), _band_rank(x)))[:k_bands]:
        out.append(f"examples, band {b} ({len(bad[b])} failing reacting seats):")
        for seat, c in sorted(bad[b], key=lambda sc: (-_badness(sc[1]), sc[0]))[:n]:
            p = m["seats"][seat].get("part")
            e = m["seats"][seat]
            ps = ("never part" if p is None else
                  f"part at round {p['r']} ({'; '.join(p['why'])}); by then defence {p['sim_def']} vs record "
                  f"{p['rec_def']}, {p['bursts']} bursts spending {p['burst_spent']:.0f}")
            out.append(f"  {seat} [{e.get('type')}]: {'; '.join(_what(c))}; {ps}")
    return out


def latency_lines(cases: Sequence[tuple[str, int, str | None]] = (("upgrades_in_place", 1, "RBG"),
                                                                    ("ability_first", 5, "RBG"))) -> list[str]:
    """The latency cells of ``defender_types.json`` (ticks at p10 / p50 / p90): the cells the ``cases`` (type, round,
    threat class) resolve to, and every cell whose p90 is above 900 ticks."""
    from bloonsim.opponent.types import band_key, band_of, load_types

    tys = {t.name: t for t in load_types()}
    out = ["latency cells (ticks; p10 / p50 / p90, n):"]

    def key_of(t: Any, band: int, cls: str | None) -> str:
        bk = band_key(band)
        for k in (f"{bk}|{cls}" if cls else None, f"{bk}|*", f"*|{cls}" if cls else None, "*"):
            if k is not None and k in t.latency:
                return k
        return "(default)"

    for name, rnd, cls in cases:
        t = tys.get(name)
        if t is None:
            continue
        b = band_of(rnd)
        lat = t.latency_of(b, cls)
        out.append(f"  {name} round {rnd} {cls}: cell {key_of(t, b, cls)}: {lat.q(0.1):.0f} / {lat.q(0.5):.0f} / "
                   f"{lat.q(0.9):.0f} (n {lat.n})")
    hi = [(name, k, lat) for name, t in sorted(tys.items()) for k, lat in sorted(t.latency.items())
          if lat.q(0.9) > 900]
    out.append(f"  cells with p90 above 900 ticks: {len(hi)} of "
               f"{sum(len(t.latency) for t in tys.values())}")
    for name, k, lat in hi:
        out.append(f"    {name} {k}: {lat.q(0.1):.0f} / {lat.q(0.5):.0f} / {lat.q(0.9):.0f} (n {lat.n})")
    return out


def _lives_by_round(sim: Mapping[int, Sequence[Any]], start: Any) -> dict[int, int]:
    """Round -> lives at its end, as ``start`` minus the summed ``LIVES_LOST`` of the sim's rounds so far (the
    Sampler's lives are its last sample of the round, up to a chunk stale)."""
    if start is None:
        return {}
    out, left = {}, int(start)
    for r in sorted(sim):
        left -= int(sim[r][2] or 0)
        out[r] = max(0, left)
    return out


def detail_lines(results: Sequence[Mapping[str, Any]], mids: Sequence[str]) -> list[str]:
    """Per record of ``mids``, per reacting seat: round by round lives / lost / defence value of the record, the
    reacting game (A or B) and the base game."""
    by = {(str(g["match_id"]), str(g["mode"])): g for g in results}
    out = []
    for mid in mids:
        for mode in ("A", "B"):
            g = by.get((mid, mode))
            bg = by.get((mid, "base"))
            if g is None:
                continue
            s = REACT_SLOT[mode]
            rec = (g.get("record") or {}).get(str(s)) or {}
            rx = g.get("react") or {}
            sim = {int(x[0]): x for x in (g.get("rounds") or [[], []])[s]}
            bs = {int(x[0]): x for x in ((bg or {}).get("rounds") or [[], []])[s]}
            end = g.get("end") or {}
            bend = (bg or {}).get("end") or {}
            out.append(f"{mid}/{s} (run {mode}; type {rx.get('type')} [{rx.get('type_source')}], withheld "
                       f"{rx.get('withheld')}, triggers {rx.get('triggers')}, bursts {rx.get('bursts')}, spent "
                       f"{rx.get('spent')}; record died {rec.get('died')} r{rec.get('death_round')}; run {mode} end "
                       f"{end.get('reason')} r{end.get('round')} lives {g.get('lives')}; base end {bend.get('reason')} "
                       f"r{bend.get('round')} lives {(bg or {}).get('lives')})"
                       + (f" CRASH {str(g['crash']).splitlines()[0][:120]}" if g.get("crash") else ""))
            out.append(f"   {'r':>3s} | {'rec lives':>9s} {mode + ' lives':>8s} {'base':>6s} | {'rec lost':>8s} "
                       f"{mode + ' lost':>7s} {'base':>5s} | {'rec def':>8s} {mode + ' def':>8s} {'base def':>8s}"
                       "   (lives at the round end; sim lives = start - its LIVES_LOST events; def at the round end)")
            rr = rec.get("rounds") or []
            start = rr[0]["lives"] if rr and rr[0].get("lives") is not None else None
            la = _lives_by_round(sim, start)
            lb = _lives_by_round(bs, start)
            for x in rr:
                r = int(x["r"])
                a, b = sim.get(r), bs.get(r)
                out.append(f"   {r:3d} | {_f(x['lives_end']):>9s} {_f(la.get(r)):>8s} "
                           f"{_f(lb.get(r)):>6s} | {_f(x['lost']):>8s} {_f(a[2] if a else None):>7s} "
                           f"{_f(b[2] if b else None):>5s} | {_f(x['def_value_end']):>8s} "
                           f"{_f(a[3] if a else None):>8s} {_f(b[3] if b else None):>8s}")
    return out


def _detail_row(g: Mapping[str, Any]) -> dict[str, Any]:
    """The compact per-game row kept in the file (no wall time: the file is deterministic)."""
    return {"match_id": g.get("match_id"), "mode": g.get("mode"), "end": g.get("end"), "lives": g.get("lives"),
            "digest": g.get("digest"), "native": g.get("native"), "react": g.get("react"), "pro": g.get("pro"),
            "rounds": g.get("rounds"), "crash": g.get("crash")}


def write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, indent=1, sort_keys=True, default=str) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="tools/league.py validity",
                                 description="The opponent validity run: pro against pro, no bot (DESIGN_OPPONENT §3).")
    ap.add_argument("--limit", type=int, default=None, help="only the first N records (pool order)")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--out", default=None, help="the file to write (default game_data/league/validity.json)")
    ap.add_argument("--detail", type=int, default=DETAIL_RECORDS,
                    help="print round-by-round numbers of the first K records")
    ap.add_argument("--game-timeout", type=float, default=GAME_TIMEOUT_S)
    ap.add_argument("--cells", action="store_true", help="print the latency cells (p10 / p50 / p90) and exit")
    ap.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args(list(argv) if argv is not None else None)
    if a.worker:
        return _worker()
    if a.cells:
        print("\n".join(latency_lines()))
        return 0
    from bloonsim.league.pool import load_pool

    t0 = time.monotonic()
    pool = load_pool()
    ds = str((pool.get("dataset") or {}).get("path") or "")
    if not ds:
        from bloonsim.trace.dataset import default_dataset_dir

        ds = str(default_dataset_dir())
    mids = pool_records(pool)
    if a.limit is not None:
        mids = mids[: max(0, int(a.limit))]
    jobs = [{"i": i * len(MODES) + j, "match_id": mid, "mode": mode, "dataset": ds}
            for i, mid in enumerate(mids) for j, mode in enumerate(MODES)]
    out_path = Path(a.out) if a.out else paths.path(paths.VALIDITY)
    print(f"validity: {len(mids)} records x {len(MODES)} games = {len(jobs)} games on {a.workers} workers "
          f"-> {out_path}", flush=True)
    results = run_jobs(jobs, a.workers, float(a.game_timeout), log=lambda s: print(s, flush=True))
    m = measure(results)
    doc = {"schema": SCHEMA,
           "params": {"survive_min": SURVIVE_MIN, "death_min": DEATH_MIN, "lives_error_max": LIVES_ERROR_MAX,
                      "spend_lo": SPEND_LO, "spend_hi": SPEND_HI, "base_tol": BASE_TOL, "death_rounds": DEATH_ROUNDS,
                      "min_seat_bands": MIN_SEAT_BANDS, "limit": a.limit},
           "dataset": {"path": ds, "manifest_sha256": (pool.get("dataset") or {}).get("manifest_sha256")},
           "records_dataset": paths.records_dataset_facts(list(mids)),
           "records": list(mids), "games": len(results), "crashes": m["crashes"], "bands": m["bands"],
           "base": m["base"], "seats": m["seats"], "detail": [_detail_row(g) for g in results]}
    write_json(out_path, doc)
    walls = [float(g["wall_s"]) for g in results if g.get("wall_s") is not None]
    lines = band_table(m)
    lines += type_lines(m)
    lines += example_lines(m)
    lines.append(f"crashes: {len(m['crashes'])}" + (f" ({', '.join(m['crashes'])})" if m["crashes"] else ""))
    from bloonsim.league import scoring as SC

    tb = sorted(SC.trusted_bands(doc), key=_band_rank)
    nwb = sum(1 for s in m["seats"].values() if s["win_bands"])
    lines.append(f"trusted bands: {', '.join(tb) or 'none'}; wins trusted: {SC.wins_trusted(doc)}; seats with a win "
                 f"band: {nwb} of {len(m['seats'])}")
    if walls:
        lines.append(f"time: {len(walls)} games, mean {statistics.mean(walls):.1f} s, median "
                     f"{statistics.median(walls):.1f} s, max {max(walls):.1f} s per game; wall "
                     f"{time.monotonic() - t0:.0f} s on {a.workers} workers")
    if a.detail:
        lines += detail_lines(results, mids[: int(a.detail)])
    lines.append(f"wrote {out_path}")
    print("\n".join(lines), flush=True)
    return 0


__all__ = ["BASE_TOL", "DEATH_MIN", "DEATH_ROUNDS", "LIVES_ERROR_MAX", "MIN_SEAT_BANDS", "MODES", "SPEND_HI",
           "SPEND_LO", "SURVIVE_MIN", "bands", "main", "measure", "pool_records", "record_match_config",
           "record_outcome", "recorded_rounds", "run_jobs", "run_match", "seat_cells"]
