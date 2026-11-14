"""The league's opponents: pro seats of the real-match dataset, and the deterministic fixture schedule.

    python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/league.py pool [--dataset DIR]

**Records** (``docs/league/DESIGN.md`` §2). A record enters when all hold:

1. it is a pro record (``trace.propos.select_records(load_matches(ds), "pro")``), its room name is exactly one of
   ``paths.POOL_ROOMS`` when that is not empty (a record without a room name is left out; checked first, so the
   other skip reasons count records of those rooms only), and it is not a later recording of an already recorded
   match (``dataset_tables.duplicates`` over the whole dataset);
2. its sends are attributed (``dataset_tables.sends_attributed``: not Play With Fire), ``mode == "Arena"`` and the
   ruleset is ``Default`` or ``FreePowerups_BoostsOnly``;
3. ``inputs/<id>.json`` loads with placement-ordinal tower refs (``dataset.load_inputs``);
4. it ended by lives, or reached round :data:`MIN_FINAL_ROUND` (an early surrender is not a strong seat);
5. its ``<paths.POOL_POSITIONS>/_index.json`` entry has ``fidelity_ok_rows / max(rows, rows_wanted) >=
   MIN_SEAT_FIDELITY`` (``rows_wanted``: [base-replay] the rows a base replay that ended early did not reach);
6. neither seat's loadout as played (:func:`record_towers`, the lottery tower included) holds a tower of
   ``paths.POOL_EXCLUDE_TOWERS``, and, with ``paths.POOL_EXCLUDE_LOTTERY``, it did not use the lottery slot.

``--dry-run`` builds and prints without writing ``pool.json`` (a running league reads it).

**Seats.** A slot of an entered record is a seat when its loadout as played (:func:`record_towers`: the record's three
towers plus its lottery tower when the record used the lottery slot) is all in ``fast.bridge.native_tower_types()``.
The row keeps ``towers`` (the three, ``players.pro.record_slot``) and ``towers_full`` (as played; the league's games
give the pro seat these, :func:`seat_towers`). Weight 2 for the winner's seat, else 1.

**Schedule** (``docs/league/DESIGN_OPPONENT.md`` §4). A fixture is ``{fid, seat, seed, opp_kind}`` with ``seed =
int(sha1(fid)[:8], 16)``, in two forms: ``"<match_id>/<slot>#<k>"`` for ``k`` in ``0..weight-1`` is ``pro_reacting``
(win / loss); ``"<match_id>/<slot>~s"``, one per seat, is ``pro_recorded`` (survival and economy). The schedule is
every fixture sorted by ``sha1(fid)`` (deterministic, any prefix a spread sample of both kinds, about 60 / 40, new
records never reorder old fixtures).

**Opponent facts.** ``death_round_q``: ``{n, p10, p50}`` (``stats.quantiles``, nearest rank) of ``final_round`` over
the pool's seats that lost by lives (the Kills section's check, §2.5). When ``validity.json`` exists, every seat row
gets ``win_bands`` (the round bands it is trusted in, ``scoring.seat_win_bands``; ``[]`` when the file has no entry for
it); :func:`load_pool` re-applies the current file, so a newer validity run needs no pool rebuild.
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


def room_name(rec: dict[str, Any]) -> str:
    """The record's room name as the data names it (``room.name``), "" when it has none
    (``dataset_tables.room_name``)."""
    from bloonsim.trace.dataset_tables import room_name as _room_name

    return _room_name(rec)


def room_skip(rec: dict[str, Any], rooms: Sequence[str] | None = None) -> str | None:
    """[pool-rooms] None when ``rec`` passes the room filter (``rooms``, default ``paths.POOL_ROOMS``; empty = no
    filter), else the skip reason: the name must equal one of ``rooms`` exactly."""
    rooms = tuple(paths.POOL_ROOMS if rooms is None else rooms)
    if not rooms:
        return None
    name = room_name(rec)
    if not name:
        return "room unknown (paths.POOL_ROOMS on)"
    return None if name in rooms else f"room {name} (not in paths.POOL_ROOMS)"


def room_counts(recs: Sequence[dict[str, Any]]) -> dict[str, int]:
    """``{room name or "(none)": records}`` over ``recs``."""
    return dict(sorted(Counter(room_name(r) or "(none)" for r in recs).items()))


def _fidelity_of(index: dict[str, dict], mid: str) -> float | None:
    e = index.get(mid)
    if not e or not int(e.get("rows") or 0):
        return None
    # [base-replay] the rows a base replay did not reach (it ended before the record) count as not faithful
    n = max(int(e["rows"]), int(e.get("rows_wanted") or 0))
    return round(int(e.get("fidelity_ok_rows") or 0) / n, 4)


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
    index = PS.load_index(ds / paths.POOL_POSITIONS)
    # [modified-client] the records dataset's flag (extractor v12) counts too: the pool's own dataset may be older
    rd = paths.records_dir()
    flagged: set[str] = set()
    if rd is not None and (Path(rd) / DS.MATCHES).is_file():
        flagged = {str(r["match_id"]) for r in DS.load_matches(Path(rd)) if DT.modified_client(r)}
    skipped: Counter = Counter()
    out: list[dict[str, Any]] = []
    for rec in sorted(pro, key=lambda r: r["match_id"]):
        mid = rec["match_id"]
        # [pool-rooms] first, so every later skip reason counts records of the allowed rooms only
        why = room_skip(rec)
        if why is not None:
            skipped[why] += 1
            continue
        if mid in dups:
            skipped["duplicate"] += 1
            continue
        if DT.modified_client(rec) or mid in flagged:
            skipped["modified client (dataset_tables.modified_client)"] += 1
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
            skipped[f"no {paths.POOL_POSITIONS} index entry"] += 1
            continue
        out.append({"rec": rec, "fidelity": fid, "last_ticks": _last_input_ticks(acts),
                    "below": fid < min_fidelity})
    facts = {"path": str(ds), "manifest_sha256": _manifest_sha256(ds), "records": len(allrecs),
             "pro_records": len(pro), "rooms_all": room_counts(allrecs), "rooms_pro": room_counts(pro)}
    return out, skipped, facts


def record_towers(rec: dict[str, Any], slot: int) -> list[str]:
    """Seat ``slot``'s loadout as played: when the record used the lobby's lottery slot (``rec["lottery_tower"]``) the
    record's full tower list (its lottery tower included, record order, duplicates dropped; ``tools/probe_ceiling.py``'s
    and ``trace.propos.record_config``'s), else ``players.pro.record_slot``'s towers (at most 3)."""
    from bloonsim.players.pro import record_slot
    from bloonsim.trace import dataset_tables as DT

    if rec.get("lottery_tower"):
        out: list[str] = []
        for t in DT._player(rec, slot).get("towers") or ():
            if str(t) not in out:
                out.append(str(t))
        if out:
            return out
    return list(record_slot(rec, slot)["towers"])


def lottery_of(rec: dict[str, Any], selectable: int = 3) -> bool:
    """The record used the lottery slot and a seat plays more than ``selectable`` towers (:func:`record_towers`)."""
    return bool(rec.get("lottery_tower")) and any(len(record_towers(rec, s)) > int(selectable) for s in (0, 1))


def excluded_towers(rec: dict[str, Any]) -> list[str]:
    """The towers of ``paths.POOL_EXCLUDE_TOWERS_AS_OPPONENT`` (the simulated uses, [pool-roles]) either seat's loadout
    (:func:`record_towers`) holds: such a record is out of the league seats and of every simulated use."""
    ban = set(paths.POOL_EXCLUDE_TOWERS_AS_OPPONENT)
    return sorted({t for s in (0, 1) for t in record_towers(rec, s) if t in ban})


def seat_excluded(rec: dict[str, Any], slot: int) -> list[str]:
    """[pool-roles] Why the pool seat ``slot`` of ``rec`` is left out. A pool seat is the recorded opponent the bot
    plays (his inputs replayed); the bot sits in the other slot, whose pro is P (``1 - slot``, judged from the
    record). Out when the opponent's loadout (:func:`record_towers`) holds a tower of
    ``paths.POOL_EXCLUDE_TOWERS_AS_OPPONENT`` or P's one of ``paths.POOL_EXCLUDE_TOWERS_AS_P``; [] = kept."""
    as_p, as_opp = set(paths.POOL_EXCLUDE_TOWERS_AS_P), set(paths.POOL_EXCLUDE_TOWERS_AS_OPPONENT)
    out = [f"opponent {t}" for t in record_towers(rec, int(slot)) if t in as_opp]
    out += [f"P {t}" for t in record_towers(rec, 1 - int(slot)) if t in as_p]
    return out


