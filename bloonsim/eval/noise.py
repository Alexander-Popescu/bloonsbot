"""Observation noise: what a harness player perceives (branch ``train-noise``; G4 plan §3.4,
``docs/training/NOISE.md``).

:class:`NoisyPlayer` wraps a player (inside the :class:`~bloonsim.eval.players.Recorder`; ``eval.players.player``
param ``obs_noise``) and hands it an edited copy of every Observation (``dataclasses.replace``; the match and the
true Observation are never touched). :class:`ObsNoiseSpec` (``ObsNoiseSpec.parse("cash_lag:0-4,cash_sigma:0.05,
income_sigma:0.05,tower_lag:0-30")``):

* ``cash_lag: lo-hi`` -- extra staleness of the opponent's shown cash and income, in seconds, drawn once per game
  (a whole number of ticks in ``[lo * 60, hi * 60]``): the value shown at tick t is the one the wrapper saw at the
  latest observation at or before ``t - lag`` (the earliest one seen while the history is shorter than the lag);
* ``cash_sigma: s`` / ``income_sigma: s`` -- multiplicative noise on the (lagged) value: ``x (1 + z)``,
  ``z ~ N(0, s)`` clipped at +-3 s, one draw per sync (re-drawn when the lagged true value changes, kept while it
  does not); a hidden value (None) stays None;
* ``tower_lag: lo-hi`` -- ticks a new opponent tower, and each new upgrade of one, is withheld from
  ``opponent_board.towers`` (drawn once per game, a whole number in ``[lo, hi]``): a tower first seen at tick f is
  shown from ``f + lag``; an upgrade first seen at tick u keeps the tower at its previous tiers until ``u + lag``.

Only the opponent's view changes (``opponent.cash`` / ``income``, ``opponent_board.towers``); events, our own view,
lives, bloons and the send queue are as observed. RNG: ``Generator(PCG64(...))`` streams spawned from
``SeedSequence([game seed, side, 0x6e6f])`` (lags, cash sigma, income sigma), so a game's noise depends only on
(spec, match seed, side) and the observation sequence: equal on any worker count and in any process.

The wrapper's ``eval_report()`` adds a ``noise`` row (spec, drawn lags, counts and a digest of what it showed), which
``harness.make_record`` copies into the game record's ``noise``. An empty spec builds no wrapper (byte-equal).
"""

from __future__ import annotations

import dataclasses
import hashlib
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Sequence

from numpy.random import PCG64, Generator, SeedSequence

if TYPE_CHECKING:
    from bloonsim.match.actions import Action
    from bloonsim.match.observation import Observation
    from bloonsim.players.base import MatchInfo

#: the salt of the observation-noise seed sequence ("no")
SALT = 0x6e6f
TICKS_PER_S = 60
OBS_KINDS = ("cash_lag", "cash_sigma", "income_sigma", "tower_lag")
_RANGES = ("cash_lag", "tower_lag")
_SEP = re.compile(r"[,;+\s]+")


@dataclass(frozen=True, slots=True)
class ObsNoiseSpec:
    """Observation noise parameters (see the module docstring); all zero = off."""

    cash_lag: tuple[float, float] = (0.0, 0.0)  # seconds
    cash_sigma: float = 0.0
    income_sigma: float = 0.0
    tower_lag: tuple[int, int] = (0, 0)  # ticks

    @property
    def active(self) -> bool:
        return (self.cash_lag[1] > 0 or self.cash_sigma > 0 or self.income_sigma > 0 or self.tower_lag[1] > 0)

    def text(self) -> str:
        """The canonical spec string ("" when off)."""
        out = []
        if self.cash_lag[1] > 0:
            out.append(f"cash_lag:{self.cash_lag[0]:g}-{self.cash_lag[1]:g}")
        if self.cash_sigma > 0:
            out.append(f"cash_sigma:{self.cash_sigma:g}")
        if self.income_sigma > 0:
            out.append(f"income_sigma:{self.income_sigma:g}")
        if self.tower_lag[1] > 0:
            out.append(f"tower_lag:{self.tower_lag[0]}-{self.tower_lag[1]}")
        return ",".join(out)

    @classmethod
    def parse(cls, text: "str | ObsNoiseSpec | None") -> "ObsNoiseSpec":
        """``"cash_lag:0-4,cash_sigma:0.05,income_sigma:0.05,tower_lag:0-30"`` (items separated by ``,`` ``;``
        ``+`` or spaces; a range ``lo-hi`` or one value ``v`` = ``v-v``). ``ValueError`` on an unknown or repeated
        kind, a negative value, ``lo > hi``, a sigma >= 1/3 (``1 - 3 s`` must stay positive)."""
        if isinstance(text, ObsNoiseSpec):
            return text
        vals: dict[str, Any] = {}
        for item in _SEP.split(str(text or "").strip()):
            if not item:
                continue
            k, sep, v = item.partition(":")
            k = k.strip()
            if not sep or k not in OBS_KINDS:
                raise ValueError(f"observation noise item {item!r}: expected <kind>:<value>, kinds {OBS_KINDS}")
            if k in vals:
                raise ValueError(f"observation noise kind {k!r} given twice in {text!r}")
            if k in _RANGES:
                lo_s, _, hi_s = v.partition("-")
                conv = float if k == "cash_lag" else int
                lo, hi = conv(lo_s), conv(hi_s or lo_s)
                if lo < 0 or hi < lo:
                    raise ValueError(f"observation noise {k}:{v}: need 0 <= lo <= hi")
                vals[k] = (lo, hi)
            else:
                s = float(v)
                if not 0.0 <= s < 1.0 / 3.0:
                    raise ValueError(f"observation noise {k}:{v}: sigma must be in [0, 1/3)")
                vals[k] = s
        return cls(**vals)


