"""The reference: the pro winners' per-round ranges the scorecard compares the bot with (``docs/league/DESIGN.md`` §7,
left column "reference from").

    python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/league.py reference [--dataset DIR]

**Source.** The winner seats (``result.winner == slot``) of the pool's records. State lines come from the seat's
per-decision rows in ``positions_v6/<match>.jsonl`` with ``fidelity.ok``; a round's value is the seat's last such row
of that round. Event lines and scalars come from the v6 records (``trace.positions.load_records``: ``actions``,
``sends``, ``lives``, ``rounds``, ``bananas``), which need no fidelity.

**Lines** (per round; :data:`LINES`):

* state at the round's last ok row: ``income`` (``income.me``), ``cash_unspent`` (``cash.me``), ``cash_earned``
  (``cash.me`` + priced spend - sell proceeds before the row, ``replay.record.cash_model`` deltas; null after an
  unpriced purchase; a bank withdrawal adds nothing), ``farms`` / ``farm_tiers`` (BananaFarm count and tier sum of
  ``boards.me``), ``banks`` (bank ledgers in ``bank.me``), ``def_value`` (:func:`board_value` of ``boards.me``),
  ``towers``, ``upgrades_per_tower`` (tier sum / towers);
* events of the round from the record: ``eco_spend`` / ``income_bought`` (``cost`` / ``eco`` of the seat's sends
  passing ``dataset_tables._is_eco_send``), ``withdrawals`` (``WithdrawBank`` actions), ``farm_sales`` (a
  ``SellTower`` of a farm), ``farm_rebuys`` (a farm ``PlaceTower`` within :data:`REBUY_PX` px of a farm sold
  earlier), ``bananas_share`` (the record's ``bananas`` table), ``lives_lost`` (record ``lives`` from the round's
  start to the next);
* per event, at the event's round: ``payback`` (the price of the farm purchases at one tick / the rise of
  ``farm_rate.me`` from the row at that tick to the seat's next row, both ok), ``rush_spend_before`` /
  ``rush_spend_after`` (the defender's priced placements and upgrades in the :data:`RUSH_BEFORE_TICKS` before a rush's
  first send / from it to the rush window's end, ``dataset_tables.rush_events``), ``rushes`` (rushes sent in the
  round, every round of the seat), ``rush_size_income`` (a sent rush's ``cost / income_before``).

**Scalars** (per seat): ``first_farm_tick`` (first farm ``PlaceTower``, engine ticks), ``eco_stop_round`` (last round
with an eco send), ``lives_per_dollar`` (lives taken / cost over the seat's rushes), ``kill_share`` (share of its
rushes that killed), ``boost_share`` (share of its rushes with a ``BloonPower_`` activated from the first send to the
window's end).

**Modes** (categorical, not quantiles): ``main_tower`` per round = the most common (type, path tiers) of the seat's
most invested non-eco tower at the round's last ok row.

**Splits**: ``all``, ``map:<name>`` (at :data:`MIN_MAP_SEATS` winner seats or more), ``family:farm`` /
``family:nofarm`` (a BananaFarm in the loadout or not). A round cell (and a scalar) is written at :data:`MIN_CELL`
values or more. Quantiles: ``stats.quantiles`` (nearest rank).

Not computable from the dataset (design §7): the delay to collect a banana; recorded board spend (defence value is the
rebuilt board at game-data prices); exact cash earned (bananas between samples); the ``play`` line (§8, M1).
"""

from __future__ import annotations

import argparse
import bisect
import json
import math
import os
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable, Sequence

from bloonsim.league import paths
from bloonsim.league.stats import quantiles

