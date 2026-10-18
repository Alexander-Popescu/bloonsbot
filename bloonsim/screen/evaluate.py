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


def score_bloons(truth: Sequence, dets: Sequence, tol: float = 8.0, visible=None, ignore=None) -> DetectionScore:
    """One-to-one assignment (Hungarian) of detections to true bloons within ``tol`` units.

    ``visible(b) -> bool`` drops true bloons that cannot be seen (underground, under trees, under the HUD).
    ``ignore(b) -> bool`` marks true bloons as *don't care* (the Caltech / CityPersons protocol for heavily
    occluded objects): they count in neither recall nor precision -- a detection matched to one is dropped, an
    unmatched one is not a miss. The assignment prefers the cared-for bloons."""
    from scipy.optimize import linear_sum_assignment

    tr = [b for b in truth if visible is None or visible(b)]
    ign = np.array([bool(ignore(b)) if ignore is not None else False for b in tr], bool)
    s = DetectionScore(truth=int((~ign).sum()), detected=len(dets))
    if not tr or not dets:
        return s
    a = np.array([[b.x, b.y] for b in tr], dtype=np.float64)
    d = np.array([[x.x, x.y] for x in dets], dtype=np.float64)
    cost = np.sqrt(((a[:, None, :] - d[None, :, :]) ** 2).sum(-1))
    big = 1e6
    c = np.where(cost <= tol, cost + np.where(ign, tol, 0.0)[:, None], big)  # cared-for truth first
    ri, ci = linear_sum_assignment(c)
    for i, j in zip(ri, ci):
        if c[i, j] >= big:
            continue
        if ign[i]:
            s.detected -= 1  # neither a hit nor a false positive
            continue
        s.matched += 1
        s.pos_err_sum += float(cost[i, j])
        b, x = tr[i], dets[j]
        if b.type_name == x.type_name:
            s.type_ok += 1
            if bool(b.camo) == bool(x.camo) and bool(b.regrow) == bool(x.regrow):
                s.variant_ok += 1
    return s


def bloon_state_key(art, type_name: str, camo: bool, regrow: bool, health: float | None) -> str:
    """The art state the game (and the bloonsim UI, ``ui.assets.AssetStore.bloon_sprite``) draws for a bloon."""
    bi = art.bloon_info(type_name)
    states = bi.get("states") or {}
    variant = "camo_regrow" if camo and regrow else "camo" if camo else "regrow" if regrow else "normal"
    pairs = bi.get("SpriteFilesAtDamageLevels") or bi.get("graphics_at_damage_levels") or []
    th = sorted({float(p[1]) for p in pairs if isinstance(p, (list, tuple)) and len(p) >= 2}, reverse=True)
    cands: list[str] = []
    if th:
        stage = len(th) - 1
        if health is None:
            stage = 0
        else:
            for i, t in enumerate(th):
                if t <= int(health):
                    stage = i
                    break
        t = th[stage]
        ts = str(int(t)) if float(t).is_integer() else str(t)
        cands += [f"{variant}_hp{ts}", f"hp{ts}", f"normal_hp{ts}"]
    cands += [variant, "normal"]
    return next((c for c in cands if c in states), "normal")


def visible_fractions(board, side_model, bank=None) -> dict[int, float]:
    """Fraction of each bloon's silhouette (1 px per unit) that is visible: drawn in the game's order (ground bloons
    in list order, then MOAB-class ones above them), minus what props layers >= 4 and HUD overlays hide."""
    from bloonsim.screen.readers.pursuit import default_bank

    bank = bank or default_bank()
    H, W = side_model.background.shape[:2]
    owner = np.full((H, W), -1, np.int64)
    bl = list(board.bloons or ())
    air = [i for i, b in enumerate(bl) if bank.rotates.get(b.type_name)]
    ground = [i for i, b in enumerate(bl) if not bank.rotates.get(b.type_name)]
    area: dict[int, int] = {}
    lk = side_model.lookup
    for i in ground + air:
        b = bl[i]
        if b.type_name not in bank.types:
            area[i] = 0
            continue
        key = bloon_state_key(bank.art, b.type_name, b.camo, b.regrow, getattr(b, "health", None))
        heading = lk.heading_deg(b.route, b.distance) if bank.rotates.get(b.type_name) else 0.0
        tps = bank.templates(b.type_name, heading)
        tp = next((t for t in tps if t.state == key), tps[0] if tps else None)
        if tp is None:
            area[i] = 0
            continue
        ys, xs = np.nonzero(tp.mask)
        ys = ys + int(round(b.y - tp.origin[1]))
        xs = xs + int(round(b.x - tp.origin[0]))
        ok = (ys >= 0) & (ys < H) & (xs >= 0) & (xs < W)
        owner[ys[ok], xs[ok]] = i
        area[i] = int(len(tp.mask.nonzero()[0]))
    hidden = side_model.occluded.copy()
    if side_model.extra_occluders is not None:
        hidden |= side_model.extra_occluders
    own = np.where(hidden, -1, owner).ravel()
    counts = np.bincount(own[own >= 0], minlength=len(bl))
    return {b.id: (float(counts[i]) / area[i] if area.get(i) else 0.0) for i, b in enumerate(bl)}
