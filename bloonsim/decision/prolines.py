"""Pro opening lines from recorded top-100 players' purchase sequences (branch ``pro-lines``, brief B3 of
``docs/strategy/PRO_DATA_TO_DEFAULTS_2026-10-25.md`` section 3).

Input: the ``sequences`` table of ``trace.dataset_tables`` (one row per player; columns
``dataset_tables.SEQUENCE_COLUMNS`` / ``STEP_COLUMNS`` / ``ECO_SEND_COLUMNS``), read only through :func:`seq_row`
so a column rename lands in one place. Output: one :class:`~bloonsim.decision.lines.Line` per ``(map, loadout)``
cluster, written to ``decision/plans/pro/<map>/<loadout key>.json`` (the pooled fallback per loadout to
``plans/pro/_pool/<key>.json``), the layout ``planner.Planner.line_for(map, towers)`` resolves (branch
``pro-loadout``). Lines carry ``meta.pro`` provenance and **no** ``meta.eval``: the slow ``evaluate_lines`` gate is the
planner owner's step (section 3.4).

Section 3.2, as implemented:

* key per player: the loadout key (sorted towers joined by ``+``, lottery tower excluded by the table) and the
  purchase key = the first :data:`K` = 12 place / upgrade keys (``T:<tower>`` / ``U:<ordinal>.<path>``);
* clustering per ``(map, loadout)`` (and per loadout over all maps, the pool): rows in weight order (then match id,
  slot); a row joins the first cluster whose seed (its first row) agrees on the first :data:`K0` = 6 keys and is
  within edit distance :data:`MAX_EDIT` = 2 over the first ``K``; else it starts a cluster. Cluster weight = the sum
  of its rows' result weights. The heaviest cluster (ties: more members, then the earliest seed) gives the line;
  ``--report`` lists every cluster;
* the **medoid** (smallest summed edit distance over the full purchase keys; ties: heavier, then match id / slot) is
  the build order. Its place / upgrade / sell / target steps become ``LineStep``s; a place of a tower outside the
  loadout (``MonkeyFarmer``, a lottery tower) is dropped with every later step on its ordinal;
* gates per medoid step from the members' aligned steps (the ``o``-th occurrence of the same step key in each
  member): ``min_round`` = floor of the linear p25 of ``r``, ``by_round`` = ceil of the linear p75; ``min_cash`` =
  p50 of ``cash_before`` minus the step's price when positive, only when ``by_round > min_round`` (else 0);
  ``book_slot`` = the step's ordinal among the line's place steps of its type; ``target`` steps take the members'
  majority mode (ties: the medoid's);
* eco windows from the members' sends: per round the eco-send rate (eco sends per member still playing that round)
  and the median kept-back cash (``cash_before - cost`` of the eco sends); a new window starts where the rate turns
  on / off or changes by more than a factor :data:`RATE_FACTOR` = 2, or where the kept-back cash moves by more than
  one payout (median ``income_before`` of that round's eco sends). ``reserve`` = the window's kept-back median
  (>= 0), ``enabled`` = rate > 0, ``start_round`` = the first round with an eco send (all windows);
* ``base`` = the ``meta`` line's base (reactions, boosts, no scheduled rushes) with ``towers`` = the loadout key's
  towers, validated through ``line_from_dict`` -> ``to_config``.

Builder: ``python -m bloonsim.decision.prolines build [--dataset DIR | --table FILE] [--group G] [--out DIR]
[--maps ...] [--report]``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

from bloonsim.decision.lines import PLANS_DIR, EcoWindow, Line, LineStep, line_from_dict, line_to_dict, save_line, \
    strategy_line

#: purchases in the purchase key, the prefix that must agree, the edit distance allowed inside a cluster
K = 12
K0 = 6
MAX_EDIT = 2
#: eco-rate change that opens a new eco window
RATE_FACTOR = 2.0
#: the plans directory of the pro lines and the pooled sub-directory
PRO_DIR = PLANS_DIR / "pro"
POOL = "_pool"
GROUP = "Arena/Default"
STEP_KINDS = ("place", "upgrade", "sell", "target")

#: ``price(kind, tower_type, path, tier) -> dollars | None`` (``tier`` = the tier bought, 1-based)
PriceFn = Callable[[str, str, int, int], "float | None"]


def loadout_key(towers: Iterable[str]) -> str:
    """The sorted tower names joined by ``+`` (``decision.loadouts.loadout_key``)."""
    return "+".join(sorted(towers))


# =====================================================================================================
# the input adapter: the one place that names the sequences table's columns
# =====================================================================================================

@dataclass(frozen=True, slots=True)
class Step:
    kind: str
    key: str
    r: int
    cash_before: float | None
    tower: int | None
    tower_type: str | None
    path: int | None
    tier: int | None
    mode: str | None


@dataclass(frozen=True, slots=True)
class EcoSend:
    r: int
    cost: float
    cash_before: float | None
    income_before: float | None


@dataclass(frozen=True, slots=True)
class Seq:
    match_id: str
    map: str
    side: str
    slot: int
    name: str | None
    rank: int | None
    loadout: tuple[str, ...]
    key: str
    weight: float
    result: str | None
    last_round: int
    purchase_key: tuple[str, ...]
    steps: tuple[Step, ...]
    eco_sends: tuple[EcoSend, ...]
    eco_by_round: Mapping[int, int] = field(default_factory=dict)


def _f(v: Any) -> float | None:
    return None if v is None else float(v)


def _i(v: Any) -> int | None:
    return None if v is None else int(v)


def seq_row(row: Mapping[str, Any]) -> Seq:
    """One ``dataset_tables.sequences`` row (``SEQUENCE_COLUMNS``) as a :class:`Seq`."""
    steps = tuple(Step(kind=str(s["kind"]), key=str(s["key"]), r=int(s["r"]), cash_before=_f(s.get("cash_before")),
                       tower=_i(s.get("tower")), tower_type=s.get("tower_type"), path=_i(s.get("path")),
                       tier=_i(s.get("tier")), mode=s.get("mode"))
                  for s in row["steps"] if s["kind"] in STEP_KINDS)
    eco = tuple(EcoSend(r=int(s["r"]), cost=float(s.get("cost") or 0.0), cash_before=_f(s.get("cash_before")),
                        income_before=_f(s.get("income_before"))) for s in row.get("eco_sends") or ())
    by_round = {int(r): int(c.get("eco_sends", 0)) for r, c in (row.get("sends_by_round") or {}).items()}
    loadout = tuple(row["loadout"])
    return Seq(match_id=str(row["match_id"]), map=str(row["map"]), side=str(row.get("side") or ""),
               slot=int(row["slot"]), name=row.get("name"), rank=_i(row.get("rank")), loadout=loadout,
               key=str(row.get("loadout_key") or loadout_key(loadout)), weight=float(row["weight"]),
               result=row.get("result"), last_round=int(row.get("last_round") or 0),
               purchase_key=tuple(row["purchase_key"]), steps=steps, eco_sends=eco, eco_by_round=by_round)


# =====================================================================================================
# clustering
# =====================================================================================================

def edit_distance(a: Sequence[str], b: Sequence[str]) -> int:
    """Levenshtein distance over step keys."""
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


def set_cluster_params(*, k: int | None = None, k0: int | None = None, max_edit: int | None = None) -> None:
    """Set the module's clustering window (``build --k/--k0/--max-edit``); None keeps a value. ``k0 <= k``,
    ``max_edit >= 0``. The values are recorded in every line's ``meta.pro.params``."""
    global K, K0, MAX_EDIT
    nk = K if k is None else max(1, int(k))
    nk0 = K0 if k0 is None else max(0, int(k0))
    ne = MAX_EDIT if max_edit is None else max(0, int(max_edit))
    if nk0 > nk:
        raise ValueError(f"k0 ({nk0}) must not exceed k ({nk})")
    K, K0, MAX_EDIT = nk, nk0, ne


