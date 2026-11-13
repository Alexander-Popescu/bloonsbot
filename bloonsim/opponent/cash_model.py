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

  1. income ``i = income_lo + income_pos x (income_hi - income_lo)`` (exact when the income is shown);
  2. cash now, **measurement side** (the Observation carries the opponent's cash: ``VisibilityConfig.opponent_cash``
     EXACT, the live memory reader): the shown value plus at most the income of the payouts since its age
     (``belief.measured_cash``); no cap, no eco rule, no slack;
     **interval side** (hidden cash: headless harness default, screen fallback): ``clip(rush_income_mult x i,
     cash_lo, cash_hi)``: a banking opponent holds at most that many payouts of its income; with
     ``sends_seen_lower`` an eco send seen on our track caps it further at ``i x (payouts since its earliest
     purchase + 1)``: an opponent that is still sending eco is spending its income. Eco send = every candidate
     buys >= ``eco_send_min_ratio`` income per dollar and it does not spend a bank (``belief.eco_rule``: after
     ``bank_k`` payouts without an eco send, the eco-ratio waves of that RushDetector cluster, up to the banked
     amount, are a rush); a rush moves the interval's upper bound down by its price, never the eco cap;
  3. at a tick ahead: **measured** (the design of record since 2026-10-19: the live bot reads the opponent's cash
     and income from memory, ``VisibilityConfig.memory()``, and the harness plays under it): the exact value plus
     ``income x payouts`` until then (and the visible farms' bananas), no cap, no slack, no behaviour prior;
     **interval** (hidden cash, legacy): plus ``bank_frac`` of the estimated income (and the bananas) until then,
     the total again at most ``max(now, rush_income_mult x i)``;
  4. hidden cash only: times ``1 + slack_frac``; then clipped to ``[cash_lo, worst case]``;
  5. banking regime (hidden cash only, from round ``bank_min_round``): ``p`` = payouts since the last
     eco send seen, at most ``cash_hi / i``; from ``bank_k`` the estimate moves linearly toward the worst case,
     reaching it at ``bank_k_full``; the regime (``eco`` / ``banking:<p>``; ``exact`` on the measured path) is in
     every :class:`CashEstimate`.
  6. [train-optype-hooks] with an opponent-type posterior (``estimate(type_posterior=)``; the player's
     ``belief.type_view`` for the live estimate, :class:`TypedCashModel` for the checkpoint schedule; behaviour
     ``optype.bounds``): the maximum over the plausible types of the estimate under ``bounds.json`` ``by_type``
     (version 4; :func:`by_type`, :meth:`OpponentCashModel.typed_estimate`, DESIGN §9.5). Absent: steps 1-5 exactly.

* ``powers``: ``"earliest"`` gives the opponent its Bloon Boost at the belief's earliest ready time (worst case);
  ``"certain"`` only once it is surely off cooldown (uses left, latest ready time).
* ``horizon_rounds``: how many rounds before a checkpoint the planner's adversary starts banking (0 = judged at the
  checkpoint itself, from the belief there).
* ``reserve_cap_frac`` / ``reserve_cap_rounds``: the checkpoint reserve R(t) is capped at that fraction of the
  plan's cost and at that many rounds of our income (eco freezes for at most about one round); ``None`` = uncapped.

Every :class:`CashEstimate` carries the preset that produced it. Presets live in ``bounds.json`` next to this module
(loaded once; no ``hash()``); :meth:`OpponentCashModel.from_priors` fills ``rush_income_mult``, ``bank_k`` and
``bank_frac`` (:data:`FITTED`) from the real-match priors (``bloonsim.trace.dataset_tables.OpponentPriors``), and ``python -m bloonsim.opponent.cash_model fit``
writes them into ``bounds.json`` (the fit procedure is in DESIGN section 9). [pro-priors] ``fit --loo`` prints the
leave-one-match-out table (``dataset_tables.loo_fit``); ``fit --write`` runs it first and writes only for an Assault /
Boosts Only group with coverage >= :data:`LOO_MIN_COVERAGE` and fold spread <= :data:`LOO_MAX_SPREAD`
(docs/data/PRO_DATA_TO_DEFAULTS.md sections 4.2 and 5). [pro-rooms] Both read the pro arena rooms'
matches by default (``pro_priors.json``; ``--loo`` over :func:`pro_room_matches`); ``--all-rooms`` reads every human
match (``priors.json``).

The leak tolerance (lives a rush may take at a round before a checkpoint counts as broken) is **ours**, not the
opponent's: since branch ``act-behaviour`` it lives in the behaviour file (``behaviour/behaviours/default.json``
``leak_tolerance``, :mod:`bloonsim.behaviour.spec`) with the other policy blocks that used to be in
``bounds.json`` (``spend_policy``, ``power_policy``, ``lattice_policy``). :func:`load_bounds` keeps serving those four
keys from the default behaviour, so :func:`leak_tolerance` / :func:`tolerance_table` (the planner's judge, the live
vulnerability finder) read as before; a non-default behaviour reaches the live player through the
``SearchConfig.leak_tolerance_lives`` alias, not through this module.

