"""Opponent cash model: what the decision layer assumes the opponent can spend on a rush, and how many lives a rush
may take (docs/decision/DESIGN.md section 9 "Opponent cash model").

Until 2026-10-19 the planner, the checkpoint reserve and both finders judged against the opponent's **worst case**:
the belief's cash upper bound (:class:`.belief.OpponentBelief`), projected two rounds ahead with
:func:`bloonsim.analysis.eco.max_cash_bound`. That bound is 1.3-3x the real cash at a checkpoint and 2.7x the exact
eco plan over two rounds, so the reserve froze eco from round 8 and no line near meta was feasible (DESIGN 8.2).
The bot reacts in real time to a rush (upgrades, towers, powers, a counter rush), so the user's decision is a
**reasonable estimate with explicit slack**, tuned from real matches.

:class:`OpponentCashModel` (one frozen value, parameters from ``bounds.json``):

* ``mode`` ``"bound"`` (preset ``worst_case``): the belief's upper bound now, or
  :func:`.checkpoints.opponent_bound_at` at a tick ahead: exactly the old numbers;
* ``mode`` ``"now"`` (preset ``exact_now``): the belief's cash upper bound now, never projected, no margin;
* ``mode`` ``"estimate"`` (preset ``lenient``, the default):

  1. income ``i = income_lo + income_pos x (income_hi - income_lo)``;
  2. cash now ``= clip(rush_income_mult x i, cash_lo, cash_hi)``: a banking opponent holds at most that many payouts
     of its income (the rush-size prior of the real-match dataset: rushes cost ~2.4x the sender's income, median);
     with ``sends_seen_lower`` an eco send seen on our track caps it further at ``i x (payouts since its earliest
     purchase + 1)``: an opponent that is still sending eco is spending its income, not banking it;
  3. at a tick ahead: plus ``bank_frac`` of the estimated income (and the visible farms' bananas) until then, the
     total again at most ``rush_income_mult x i`` (the eco cap of step 2 does not apply ahead: they may stop eco);
  4. times ``1 + slack_frac``, then clipped to ``[cash_lo, worst case]``: never above the old bound, never below
     what the opponent surely has.

* ``powers``: ``"earliest"`` gives the opponent its Bloon Boost at the belief's earliest ready time (worst case);
  ``"certain"`` only once it is surely off cooldown (uses left, latest ready time).
* ``horizon_rounds``: how many rounds before a checkpoint the planner's adversary starts banking (0 = judged at the
  checkpoint itself, from the belief there).
* ``reserve_cap_frac`` / ``reserve_cap_rounds``: the checkpoint reserve R(t) is capped at that fraction of the
  plan's cost and at that many rounds of our income (eco freezes for at most about one round); ``None`` = uncapped.

Every :class:`CashEstimate` carries the preset that produced it. Presets live in ``bounds.json`` next to this module
(loaded once; no ``hash()``); :meth:`OpponentCashModel.from_priors` fills ``rush_income_mult`` and ``bank_frac`` from
the real-match priors (``bloonsim.trace.dataset_tables.OpponentPriors``), and ``python -m bloonsim.decision.bounds fit``
writes them into ``bounds.json`` (the fit procedure is in DESIGN section 9).

The leak tolerance (lives a rush may take at a round before a checkpoint counts as broken) is in the same file:
:func:`leak_tolerance`, read by the planner's judge and the live vulnerability finder alike.

Decision code: reads only the belief (built from the Observation).
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Mapping, Sequence

if TYPE_CHECKING:
    from bloonsim.decision.belief import OpponentBelief

BOUNDS_PATH = Path(__file__).with_name("bounds.json")
PRESETS = ("worst_case", "lenient", "exact_now")
MODES = ("bound", "now", "estimate")
POWERS = ("earliest", "certain")

_LOADED: list[tuple[str, dict[str, Any]]] = []  # (path, data): loaded once per path (no hash())


def load_bounds(path: str | Path | None = None) -> dict[str, Any]:
    """The parsed ``bounds.json`` (cached per path)."""
    p = str(Path(path) if path is not None else BOUNDS_PATH)
    for k, d in _LOADED:
        if k == p:
            return d
    d = json.loads(Path(p).read_text(encoding="utf-8"))
    _LOADED.append((p, d))
    return d


def clear_cache() -> None:
    _LOADED.clear()


@dataclass(frozen=True, slots=True)
class CashEstimate:
    """What the opponent is assumed to spend at ``tick`` (``cash``), the interval it came from (``lo`` = the
    belief's lower bound now, ``hi`` = the worst case at ``tick``) and the preset that produced it."""

    cash: float
    income: float
    lo: float
    hi: float
    preset: str
    tick: int
    parts: tuple[tuple[str, float], ...] = ()

    def describe(self) -> str:
        return (f"{self.preset}: ${self.cash:.0f} in [{self.lo:.0f}, {self.hi:.0f}] inc {self.income:.0f} "
                + " ".join(f"{k}={v:.0f}" for k, v in self.parts))


@dataclass(frozen=True, slots=True)
class OpponentCashModel:
    """See the module docstring. Construct with :meth:`preset` (from ``bounds.json``) or :meth:`from_priors`."""

    name: str = "lenient"
    mode: str = "estimate"
    horizon_rounds: int = 0
    bank_frac: float = 0.6
    rush_income_mult: float | None = 4.0
    slack_frac: float = 0.15
    income_pos: float = 0.5
    sends_seen_lower: bool = True
    powers: str = "certain"
    reserve_cap_frac: float | None = 0.5
    reserve_cap_rounds: float | None = 1.0

    def __post_init__(self) -> None:
        if self.mode not in MODES:
            raise ValueError(f"cash model mode {self.mode!r} (one of {MODES})")
        if self.powers not in POWERS:
            raise ValueError(f"cash model powers {self.powers!r} (one of {POWERS})")

    # ---- construction ----
    @classmethod
    def preset(cls, name: str | None = None, path: str | Path | None = None) -> "OpponentCashModel":
        d = load_bounds(path)
        name = name or str(d.get("default_preset", "lenient"))
        presets = d["presets"]
        if name not in presets:
            raise KeyError(f"no cash model preset {name!r} in bounds.json (have {sorted(presets)})")
        names = {f.name for f in fields(cls)}
        kw = {k: v for k, v in presets[name].items() if k in names}
        return cls(name=name, **kw)

    def with_(self, **kw: Any) -> "OpponentCashModel":
        return replace(self, **kw)

    @classmethod
    def from_priors(cls, priors: Any, base: "OpponentCashModel | None" = None,
                    round_payouts_ref: float | None = None) -> "OpponentCashModel":
        """The lenient model with the real-match fit (``priors``: a ``dataset_tables.OpponentPriors`` or its group
        dict): ``rush_income_mult`` = p75 of the rushes' cost over the sender's income (a strong rush), ``bank_frac``
        = median rush size over the payouts of one round (``fit.round_payouts_ref``): the share of a round's income
        that builds the median rush in one round, clipped to [0.1, 1]. Parameters without data keep ``base``."""
        base = base or cls.preset("lenient")
        data = getattr(priors, "data", priors)
        coi = ((data or {}).get("rush_size") or {}).get("cost_over_income") or {}
        if round_payouts_ref is None:
            round_payouts_ref = float(load_bounds().get("fit", {}).get("round_payouts_ref", 7.0))
        kw: dict[str, Any] = {}
        if coi.get("p75") is not None:
            kw["rush_income_mult"] = round(float(coi["p75"]), 3)
        if coi.get("p50") is not None and round_payouts_ref > 0:
            kw["bank_frac"] = round(min(1.0, max(0.1, float(coi["p50"]) / round_payouts_ref)), 3)
        return replace(base, name=f"{base.name}+priors" if kw else base.name, **kw)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d.pop("name")
        return d

    # ---- the estimate ----
    def estimate(self, belief: "OpponentBelief", end_tick: int | None = None,
                 starts: Mapping[int, tuple[int, int]] | None = None, *,
                 monkey_town: bool | None = None) -> CashEstimate:
        """The opponent's cash for a rush at ``end_tick`` (default: the belief's last tick). A tick ahead needs
        ``starts`` (``checkpoints.round_start_ticks``) for the worst case and the projection."""
        from bloonsim.decision.checkpoints import opponent_bound_at

        now = int(belief.last_tick)
        end = now if end_tick is None else int(end_tick)
        ahead = end > now
        # bound / now: the cash upper bound exactly as before (planner._belief_bound); estimate: spending power
        c = belief.wealth() if self.mode == "estimate" else belief.cash()
        inc = belief.income()
        if ahead:
            if starts is None:
                raise ValueError("estimate ahead of the belief needs the round starts")
            worst, worst_inc = opponent_bound_at(belief, end, dict(starts), monkey_town=monkey_town)
        else:
            worst, worst_inc = float(c.hi), float(inc.hi)
        lo = max(0.0, float(c.lo))
        if self.mode == "bound":
            return CashEstimate(float(worst), float(worst_inc), lo, float(worst), self.name, end)
        if self.mode == "now":
            return CashEstimate(float(c.hi), float(inc.hi), lo, float(c.hi), self.name, now)
        i_est = float(inc.lo) + float(self.income_pos) * (float(inc.hi) - float(inc.lo))
        parts: list[tuple[str, float]] = [("income", i_est)]
        cap = float(c.hi)
        if self.rush_income_mult is not None:
            cap = min(cap, float(self.rush_income_mult) * i_est)
            parts.append(("rush_cap", float(self.rush_income_mult) * i_est))
        if self.sends_seen_lower:
            eco_cap = _eco_cap(belief, i_est)
            if eco_cap is not None:
                cap = min(cap, eco_cap)
                parts.append(("eco_cap", eco_cap))
        cash_now = min(max(cap, lo), float(c.hi))
        parts.append(("now", cash_now))
        total = cash_now
        if ahead:
            n = belief._payouts_between(now, end)
            banana = 0.0
            for r, (_, lt) in sorted(starts.items()):
                if now < lt < end:
                    banana += belief.per_round_hi(r)[0]
            proj = float(self.bank_frac) * (i_est * n + banana)
            parts.append(("banked", proj))
            total = cash_now + proj
            if self.rush_income_mult is not None:  # the rush-size cap holds at any horizon
                total = min(total, max(cash_now, float(self.rush_income_mult) * i_est))
        est = total * (1.0 + float(self.slack_frac))
        est = max(lo, min(est, float(worst)))
        return CashEstimate(float(est), float(min(i_est, worst_inc)), lo, float(worst), self.name, end, tuple(parts))

    def estimate_at_round(self, belief: "OpponentBelief", rnd: int) -> CashEstimate:
        """At the latest start of round ``rnd`` (the convention of the checkpoint schedule); ``rnd`` <= the belief's
        round: now."""
        from bloonsim.decision.checkpoints import round_start_ticks

        now_round = max(int(belief.round), 0)
        if rnd <= now_round:
            return self.estimate(belief)
        starts = round_start_ticks(belief.gd, belief.last_tick, now_round,
                                   belief.sends.round_starts.get(now_round), rnd)
        return self.estimate(belief, starts[rnd][1], starts)

    # ---- the reserve cap ----
    def reserve_cap(self, plan_cost: float, income: float, round_payouts: float) -> float | None:
        """The most the checkpoint reserve may keep (None = uncapped)."""
        caps = []
        if self.reserve_cap_frac is not None and plan_cost > 0:
            caps.append(float(self.reserve_cap_frac) * float(plan_cost))
        if self.reserve_cap_rounds is not None:
            caps.append(float(self.reserve_cap_rounds) * max(0.0, float(income)) * max(1.0, float(round_payouts)))
        return min(caps) if caps else None


def _eco_cap(belief: "OpponentBelief", income: float) -> float | None:
    """``income x (payouts since the earliest purchase of the latest eco send seen + 1)``, None without one."""
    last = None
    for w in belief.sends.waves:
        if not w.certain or not w.candidates or w.eco_hi <= 0:
            continue
        if last is None or w.buy_lo >= last.buy_lo:
            last = w
    if last is None:
        return None
    k = belief._payouts_between(int(last.buy_lo), int(belief.last_tick))
    return max(0.0, income) * (k + 1)


# ------------------------------------------------------------------------------------------------------------------
# the live player's cash and the config hook
# ------------------------------------------------------------------------------------------------------------------

def model_for(name: str | None) -> OpponentCashModel:
    """The model of a preset name (``SearchConfig.cash_bound`` / ``EvalConfig.cash_preset``), optionally with
    overrides for tuning runs: ``"lenient:slack_frac=0.3:reserve_cap_rounds=none"`` (``none`` = no cap)."""
    if not name or ":" not in name:
        return OpponentCashModel.preset(name)
    base, *over = name.split(":")
    m = OpponentCashModel.preset(base)
    types = {f.name: f.type for f in fields(OpponentCashModel)}
    kw: dict[str, Any] = {}
    for item in over:
        k, v = item.split("=", 1)
        if k not in types or k == "name":
            raise KeyError(f"no cash model parameter {k!r}")
        t = str(types[k])
        if v.lower() in ("none", "null"):
            kw[k] = None
        elif t.startswith("bool"):
            kw[k] = v.lower() in ("1", "true", "yes", "on")
        elif t.startswith("int"):
            kw[k] = int(v)
        elif t.startswith("float"):
            kw[k] = float(v)
        else:
            kw[k] = v
    return replace(m, name=name, **kw)


def live_cash(model: Any, cfg: Any) -> float:
    """The opponent cash the live finders plan with (``SearchConfig.cash_bound``): ``worst_case`` = the belief's
    spending-power bound x (1 + ``opp_cash_margin``) + ``opp_cash_abs`` (the behaviour before 2026-10-19); any
    other preset = its estimate now. The old ledger model (no interval) always gives its margin bound."""
    from bloonsim.decision.belief import OpponentBelief

    name = getattr(cfg, "cash_bound", "worst_case")
    if name == "worst_case" or not isinstance(model, OpponentBelief):
        return float(model.cash_hi(cfg.opp_cash_margin, cfg.opp_cash_abs))
    return float(model_for(name).estimate(model).cash)


def boost_mode(cfg: Any) -> str:
    """``"earliest"`` | ``"certain"``: when the opponent's Bloon Boost counts as available (the preset's ``powers``)."""
    name = getattr(cfg, "cash_bound", "worst_case")
    return model_for(name).powers


# ------------------------------------------------------------------------------------------------------------------
# leak tolerance
# ------------------------------------------------------------------------------------------------------------------

def tolerance_table(path: str | Path | None = None) -> dict[str, Any]:
    return dict(load_bounds(path)["leak_tolerance"])


def parse_lives_table(spec: str) -> list[tuple[int, int]]:
    """``"0:35,10:15,13:5,22:0"`` -> [(from_round, lives), ...] sorted by round."""
    out = []
    for item in str(spec).split(","):
        item = item.strip()
        if item:
            r0, n = item.split(":", 1)
            out.append((int(r0), int(n)))
    if not out:
        raise ValueError(f"empty leak tolerance table {spec!r}")
    return sorted(out)


def leak_tolerance(rnd: int, lives: int, *, table: str | None = None, path: str | Path | None = None) -> int:
    """Lives a rush may take at round ``rnd``: ``table`` (a ``"from_round:lives,..."`` string, e.g. a config
    override) else ``bounds.json`` ``leak_tolerance.lives``; the last entry whose from-round is <= ``rnd``, never
    more than ``max`` nor than ``lives - 1`` (a death is never tolerated)."""
    t = tolerance_table(path)
    rows = parse_lives_table(table if table is not None else t["lives"])
    tol = rows[0][1]
    for r0, n in rows:
        if int(rnd) >= r0:
            tol = n
    return max(0, min(int(t.get("max", 1000)), tol, int(lives) - 1))


def vuln_tolerance(cfg: Any, rnd: int, lives: int) -> int:
    """The live vulnerability finder's tolerance (``SearchConfig.leak_tolerance``): ``"table"`` = :func:`leak_tolerance`
    (the planner's table: both agree), ``"frac"`` = ``vuln_tolerance_frac`` x lives (the behaviour before
    2026-10-19)."""
    if getattr(cfg, "leak_tolerance", "frac") == "table":
        return min(int(cfg.threat_tolerance_max), leak_tolerance(rnd, lives))
    return max(0, min(int(cfg.threat_tolerance_max), int(int(lives) * float(cfg.vuln_tolerance_frac))))


# ------------------------------------------------------------------------------------------------------------------
# CLI: show the presets, fit from the real-match priors
# ------------------------------------------------------------------------------------------------------------------

def _main(argv: Sequence[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(prog="python -m bloonsim.decision.bounds")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("show", help="print the presets and the leak tolerance table")
    f = sub.add_parser("fit", help="fit the lenient preset from the real-match priors (priors.json)")
    f.add_argument("--dataset", default=None, help="dataset dir (default game_data/datasets/real_matches)")
    f.add_argument("--group", default=None, help="priors group (default: Assault/BoostsOnly if present, else the "
                                                 "first group)")
    f.add_argument("--write", action="store_true", help="write the fitted values into bounds.json")
    a = ap.parse_args(argv)
    if a.cmd == "show":
        d = load_bounds()
        for name in d["presets"]:
            print(name, json.dumps(OpponentCashModel.preset(name).to_dict()))
        print("leak_tolerance", json.dumps(d["leak_tolerance"]["lives"]))
        return 0
    from bloonsim.trace.dataset import default_dataset_dir
    from bloonsim.trace.dataset_tables import OpponentPriors

    ds = Path(a.dataset) if a.dataset else default_dataset_dir()
    raw = json.loads((ds / "priors.json").read_text(encoding="utf-8"))
    groups = sorted(raw["groups"])
    group = a.group or next((g for g in groups if g.startswith("Assault")), groups[0])
    pri = OpponentPriors(raw["groups"][group], group)
    m = OpponentCashModel.from_priors(pri)
    print(f"group {group}: rush_income_mult {m.rush_income_mult} bank_frac {m.bank_frac} "
          f"(rush_size {json.dumps(pri.data.get('rush_size'))})")
    if a.write:
        d = json.loads(BOUNDS_PATH.read_text(encoding="utf-8"))
        d["presets"]["lenient"]["rush_income_mult"] = m.rush_income_mult
        d["presets"]["lenient"]["bank_frac"] = m.bank_frac
        n = (pri.data.get("rush_size") or {}).get("cost_over_income", {}) or {}
        d["fit"]["source"] = f"{ds.name}/priors.json group {group}, {n.get('n', 0)} rushes"
        BOUNDS_PATH.write_text(json.dumps(d, indent=1) + "\n", encoding="utf-8")
        clear_cache()
        print("wrote", BOUNDS_PATH)
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
