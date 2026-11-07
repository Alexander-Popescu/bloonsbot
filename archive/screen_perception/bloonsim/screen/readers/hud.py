"""HUD reader: numbers, the upgrade panel, power buttons, send-menu cells and modifier toggles.  [IO]

Everything is driven by a ``ResolvedLayout`` (canonical rects). Numbers use the font OCR (``readers.text``);
widget states use simple, explainable image statistics:

* upgrade tiers: the green "pip" cells (``upgrade_path_green_cell``) under each path button, counted by colour;
* power buttons: greyed (``*_greyed`` art: low saturation) vs live, and the cooldown overlay height;
* send cells: the cell's box colour (live / unaffordable / locked) at a probe point away from text and sprites;
* camo / regrow toggles: closer to the ``bloon_type_toggle`` art or to ``bloon_type_bg``.

Values the layout does not describe are reported as ``None`` (unknown), never guessed.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from bloonsim.screen.art import Art, default_art
from bloonsim.screen.imaging import crop, rgb_to_hsv
from bloonsim.screen.layout import ResolvedLayout
from bloonsim.screen.readers.text import TextReader, parse_int, parse_signed


@dataclass(frozen=True, slots=True)
class NumberRead:
    value: int | None
    text: str
    score: float


@dataclass(frozen=True, slots=True)
class UpgradePanelRead:
    open: bool
    tiers: tuple[int, int] | None  # (p1, p2) from the pips
    tiers_text: tuple[int, int] | None  # from a "p1/p2" label when the layout has one
    sell_value: int | None
    targeting: str | None


@dataclass(frozen=True, slots=True)
class PowerRead:
    index: int
    enabled: bool | None  # live art (not greyed)
    cooldown_frac: float | None  # 0 = ready ... 1 = just used (overlay height)
    uses_left: int | None


@dataclass(frozen=True, slots=True)
class SendCellRead:
    bloonset: str
    state: str | None  # "live" | "unaffordable" | "locked"


@dataclass(frozen=True, slots=True)
class HudRead:
    numbers: dict[str, NumberRead]
    upgrade: UpgradePanelRead | None
    powers: tuple[PowerRead, ...]
    sends: tuple[SendCellRead, ...]
    toggles: dict[str, bool | None]


def _mean_rgb(img: np.ndarray, rect) -> np.ndarray:
    c = crop(img, rect)
    if c.size == 0:
        return np.zeros(3)
    return c.reshape(-1, 3).astype(np.float32).mean(axis=0)


@dataclass
class HudReader:
    layout: ResolvedLayout
    text: TextReader = field(default_factory=TextReader)
    art: Art = field(default_factory=default_art)
    _toggle_ref: dict[str, np.ndarray] = field(default_factory=dict)

    # ---- numbers ----
    def number(self, canon: np.ndarray, key: str) -> NumberRead | None:
        t = self.layout.text(key)
        if t is None:
            return None
        spec, rect = t
        roi = crop(canon, rect)
        r = self.text.read(roi, spec.font, spec.size, spec.charset)
        if spec.parse == "round":
            digits = "".join(ch for ch in r.text if ch.isdigit())
            v = int(digits) if digits else None
        elif spec.parse == "signed":
            v = parse_signed(r.text)
        else:
            v = parse_int(r.text)
        return NumberRead(v, r.text, r.score)

    def numbers(self, canon: np.ndarray, keys=("cash", "lives", "income", "round")) -> dict[str, NumberRead]:
        out = {}
        for k in keys:
            n = self.number(canon, k)
            if n is not None:
                out[k] = n
        return out

    def word(self, canon: np.ndarray, key: str) -> tuple[str | None, float]:
        t = self.layout.text(key)
        if t is None:
            return None, 0.0
        spec, rect = t
        return self.text.match_word(crop(canon, rect), spec.font, spec.size, spec.words)

    # ---- upgrade panel ----
    def upgrade_panel(self, canon: np.ndarray) -> UpgradePanelRead | None:
        lay = self.layout.layout
        if not lay.upgrade_cells:
            return None
        probe_key, probe_word = lay.upgrade_closed_probe
        # "a|b", "x|y": alternative probes (the tablet HUD: practice's Income Boost title, the arena's camo label)
        for key, word in zip(probe_key.split("|"), probe_word.split("|")):
            if key and self.word(canon, key)[0] == word:
                return UpgradePanelRead(False, None, None, None, None)
        tiers = []
        for path in (0, 1):
            n = 0
            for rect in self.layout.cells(path):
                r, g, b = _mean_rgb(canon, (rect[0] + 2, rect[1] + 2, rect[2] - 4, rect[3] - 4))
                if g > 120 and g > r + 30 and g > b + 30:
                    n += 1
            tiers.append(n)
        tiers_text = None
        tt = self.layout.text("upgrade_tiers")
        if tt is not None:
            spec, rect = tt
            r = self.text.read(crop(canon, rect), spec.font, spec.size, spec.charset)
            parts = r.text.split("/")
            if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                tiers_text = (int(parts[0]), int(parts[1]))
        sv = self.number(canon, "sell_value")
        tgt, _ = self.word(canon, "targeting")
        return UpgradePanelRead(True, (tiers[0], tiers[1]), tiers_text, sv.value if sv else None, tgt)

    # ---- powers ----
    def powers(self, canon: np.ndarray, n: int = 3) -> tuple[PowerRead, ...]:
        out = []
        for i in range(n):
            face = self.layout.power_face(i)
            if face is None:
                continue
            c = crop(canon, face)
            if c.size == 0:
                continue
            hsv = rgb_to_hsv(c)
            sat = float(hsv[..., 1].mean())
            # cooldown overlay (layout option ``power_overlay_redness``: a translucent red box rising from the
            # bottom): rows whose mean red excess is above the threshold, counted from the bottom
            thr = self.layout.layout.options.get("power_overlay_redness")
            frac: float | None = None
            if thr is not None:
                f = c.astype(np.float32)
                redness = (f[..., 0] - 0.5 * (f[..., 1] + f[..., 2])).mean(axis=1)
                rows = redness > float(thr)
                k = len(rows)
                j = k - 1
                while j >= 0 and rows[j]:
                    j -= 1
                frac = (k - 1 - j) / float(k)
                if frac < 0.12:  # the button art's own rim
                    frac = 0.0
            uses = self.number(canon, f"power_uses:{i}")
            live = sat > 0.25 and not (frac or 0.0) > 0.0
            out.append(PowerRead(i, live, frac, uses.value if uses else None))
        return tuple(out)

    # ---- sends ----
    def send_cells(self, canon: np.ndarray, names) -> tuple[SendCellRead, ...]:
        out = []
        for name in names:
            r = self.layout.button(f"send:{name}")
            if r is None:
                continue
            x, y, w, h = r
            rgb = _mean_rgb(canon, (x + 10, y + h - 9, 6, 4))
            rr, gg, bb = rgb
            if bb > 110 and bb - rr > 60:
                st = "live"
            elif max(rgb) < 58:  # padlock box ~(40, 43, 50); unaffordable (greyed) ~(67, 72, 83)
                st = "locked"
            else:
                st = "unaffordable"
            out.append(SendCellRead(name, st))
        return tuple(out)

    # ---- toggles ----
    def toggles(self, canon: np.ndarray) -> dict[str, bool | None]:
        """Camo / regrow modifier toggles. Layout option ``toggle_label``: [dx, dy, w, h] of the toggle's label
        relative to the button; the label is drawn green when the toggle is on (bloonsim UI)."""
        lay = self.layout.layout
        probe = lay.options.get("toggle_label")
        out: dict[str, bool | None] = {}
        for key in ("camo", "regrow"):
            r = self.layout.button(f"toggle:{key}")
            if r is None or not probe:
                out[key] = None
                continue
            c = crop(canon, (r[0] + probe[0], r[1] + probe[1], probe[2], probe[3])).astype(np.int32)
            green = (c[..., 1] > 150) & (c[..., 1] > c[..., 0] + 50) & (c[..., 1] > c[..., 2] + 50)
            grey = (np.abs(c[..., 0] - c[..., 1]) < 20) & (np.abs(c[..., 1] - c[..., 2]) < 20) & (c[..., 1] > 140)
            out[key] = bool(green.sum() > grey.sum()) if (green.sum() + grey.sum()) > 4 else None
        return out

    def read(self, canon: np.ndarray, send_names=()) -> HudRead:
        return HudRead(self.numbers(canon), self.upgrade_panel(canon), self.powers(canon),
                       self.send_cells(canon, send_names), self.toggles(canon))
