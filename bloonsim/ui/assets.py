"""Game art from ``assets_local/`` (extracted by ``tools/extract_assets.py``; see docs/simulator/assets.md).  [WS6]

The extractor already decoded the atlases, rendered every tower / bloon / projectile composite, built each map
side's background (plus per-layer images) and wrote ``assets_local/manifest.json``. This module only reads that
folder, read-only. It never touches the game install or ``game_data``.

Conventions (assets.md §1.4, §5):
* every texture is at 2 px per logical (map) unit, which is the UI's canvas scale, so sprites are drawn 1:1;
* a composite's logical (0,0) is at ``origin_px`` in its PNG; towers and bloons face up at angle 0 and positive
  angles turn clockwise on screen;
* bloon state = composed PNG per ``normal`` / ``camo`` / ``regrow`` / ``camo_regrow`` (+ ``_hp<threshold>`` for
  Ceramic, ``hp<threshold>`` for MOAB-class), drawn at the ``.bloon`` Scale.

Anything missing returns None, and the renderer falls back to vector shapes, so the UI always works.
pygame is imported lazily (inside methods) so that importing this module never needs it.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ENV_VAR = "BLOONSIM_ASSETS"
MANIFEST = "manifest.json"
#: Texture px per logical unit of every extracted image (assets.md §1.4). The UI canvas uses the same scale.
TEXTURE_PX_PER_UNIT = 2.0


@dataclass(frozen=True, slots=True)
class Sprite:
    surface: Any  # pygame.Surface
    origin: tuple[float, float]  # px in ``surface`` where logical (0,0) lies


def _load_surface(path: Path) -> Any:
    import pygame

    surf = pygame.image.load(str(path))
    if pygame.display.get_init() and pygame.display.get_surface() is not None:
        try:
            return surf.convert_alpha()
        except pygame.error:
            return surf
    return surf


class BitmapFont:
    """A BMFont page font from ``assets_local/fonts/<name>.json`` (Glyph Designer export, assets.md §1.3)."""

    def __init__(self, page: Any, chars: dict[int, dict[str, int]], line_height: int, base: int) -> None:
        self.page = page
        self.chars = chars
        self.line_height = line_height
        self.base = base
        self._cache: dict[tuple[str, tuple[int, int, int] | None], Any] = {}

    def _glyph(self, ch: str) -> dict[str, int] | None:
        g = self.chars.get(ord(ch))
        if g is None and ch == "_":
            g = self.chars.get(ord(" "))
        return g if g is not None else self.chars.get(ord("?"))

    def size(self, text: str) -> tuple[int, int]:
        w = 0
        last_right = 0
        h = self.line_height
        for ch in text:
            g = self._glyph(ch)
            if g is None:
                continue
            last_right = max(last_right, w + g["xoffset"] + g["width"])
            h = max(h, g["yoffset"] + g["height"])
            w += g["xadvance"]
        return max(w, last_right), h

    def render(self, text: str, color: tuple[int, int, int] | None = None) -> Any:
        key = (text, color)
        hit = self._cache.get(key)
        if hit is not None:
            return hit
        import pygame

        w, h = self.size(text)
        surf = pygame.Surface((max(1, w), max(1, h)), pygame.SRCALPHA)
        x = 0
        for ch in text:
            g = self._glyph(ch)
            if g is None:
                continue
            if g["width"] > 0 and g["height"] > 0:
                surf.blit(self.page, (x + g["xoffset"], g["yoffset"]), (g["x"], g["y"], g["width"], g["height"]))
            x += g["xadvance"]
        if color is not None:
            tint = pygame.Surface(surf.get_size(), pygame.SRCALPHA)
            tint.fill((*color, 255))
            surf.blit(tint, (0, 0), special_flags=pygame.BLEND_RGBA_MULT)
        if len(self._cache) > 2000:
            self._cache.clear()
        self._cache[key] = surf
        return surf


class SysFont:
    """Fallback when the bitmap fonts are absent: pygame's default font with a dark outline."""

    def __init__(self, size: int) -> None:
        import pygame

        if not pygame.font.get_init():
            pygame.font.init()
        self.font = pygame.font.Font(None, size)
        self.line_height = self.font.get_linesize()
        self._cache: dict[tuple[str, tuple[int, int, int] | None], Any] = {}

    def size(self, text: str) -> tuple[int, int]:
        w, h = self.font.size(text)
        return w + 2, h + 2

    def render(self, text: str, color: tuple[int, int, int] | None = None) -> Any:
        key = (text, color)
        hit = self._cache.get(key)
        if hit is not None:
            return hit
        import pygame

        fg = self.font.render(text, True, color or (255, 255, 255))
        bg = self.font.render(text, True, (20, 20, 20))
        surf = pygame.Surface((fg.get_width() + 2, fg.get_height() + 2), pygame.SRCALPHA)
        for dx, dy in ((0, 0), (2, 0), (0, 2), (2, 2), (1, 0), (0, 1), (2, 1), (1, 2)):
            surf.blit(bg, (dx, dy))
        surf.blit(fg, (1, 1))
        if len(self._cache) > 2000:
            self._cache.clear()
        self._cache[key] = surf
        return surf


