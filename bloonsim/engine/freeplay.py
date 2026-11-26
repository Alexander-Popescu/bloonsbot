"""Rounds 44+ (CRoundFactory::ConstructFreeplayRound @0x100093680).  [WS2]

Research: research/rounds.md §6. Let ``x = r - FREEPLAY_BASE_ROUND``. The round has ``int(x*0.2 + 3.0)`` groups.
Groups are laid back to back: raw start = sum of the previous ``count*interval``. Each group's type is drawn
with ``roll = rng() % 100`` against cumulative weights (Rainbow, Ceramic, MOAB, BFB, else ZOMG; weight =
``int((A - x) * B)`` clamped >= 0). Count and interval follow ``constants.FREEPLAY_*``. MOAB and BFB counts use
``rng() & 3`` / ``rng() & 1``. Draw order inside one group: type (GenerateBloonType), then count (GetBloonCount),
as the call order in ConstructFreeplayRound suggests; WS2 verifies it against rounds.md §6.
The generator is the round RNG (MINSTD), seeded from the host's round seed carried by ``SHostStartingARound``.
Both clients seed both fields' round factories with it, so both fields get the same round (ES §7.2).
Camo/regen are never set. Time multipliers apply as for file rounds. A non-positive interval means one bloon per
tick (at most one spawn per wave per tick). Natural bloons in these rounds get the Freeplay status (Ceramic HP 38,
single child; ES §3.6).

WS2 notes:
* rounds.md §6 lists GenerateBloonType, GetBloonCount and GenerateInterval in that order; only the type and the
  MOAB/BFB counts consume the RNG, so the draw order per group is: type roll, then (MOAB/BFB only) count.
* Arithmetic: the group count uses doubles (constants at 0x100b10dc8/0x100b10dd0); the type weights are float
  math truncated to int (float32 here); the interval is a float (computed in double), the wave stores
  ``duration_raw = f32(count * interval)`` and the start accumulator is a float. ``engine.spawning.wave_timing`` applies the time multipliers in float32
  without the 0.1 s clamp for generated rounds.
* Each generated ``WaveDef`` keeps ``raw = {"Interval": interval, "Group": k}``.
"""

from __future__ import annotations

from bloonsim.constants import (
    FREEPLAY_BASE_ROUND,
    FREEPLAY_COUNT_BFB,
    FREEPLAY_COUNT_LINEAR,
    FREEPLAY_COUNT_MOAB,
    FREEPLAY_GROUPS_BASE,
    FREEPLAY_GROUPS_PER_X,
    FREEPLAY_INTERVAL,
    FREEPLAY_REMAINDER_TYPE,
    FREEPLAY_TYPE_WEIGHTS,
)
from bloonsim.data.rounds import RoundDef, WaveDef
from bloonsim.data.rules import RulesInfo
from bloonsim.f32 import f32
from bloonsim.rng import MinStdRand


def group_count(round_index: int) -> int:
    x = round_index - FREEPLAY_BASE_ROUND
    return int(x * FREEPLAY_GROUPS_PER_X + FREEPLAY_GROUPS_BASE)


def type_weights(x: int) -> tuple[tuple[str, int], ...]:
    """Cumulative-order weights (Rainbow, Ceramic, MOAB, BFB); ZOMG takes the remainder of 100.
    Example x=1 -> (22, 23, 24, 24), ZOMG 7 (rounds.md §6 table)."""
    out = []
    for name, a, b in FREEPLAY_TYPE_WEIGHTS:
        w = int(f32(f32(f32(a) - f32(float(x))) * f32(b)))
        out.append((name, max(0, w)))
    return tuple(out)


def generate_bloon_type(x: int, rng: MinStdRand) -> str:
    """[WS2] ``GenerateBloonType``: ``roll = rng() % 100`` against the cumulative weights."""
    roll = rng.next() % 100
    acc = 0
    for name, w in type_weights(x):
        acc += w
        if roll < acc:
            return name
    return FREEPLAY_REMAINDER_TYPE


def bloon_count(bloon: str, x: int, rng: MinStdRand) -> int:
    """[WS2] ``GetBloonCount``: Rainbow 4x+40, Ceramic 3x+20, MOAB 3+(rng&3), BFB 1+(rng&1), ZOMG 1."""
    if bloon == "MOAB":
        base, mask = FREEPLAY_COUNT_MOAB
        return base + (rng.next() & mask)
    if bloon == "BFB":
        base, mask = FREEPLAY_COUNT_BFB
        return base + (rng.next() & mask)
    per_x, base = FREEPLAY_COUNT_LINEAR[bloon]
    return per_x * x + base


def bloon_interval(bloon: str, x: int) -> float:
    """[WS2] ``GenerateInterval`` @0x1000932ec (raw seconds): ``A - B*x`` in double, returned as a float."""
    a, b = FREEPLAY_INTERVAL[bloon]
    return f32(a - b * x)


def construct_freeplay_round(round_index: int, rng: MinStdRand, rules: RulesInfo) -> RoundDef:
    """Build the generated round (``RoundDef.generated = True``); consumes ``rng`` in game order."""
    x = round_index - FREEPLAY_BASE_ROUND
    waves = []
    start = 0.0
    for k in range(group_count(round_index)):
        bloon = generate_bloon_type(x, rng)
        count = bloon_count(bloon, x, rng)
        interval = bloon_interval(bloon, x)
        duration = f32(float(count) * interval)  # float32, as the start accumulator (0x100093680)
        waves.append(WaveDef(bloon=bloon, count=count, start_time_raw=start, duration_raw=duration, is_camo=False,
                             is_regen=False, raw={"Interval": interval, "Group": k}))
        start = f32(start + duration)
    return RoundDef(index=round_index, hint=f"Freeplay {round_index}", waves=tuple(waves), generated=True)
