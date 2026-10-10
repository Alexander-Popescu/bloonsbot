"""Deterministic random numbers, matching the engine's generators (ES §7).  [WS0]

Game generators (CONFIRMED in docs/simulator/engine_semantics.md §7):
* **Tower RNG**: MINSTD ``x = x*48271 mod (2^31-1)``, one state per tower (``TowerState.rng_state``), copied to
  its sub-objects. Consumers include projectile spread, PercentageChance (MoveToPath/Tornado), banana value,
  Income/MoneyChange tasks, aircraft launch, motion curves, chain visuals, ScreenWipe shuffle and power towers.
  Cosmetic draws advance it too.
* **Round RNG**: MINSTD, seeded per round from the host's round seed and shared by both players (freeplay).
* **Lehmer 16807** (``minstd_rand0``): RandomFire target points (seeded from the tower RNG), and the round-start
  ``ReSeedTowers`` sequence (:func:`tower_reseed_states`).

Randomness the game takes from ``clock()`` / libc ``rand()`` / unmodelled host state comes from named
:class:`Stream`\\s. Each one is derived from the match seed and the stream *name* (FNV-1a, never Python ``hash()``),
so adding a stream never shifts another. Which draws use a Stream is set by ``UnknownsConfig``.

All state is plain ints, so it pickles and clones with the MatchState.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from bloonsim.constants import LEHMER16807_MULTIPLIER, MINSTD_MODULUS, MINSTD_MULTIPLIER

_MASK64 = (1 << 64) - 1


def minstd_next(x: int) -> int:
    """One MINSTD step (multiplier 48271)."""
    return (x * MINSTD_MULTIPLIER) % MINSTD_MODULUS


def lehmer16807_next(x: int) -> int:
    """One minstd_rand0 step (multiplier 16807)."""
    return (x * LEHMER16807_MULTIPLIER) % MINSTD_MODULUS


@dataclass(slots=True)
class MinStdRand:
    """MINSTD generator (C++ ``std::minstd_rand`` stepping). Used for the round RNG and as the tower-RNG helper.

    Seeding: ``seeded`` maps a seed into [1, 2^31-2] the libc++ way (``seed % m``, 0 -> 1). ES §7.1 says
    ``CRoundFactory::Seed`` "maps the seed into [1, 2^31-2]"; WS2 must confirm the exact mapping matches.
    """

    state: int = 1

    @classmethod
    def seeded(cls, seed: int) -> "MinStdRand":
        s = seed % MINSTD_MODULUS
        return cls(state=s if s != 0 else 1)

    def next(self) -> int:
        """Return the next raw value in [1, 2^31-2]."""
        self.state = minstd_next(self.state)
        return self.state


@dataclass(slots=True)
class Lehmer16807:
    state: int = 1

    def next(self) -> int:
        self.state = lehmer16807_next(self.state)
        return self.state

    def unit(self) -> float:
        """Next draw scaled by 4.656613e-10 (RandomFire's GenerateRandomPoint), in float32."""
        from bloonsim.constants import LEHMER_TO_UNIT
        from bloonsim.f32 import f32

        return f32(self.next() * LEHMER_TO_UNIT)


def tower_reseed_states(children_per_tower: list[int]) -> list[tuple[int, tuple[int, ...]]]:
    """``CGameScreen::ReSeedTowers`` (ES §7.2): starting from ``x = 1``, step Lehmer-16807 (values < 2 become 1).

    For each tower in global order (slot 0's towers, then slot 1's, in placement order), write ``x`` to the tower,
    then take one more step for each entry of its sub-object list (``+0x128``). The sequence runs on across
    towers and across both players. Returns, per tower, (tower state, sub-object states). That a sub-object's
    state is the stepped value is INFERRED from "takes one more step for each entry" (ES §7.2).
    """
    out: list[tuple[int, tuple[int, ...]]] = []
    x = 1
    for n_children in children_per_tower:
        x = lehmer16807_next(x)
        if x < 2:
            x = 1
        tower_state = x
        subs = []
        for _ in range(n_children):
            x = lehmer16807_next(x)
            if x < 2:
                x = 1
            subs.append(x)
        out.append((tower_state, tuple(subs)))
    return out


def fnv1a64(text: str) -> int:
    """64-bit FNV-1a of a UTF-8 string (stable across processes, unlike ``hash``)."""
    h = 0xCBF29CE484222325
    for b in text.encode("utf-8"):
        h ^= b
        h = (h * 0x100000001B3) & _MASK64
    return h


def splitmix64(x: int) -> int:
    """One SplitMix64 output for input ``x`` (used to derive stream seeds)."""
    z = (x + 0x9E3779B97F4A7C15) & _MASK64
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & _MASK64
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & _MASK64
    return z ^ (z >> 31)


@dataclass(slots=True)
class Stream:
    """SplitMix64 sequential generator for non-game randomness (clock() seeds, libc rand, host seeds)."""

    state: int

    def next_u64(self) -> int:
        self.state = (self.state + 0x9E3779B97F4A7C15) & _MASK64
        z = self.state
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & _MASK64
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & _MASK64
        return z ^ (z >> 31)

    def random(self) -> float:
        """Uniform float in [0, 1) with 53 random bits."""
        return (self.next_u64() >> 11) * (1.0 / (1 << 53))

    def randbelow(self, n: int) -> int:
        """Uniform int in [0, n) (n > 0), unbiased by rejection."""
        if n <= 0:
            raise ValueError("n must be > 0")
        limit = (1 << 64) - ((1 << 64) % n)
        while True:
            v = self.next_u64()
            if v < limit:
                return v % n

    def minstd_seed(self) -> int:
        """A seed in [1, 2^31-2] (stand-in for ``clock() mod (2^31-1)``)."""
        return 1 + self.randbelow(MINSTD_MODULUS - 1)


@dataclass(slots=True)
class RngStreams:
    """Non-game randomness of one match. Clones and pickles with the state."""

    seed: int
    streams: dict[str, Stream] = field(default_factory=dict)

    def get(self, name: str) -> Stream:
        """Return the stream ``name``, creating it from (seed, name) on first use.

        Naming: ``"host.<purpose>"`` (e.g. ``host.round_seed``), ``"side<i>.<purpose>"`` (e.g.
        ``side0.clock_seed``, ``side1.libc_rand``).
        """
        s = self.streams.get(name)
        if s is None:
            s = Stream(state=splitmix64((self.seed ^ fnv1a64(name)) & _MASK64))
            self.streams[name] = s
        return s
