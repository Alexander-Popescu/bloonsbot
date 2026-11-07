"""Calibration tables of the fork's leak (PLAN §3D "Calibration", §4.1, §5 W4; SPEC §2.4): P(real leak >= L | fork
leak = F) by side x round band x family, fitted on the pro replays' recorded rushes and natural rounds.

    python3 -I tools/venv_run.py . tools/build_positions.py --no-build --fit-calibration

**Samples** (``positions_v6/calib/<match_id>.jsonl``, written by ``trace.positions.build_match``): one per recorded
rush (fork from the state before its first send to its D5 window end) and per natural round (a field with no sends
against it from 30 s before the round start to the next start; family ``natural``), each with the recorded leak
``real`` and two fork readings:

* side ``kill``: the native fork of the recorded sends against the FROZEN defender (``KillFinder.run(plan, ())``):
  what our kill fork predicts when we attack and cannot know his answer;
* side ``survive``: the resync replay's own leak over the same window with the defender's RECORDED inputs: what our
  survival fork predicts when our own answer is in the fork (the engine's fidelity on a known response).

Only samples whose fork tick is high-fidelity (``fidelity_ok``) and whose fork read are fitted.

The packaged ``calibration.json`` is refit by ``tools/proof.py calibration --fit`` on the TYPE-SAMPLED forks
(defender (b): side ``kill`` one sample per type-sampler branch defending his field, side ``survive`` the evaluator's
P1 fork, his recorded rush on our field answered by ``evaluate.self_policy``; natural rounds the W1 rows above); the
frozen-defender tables of this builder are kept as ``calibration_frozen.json`` for reference only.

**Tables** (``calibration.json``, schema ``calibration/1``): per cell ``"<side>|<band lo>-<band hi>|<family>"`` the
fork-leak bins :data:`FORK_BINS` (lower edges), ``p_ge[L][bin]`` for L in :data:`L_GRID` (linear in L between grid
points), ``q10`` / ``q50`` / ``q90`` of the real leak per bin, and the cell's raw-fork ``bias`` (mean fork - real),
``mae`` and the held-out ``cover80`` of the q10..q90 interval (2-fold split by match id), with the calibrated
``bias_cal`` / ``mae_cal`` (held-out q50 - real). A bin with fewer than :data:`MIN_BIN` samples reads the side's
pooled bin (an empty pooled bin: the identity, real = the bin's lower edge); a cell with ``n`` < :data:`MIN_CELL` reads
the pooled row of its side. Every table is made monotone (non-decreasing) in the fork leak by a running max over the
bins, so ``p_real_ge`` falls with L and rises with the fork leak.
"""

from __future__ import annotations

import hashlib
import json
import zlib
from pathlib import Path
from typing import Any, Iterable, Sequence

from bloonsim.trace import dataset_tables as _DT

SCHEMA = "calibration/1"
BANDS = _DT.ROUND_BUCKETS
FAMILIES = _DT.FAMILIES + ("natural",)
SIDES = ("kill", "survive")
FORK_BINS = (0, 1, 3, 6, 11, 21, 41, 81, 151)  # fork leak bins (lower edges)
L_GRID = (1, 2, 3, 5, 8, 11, 16, 21, 31, 41, 61, 81, 101, 126, 150)
MIN_CELL = 20
MIN_BIN = 5
CALIBRATION_PATH = Path(__file__).with_name("calibration.json")
REPORT_MD = "calibration_report.md"
BUILD = "python3 -I tools/venv_run.py . tools/build_positions.py --no-build --fit-calibration"
#: PLAN §4.1 pass: |bias| <= 5 lives, cover80 >= 0.75
PASS_BIAS = 5.0
PASS_COVER = 0.75


# ------------------------------------------------------------------------------------------------------------------
# keys
# ------------------------------------------------------------------------------------------------------------------

def band_key(rnd: int) -> str:
    """The round band key ``"<lo>-<hi>"`` of ``rnd`` (the name the search's value tables read)."""
    return band_of(rnd)


def band_of(rnd: int) -> str:
    for lo, hi in BANDS:
        if lo <= int(rnd) <= hi:
            return f"{lo}-{hi}"
    lo, hi = BANDS[0] if int(rnd) < BANDS[0][0] else BANDS[-1]
    return f"{lo}-{hi}"