Decision code: reads only the belief (built from the Observation).
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Mapping, Sequence

if TYPE_CHECKING:
    from bloonsim.opponent.interval_belief import OpponentBelief

BOUNDS_PATH = Path(__file__).with_name("bounds.json")
PRESETS = ("worst_case", "lenient", "exact_now")
MODES = ("bound", "now", "estimate")
POWERS = ("earliest", "certain")
#: which side of the model each parameter belongs to (DESIGN 9.1): MEASUREMENT parameters shape "now" when the
#: opponent's cash is shown (none: the value itself, aged by ``belief.latency_s``); INTERVAL parameters shape "now"
#: only when the cash is hidden; BEHAVIOUR parameters are the prior on what they will hold (projection ahead and the
#: banking regime, both sides); POLICY parameters are ours (the reserve), not the opponent's
MEASUREMENT_PARAMS: tuple[str, ...] = ()
INTERVAL_PARAMS = ("income_pos", "rush_income_mult", "sends_seen_lower", "eco_send_min_ratio", "slack_frac")
BEHAVIOUR_PARAMS = ("rush_income_mult", "bank_frac", "horizon_rounds", "powers", "banking", "bank_k", "bank_k_full",
                    "bank_min_round", "eco_send_min_ratio")
POLICY_PARAMS = ("reserve_cap_frac", "reserve_cap_rounds")
#: fitted by ``from_priors`` / ``fit --write``; every other parameter is not identifiable from match records
FITTED = ("rush_income_mult", "bank_k", "bank_k_full", "bank_frac")

_LOADED: list[tuple[str, dict[str, Any]]] = []  # (path, data): loaded once per path (no hash())