VERSION = 1
SCHEMA = "league-reference/1"
QS = (0.25, 0.5, 0.75)
MIN_MAP_SEATS = 10
MIN_CELL = 8
ECO_TOWERS = ("BananaFarm", "MonkeyBank")
FARM = "BananaFarm"
REBUY_PX = 30.0
RUSH_BEFORE_TICKS = 600
#: which side of a range is better for the scorecard ("none": neither)
BETTER = {
    "income": "high", "cash_earned": "high", "cash_unspent": "low", "farms": "none", "farm_tiers": "none",
    "banks": "none", "def_value": "none", "towers": "none", "upgrades_per_tower": "none",
    "eco_spend": "none", "income_bought": "none", "withdrawals": "none", "farm_sales": "none", "farm_rebuys": "low",
    "bananas_share": "high", "lives_lost": "low", "payback": "low", "rush_spend_before": "none",
    "rush_spend_after": "none", "rushes": "none", "rush_size_income": "none",
    "first_farm_tick": "none", "eco_stop_round": "none", "lives_per_dollar": "high", "kill_share": "high",
    "boost_share": "none",
}
LINES = ("income", "cash_earned", "cash_unspent", "farms", "farm_tiers", "banks", "def_value", "towers",
         "upgrades_per_tower", "eco_spend", "income_bought", "withdrawals", "farm_sales", "farm_rebuys",
         "bananas_share", "lives_lost", "payback", "rush_spend_before", "rush_spend_after", "rushes",
         "rush_size_income")
SCALARS = ("first_farm_tick", "eco_stop_round", "lives_per_dollar", "kill_share", "boost_share")
PRINT_LINES = ("income", "farms", "farm_tiers", "def_value")
PRINT_ROUNDS = (5, 10, 15, 20)


# ------------------------------------------------------------------------------------------------------------------
def tower_value(gd: Any, typ: str, p1: int, p2: int) -> float:
    """Base cost + the bought tiers at game-data prices (``tools/build_defence_curve.py``'s measure)."""
    td = gd.towers.get(typ)
    if td is None:
        return 0.0
    v = float(td.base_cost)
    for path, n in ((0, p1), (1, p2)):
        prices = td.upgrade_prices[path] if path < len(td.upgrade_prices) else ()
        v += sum(float(x) for x in prices[: int(n)])
    return v


def _tiers(t: Sequence[Any]) -> tuple[int, int]:
    """(path 1, path 2) tiers of a tower row: ``[type, p1, p2, ...]`` or ``[type, (p1, p2), ...]``."""
    if len(t) > 1 and isinstance(t[1], (list, tuple)):
        seq = list(t[1]) + [0, 0]
        return int(seq[0]), int(seq[1])
    return int(t[1]) if len(t) > 1 else 0, int(t[2]) if len(t) > 2 else 0


def board_value(gd: Any, towers: Iterable[Sequence[Any]]) -> float:
    """Defence value of a board: :func:`tower_value` summed over its non-eco towers (BananaFarm and MonkeyBank left
    out). ``towers``: rows ``[type, p1, p2, ...]`` (a ``positions_v6`` board) or ``[type, (p1, p2), ...]``."""
    total = 0.0
    for t in towers:
        typ = str(t[0])
        if typ in ECO_TOWERS:
            continue
        p1, p2 = _tiers(t)
        total += tower_value(gd, typ, p1, p2)
    return total


# ------------------------------------------------------------------------------------------------------------------
def _off(rec: dict[str, Any]) -> int:
    return int(rec.get("tick_offset") or 0)


def _seat_rows(path: Path, slot: int) -> list[dict[str, Any]]:
    """The seat's position rows (every fidelity), in tick order."""
    from bloonsim.trace.positions import iter_rows

    if not path.is_file():
        return []
    rows = [r for r in iter_rows(path) if int(r.get("player", -1)) == slot]
    rows.sort(key=lambda r: int(r["tick"]))
    return rows


def _ok(r: dict[str, Any]) -> bool:
    return bool((r.get("fidelity") or {}).get("ok"))


def _deltas(rec: dict[str, Any], rgd: Any) -> list[tuple[float | None, float]]:
    from bloonsim.replay.record import cash_model

    return cash_model(rec.get("actions") or [], rec.get("series") or {}, rgd)["deltas"]


class _Spend:
    """Per player the running sum of the cash-earned correction (spend - sell proceeds) by engine tick."""

    def __init__(self, rec: dict[str, Any], deltas: Sequence[tuple[float | None, float]], slot: int) -> None:
        off = _off(rec)
        pts: list[tuple[int, float | None]] = []
        for a, (dc, _di) in zip(rec.get("actions") or [], deltas):
            if int(a["p"]) != slot:
                continue
            if a["type"] == "WithdrawBank":
                dc = 0.0
            pts.append((int(a["tick"]) - off, dc))
        pts.sort(key=lambda x: x[0])
        self.ticks = [t for t, _ in pts]
        self.cum: list[float | None] = []
        acc: float | None = 0.0
        for _t, dc in pts:
            acc = None if (acc is None or dc is None) else acc - float(dc)
            self.cum.append(acc)

    def before(self, tick: int) -> float | None:
        i = bisect.bisect_left(self.ticks, int(tick)) - 1
        return 0.0 if i < 0 else self.cum[i]


