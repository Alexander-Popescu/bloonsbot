"""The league's opponents: pro seats of the real-match dataset, and the deterministic fixture schedule.

    python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/league.py pool [--dataset DIR]

**Records** (``docs/league/DESIGN.md`` §2). A record enters when all hold:

1. it is a pro record (``trace.propos.select_records(load_matches(ds), "pro")``) and not a later recording of an
   already recorded match (``dataset_tables.duplicates`` over the whole dataset);
2. its sends are attributed (``dataset_tables.sends_attributed``: not Play With Fire), ``mode == "Arena"`` and the
   ruleset is ``Default`` or ``FreePowerups_BoostsOnly``;
3. ``inputs/<id>.json`` loads with placement-ordinal tower refs (``dataset.load_inputs``);
4. it ended by lives, or reached round :data:`MIN_FINAL_ROUND` (an early surrender is not a strong seat);
5. its ``positions_v6/_index.json`` entry has ``fidelity_ok_rows / rows >= MIN_SEAT_FIDELITY``.

**Seats.** A slot of an entered record is a seat when its towers (``players.pro.record_slot``: the lottery tower
dropped) are all in ``fast.bridge.native_tower_types()``. Weight 2 for the winner's seat, else 1.

**Schedule.** A fixture is ``{fid: "<match_id>/<slot>#<k>", seat, seed}`` for ``k`` in ``0..weight-1`` with ``seed =
int(sha1(fid)[:8], 16)``; the schedule is every fixture sorted by ``sha1(fid)`` (deterministic, any prefix a spread
sample, new records never reorder old fixtures).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from collections import Counter
from pathlib import Path
from typing import Any, Sequence

from bloonsim.league import paths

SCHEMA = "league-pool/1"
POOL_FILE = "pool.json"
MIN_SEAT_FIDELITY = 0.4
#: the pool size is also printed at these thresholds (design §11.7)
FIDELITY_PROBES = (0.25, 0.4, 0.6)
MIN_FINAL_ROUND = 10
MODE = "Arena"
RULESETS = ("Default", "FreePowerups_BoostsOnly")
WEIGHT_WINNER = 2
WEIGHT_OTHER = 1


def _dataset(dataset: Path | None) -> Path:
    if dataset is not None:
        return Path(dataset)
    from bloonsim.trace.dataset import default_dataset_dir

    return Path(default_dataset_dir())


def _sha1(s: str) -> str:
    return hashlib.sha1(s.encode("utf-8")).hexdigest()


def _manifest_sha256(ds: Path) -> str | None:
    from bloonsim.trace.dataset import MANIFEST, sha256_file

    f = ds / MANIFEST
    return sha256_file(f) if f.is_file() else None


def _room(rec: dict[str, Any]) -> str:
    return str((rec.get("room") or {}).get("name") or "(none)")


def _fidelity_of(index: dict[str, dict], mid: str) -> float | None:
    e = index.get(mid)
    if not e or not int(e.get("rows") or 0):
        return None
    return round(int(e.get("fidelity_ok_rows") or 0) / int(e["rows"]), 4)


def _last_input_ticks(actions: Sequence[Any]) -> dict[int, int]:
    """Per player the last tick of a player input (mirror inputs left out)."""
    from bloonsim.trace.dataset import MIRROR_TYPES

    out: dict[int, int] = {}
    for ta in actions:
        p = int(ta.player)
        if p not in (0, 1) or type(ta.action).__name__ in MIRROR_TYPES:
            continue
        out[p] = max(out.get(p, 0), int(ta.tick))
    return out


def screen_records(ds: Path, min_fidelity: float = MIN_SEAT_FIDELITY) -> tuple[list[dict[str, Any]], Counter,
                                                                              dict[str, Any]]:
    """(records that enter with their facts, skip reasons, dataset facts). Each entry: ``{rec, fidelity,
    last_ticks}``. Conditions 1-5 of the module docstring; the fidelity condition is applied last so the caller can
    re-count at other thresholds (entries below ``min_fidelity`` are kept with ``below: True``)."""
    from bloonsim.trace import dataset as DS
    from bloonsim.trace import dataset_tables as DT
    from bloonsim.trace import positions as PS
    from bloonsim.trace import propos as PP
    from bloonsim.trace.inputs import REF_ORDINAL

    allrecs = DS.load_matches(ds)
    pro, _ = PP.select_records(allrecs, "pro")
    dups = DT.duplicates(allrecs)
    index = PS.load_index(ds / PS.POSITIONS_V6)
    skipped: Counter = Counter()
    out: list[dict[str, Any]] = []
    for rec in sorted(pro, key=lambda r: r["match_id"]):
        mid = rec["match_id"]
        if mid in dups:
            skipped["duplicate"] += 1
            continue
        if not DT.sends_attributed(rec):
            skipped["sends not attributed (Play With Fire)"] += 1
            continue
        if rec.get("mode") != MODE:
            skipped[f"mode {rec.get('mode')}"] += 1
            continue
        if rec.get("ruleset") not in RULESETS:
            skipped[f"ruleset {rec.get('ruleset')}"] += 1
            continue
        try:
            acts, ref = DS.load_inputs(ds, mid)
        except (OSError, ValueError, KeyError, TypeError):
            skipped["inputs missing or unreadable"] += 1
            continue
        if ref != REF_ORDINAL:
            skipped["inputs not placement ordinals"] += 1
            continue
        res = rec.get("result") or {}
        if not (res.get("ended") == "lives" or int(res.get("final_round") or 0) >= MIN_FINAL_ROUND):
            skipped[f"ended early (before round {MIN_FINAL_ROUND}, not by lives)"] += 1
            continue
        fid = _fidelity_of(index, mid)
        if fid is None:
            skipped["no positions_v6 index entry"] += 1
            continue
        out.append({"rec": rec, "fidelity": fid, "last_ticks": _last_input_ticks(acts),
                    "below": fid < min_fidelity})
    facts = {"path": str(ds), "manifest_sha256": _manifest_sha256(ds), "records": len(allrecs),
             "pro_records": len(pro)}
    return out, skipped, facts


def seats_of(entry: dict[str, Any], native: frozenset[str] | None) -> tuple[list[dict[str, Any]], int]:
    """(seat rows of one entered record, slots dropped for a non-native tower)."""
    from bloonsim.players.pro import record_slot

    rec = entry["rec"]
    res = rec.get("result") or {}
    winner = res.get("winner")
    out, dropped = [], 0
    for slot in (0, 1):
        row = record_slot(rec, slot)
        towers = list(row["towers"])
        if not towers or (native is not None and not all(t in native for t in towers)):
            dropped += 1
            continue
        won = None if winner is None else int(winner) == slot
        out.append({
            "seat": f"{rec['match_id']}/{slot}", "match_id": str(rec["match_id"]), "slot": slot,
            "map": row["map"], "side": row["side"], "towers": towers, "powers": list(row["powers"]),
            "mode": row["mode"], "ruleset": row["ruleset"], "room": _room(rec), "won": won,
            "final_round": int(res.get("final_round") or 0),
            "last_tick": int(entry["last_ticks"].get(slot, 0)), "fidelity": entry["fidelity"],
            "weight": WEIGHT_WINNER if won else WEIGHT_OTHER,
        })
    return out, dropped


def build_pool(dataset: Path | None = None, *, min_fidelity: float = MIN_SEAT_FIDELITY,
               write: bool = True) -> dict:
    """Screen the dataset, build the seats and write ``pool/pool.json`` (``write``). Returns the pool."""
    from bloonsim.fast.bridge import native_tower_types

    ds = _dataset(dataset)
    entries, skipped, facts = screen_records(ds, min_fidelity)
    native = native_tower_types()
    seats: list[dict[str, Any]] = []
    records: list[str] = []
    probes: dict[str, dict[str, int]] = {}
    dropped_native = 0
    for thr in FIDELITY_PROBES:
        probes[f"{thr:g}"] = {"records": 0, "seats": 0, "fixtures": 0}
    for e in entries:
        ss, dropped = seats_of(e, native)
        for thr in FIDELITY_PROBES:
            if e["fidelity"] >= thr:
                pr = probes[f"{thr:g}"]
                pr["records"] += 1
                pr["seats"] += len(ss)
                pr["fixtures"] += sum(s["weight"] for s in ss)
        if e["below"]:
            skipped[f"fidelity below {min_fidelity:g}"] += 1
            continue
        records.append(e["rec"]["match_id"])
        dropped_native += dropped
        seats += ss
    seats.sort(key=lambda s: s["seat"])
    pool = {
        "schema": SCHEMA, "min_seat_fidelity": min_fidelity,
        "dataset": {**facts, "native_towers": sorted(native) if native is not None else None},
        "records": sorted(records), "skipped": dict(sorted(skipped.items())),
        "seats_dropped_non_native": dropped_native, "fidelity_probes": probes,
        "seats": seats,
    }
    pool["fixtures"] = len(schedule(pool))
    if write:
        out = paths.path(paths.POOL, POOL_FILE)
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_name(out.name + ".tmp")
        tmp.write_text(json.dumps(pool, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(tmp, out)
    return pool


def load_pool() -> dict:
    """``pool/pool.json`` (``tools/league.py pool`` builds it)."""
    f = paths.path(paths.POOL, POOL_FILE)
    if not f.is_file():
        raise FileNotFoundError(f"{f}: no pool yet (run tools/league.py pool)")
    return json.loads(f.read_text(encoding="utf-8"))


def schedule(pool: dict) -> list[dict]:
    """Every fixture ``{fid, seat, seed}`` of the pool, sorted by ``sha1(fid)`` (module docstring)."""
    out = []
    for s in pool["seats"]:
        for k in range(int(s["weight"])):
            fid = f"{s['seat']}#{k}"
            h = _sha1(fid)
            out.append((h, {"fid": fid, "seat": s["seat"], "seed": int(h[:8], 16)}))
    out.sort(key=lambda x: (x[0], x[1]["fid"]))
    return [f for _h, f in out]


def fixture(pool: dict, fid: str) -> dict:
    """The fixture ``fid`` with its seat row (``{fid, seat, seed, seat_row}``); KeyError when not in the pool."""
    seat, _, k = str(fid).rpartition("#")
    by_seat = {s["seat"]: s for s in pool["seats"]}
    if seat not in by_seat or not k.isdigit() or int(k) >= int(by_seat[seat]["weight"]):
        raise KeyError(f"fixture {fid!r} is not in the pool")
    h = _sha1(fid)
    return {"fid": fid, "seat": seat, "seed": int(h[:8], 16), "seat_row": by_seat[seat]}


# ------------------------------------------------------------------------------------------------------------------
def _table(title: str, seats: Sequence[dict[str, Any]], key: str) -> list[str]:
    recs: dict[str, set[str]] = {}
    n_seats: Counter = Counter()
    n_fix: Counter = Counter()
    for s in seats:
        k = str(s[key])
        recs.setdefault(k, set()).add(s["match_id"])
        n_seats[k] += 1
        n_fix[k] += int(s["weight"])
    lines = [f"{title}: {len(n_seats)}", f"  {'':28s} {'records':>7s} {'seats':>6s} {'fixtures':>8s}"]
    for k in sorted(n_seats, key=lambda k: (-n_fix[k], k)):
        lines.append(f"  {k:28s} {len(recs[k]):7d} {n_seats[k]:6d} {n_fix[k]:8d}")
    return lines


def summary(pool: dict) -> str:
    seats = pool["seats"]
    fx = schedule(pool)
    ds = pool["dataset"]
    lines = [f"dataset {ds['path']}: {ds['records']} records, {ds['pro_records']} pro",
             f"pool (fidelity >= {pool['min_seat_fidelity']:g}): {len(pool['records'])} records, {len(seats)} seats "
             f"({sum(1 for s in seats if s['won'])} winners, {sum(1 for s in seats if s['won'] is False)} losers, "
             f"{sum(1 for s in seats if s['won'] is None)} no result), {len(fx)} fixtures; "
             f"{pool['seats_dropped_non_native']} slots dropped for a non-native tower",
             "records skipped:"]
    lines += [f"  {k}: {v}" for k, v in pool["skipped"].items()]
    lines.append("pool size by fidelity threshold:")
    for thr, pr in pool["fidelity_probes"].items():
        lines.append(f"  >= {thr}: {pr['records']} records, {pr['seats']} seats, {pr['fixtures']} fixtures")
    lines += _table("maps", seats, "map")
    lines += _table("rooms", seats, "room")
    lines += _table("rulesets", seats, "ruleset")
    lines.append("first fixtures: " + ", ".join(f["fid"] for f in fx[:8]))
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="tools/league.py pool", description="Build the league's pool of pro seats.")
    ap.add_argument("--dataset", default=None, help="real-match dataset (default: the main checkout's)")
    a = ap.parse_args(list(argv) if argv is not None else None)
    pool = build_pool(Path(a.dataset) if a.dataset else None)
    print(f"wrote {paths.path(paths.POOL, POOL_FILE)}")
    print(summary(pool))
    return 0
