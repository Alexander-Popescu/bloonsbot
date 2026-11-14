"""The pro income curve: the eco floor's income target (behaviour key ``eco.target``;
``docs/decision/ECO_INCOME_TARGET_2026-11-01.md`` §2-§4).

Table (``bloonsim/economy/income_curve.json``, written by ``python -m bloonsim.loadout.prolines income_curve``)::

    {"version": 1,
     "meta": {"dataset": {"dir", "manifest_sha256"}, "matches", "slots", "min_slots", "flat_from_round",
              "quantiles": ["p10", ...], "method"},
     "rounds": [{"round": r, "n": .., "p10": .., "p25": .., "p50": .., "p75": .., "p90": ..,
                 "eco_send": "<bloonset>", "eco_send_share": ..}, ...]}           # rounds 1..30

* **Income at the start of round r**: per record and slot, the last ``series[slot]`` row ``[tick, cash, income,
  lives]`` at or before the round's start tick (``rounds[].start[0]``), counted while its lives are > 0 (a record
  without round r counts no slot there). Quantiles by linear interpolation over the sorted values (numpy's default).
* **eco_send**: the most frequent ``bloonset`` of every record's ``sends`` rows with ``r`` = the round (rushes
  included; ties by name), and its share of the round's sends.
* **flat_from_round**: the first round whose ``n`` is below ``min_slots``; :func:`target_income` holds the value of
  the round before it from there on (the late medians come from the players who are already winning).

Loaded once per process (:func:`load_income_curve`, cached per path); the behaviour hash carries only the key's value
(the file is data of record, like ``bounds.json``).
"""

from __future__ import annotations

import json
import math
from collections import Counter
from pathlib import Path
from typing import Any, Iterable, Mapping

INCOME_CURVE_PATH = Path(__file__).with_name("income_curve.json")
VERSION = 1
QUANTILES: dict[str, float] = {"p10": 0.10, "p25": 0.25, "p50": 0.50, "p75": 0.75, "p90": 0.90}
#: the quantiles the behaviour key ``eco.target`` may name
TARGETS: tuple[str, ...] = ("p25", "p50", "p75")
ROUNDS = 30
#: [zomg-only] B8 (2026-11-13): the curve is built on the ZOMG Arena/Default records only (89 records, 177 slots;
#: ``prolines income_curve`` defaults); alive slots per round start: 177 at round 1, 162 r10, 100 r15, 62 r20, 52 r22,
#: 46 r23, 36 r25. 200 (the old all-rooms value, 320 records) is above the ZOMG round-1 count and would flatten the
#: curve from round 1; 50 keeps rounds 1-22 (a p50 from 52+ slots) and holds round 22's value from round 23 on, about
#: where the all-rooms curve went flat (round 22).
MIN_SLOTS = 50

_CACHE: dict[str, dict[str, Any]] = {}


def _quantile(sorted_vals: list[float], q: float) -> float:
    """Linear interpolation between the closest ranks (numpy's default ``method="linear"``)."""
    n = len(sorted_vals)
    h = (n - 1) * q
    lo = math.floor(h)
    hi = min(lo + 1, n - 1)
    return sorted_vals[lo] + (h - lo) * (sorted_vals[hi] - sorted_vals[lo])


def _sample_at(rows: list[list[Any]], tick: int) -> list[Any] | None:
    """The last row with ``row[0] <= tick`` (rows sorted by tick), None when every row is later."""
    best = None
    for row in rows:
        if int(row[0]) <= tick:
            best = row
        else:
            break
    return best