def _rngs(seed: int, side: int) -> tuple[Generator, Generator, Generator]:
    ss = SeedSequence([int(seed) & ((1 << 64) - 1), int(side), SALT])
    lag, cash, income = ss.spawn(3)
    return Generator(PCG64(lag)), Generator(PCG64(cash)), Generator(PCG64(income))


class _Sigma:
    """One multiplicative noise channel: a factor re-drawn when the true value changes."""

    __slots__ = ("sigma", "rng", "last", "factor", "redraws")

    def __init__(self, sigma: float, rng: Generator) -> None:
        self.sigma = float(sigma)
        self.rng = rng
        self.last: float | None = None
        self.factor = 1.0
        self.redraws = 0

    def apply(self, x: float | None) -> float | None:
        if x is None or self.sigma <= 0.0:
            return x
        if self.last is None or x != self.last:
            z = float(self.rng.normal(0.0, self.sigma))
            lim = 3.0 * self.sigma
            self.factor = 1.0 + min(lim, max(-lim, z))
            self.last = x
            self.redraws += 1
        return float(x) * self.factor


class NoisyPlayer:
    """``inner`` seeing the Observations through ``spec`` (see the module docstring). Every attribute the wrapper
    does not own is read from and written to ``inner`` (the Recorder sets ``log_sink`` on it, the pool calls
    ``bind_match``), so it is transparent to the harness."""

    _OWN = frozenset({"inner", "spec", "seed", "side", "cash_lag_ticks", "tower_lag_ticks", "_hist", "_cash",
                      "_income", "_towers", "_stats", "_digest"})

    def __init__(self, inner: Any, spec: "ObsNoiseSpec | str", seed: int | None) -> None:
        object.__setattr__(self, "inner", inner)
        object.__setattr__(self, "spec", ObsNoiseSpec.parse(spec))
        object.__setattr__(self, "seed", int(seed or 0))
        self._init(0)

    def __getattr__(self, key: str) -> Any:  # only for attributes the wrapper does not have
        if key == "inner" or key in NoisyPlayer._OWN:
            raise AttributeError(key)
        return getattr(self.inner, key)

    def __setattr__(self, key: str, value: Any) -> None:
        if key in NoisyPlayer._OWN:
            object.__setattr__(self, key, value)
        else:
            setattr(self.inner, key, value)

    # ------------------------------------------------------------------------------------------------ state
    def _init(self, side: int) -> None:
        sp = self.spec
        lag, cash, income = _rngs(self.seed, side)
        # the per-game draws, always both and in this order (a lag does not move with the other knobs)
        clo, chi = sp.cash_lag
        tlo, thi = sp.tower_lag
        cl = int(lag.integers(int(round(clo * TICKS_PER_S)), int(round(chi * TICKS_PER_S)) + 1))
        tl = int(lag.integers(int(tlo), int(thi) + 1))
        self.side = int(side)
        self.cash_lag_ticks = cl
        self.tower_lag_ticks = tl
        self._hist: list[tuple[int, float | None, float | None]] = []
        self._cash = _Sigma(sp.cash_sigma, cash)
        self._income = _Sigma(sp.income_sigma, income)
        #: tower id -> (first seen tick, [(tick a tier state was first seen, (p1, p2)), ...])
        self._towers: dict[int, tuple[int, list[tuple[int, tuple[int, int]]]]] = {}
        self._stats = {"observations": 0, "cash_changed": 0, "towers_withheld": 0, "upgrades_withheld": 0}
        self._digest = hashlib.sha256()

    def reset(self, info: "MatchInfo") -> None:
        self._init(int(info.player))
        self.inner.reset(info)

    # ------------------------------------------------------------------------------------------------ perception
    def _lagged(self, tick: int, cash: float | None, income: float | None) -> tuple[float | None, float | None]:
        h = self._hist
        h.append((int(tick), cash, income))
        lag = self.cash_lag_ticks
        if lag <= 0:
            h[:] = h[-1:]
            return cash, income
        cut = int(tick) - lag
        # keep the latest entry at or before the cut as the head (the value shown), drop the older ones
        while len(h) > 1 and h[1][0] <= cut:
            h.pop(0)
        return h[0][1], h[0][2]

    def _board(self, tick: int, towers: Sequence[Any]) -> tuple[Any, ...]:
        lag = self.tower_lag_ticks
        seen = self._towers
        out = []
        alive = set()
        for tv in towers:
            alive.add(tv.id)
            tiers = (int(tv.p1), int(tv.p2))
            rec = seen.get(tv.id)
            if rec is None:
                rec = (int(tick), [(int(tick), tiers)])
                seen[tv.id] = rec
            elif rec[1][-1][1] != tiers:
                rec[1].append((int(tick), tiers))
            first, states = rec
            if tick - first < lag:
                self._stats["towers_withheld"] += 1
                continue
            cut = int(tick) - lag
            while len(states) > 1 and states[1][0] <= cut:
                states.pop(0)
            shown = states[0][1]
            if shown != tiers:
                self._stats["upgrades_withheld"] += 1
                tv = dataclasses.replace(tv, p1=shown[0], p2=shown[1])
            out.append(tv)
        for tid in [t for t in seen if t not in alive]:  # sold: gone at once (the true view)
            del seen[tid]
        return tuple(out)

    def perceive(self, obs: "Observation") -> "Observation":
        """The Observation ``inner`` is shown (a copy; ``obs`` is untouched)."""
        sp = self.spec
        self._stats["observations"] += 1
        op = obs.opponent
        cash, income = self._lagged(obs.tick, op.cash, op.income)
        cash, income = self._cash.apply(cash), self._income.apply(income)
        kw: dict[str, Any] = {}
        if cash != op.cash or income != op.income:
            self._stats["cash_changed"] += 1
            kw["opponent"] = dataclasses.replace(op, cash=cash, income=income)
        towers = obs.opponent_board.towers
        n_shown = None
        if sp.tower_lag[1] > 0 and towers is not None:
            shown = self._board(obs.tick, towers)
            n_shown = len(shown)
            if shown != tuple(towers):
                kw["opponent_board"] = dataclasses.replace(obs.opponent_board, towers=shown)
        self._digest.update(repr((int(obs.tick), cash, income, n_shown)).encode("utf-8"))
        return dataclasses.replace(obs, **kw) if kw else obs

    def act(self, obs: "Observation") -> Sequence["Action"]:
        return self.inner.act(self.perceive(obs))

    # ------------------------------------------------------------------------------------------------ report
    def noise_row(self) -> dict[str, Any]:
        return {"spec": self.spec.text(), "seed": self.seed, "side": self.side,
                "cash_lag_ticks": self.cash_lag_ticks, "tower_lag_ticks": self.tower_lag_ticks,
                "cash_redraws": self._cash.redraws, "income_redraws": self._income.redraws, **self._stats,
                "digest": self._digest.hexdigest()[:16]}

    def eval_report(self) -> dict[str, Any]:
        inner = getattr(self.inner, "eval_report", None)
        rep: dict[str, Any] = dict(inner()) if inner is not None else {}
        rep["noise"] = self.noise_row()
        return rep


def wrap(inner: Any, spec: "str | ObsNoiseSpec | None", seed: int | None) -> Any:
    """``inner`` in a :class:`NoisyPlayer` when ``spec`` is on, else ``inner`` itself (byte-equal)."""
    sp = ObsNoiseSpec.parse(spec)
    return NoisyPlayer(inner, sp, seed) if sp.active else inner


__all__ = ["NoisyPlayer", "OBS_KINDS", "ObsNoiseSpec", "SALT", "wrap"]
