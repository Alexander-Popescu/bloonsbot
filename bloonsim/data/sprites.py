"""[WS9][merge] Compatibility shim: the projectile default radius lives in ``bloonsim.data.sprite_sizes``.

The rule (ES §5.3a, CONFIRMED): ``Radius = 0.5 * SSpriteInfo+0x2c`` = ``ah_High / 4`` with ``ah`` the untrimmed
``InGame`` frame height (``SpriteInformation::GetSpriteInfo`` stores ``|(aw, ah) * scale|`` at +0x28 on its exit path
@0x1008eae87), else 5.0. The merge kept one table (``sprite_sizes.UNTRIMMED_HEIGHT_PX``); this module forwards."""

from __future__ import annotations

from typing import Any, Mapping

from bloonsim.data.sprite_sizes import DEFAULT_PROJECTILE_RADIUS as NO_SPRITE_RADIUS
from bloonsim.data.sprite_sizes import UNTRIMMED_HEIGHT_PX as INGAME_FRAME_HEIGHT_PX
from bloonsim.data.sprite_sizes import default_projectile_radius as _radius_of_graphic

__all__ = ["INGAME_FRAME_HEIGHT_PX", "NO_SPRITE_RADIUS", "default_projectile_radius"]


def default_projectile_radius(params: Mapping[str, Any]) -> float:
    """The ``Radius`` the factory gives a projectile task without one (``params`` = the task's own parameters)."""
    return _radius_of_graphic(params.get("GraphicName"))