def load_bounds(path: str | Path | None = None) -> dict[str, Any]:
    """The parsed ``bounds.json`` (cached per path) plus, for compatibility, the policy blocks that moved to the
    default behaviour (``behaviour.POLICY_BLOCKS``: ``leak_tolerance``, ``spend_policy``, ``power_policy``,
    ``lattice_policy``) when the file no longer has them."""
    p = str(Path(path) if path is not None else BOUNDS_PATH)
    for k, d in _LOADED:
        if k == p:
            return d
    d = json.loads(Path(p).read_text(encoding="utf-8"))
    from bloonsim.behaviour.spec import POLICY_BLOCKS, load_behaviour

    if any(k not in d for k in POLICY_BLOCKS):
        blocks = load_behaviour("default").policy_blocks()
        for k in POLICY_BLOCKS:
            d.setdefault(k, blocks[k])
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
    #: the behaviour regime: "eco" (the lenient prior) or "banking:<payouts>" (no eco send seen for that many
    #: payouts: the estimate moves toward the worst case); "exact" for a measured cash in estimate mode (no prior);
    #: "bound" / "now" for those modes
    regime: str = "eco"
    #: where "now" came from: "measured" (the opponent's cash shown in the Observation, e.g. the live memory
    #: reader) or "interval" (hidden cash: the belief's interval and the lenient caps)
    source: str = "interval"
    #: [train-optype-hooks] the opponent type whose ``by_type`` preset set a typed estimate ("" = untyped, or the
    #: typed maximum equalled the untyped estimate, which is then returned as is). Not in ``regime`` (the
    #: signatures parse that string) and not serialised by ``declog.clean`` (``record=False``): the decision
    #: record's ``optype`` group carries it
    type: str = field(default="", metadata={"record": False})

    def describe(self) -> str:
        return (f"{self.preset} [{self.source}, {self.regime}{'|type:' + self.type if self.type else ''}]: "
                f"${self.cash:.0f} in [{self.lo:.0f}, {self.hi:.0f}] "
                f"inc {self.income:.0f} " + " ".join(f"{k}={v:.0f}" for k, v in self.parts))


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
    # the eco rule (hidden cash: which seen waves cap the estimate; both sides: the banking statistic)
    eco_send_min_ratio: float = 0.035
    # the banking regime (behaviour prior; both sides)
    banking: bool = True
    bank_k: float = 2.0
    bank_k_full: float = 6.0
    bank_min_round: int = 6

    def __post_init__(self) -> None:
        if self.mode not in MODES:
            raise ValueError(f"cash model mode {self.mode!r} (one of {MODES})")
        if self.powers not in POWERS:
            raise ValueError(f"cash model powers {self.powers!r} (one of {POWERS})")
        if self.bank_k_full <= self.bank_k:
            raise ValueError(f"cash model bank_k_full {self.bank_k_full} must exceed bank_k {self.bank_k}")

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
    def from_priors(cls, priors: Any, base: "OpponentCashModel | None" = None, *,
                    quantile: str = "p75") -> "OpponentCashModel":
        """The lenient model with the real-match fit (``priors``: a ``dataset_tables.OpponentPriors`` or its group
        dict; table ``priors.json`` -> group -> ``rush_size``, built by ``dataset_tables.build_priors`` from the
        ``rushes`` table):

        * ``rush_income_mult`` = p75 of ``cash_over_income`` (the sender's cash at the rush's first send over its
          income then: what they HAD, not what they spent; ``cost / income`` is truncated below 1 by the rush
          definition and is not used);
        * ``bank_k`` = median of ``bank_payouts`` (payouts between the sender's last eco send, eco per dollar >=
          ``eco_send_min_ratio``, and the rush's first send; rushes with no earlier eco send are left out),
          at least 1;
        * ``bank_frac`` = median of ``bank_rate`` (cash gained between that eco send and the rush over income x
          those payouts: the share of income they banked), clipped to [0.1, 1].

        ``quantile`` (``bounds fit --quantile``, 2026-10-31): the ``cash_over_income`` quantile that sets
        ``rush_income_mult`` (``p75`` as designed, ``p90`` for a bound that covers more of pro play; on the 2026-10-31
        pro dataset p75 x (1 + slack 0.15) covered 0.79-0.80 of held-out rushes, below the 0.85 gate by construction).

        A statistic missing from the priors (an older ``priors.json``) keeps ``base``. Not fitted (not identifiable
        from match records, DESIGN 9.4): ``income_pos``, ``slack_frac``, ``horizon_rounds``, ``powers``,
        ``reserve_cap_*``, ``eco_send_min_ratio``, ``bank_k_full``, ``bank_min_round``."""
        base = base or cls.preset("lenient")
        data = getattr(priors, "data", priors)
        rs = (data or {}).get("rush_size") or {}
        coi = rs.get("cash_over_income") or {}
        bp = rs.get("bank_payouts") or {}
        br = rs.get("bank_rate") or {}
        kw: dict[str, Any] = {}
        if coi.get(quantile) is not None:
            kw["rush_income_mult"] = round(float(coi[quantile]), 3)
        if bp.get("p50") is not None:
            k = max(1.0, round(float(bp["p50"]), 1))
            kw["bank_k"] = k
            if base.bank_k_full <= k:
                kw["bank_k_full"] = k + (base.bank_k_full - base.bank_k)
        if br.get("p50") is not None:
            kw["bank_frac"] = round(min(1.0, max(0.1, float(br["p50"]))), 3)
        return replace(base, name=f"{base.name}+priors" if kw else base.name, **kw)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d.pop("name")
        return d

    # ---- the estimate ----
    def estimate(self, belief: "OpponentBelief", end_tick: int | None = None,
                 starts: Mapping[int, tuple[int, int]] | None = None, *,
                 monkey_town: bool | None = None, type_posterior: Any = None) -> CashEstimate:
        """The opponent's cash for a rush at ``end_tick`` (default: the belief's last tick). A tick ahead needs
        ``starts`` (``checkpoints.round_start_ticks``) for the worst case and the projection.

        [train-optype-hooks] ``type_posterior`` (an ``optype_hooks.TypeView``, a ``TypePosterior`` or K floats;
        None = today's estimate exactly): in ``estimate`` mode with a ``by_type`` table for this preset
        (:func:`by_type`), the estimate under every plausible type's overrides and the **maximum** of them (the
        most cash any plausible opponent holds; DESIGN §9.5): :meth:`typed_estimate`."""
        base = self._estimate(belief, end_tick, starts, monkey_town=monkey_town)
        if type_posterior is None or self.mode != "estimate":
            return base
        return self.typed_estimate(belief, end_tick, starts, monkey_town=monkey_town, type_posterior=type_posterior,
                                   base=base)

    def typed_estimate(self, belief: "OpponentBelief", end_tick: int | None = None,
                       starts: Mapping[int, tuple[int, int]] | None = None, *, monkey_town: bool | None = None,
                       type_posterior: Any, base: CashEstimate | None = None) -> CashEstimate:
        """The typed estimate (plan §3.5 (a), §4.6). For every plausible type ``t`` (``TypeView.plausible``: ``p_t
        >= floor``, plus the untyped preset when those hold less than ``1 - floor``) the estimate with
        ``by_type[t]``'s overrides of ``rush_income_mult`` / ``bank_frac`` / ``bank_k`` / ``bank_k_full`` (hidden
        cash: the whole estimate moves; measured cash: "now" is the shown value, only the projection ahead moves:
        ``bank_frac`` x every payout until then, at most every payout, today's measured projection); the result is
        their maximum. Invariants (``tests/behaviour/test_optype_hooks.py``): never below the belief's ``lo`` nor the
        measured cash, never above the worst case (every per-type estimate is clipped as today's), a uniform
        posterior or ``floor = 0`` on the measured path = today's, ``eco_rusher`` (an empty entry) = today's. When
        the maximum equals today's estimate, today's object is returned (no type tag); else the result carries
        ``type`` and ``parts`` ``type_floor``."""
        from bloonsim.behaviour.optype_hooks import view_of

        if base is None:
            base = self._estimate(belief, end_tick, starts, monkey_town=monkey_town)
        table = by_type(self.name)
        if not table or self.mode != "estimate":
            return base
        view = view_of(type_posterior)
        parts = dict(base.parts)
        if base.source == "measured" and "projected" not in parts:
            return base  # measured "now": the shown value, no prior moves it
        best: CashEstimate | None = None
        best_t = ""
        for t in view.plausible():
            over = table.get(t) or {}
            scale = over.get("bank_frac")
            frac = None if scale is None else min(1.0, max(0.0, float(scale)))
            if base.source == "measured":
                # the measured path differs per type only in the projection's share (what ``_estimate`` with
                # ``measured_frac`` computes, the same float operations): no second estimate
                if frac is None:
                    e = base
                else:
                    proj = parts["projected"] * float(frac)
                    cash = max(base.lo, min(parts["now"] + proj, base.hi))
                    e = replace(base, cash=float(cash),
                                parts=tuple((k, proj if k == "projected" else v) for k, v in base.parts))
            else:
                m = self._typed_model(over)
                e = base if (m is self and frac is None) else m._estimate(belief, end_tick, starts,
                                                                          monkey_town=monkey_town, measured_frac=frac)
            if best is None or e.cash > best.cash:
                best, best_t = e, t
        if best is None or best.cash == base.cash:
            return base
        return replace(best, parts=best.parts + (("type_floor", float(view.floor)),), type=best_t)

    def _typed_model(self, over: Mapping[str, Any]) -> "OpponentCashModel":
        """This model with a ``by_type`` entry's overrides (``bank_k_full`` moves with ``bank_k`` when the entry
        leaves it below, as :meth:`from_priors`); ``self`` for an empty entry. ``horizon_rounds`` is the planner's
        (not read by the estimate)."""
        kw: dict[str, Any] = {}
        for k in ("rush_income_mult", "bank_frac", "bank_k", "bank_k_full", "horizon_rounds"):
            if k in over:
                kw[k] = int(over[k]) if k == "horizon_rounds" else float(over[k])
        if not kw:
            return self
        bk = kw.get("bank_k", self.bank_k)
        if "bank_k_full" not in kw and self.bank_k_full <= bk:
            kw["bank_k_full"] = bk + (self.bank_k_full - self.bank_k)
        return replace(self, **kw)

    def _estimate(self, belief: "OpponentBelief", end_tick: int | None = None,
                  starts: Mapping[int, tuple[int, int]] | None = None, *,
                  monkey_town: bool | None = None, measured_frac: float | None = None) -> CashEstimate:
        """Today's estimate (the module docstring); ``measured_frac`` (typed only): the share of every payout until
        ``end_tick`` the measured projection adds (None = all of it, today's)."""
        from bloonsim.economy.checkpoints import opponent_bound_at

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
        measured = getattr(belief, "cash_seen", None) is not None
        source = "measured" if measured else "interval"
        if self.mode == "bound":
            return CashEstimate(float(worst), float(worst_inc), lo, float(worst), self.name, end, regime="bound",
                                source=source)
        if self.mode == "now":
            return CashEstimate(float(c.hi), float(inc.hi), lo, float(c.hi), self.name, now, regime="now",
                                source=source)
        i_est = float(inc.lo) + float(self.income_pos) * (float(inc.hi) - float(inc.lo))
        parts: list[tuple[str, float]] = [("income", i_est)]
        if measured:
            # measurement side: the shown value (+ the income since its age), no cap, no eco rule, no slack
            cash_now = float(c.hi)
            parts.append(("measured", cash_now))
        else:
            cap = float(c.hi)
            if self.rush_income_mult is not None:
                cap = min(cap, float(self.rush_income_mult) * i_est)
                parts.append(("rush_cap", float(self.rush_income_mult) * i_est))
            if self.sends_seen_lower:
                eco_cap = self.eco_cap(belief, i_est)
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
            if measured:
                # the design of record (DESIGN 9 "Visible cash"): the exact value plus every payout of the exact
                # income until then (and the visible farms' bananas): what they hold if they spend nothing
                proj = i_est * n + banana
                if measured_frac is not None:  # [train-optype-hooks] a typed estimate: that type's banked share
                    proj = proj * float(measured_frac)
                parts.append(("projected", proj))
            else:
                proj = float(self.bank_frac) * (i_est * n + banana)
                parts.append(("banked", proj))
            total = cash_now + proj
            if self.rush_income_mult is not None and not measured:  # the rush-size cap holds at any horizon
                total = min(total, max(cash_now, float(self.rush_income_mult) * i_est))
        est = total if measured else total * (1.0 + float(self.slack_frac))
        est = max(lo, min(est, float(worst)))
        if measured:  # no behaviour prior on the visible path: no banking regime
            return CashEstimate(float(est), float(min(i_est, worst_inc)), lo, float(worst), self.name, end,
                                tuple(parts), regime="exact", source=source)
        regime, w, p = self.regime(belief, i_est, float(c.hi))
        if w > 0.0:
            parts.append(("lenient", est))
            est = est + w * (max(est, float(worst)) - est)
        if p is not None:
            parts.append(("bank_payouts", float(p)))
        return CashEstimate(float(est), float(min(i_est, worst_inc)), lo, float(worst), self.name, end, tuple(parts),
                            regime=regime, source=source)

    # ---- the behaviour regime and the eco rule ----
    def regime(self, belief: "OpponentBelief", income: float, cash_hi: float) -> tuple[str, float, float | None]:
        """``(regime, weight, payouts)``: ``payouts`` = payouts since the last eco send seen
        (``belief.payouts_since_eco_send``; before any: since the match start), capped by the payouts' worth of
        cash they can hold (``cash_hi / income``: an opponent that spends on towers instead of eco is not banking);
        from ``bank_k`` the regime is ``banking:<payouts>`` and the estimate moves toward the worst case with
        ``weight = (payouts - bank_k) / (bank_k_full - bank_k)`` clipped to [0, 1]. Before round
        ``bank_min_round`` (no eco sends yet in human play) or with ``banking`` off: ``"eco"``, weight 0. Before any
        eco send the count runs from the first tick the belief watched (``belief.payouts_observed``: the match start,
        or a late start's tick, which has not watched them bank since tick 0)."""
        if not self.banking or int(getattr(belief, "round", 0)) < int(self.bank_min_round):
            return "eco", 0.0, None
        p = belief.payouts_since_eco_send(self.eco_send_min_ratio, self.bank_k, self.bank_min_round)
        if p is None:
            p = belief.payouts_observed()
        p_eff = float(p)
        if income > 0:
            p_eff = min(p_eff, max(0.0, float(cash_hi)) / float(income))
        if p_eff < float(self.bank_k):
            return "eco", 0.0, p_eff
        w = min(1.0, max(0.0, (p_eff - float(self.bank_k)) / (float(self.bank_k_full) - float(self.bank_k))))
        return f"banking:{int(p_eff)}", w, p_eff

    def eco_cap(self, belief: "OpponentBelief", income: float) -> float | None:
        """Hidden cash only: ``income x (payouts since the earliest purchase of the latest eco send seen + 1)``,
        None without one. An eco send is a wave whose every candidate buys >= ``eco_send_min_ratio`` income per
        dollar and that does not spend a bank (``belief.eco_rule``); a rush does not move this cap, its price comes
        off the interval's upper bound (the belief subtracts every seen wave's cost)."""
        k = belief.payouts_since_eco_send(self.eco_send_min_ratio, self.bank_k, self.bank_min_round)
        if k is None:
            return None
        return max(0.0, income) * (k + 1)

    def estimate_at_round(self, belief: "OpponentBelief", rnd: int, *, type_posterior: Any = None) -> CashEstimate:
        """At the latest start of round ``rnd`` (the convention of the checkpoint schedule); ``rnd`` <= the belief's
        round: now."""
        from bloonsim.economy.checkpoints import round_start_ticks

        now_round = max(int(belief.round), 0)
        if rnd <= now_round:
            return self.estimate(belief, type_posterior=type_posterior)
        starts = round_start_ticks(belief.gd, belief.last_tick, now_round,
                                   belief.sends.round_starts.get(now_round), rnd)
        return self.estimate(belief, starts[rnd][1], starts, type_posterior=type_posterior)

    # ---- the reserve cap ----
    def reserve_cap(self, plan_cost: float, income: float, round_payouts: float) -> float | None:
        """The most the checkpoint reserve may keep (None = uncapped)."""
        caps = []
        if self.reserve_cap_frac is not None and plan_cost > 0:
            caps.append(float(self.reserve_cap_frac) * float(plan_cost))
        if self.reserve_cap_rounds is not None:
            caps.append(float(self.reserve_cap_rounds) * max(0.0, float(income)) * max(1.0, float(round_payouts)))
        return min(caps) if caps else None


