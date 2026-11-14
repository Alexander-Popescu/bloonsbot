"""Archived 2026-11-13 from ``bloonsim/lab/common.py`` (no caller; README.md)."""

from __future__ import annotations

from typing import Any


def lab_calibration(path: Any = None) -> Any:
    """The labs' own calibration tables (``lab/calibration_tables.json``, schema ``lab_calibration/1``, fitted by
    ``tools/proof.py tables-calibration --fit``) as a :class:`~bloonsim.lab.calibration_tables.LabCalibration`, the
    adapter either lab takes through its ``calibration=`` parameter; the identity when the file is absent. The live
    search's table is not touched."""
    from bloonsim.lab.calibration_tables import LabCalibration

    return LabCalibration.load(path)
