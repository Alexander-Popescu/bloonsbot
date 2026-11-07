"""Small helpers both labs share (``docs/PLAN_2026-11-07_PRUNE_AND_TABLES.md`` §2.3 / §2.4): the calibrated kill
probability of a fork's excess with the bin count behind it, branch-weight normalisation over the branches that
returned, and his strongest defence tower's type (the calibration's defender-family key)."""

from __future__ import annotations

from typing import Any, Iterable, Sequence


def calibrated_kill(calib: Any, rnd: int, excess: float, *, his_lives: int | None = None, family: str | None = None,
                    defender_family: str | None = None) -> tuple[float, int]:
    """(P(his real death | the attack fork's excess), the sample count of the excess bin that value came from):
    ``Calibration.p_kill`` (the band's ``kill_excess`` row, the pooled row under ``min_cell`` samples, the defender
    family's discount), and that row's ``n_bin`` at the excess bin (0: the identity table or the leak-table fallback,
    i.e. no kill samples behind the value)."""
    from bloonsim.search.calibration import MIN_CELL, band_of, excess_bin

    p = float(calib.p_kill(int(rnd), float(excess), his_lives=his_lives, family=family,
                           defender_family=defender_family))
    n = 0
    ke = None if getattr(calib, "identity", True) else getattr(calib, "kill_excess", None)
    if ke:
        row = (ke.get("bands") or {}).get(band_of(int(rnd)))
        if row is None or int(row.get("n", 0)) < int(ke.get("min_cell", MIN_CELL)):
            row = ke.get("pooled") or row
        nb = (row or {}).get("n_bin") or ()
        i = excess_bin(float(excess))
        n = int(nb[i]) if i < len(nb) else 0
    return p, n


def lab_calibration(path: Any = None) -> Any:
    """The labs' own calibration tables (``lab/calibration_tables.json``, schema ``lab_calibration/1``, fitted by
    ``tools/proof.py tables-calibration --fit``) as a :class:`~bloonsim.lab.calibration_tables.LabCalibration`, the
    adapter either lab takes through its ``calibration=`` parameter; the identity when the file is absent. The live
    search's table is not touched."""
    from bloonsim.lab.calibration_tables import LabCalibration

    return LabCalibration.load(path)


def normalised(weights: Sequence[float], ok: Sequence[bool]) -> list[float]:
    """``weights`` renormalised over the entries with ``ok`` (the branches that returned without error); the others
    get 0. All-zero weights over the ok entries: equal shares among them; none ok: all 0."""
    w = [max(0.0, float(x)) if bool(k) else 0.0 for x, k in zip(weights, ok)]
    tot = sum(w)
    if tot > 0:
        return [x / tot for x in w]
    n = sum(1 for k in ok if k)
    return [1.0 / n if k else 0.0 for k in ok] if n else [0.0] * len(w)


def weighted_mean(values: Iterable[float], weights: Iterable[float]) -> float:
    return float(sum(float(v) * float(w) for v, w in zip(values, weights)))


def strongest_defence_type(state: Any, side: int, gd: Any) -> str | None:
    """The type of ``side``'s most invested non-eco tower (base cost + the bought tiers): the key of the
    calibration's per-defender-family kill row (``search.evaluate.defender_family``'s rule); None without one."""
    best, fam = -1.0, None
    try:
        from bloonsim.data.upgrades import tiers_of
        from bloonsim.economy.sells import ECO_TOWERS

        for t in sorted(state.sides[int(side)].towers.values(), key=lambda x: int(x.id)):
            td = gd.towers.get(t.type_name)
            if getattr(t, "kind", "tower") != "tower" or td is None or t.type_name in ECO_TOWERS:
                continue
            p = tiers_of(tuple(t.upgrade_seq))
            v = float(td.base_cost) + sum(sum(float(x) for x in (td.upgrade_prices[q] if q < len(td.upgrade_prices)
                                                                 else ())[: p[q]]) for q in (0, 1))
            if v > best:
                best, fam = v, str(t.type_name)
    except Exception:  # noqa: BLE001 - a stand-in state: no family row
        return None
    return fam


__all__ = ["calibrated_kill", "lab_calibration", "normalised", "strongest_defence_type", "weighted_mean"]
