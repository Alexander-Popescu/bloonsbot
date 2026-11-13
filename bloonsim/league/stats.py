"""Statistics of the evaluation harness: Wilson intervals, Elo with a confidence interval, SPRT.

Scores are from the evaluated bot's point of view: win 1, draw 0.5, loss 0.

Assumptions (documented, not hidden):

* **Independent games.** Every game has its own seed and jitter draw, so games are independent given the
  configuration. The win probability differs by map and side; games are scheduled in complete map x side blocks,
  so the pooled score estimates the *stratum-balanced* mean score. Treating the pooled games as one binomial
  overstates the variance of that mean (the between-strata part is removed by the balanced design), so the
  intervals and the SPRT are conservative, not optimistic.
* **Draws** (both dead, or a limit that adjudication cannot decide) count as half a win: the Wilson interval is
  computed for the score fraction with n games (the binomial variance p(1-p) bounds the trinomial variance from
  above: again conservative), and the SPRT counts a draw as half a win plus half a loss.
* **Elo**: ``elo(s) = -400 log10(1/s - 1)`` of the score fraction s; its interval is the Wilson interval mapped
  through the same (monotone) function. A score of exactly 0 or 1 has no finite Elo: the point estimate is then
  taken at ``s = (S + 0.5) / (n + 1)`` (flagged ``clamped``, printed with ``*``); the interval's open end is
  printed as +-inf.
* **SPRT** (Wald): H0 elo <= elo0 vs H1 elo >= elo1 with per-game Bernoulli likelihoods at
  ``p_k = 1/(1 + 10^(-elo_k/400))``; ``LLR = W ln(p1/p0) + L ln((1-p1)/(1-p0))``; accept H1 at
  ``LLR >= ln((1-beta)/alpha)``, H0 at ``LLR <= ln(beta/(1-alpha))``. The harness tests only at batch boundaries
  (complete blocks), which makes the test slightly more conservative than continuous monitoring.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Sequence

Z95 = 1.959963984540054


def wilson(successes: float, n: int, z: float = Z95) -> tuple[float, float]:
    """Wilson score interval of a proportion (``successes`` may be fractional: draws as half)."""
    if n <= 0:
        return (0.0, 1.0)
    p = successes / n
    z2 = z * z
    den = 1.0 + z2 / n
    centre = (p + z2 / (2 * n)) / den
    half = z * math.sqrt(max(0.0, p * (1 - p) / n + z2 / (4 * n * n))) / den
    lo = 0.0 if successes <= 0 else max(0.0, centre - half)
    hi = 1.0 if successes >= n else min(1.0, centre + half)
    return (lo, hi)


def elo_of(score: float) -> float:
    """Elo difference of a score fraction in (0, 1); +-inf at the ends."""
    if score <= 0.0:
        return -math.inf
    if score >= 1.0:
        return math.inf
    return -400.0 * math.log10(1.0 / score - 1.0)


def expected_score(elo: float) -> float:
    return 1.0 / (1.0 + 10.0 ** (-elo / 400.0))


@dataclass(frozen=True, slots=True)
class WDL:
    w: int = 0
    d: int = 0
    l: int = 0  # noqa: E741

    @property
    def n(self) -> int:
        return self.w + self.d + self.l

    @property
    def score(self) -> float:
        return (self.w + 0.5 * self.d) / self.n if self.n else float("nan")

    def add(self, s: float) -> "WDL":
        if s >= 1.0:
            return WDL(self.w + 1, self.d, self.l)
        if s <= 0.0:
            return WDL(self.w, self.d, self.l + 1)
        return WDL(self.w, self.d + 1, self.l)

    @classmethod
    def of(cls, scores: Sequence[float]) -> "WDL":
        x = cls()
        for s in scores:
            x = x.add(s)
        return x


def rate(x: WDL) -> dict[str, Any]:
    """Score fraction with its Wilson 95% interval."""
    lo, hi = wilson(x.w + 0.5 * x.d, x.n)
    return {"w": x.w, "d": x.d, "l": x.l, "n": x.n, "score": x.score if x.n else None, "lo": lo, "hi": hi}


def elo(x: WDL) -> dict[str, Any]:
    """Elo difference with a 95% interval (see the module docstring)."""
    if x.n == 0:
        return {"elo": None, "lo": None, "hi": None, "clamped": False, "n": 0}
    lo, hi = wilson(x.w + 0.5 * x.d, x.n)
    s = x.score
    clamped = s <= 0.0 or s >= 1.0
    if clamped:
        s = (x.w + 0.5 * x.d + 0.5) / (x.n + 1)
    return {"elo": elo_of(s), "lo": elo_of(lo) if lo > 0 else None, "hi": elo_of(hi) if hi < 1 else None,
            "clamped": clamped, "n": x.n}


@dataclass(frozen=True, slots=True)
class SPRT:
    elo0: float = 0.0
    elo1: float = 50.0
    alpha: float = 0.05
    beta: float = 0.05

    @property
    def bounds(self) -> tuple[float, float]:
        return (math.log(self.beta / (1.0 - self.alpha)), math.log((1.0 - self.beta) / self.alpha))

    def llr(self, x: WDL) -> float:
        p0, p1 = expected_score(self.elo0), expected_score(self.elo1)
        w = x.w + 0.5 * x.d
        l = x.l + 0.5 * x.d  # noqa: E741
        return w * math.log(p1 / p0) + l * math.log((1.0 - p1) / (1.0 - p0))

    def decide(self, x: WDL) -> str | None:
        """``"H1"``, ``"H0"`` or None (continue)."""
        lo, hi = self.bounds
        v = self.llr(x)
        if v >= hi:
            return "H1"
        if v <= lo:
            return "H0"
        return None

    def as_dict(self, x: WDL) -> dict[str, Any]:
        lo, hi = self.bounds
        return {"elo0": self.elo0, "elo1": self.elo1, "alpha": self.alpha, "beta": self.beta,
                "llr": self.llr(x), "lower": lo, "upper": hi, "decision": self.decide(x)}


def _score_of(x: Any) -> float:
    return float(x["score"]) if isinstance(x, dict) else float(x)


def pair_wdl(base: Sequence[Any], variant: Sequence[Any]) -> WDL:
    """Paired comparison on common games: the variant "wins" a pair when it scored more than the base on the same
    game (fixture), "loses" when less, "draws" when equal. Items are scores, or game rows with a ``score`` (the
    archived harness's form). Copied from ``archive/eval_harness/bloonsim/eval/harness.py``."""
    w = d = l = 0  # noqa: E741
    for a, b in zip(base, variant):
        sa, sb = _score_of(a), _score_of(b)
        if sb > sa:
            w += 1
        elif sb < sa:
            l += 1  # noqa: E741
        else:
            d += 1
    return WDL(w, d, l)


def bot_score(winner: int | None, reason: str | None, lives: Sequence[int], bot: int,
              adjudicate: str = "lives") -> tuple[float, bool]:
    """(score, adjudicated) from the bot's side: a winner decides; at the limit (``reason == "limit"``) the side with
    more lives wins, equal lives draw. Copied from ``archive/eval_harness/bloonsim/eval/harness.py``."""
    if winner is not None:
        return (1.0 if winner == bot else 0.0), False
    if reason == "limit" and adjudicate == "lives":
        mine, theirs = lives[bot], lives[1 - bot]
        return (1.0 if mine > theirs else 0.0 if mine < theirs else 0.5), True
    return 0.5, reason == "limit"


def quantiles(xs: Sequence[float], qs: Sequence[float] = (0.1, 0.5, 0.9)) -> list[float] | None:
    """Nearest-rank quantiles (deterministic, no interpolation)."""
    if not xs:
        return None
    s = sorted(xs)
    return [s[min(len(s) - 1, max(0, math.ceil(q * len(s)) - 1))] for q in qs]


def fmt_elo(e: dict[str, Any]) -> str:
    if e.get("elo") is None:
        return "-"

    def f(v: float | None, inf: str) -> str:
        return inf if v is None else f"{v:+.0f}"

    pt = f"{e['elo']:+.0f}" + ("*" if e.get("clamped") else "")
    return f"{pt} [{f(e['lo'], '-inf')}, {f(e['hi'], '+inf')}]"


def fmt_rate(r: dict[str, Any]) -> str:
    if not r["n"]:
        return "-"
    return f"{r['w']}-{r['d']}-{r['l']} {100 * r['score']:.0f}% [{100 * r['lo']:.0f}, {100 * r['hi']:.0f}]"
