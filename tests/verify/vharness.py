"""Measurement harness for the per-tower verification tests.  [VERIFY]

The real ``GameData`` (real towers, weapons, upgrades, bloons) driven by the WS3 tick driver (``tests/ws3/ws3_fakes``):
TASKS -> TOWERS -> CLEAN_TARGETS with the real engine; bloons are moved by a fixed velocity on a straight vertical
track and a bloon marked popped disappears at the start of the next tick (no children). That isolates one tower's
weapon behaviour: shot timing, projectile count and angles, reach, pierce, damage.

Use ``patch_engine(monkeypatch)`` (or :func:`patched` in scratch scripts) for the fake ``mark_damage`` and routes.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ws3"))

import ws3_fakes as F  # noqa: E402

from bloonsim.data.upgrades import ResolutionPolicy  # noqa: E402
from bloonsim.engine import towers as T  # noqa: E402
from bloonsim.unknowns import UnknownsConfig  # noqa: E402


class GDProxy:
    """The real GameData with a fake map (a vertical path strip at x=120)."""

    def __init__(self, gd: Any) -> None:
        self._gd = gd
        self._fake_map = F.fake_track_map()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._gd, name)

    def map(self, name: str) -> Any:
        return self._fake_map


def patch_engine(mp: Any) -> None:
    from bloonsim.engine import bloons, paths

    mp.setattr(bloons, "mark_damage", F.fake_mark_damage)
    mp.setattr(paths, "side_routes", lambda gd, m, s, bit, **kw: F.fake_routes(10000.0))


class patched:
    """Context manager doing :func:`patch_engine` without pytest."""

    def __enter__(self) -> "patched":
        from bloonsim.engine import bloons, paths

        self._saved = (bloons.mark_damage, paths.side_routes)
        bloons.mark_damage = F.fake_mark_damage
        paths.side_routes = lambda gd, m, s, bit, **kw: F.fake_routes(10000.0)
        return self

    def __exit__(self, *a: Any) -> None:
        from bloonsim.engine import bloons, paths

        bloons.mark_damage, paths.side_routes = self._saved


class VSim(F.Sim):
    def __init__(self, gd: Any, unknowns: UnknownsConfig | None = None) -> None:
        super().__init__(GDProxy(gd), F.make_state(unknowns))
        self.fire_log: list[tuple[int, int, Any]] = []  # (tick, tower id, projectile)
        self._seen: set[int] = set()
        self.spawn_state: dict[int, tuple[float, float, float, int]] = {}  # id -> (x, y, heading, pierce) at fire

    def place(self, tower: str, x: float, y: float, seq: tuple[int, ...] = (), targeting: str | None = None) -> Any:
        tw = T.create_tower(self.side, self.gd, self.ctx(), tower, x, y, owner=0, price_paid=0.0)
        for p in seq:
            T.apply_upgrade(self.side, self.gd, self.ctx(), tw, p, 0.0)
        if targeting:
            tw.targeting = targeting
        return tw

    def bloon(self, kind: str, x: float, y: float, vx: float = 0.0, vy: float = 0.0, health: float | None = None,
              camo: bool = False, distance: float = 0.0) -> int:
        bid = F.add_bloon(self.side, self.gd, kind, x, y, ms=self.ms, health=health, camo=camo, distance=distance)
        if vx or vy:
            self.velocity[bid] = (vx, vy)
        return bid

    def step(self, n: int = 1) -> None:
        for _ in range(n):
            super().step(1)
            for p in self.projectiles():
                if p.id not in self._seen:
                    self._seen.add(p.id)
                    self.fire_log.append((self.ms.tick, p.owner_tower, p))
                    self.spawn_state[p.id] = (p.x, p.y, p.heading, p.pierce_left)

    def new_projectiles(self, tick: int) -> list[Any]:
        return [p for t, _, p in self.fire_log if t == tick]

    def fire_ticks(self) -> list[int]:
        return sorted({t for t, _, _ in self.fire_log})

    def health(self, bid: int) -> float:
        b = self.side.bloons
        return float(b.health[b.id.tolist().index(bid)])


def volley(make: Any, tower: str, seq: tuple[int, ...] = (), target: tuple[float, float] = (60.0, 0.0),
           kind: str = "Red", steps: int = 400, health: float = 1000.0) -> tuple[Any, list[int], list[Any]]:
    """Tower at (100,160), one stationary (unpoppable) bloon at offset ``target``: (sim, fire ticks, first volley)."""
    s = make()
    s.place(tower, 100.0, 160.0, seq)
    s.bloon(kind, 100.0 + target[0], 160.0 + target[1], health=health)
    s.step(steps)
    ticks = s.fire_ticks()
    return s, ticks, (s.new_projectiles(ticks[0]) if ticks else [])


def intervals(ticks: list[int]) -> set[int]:
    return {b - a for a, b in zip(ticks, ticks[1:])}


def stream_pops(make: Any, tower: str, seq: tuple[int, ...] = (), kind: str = "Red", every: int = 6,
                ticks: int = 1800, tx: float = 90.0) -> int:
    """Pops by one tower at (tx,160) on a dense vertical stream (x=120, 70 u/s, one bloon every ``every`` ticks)."""
    s = make()
    s.place(tower, tx, 160.0, seq)
    for t in range(ticks):
        if t % every == 0:
            s.bloon(kind, 120.0, 0.0, vy=70.0)
        s.step()
    return len(s.popped_at)


def expected_interval(cd: float, fd: float) -> int:
    """Ticks between shots from the data alone (ES 6.1, CWeapon::Process @0x10036cfd8): a float32 timer += dt per
    tick; cooldown ends when CD - timer <= 0, the wind-up fires when timer >= FD; each phase takes >= 1 tick."""
    import numpy as np

    f = np.float32
    dt = f(1.0 / 60.0)
    n = 0
    t = f(0.0)
    while True:
        t = f(t + dt)
        n += 1
        if f(f(cd) - t) <= 0.0:
            break
    m = 0
    t = f(0.0)
    while True:
        t = f(t + dt)
        m += 1
        if t >= f(fd):
            break
    return n + m


def weapon_interval(gd: Any, tower: str, seq: tuple[int, ...] = (), slot: int = 0) -> int:
    w = gd.resolved(tower, seq, policy()).weapons[slot]
    return expected_interval(float(w.params.get("CooldownTime", 0.0)), float(w.params.get("FireDelayTime", 0.0)))


def heading_deg(p: Any) -> float:
    """Sim heading in degrees, 0 = up, clockwise, in [0, 360)."""
    return math.degrees(p.heading) % 360.0


def policy() -> ResolutionPolicy:
    return ResolutionPolicy.from_unknowns(UnknownsConfig())
