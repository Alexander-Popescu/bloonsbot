"""``.mask`` decoding and the mask part of tower placement.  [WS1]

A port of ``tools/decode_mask.py``, which is the verified reference: research/maps/placement.md §2-3,
CMapMaskHelper::Load, CMap::CanPlaceTower, CMapMask::HitTest/ContainTest. Port it faithfully. That includes
the bounding-box bail-out, the corner-coordinate pixel test, trunc semantics, and the path / amphibious /
water / land branch order. Back it with numpy, because the bot calls placement checks in bulk.

Coordinates are side-local mask px (240x320, origin top-left).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np


@dataclass(frozen=True, slots=True)
class Footprint:
    """Placement footprint of a tower type (from TowerDef fields)."""

    in_water: bool
    on_land: bool
    on_path: bool
    anywhere: bool
    can_be_overlapped: bool
    use_radius: bool
    radius: float
    w: float
    h: float


@dataclass(frozen=True, slots=True)
class Mask:
    width: int
    height: int
    px: np.ndarray  # uint8, shape (height, width), raw 4-bit values (bits: constants.MASK_*)

    def at(self, x: int, y: int) -> int:
        return int(self.px[y, x])


def decode_mask(path: Path) -> Mask:
    """Decode one ``.mask`` file; raise ValueError on truncation/overrun (all 132 files decode to 38,400 bytes)."""
    raise NotImplementedError("WS1: port tools/decode_mask.decode")


def mask_allows(mask: Mask, fp: Footprint, x: float, y: float,
                bounds: tuple[float, float, float, float] = (0.0, 240.0, 0.0, 320.0)) -> bool:
    """CMap::CanPlaceTower mask part; ``bounds`` = side rect (left, right, top, bottom), ASSUMED = mask extent."""
    raise NotImplementedError("WS1: port tools/decode_mask.mask_allows")


def footprints_overlap(fp_new: Footprint, p_new: tuple[float, float],
                       fp_old: Footprint, p_old: tuple[float, float]) -> bool:
    """CTowerManager::DoesTowerOverlap pairwise test (only the EXISTING tower's CanBeOverlapped matters;
    circle-circle touching allowed; rect-circle strictness UNKNOWN, strict ``<`` as in decode_mask.py)."""
    raise NotImplementedError("WS1: port tools/decode_mask.overlaps")