# ------------------------------------------------------------------------------------------------------------------
# [train-optype-hooks] the per-type presets (bounds.json version 4, plan §4.6)
# ------------------------------------------------------------------------------------------------------------------

def by_type(preset: str | None = None, path: str | Path | None = None) -> dict[str, dict[str, Any]]:
    """``bounds.json`` ``by_type[<preset>]`` (the preset's base name: ``"lenient:slack_frac=0.3"`` -> ``lenient``):
    type -> overrides of :data:`optype_hooks.BY_TYPE_KEYS`; {} for a preset without one (``worst_case``,
    ``exact_now``). The block sits beside ``presets`` (not inside a preset) so the presets' hashes (``champions.json``
    champion 0, ``declog.opponent_model_hash``) are those of version 3."""
    d = load_bounds(path)
    base = str(preset or d.get("default_preset", "lenient")).split(":")[0]
    table = (d.get("by_type") or {}).get(base) or {}
    return {str(t): {k: v for k, v in dict(v).items() if k not in ("doc", "note")} for t, v in table.items()
            if not str(t).startswith(("doc", "note"))}


@dataclass(frozen=True, slots=True)
class TypedCashModel:
    """An :class:`OpponentCashModel` bound to a type view (``optype_hooks.TypeView``): what the player hands the
    checkpoint schedule (``reserve_schedule(cash_model=)``) when ``optype.bounds`` is on. ``estimate`` /
    ``estimate_at_round`` pass the view; every other attribute is the model's."""

    model: OpponentCashModel
    view: Any

    def __getattr__(self, name: str) -> Any:
        return getattr(self.model, name)

    def estimate(self, belief: "OpponentBelief", end_tick: int | None = None,
                 starts: Mapping[int, tuple[int, int]] | None = None, *, monkey_town: bool | None = None,
                 type_posterior: Any = None) -> CashEstimate:
        return self.model.estimate(belief, end_tick, starts, monkey_town=monkey_town,
                                   type_posterior=self.view if type_posterior is None else type_posterior)

    def estimate_at_round(self, belief: "OpponentBelief", rnd: int, *, type_posterior: Any = None) -> CashEstimate:
        return self.model.estimate_at_round(belief, rnd,
                                            type_posterior=self.view if type_posterior is None else type_posterior)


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


