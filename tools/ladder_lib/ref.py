"""The pro reference runs P (``ROUND_LADDER.md`` §2.1 item 5, brief L1 item 3; holds: L2 item 3).

    tools/ladder.py ref [--k-max 6] [--procs 4] [--matches ...] [--rerun]

Per pool record: the match with BOTH seats as recorded (``validity.run_match``'s mode ``base`` construction:
``validity.record_match_config``, two ``pro_recorded`` seats, no lives offset), driven with the ladder's
:class:`ladder_lib.game.Driver` to T(k_max + 2), the snapshot of both slots at every round start T(j+1), j = 1 ..
k_max + 1, and the frozen hold of round j for each slot (the other slot's logged submissions of round j+1 played on
a clone taken at T(j+1)). Beside it, from the record for both slots: lives, cash, income and the board rebuilt from
the recorded actions at the record's start of round j+1, and the slot's recorded actions and sends by round. Written
to ``ladder/_ref/<match>.json`` (``ladder-ref/1``). A match where a seat's towers are not all native cannot be run:
the record part only, ``sim: null`` and the reason.

Record ticks: ``rec["rounds"][i]["start"][slot]`` (slot 0's when the slot's own is missing), ``rec["lives"]``
(``[tick, lives]`` change points), ``rec["series"]`` (``[tick, cash, income, lives]`` samples about every 2 s plus one
at every round start), ``rec["actions"]`` / ``rec["sends"]`` are all trace ticks; engine tick = trace tick -
``tick_offset``.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any, Mapping, Sequence

SCHEMA = "ladder-ref/1"


def _at(rows: Sequence[Sequence[Any]], tick: int) -> Sequence[Any] | None:
    """The last row whose first field is at or before ``tick``."""
    best = None
    for row in rows or ():
        if int(row[0]) <= int(tick):
            best = row
        else:
            break
    return best


def record_starts(rec: Mapping[str, Any], slot: int) -> dict[int, int]:
    """round -> trace tick of the slot's recorded round start (slot 0's when its own is missing)."""
    out = {}
    for x in rec.get("rounds") or ():
        st = list(x.get("start") or []) + [None, None]
        t = st[int(slot)] if st[int(slot)] is not None else st[0]
        if t is not None:
            out[int(x["round"])] = int(t)
    return out


def record_board(rec: Mapping[str, Any], slot: int, tick: int) -> list[list[Any]]:
    """The slot's board ``[type, p1, p2]`` rebuilt from its recorded ``PlaceTower`` / ``UpgradeTower`` /
    ``SellTower`` actions (placement ordinals) at or before trace tick ``tick`` (``validity.recorded_rounds``'s
    rule)."""
    board: dict[int, list[Any]] = {}
    acts = sorted((a for a in rec.get("actions") or () if int(a.get("p", -1)) == int(slot)),
                  key=lambda a: int(a["tick"]))
    for a in acts:
        if int(a["tick"]) > int(tick):
            break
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
    return [v for _k, v in sorted(board.items())]


def record_part(rec: Mapping[str, Any], gd: Any, k_max: int) -> dict[str, Any]:
    """``{slot: {j: {tick, engine_tick, lives, cash, income, towers, farms, farm_tiers, def_value, farm_rate,
    sell_total, liquid}}}`` at the record's start of round j+1 (j = 1 .. k_max + 1; a round the record never started
    is left out). ``sell_total`` is the game-data sell value of the rebuilt board (``takeover.sell_value_of``: no
    bank balance, no discount); the record has no tower ids, so it is an estimate."""
    from bloonsim.economy.ledger import farm_rate
    from bloonsim.league.reference import board_value
    from bloonsim.league.row import ECO_TOWERS, FARM
    from bloonsim.league.takeover import sell_value_of

    off = int(rec.get("tick_offset") or 0)
    out: dict[str, Any] = {}
    for s in (0, 1):
        st = record_starts(rec, s)
        lives = (rec.get("lives") or {}).get(str(s)) or []
        series = (rec.get("series") or {}).get(str(s)) or []
        per: dict[str, Any] = {}
        for j in range(1, int(k_max) + 2):
            t = st.get(j + 1)
            if t is None:
                continue
            lv = _at(lives, t)
            sr = _at(series, t)
            board = record_board(rec, s, t)
            cash = float(sr[1]) if sr is not None else None
            sell = float(sum(sell_value_of(gd, str(b[0]), int(b[1]), int(b[2])) for b in board))
            eco = [(str(b[0]), int(b[1]), int(b[2])) for b in board if str(b[0]) in ECO_TOWERS]
            try:
                fr = round(float(farm_rate(gd, eco)), 2)
            except Exception:  # noqa: BLE001
                fr = None
            farms = [b for b in board if str(b[0]) == FARM]
            per[str(j)] = {"tick": int(t), "engine_tick": int(t) - off, "sample_tick": None if sr is None else int(sr[0]),
                           "lives": None if lv is None else int(lv[1]), "cash": cash,
                           "income": float(sr[2]) if sr is not None else None, "towers": board,
                           "farms": len(farms), "farm_tiers": sum(int(b[1]) + int(b[2]) for b in farms),
                           "def_value": round(float(board_value(gd, board)), 1), "farm_rate": fr,
                           "sell_total": sell, "liquid": None if cash is None else round(cash + sell, 2)}
        out[str(s)] = per
    return out


def recorded_by_round(rec: Mapping[str, Any]) -> dict[str, Any]:
    """``{slot: {actions: {r: [[tick, type, tower_type, tower, path, x, y]]}, sends: {r: [[tick, bloonset, camo, regen,
    cost, eco]]}}}`` (trace ticks, the record's round ``r``)."""
    out: dict[str, Any] = {}
    for s in (0, 1):
        acts: dict[str, list] = {}
        for a in rec.get("actions") or ():
            if int(a.get("p", -1)) != s:
                continue
            acts.setdefault(str(a.get("r")), []).append([a.get("tick"), a.get("type"), a.get("tower_type"),
                                                         a.get("tower"), a.get("path"), a.get("x"), a.get("y")])
        sends: dict[str, list] = {}
        for x in rec.get("sends") or ():
            if int(x.get("p", -1)) != s:
                continue
            sends.setdefault(str(x.get("r")), []).append([x.get("tick"), x.get("bloonset"), bool(x.get("camo")),
                                                          bool(x.get("regen")), x.get("cost"), x.get("eco")])
        out[str(s)] = {"actions": acts, "sends": sends}
    return out


def untrusted_slots(ref: Mapping[str, Any] | None) -> dict[int, str]:
    """[pool-roles] slot -> why its run P is not to be used for any quantity: the slot's loadout as played (the
    reference file's ``towers``) holds a tower of ``paths.POOL_EXCLUDE_TOWERS_AS_OPPONENT`` (its recorded aims replayed
    open loop). {} for no reference."""
    from bloonsim.league import paths

    bad = set(paths.POOL_EXCLUDE_TOWERS_AS_OPPONENT)
    out: dict[int, str] = {}
    for s, towers in ((ref or {}).get("towers") or {}).items():
        hit = sorted(set(towers or ()) & bad)
        if hit:
            out[int(s)] = f"manual-aim tower {', '.join(hit)} replayed open loop"
    return out


def _native_problem(rec: Mapping[str, Any]) -> str | None:
    from bloonsim.fast.bridge import native_tower_types
    from bloonsim.league.pool import record_towers

    native = native_tower_types()
    if native is None:
        return None
    for s in (0, 1):
        bad = [t for t in record_towers(dict(rec), s) if t not in native]
        if bad:
            return f"slot {s}: non-native tower {', '.join(bad)}"
    return None


def run_sim(rec: Mapping[str, Any], gd: Any, k_max: int, dataset: str | Path) -> dict[str, Any]:
    """Run P to T(k_max + 2): ``{round_ticks, stop_ticks, snaps: {j: {"0": snap, "1": snap}}, hold: {j: {"0":
    {h1}, "1": {h1}}}, end, digest, actions: {slot: [[tick, round, type, what, a, b, ok]]}, wall_s}``."""
    from bloonsim.fast import Rollout
    from bloonsim.league import game as G
    from bloonsim.league import validity as VV
    from bloonsim.league.row import Sampler
    from bloonsim.match.match import new_state
    from bloonsim.match.runner import PlayerSlot, start_players

    from ladder_lib.game import Driver, snapshot
    from ladder_lib.hold import frozen_hold
    from ladder_lib.params import LadderParams

    t0 = time.perf_counter()
    mid = str(rec["match_id"])
    cfg, seats = VV.record_match_config(rec, gd)
    players = []
    for s in (0, 1):
        fx = {"fid": f"{mid}/{s}#0", "seat": f"{mid}/{s}", "seed": VV.seat_seed(mid, s), "opp_kind": "pro_recorded",
              "withhold": True, "seat_row": {**seats[s], "match_id": mid}}
        players.append(G.make_opponent(fx, gd, s, str(dataset)))
    slots = [PlayerSlot(p, decision_period_ticks=1, reaction_delay_ticks=0) for p in players]
    r = Rollout(new_state(cfg, gd), gd, copy=False, require_native=False)
    for i, s in enumerate(slots):
        bind = getattr(s.player, "bind_match", None)
        if bind is not None:
            bind(r, i)
    start_players(r, (slots[0], slots[1]))
    sampler = Sampler(gd, 0)
    log: list[tuple] = []
    drv = Driver(r, slots, -1, [], log, sampler, int(cfg.max_ticks) + G.CHUNK_TICKS)
    snaps: dict[str, Any] = {}
    holds: dict[str, Any] = {}
    clones: dict[int, Any] = {}
    pad = int(LadderParams().HOLD_PAD_TICKS)
    ended = "rounds"
    for j in range(1, int(k_max) + 2):
        if not drv.to_round(j + 1):
            ended = "over" if r.over else "cap"
            break
        ms = r.state
        snaps[str(j)] = {str(s): snapshot(ms, s, gd, sampler) for s in (0, 1)}
        if j <= int(k_max):
            clones[j] = r.clone()
        for h in (1, 2):  # round i's hold through round i+h: the submissions are known at T(i+h+1)
            i = j - h
            if i not in clones:
                continue
            cap = int(sampler._round_tick.get(i + h + 1, r.tick)) + pad
            for s in (0, 1):
                holds.setdefault(str(i), {}).setdefault(str(s), {})[f"h{h}"] = frozen_hold(
                    clones[i], gd, s, 1 - s, log, i + 1, i + h, cap)
            if h == 2:
                del clones[i]
    ms = r.state
    return {"round_ticks": {str(k): int(v) for k, v in sorted(sampler._round_tick.items())},
            "stop_ticks": {str(k): int(v) for k, v in sorted(drv.stop_ticks.items())},
            "snaps": snaps, "hold": holds,
            "end": {"why": ended, "tick": int(ms.tick), "round": int(ms.round.current or 0),
                    "lives": [int(ms.players[0].lives), int(ms.players[1].lives)]},
            "actions": _split_rows(log, ms, sampler),
            "digest": r.digest(), "python_ticks": int(r.python_ticks), "wall_s": round(time.perf_counter() - t0, 2)}


def _split_rows(log: Sequence[tuple], ms: Any, sampler: Any) -> dict[str, list]:
    from ladder_lib.game import action_rows

    return {str(s): action_rows([x for x in log if int(x[2]) == s], ms, sampler) for s in (0, 1)}


def run_ref(match_id: str, k_max: int, dataset: str | Path | None) -> dict[str, Any]:
    """Run P of ``match_id`` and build the record part (module docstring); never raises (``crash``)."""
    from bloonsim.league import paths
    from bloonsim.league import validity as VV
    from bloonsim.league.pool import record_towers
    from bloonsim.players.pro import load_records, record_round_starts

    from ladder_lib.game import crash_text

    mid = str(match_id)
    out: dict[str, Any] = {"schema": SCHEMA, "match_id": mid, "k_max": int(k_max), "sim": None, "sim_reason": None,
                           "record": None, "recorded": None, "crash": None}
    try:
        ds = paths.records_dataset(dataset, mid)
        rec = load_records(str(ds))[mid]
        gd = VV._gd_of(rec)
        out.update({"dataset": str(ds), "map": rec.get("map"), "tick_offset": int(rec.get("tick_offset") or 0),
                    "winner": (rec.get("result") or {}).get("winner"),
                    "record_round_starts": {str(k): v for k, v in sorted(record_round_starts(dict(rec)).items())},
                    "towers": {str(s): list(record_towers(dict(rec), s)) for s in (0, 1)}})
        out["record"] = record_part(rec, gd, k_max)
        out["recorded"] = recorded_by_round(rec)
        why = _native_problem(rec)
        if why is not None:
            out["sim_reason"] = why
        else:
            out["sim"] = run_sim(rec, gd, k_max, ds)
    except Exception as e:  # noqa: BLE001
        out["crash"] = crash_text(e)
    return out


def ref_path(match_id: str) -> Path:
    from ladder_lib.params import ref_dir

    return ref_dir() / f"{match_id}.json"


def load_ref(match_id: str) -> dict[str, Any] | None:
    f = ref_path(match_id)
    if not f.is_file():
        return None
    return json.loads(f.read_text(encoding="utf-8"))


def pool_refs() -> dict[str, dict[str, Any]]:
    """``{match_id: ref}`` of the pool's records (league ``records`` and the P-only ``p_records``) that have a reference
    file. B6 (2026-11-13): the searches and the kill drill read every ``*.json`` of ``ladder/_ref``, which still held
    85 files of records out of the ZOMG pool (the 116-record pool of every pro room, built on an older engine); the
    measure's context (``table.Context``) now reads the pool's records only, as ``ref`` builds them."""
    from bloonsim.league import pool as P

    pool = P.load_pool()
    out: dict[str, dict[str, Any]] = {}
    for mid in sorted({str(m) for m in list(pool["records"]) + list(pool.get("p_records") or ())}):
        try:
            g = load_ref(mid)
        except (OSError, ValueError):
            g = None
        if g:
            out[mid] = g
    return out


def main_ref_one(argv: Sequence[str] | None = None) -> int:
    """``ladder.py ref-one --match M --k-max K``: one reference run, written to ``ladder/_ref/<M>.json``."""
    from bloonsim.league import game as G
    from bloonsim.league import pool as P

    from ladder_lib.game import write_json

    ap = argparse.ArgumentParser(prog="tools/ladder.py ref-one", description="One pro reference run P.")
    ap.add_argument("--match", required=True)
    ap.add_argument("--k-max", type=int, default=6)
    ap.add_argument("--allow-hash-seed", action="store_true")
    a = ap.parse_args(list(argv) if argv is not None else None)
    hs = G.hash_seed_problem()
    if hs is not None and not a.allow_hash_seed:
        print(f"ref-one {a.match}: refused: {hs}", file=sys.stderr)
        return 2
    pool = P.load_pool()
    res = run_ref(a.match, a.k_max, (pool.get("dataset") or {}).get("path"))
    write_json(ref_path(a.match), res)
    sim = res.get("sim") or {}
    print(f"ref-one {a.match}: sim {'ok' if sim else res.get('sim_reason')} T {sim.get('round_ticks')} "
          f"wall {sim.get('wall_s')} s" + (f"\ncrash: {res['crash']}" if res.get("crash") else ""))
    return 0


def main_ref(argv: Sequence[str] | None = None) -> int:
    """``ladder.py ref``: :func:`main_ref_one` for every pool record (or ``--matches``) in child processes."""
    import bloonsim
    from bloonsim.league import pool as P
    from bloonsim.league import version as V
    from bloonsim.league.takeover import run_procs

    from ladder_lib.game import script_path
    from ladder_lib.params import ref_dir

    ap = argparse.ArgumentParser(prog="tools/ladder.py ref", description="The pro reference runs P (cached).")
    ap.add_argument("--k-max", type=int, default=6)
    ap.add_argument("--procs", type=int, default=4)
    ap.add_argument("--matches", nargs="*", default=None)
    ap.add_argument("--seats", nargs="*", default=None, help="seats <match>/<slot>: their matches")
    ap.add_argument("--rerun", action="store_true")
    ap.add_argument("--cap-s", type=float, default=600.0)
    a = ap.parse_args(list(argv) if argv is not None else None)
    root = Path(bloonsim.__file__).resolve().parents[1]
    mids = list(a.matches or [])
    mids += [str(s).split("/")[0] for s in a.seats or ()]
    if not mids:  # [pool-roles] the P seats only's records too (their run P is untrusted, the record part is used)
        pool = P.load_pool()
        mids = [str(m) for m in list(pool["records"]) + list(pool.get("p_records") or ())]
    mids = sorted(set(mids))
    jobs = []
    have = 0
    for mid in mids:
        f = ref_path(mid)
        if f.is_file() and not a.rerun:
            try:
                if int(json.loads(f.read_text(encoding="utf-8")).get("k_max") or 0) >= a.k_max:
                    have += 1
                    continue
            except (OSError, ValueError):
                pass
        cmd = V.game_cmd(root, str(script_path()), "ref-one", "--match", mid, "--k-max", str(a.k_max))
        jobs.append((mid, cmd, ref_dir() / "_proc" / f"{mid}.log"))
    print(f"ref: {len(jobs)} matches to run ({have} cached), k_max {a.k_max}, {a.procs} at a time, root {root}",
          flush=True)
    t0 = time.perf_counter()
    n = [0]

    def done(mid: str, rc: Any, log: Path) -> None:
        n[0] += 1
        g = load_ref(mid) or {}
        sim = g.get("sim") or {}
        print(f"[{n[0]}/{len(jobs)}] {mid}: rc {rc} sim {'ok' if sim else g.get('sim_reason')} end "
              f"{sim.get('end')} wall {sim.get('wall_s')} s" + (" CRASH" if g.get("crash") else ""), flush=True)

    rcs = run_procs(jobs, a.procs, a.cap_s, done)
    print(f"ref: {len(rcs)} runs, {sum(1 for v in rcs.values() if v != 0)} non-zero exits, wall "
          f"{time.perf_counter() - t0:.0f} s -> {ref_dir()}")
    return 0


__all__ = ["load_ref", "main_ref", "main_ref_one", "pool_refs", "record_part", "run_ref", "run_sim"]