def build_income_curve(records: Iterable[Mapping[str, Any]], *, min_slots: int = MIN_SLOTS, rounds: int = ROUNDS,
                       dataset: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """The curve table (module doc) from match records (``matches.jsonl`` rows)."""
    incomes: dict[int, list[float]] = {r: [] for r in range(1, rounds + 1)}
    sends: dict[int, Counter[str]] = {r: Counter() for r in range(1, rounds + 1)}
    n_matches = 0
    n_slots = 0
    for rec in records:
        n_matches += 1
        series = rec.get("series") or {}
        starts = {int(x["round"]): int(x["start"][0]) for x in rec.get("rounds") or ()
                  if x.get("start") and x["start"][0] is not None}
        for slot, rows in series.items():
            rows = sorted((list(row) for row in rows or ()), key=lambda row: int(row[0]))
            if not rows:
                continue
            n_slots += 1
            for r in range(1, rounds + 1):
                t = starts.get(r)
                if t is None:
                    continue
                row = _sample_at(rows, t)
                if row is None or row[2] is None or row[3] is None or int(row[3]) <= 0:
                    continue
                incomes[r].append(float(row[2]))
        for s in rec.get("sends") or ():
            r = s.get("r")
            name = s.get("bloonset")
            if r is not None and name and 1 <= int(r) <= rounds:
                sends[int(r)][str(name)] += 1
    out_rows = []
    flat = None
    for r in range(1, rounds + 1):
        vals = sorted(incomes[r])
        row: dict[str, Any] = {"round": r, "n": len(vals)}
        for k, q in QUANTILES.items():
            row[k] = round(_quantile(vals, q), 2) if vals else None
        c = sends[r]
        if c:
            name, cnt = sorted(c.items(), key=lambda x: (-x[1], x[0]))[0]
            row["eco_send"] = name
            row["eco_send_share"] = round(cnt / sum(c.values()), 4)
        else:
            row["eco_send"] = None
            row["eco_send_share"] = None
        if flat is None and len(vals) < min_slots:
            flat = r
        out_rows.append(row)
    meta = {"dataset": dict(dataset or {}), "matches": n_matches, "slots": n_slots, "min_slots": int(min_slots),
            "flat_from_round": flat if flat is not None else rounds + 1, "quantiles": list(QUANTILES),
            "method": "income at the round's start tick (series row at or before rounds[].start[0]) over the slots "
                      "with lives > 0; numpy-linear quantiles; eco_send = the modal bloonset of the round's sends"}
    return {"version": VERSION, "meta": meta, "rounds": out_rows}


def write_income_curve(curve: Mapping[str, Any], path: str | Path | None = None) -> Path:
    import os

    p = Path(path) if path is not None else INCOME_CURVE_PATH
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(curve, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, p)
    _CACHE.pop(str(p.resolve()), None)
    return p


def load_income_curve(path: str | Path | None = None) -> dict[str, Any]:
    """The curve file (default the checked-in :data:`INCOME_CURVE_PATH`), read once per path."""
    p = Path(path) if path is not None else INCOME_CURVE_PATH
    key = str(p.resolve())
    hit = _CACHE.get(key)
    if hit is None:
        hit = json.loads(p.read_text(encoding="utf-8"))
        if hit.get("version") != VERSION:
            raise ValueError(f"{p}: income curve version {hit.get('version')!r}, this code reads {VERSION}")
        _CACHE[key] = hit
    return hit


def _row(curve: Mapping[str, Any], r: int) -> Mapping[str, Any] | None:
    rows = curve["rounds"]
    if not rows:
        return None
    r = max(int(rows[0]["round"]), min(int(r), int(rows[-1]["round"])))
    return next((x for x in rows if int(x["round"]) == r), None)


def target_income(curve: Mapping[str, Any], quantile: str, r: int) -> float | None:
    """The curve's ``quantile`` at the start of round ``r``, flat from ``meta.flat_from_round`` on (the value of the
    round before it); rounds before the first row read the first row."""
    if quantile not in QUANTILES:
        raise ValueError(f"eco.target must be one of {TARGETS}, got {quantile!r}")
    flat = int(curve["meta"]["flat_from_round"])
    row = _row(curve, min(int(r), flat - 1))
    v = row.get(quantile) if row is not None else None
    return None if v is None else float(v)


def eco_send(curve: Mapping[str, Any], r: int) -> str | None:
    """The pros' modal send of round ``r`` (the last row's past the table)."""
    row = _row(curve, r)
    v = row.get("eco_send") if row is not None else None
    return None if v is None else str(v)


__all__ = ["INCOME_CURVE_PATH", "MIN_SLOTS", "QUANTILES", "TARGETS", "build_income_curve", "eco_send",
           "load_income_curve", "target_income", "write_income_curve"]