def bin_of(fork_leak: float) -> int:
    k = 0
    for i, e in enumerate(FORK_BINS):
        if float(fork_leak) >= e:
            k = i
    return k


def cell_key(side: str, rnd: int, family: str | None) -> str:
    return f"{side}|{band_of(rnd)}|{family or 'natural'}"


def _fold(match_id: str) -> int:
    return zlib.crc32(str(match_id).encode()) & 1


# ------------------------------------------------------------------------------------------------------------------
# fitting
# ------------------------------------------------------------------------------------------------------------------

def samples(rows: Iterable[dict[str, Any]], side: str, *, fidelity_only: bool = True) -> list[dict[str, Any]]:
    """The fitted samples of one side: {band, family, fork, real, match_id}."""
    col = "fork_kill" if side == "kill" else "fork_survive"
    out = []
    for r in rows:
        if r.get(col) is None or r.get("real") is None:
            continue
        if fidelity_only and r.get("fidelity_ok") is not True:
            continue
        out.append({"band": band_of(int(r["round"])), "family": r.get("family") or "natural",
                    "fork": int(r[col]), "real": int(r["real"]), "match_id": r.get("match_id"),
                    "kind": r.get("kind")})
    return out


def _q(xs: Sequence[float], q: float) -> float:
    xs = sorted(xs)
    if not xs:
        return 0.0
    pos = q * (len(xs) - 1)
    lo = int(pos)
    hi = min(lo + 1, len(xs) - 1)
    return float(xs[lo] + (xs[hi] - xs[lo]) * (pos - lo))


def _by_bin(ss: Sequence[dict[str, Any]]) -> list[list[int]]:
    out: list[list[int]] = [[] for _ in FORK_BINS]
    for s in ss:
        out[bin_of(s["fork"])].append(int(s["real"]))
    return out


def _tables(bins: list[list[int]], pooled: list[list[int]] | None) -> dict[str, Any]:
    """p_ge / q10 / q50 / q90 per bin (own bin when it holds MIN_BIN samples, else the pooled bin, else the
    identity), made monotone in the fork leak."""
    use: list[list[int] | None] = []
    for i, b in enumerate(bins):
        if len(b) >= MIN_BIN:
            use.append(b)
        elif pooled is not None and len(pooled[i]) >= 1:
            use.append(pooled[i])
        elif len(b) >= 1:
            use.append(b)
        else:
            use.append(None)
    p_ge: dict[str, list[float]] = {}
    for L in L_GRID:
        row = []
        for i, b in enumerate(use):
            row.append(float(FORK_BINS[i] >= L) if b is None else sum(1 for x in b if x >= L) / len(b))
        p_ge[str(L)] = row
    qs = {}
    for name, q in (("q10", 0.1), ("q50", 0.5), ("q90", 0.9)):
        qs[name] = [float(FORK_BINS[i]) if b is None else _q(b, q) for i, b in enumerate(use)]
    # monotone (non-decreasing) in the fork leak
    for row in list(p_ge.values()) + list(qs.values()):
        for i in range(1, len(row)):
            row[i] = max(row[i], row[i - 1])
    return {"p_ge": {k: [round(x, 4) for x in v] for k, v in p_ge.items()},
            **{k: [round(x, 2) for x in v] for k, v in qs.items()}}