def live_estimate(model: Any, cfg: Any) -> CashEstimate | None:
    """The estimate behind :func:`live_cash` (regime and source for the think traces); None for ``worst_case`` or
    the old ledger model (their cash is the margin bound)."""
    from bloonsim.opponent.interval_belief import OpponentBelief

    from bloonsim.analysis import _core

    name = getattr(cfg, "cash_bound", "worst_case")
    if name == "worst_case" or not isinstance(model, OpponentBelief):
        return None
    cm = model_for(name)
    # [train-optype-hooks] the player's type view (``SearchPlayer`` sets ``belief.type_view`` once per threat think
    # when ``optype.bounds`` is on; absent = today's estimate): every live consumer reads the same typed estimate
    view = getattr(model, "type_view", None)
    if not _core.FAST_PATHS:
        return cm.estimate(model) if view is None else cm.estimate(model, type_posterior=view)
    # [dec-overhead] one estimate per belief update (6-7 calls per decision read the same one): the belief changes
    # only in ``OpponentBelief.update`` (its ``_version``), the estimate is a function of the belief and the model
    key = (getattr(model, "_version", None), int(model.last_tick), cm)
    if view is not None:
        key = key + (view,)
    memo = getattr(model, "_live_memo", None)
    if key[0] is not None and memo is not None and memo[0] == key:
        return memo[1]
    est = cm.estimate(model) if view is None else cm.estimate(model, type_posterior=view)
    model._live_memo = (key, est)
    return est