def _lives_at(lives: Sequence[Sequence[int]], tick: int) -> int | None:
    v = None
    for t, n in lives:
        if int(t) <= tick:
            v = int(n)
        else:
            break
    return v


def _starts(rec: dict[str, Any], slot: int) -> dict[int, int]:
    out = {}
    for r in rec.get("rounds") or []:
        st = r.get("start") or []
        t = st[slot] if len(st) > slot and st[slot] is not None else (st[0] if st else None)
        if t is not None and int(r["round"]) >= 1:
            out[int(r["round"])] = int(t)
    return out


def _price_of(rec: dict[str, Any], deltas: Sequence[tuple[float | None, float]]) -> dict[int, float | None]:
    """index of a record action -> its price (minus its cash change: placements and upgrades)."""
    out = {}
    for i, (a, (dc, _di)) in enumerate(zip(rec.get("actions") or [], deltas)):
        if a["type"] in ("PlaceTower", "UpgradeTower"):
            out[i] = None if dc is None else -float(dc)
    return out


def seat_values(rec: dict[str, Any], slot: int, rows: Sequence[dict[str, Any]], gd: Any, rgd: Any
                ) -> tuple[dict[str, dict[int, list[float]]], dict[str, float], dict[int, tuple]]:
    """(lines {line: {round: [values]}}, scalars {name: value}, main tower {round: (type, p1, p2)}) of one seat."""
    from bloonsim.trace import dataset_tables as DT

    off = _off(rec)
    acts = rec.get("actions") or []
    deltas = _deltas(rec, rgd)
    prices = _price_of(rec, deltas)
    spend = _Spend(rec, deltas, slot)
    lines: dict[str, dict[int, list[float]]] = defaultdict(lambda: defaultdict(list))
    scalars: dict[str, float] = {}
    mains: dict[int, tuple] = {}

    # state lines: the round's last ok row
    last: dict[int, dict[str, Any]] = {}
    for r in rows:
        if _ok(r):
            last[int(r.get("round") or 0)] = r
    for rnd, r in sorted(last.items()):
        if rnd < 1:
            continue
        board = (r.get("boards") or {}).get("me") or []
        cash = (r.get("cash") or {}).get("me")
        inc = (r.get("income") or {}).get("me")
        if inc is not None:
            lines["income"][rnd].append(float(inc))
        if cash is not None:
            lines["cash_unspent"][rnd].append(float(cash))
            sp = spend.before(int(r["tick"]))
            if sp is not None:
                lines["cash_earned"][rnd].append(float(cash) + sp)
        farms = [t for t in board if str(t[0]) == FARM]
        lines["farms"][rnd].append(float(len(farms)))
        lines["farm_tiers"][rnd].append(float(sum(int(t[1]) + int(t[2]) for t in farms)))
        lines["banks"][rnd].append(float(len((r.get("bank") or {}).get("me") or [])))
        lines["def_value"][rnd].append(board_value(gd, board))
        lines["towers"][rnd].append(float(len(board)))
        if board:
            lines["upgrades_per_tower"][rnd].append(sum(int(t[1]) + int(t[2]) for t in board) / len(board))
        vals = [(tower_value(gd, str(t[0]), int(t[1]), int(t[2])), str(t[0]), int(t[1]), int(t[2]))
                for t in board if str(t[0]) not in ECO_TOWERS]
        if vals:
            best = max(vals, key=lambda x: (x[0], x[1], x[2], x[3]))
            mains[rnd] = best[1:]

    # event lines: every round the seat played
    starts = _starts(rec, slot)
    rounds = sorted(starts)
    mine = [a for a in acts if int(a["p"]) == slot]
    eco = [s for s in rec.get("sends") or [] if int(s["p"]) == slot and DT._is_eco_send(s)]
    sold_at: list[tuple[int, float, float]] = []  # (tick, x, y) of the seat's sold farms
    placed_xy: dict[int, tuple[float, float]] = {}
    ev: dict[str, Counter] = {k: Counter() for k in ("eco_spend", "income_bought", "withdrawals", "farm_sales",
                                                     "farm_rebuys")}
    for a in sorted(mine, key=lambda a: int(a["tick"])):
        typ, rnd = a["type"], int(a.get("r") or 0)
        if typ == "PlaceTower" and a.get("tower") is not None and a.get("x") is not None:
            placed_xy[int(a["tower"])] = (float(a["x"]), float(a["y"]))
        if typ == "WithdrawBank":
            ev["withdrawals"][rnd] += 1
        elif typ == "SellTower" and a.get("tower_type") == FARM:
            ev["farm_sales"][rnd] += 1
            xy = placed_xy.get(int(a["tower"])) if a.get("tower") is not None else None
            if xy is not None:
                sold_at.append((int(a["tick"]), xy[0], xy[1]))
        elif typ == "PlaceTower" and a.get("tower_type") == FARM and a.get("x") is not None:
            x, y = float(a["x"]), float(a["y"])
            if any(t < int(a["tick"]) and math.hypot(x - sx, y - sy) <= REBUY_PX for t, sx, sy in sold_at):
                ev["farm_rebuys"][rnd] += 1
    for s in eco:
        ev["eco_spend"][int(s["r"])] += float(s["cost"])
        ev["income_bought"][int(s["r"])] += float(s["eco"])
    bananas = rec.get("bananas")
    if bananas is None:
        from bloonsim.replay.record import banana_table

        bananas = banana_table(rec, rgd)
    lives = (rec.get("lives") or {}).get(str(slot)) or []
    end_tick = int((rec.get("ticks") or [0, 0])[1])
    for i, rnd in enumerate(rounds):
        for k, c in ev.items():
            lines[k][rnd].append(float(c.get(rnd, 0)))
        row = ((bananas or {}).get(str(slot)) or {}).get(str(rnd))
        if row and row[2] is not None:
            lines["bananas_share"][rnd].append(float(row[2]))
        t0 = starts[rnd]
        t1 = (starts[rounds[i + 1]] - 1) if i + 1 < len(rounds) else end_tick
        a0, a1 = _lives_at(lives, t0), _lives_at(lives, t1)
        if a0 is not None and a1 is not None:
            lines["lives_lost"][rnd].append(float(max(0, a0 - a1)))

    # payback of farm purchases: price / rise of farm_rate.me over the purchase
    by_tick = {int(r["tick"]): r for r in rows}
    ticks = [int(r["tick"]) for r in rows]
    groups: dict[int, list[int]] = defaultdict(list)
    for i, a in enumerate(acts):
        if int(a["p"]) == slot and a["type"] in ("PlaceTower", "UpgradeTower") and a.get("tower_type") == FARM:
            groups[int(a["tick"]) - off].append(i)
    for t, idx in sorted(groups.items()):
        ps = [prices.get(i) for i in idx]
        if any(p is None for p in ps):
            continue
        before = by_tick.get(t)
        j = bisect.bisect_right(ticks, t)
        after = rows[j] if j < len(rows) else None
        if before is None or after is None or not (_ok(before) and _ok(after)):
            continue
        rise = float((after.get("farm_rate") or {}).get("me") or 0.0) - float(
            (before.get("farm_rate") or {}).get("me") or 0.0)
        if rise > 0:
            lines["payback"][int(acts[idx[0]].get("r") or 0)].append(sum(ps) / rise)

    # rushes
    rushes = DT.rush_events(rec)
    sent = [e for e in rushes if int(e["sender"]) == slot]
    taken = [e for e in rushes if int(e["defender"]) == slot]
    n_sent: Counter = Counter(int(e["round"]) for e in sent)
    for rnd in rounds:
        lines["rushes"][rnd].append(float(n_sent.get(rnd, 0)))
    for e in sent:
        if e.get("income_before"):
            lines["rush_size_income"][int(e["round"])].append(float(e["cost"]) / float(e["income_before"]))
    priced = [(int(a["tick"]), prices.get(i)) for i, a in enumerate(acts)
              if int(a["p"]) == slot and a["type"] in ("PlaceTower", "UpgradeTower")]
    for e in taken:
        t0, w1 = int(e["tick"]), int(e["window_end"])
        pb = [p for t, p in priced if t0 - RUSH_BEFORE_TICKS <= t < t0]
        pa = [p for t, p in priced if t0 <= t <= w1]
        if all(p is not None for p in pb):
            lines["rush_spend_before"][int(e["round"])].append(float(sum(pb)))
        if all(p is not None for p in pa):
            lines["rush_spend_after"][int(e["round"])].append(float(sum(pa)))

    # scalars
    farms_placed = [int(a["tick"]) - off for a in mine if a["type"] == "PlaceTower" and a.get("tower_type") == FARM]
    if farms_placed:
        scalars["first_farm_tick"] = float(min(farms_placed))
    if eco:
        scalars["eco_stop_round"] = float(max(int(s["r"]) for s in eco))
    if sent:
        cost = sum(float(e["cost"]) for e in sent)
        lost = [e["lives_lost"] for e in sent if e.get("lives_lost") is not None]
        if cost > 0 and lost:
            scalars["lives_per_dollar"] = float(sum(lost)) / cost
        scalars["kill_share"] = sum(1 for e in sent if e.get("died")) / len(sent)
        boosts = [int(a["tick"]) for a in mine
                  if a["type"] == "ActivatePower" and str(a.get("power") or "").startswith("BloonPower_")]
        scalars["boost_share"] = sum(1 for e in sent if any(int(e["tick"]) <= b <= int(e["window_end"])
                                                            for b in boosts)) / len(sent)
    return ({k: {r: list(v) for r, v in by.items()} for k, by in lines.items()}, scalars, mains)