#: towers whose play depends on recorded flight / pointer inputs too; counted by ``tools/league.py pool``, not excluded
REPORTED_TOWERS = ("HeliPilot", "MonkeyAce")


def seat_towers(seat_row: dict[str, Any], dataset: str | Path | None = None) -> list[str]:
    """A pool seat's loadout as played: its ``towers_full`` (pools built since the lottery fix), else
    :func:`record_towers` of its record read from ``paths.records_dataset(dataset, match_id)`` (``dataset`` the pool's,
    default: the default dataset)."""
    if seat_row.get("towers_full"):
        return [str(t) for t in seat_row["towers_full"]]
    from bloonsim.players.pro import load_records

    ds = paths.records_dataset(_dataset(Path(dataset) if dataset else None), str(seat_row["match_id"]))
    rec = load_records(str(ds))[str(seat_row["match_id"])]
    return record_towers(rec, int(seat_row["slot"]))


def seats_of(entry: dict[str, Any], native: frozenset[str] | None) -> tuple[list[dict[str, Any]], int]:
    """(seat rows of one entered record, slots dropped for a non-native tower). ``towers``: the record's three
    (``record_slot``); ``towers_full``: the loadout as played (:func:`record_towers`, the lottery tower included);
    ``lottery``: the record used the lottery slot."""
    from bloonsim.players.pro import record_slot

    rec = entry["rec"]
    res = rec.get("result") or {}
    winner = res.get("winner")
    out, dropped = [], 0
    for slot in (0, 1):
        row = record_slot(rec, slot)
        towers = list(row["towers"])
        full = record_towers(rec, slot)
        if not towers or (native is not None and not all(t in native for t in full)):
            dropped += 1
            continue
        won = None if winner is None else int(winner) == slot
        out.append({
            "seat": f"{rec['match_id']}/{slot}", "match_id": str(rec["match_id"]), "slot": slot,
            "map": row["map"], "side": row["side"], "towers": towers, "towers_full": full,
            "lottery": bool(rec.get("lottery_tower")), "powers": list(row["powers"]),
            "mode": row["mode"], "ruleset": row["ruleset"], "room": _room(rec), "won": won,
            "final_round": int(res.get("final_round") or 0), "ended": res.get("ended"),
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
    # the records each switch leaves out (counted independently: a record can be under both), at min_fidelity
    excluded = {k: {"records": 0, "seats": 0, "fixtures": 0, "on": bool(on)}
                for k, on in (("towers", paths.POOL_EXCLUDE_TOWERS), ("lottery", paths.POOL_EXCLUDE_LOTTERY))}
    excluded["towers"]["list"] = list(paths.POOL_EXCLUDE_TOWERS)
    excluded["both"] = {"records": 0}
    excluded["by_tower"] = {}
    reported: dict[str, int] = {}
    for thr in FIDELITY_PROBES:
        probes[f"{thr:g}"] = {"records": 0, "seats": 0, "fixtures": 0}
    p_seats: list[dict[str, Any]] = []
    p_records: list[str] = []
    for e in entries:
        ss, dropped = seats_of(e, native)
        aimed = excluded_towers(e["rec"])
        ss_all = ss
        if aimed and not e["below"] and not (lottery_of(e["rec"]) and paths.POOL_EXCLUDE_LOTTERY):
            # [pool-roles] out of the league (a simulated seat holds a manual-aim tower); a seat (the recorded
            # opponent) holding none, with P (the other slot) admitted by _AS_P (``seat_excluded``), is a P seat only
            for s in ss:
                if seat_excluded(e["rec"], int(s["slot"])):
                    continue
                q = 1 - int(s["slot"])
                mine = sorted(set(record_towers(e["rec"], q)) & set(paths.POOL_EXCLUDE_TOWERS))
                p_seats.append({**s, "aimed": mine, "p_slot": q, "p_only": (
                    f"P seat only: P (slot {q}) plays {', '.join(mine)} (manual aim): judged from the record, his "
                    f"run P untrusted; not a league seat")})
                if e["rec"]["match_id"] not in p_records:
                    p_records.append(e["rec"]["match_id"])
        lot = lottery_of(e["rec"])
        if not e["below"]:
            nfx = sum(s["weight"] for s in ss_all) + len(ss_all)
            for k, hit in (("towers", bool(aimed)), ("lottery", lot)):
                if hit:
                    excluded[k]["records"] += 1
                    excluded[k]["seats"] += len(ss_all)
                    excluded[k]["fixtures"] += nfx
            if aimed and lot:
                excluded["both"]["records"] += 1
            for t in aimed:
                excluded["by_tower"][t] = excluded["by_tower"].get(t, 0) + 1
        if aimed or (lot and paths.POOL_EXCLUDE_LOTTERY):  # out of the pool and of the fidelity probes
            if e["below"]:
                skipped[f"fidelity below {min_fidelity:g}"] += 1
            elif aimed:
                skipped["aimed tower in a loadout (paths.POOL_EXCLUDE_TOWERS)"] += 1
            else:
                skipped["lottery tower (paths.POOL_EXCLUDE_LOTTERY)"] += 1
            continue
        for thr in FIDELITY_PROBES:
            if e["fidelity"] >= thr:
                pr = probes[f"{thr:g}"]
                pr["records"] += 1
                pr["seats"] += len(ss)
                # reacting fixtures (the weights) and one survival fixture per seat
                pr["fixtures"] += sum(s["weight"] for s in ss) + len(ss)
        if e["below"]:
            skipped[f"fidelity below {min_fidelity:g}"] += 1
            continue
        records.append(e["rec"]["match_id"])
        dropped_native += dropped
        seats += ss
        for t in REPORTED_TOWERS:
            if any(t in record_towers(e["rec"], s) for s in (0, 1)):
                reported[t] = reported.get(t, 0) + 1
        if any(t in record_towers(e["rec"], s) for t in REPORTED_TOWERS for s in (0, 1)):
            reported["any"] = reported.get("any", 0) + 1
        if lot:
            reported["lottery_in_pool"] = reported.get("lottery_in_pool", 0) + 1
    seats.sort(key=lambda s: s["seat"])
    p_seats.sort(key=lambda s: s["seat"])
    pool = {
        # [pool-roles] the ladder's P seats only (``p_only``): not league seats; ``schedule(pool, ladder=True)``
        "p_seats": p_seats, "p_records": sorted(p_records),
        "schema": SCHEMA, "min_seat_fidelity": min_fidelity,
        # [pool-rooms] the room filter the pool was built with ([] = none)
        "pool_rooms": list(paths.POOL_ROOMS),
        "dataset": {**facts, "native_towers": sorted(native) if native is not None else None},
        "records": sorted(records), "skipped": dict(sorted(skipped.items())),
        "seats_dropped_non_native": dropped_native, "fidelity_probes": probes,
        "excluded": excluded, "reported_towers": dict(sorted(reported.items())),
        "seats": seats, "death_round_q": death_round_q(seats),
        # [records-dataset] where the seats' records and inputs are played from, with its manifest hash
        "records_dataset": paths.records_dataset_facts(sorted(records)),
    }
    apply_validity(pool)
    fx = schedule(pool)
    pool["fixtures"] = len(fx)
    pool["fixtures_by_kind"] = dict(sorted(Counter(f["opp_kind"] for f in fx).items()))
    if write:
        out = paths.path(paths.POOL, POOL_FILE)
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_name(out.name + ".tmp")
        tmp.write_text(json.dumps(pool, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(tmp, out)
    return pool


def death_round_q(seats: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """``{n, p10, p50}`` of ``final_round`` over the seats that lost by lives (module docstring)."""
    from bloonsim.league.stats import quantiles

    xs = [int(s["final_round"]) for s in seats if s.get("won") is False and s.get("ended") == "lives"]
    q = quantiles(xs, (0.1, 0.5)) or [None, None]
    return {"n": len(xs), "p10": q[0], "p50": q[1]}


def apply_validity(pool: dict, validity: dict | None = None) -> dict:
    """Set each seat's ``win_bands`` from ``validity.json`` (read when ``validity`` is None); with no file, remove
    them. Returns the pool."""
    from bloonsim.league import scoring as SC

    v = validity if validity is not None else SC.load_validity()
    for s in list(pool.get("seats") or []) + list(pool.get("p_seats") or []):
        if v is None:
            s.pop("win_bands", None)
        else:
            s["win_bands"] = SC.seat_win_bands(v, str(s["seat"])) or []
    pool["validity"] = None if v is None else {"file": str(SC.validity_path()),
                                               "wins_trusted": SC.wins_trusted(v),
                                               "trusted_bands": sorted(SC.trusted_bands(v))}
    return pool


def load_pool() -> dict:
    """``pool/pool.json`` (``tools/league.py pool`` builds it), with the current ``validity.json`` applied."""
    f = paths.path(paths.POOL, POOL_FILE)
    if not f.is_file():
        raise FileNotFoundError(f"{f}: no pool yet (run tools/league.py pool)")
    return apply_validity(json.loads(f.read_text(encoding="utf-8")))


def _fx(fid: str, seat: str, kind: str) -> tuple[str, dict]:
    h = _sha1(fid)
    return h, {"fid": fid, "seat": seat, "seed": int(h[:8], 16), "opp_kind": kind}


def ladder_seats(pool: dict) -> list[dict]:
    """[pool-roles] The ladder's seats: the league seats and the P seats only (``p_seats``, ``p_only``), by seat."""
    return sorted(list(pool.get("seats") or []) + list(pool.get("p_seats") or []), key=lambda s: str(s["seat"]))


def schedule(pool: dict, ladder: bool = False) -> list[dict]:
    """Every fixture ``{fid, seat, seed, opp_kind}`` of the pool, sorted by ``sha1(fid)`` (module docstring): the
    league seats; with ``ladder`` also the P seats only ([pool-roles] :func:`ladder_seats`)."""
    from bloonsim.league.scoring import REACTING, RECORDED, SURVIVAL_SUFFIX

    out = []
    for s in (ladder_seats(pool) if ladder else pool["seats"]):
        for k in range(int(s["weight"])):
            out.append(_fx(f"{s['seat']}#{k}", s["seat"], REACTING))
        out.append(_fx(f"{s['seat']}{SURVIVAL_SUFFIX}", s["seat"], RECORDED))
    out.sort(key=lambda x: (x[0], x[1]["fid"]))
    return [f for _h, f in out]


def fixture(pool: dict, fid: str) -> dict:
    """The fixture ``fid`` with its seat row (``{fid, seat, seed, opp_kind, seat_row}``); KeyError when not in the
    pool."""
    from bloonsim.league.scoring import REACTING, RECORDED, fixture_kind, seat_of

    fid = str(fid)
    kind = fixture_kind(fid)
    seat = seat_of(fid)
    # [pool-roles] a P seat only resolves too (the ladder's fixtures); its row carries ``p_only``, and the league's
    # fixture lists (``schedule`` without ``ladder``) never name it
    by_seat = {s["seat"]: s for s in ladder_seats(pool)}
    if kind is None or seat not in by_seat:
        raise KeyError(f"fixture {fid!r} is not in the pool")
    if kind == REACTING and int(fid.rpartition("#")[2]) >= int(by_seat[seat]["weight"]):
        raise KeyError(f"fixture {fid!r} is not in the pool")
    _h, f = _fx(fid, seat, REACTING if kind == REACTING else RECORDED)
    return {**f, "seat_row": by_seat[seat]}


# ------------------------------------------------------------------------------------------------------------------
def _table(title: str, seats: Sequence[dict[str, Any]], key: str) -> list[str]:
    recs: dict[str, set[str]] = {}
    n_seats: Counter = Counter()
    n_fix: Counter = Counter()
    for s in seats:
        k = str(s[key])
        recs.setdefault(k, set()).add(s["match_id"])
        n_seats[k] += 1
        n_fix[k] += int(s["weight"]) + 1  # reacting fixtures and the seat's survival fixture
    lines = [f"{title}: {len(n_seats)}", f"  {'':28s} {'records':>7s} {'seats':>6s} {'fixtures':>8s}"]
    for k in sorted(n_seats, key=lambda k: (-n_fix[k], k)):
        lines.append(f"  {k:28s} {len(recs[k]):7d} {n_seats[k]:6d} {n_fix[k]:8d}")
    return lines


def records_dataset_line(pool: dict) -> str:
    """One line: the records dataset (``paths.PRO_RECORDS_DATASET``) of the pool file, its manifest hash, how many pool
    records it holds and how many fall back to the pool's dataset (and which, with why)."""
    rd = pool.get("records_dataset")
    if rd is None:
        return "records dataset: not in pool.json (built before [records-dataset]); rebuild with tools/league.py pool"
    if not rd.get("path"):
        return "records dataset: none (paths.PRO_RECORDS_DATASET None): every record from the pool's dataset"
    n = int(rd.get("records") or 0) + int(rd.get("fallback") or 0)
    line = (f"records dataset {rd['name']} ({rd['path']}, manifest sha256 {str(rd.get('manifest_sha256'))[:12]}): "
            f"holds {rd['records']} of {n} pool records, {rd['fallback']} fall back to the pool's dataset")
    if rd.get("fallback_ids"):
        line += ": " + ", ".join(rd["fallback_ids"])
    return line


def summary(pool: dict) -> str:
    from bloonsim.league.scoring import REACTING, RECORDED

    seats = pool["seats"]
    fx = schedule(pool)
    ds = pool["dataset"]
    by_kind = Counter(f["opp_kind"] for f in fx)
    dq = pool.get("death_round_q") or death_round_q(seats)
    va = pool.get("validity")
    if va:
        wb = Counter(b for s in seats for b in (s.get("win_bands") or []))
        vline = (f"validity: {va['file']}: wins trusted {va['wins_trusted']}, trusted bands "
                 f"{', '.join(va['trusted_bands']) or 'none'}; seats with a win band "
                 f"{sum(1 for s in seats if s.get('win_bands'))} of {len(seats)}"
                 + (" (" + ", ".join(f"{b} {n}" for b, n in sorted(wb.items())) + ")" if wb else ""))
    else:
        vline = "validity: no validity.json: no win_bands, wins not trusted (survival games and positions only)"
    pr = pool.get("pool_rooms")
    lines = [f"dataset {ds['path']}: {ds['records']} records, {ds['pro_records']} pro",
             ("pool rooms (paths.POOL_ROOMS): " + (", ".join(pr) if pr else "no filter") if pr is not None
              else "pool rooms: not in pool.json (built before [pool-rooms]): no filter"),
             "  dataset records by room: " + ", ".join(f"{k} {v}" for k, v in (ds.get("rooms_all") or {}).items()),
             "  pro records by room: " + ", ".join(f"{k} {v}" for k, v in (ds.get("rooms_pro") or {}).items()),
             records_dataset_line(pool),
             f"pool (fidelity >= {pool['min_seat_fidelity']:g}): {len(pool['records'])} records, {len(seats)} seats "
             f"({sum(1 for s in seats if s['won'])} winners, {sum(1 for s in seats if s['won'] is False)} losers, "
             f"{sum(1 for s in seats if s['won'] is None)} no result), {len(fx)} fixtures; "
             f"{pool['seats_dropped_non_native']} slots dropped for a non-native tower",
             f"fixtures by opponent kind: {by_kind.get(REACTING, 0)} reacting ({REACTING}, '<seat>#<k>'), "
             f"{by_kind.get(RECORDED, 0)} survival ({RECORDED}, '<seat>~s')",
             f"death_round_q (final round of the seats that lost by lives): n {dq['n']}, p10 {dq['p10']}, "
             f"p50 {dq['p50']}",
             vline,
             "records skipped:"]
    lines += [f"  {k}: {v}" for k, v in pool["skipped"].items()]
    ex = pool.get("excluded")
    if ex:
        for k, name in (("towers", f"paths.POOL_EXCLUDE_TOWERS {tuple(ex['towers'].get('list') or ())}"),
                        ("lottery", "paths.POOL_EXCLUDE_LOTTERY")):
            e = ex[k]
            lines.append(f"{name} {'on: left out' if e['on'] else 'off: would leave out'} {e['records']} records, "
                         f"{e['seats']} seats, {e['fixtures']} fixtures (fidelity >= {pool['min_seat_fidelity']:g})")
        lines.append(f"  records under both switches: {ex['both']['records']}; aimed-tower records by tower: "
                     f"{dict(sorted(ex['by_tower'].items()))}")
    ps = pool.get("p_seats")
    if ps is not None:  # [pool-roles]
        pfx = schedule(pool, ladder=True)
        lines.append(f"P seats only (paths.POOL_EXCLUDE_TOWERS_AS_P {tuple(paths.POOL_EXCLUDE_TOWERS_AS_P)}; the "
                     f"ladder's, not the league's): {len(pool.get('p_records') or [])} records, {len(ps)} seats, "
                     f"{len(pfx) - len(fx)} fixtures ({sum(1 for f in pfx if f['seat'] in {s['seat'] for s in ps} and f['opp_kind'] == RECORDED)} "
                     f"survival); P plays: {dict(sorted(Counter(t for s in ps for t in s.get('aimed') or ()).items()))}; "
                     f"ladder total {len(pool['records']) + len(pool.get('p_records') or [])} records, "
                     f"{len(seats) + len(ps)} seats, {len(pfx)} fixtures")
    rt = pool.get("reported_towers")
    if rt is not None:
        lines.append(f"records in the pool holding {' / '.join(REPORTED_TOWERS)} (reported, not excluded): "
                     + ", ".join(f"{t} {rt.get(t, 0)}" for t in REPORTED_TOWERS) + f", either {rt.get('any', 0)}; "
                     f"lottery records in the pool (pro plays 4 towers): {rt.get('lottery_in_pool', 0)}")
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
    ap.add_argument("--dry-run", action="store_true",
                    help="build and print only: pool.json (read by a running league) is not written")
    a = ap.parse_args(list(argv) if argv is not None else None)
    pool = build_pool(Path(a.dataset) if a.dataset else None, write=not a.dry_run)
    if a.dry_run:
        print(f"dry run: {paths.path(paths.POOL, POOL_FILE)} not written")
        try:
            old = json.loads(paths.path(paths.POOL, POOL_FILE).read_text(encoding="utf-8"))
            print(f"current pool.json: {len(old.get('records') or ())} records, {len(old.get('seats') or ())} seats, "
                  f"{len(schedule(old))} fixtures, rooms {old.get('pool_rooms', '(built before [pool-rooms])')}")
            print("\n".join(_table("current pool.json rooms", old.get("seats") or [], "room")))
        except (OSError, ValueError, KeyError):
            print("current pool.json: none or unreadable")
    else:
        print(f"wrote {paths.path(paths.POOL, POOL_FILE)}")
    print(summary(pool))
    return 0
