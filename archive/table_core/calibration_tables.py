"""The labs' own calibration tables (T8, ``archive/docs/PLAN_2026-11-07_PRUNE_AND_TABLES.md`` §2.7.2; schema
``lab_calibration/1``, ``bloonsim/lab/calibration_tables.json``), fitted by ``tools/proof.py tables-calibration --fit``
on the labs' own branch set over recorded rushes, and :class:`LabCalibration`, the adapter the labs read through their
existing ``calibration=`` parameter. The live search's table (``search/calibration.json``) is not touched: this is a
separate file and a separate class.

**Kill side** (the OffenceLab's forks on the defender's field: belief support types x latency q0.1 / 0.5 / 0.9 plus
the instant responder, ``lab.offence``):

* ``kill.excess``: P(real kill | the branch fork's excess bin (``search.calibration.EXCESS_EDGES``), round band,
  family), one sample per weighted branch with the branch's normalised weight (each rush weighs 1 in all), so the
  lab's per-branch ``p_kill`` and its weighted mean read it unchanged (:meth:`LabCalibration.p_kill`);
* ``kill.death_frac``: the rush-level P(real kill | the raw branch death fraction (weighted share of branches with
  excess >= 0) in 10 bins, round band, family) (:meth:`LabCalibration.p_kill_rush`; reported, the lab does not call it);
* ``kill.kill_all``: P(real kill | every weighted branch kills, their smallest excess bin
  (``search.calibration.ALL_EDGES``), round band), the lab's rush-level override (:meth:`LabCalibration.p_kill_all`;
  the lab passes no rush family to it, so it is keyed by band only).

**Survive side** (the DefenceLab's hold fork: the recorded rush on the defender's field answered by our self policy):
``survive`` cells in ``search.calibration``'s ``calibration/1`` cell format (``p_ge`` / ``q10`` / ``q50`` / ``q90`` per
fork-leak bin) keyed by the REAL family (RBG / YP / BWZ / Lead / Rainbow / Ceramic / Blimp). A ``RushPlan.family``
tuple (variant keys, shares, spacing, boost) is mapped to its dominant variant's family (:func:`real_family`), which
fixes in this table only the defect that ``search.evaluate`` passes the tuple and so always reads the pooled row. The
natural-round cells (``survive|<band>|natural``) are copied from the packaged table (the DefenceLab's natural forks run
no rush; they are not refit here).

**Fallback** (every table): a band | family cell with fewer than :data:`MIN_CELL` rushes reads the band's pooled cell,
a band with fewer reads the side's pooled cell; each cell records ``fallback`` ("band" / "pooled" / None) and the
document's ``fallbacks`` lists them. Inside a cell a bin with fewer than :data:`MIN_BIN` (weighted) samples reads its
parent's bin (an empty pooled bin: the identity); every row is made monotone non-decreasing (PAVA).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from bloonsim.search import calibration as CAL
from bloonsim.search.calibration import Calibration, all_bin, band_of, excess_bin

SCHEMA = "lab_calibration/1"
TABLE_PATH = Path(__file__).with_name("calibration_tables.json")
#: a band | family cell (or a band) below this many rushes reads its parent
MIN_CELL = 20
#: a bin below this many (weighted) samples reads its parent's bin
MIN_BIN = 5
#: the rush-level death-fraction bins: [0, 0.1), [0.1, 0.2) ... [0.9, 1.0]
FRAC_EDGES = (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9)
FRAC_LABELS = ("0..0.1", "0.1..0.2", "0.2..0.3", "0.3..0.4", "0.4..0.5", "0.5..0.6", "0.6..0.7", "0.7..0.8",
               "0.8..0.9", "0.9..1")
FAMILIES = ("RBG", "YP", "BWZ", "Lead", "Rainbow", "Ceramic", "Blimp")
#: the bloon names a variant key is parsed for, most specific first (``SpacedYellow`` -> Yellow -> YP)
_BLOONS = (("ZOMG", "Blimp"), ("BFB", "Blimp"), ("MOAB", "Blimp"), ("DDT", "Blimp"), ("BAD", "Blimp"),
           ("Rainbow", "Rainbow"), ("Ceramic", "Ceramic"), ("Yellow", "YP"), ("Pink", "YP"), ("Black", "BWZ"),
           ("White", "BWZ"), ("Zebra", "BWZ"), ("Lead", "Lead"), ("Green", "RBG"), ("Blue", "RBG"), ("Red", "RBG"))
_ALIASES = {"MOAB": "Blimp", "BFB": "Blimp", "ZOMG": "Blimp", "DDT": "Blimp", "BAD": "Blimp", "Blimp": "Blimp"}


# ------------------------------------------------------------------------------------------------------------------
# keys
# ------------------------------------------------------------------------------------------------------------------

def family_of_key(key: str) -> str | None:
    """The real family of a send variant key (``<bloonset>[+c][+r]``), parsed for the bloon name; None: unknown."""
    s = str(key).split("+", 1)[0]
    for name, fam in _BLOONS:
        if name in s:
            return fam
    return None


def real_family(family: Any) -> str | None:
    """The real family a lookup is keyed by: a family name as is (the rush enumeration's MOAB / BFB / ZOMG -> Blimp);
    a ``RushPlan.family`` tuple ((variant keys), (shares), spacing, boost) -> the family of its dominant variant (the
    largest share when the shares cover every key; one share = the first key's share of a pair; else the first key);
    None / empty -> None (the natural cell)."""
    if family is None:
        return None
    if isinstance(family, str):
        return _ALIASES.get(family, family) if family else None
    try:
        keys = tuple(family[0]) if len(family) else ()
        shares = tuple(float(x) for x in family[1]) if len(family) > 1 else ()
    except (TypeError, ValueError, IndexError):
        return None
    if not keys or isinstance(family[0], str):
        return None
    if len(shares) == len(keys) and shares:
        k = keys[max(range(len(keys)), key=lambda i: (shares[i], -i))]
    elif len(shares) == 1 and len(keys) == 2:
        k = keys[0] if shares[0] >= 0.5 else keys[1]
    else:
        k = keys[0]
    return family_of_key(str(k))


def frac_bin(frac: float) -> int:
    return sum(1 for e in FRAC_EDGES if float(frac) >= e - 1e-12)


def _frac_default(i: int) -> float:
    return (i + 0.5) / (len(FRAC_EDGES) + 1)


def _excess_default(i: int) -> float:
    return CAL._identity_kill(i)


# ------------------------------------------------------------------------------------------------------------------
# fitting
# ------------------------------------------------------------------------------------------------------------------

def _rate_row(n: Sequence[float], k: Sequence[float], parent: Sequence[float] | None, default: Any,
              rushes: int, fallback: str | None = None) -> dict[str, Any]:
    p = []
    for i in range(len(n)):
        if n[i] >= MIN_BIN - 1e-9:
            p.append(k[i] / n[i])
        elif parent is not None:
            p.append(float(parent[i]))
        elif n[i] > 0:
            p.append(k[i] / n[i])
        else:
            p.append(float(default(i)))
    p = CAL._pava([min(1.0, max(0.0, x)) for x in p], [max(1e-6, float(x)) for x in n])
    return {"n": int(rushes), "n_bin": [round(float(x), 4) for x in n], "k_bin": [round(float(x), 4) for x in k],
            "p": [round(min(1.0, max(0.0, x)), 4) for x in p], "fallback": fallback}


def fit_rate_table(samples: Iterable[tuple[str, str | None, int, float, bool, str]], n_bins: int, default: Any,
                   *, labels: Sequence[str], edges: Sequence[float], by_family: bool = True,
                   min_cell: int = MIN_CELL) -> dict[str, Any]:
    """A P(real kill | bin) table from (band, family, bin, weight, died, rush id) samples: ``pooled``, ``bands``
    (``"<lo>-<hi>"``) and, with ``by_family``, ``cells`` (``"<band>|<family>"``); ``n`` = the rushes behind a row; a
    cell under ``min_cell`` rushes is kept with ``fallback`` "band" (or "pooled" when its band is under it too) and
    reads its parent; ``fallbacks`` lists them."""
    acc: dict[str, tuple[list[float], list[float], set]] = {}

    def add(key: str, i: int, w: float, d: bool, rid: str) -> None:
        n, k, ids = acc.setdefault(key, ([0.0] * n_bins, [0.0] * n_bins, set()))
        n[i] += w
        k[i] += w * float(bool(d))
        ids.add(rid)

    for band, fam, i, w, died, rid in samples:
        i = max(0, min(n_bins - 1, int(i)))
        add("*", i, float(w), died, rid)
        add(str(band), i, float(w), died, rid)
        if by_family and fam:
            add(f"{band}|{fam}", i, float(w), died, rid)
    n0, k0, ids0 = acc.get("*", ([0.0] * n_bins, [0.0] * n_bins, set()))
    pooled = _rate_row(n0, k0, None, default, len(ids0))
    bands: dict[str, Any] = {}
    cells: dict[str, Any] = {}
    fallbacks: dict[str, str] = {}
    for key, (n, k, ids) in sorted(acc.items()):
        if key == "*" or "|" in key:
            continue
        fb = None if len(ids) >= min_cell else "pooled"
        bands[key] = _rate_row(n, k, pooled["p"], default, len(ids), fb)
        if fb:
            fallbacks[key] = fb
    for key, (n, k, ids) in sorted(acc.items()):
        if "|" not in key:
            continue
        b = key.split("|", 1)[0]
        brow = bands.get(b)
        parent = brow["p"] if brow is not None and brow["fallback"] is None else pooled["p"]
        fb = None if len(ids) >= min_cell else ("band" if brow is not None and brow["fallback"] is None else "pooled")
        cells[key] = _rate_row(n, k, parent, default, len(ids), fb)
        if fb:
            fallbacks[key] = fb
    return {"labels": list(labels), "edges": list(edges), "min_cell": int(min_cell), "min_bin": MIN_BIN,
            "pooled": pooled, "bands": bands, "cells": cells, "fallbacks": fallbacks}


def fit_survive(samples: Sequence[Mapping[str, Any]], packaged: Calibration | None = None,
                min_cell: int = MIN_CELL) -> dict[str, Any]:
    """The survive cells (``calibration/1`` cell format, ``search.calibration._cell``) from {band, family, fork, real,
    match_id} samples (fork = the DefenceLab hold fork's lives lost, real = the recorded lives lost): per band |
    family (bins under ``MIN_BIN`` read the band's), per band (bins read the pooled), pooled; the fallback rule of the
    module docstring; the natural cells copied from ``packaged``."""
    ss = [dict(s, kind="rush") for s in samples]
    pooled = CAL._cell(ss, None)
    bands: dict[str, Any] = {}
    cells: dict[str, Any] = {}
    fallbacks: dict[str, str] = {}
    for b in sorted({s["band"] for s in ss}):
        bs = [s for s in ss if s["band"] == b]
        c = CAL._cell(bs, ss)
        c["fallback"] = None if len(bs) >= min_cell else "pooled"
        bands[f"survive|{b}"] = c
        if c["fallback"]:
            fallbacks[f"survive|{b}"] = c["fallback"]
    for b, fam in sorted({(s["band"], s["family"]) for s in ss}):
        cs = [s for s in ss if s["band"] == b and s["family"] == fam]
        bok = bands[f"survive|{b}"]["fallback"] is None
        c = CAL._cell(cs, [s for s in ss if s["band"] == b] if bok else ss)
        c["fallback"] = None if len(cs) >= min_cell else ("band" if bok else "pooled")
        cells[f"survive|{b}|{fam}"] = c
        if c["fallback"]:
            fallbacks[f"survive|{b}|{fam}"] = c["fallback"]
    nat_cells: dict[str, Any] = {}
    nat_pooled = None
    if packaged is not None and not packaged.identity:
        nat_cells = {k: v for k, v in packaged.cells.items() if k.startswith("survive|") and k.endswith("|natural")}
        nat_pooled = packaged.pooled.get("survive|natural")
    out_pooled = {"survive": pooled}
    if nat_pooled is not None:
        out_pooled["survive|natural"] = nat_pooled
    return {"cells": cells, "bands": bands, "pooled": out_pooled, "natural_cells": nat_cells,
            "fallbacks": fallbacks, "min_cell": int(min_cell), "fork_bins": list(CAL.FORK_BINS),
            "l_grid": list(CAL.L_GRID), "n": len(ss)}


def death_fraction(branches: Sequence[Mapping[str, Any]]) -> float | None:
    """The raw branch death fraction of a rush: the normalised weight of its branches whose fork kills (excess >= 0);
    None without a weighted branch."""
    live = [b for b in branches if float(b.get("weight_norm") or 0.0) > 0 and b.get("excess") is not None]
    if not live:
        return None
    tot = sum(float(b["weight_norm"]) for b in live)
    return sum(float(b["weight_norm"]) for b in live if int(b["excess"]) >= 0) / (tot or 1.0)


def fit_tables(kill_rows: Sequence[Mapping[str, Any]], survive_rows: Sequence[Mapping[str, Any]], *,
               packaged: Calibration | None = None, meta: Mapping[str, Any] | None = None,
               min_cell: int = MIN_CELL) -> dict[str, Any]:
    """The ``lab_calibration/1`` document. ``kill_rows``: {match_id, id, round, family, died, branches: [{weight,
    weight_norm, excess, error}]}; ``survive_rows``: {match_id, id, round, family, fork, real}."""
    ex_s, fr_s, all_s = [], [], []
    for r in kill_rows:
        rid = f"{r['match_id']}:{r['id']}"
        band, fam, died = band_of(int(r["round"])), real_family(r.get("family")), bool(r["died"])
        brs = [b for b in r.get("branches") or () if not b.get("error") and b.get("excess") is not None]
        for b in brs:
            w = float(b.get("weight_norm") or 0.0)
            if w > 0:
                ex_s.append((band, fam, excess_bin(float(b["excess"])), w, died, rid))
        f = death_fraction(brs)
        if f is not None:
            fr_s.append((band, fam, frac_bin(f), 1.0, died, rid))
        live = [b for b in brs if float(b.get("weight_norm") or 0.0) > 0]
        weighted_ok = all(not b.get("error") for b in r.get("branches") or () if float(b.get("weight") or 0) > 0)
        if live and weighted_ok:
            mins = min(int(b["excess"]) for b in live)
            if mins >= 0:
                all_s.append((band, None, all_bin(mins), 1.0, died, rid))
    kill = {"excess": fit_rate_table(ex_s, len(CAL.EXCESS_LABELS), _excess_default, labels=CAL.EXCESS_LABELS,
                                     edges=CAL.EXCESS_EDGES, min_cell=min_cell),
            "death_frac": fit_rate_table(fr_s, len(FRAC_LABELS), _frac_default, labels=FRAC_LABELS,
                                         edges=FRAC_EDGES, min_cell=min_cell),
            "kill_all": fit_rate_table(all_s, len(CAL.ALL_LABELS), lambda i: 1.0, labels=CAL.ALL_LABELS,
                                       edges=CAL.ALL_EDGES, by_family=False, min_cell=min_cell)}
    sv = fit_survive([{"band": band_of(int(r["round"])), "family": real_family(r.get("family")) or "natural",
                       "fork": int(r["fork"]), "real": int(r["real"]), "match_id": r["match_id"]}
                      for r in survive_rows if r.get("fork") is not None and r.get("real") is not None],
                     packaged, min_cell)
    fallbacks = {f"kill.{t}|{k}": v for t, tab in kill.items() for k, v in tab["fallbacks"].items()}
    fallbacks.update({k: v for k, v in sv["fallbacks"].items()})
    return {"schema": SCHEMA, "min_cell": int(min_cell), "min_bin": MIN_BIN,
            "n_kill_rushes": len({f"{r['match_id']}:{r['id']}" for r in kill_rows}),
            "n_kill_kills": sum(1 for r in kill_rows if r.get("died")),
            "n_survive_rushes": int(sv["n"]),
            "matches": sorted({str(r["match_id"]) for r in list(kill_rows) + list(survive_rows)}),
            "kill": kill, "survive": sv, "fallbacks": fallbacks, "meta": dict(meta or {})}


# ------------------------------------------------------------------------------------------------------------------
# the adapter
# ------------------------------------------------------------------------------------------------------------------

def _lookup(tab: Mapping[str, Any] | None, rnd: int, family: Any) -> tuple[dict[str, Any] | None, str]:
    """The row a (round, family) lookup reads (band | family cell, else its band, else pooled) and its name."""
    if not tab:
        return None, ""
    b = band_of(int(rnd))
    fam = real_family(family)
    mc = int(tab.get("min_cell", MIN_CELL))
    if fam:
        c = (tab.get("cells") or {}).get(f"{b}|{fam}")
        if c is not None and c.get("fallback") is None and int(c.get("n", 0)) >= mc:
            return c, f"{b}|{fam}"
    c = (tab.get("bands") or {}).get(b)
    if c is not None and c.get("fallback") is None and int(c.get("n", 0)) >= mc:
        return c, b
    return tab.get("pooled"), "pooled"


class LabCalibration(Calibration):
    """The ``lab_calibration/1`` tables behind ``search.calibration.Calibration``'s interface (module docstring), for
    the labs' ``calibration=`` parameter: ``p_kill`` / ``p_kill_all`` / ``p_real_ge`` / ``p50`` / ``interval`` /
    ``cell`` as the labs call them. ``p_kill`` reads ``kill.excess`` at (band, real family) and ignores ``his_lives``
    and ``defender_family`` (the shipped table's family discount is not refit); ``p_kill_rush`` reads the rush-level
    death-fraction table. Without a document: the identity, as ``Calibration(None)``."""

    def __init__(self, doc: Mapping[str, Any] | None = None, *, path: Path | None = None) -> None:
        doc = dict(doc or {})
        if doc and doc.get("schema") != SCHEMA:
            raise ValueError(f"not a {SCHEMA} document")
        sv = doc.get("survive") or {}
        cells = {**(sv.get("cells") or {}), **(sv.get("natural_cells") or {})}
        base = {"schema": CAL.SCHEMA, "cells": cells, "pooled": dict(sv.get("pooled") or {}),
                "l_grid": sv.get("l_grid") or list(CAL.L_GRID), "min_cell": int(sv.get("min_cell", MIN_CELL))}
        super().__init__(base if (cells or base["pooled"]) else None, path=path)
        self.lab_doc = doc
        self.survive_bands: dict[str, Any] = dict(sv.get("bands") or {})
        k = doc.get("kill") or {}
        self.excess_table = k.get("excess") or None
        self.frac_table = k.get("death_frac") or None
        self.all_table = k.get("kill_all") or None
        ex = self.excess_table
        #: ``lab.common.calibrated_kill`` reads the band rows' ``n_bin`` here for its confidence count
        self.kill_excess = None if not ex else {"bands": ex.get("bands") or {}, "pooled": ex.get("pooled"),
                                                "min_cell": int(ex.get("min_cell", MIN_CELL))}
        self.kill_all = self.all_table
        self.identity = not (self.cells or self.pooled or ex)

    @classmethod
    def load(cls, path: Path | None = None) -> "LabCalibration":
        """The table at ``path`` (default :data:`TABLE_PATH`); the identity when the file is absent or unreadable."""
        p = Path(path) if path is not None else TABLE_PATH
        try:
            return cls(json.loads(p.read_text(encoding="utf-8")), path=p)
        except (OSError, ValueError):
            return cls(None, path=p)

    # ---- survive ----
    def cell(self, side: str, round: int, family: Any) -> dict[str, Any]:  # noqa: A002
        if side != "survive":
            return super().cell(side, round, family)
        b = band_of(int(round))
        fam = real_family(family)
        mc = self.min_cell
        if fam is None or fam == "natural":
            c = self.cells.get(f"survive|{b}|natural")
            if c is not None and int(c.get("n", 0)) >= mc:
                return c
            return self.pooled.get("survive|natural") or self.pooled["survive"]
        c = self.cells.get(f"survive|{b}|{fam}")
        if c is not None and c.get("fallback") is None and int(c.get("n", 0)) >= mc:
            return c
        c = self.survive_bands.get(f"survive|{b}")
        if c is not None and c.get("fallback") is None and int(c.get("n", 0)) >= mc:
            return c
        return self.pooled["survive"]

    def survive_cell_name(self, round: int, family: Any) -> str:  # noqa: A002
        """The name of the survive cell a lookup reads (diagnostics)."""
        c = self.cell("survive", round, family)
        for name, tab in (("cell", self.cells), ("band", self.survive_bands), ("pooled", self.pooled)):
            for k, v in tab.items():
                if v is c:
                    return k
        return "?"

    # ---- kill ----
    def p_kill(self, round: int, excess: float, *, his_lives: int | None = None,  # noqa: A002
               family: Any = None, defender_family: str | None = None) -> float:
        if self.excess_table is None:
            return 1.0 if float(excess) >= 0 else 0.0
        row, _name = _lookup(self.excess_table, int(round), family)
        return float(row["p"][excess_bin(float(excess))])

    def p_kill_all(self, round: int, min_excess: float, defender_family: str | None = None) -> float | None:  # noqa: A002
        if self.all_table is None:
            return None
        row, _name = _lookup(self.all_table, int(round), None)
        return None if row is None else float(row["p"][all_bin(float(min_excess))])

    def p_kill_rush(self, round: int, death_frac: float, family: Any = None) -> float | None:  # noqa: A002
        """P(real kill | the rush's raw branch death fraction) (``kill.death_frac``); None without the table."""
        if self.frac_table is None:
            return None
        row, _name = _lookup(self.frac_table, int(round), family)
        return None if row is None else float(row["p"][frac_bin(float(death_frac))])

    def kill_row_name(self, table: str, round: int, family: Any = None) -> str:  # noqa: A002
        """The row a kill lookup reads: ``"<band>|<family>"``, ``"<band>"`` or ``"pooled"``."""
        tab = {"excess": self.excess_table, "death_frac": self.frac_table, "kill_all": self.all_table}[table]
        return _lookup(tab, int(round), family if table != "kill_all" else None)[1]


__all__ = ["FAMILIES", "FRAC_EDGES", "FRAC_LABELS", "LabCalibration", "MIN_BIN", "MIN_CELL", "SCHEMA", "TABLE_PATH",
           "death_fraction", "family_of_key", "fit_rate_table", "fit_survive", "fit_tables", "frac_bin",
           "real_family"]
