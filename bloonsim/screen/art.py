"""The game's own art as numpy arrays, for template matching.  [IO]

Reads the same ``assets_local/`` folder as ``bloonsim.ui.assets`` (extracted by ``tools/extract_assets.py``,
docs/simulator/assets.md), read-only. Every image is at 2 texture px per logical unit, which is also the
*canonical* resolution of the screen layer (``geometry.CANON_PX_PER_UNIT``).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from bloonsim.screen.imaging import load_png


@dataclass(frozen=True, slots=True)
class SpriteArt:
    rgba: np.ndarray  # HxWx4 uint8, 2 px per unit
    origin: tuple[float, float]  # px where logical (0, 0) lies


@dataclass(frozen=True, slots=True)
class Glyph:
    ch: str
    rgba: np.ndarray  # glyph cell (HxWx4)
    xoffset: int
    yoffset: int
    xadvance: int


@dataclass(frozen=True, slots=True)
class FontArt:
    name: str
    line_height: int
    base: int
    glyphs: dict[str, Glyph]


class Art:
    """Lazy, cached access to ``assets_local``. ``root=None`` locates it like the UI does."""

    def __init__(self, root: Path | str | None = None) -> None:
        if root is None:
            from bloonsim.ui.assets import find_textures_root

            root = find_textures_root()
        self.root = Path(root) if root is not None else None
        self._manifest: dict[str, Any] | None = None
        self._cache: dict[str, Any] = {}

    @property
    def available(self) -> bool:
        return bool(self.manifest)

    @property
    def manifest(self) -> dict[str, Any]:
        if self._manifest is None:
            m: dict[str, Any] = {}
            if self.root is not None and (self.root / "manifest.json").is_file():
                m = json.loads((self.root / "manifest.json").read_text(encoding="utf-8"))
            self._manifest = m
        return self._manifest

    def _png(self, rel: str | None, mode: str = "RGBA") -> np.ndarray | None:
        if not rel or self.root is None:
            return None
        key = f"png:{mode}:{rel}"
        if key not in self._cache:
            p = self.root / rel
            self._cache[key] = load_png(p, mode) if p.is_file() else None
        return self._cache[key]

    # ---- frames ----
    def frame(self, name: str) -> np.ndarray | None:
        """An atlas frame (RGBA) by name, e.g. ``"cash_icon"``."""
        ref = (self.manifest.get("frame_index") or {}).get(name)
        info = (self.manifest.get("frames") or {}).get(ref) if ref else None
        return self._png(info.get("file")) if info else None

    # ---- maps ----
    def map_side(self, map_name: str, side: str) -> np.ndarray | None:
        """The composed side background (all props layers), 480x640 RGB."""
        md = (self.manifest.get("maps") or {}).get(map_name) or {}
        sd = (md.get("sides") or {}).get(side) or {}
        return self._png(sd.get("background") or f"maps/{map_name}/{side}.png", "RGB")

    def map_layers(self, map_name: str, side: str) -> dict[int, np.ndarray]:
        md = (self.manifest.get("maps") or {}).get(map_name) or {}
        sd = (md.get("sides") or {}).get(side) or {}
        out = {}
        for k, rel in (sd.get("layers") or {}).items():
            img = self._png(rel)
            if img is not None:
                out[int(k)] = img
        return out

    def map_names(self) -> tuple[str, ...]:
        return tuple(sorted((self.manifest.get("maps") or {}).keys()))

    # ---- towers ----
    def tower_states(self, type_name: str) -> dict[str, str]:
        """``"<p1><p2>" -> scene`` (TowerSpriteUpgradeDefinitions); one entry ``"00"`` for single-state towers."""
        td = (self.manifest.get("towers") or {}).get(type_name) or {}
        sbu = dict(td.get("sprite_by_upgrade") or {})
        if not sbu and td.get("DefaultSprite"):
            sbu = {"00": str(td["DefaultSprite"]).removesuffix(".json")}
        return sbu

    def tower_types(self) -> tuple[str, ...]:
        return tuple(sorted((self.manifest.get("towers") or {}).keys()))

    def composite(self, scene_key: str) -> SpriteArt | None:
        c = (self.manifest.get("composites") or {}).get(scene_key)
        if not c:
            return None
        img = self._png(c.get("file"))
        if img is None:
            return None
        ox, oy = c.get("origin_px") or (img.shape[1] / 2, img.shape[0] / 2)
        return SpriteArt(img, (float(ox), float(oy)))

    def tower_scene(self, scene: str) -> SpriteArt | None:
        return self.composite(f"TowerSprites/{scene}.json")

    def tower_sprite(self, type_name: str, p1: int, p2: int) -> SpriteArt | None:
        states = self.tower_states(type_name)
        scene = states.get(f"{p1}{p2}") or states.get("00")
        return self.tower_scene(scene) if scene else None

    # ---- bloons ----
    def bloon_info(self, type_name: str) -> dict[str, Any]:
        return (self.manifest.get("bloons") or {}).get(type_name) or {}

    def bloon_types(self) -> tuple[str, ...]:
        return tuple((self.manifest.get("bloons") or {}).keys())

    def bloon_states(self, type_name: str) -> dict[str, SpriteArt]:
        out = {}
        for k, st in (self.bloon_info(type_name).get("states") or {}).items():
            img = self._png(st.get("file"))
            if img is not None:
                ox, oy = st.get("origin_px") or (img.shape[1] / 2, img.shape[0] / 2)
                out[k] = SpriteArt(img, (float(ox), float(oy)))
        return out

    def bloon_scale(self, type_name: str) -> float:
        return float(self.bloon_info(type_name).get("scale") or 1.0)

    # ---- fonts ----
    def font(self, name: str) -> FontArt | None:
        key = "font:" + name
        if key in self._cache:
            return self._cache[key]
        f = None
        if self.root is not None and (self.root / "fonts" / f"{name}.json").is_file():
            d = json.loads((self.root / "fonts" / f"{name}.json").read_text(encoding="utf-8"))
            page = self._png(d["pages"][0])
            if page is not None:
                glyphs = {}
                for k, g in d["chars"].items():
                    ch = chr(int(k))
                    cell = page[g["y"]:g["y"] + g["height"], g["x"]:g["x"] + g["width"]]
                    glyphs[ch] = Glyph(ch, cell, int(g["xoffset"]), int(g["yoffset"]), int(g["xadvance"]))
                f = FontArt(name, int(d.get("line_height", 20)), int(d.get("base", 16)), glyphs)
        self._cache[key] = f
        return f


_DEFAULT: Art | None = None


def default_art() -> Art:
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = Art()
    return _DEFAULT