@dataclass(slots=True)
class AssetStore:
    json_root: Path | None
    textures_root: Path | None  # assets_local/ or None (shape fallback)
    cache: dict[str, Any] = field(default_factory=dict)  # pygame Surfaces (never stored in sim state)
    _manifest: dict[str, Any] | None = None

    # ---- manifest / files ----
    @property
    def manifest(self) -> dict[str, Any]:
        if self._manifest is None:
            m: dict[str, Any] = {}
            if self.textures_root is not None:
                p = self.textures_root / MANIFEST
                if p.is_file():
                    try:
                        m = json.loads(p.read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        m = {}
            self._manifest = m
        return self._manifest

    @property
    def available(self) -> bool:
        return bool(self.manifest)

    def image(self, rel: str | None) -> Any:
        """A PNG under ``assets_local`` by relative path (cached), or None."""
        if not rel or self.textures_root is None:
            return None
        key = "img:" + rel
        if key in self.cache:
            return self.cache[key]
        p = self.textures_root / rel
        surf = None
        if p.is_file():
            try:
                surf = _load_surface(p)
            except Exception:  # noqa: BLE001 - a broken file falls back to shapes
                surf = None
        self.cache[key] = surf
        return surf

    def frame(self, name: str | None) -> Any:
        """An atlas frame by name (``frame_index``), e.g. ``"top_bar"`` or ``"icon_tower_boost"``."""
        if not name:
            return None
        m = self.manifest
        ref = (m.get("frame_index") or {}).get(name)
        if ref is None:
            return None
        info = (m.get("frames") or {}).get(ref)
        return self.image(info.get("file")) if info else None

    def composite(self, scene_key: str) -> Sprite | None:
        """A rendered scene, e.g. ``"TowerSprites/DartMonkey.json"``."""
        c = (self.manifest.get("composites") or {}).get(scene_key)
        if not c:
            return None
        surf = self.image(c.get("file"))
        if surf is None:
            return None
        ox, oy = c.get("origin_px") or (surf.get_width() / 2, surf.get_height() / 2)
        return Sprite(surf, (float(ox), float(oy)))

    # ---- maps ----
    def map_background(self, map_name: str, side: str) -> Any:
        md = (self.manifest.get("maps") or {}).get(map_name) or {}
        sd = (md.get("sides") or {}).get(side) or {}
        return self.image(sd.get("background") or f"maps/{map_name}/{side}.png")

    def map_layers(self, map_name: str, side: str) -> tuple[list[Any], list[Any], list[Any]] | None:
        """(ground, under-bloon, over-bloon) layer images, or None when the side is a single image.

        Layer meaning is partly inferred (assets.md §4.3): 0/1 ground; 2 bridges/tunnels (drawn under the bloons so
        bloons stay visible); 4 tunnel mouths/covers, 8 trees/canopies and 32 are drawn above bloons and towers.
        """
        md = (self.manifest.get("maps") or {}).get(map_name) or {}
        sd = (md.get("sides") or {}).get(side) or {}
        layers = sd.get("layers") or {}
        values = [int(v) for v in sd.get("layer_values") or ()]
        if not layers or any(str(v) not in layers for v in values):
            return None
        ground, under, over = [], [], []
        for v in sorted(int(k) for k in layers):
            img = self.image(layers[str(v)])
            if img is None:
                return None
            (ground if v <= 1 else under if v == 2 else over).append(img)
        return ground, under, over

    # ---- towers ----
    def tower_sprite(self, type_name: str, p1: int, p2: int) -> Sprite | None:
        """Via TowerSpriteUpgradeDefinitions UpgradeLevels["<p1><p2>"] (manifest ``composed_by_upgrade``)."""
        key = f"tower:{type_name}:{p1}{p2}"
        if key in self.cache:
            return self.cache[key]
        td = (self.manifest.get("towers") or {}).get(type_name) or {}
        scene = (td.get("sprite_by_upgrade") or {}).get(f"{p1}{p2}") or (td.get("sprite_by_upgrade") or {}).get("00")
        sprite = None
        if scene:
            sprite = self.composite(f"TowerSprites/{scene}.json")
        if sprite is None and td.get("DefaultSprite"):
            sprite = self.composite(f"TowerSprites/{td['DefaultSprite']}")
        self.cache[key] = sprite
        return sprite

    # ---- bloons ----
    def bloon_info(self, type_name: str) -> dict[str, Any]:
        return (self.manifest.get("bloons") or {}).get(type_name) or {}

    def bloon_scale(self, type_name: str) -> float:
        return float(self.bloon_info(type_name).get("scale") or 1.0)

    def bloon_radius(self, type_name: str) -> float | None:
        r = self.bloon_info(type_name).get("radius")
        return float(r) if r is not None else None

    def bloon_thresholds(self, type_name: str) -> list[float]:
        """Damage-band thresholds, highest first (``GraphicsAtDamageLevels`` / ``SpriteFilesAtDamageLevels``)."""
        bi = self.bloon_info(type_name)
        pairs = bi.get("SpriteFilesAtDamageLevels") or bi.get("graphics_at_damage_levels") or []
        out = sorted({float(p[1]) for p in pairs if isinstance(p, (list, tuple)) and len(p) >= 2}, reverse=True)
        return out

    def damage_stage(self, type_name: str, health: float | None) -> int:
        """0 = undamaged. The largest threshold <= (int)health, else the smallest (assets.md §3.2)."""
        th = self.bloon_thresholds(type_name)
        if not th or health is None:
            return 0
        h = int(health)
        for i, t in enumerate(th):
            if t <= h:
                return i
        return len(th) - 1

    def bloon_sprite(self, type_name: str, camo: bool, regrow: bool, damage_stage: int = 0) -> Sprite | None:
        key = f"bloon:{type_name}:{int(camo)}{int(regrow)}:{damage_stage}"
        if key in self.cache:
            return self.cache[key]
        bi = self.bloon_info(type_name)
        states = bi.get("states") or {}
        variant = "camo_regrow" if camo and regrow else "camo" if camo else "regrow" if regrow else "normal"
        th = self.bloon_thresholds(type_name)
        cands: list[str] = []
        if th:
            t = th[max(0, min(damage_stage, len(th) - 1))]
            ts = str(int(t)) if float(t).is_integer() else str(t)
            cands += [f"{variant}_hp{ts}", f"hp{ts}", f"normal_hp{ts}"]
        cands += [variant, "normal"]
        sprite = None
        for c in cands:
            st = states.get(c)
            if st:
                surf = self.image(st.get("file"))
                if surf is not None:
                    ox, oy = st.get("origin_px") or (surf.get_width() / 2, surf.get_height() / 2)
                    sprite = Sprite(surf, (float(ox), float(oy)))
                    break
        self.cache[key] = sprite
        return sprite

    # ---- fonts ----
    def font(self, name: str, fallback_size: int = 22) -> Any:
        key = "font:" + name
        if key in self.cache:
            return self.cache[key]
        f: Any = None
        if self.textures_root is not None:
            p = self.textures_root / "fonts" / f"{name}.json"
            if p.is_file():
                try:
                    d = json.loads(p.read_text(encoding="utf-8"))
                    page = self.image(d["pages"][0])
                    if page is not None:
                        chars = {int(k): v for k, v in d["chars"].items()}
                        f = BitmapFont(page, chars, int(d.get("line_height", 20)), int(d.get("base", 16)))
                except (OSError, ValueError, KeyError, IndexError):
                    f = None
        if f is None:
            f = SysFont(fallback_size)
        self.cache[key] = f
        return f


def find_textures_root() -> Path | None:
    """``$BLOONSIM_ASSETS``, else the first ``assets_local/`` with a manifest above this package (works from
    worktrees under ``<main checkout>/.claude/worktrees/``, since ``assets_local/`` is git-ignored)."""
    env = os.environ.get(ENV_VAR)
    if env:
        p = Path(env).expanduser()
        return p if (p / MANIFEST).is_file() else None
    for parent in Path(__file__).resolve().parents:
        cand = parent / "assets_local"
        if (cand / MANIFEST).is_file():
            return cand
    return None


def make_asset_store(json_root: Path | None = None, textures_root: Path | None | bool = True) -> AssetStore:
    """``textures_root=True`` = locate; ``None``/``False`` = shapes only."""
    if textures_root is True:
        tr = find_textures_root()
    elif textures_root is False:
        tr = None
    else:
        tr = textures_root
    return AssetStore(json_root=json_root, textures_root=tr)