def live_regime(model: Any, cfg: Any) -> str:
    """The regime of the live estimate for reports: ``eco`` / ``banking:<payouts>``, ``bound`` for the margin
    bound; prefixed ``measured:`` when the opponent's cash was shown."""
    e = live_estimate(model, cfg)
    if e is None:
        return "bound"
    return ("measured:" if e.source == "measured" else "") + e.regime


def live_cash(model: Any, cfg: Any) -> float:
    """The opponent cash the live finders plan with (``SearchConfig.cash_bound``): ``worst_case`` = the belief's
    spending-power bound x (1 + ``opp_cash_margin``) + ``opp_cash_abs`` (the behaviour before 2026-10-19); any
    other preset = its estimate now. The old ledger model (no interval) always gives its margin bound."""
    e = live_estimate(model, cfg)
    if e is None:
        return float(model.cash_hi(cfg.opp_cash_margin, cfg.opp_cash_abs))
    return float(e.cash)


def boost_mode(cfg: Any) -> str:
    """``"earliest"`` | ``"certain"``: when the opponent's Bloon Boost counts as available (the preset's ``powers``)."""
    name = getattr(cfg, "cash_bound", "worst_case")
    return model_for(name).powers


# ------------------------------------------------------------------------------------------------------------------
# leak tolerance
# ------------------------------------------------------------------------------------------------------------------

def tolerance_table(path: str | Path | None = None) -> dict[str, Any]:
    """The default behaviour's ``leak_tolerance`` block (``lives`` table, ``max``), through :func:`load_bounds`."""
    return dict(load_bounds(path)["leak_tolerance"])


def leak_tolerance(rnd: int, lives: int, *, table: str | None = None, path: str | Path | None = None) -> int:
    """Lives a rush may take at round ``rnd``: ``table`` (a ``"from_round:lives,..."`` string, e.g.
    ``SearchConfig.leak_tolerance_lives``) else ``bounds.json`` ``leak_tolerance.lives``, parsed by the one parser
    ``config.leak_tolerance``; never more than ``max`` nor than ``lives - 1`` (a death is never tolerated)."""
    from bloonsim.behaviour.config import leak_tolerance as parse

    t = tolerance_table(path)
    tol = parse(table if table is not None else str(t["lives"]), int(rnd))
    return max(0, min(int(t.get("max", 1000)), tol, int(lives) - 1))


def vuln_tolerance(cfg: Any, rnd: int, lives: int) -> int:
    """The live vulnerability finder's tolerance (``SearchConfig.leak_tolerance_lives``): None = the bounds.json
    table (the planner's judge reads the same one), a string = that table, ``""`` = ``vuln_tolerance_frac`` x lives
    (the behaviour before 2026-10-19); capped by ``threat_tolerance_max`` and lives - 1."""
    table = getattr(cfg, "leak_tolerance_lives", "")
    if table is None or str(table).strip():
        return min(int(cfg.threat_tolerance_max), leak_tolerance(rnd, lives, table=table))
    return max(0, min(int(cfg.threat_tolerance_max), int(int(lives) * float(cfg.vuln_tolerance_frac))))


