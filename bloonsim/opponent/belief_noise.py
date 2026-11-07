"""Belief noise: what the forks assume about the opponent's economy (branch ``train-noise``; G4 plan §3.4,
noise notes (doc removed 2026-11-06)).

``SearchConfig.belief_noise`` (a compute field, so it is in ``compute_hash``; ``""`` = off, byte-equal) is a spec
such as ``"cash:0.10+income:0.05"``: :func:`perturb_belief`, called once at the end of
:func:`bloonsim.opponent.interval_belief.build_belief`, multiplies the opponent's cash and income in the scrubbed clone by
``1 + u``, ``u ~ U[-s, s]`` per component, drawn from ``Generator(PCG64(SeedSequence(...)))`` keyed by
``(match seed, tick, our side, consumer)``. Nothing else of the clone changes (towers, lives, powers, queues, our own
side). The same key gives the same draw in every process and on any fork-worker count (the clone is built in the
deciding process). Used for robustness training (stage 3 self-play may set it) and B5 robustness runs; never in a
champion's play preset.

Spec grammar: ``<kind>:<s>`` items, ``kind`` in :data:`BELIEF_KINDS`, ``0 <= s < 1``, separated by ``+``, ``,``,
``;``, ``/`` or spaces. Inside a preset string (whose own separator is ``,``) write ``+``:
``preset("default,belief_noise=cash:0.1+income:0.05")``; :func:`canonical` gives that form.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Sequence

from numpy.random import PCG64, Generator, SeedSequence

#: the components a belief noise spec may perturb (the opponent's cash and income in the clone)
BELIEF_KINDS = ("cash", "income")
#: salt of the belief-noise seed sequence ("be"); the observation noise of ``bloonsim.eval.noise`` uses 0x6e6f
SALT = 0x6265
_SEP = re.compile(r"[+,;/\s]+")
_U64 = (1 << 64) - 1


@dataclass(frozen=True, slots=True)
class BeliefNoiseSpec:
    """Half-widths of the multiplicative uniform noise per component (0 = untouched)."""

    cash: float = 0.0
    income: float = 0.0

    @property
    def active(self) -> bool:
        return self.cash > 0.0 or self.income > 0.0

    def text(self) -> str:
        """The canonical spec string (preset-safe ``+`` separators, only the non-zero components; "" when off)."""
        return "+".join(f"{k}:{getattr(self, k):g}" for k in BELIEF_KINDS if getattr(self, k) > 0.0)

    @classmethod
    def parse(cls, text: str | None) -> "BeliefNoiseSpec":
        return parse_belief_noise(text or "")


@lru_cache(maxsize=64)
def parse_belief_noise(text: str) -> BeliefNoiseSpec:
    """A spec string -> :class:`BeliefNoiseSpec` (cached). Raises ``ValueError`` on an unknown kind, a repeated
    kind, a value outside ``[0, 1)`` or an item without ``:``."""
    vals: dict[str, float] = {}
    for item in _SEP.split(str(text).strip()):
        if not item:
            continue
        k, sep, v = item.partition(":")
        k = k.strip()
        if not sep:
            raise ValueError(f"belief noise item {item!r} is not <kind>:<value> (kinds {BELIEF_KINDS})")
        if k not in BELIEF_KINDS:
            raise ValueError(f"unknown belief noise kind {k!r} (kinds {BELIEF_KINDS})")
        if k in vals:
            raise ValueError(f"belief noise kind {k!r} given twice in {text!r}")
        s = float(v)
        if not 0.0 <= s < 1.0:
            raise ValueError(f"belief noise {k}:{v}: the half-width must be in [0, 1)")
        vals[k] = s
    return BeliefNoiseSpec(**vals)


def canonical(text: str | None) -> str:
    """``text`` validated and rewritten in the preset-safe canonical form ("" when off)."""
    return parse_belief_noise(text or "").text()


def entropy(key: Sequence[Any], salt: int = SALT) -> list[int]:
    """The ``SeedSequence`` entropy of a key: ``salt`` then every element (an int as an unsigned 64-bit word, a
    string as its length and UTF-8 bytes). No ``hash()``: equal in every process."""
    out = [int(salt)]
    for x in key:
        if isinstance(x, str):
            b = x.encode("utf-8")
            out.append(len(b))
            out.extend(b)
        else:
            out.append(int(x) & _U64)
    return out


def draws(spec: BeliefNoiseSpec, key: Sequence[Any]) -> tuple[float, float]:
    """``(u_cash, u_income)`` for ``key``: two uniforms in ``[-1, 1)`` always drawn in that order and scaled by the
    spec's half-widths (so a component's draw does not depend on whether the other one is on)."""
    rng = Generator(PCG64(SeedSequence(entropy(key))))
    r = rng.random(2)
    return float(spec.cash * (2.0 * r[0] - 1.0)), float(spec.income * (2.0 * r[1] - 1.0))


def perturb_belief(b: Any, me: int, spec: "str | BeliefNoiseSpec", key: Sequence[Any]) -> tuple[float, float] | None:
    """Multiply the opponent's (``1 - me``) cash and income in the clone ``b`` by ``1 + u`` (in place; see the module
    docstring). Returns ``(u_cash, u_income)``, or None (nothing touched) when the spec is off."""
    sp = spec if isinstance(spec, BeliefNoiseSpec) else parse_belief_noise(str(spec or ""))
    if not sp.active:
        return None
    u_cash, u_income = draws(sp, key)
    p = b.players[1 - int(me)]
    if sp.cash > 0.0:
        p.cash = float(p.cash) * (1.0 + u_cash)
    if sp.income > 0.0:
        p.income = float(p.income) * (1.0 + u_income)
    return u_cash, u_income


__all__ = ["BELIEF_KINDS", "BeliefNoiseSpec", "SALT", "canonical", "draws", "entropy", "parse_belief_noise",
           "perturb_belief"]
