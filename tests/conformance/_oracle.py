"""Independent reference computations for the conformance suite.  [WS8]

Nothing here is imported by ``bloonsim``. These are small, separately written re-derivations of what the
simulator must produce, so that the suite can check the simulator against the *model* (ES + research), not
against itself:

* a lenient JSON reader for the raw game files (comments, trailing commas; strings respected), used to read the
  data directly and cross-check both research numbers and the WS1 data layer;
* float32 tick arithmetic (the engine accumulates ``dt = 0.016666668f``; ES §1.1, §10);
* the weapon state machine of ES §6.1, the wave timer of ES §8.3 / rounds.md §2, the PowerUseTracker of ES §9.1;
* the freeplay round generator of rounds.md §6 (ES §7.2 round RNG).

All float arithmetic that the engine does in float32 is rounded after every operation with ``bloonsim.f32.f32``.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator

from bloonsim.constants import DT, MINSTD_MODULUS, MINSTD_MULTIPLIER
from bloonsim.f32 import f32

# ---------------------------------------------------------------------------------------------------------------
# Lenient JSON (independent of bloonsim.data.jsonc)
# ---------------------------------------------------------------------------------------------------------------


def strip_lenient(text: str) -> str:
    """Remove ``//`` and ``/* */`` comments and trailing commas outside string literals."""
    out: list[str] = []
    i, n = 0, len(text)
    in_str = False
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if c == '"':
                in_str = False
            i += 1
            continue
        if c == '"':
            in_str = True
            out.append(c)
            i += 1
        elif c == "/" and i + 1 < n and text[i + 1] == "/":
            while i < n and text[i] not in "\r\n":
                i += 1
        elif c == "/" and i + 1 < n and text[i + 1] == "*":
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
        else:
            out.append(c)
            i += 1
    s = "".join(out)
    # trailing commas: a comma followed only by whitespace before a closing bracket (outside strings)
    res: list[str] = []
    in_str = False
    k = 0
    while k < len(s):
        c = s[k]
        if in_str:
            res.append(c)
            if c == "\\" and k + 1 < len(s):
                res.append(s[k + 1])
                k += 2
                continue
            if c == '"':
                in_str = False
            k += 1
            continue
        if c == '"':
            in_str = True
            res.append(c)
        elif c == ",":
            j = k + 1
            while j < len(s) and s[j] in " \t\r\n":
                j += 1
            if j < len(s) and s[j] in "}]":
                k += 1
                continue
            res.append(c)
        else:
            res.append(c)
        k += 1
    return "".join(res)


def loads(text: str) -> Any:
    if text.startswith("﻿"):
        text = text[1:]
    return json.loads(strip_lenient(text))


def load(path: str | Path) -> Any:
    return loads(Path(path).read_text(encoding="utf-8-sig", errors="strict"))


def iter_json_files(root: Path) -> Iterator[Path]:
    """Every file under ``root`` whose first non-blank character is ``{`` or ``[`` (the JSON-format files).

    ``.mask`` files (binary RLE) and other binaries are skipped by that test."""
    for p in sorted(root.rglob("*")):
        if not p.is_file() or p.suffix in {".mask", ".dat", ".png", ".jet", ".pvr", ".ogg", ".wav", ".mp3"}:
            continue
        try:
            head = p.read_bytes()[:4096]
        except OSError:
            continue
        if head.startswith(b"\xef\xbb\xbf"):
            head = head[3:]
        stripped = head.lstrip()
        if stripped[:1] in (b"{", b"["):
            yield p


def find_values(node: Any, key: str) -> list[Any]:
    """All values of ``key`` anywhere inside a JSON tree (depth-first, document order)."""
    found: list[Any] = []
    if isinstance(node, dict):
        for k, v in node.items():
            if k == key:
                found.append(v)
            found.extend(find_values(v, key))
    elif isinstance(node, list):
        for v in node:
            found.extend(find_values(v, key))
    return found


def task_types(node: Any) -> set[str]:
    """Every task ``Type`` used inside a weapon tree (``Tasks`` lists, recursively)."""
    out: set[str] = set()
    if isinstance(node, dict):
        if isinstance(node.get("Tasks"), list):
            for t in node["Tasks"]:
                if isinstance(t, dict) and isinstance(t.get("Type"), str):
                    out.add(t["Type"])
        for v in node.values():
            out |= task_types(v)
    elif isinstance(node, list):
        for v in node:
            out |= task_types(v)
    return out


