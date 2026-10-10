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
"""

from __future__ import annotations

from bloonsim.data.rounds import RoundDef
from bloonsim.data.rules import RulesInfo
from bloonsim.rng import MinStdRand


def group_count(round_index: int) -> int:
    raise NotImplementedError("WS2")


def type_weights(x: int) -> tuple[tuple[str, int], ...]:
    """Cumulative-order weights (Rainbow, Ceramic, MOAB, BFB); ZOMG takes the remainder of 100.
    Example x=1 -> (22, 23, 24, 24), ZOMG 7 (rounds.md §6 table)."""
    raise NotImplementedError("WS2")


def construct_freeplay_round(round_index: int, rng: MinStdRand, rules: RulesInfo) -> RoundDef:
    """Build the generated round (``RoundDef.generated = True``); consumes ``rng`` in game order."""
    raise NotImplementedError("WS2")