def same_cluster(a: Seq, b: Seq) -> bool:
    ka, kb = a.purchase_key[:K], b.purchase_key[:K]
    return ka[:K0] == kb[:K0] and edit_distance(ka, kb) <= MAX_EDIT


@dataclass(frozen=True, slots=True)
class Cluster:
    id: str
    map: str  # "" for the pooled cluster
    key: str
    members: tuple[Seq, ...]

    @property
    def weight(self) -> float:
        return sum(m.weight for m in self.members)

    @property
    def towers(self) -> tuple[str, ...]:
        return tuple(self.key.split("+"))


def _order(s: Seq) -> tuple:
    return (-s.weight, s.match_id, s.slot)


def cluster(rows: Sequence[Seq], *, map_name: str, key: str) -> list[Cluster]:
    """The clusters of one ``(map, loadout)`` (``map_name`` "" = pooled), heaviest first."""
    groups: list[list[Seq]] = []
    for s in sorted(rows, key=_order):
        for g in groups:
            if same_cluster(g[0], s):
                g.append(s)
                break
        else:
            groups.append([s])
    groups.sort(key=lambda g: (-sum(m.weight for m in g), -len(g), _order(g[0])))
    where = map_name or POOL
    return [Cluster(f"{where}/{key}/c{i}", map_name, key, tuple(g)) for i, g in enumerate(groups)]