# ---------------------------------------------------------------------------------------------------------------
# float32 time (ES §1.1, §10)
# ---------------------------------------------------------------------------------------------------------------


def ticks_until(threshold: float, start: float = 0.0) -> int:
    """Number of float32 ``+= dt`` steps until ``t >= threshold`` (the ``elapsed >= threshold`` tests)."""
    t, n = f32(start), 0
    thr = f32(threshold)
    while not t >= thr:
        t, n = f32(t + DT), n + 1
    return n


def ticks_until_remaining_le_zero(duration: float) -> int:
    """Steps until ``f32(duration - timer) <= 0`` (the cooldown test ``CD' - timer <= 0``; ES §6.1)."""
    t, n = 0.0, 0
    d = f32(duration)
    while not f32(d - t) <= 0.0:
        t, n = f32(t + DT), n + 1
    return n


def weapon_interval_ticks(cooldown: float, fire_delay: float) -> tuple[int, int]:
    """(cooldown ticks, wind-up ticks) of the ES §6.1 state machine with the timer reset on every transition.

    Each phase lasts at least one tick (the transition happens on a tick in which the timer was incremented)."""
    cd = max(1, ticks_until_remaining_le_zero(cooldown))
    fd = max(1, ticks_until(fire_delay))
    return cd, fd


def boosted(x: float, mult: float = 0.55556) -> float:
    """Tower Boost modifier pair ``[0.55556, 0]`` applied as ``x*a + b`` in float32 (ES §6.2, §9.2)."""
    return f32(f32(f32(x) * f32(mult)) + f32(0.0))


@dataclass
class RefWeapon:
    """ES §6.1 weapon state machine with per-tick re-evaluated CD'/FD' (Tower Boost shortens running cooldowns)."""

    phase: int = 2  # 0 wind-up, 1 cooldown, 2 idle
    timer: float = 0.0

    def step(self, has_target: bool, cd: float, fd: float) -> bool:
        """One tick; returns True if the weapon fired in this tick."""
        fired = False
        if self.phase == 0:
            self.timer = f32(self.timer + DT)
            if self.timer >= f32(fd):
                fired = True
                self.phase, self.timer = 1, 0.0
        elif self.phase == 1:
            self.timer = f32(self.timer + DT)
            if f32(f32(cd) - self.timer) <= 0.0:
                self.phase, self.timer = (0, 0.0) if has_target else (2, 0.0)
        elif self.phase == 2:
            if has_target:
                self.phase, self.timer = 0, 0.0
        return fired


def ref_fire_ticks(n_ticks: int, cd_at: Callable[[int], float], fd_at: Callable[[int], float],
                   target_from: int = 0) -> list[int]:
    """Fire ticks of one weapon (tick indices 0..n-1) that starts IDLE and sees a target from ``target_from`` on."""
    w = RefWeapon()
    out = []
    for t in range(n_ticks):
        if w.step(t >= target_from, cd_at(t), fd_at(t)):
            out.append(t)
    return out


def wave_spawn_offsets(count: int, interval: float, start_timer: float = 0.0,
                       interval_mult: float = 1.0) -> list[int]:
    """1-based tick offsets (number of ``timer += dt`` steps) at which a ``CBloonWave`` spawns its bloons.

    ``CBloonWave::Process`` (ES §8.3): ``timer += dt``; if ``timer >= interval*mult``: spawn ONE, ``timer -= ...``."""
    t = f32(start_timer)
    thr = f32(f32(interval) * f32(interval_mult))
    out: list[int] = []
    n = 0
    while len(out) < count:
        n += 1
        t = f32(t + DT)
        if t >= thr:
            out.append(n)
            t = f32(t - thr)
        if n > 10_000_000:  # pragma: no cover - guard
            raise RuntimeError("wave never finishes")
    return out


def sent_wave_offsets(quantity: int, interval: float) -> list[int]:
    """Sent wave: duration = Quantity*Interval, interval = duration/Quantity, timer starts at -Interval (ES §8.3)."""
    duration = f32(f32(float(quantity)) * f32(interval))
    per = f32(duration / f32(float(quantity)))
    return wave_spawn_offsets(quantity, per, start_timer=f32(-f32(interval)))


