"""Scoring helpers for synthetic-frame tests and benchmarks (detections vs the Observation that was drawn).  [IO]"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

import numpy as np


@dataclass
class DetectionScore:
    truth: int = 0
    detected: int = 0
    matched: int = 0
    type_ok: int = 0
    variant_ok: int = 0  # type + camo + regrow
    pos_err_sum: float = 0.0

    @property
    def recall(self) -> float:
        return self.matched / self.truth if self.truth else 1.0

    @property
    def precision(self) -> float:
        return self.matched / self.detected if self.detected else 1.0

    @property
    def type_accuracy(self) -> float:
        return self.type_ok / self.matched if self.matched else 1.0

    @property
    def variant_accuracy(self) -> float:
        return self.variant_ok / self.matched if self.matched else 1.0

    @property
    def mean_pos_err(self) -> float:
        return self.pos_err_sum / self.matched if self.matched else 0.0

    def add(self, other: "DetectionScore") -> "DetectionScore":
        for k in ("truth", "detected", "matched", "type_ok", "variant_ok", "pos_err_sum"):
            setattr(self, k, getattr(self, k) + getattr(other, k))
        return self

    def summary(self) -> str:
        return (f"truth {self.truth} det {self.detected} recall {self.recall:.3f} precision {self.precision:.3f} "
                f"type {self.type_accuracy:.3f} variant {self.variant_accuracy:.3f} pos_err {self.mean_pos_err:.2f}u")


def score_bloons(truth: Sequence, dets: Sequence, tol: float = 8.0, visible=None) -> DetectionScore:
    """One-to-one assignment (Hungarian) of detections to true bloons within ``tol`` units.

    ``visible(b) -> bool`` drops true bloons that cannot be seen (underground, under trees, under the HUD)."""
    from scipy.optimize import linear_sum_assignment

    tr = [b for b in truth if visible is None or visible(b)]
    s = DetectionScore(truth=len(tr), detected=len(dets))
    if not tr or not dets:
        return s
    a = np.array([[b.x, b.y] for b in tr], dtype=np.float64)
    d = np.array([[x.x, x.y] for x in dets], dtype=np.float64)
    cost = np.sqrt(((a[:, None, :] - d[None, :, :]) ** 2).sum(-1))
    big = 1e6
    c = np.where(cost <= tol, cost, big)
    ri, ci = linear_sum_assignment(c)
    for i, j in zip(ri, ci):
        if c[i, j] >= big:
            continue
        s.matched += 1
        s.pos_err_sum += float(cost[i, j])
        b, x = tr[i], dets[j]
        if b.type_name == x.type_name:
            s.type_ok += 1
            if bool(b.camo) == bool(x.camo) and bool(b.regrow) == bool(x.regrow):
                s.variant_ok += 1
    return s
