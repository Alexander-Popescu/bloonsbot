"""Fork-outcome calibration, lookup side (docs/SPEC.md §2.4; the fitting is W4's ``tools/proof.py calibration
--fit``, which writes ``bloonsim/search/calibration.json``).

A fork's leak F is mapped to the real-leak distribution of its cell ``<side>|<band lo>-<band hi>|<family>``
(side "kill": his leak under our rush; "survive": ours): ``p_ge[L][bin(F)]`` = P(real >= L | fork leak in that bin),
``q10`` / ``q90`` the real leak's 10 / 90 % quantiles, ``bias`` = mean(fork - real). A cell with ``n < 20`` reads its
side's pooled row (``pooled[side]``). Without the table the lookup is the identity (P = 1 when F >= L else 0, the
interval (F, F), bias 0) and :attr:`Calibration.identity` is True; the evaluator flags every verdict with it.
"""

from __future__ import annotations

import bisect
import json
from pathlib import Path
from typing import Any

from bloonsim.trace.dataset_tables import FAMILIES as _FAMILIES, ROUND_BUCKETS

SCHEMA = "calibration/1"
BANDS = ROUND_BUCKETS
FAMILIES = tuple(_FAMILIES) + ("natural",)
FORK_BINS = (0, 1, 3, 6, 11, 21, 41, 81, 151)
MIN_N = 20
PATH = Path(__file__).resolve().parent / "calibration.json"


def band_key(rnd: int) -> str:
    r = int(rnd)
    for lo, hi in BANDS:
        if lo <= r <= hi:
            return f"{lo}-{hi}"
    lo, hi = BANDS[-1] if r > 0 else BANDS[0]
    return f"{lo}-{hi}"


class Calibration:
    """The table of ``calibration.json`` (or the identity when there is none)."""

    def __init__(self, data: dict[str, Any] | None = None, *, path: Path | None = None) -> None:
        self.data = data or {}
        self.path = path
        self.identity = not bool(self.data.get("cells") or self.data.get("pooled"))
        if data and data.get("schema") not in (None, SCHEMA):
            raise ValueError(f"calibration schema {data.get('schema')!r}, want {SCHEMA!r}")

    @classmethod
    def load(cls, path: Path | None = None) -> "Calibration":
        p = Path(path) if path is not None else PATH
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls(None, path=p)
        return cls(d, path=p)

    # ---- cells ----
    def cell(self, side: str, rnd: int, family: str | None) -> dict[str, Any] | None:
        if self.identity:
            return None
        fam = family if family in FAMILIES else "natural" if family is None else str(family)
        c = (self.data.get("cells") or {}).get(f"{side}|{band_key(rnd)}|{fam}")
        if c is not None and int(c.get("n", 0)) >= MIN_N:
            return c
        pooled = self.data.get("pooled") or {}
        return pooled.get(str(side)) or pooled.get(f"{side}|pooled") or c

    @staticmethod
    def _bin(c: dict[str, Any], fork_leak: float) -> int:
        bins = [float(x) for x in (c.get("bins") or FORK_BINS)]
        return max(0, bisect.bisect_right(bins, float(fork_leak)) - 1)

    # ---- the lookup ----
    def p_real_ge(self, side: str, rnd: int, family: str | None, fork_leak: float, L: float) -> float:
        """P(real leak >= ``L`` | fork leak ``fork_leak``), linear between the table's L keys, 1 at L <= 0."""
        if float(L) <= 0:
            return 1.0
        c = self.cell(side, rnd, family)
        if c is None:
            return 1.0 if float(fork_leak) >= float(L) - 1e-9 else 0.0
        i = self._bin(c, fork_leak)
        rows = sorted(((float(k), v) for k, v in (c.get("p_ge") or {}).items()), key=lambda kv: kv[0])
        if not rows:
            return 1.0 if float(fork_leak) >= float(L) - 1e-9 else 0.0

        def at(v: Any) -> float:
            try:
                return float(v[min(i, len(v) - 1)])
            except (TypeError, IndexError, ValueError):
                return 0.0

        L = float(L)
        if L <= rows[0][0]:
            lo_l, lo_p = 0.0, 1.0
            hi_l, hi_p = rows[0][0], at(rows[0][1])
        elif L >= rows[-1][0]:
            return at(rows[-1][1])
        else:
            j = next(k for k in range(1, len(rows)) if rows[k][0] >= L)
            lo_l, lo_p = rows[j - 1][0], at(rows[j - 1][1])
            hi_l, hi_p = rows[j][0], at(rows[j][1])
        if hi_l <= lo_l:
            return hi_p
        p = lo_p + (hi_p - lo_p) * (L - lo_l) / (hi_l - lo_l)
        return min(1.0, max(0.0, p))

    def interval(self, side: str, rnd: int, family: str | None, fork_leak: float) -> tuple[int, int]:
        """(p10, p90) of the real leak given the fork's."""
        c = self.cell(side, rnd, family)
        f = int(round(float(fork_leak)))
        if c is None or not c.get("q10") or not c.get("q90"):
            return f, f
        i = self._bin(c, fork_leak)
        q10, q90 = c["q10"], c["q90"]
        return int(round(float(q10[min(i, len(q10) - 1)]))), int(round(float(q90[min(i, len(q90) - 1)])))

    def bias(self, side: str, rnd: int, family: str | None) -> float:
        c = self.cell(side, rnd, family)
        return 0.0 if c is None else float(c.get("bias", 0.0) or 0.0)

    def p50(self, side: str, rnd: int, family: str | None, fork_leak: float) -> float:
        """The real leak's centre: the fork's leak less the cell's bias, at least 0."""
        return max(0.0, float(fork_leak) - self.bias(side, rnd, family))


def lookup(path: Path | None = None) -> Calibration:
    return Calibration.load(path)


__all__ = ["BANDS", "Calibration", "FAMILIES", "FORK_BINS", "SCHEMA", "band_key", "lookup"]