# ------------------------------------------------------------------------------------------------------------------
def _cell(xs: Sequence[float]) -> dict[str, Any]:
    q = quantiles(list(xs), QS) or [None, None, None]
    return {"n": len(xs), "p25": _r(q[0]), "p50": _r(q[1]), "p75": _r(q[2])}


def _r(x: float | None) -> float | None:
    return None if x is None else round(float(x), 4)


def _split(seats: Sequence[dict[str, Any]]) -> dict[str, Any]:
    lines: dict[str, dict[int, list[float]]] = defaultdict(lambda: defaultdict(list))
    scal: dict[str, list[float]] = defaultdict(list)
    mains: dict[int, Counter] = defaultdict(Counter)
    for s in seats:
        for k, by in s["lines"].items():
            for rnd, vs in by.items():
                lines[k][rnd] += vs
        for k, v in s["scalars"].items():
            scal[k].append(v)
        for rnd, m in s["mains"].items():
            mains[rnd][m] += 1
    out_lines = {}
    for k in LINES:
        cells = {str(r): _cell(vs) for r, vs in sorted(lines.get(k, {}).items()) if len(vs) >= MIN_CELL}
        if cells:
            out_lines[k] = cells
    out_scal = {k: _cell(scal[k]) for k in SCALARS if len(scal.get(k, [])) >= MIN_CELL}
    out_modes = {}
    for rnd, c in sorted(mains.items()):
        n = sum(c.values())
        if n >= MIN_CELL:
            (typ, p1, p2), cnt = sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))[0]
            out_modes[str(rnd)] = {"n": n, "type": typ, "tiers": [p1, p2], "count": cnt}
    return {"n": len(seats), "lines": out_lines, "scalars": out_scal, "modes": {"main_tower": out_modes}}