def _cell(ss: Sequence[dict[str, Any]], pooled_ss: Sequence[dict[str, Any]] | None) -> dict[str, Any]:
    bins = _by_bin(ss)
    pooled = _by_bin(pooled_ss) if pooled_ss is not None else None
    t = _tables(bins, pooled)
    n = len(ss)
    out: dict[str, Any] = {"n": n, "bins": list(FORK_BINS), "n_bin": [len(b) for b in bins], **t}
    if n:
        out["bias"] = round(sum(s["fork"] - s["real"] for s in ss) / n, 3)
        out["mae"] = round(sum(abs(s["fork"] - s["real"]) for s in ss) / n, 3)
    else:
        out["bias"] = out["mae"] = None
    # held-out (2-fold by match id): the interval's coverage and the calibrated q50's error
    cov = err = sgn = 0.0
    m = 0
    for k in (0, 1):
        train = [s for s in ss if _fold(s["match_id"]) != k]
        test = [s for s in ss if _fold(s["match_id"]) == k]
        if not test:
            continue
        ptrain = [s for s in (pooled_ss or ()) if _fold(s["match_id"]) != k] if pooled_ss is not None else None
        tt = _tables(_by_bin(train), _by_bin(ptrain) if ptrain is not None else None)
        for s in test:
            i = bin_of(s["fork"])
            cov += float(tt["q10"][i] <= s["real"] <= tt["q90"][i])
            err += abs(tt["q50"][i] - s["real"])
            sgn += tt["q50"][i] - s["real"]
            m += 1
    out["cover80"] = round(cov / m, 4) if m else None
    out["mae_cal"] = round(err / m, 3) if m else None
    out["bias_cal"] = round(sgn / m, 3) if m else None
    return out


def _sha(path: Path | None) -> str | None:
    if path is None or not Path(path).is_file():
        return None
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fit(rows: Sequence[dict[str, Any]], *, manifest_sha: str | None = None) -> dict[str, Any]:
    """The calibration document of the calib rows (module docstring)."""
    rows = list(rows)
    cells: dict[str, Any] = {}
    pooled: dict[str, Any] = {}
    counts: dict[str, Any] = {}
    for side in SIDES:
        ss = samples(rows, side)
        rush_ss = [s for s in ss if s["kind"] == "rush"]
        pooled[side] = _cell(rush_ss, None)
        pooled[side + "|natural"] = _cell([s for s in ss if s["kind"] == "natural"], None)
        counts[side] = {"samples": len(ss), "rushes": len(rush_ss), "natural": len(ss) - len(rush_ss)}
        for lo, hi in BANDS:
            b = f"{lo}-{hi}"
            for fam in FAMILIES:
                cs = [s for s in ss if s["band"] == b and s["family"] == fam]
                if not cs:
                    continue
                pool = [s for s in ss if (s["family"] == "natural") == (fam == "natural")]
                cells[f"{side}|{b}|{fam}"] = _cell(cs, pool)
    n_rush = len({(r["match_id"], r["id"]) for r in rows if r.get("kind") == "rush"})
    n_nat = len({(r["match_id"], r["id"]) for r in rows if r.get("kind") == "natural"})
    return {"schema": SCHEMA, "manifest_sha": manifest_sha, "positions_version": 6, "build": BUILD,
            "n_rushes": n_rush, "n_natural": n_nat,
            "n_matches": len({r["match_id"] for r in rows}),
            "n_errors": sum(1 for r in rows if r.get("fork_kill") is None),
            "n_low_fidelity": sum(1 for r in rows if r.get("fidelity_ok") is not True),
            "counts": counts, "fork_bins": list(FORK_BINS), "l_grid": list(L_GRID), "min_cell": MIN_CELL,
            "min_bin": MIN_BIN, "cells": cells, "pooled": pooled}


#: the kill verdict's excess bins (proof_fixes2 A): excess = his fork leak - his lives at the fork start (the attack
#: fork runs with his lives unbounded); the lower edges after the open first bin (< -40)
EXCESS_EDGES = (-40, -20, -10, 0, 10, 25, 50)
EXCESS_LABELS = ("<-40", "-40..-20", "-20..-10", "-10..0", "0..10", "10..25", "25..50", ">=50")
#: the death-fraction diagnostic's bin edges ((death - first spawn) / (H - first spawn); > 1: past H, in T_clear)
FRAC_EDGES = (0.25, 0.5, 0.75, 1.0)
#: [overkill ENGINE] a defender family's P(real death | excess bin) row replaces the band's from this many rushes
FAMILY_MIN_RUSHES = 8


def excess_bin(excess: float) -> int:
    return sum(1 for e in EXCESS_EDGES if float(excess) >= e)


def _identity_kill(i: int) -> float:
    return 1.0 if i >= EXCESS_EDGES.index(0) + 1 else 0.0