def clusters_by_loadout(rows: Iterable[Seq], *, maps: Sequence[str] | None = None,
                        pool: bool = True) -> list[Cluster]:
    """Every cluster per ``(map, loadout)``, then (``pool``) per loadout over all maps."""
    rows = list(rows)
    by: dict[tuple[str, str], list[Seq]] = {}
    for s in rows:
        if maps is None or s.map in maps:
            by.setdefault((s.map, s.key), []).append(s)
    out: list[Cluster] = []
    for (m, k), rs in sorted(by.items()):
        out += cluster(rs, map_name=m, key=k)
    if pool:
        pooled: dict[str, list[Seq]] = {}
        for s in rows:
            pooled.setdefault(s.key, []).append(s)
        for k, rs in sorted(pooled.items()):
            out += cluster(rs, map_name="", key=k)
    return out


def medoid(c: Cluster) -> Seq:
    """The member with the smallest summed edit distance over the purchase keys (ties: heavier, then id / slot)."""
    def cost(s: Seq) -> tuple:
        return (sum(edit_distance(s.purchase_key, o.purchase_key) for o in c.members), *_order(s))
    return min(c.members, key=cost)


# =====================================================================================================
# gates and eco windows
# =====================================================================================================

def quantile(xs: Sequence[float], q: float) -> float:
    """Linear interpolation between order statistics (numpy's default)."""
    v = sorted(xs)
    if not v:
        raise ValueError("quantile of nothing")
    pos = (len(v) - 1) * q
    lo = math.floor(pos)
    hi = min(lo + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (pos - lo)


def _align_key(s: Step) -> str:
    """The step key members are aligned on: a ``target`` step by its tower ordinal only (the mode is voted)."""
    return f"M:{s.tower}" if s.kind == "target" else s.key


def _occurrences(steps: Sequence[Step]) -> dict[tuple[str, int], Step]:
    seen: Counter = Counter()
    out: dict[tuple[str, int], Step] = {}
    for s in steps:
        k = _align_key(s)
        out[(k, seen[k])] = s
        seen[k] += 1
    return out


def price_from_gd(gd: Any) -> PriceFn:
    """Prices from the game data (``GameKnowledge``'s formula: base cost / upgrade price x the rules' modifier)."""
    mod = float(gd.rules.price_modifier)

    def price(kind: str, tower: str, path: int, tier: int) -> float | None:
        td = gd.towers.get(tower)
        if td is None:
            return None
        if kind == "place":
            return float(td.base_cost) * mod
        if kind == "upgrade":
            prices = td.upgrade_prices
            if 0 <= path < len(prices) and 1 <= tier <= len(prices[path]):
                return float(prices[path][tier - 1]) * mod
        return None
    return price


def _ref(ordinal: int) -> str:
    return f"t{ordinal}"


def build_steps(med: Seq, members: Sequence[Seq], towers: Sequence[str],
                price: PriceFn | None = None) -> tuple[LineStep, ...]:
    """The medoid's steps with the members' gates (module docstring)."""
    keep = set(towers)
    member_occ = [_occurrences(m.steps) for m in members]
    placed: set[int] = set()
    dropped: set[int] = set()
    tiers: dict[int, list[int]] = {}
    slots: Counter = Counter()
    types: dict[int, str] = {}
    seen: Counter = Counter()
    out: list[LineStep] = []
    for s in med.steps:
        k = _align_key(s)
        occ = (k, seen[k])
        seen[k] += 1
        if s.tower is None or s.tower in dropped:
            continue
        if s.kind == "place":
            if s.tower_type not in keep or s.tower in placed:
                dropped.add(s.tower)
                continue
            placed.add(s.tower)
            types[s.tower] = str(s.tower_type)
            tiers[s.tower] = [0, 0]
        elif s.tower not in placed:
            continue
        aligned = [o[occ] for o in member_occ if occ in o]
        rs = [float(a.r) for a in aligned] or [float(s.r)]
        lo, hi = math.floor(quantile(rs, 0.25)), math.ceil(quantile(rs, 0.75))
        min_cash = 0.0
        if hi > lo:
            cash = [a.cash_before for a in aligned if a.cash_before is not None]
            tt = types[s.tower]
            if s.kind == "place":
                p = price("place", tt, 0, 0) if price else None
            elif s.kind == "upgrade" and s.path in (0, 1):
                p = price("upgrade", tt, int(s.path), tiers[s.tower][int(s.path)] + 1) if price else None
            else:
                p = None
            if cash and p is not None:
                min_cash = max(0.0, round(quantile(cash, 0.5) - p, 2))
        ref = _ref(s.tower)
        if s.kind == "place":
            out.append(LineStep(kind="place", tower=types[s.tower], ref=ref, min_round=lo, by_round=hi,
                                min_cash=min_cash, book_slot=slots[types[s.tower]]))
            slots[types[s.tower]] += 1
        elif s.kind == "upgrade":
            if s.path not in (0, 1):
                continue
            tiers[s.tower][int(s.path)] += 1
            out.append(LineStep(kind="upgrade", ref=ref, path=int(s.path), min_round=lo, by_round=hi,
                                min_cash=min_cash))
        elif s.kind == "sell":
            out.append(LineStep(kind="sell", ref=ref, min_round=lo, by_round=hi))
            dropped.add(s.tower)
        else:  # target
            modes = Counter(a.mode for a in aligned if a.mode)
            best = max(modes.values()) if modes else 0
            mode = s.mode if s.mode and modes.get(s.mode) == best else \
                (sorted(m for m, c in modes.items() if c == best)[0] if modes else s.mode)
            if mode:
                out.append(LineStep(kind="target", ref=ref, mode=str(mode), min_round=lo, by_round=hi))
    return tuple(out)


def eco_windows(members: Sequence[Seq], policy: Any) -> tuple[EcoWindow, ...]:
    """The eco windows of the members' sends (module docstring); ``policy`` = the base ``EcoPolicy``."""
    last = max([m.last_round for m in members] + [s.r for m in members for s in m.eco_sends] + [0])
    rate: list[float] = []
    kept: list[float | None] = []
    payout: list[float | None] = []
    for r in range(last + 1):
        alive = [m for m in members if m.last_round >= r] or list(members)
        sends = [s for m in members for s in m.eco_sends if s.r == r]
        rate.append(len(sends) / len(alive))
        kb = [s.cash_before - s.cost for s in sends if s.cash_before is not None]
        kept.append(quantile(kb, 0.5) if kb else None)
        inc = [s.income_before for s in sends if s.income_before is not None]
        payout.append(quantile(inc, 0.5) if inc else None)
    first = next((r for r, x in enumerate(rate) if x > 0), None)
    base = replace(policy, start_round=first if first is not None else 0)
    bounds: list[tuple[int, float, float]] = []  # (from_round, rate, reserve)
    for r in range(last + 1):
        res = max(0.0, kept[r]) if kept[r] is not None else None
        if not bounds:
            bounds.append((0, rate[0], res or 0.0))
            continue
        _, cr, cres = bounds[-1]
        x = rate[r]
        change = (cr > 0) != (x > 0) or (cr > 0 and x > 0 and max(cr, x) / min(cr, x) > RATE_FACTOR)
        change = change or (res is not None and payout[r] is not None and abs(res - cres) > payout[r])
        if change:
            bounds.append((r, x, res if res is not None else (0.0 if x == 0 else cres)))
    return tuple(EcoWindow(fr, replace(base, enabled=x > 0), round(res, 2)) for fr, x, res in bounds)


# =====================================================================================================
# lines
# =====================================================================================================

def build_line(c: Cluster, *, price: PriceFn | None = None, base: Line | None = None,
               dataset: Mapping[str, Any] | None = None, group: str = GROUP) -> Line:
    """The validated line of cluster ``c`` (``meta.pro`` provenance, no ``meta.eval``)."""
    ref = base if base is not None else strategy_line("meta", rushes=False)
    med = medoid(c)
    towers = c.towers
    build = build_steps(med, c.members, towers, price)
    eco = eco_windows(c.members, ref.eco[0].policy)
    meta = {"pro": {"cluster": c.id, "map": c.map or POOL, "loadout_key": c.key, "group": group,
                    "weight": round(c.weight, 4), "gates": "arena",
                    "medoid": {"match_id": med.match_id, "slot": med.slot},
                    "members": [{"match_id": m.match_id, "slot": m.slot, "side": m.side, "name": m.name,
                                 "rank": m.rank, "weight": m.weight, "result": m.result} for m in c.members],
                    "params": {"K": K, "K0": K0, "max_edit": MAX_EDIT, "rate_factor": RATE_FACTOR},
                    "dataset": dict(dataset or {})}}
    name = f"pro_{c.map or POOL}_{c.key}"
    line = Line(name=name, eco=eco, build=build, base=replace(ref.base, towers=towers, name=name),
                map_name=c.map, meta=meta)
    return line_from_dict(json.loads(json.dumps(line_to_dict(line))))  # validated as a stored line is


def line_path(c: Cluster, out_dir: str | Path | None = None) -> Path:
    root = Path(out_dir) if out_dir is not None else PRO_DIR
    return root / (c.map or POOL) / f"{c.key}.json"


def build_all(rows: Iterable[Mapping[str, Any]], *, maps: Sequence[str] | None = None, pool: bool = True,
              price: PriceFn | None = None, dataset: Mapping[str, Any] | None = None,
              group: str = GROUP) -> list[tuple[Cluster, Line, list[Cluster]]]:
    """Per ``(map, loadout)`` (and pooled loadout): ``(top cluster, its line, every cluster of that key)``."""
    seqs = [seq_row(r) for r in rows]
    cs = clusters_by_loadout(seqs, maps=maps, pool=pool)
    by: dict[tuple[str, str], list[Cluster]] = {}
    for c in cs:
        by.setdefault((c.map, c.key), []).append(c)
    return [(v[0], build_line(v[0], price=price, dataset=dataset, group=group), v) for v in by.values()]


def write_lines(built: Sequence[tuple[Cluster, Line, Any]], out_dir: str | Path | None = None) -> list[Path]:
    return [save_line(line, line_path(c, out_dir)) for c, line, _ in built]


def report(built: Sequence[tuple[Cluster, Line, list[Cluster]]]) -> str:
    out = []
    for _, line, cs in built:
        where = cs[0].map or POOL
        out.append(f"{where} {cs[0].key}: {sum(len(c.members) for c in cs)} players, {len(cs)} clusters")
        for c in cs:
            med = medoid(c)
            out.append(f"  {c.id}: weight {c.weight:.2f}, {len(c.members)} members, medoid {med.match_id}/{med.slot}"
                       f" {' '.join(med.purchase_key[:K0])}")
        out.append(f"  line: {line.describe()}")
    return "\n".join(out)


# =====================================================================================================
# CLI
# =====================================================================================================

def _sha256(p: Path) -> str | None:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None


def load_rows(*, dataset: str | Path | None = None, table: str | Path | None = None,
              group: str = GROUP) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The ``sequences`` rows of ``group``: from a JSON table (a list of rows, or a tables file with
    ``groups[group].sequences``), else from ``<dataset>/pro_tables.json``."""
    if table is not None:
        p = Path(table)
        prov: dict[str, Any] = {"table": str(p), "sha256": _sha256(p)}
    else:
        from bloonsim.trace import dataset as DS

        ds = Path(dataset) if dataset is not None else DS.default_dataset_dir()
        p = Path(ds) / "pro_tables.json"
        prov = {"dir": Path(ds).name, "manifest_sha256": _sha256(Path(ds) / "manifest.json")}
    d = json.loads(p.read_text(encoding="utf-8"))
    rows = d if isinstance(d, list) else d.get("groups", {}).get(group, {}).get("sequences", [])
    return list(rows), prov


def _main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m bloonsim.decision.prolines")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="cluster the sequences and write plans/pro/<map>/<key>.json")
    b.add_argument("--dataset", default=None, help="dataset directory (reads pro_tables.json)")
    b.add_argument("--table", default=None, help="a sequences JSON table instead of the dataset")
    b.add_argument("--group", default=GROUP)
    b.add_argument("--out", default=None, help=f"plans directory (default {PRO_DIR})")
    b.add_argument("--maps", nargs="*", default=None)
    b.add_argument("--no-pool", action="store_true")
    b.add_argument("--report", action="store_true", help="print the clusters; write nothing")
    # [pro-openings] 2026-10-31: on the real pro sequences (330 in Arena/Default) the defaults K=12 / K0=6 / E=2 put
    # 621 of 636 clusters at one member (pros agree on the first 4-6 purchases, then diverge); K=6 / K0=3 / E=2 gives
    # clusters of 11 in the pooled loadouts (docs/strategy/PRO_DATA_TO_DEFAULTS_2026-10-25.md section 8)
    b.add_argument("--k", type=int, default=None, help=f"purchases in the purchase key (default {K})")
    b.add_argument("--k0", type=int, default=None, help=f"prefix that must agree (default {K0})")
    b.add_argument("--max-edit", type=int, default=None, help=f"edit distance allowed inside a cluster (default {MAX_EDIT})")
    a = ap.parse_args(argv)
    set_cluster_params(k=a.k, k0=a.k0, max_edit=a.max_edit)
    rows, prov = load_rows(dataset=a.dataset, table=a.table, group=a.group)
    from bloonsim.data.gamedata import load_game_data

    price = price_from_gd(load_game_data())
    built = build_all(rows, maps=a.maps, pool=not a.no_pool, price=price, dataset=prov, group=a.group)
    print(report(built))
    if not a.report:
        for p in write_lines(built, a.out):
            print("saved", p)
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