def build_reference(dataset: Path | None = None, *, write: bool = True, log: Any = None) -> dict:
    """Read the winner seats of the pool's records and write ``reference.json`` (``write``). Returns it."""
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.league import pool as P
    from bloonsim.players.pro import record_slot
    from bloonsim.trace import positions as PS
    from bloonsim.trace import propos as PP

    ds = P._dataset(dataset)
    try:
        pool = P.load_pool() if dataset is None else P.build_pool(ds, write=False)
    except FileNotFoundError:
        pool = P.build_pool(ds)
    recs, _where = PS.load_records(ds)
    by_id = {r["match_id"]: r for r in recs}
    gd = load_game_data()
    root = ds / PS.POSITIONS_V6
    seats: list[dict[str, Any]] = []
    missing: Counter = Counter()
    for mid in sorted(pool["records"]):
        rec = by_id.get(mid)
        if rec is None:
            missing["record not found"] += 1
            continue
        w = (rec.get("result") or {}).get("winner")
        if w is None:
            missing["no winner"] += 1
            continue
        slot = int(w)
        rows = _seat_rows(root / f"{mid}.jsonl", slot)
        if not rows:
            missing["no positions rows"] += 1
        lines, scalars, mains = seat_values(rec, slot, rows, gd, PP.game_data(rec))
        towers = list(record_slot(rec, slot)["towers"])
        seats.append({"match_id": mid, "slot": slot, "map": str(rec.get("map")), "farm": FARM in towers,
                      "lines": lines, "scalars": scalars, "mains": mains})
        if log is not None:
            log(f"  {mid}/{slot} {rec.get('map')}: {len(rows)} rows")
    splits: dict[str, Any] = {"all": _split(seats)}
    for fam, want in (("farm", True), ("nofarm", False)):
        splits[f"family:{fam}"] = _split([s for s in seats if s["farm"] is want])
    by_map: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for s in seats:
        by_map[s["map"]].append(s)
    for m in sorted(by_map):
        if len(by_map[m]) >= MIN_MAP_SEATS:
            splits[f"map:{m}"] = _split(by_map[m])
    ref = {"version": VERSION, "schema": SCHEMA,
           "dataset": {"manifest_sha256": pool["dataset"].get("manifest_sha256"), "records": len(pool["records"]),
                       "winner_seats": len(seats), "skipped": dict(sorted(missing.items()))},
           "better": {k: BETTER[k] for k in LINES + SCALARS},
           "splits": {k: splits[k] for k in sorted(splits)}}
    if write:
        out = paths.path(paths.REFERENCE)
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_name(out.name + ".tmp")
        tmp.write_text(json.dumps(ref, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(tmp, out)
    return ref


def load_reference() -> dict:
    """``reference.json`` (``tools/league.py reference`` builds it)."""
    f = paths.path(paths.REFERENCE)
    if not f.is_file():
        raise FileNotFoundError(f"{f}: no reference yet (run tools/league.py reference)")
    return json.loads(f.read_text(encoding="utf-8"))


def summary(ref: dict, split: str = "all") -> str:
    sp = ref["splits"][split]
    ds = ref["dataset"]
    out = [f"reference: {ds['records']} records, {ds['winner_seats']} winner seats; splits: "
           + ", ".join(ref["splits"]), f"split {split!r} (n {sp['n']}): p25 / p50 / p75"]

    def fmt(c: dict | None) -> str:
        if not c:
            return f"{'-':>22s}"
        return f"{c['p25']:7.0f}/{c['p50']:6.0f}/{c['p75']:7.0f}" if max(abs(c["p75"]), 1) >= 100 else \
            f"{c['p25']:7.2f}/{c['p50']:6.2f}/{c['p75']:7.2f}"

    out.append(f"  {'line':12s}" + "".join(f"  {'round ' + str(r):>22s}" for r in PRINT_ROUNDS))
    for k in PRINT_LINES:
        cells = sp["lines"].get(k, {})
        out.append(f"  {k:12s}" + "".join(f"  {fmt(cells.get(str(r))):>22s}" for r in PRINT_ROUNDS))
    out.append("  n per round (income): " + ", ".join(
        f"r{r} {sp['lines'].get('income', {}).get(str(r), {}).get('n', 0)}" for r in PRINT_ROUNDS))
    for k in ("first_farm_tick", "eco_stop_round"):
        c = sp["scalars"].get(k)
        out.append(f"  {k:16s} " + (f"n {c['n']}: {c['p25']:g} / {c['p50']:g} / {c['p75']:g}" if c else "-"))
    return "\n".join(out)


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="tools/league.py reference",
                                 description="Build the winners' per-round reference ranges.")
    ap.add_argument("--dataset", default=None, help="real-match dataset (default: the main checkout's)")
    ap.add_argument("--split", default="all", help="split to print (default all)")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args(list(argv) if argv is not None else None)
    t0 = time.perf_counter()
    ref = build_reference(Path(a.dataset) if a.dataset else None, log=print if a.verbose else None)
    print(f"wrote {paths.path(paths.REFERENCE)} in {time.perf_counter() - t0:.0f} s")
    print(summary(ref, a.split if a.split in ref["splits"] else "all"))
    return 0