def _excess_row(n: Sequence[int], k: Sequence[int], pooled: dict[str, Any] | None) -> dict[str, Any]:
    p = []
    for i in range(len(EXCESS_LABELS)):
        if n[i] >= MIN_BIN:
            p.append(k[i] / n[i])
        elif pooled is not None and pooled["n_bin"][i] >= 1:
            p.append(float(pooled["p"][i]))
        elif n[i] >= 1:
            p.append(k[i] / n[i])
        else:
            p.append(_identity_kill(i))
    for i in range(1, len(p)):  # monotone (non-decreasing) in the excess
        p[i] = max(p[i], p[i - 1])
    return {"n": int(sum(n)), "n_bin": [int(x) for x in n], "k_bin": [int(x) for x in k],
            "p": [round(x, 4) for x in p]}


def fit_kill_excess(samples: Iterable[tuple[int, float, bool]]) -> dict[str, Any]:
    """P(real death | excess bin) per round band and pooled from (round, fork excess, the rush really killed)
    samples (one per type-sampled branch); a bin under :data:`MIN_BIN` reads the pooled bin (empty: the identity,
    death at excess >= 0); a band under :data:`MIN_CELL` samples reads the pooled row; monotone in the excess."""
    nb = len(EXCESS_LABELS)
    by: dict[str, tuple[list[int], list[int]]] = {}
    fam_by: dict[str, tuple[list[int], list[int]]] = {}
    fam_rush: dict[str, set] = {}
    pn, pk = [0] * nb, [0] * nb
    fr_n, fr_k = [0] * (len(FRAC_EDGES) + 1), [0] * (len(FRAC_EDGES) + 1)
    for s in samples:
        rnd, ex, died = s[0], s[1], s[2]
        fr = s[3] if len(s) > 3 else None
        fam = s[4] if len(s) > 4 else None
        if fam:  # [overkill ENGINE] the defender's strongest-tower family (the engine under-models some)
            n_, k_ = fam_by.setdefault(str(fam), ([0] * nb, [0] * nb))
            n_[excess_bin(ex)] += 1
            k_[excess_bin(ex)] += int(bool(died))
            fam_rush.setdefault(str(fam), set()).add(s[5] if len(s) > 5 else len(fam_rush.get(str(fam), ())))
        if fr is not None:  # the diagnostic: P(real death | the fork's death fraction), fork kills only
            j = sum(1 for e in FRAC_EDGES if float(fr) >= e)
            fr_n[j] += 1
            fr_k[j] += int(bool(died))
        i = excess_bin(ex)
        n, k = by.setdefault(band_of(int(rnd)), ([0] * nb, [0] * nb))
        n[i] += 1
        k[i] += int(bool(died))
        pn[i] += 1
        pk[i] += int(bool(died))
    pooled = _excess_row(pn, pk, None)
    fams = {}
    for f, (n, k) in sorted(fam_by.items()):
        row = _excess_row(n, k, pooled)
        row["rushes"] = len(fam_rush.get(f, ()))
        fams[f] = row
    return {"edges": list(EXCESS_EDGES), "labels": list(EXCESS_LABELS), "min_bin": MIN_BIN, "min_cell": MIN_CELL,
            "pooled": pooled, "bands": {b: _excess_row(n, k, pooled) for b, (n, k) in sorted(by.items())},
            "families": fams, "family_min_rushes": FAMILY_MIN_RUSHES,
            "death_frac_diag": {"edges": list(FRAC_EDGES), "n": fr_n, "k": fr_k}}


#: step 3 (2026-11-09): the rush-level kill table P(real death | every belief branch kills, the branches' smallest
#: excess, round band, his strongest tower's type): the lower edges after the open first bin (0..10)
ALL_EDGES = (10, 25, 50, 100, 250, 1000)
ALL_LABELS = ("0..10", "10..25", "25..50", "50..100", "100..250", "250..1000", ">=1000")
#: the shrinkage weight of a cell's parent row (band|family -> band -> pooled; pooled -> its overall rate)
ALL_PRIOR = 4.0
#: a band | family cell enters from this many rushes (else the band's row is used as is)
ALL_FAMILY_MIN = 6


def all_bin(excess: float) -> int:
    return sum(1 for e in ALL_EDGES if float(excess) >= e)


