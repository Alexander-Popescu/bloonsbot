"""Scene JSON -> sprite names per button: the template sets of the Battles TV navigator.  [IO]

The client's UI buttons are small scenes under ``game_data/Assets/JSON/UILayout/<folder>/<button>.json``: a list of
actors, each one sprite of a texture atlas at a position (logical units, 2 texture px per unit), with a scale and a
``Shown`` flag (``Main Menu/battles_tv_button.json:14, 40, 62-79``). Every shown sprite of a button is a candidate
template for that button; the **key** sprite is the one that tells the button apart (the icon: ``battles_tv_icon``,
``play_icon``, ``back_icon``), the **body** the generic tab / round button it sits on (``large_button_tab_left``,
``round_button``), which is shared by many buttons and therefore never identifies one. Design:
``docs/live/BATTLES_TV_AUTORECORD_2026-10-25.md`` section 2 (D0).

User rule (2026-10-25): medals, badges, prestige or flag sprites are never part of any template set. They are
filtered here, at the root (:func:`is_forbidden`, :class:`TemplateRef` refuses them), so no detector, discovery or
picker built on this index can match one.

CLI (prints the index; read-only): ``python -m bloonsim.btv.templates_index [--folder "Main Menu"] [--json]``.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping

#: folders of ``UILayout`` the navigator's screens are built from (design 1b, section 2 D0); ``Notifications`` holds
#: the news panel's title banner (``notification_title``: ``news_title_banner_mid`` / ``_end``, state ``NEWS``)
DEFAULT_FOLDERS = ("Main Menu", "Battles TV", "Leaderboards", "In Game Pop Ups", "Notifications")

#: user rule 2026-10-25: never a template (substring of the sprite name, case-insensitive) ...
FORBIDDEN_WORDS = ("medal", "badge", "prestige", "flag")
#: ... nor anything from these atlases (the badge / flag sheets of ``UILayout/Leaderboards/*_prestige*.json``)
FORBIDDEN_ATLASES = ("reward_badges", "large_badges", "championship_flags")

#: decoration drawn on every button (hidden flash, shine overlay): never a template
DECORATION = frozenset({"yellow_button_flash", "button_tab_shine", "rectangular_button_flash",
                        "rectangular_button_shine", "upgrades_button_flash_streak", "upgrades_button_corner_flare",
                        "upgrades_button_glow"})
#: generic button bodies: shared by many buttons, so they locate a button but never identify one
BODIES = frozenset({"large_button_tab_left", "large_button_tab_right", "large_button_tab_championship",
                    "large_button_tab_right_championship", "button_tab_left", "button_tab_right", "button_tab",
                    "round_button", "round_button_greyed", "side_button", "leaderboard_long_button",
                    "rectangular_button", "rect_button", "rect_button_grey", "rect_button_pressed",
                    "rect_button_selected", "clans_rect_button"})

PX_PER_UNIT = 2.0  # texture px per logical unit (tools/extract_assets.py PX_PER_UNIT)


class ForbiddenTemplate(ValueError):
    """A medal / badge / prestige / flag sprite was asked for as a template (user rule 2026-10-25)."""


def is_forbidden(name: str, atlas: str | None = None) -> bool:
    """True for a sprite that may never be a template: medal, badge, prestige or flag art (by name or atlas)."""
    n = str(name).lower()
    if any(w in n for w in FORBIDDEN_WORDS):
        return True
    return atlas is not None and str(atlas).lower() in FORBIDDEN_ATLASES


@dataclass(frozen=True, slots=True)
class TemplateRef:
    """One template: an atlas sprite (``atlas/name``; ``atlas=None`` = the manifest's ``frame_index`` by name) or,
    with ``font`` set, a word rendered in that bitmap font (``name`` is then the text). ``sx, sy``: the actor scale
    of the scene the sprite is drawn with (``Battles TV/fast_forward_button.json`` draws ``round_button`` at 0.7).

    String form (JSON, logs): ``"in_game_hud/play_icon"``, ``"play_icon"``, ``"word:oetztype_24:Popular"``, with an
    optional ``"@0.7"`` or ``"@0.7x1"`` suffix for the scale."""

    name: str
    atlas: str | None = None
    font: str | None = None
    sx: float = 1.0
    sy: float = 1.0

    def __post_init__(self) -> None:
        if self.font is None and is_forbidden(self.name, self.atlas):
            raise ForbiddenTemplate(f"{self.key}: medal / badge / prestige / flag art is never a template "
                                    f"(user rule 2026-10-25)")

    @property
    def is_word(self) -> bool:
        return self.font is not None

    @property
    def key(self) -> str:
        if self.font is not None:
            base = f"word:{self.font}:{self.name}"
        else:
            base = f"{self.atlas}/{self.name}" if self.atlas else self.name
        if abs(self.sx - 1.0) > 1e-9 or abs(self.sy - 1.0) > 1e-9:
            base += f"@{self.sx:g}" if abs(self.sx - self.sy) < 1e-9 else f"@{self.sx:g}x{self.sy:g}"
        return base

    def __str__(self) -> str:
        return self.key

    @classmethod
    def parse(cls, s: "str | TemplateRef") -> "TemplateRef":
        if isinstance(s, TemplateRef):
            return s
        s = str(s)
        sx = sy = 1.0
        if s.startswith("word:"):
            _, font, text = s.split(":", 2)
            return cls(text, None, font)
        if "@" in s:
            s, sc = s.rsplit("@", 1)
            if "x" in sc:
                a, b = sc.split("x", 1)
                sx, sy = float(a), float(b)
            else:
                sx = sy = float(sc)
        atlas, _, name = s.rpartition("/")
        return cls(name, atlas or None, None, sx, sy)

    def to_json(self) -> str:
        return self.key


def word(text: str, font: str) -> TemplateRef:
    return TemplateRef(text, None, font)


@dataclass(frozen=True, slots=True)
class SceneSprite:
    """One actor of a scene: sprite ``name`` from ``atlas`` centred at ``(x, y)`` logical units from the scene's
    origin, scaled ``(sx, sy)``."""

    name: str
    atlas: str | None
    x: float
    y: float
    sx: float = 1.0
    sy: float = 1.0
    shown: bool = True
    flip: int = 0

    @property
    def ref(self) -> TemplateRef:
        return TemplateRef(self.name, self.atlas)

    @property
    def offset_px(self) -> tuple[float, float]:
        """Position in canonical (texture) px."""
        return self.x * PX_PER_UNIT, self.y * PX_PER_UNIT


@dataclass(frozen=True, slots=True)
class SceneButton:
    """A button scene: ``scene`` = ``"<folder>/<file stem>"``; ``sprites`` = every shown, allowed sprite;
    ``key`` = the identifying sprite (None when the scene has only a body, e.g. ``arena_button_left``);
    ``body`` = the button it sits on (None when there is none)."""

    scene: str
    sprites: tuple[SceneSprite, ...]
    key: SceneSprite | None
    body: SceneSprite | None

    @property
    def templates(self) -> tuple[str, ...]:
        """Sprite names, key first, then the rest in scene order (bodies last)."""
        out: list[str] = []
        for s in ([self.key] if self.key else []) + [s for s in self.sprites if s.name not in BODIES] + \
                 [s for s in self.sprites if s.name in BODIES]:
            if s.name not in out:
                out.append(s.name)
        return tuple(out)

    @property
    def key_ref(self) -> TemplateRef | None:
        """The template that finds this button: the key sprite, else the body (body-only scenes)."""
        s = self.key or self.body
        return None if s is None else s.ref

    def to_json(self) -> dict:
        def sj(s: SceneSprite | None):
            return None if s is None else {"name": s.name, "atlas": s.atlas, "x": s.x, "y": s.y, "sx": s.sx,
                                           "sy": s.sy}
        return {"scene": self.scene, "templates": list(self.templates), "key": sj(self.key), "body": sj(self.body),
                "atlases": sorted({s.atlas for s in self.sprites if s.atlas})}


def find_uilayout_root(explicit: str | os.PathLike[str] | None = None) -> Path | None:
    """``game_data/Assets/JSON/UILayout`` (``bloonsim.data.locate`` rules: argument, ``$BLOONSIM_GAME_DATA``, walk
    up from this package, which also works from ``wt/<branch>`` worktrees); None when absent."""
    if explicit is not None:
        p = Path(explicit)
        return p if p.is_dir() else None
    from bloonsim.data.locate import try_find_game_data_root

    root = try_find_game_data_root()
    if root is None:
        return None
    p = root / "UILayout"
    return p if p.is_dir() else None


def _f(v, i: int, default: float) -> float:
    try:
        return float(v[i])
    except (TypeError, IndexError, ValueError):
        return default


def load_scene(path: str | os.PathLike[str], *, _depth: int = 0) -> list[SceneSprite]:
    """Every actor sprite of a scene (shown or not), forbidden ones dropped. Compound actors (``type 2``, a nested
    scene file in the same folder) are expanded, positions added, up to 3 levels."""
    p = Path(path)
    d = json.loads(p.read_text(encoding="utf-8"))
    tex = {s.get("SpriteInfo"): s.get("Texture") for s in ((d.get("stageOptions") or {}).get("SpriteInfo") or [])}
    out: list[SceneSprite] = []
    for a in d.get("actors") or []:
        name = a.get("sprite")
        if not name:
            continue
        pos, sc = a.get("Position") or (0, 0), a.get("Scale") or (1, 1)
        x, y, sx, sy = _f(pos, 0, 0.0), _f(pos, 1, 0.0), _f(sc, 0, 1.0), _f(sc, 1, 1.0)
        shown = bool(a.get("Shown", True))
        if a.get("type") == 2 or str(name).endswith(".json"):
            sub = p.parent / str(name)
            if _depth < 3 and sub.is_file():
                for s in load_scene(sub, _depth=_depth + 1):
                    out.append(SceneSprite(s.name, s.atlas, x + s.x * sx, y + s.y * sy, s.sx * sx, s.sy * sy,
                                           s.shown and shown, s.flip))
            continue
        atlas = tex.get(name)
        if is_forbidden(name, atlas):
            continue
        out.append(SceneSprite(str(name), atlas, x, y, sx, sy, shown, int(a.get("Flip") or 0)))
    return out


def scene_button(scene: str, sprites: Iterable[SceneSprite]) -> SceneButton | None:
    shown = tuple(s for s in sprites if s.shown and s.name not in DECORATION)
    if not shown:
        return None
    body = next((s for s in shown if s.name in BODIES), None)
    key = next((s for s in shown if s.name not in BODIES), None)
    return SceneButton(scene, shown, key, body)


def build_index(root: str | os.PathLike[str] | None = None,
                folders: Iterable[str] = DEFAULT_FOLDERS) -> dict[str, SceneButton]:
    """``{"<folder>/<stem>": SceneButton}`` for every scene file of ``folders`` (``_``-prefixed animation parts
    skipped); scenes with nothing allowed left (the prestige / flag scenes) are absent. Empty without game data."""
    r = find_uilayout_root(root)
    out: dict[str, SceneButton] = {}
    if r is None:
        return out
    for folder in folders:
        d = r / folder
        if not d.is_dir():
            continue
        for p in sorted(d.glob("*.json")):
            if p.name.startswith("_") or is_forbidden(p.stem):  # e.g. prestige_header_image: prestige art
                continue
            try:
                b = scene_button(f"{folder}/{p.stem}", load_scene(p))
            except (OSError, ValueError):
                continue
            if b is not None:
                out[b.scene] = b
    return out


def button(scene: str, root: str | os.PathLike[str] | None = None) -> SceneButton | None:
    """One button by ``"<folder>/<stem>"`` (None when the file or the game data is absent)."""
    r = find_uilayout_root(root)
    if r is None:
        return None
    p = r / f"{scene}.json"
    if not p.is_file() or is_forbidden(p.stem):
        return None
    return scene_button(scene, load_scene(p))


def key_refs(scenes: Iterable[str], index: Mapping[str, SceneButton] | None = None,
             root: str | os.PathLike[str] | None = None) -> list[TemplateRef]:
    """The key template of each scene, de-duplicated, in order (scenes that are absent are skipped)."""
    out: list[TemplateRef] = []
    for sc in scenes:
        b = (index or {}).get(sc) if index is not None else button(sc, root)
        r = b.key_ref if b is not None else None
        if r is not None and r not in out:
            out.append(r)
    return out


def all_template_names(index: Mapping[str, SceneButton]) -> set[str]:
    return {s.name for b in index.values() for s in b.sprites}


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(prog="python -m bloonsim.btv.templates_index", description=__doc__.split("\n")[0])
    ap.add_argument("--folder", action="append", help="UILayout folder (repeatable); default: the navigator's")
    ap.add_argument("--root", help="UILayout directory (default: located like bloonsim.data)")
    ap.add_argument("--json", action="store_true", help="print JSON")
    a = ap.parse_args(argv)
    idx = build_index(a.root, a.folder or DEFAULT_FOLDERS)
    if not idx:
        print("no UILayout scenes found (game_data/ absent?)")
        return 1
    if a.json:
        print(json.dumps({k: v.to_json() for k, v in idx.items()}, indent=1))
    else:
        for k, v in idx.items():
            key = v.key_ref.key if v.key_ref else "-"
            print(f"{k}: key={key} templates={','.join(v.templates)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