# ------------------------------------------------------------------------------------------------------------------
# CLI: show the presets, fit from the real-match priors
# ------------------------------------------------------------------------------------------------------------------

def _main(argv: Sequence[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(prog="python -m bloonsim.opponent.cash_model")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("show", help="print the presets and the leak tolerance table")
    f = sub.add_parser("fit", help="fit the lenient preset from the real-match pro priors (pro_priors.json)")
    f.add_argument("--dataset", default=None, help="dataset dir (default game_data/datasets/real_matches)")
    f.add_argument("--all-rooms", action="store_true",
                   help="every human match (priors.json; --loo over every room) instead of the pro arena rooms "
                        "(pro_priors.json; --loo over the matches in dataset_tables.PRO_ROOMS_EXACT rooms)")
    f.add_argument("--group", default=None, help="priors group (default: Assault/BoostsOnly if present, else the "
                                                 "first group)")
    f.add_argument("--write", action="store_true",
                   help="write the fitted values into bounds.json (Assault / Boosts Only groups only; runs the "
                        "--loo check first and refuses below its thresholds)")
    f.add_argument("--loo", action="store_true",
                   help="leave-one-match-out fit over matches.jsonl: per-fold table, coverage, fold spread")
    f.add_argument("--min-coverage", type=float, default=LOO_MIN_COVERAGE,
                   help=f"--write refuses below this leave-one-out coverage (default {LOO_MIN_COVERAGE})")
    f.add_argument("--max-spread", type=float, default=LOO_MAX_SPREAD,
                   help=f"--write refuses when a gated parameter's fold spread exceeds this (default "
                        f"{LOO_MAX_SPREAD}; gated: {', '.join(LOO_SPREAD_PARAMS)})")
    f.add_argument("--quantile", default="p75", choices=("p50", "p75", "p90"),
                   help="the cash_over_income quantile that sets rush_income_mult (default p75, the design; p90 covers "
                        "more of pro play: on 2026-10-31 p75 covered 0.79-0.80 of held-out pro rushes)")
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
    if a.loo or a.write:
        return _fit_loo(ds, a.group, write=a.write, min_coverage=a.min_coverage, max_spread=a.max_spread,
                        pro=not a.all_rooms, quantile=a.quantile)
    raw = json.loads((ds / ("priors.json" if a.all_rooms else "pro_priors.json")).read_text(encoding="utf-8"))
    groups = sorted(raw["groups"])
    group = a.group or next((g for g in groups if g.startswith("Assault")), groups[0])
    pri = OpponentPriors(raw["groups"][group], group)
    m = OpponentCashModel.from_priors(pri, quantile=a.quantile)
    print(f"group {group}: rush_income_mult {m.rush_income_mult} bank_frac {m.bank_frac} bank_k {m.bank_k} "
          f"bank_k_full {m.bank_k_full} (rush_size {json.dumps(pri.data.get('rush_size'))})")
    return 0


#: [pro-priors] the leave-one-match-out gate of ``bounds fit --write`` (docs/data/PRO_DATA_TO_DEFAULTS.md
#: section 4.2): pooled held-out coverage at least this (the ``slack_frac`` rule targets about 90 %)
LOO_MIN_COVERAGE = 0.85
#: ... and the fitted parameter's relative spread over the folds ((max - min) / median) at most this
LOO_MAX_SPREAD = 0.20
#: the parameters the spread gate reads (``bank_k`` is rounded to 0.1 with a floor of 1 and ``bank_k_full`` moves
#: with it; ``bank_frac`` is biased by Economy powers on Arena data: reported, not gated)
LOO_SPREAD_PARAMS = ("rush_income_mult",)


def writable_group(group: str | None) -> bool:
    """The fit is written only from an Assault / Boosts Only group (``<mode>/<ruleset>`` = ``Assault/...BoostsOnly``;
    section 5 of the pro-data design: Arena data build the book and the opening order, Assault data fit the
    economy)."""
    if not group or "/" not in group:
        return False
    mode, ruleset = group.split("/", 1)
    return mode == "Assault" and ruleset.endswith("BoostsOnly")


def loo_verdict(res: Mapping[str, Any], *, min_coverage: float = LOO_MIN_COVERAGE,
                max_spread: float = LOO_MAX_SPREAD) -> list[str]:
    """Why ``--write`` refuses the leave-one-out result ``res`` (``dataset_tables.loo_fit``); [] = accepted. A
    missing coverage (no scored rush) or a missing spread of a gated parameter (fewer than two trained folds) is a
    refusal: the fit is not validated."""
    why: list[str] = []
    cov = res.get("coverage")
    if cov is None:
        why.append("no held-out rush scored")
    elif float(cov) < float(min_coverage):
        why.append(f"coverage {float(cov):.3f} < {float(min_coverage):.3f}")
    for k in LOO_SPREAD_PARAMS:
        s = (res.get("spread") or {}).get(k)
        if s is None:
            why.append(f"{k} spread unknown (fewer than two trained folds)")
        elif float(s) > float(max_spread):
            why.append(f"{k} spread {float(s):.3f} > {float(max_spread):.3f}")
    return why


def _fmt(x: Any, nd: int = 3) -> str:
    return "-" if x is None else (f"{x:.{nd}f}" if isinstance(x, float) else str(x))


def loo_table(res: Mapping[str, Any]) -> str:
    """The printed leave-one-out table: one line per held-out match, then the pooled summary and the full fit."""
    cols = ("held-out", "train", "rushes", "covered", "cov", "bank", "rush_income_mult", "bank_k", "bank_frac")
    rows = [cols]
    for f in res.get("folds", []):
        p = f["params"]
        rows.append((str(f["match_id"]), str(f["train_rushes"]), str(f["rushes"]), str(f["covered"]),
                     _fmt(f["coverage"]), f"{f['bank_predicted']}/{f['bank_scored']}", _fmt(p["rush_income_mult"]),
                     _fmt(p["bank_k"], 1), _fmt(p["bank_frac"])))
    w = [max(len(r[i]) for r in rows) for i in range(len(cols))]
    lines = ["  ".join(c.ljust(w[i]) for i, c in enumerate(r)) for r in rows]
    sp = res.get("spread") or {}
    full = res.get("fit") or {}
    lines.append(f"group {res.get('group')}: {res.get('matches')} matches, {res.get('rushes')} scored rushes, "
                 f"coverage {_fmt(res.get('coverage'))} (slack_frac {_fmt(res.get('slack_frac'), 2)}), "
                 f"bank prediction {_fmt(res.get('bank_prediction'))} ({res.get('bank_predicted')}/"
                 f"{res.get('bank_scored')})")
    lines.append("spread " + " ".join(f"{k} {_fmt(v)}" for k, v in sp.items()))
    lines.append("fit on every match: " + " ".join(f"{k} {_fmt(v)}" for k, v in full.items())
                 + f" ({res.get('fit_rushes')} rushes)")
    return "\n".join(lines)


def pro_room_matches(recs: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """[pro-rooms] The records of matches played in a pro arena room (``dataset_tables.pro_slots`` with the default
    exact names, [zomg-only] ``PRO_ROOMS_EXACT``, judged as the pro tables judge them: a roomless trace by its replay
    twin's room; ``loo_fit`` drops later
    recordings itself)."""
    from bloonsim.trace import dataset_tables as DT

    recs = [dict(r) for r in recs]
    rooms = DT.known_rooms(recs)
    return [r for r in recs if DT.pro_slots({**r, "room": rooms.get(r["match_id"])})]


def _fit_loo(ds: Path, group: str | None, *, write: bool, min_coverage: float, max_spread: float,
             pro: bool = True, quantile: str = "p75") -> int:
    """``bounds fit --loo [--write]``: the leave-one-match-out table over ``matches.jsonl`` (``pro``: the matches in
    pro arena rooms only, :func:`pro_room_matches`; ``quantile``: the ``cash_over_income`` quantile of
    :meth:`OpponentCashModel.from_priors`); with ``--write`` the full fit goes into the ``lenient`` preset
    only for an Assault / Boosts Only group whose result passes :func:`loo_verdict`, with the thresholds recorded in
    ``fit.source`` (exit 2 = refused)."""
    from bloonsim.trace.dataset import load_matches
    from bloonsim.trace.dataset_tables import OpponentPriors, loo_fit

    recs = load_matches(ds)
    if pro:
        recs = pro_room_matches(recs)

    def fit(gp: dict[str, Any], b: Any) -> Any:
        return OpponentCashModel.from_priors(OpponentPriors(gp, str(group)), b, quantile=quantile)

    res = loo_fit(recs, group, fit=fit)
    print(loo_table(res))
    why = loo_verdict(res, min_coverage=min_coverage, max_spread=max_spread)
    print("loo verdict:", "accepted" if not why else "refused: " + "; ".join(why))
    if not write:
        return 0
    if not writable_group(res.get("group")):
        print(f"refusing --write: group {res.get('group')} is not an Assault / Boosts Only group "
              "(Arena data are a report until Assault matches exist)")
        return 2
    if why:
        print("refusing --write: " + "; ".join(why))
        return 2
    d = json.loads(BOUNDS_PATH.read_text(encoding="utf-8"))
    for k in FITTED:
        v = res["fit"][k]
        if v is not None:
            d["presets"]["lenient"][k] = v
    sp = res["spread"]
    d["fit"]["source"] = (f"{ds.name}/matches.jsonl group {res['group']}"
                          f"{' (pro arena rooms)' if pro else ' (every room)'}, {res['matches']} matches, "
                          f"{res['fit_rushes']} rushes, rush_income_mult = {quantile}; leave-one-match-out coverage "
                          f"{res['coverage']:.3f} "
                          f"(min {min_coverage:g}), spread "
                          + ", ".join(f"{k} {sp[k]:.3f}" for k in LOO_SPREAD_PARAMS)
                          + f" (max {max_spread:g})")
    BOUNDS_PATH.write_text(json.dumps(d, indent=1) + "\n", encoding="utf-8")
    clear_cache()
    print("wrote", BOUNDS_PATH)
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