def _pava(p: list[float], w: list[float]) -> list[float]:
    """The weighted isotonic (non-decreasing) fit of ``p`` (pool adjacent violators)."""
    blocks: list[list[float]] = []  # [value, weight, count]
    for x, wt in zip(p, w):
        blocks.append([float(x), max(1e-9, float(wt)), 1])
        while len(blocks) > 1 and blocks[-2][0] > blocks[-1][0]:
            b = blocks.pop()
            a = blocks[-1]
            tw = a[1] + b[1]
            a[0], a[1], a[2] = (a[0] * a[1] + b[0] * b[1]) / tw, tw, a[2] + b[2]
    out: list[float] = []
    for v, _w, c in blocks:
        out += [v] * int(c)
    return out


def _all_row(n: Sequence[int], k: Sequence[int], parent: Sequence[float]) -> dict[str, Any]:
    m = ALL_PRIOR
    p = [(float(k[i]) + m * float(parent[i])) / (float(n[i]) + m) for i in range(len(ALL_LABELS))]
    p = _pava(p, [float(n[i]) + m for i in range(len(ALL_LABELS))])
    return {"n": int(sum(n)), "n_bin": [int(x) for x in n], "k_bin": [int(x) for x in k],
            "p": [round(x, 4) for x in p]}


def fit_kill_all(samples: Iterable[tuple[int, float, bool, str | None]]) -> dict[str, Any]:
    """``kill_all``: one sample per rush whose every belief branch killed (round, the branches' smallest excess,
    the rush really killed, his strongest tower's type); per bin a Beta shrink toward the parent row (weight
    :data:`ALL_PRIOR`: band | family -> band -> pooled -> the pooled overall rate), monotone in the excess (PAVA)."""
    nb = len(ALL_LABELS)
    rows = [(int(r), float(ex), bool(d), (str(f) if f else None)) for r, ex, d, f in samples]
    pn, pk = [0] * nb, [0] * nb
    by_b: dict[str, tuple[list[int], list[int]]] = {}
    by_bf: dict[str, tuple[list[int], list[int]]] = {}
    for rnd, ex, died, fam in rows:
        i = all_bin(ex)
        pn[i] += 1
        pk[i] += int(died)
        for key, tab in ((band_of(rnd), by_b), (f"{band_of(rnd)}|{fam}" if fam else None, by_bf)):
            if key is None:
                continue
            n, k = tab.setdefault(key, ([0] * nb, [0] * nb))
            n[i] += 1
            k[i] += int(died)
    base = (sum(pk) + 1.0) / (sum(pn) + 2.0)
    pooled = _all_row(pn, pk, [base] * nb)
    bands = {b: _all_row(n, k, pooled["p"]) for b, (n, k) in sorted(by_b.items())}
    cells = {}
    for key, (n, k) in sorted(by_bf.items()):
        if sum(n) >= ALL_FAMILY_MIN:
            cells[key] = _all_row(n, k, bands[key.split("|")[0]]["p"])
    return {"edges": list(ALL_EDGES), "labels": list(ALL_LABELS), "prior": ALL_PRIOR,
            "family_min": ALL_FAMILY_MIN, "n_rushes": len(rows), "kills": int(sum(pk)),
            "pooled": pooled, "bands": bands, "cells": cells}


def fit_calibration(positions_dir: Path, rushes: Sequence[dict[str, Any]] | None = None, *,
                    out: Path | None = None, report: Path | None = None,
                    manifest: Path | None = None) -> dict[str, Any]:
    """Fit the tables on ``rushes`` (calib rows; None = every ``positions_dir/calib/*.jsonl`` row), write
    ``calibration.json`` (``out``, default :data:`CALIBRATION_PATH`) and the markdown report (``report``, default
    ``positions_dir/calibration_report.md``). Returns the document."""
    from bloonsim.trace import positions as POS

    rows = list(rushes) if rushes is not None else list(POS.iter_calib(Path(positions_dir)))
    doc = fit(rows, manifest_sha=_sha(manifest))
    out = Path(out) if out is not None else CALIBRATION_PATH
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, sort_keys=True, separators=(",", ":")) + "\n", encoding="utf-8")
    rp = Path(report) if report is not None else Path(positions_dir) / REPORT_MD
    rp.parent.mkdir(parents=True, exist_ok=True)
    rp.write_text(report_markdown(doc), encoding="utf-8")
    return doc