def natural_wave_offsets(count: int, start_raw: float, duration_raw: float, time_mul: float,
                         gap_mul: float = 1.0) -> list[int]:
    """Natural wave (rounds.md §2): effStart = StartTime*TimeMul; effDuration = max'(Duration)*TimeMul*GapMul;
    interval = effDuration/Count; timer starts at -effStart."""
    eff_start = f32(f32(start_raw) * f32(time_mul))
    d = f32(duration_raw) if f32(duration_raw) > f32(0.1) else f32(0.1)
    eff_dur = f32(f32(d * f32(time_mul)) * f32(gap_mul))
    per = f32(eff_dur / f32(float(count)))
    return wave_spawn_offsets(count, per, start_timer=f32(-eff_start))


def tracker_ready_tick(max_cooldown: float, initial_fraction: float = 0.5) -> int:
    """First tick index whose APPLY_ACTIONS sees the tracker ready: ``Update`` runs once per tick (PROFILE)."""
    return ticks_until(f32(max_cooldown), f32(f32(max_cooldown) * f32(initial_fraction)))


# ---------------------------------------------------------------------------------------------------------------
# Bloon speed / health (ES §3.1, research/bloons.md §2, §4)
# ---------------------------------------------------------------------------------------------------------------


def bloon_speed(base: float, mult: float, speed_modifier: float, r: int, speed_round: int = 31,
                per_round: float = 0.2) -> float:
    factor = f32(max(1.0, f32(1.0 + f32(f32(float(r - speed_round)) * f32(per_round)))))
    return f32(f32(base) * f32(f32(mult) + f32(factor * f32(speed_modifier))))


def late_speed_factor(r: int) -> float:
    return max(1.0, (r - 85) / 115 * 6.6)


def moab_health(hp: float, r: int, start_round: int = 31, per_round: float = 0.4) -> float:
    if r - start_round > 0:
        return hp * (1 + (r - start_round) * per_round)
    return hp


# ---------------------------------------------------------------------------------------------------------------
# Freeplay generator (research/rounds.md §6; CRoundFactory::ConstructFreeplayRound)
# ---------------------------------------------------------------------------------------------------------------

FREEPLAY_WEIGHTS = (("Rainbow", 11.0, 2.27272), ("Ceramic", 15.0, 1.66666), ("MOAB", 30.0, 0.83333),
                    ("BFB", 45.0, 0.55555))


def freeplay_weights(x: int) -> dict[str, int]:
    w = {name: max(0, int(f32(f32(a - x) * f32(b)))) for name, a, b in FREEPLAY_WEIGHTS}
    w["ZOMG"] = max(0, 100 - sum(w.values()))
    return w


def freeplay_group_count(r: int) -> int:
    x = r - 43
    return int(x * 0.2 + 3.0)


def freeplay_round(r: int, state: int) -> list[tuple[str, int, float]]:
    """(type, count, raw interval) per group, drawing type then count from a MINSTD state (rounds.md §6)."""
    x = r - 43
    w = freeplay_weights(x)

    def nxt() -> int:
        nonlocal state
        state = (state * MINSTD_MULTIPLIER) % MINSTD_MODULUS
        return state

    out = []
    for _ in range(freeplay_group_count(r)):
        roll = nxt() % 100
        acc = 0
        kind = "ZOMG"
        for name in ("Rainbow", "Ceramic", "MOAB", "BFB"):
            acc += w[name]
            if roll < acc:
                kind = name
                break
        if kind == "Rainbow":
            count, interval = 4 * x + 40, 0.15 - 0.02 * x
        elif kind == "Ceramic":
            count, interval = 3 * x + 20, 0.3 - 0.02 * x
        elif kind == "MOAB":
            count, interval = 3 + (nxt() & 3), 1.3 - 0.01 * x
        elif kind == "BFB":
            count, interval = 1 + (nxt() & 1), 5.0 - 0.02 * x
        else:
            count, interval = 1, 0.8
        out.append((kind, count, interval))
    return out


def euclid(points: list[tuple[float, float]] | tuple[tuple[float, float], ...]) -> float:
    return sum(math.dist(points[i], points[i + 1]) for i in range(len(points) - 1))