# ------------------------------------------------------------------------------------------------------------------
# lookup
# ------------------------------------------------------------------------------------------------------------------

class Calibration:
    """The fitted tables (``calibration.json``)."""

    def __init__(self, doc: dict[str, Any] | None = None, *, path: Path | None = None) -> None:
        doc = doc or {}
        if doc and doc.get("schema") != SCHEMA:
            raise ValueError(f"not a {SCHEMA} document")
        self.doc = doc
        self.path = path
        self.cells: dict[str, Any] = doc.get("cells") or {}
        self.pooled: dict[str, Any] = doc.get("pooled") or {}
        #: no table: the identity (real = fork), flagged in every decision record
        self.identity = not (self.cells or self.pooled)
        self.l_grid = tuple(int(x) for x in doc.get("l_grid") or L_GRID)
        self.min_cell = int(doc.get("min_cell", MIN_CELL))
        #: P(real death | excess bin) x round band (:func:`fit_kill_excess`), None: the leak table fallback
        self.kill_excess: dict[str, Any] | None = doc.get("kill_excess") or None
        #: P(real death | every branch kills, smallest excess, band, family) (:func:`fit_kill_all`), None: absent
        self.kill_all: dict[str, Any] | None = doc.get("kill_all") or None

    @classmethod
    def load(cls, path: Path | None = None) -> "Calibration":
        """The table at ``path`` (default the packaged one); the identity when the file is absent or unreadable."""
        p = Path(path) if path is not None else CALIBRATION_PATH
        try:
            return cls(json.loads(p.read_text(encoding="utf-8")), path=p)
        except (OSError, ValueError):
            return cls(None, path=p)

    def p50(self, side: str, round: int, family: str | None, fork_leak: int) -> float:  # noqa: A002
        """The real leak's centre given the fork leak (the cell's q50; identity: the fork leak)."""
        if self.identity:
            return float(fork_leak)
        c = self.cell(side, round, family)
        if c.get("q50"):
            return float(c["q50"][bin_of(fork_leak)])
        return max(0.0, float(fork_leak) - float(c.get("bias") or 0.0))  # a cell without q50: the fork less its bias

    def cell(self, side: str, round: int, family: str | None) -> dict[str, Any]:  # noqa: A002
        """The cell of (side, round band, family), or the side's pooled row (rushes, or natural rounds) when the
        cell is missing or holds fewer than ``min_cell`` samples."""
        if side not in SIDES:
            raise ValueError(f"side {side!r} (one of {SIDES})")
        c = self.cells.get(cell_key(side, round, family))
        if c is not None and int(c.get("n", 0)) >= self.min_cell:
            return c
        nat = (family or "natural") == "natural"
        return self.pooled.get(side + "|natural" if nat else side) or self.pooled[side]

    def p_real_ge(self, side: str, round: int, family: str | None, fork_leak: int, L: int) -> float:  # noqa: A002
        """P(real leak >= L | fork leak) for the cell (linear in L between the grid points)."""
        if L <= 0:
            return 1.0
        if self.identity:
            return 1.0 if float(fork_leak) >= float(L) - 1e-9 else 0.0
        c = self.cell(side, round, family)
        i = bin_of(fork_leak)
        # 2026-11-07 (g1 interchange r7 t6931): monotone in the fork leak (a fork that loses more never reads a
        # smaller P(real leak >= L)): the sparse high bins of the natural r6-10 cell read a fork where we die (leak
        # 120) at 0.131 against 0.307 for a 4-life fork leak, and the lethal pick sold our main tower for a $600
        # placement whose every fork died
        p = max(self._p_ge_table(c, j, L) for j in range(i + 1))
        if self._identity_bin(side, family, c, i):
            # a bin no sample reached (own nor pooled): the identity at the fork leak itself (the table's row holds
            # the bin's lower edge, which reads a 140-life fork leak in the 81.. bin as 81), never below the row
            return max(p, 1.0 if float(fork_leak) >= float(L) - 1e-9 else 0.0)
        return p

    def _p_ge_table(self, c: dict[str, Any], i: int, L: int) -> float:
        grid = tuple(sorted(int(k) for k in c["p_ge"])) or self.l_grid  # a hand-made cell may hold a sparser grid
        if L <= grid[0]:
            return float(c["p_ge"][str(grid[0])][i])
        if L >= grid[-1]:
            return float(c["p_ge"][str(grid[-1])][i])
        for a, b in zip(grid, grid[1:]):
            if a <= L <= b:
                pa, pb = float(c["p_ge"][str(a)][i]), float(c["p_ge"][str(b)][i])
                return pa + (pb - pa) * (float(L) - a) / float(b - a)
        return 0.0

    def p_kill(self, round: int, excess: float, *, his_lives: int | None = None,  # noqa: A002
               family: str | None = None, defender_family: str | None = None) -> float:
        """P(his real death | the attack fork's excess) (proof_fixes2 A): the band's ``kill_excess`` row (under
        ``min_cell`` samples the pooled row); [overkill ENGINE] ``defender_family`` (his strongest tower's type) with
        a ``families`` row of at least ``family_min_rushes`` rushes: min(the band's, that row's) (P(real death |
        excess bin, family): the families the engine under-models are discounted, never raised); identity: 1 at excess >= 0; a table without
        ``kill_excess``: the kill leak table at fork leak = excess + ``his_lives`` (P(real leak >= his lives))."""
        if self.identity:
            return 1.0 if float(excess) >= 0 else 0.0
        ke = self.kill_excess
        if ke:
            row = (ke.get("bands") or {}).get(band_of(int(round)))
            if row is None or int(row.get("n", 0)) < int(ke.get("min_cell", MIN_CELL)):
                row = ke.get("pooled") or row
            if row is not None:
                p = float(row["p"][excess_bin(excess)])
                if defender_family:
                    # a discount only (never above the band's): a family row is fit on few rushes, its kills are
                    # one rush's correlated branches (a raise read 5 kill-truth survivals as certain kills)
                    fr = (ke.get("families") or {}).get(str(defender_family))
                    if fr is not None and int(fr.get("rushes", 0)) >= int(ke.get("family_min_rushes",
                                                                                 FAMILY_MIN_RUSHES)):
                        p = min(p, float(fr["p"][excess_bin(excess)]))
                return p
        if his_lives is None:
            return 1.0 if float(excess) >= 0 else 0.0
        return self.p_real_ge("kill", round, family, max(0, int(excess) + int(his_lives)), int(his_lives))

    def p_kill_all(self, round: int, min_excess: float, defender_family: str | None = None) -> float | None:  # noqa: A002
        """Step 3: P(his real death | every belief branch of the rush kills, their smallest excess) from the
        ``kill_all`` table (band | his strongest tower's type, else the band, else pooled); None without the table
        (the caller keeps the per-branch :meth:`p_kill` mean)."""
        ka = self.kill_all
        if not ka or self.identity:
            return None
        b = band_of(int(round))
        row = (ka.get("cells") or {}).get(f"{b}|{defender_family}") if defender_family else None
        row = row or (ka.get("bands") or {}).get(b) or ka.get("pooled")
        if not row:
            return None
        return float(row["p"][all_bin(min_excess)])

    def _identity_bin(self, side: str, family: str | None, c: dict[str, Any], i: int) -> bool:
        """Whether ``_tables`` filled bin ``i`` of cell ``c`` with the identity (no own sample, none in the pooled
        row of its kind); a hand-made cell without ``n_bin`` never."""
        nb = c.get("n_bin")
        if not nb or i >= len(nb):
            return False
        if int(nb[i]) >= 1:
            return False
        nat = (family or "natural") == "natural"
        pr = self.pooled.get(side + "|natural" if nat else side) or {}
        if pr is c:
            return True
        pn = pr.get("n_bin")
        return not (pn and i < len(pn) and int(pn[i]) >= 1)

    def interval(self, side: str, round: int, family: str | None, fork_leak: int) -> tuple[int, int]:  # noqa: A002
        """(p10, p90) of the real leak given the fork leak."""
        if self.identity:
            return int(fork_leak), int(fork_leak)
        c = self.cell(side, round, family)
        i = bin_of(fork_leak)
        return int(round_half(c["q10"][i])), int(round_half(c["q90"][i]))

    def bias(self, side: str, round: int, family: str | None) -> float:  # noqa: A002
        """Mean fork - real leak of the cell (the raw fork's bias)."""
        if self.identity:
            return 0.0
        b = self.cell(side, round, family).get("bias")
        return 0.0 if b is None else float(b)


def round_half(x: float) -> float:
    import math

    return float(math.floor(float(x) + 0.5))


def lookup(calib: Calibration, side: str, round: int, family: str | None, fork_leak: int) -> dict[str, Any]:  # noqa: A002
    """Everything the evaluator reads for one fork reading: the cell used, its n, the interval, the q50 and the bias."""
    c = calib.cell(side, round, family)
    i = bin_of(fork_leak)
    lo, hi = calib.interval(side, round, family, fork_leak)
    return {"cell": cell_key(side, round, family), "n": int(c.get("n", 0)), "bin": i, "q10": lo, "q90": hi,
            "q50": float(c["q50"][i]), "bias": calib.bias(side, round, family)}


# ------------------------------------------------------------------------------------------------------------------
# report
# ------------------------------------------------------------------------------------------------------------------

def _fmt(x: Any, nd: int = 1) -> str:
    return "-" if x is None else (f"{x:.{nd}f}" if isinstance(x, float) else str(x))


def report_markdown(doc: dict[str, Any]) -> str:
    lines = ["# Fork leak calibration (positions v6)", "",
             f"Built by `{doc.get('build')}` from {doc['n_matches']} matches: {doc['n_rushes']} recorded rushes, "
             f"{doc['n_natural']} natural rounds; {doc['n_errors']} fork errors, {doc['n_low_fidelity']} samples at a "
             "low-fidelity tick (both left out). Side `kill` = the frozen-defender fork of the recorded sends; side "
             "`survive` = the resync replay's own leak with the defender's recorded inputs. bias / MAE = raw fork - "
             "real; cover80 = held-out (2-fold by match) share of real leaks inside the table's q10..q90; "
             "bias_cal / MAE_cal = held-out q50 - real. PLAN §4.1 pass: |bias| <= 5 and cover80 >= 0.75.", ""]
    for side in SIDES:
        for name in (side, side + "|natural"):
            p = doc["pooled"].get(name) or {}
            what = "rushes" if name == side else "natural rounds"
            ok_raw = p.get("bias") is not None and abs(p["bias"]) <= PASS_BIAS
            ok_cal = (p.get("bias_cal") is not None and abs(p["bias_cal"]) <= PASS_BIAS
                      and (p.get("cover80") or 0) >= PASS_COVER)
            lines.append(f"* **{side}, {what} pooled** n {p.get('n')}: bias {_fmt(p.get('bias'))}, MAE "
                         f"{_fmt(p.get('mae'))}, cover80 {_fmt(p.get('cover80'), 3)}, bias_cal "
                         f"{_fmt(p.get('bias_cal'))}, MAE_cal {_fmt(p.get('mae_cal'))}; raw fork "
                         f"{'PASS' if ok_raw else 'FAIL'} (bias), calibrated {'PASS' if ok_cal else 'FAIL'}")
    for side in SIDES:
        lines += ["", f"## {side}", "", "| band | family | n | bias | MAE | cover80 | bias_cal | MAE_cal |",
                  "|---|---|---|---|---|---|---|---|"]
        for k in sorted(doc["cells"], key=lambda k: (int(k.split("|")[1].split("-")[0]), k.split("|")[2])):
            s, b, fam = k.split("|")
            if s != side:
                continue
            c = doc["cells"][k]
            lines.append(f"| {b} | {fam} | {c['n']} | {_fmt(c.get('bias'))} | {_fmt(c.get('mae'))} | "
                         f"{_fmt(c.get('cover80'), 3)} | {_fmt(c.get('bias_cal'))} | {_fmt(c.get('mae_cal'))} |")
    return "\n".join(lines) + "\n"
