"""His model of the v2 planner: the branches each candidate is forked under.

:func:`branches` returns, per candidate, at most ``max_branches`` :class:`~bloonsim.decision.plan.types.Branch` rows:

========== ==================================================== =============================================
branch     when                                                 weight (before the renormalisation)
========== ==================================================== =============================================
none       always                                               1 - the others, never below :data:`NONE_FLOOR`
observed   ``ctx.profile`` (``ResponseProfile.kw``) has         :data:`OBSERVED_PRIOR`
           ``windows >= min_windows`` closed rush windows
pro:0/1    the candidate sends (``candidate.plan``)             the class's catalogue share of the response's
                                                                first op (human_reactions.json ``kinds``)
joint      the candidate sends, or his sends are queued /       the class's catalogue share of the joint set's
           in flight / spawning on our field                    own reactions (powers / eco sell / abilities)
takedown   a MOAB-class send of ours and a TAKEDOWN_TOWERS      ``power_bait.P_POWER_ANSWER``
           type in his loadout
rush       his cash (banks excluded) pays a plan at             the pro rush rate of the round (rush_profile.json
           ``min(his cash, rush_profile rounds[r].cost.p75)``   ``rounds[r].rate``, pooled when the round is
           (measured cash below the plan: no branch)            missing, at most 1; halved when his cash is
                                                                estimated); ALWAYS plausible False: an
                                                                expectation in V, never the survival bound
========== ==================================================== =============================================

The pro rows and ``joint`` are renormalised together to at most 1 ("renormalised with joint"); every table branch
other than ``none`` (``rush`` included) is then scaled down so that ``none`` keeps at least :data:`NONE_FLOOR`. A
branch whose weight is 0 is not run (it would enter neither the expectation nor L_worst). Every branch carries a one-line ``note`` naming
its source (the share, the delay, the plan).

The delay of a branch is the threat class's p10 first-spend delay of the pro dataset (``human_reactions.json``
``delay_samples``, :data:`killfinder.DEFENDER_DELAY_Q`; the class of our plan's sends, the pooled row otherwise),
else ``killfinder.defender_delay`` (its hand-set quantile) when the file has no samples.

Pure over ``ctx`` except two entries of ``ctx.cache`` (when it is a dict): :data:`LEDGER_KEY` (his
``econ.BankLedger``, carried across decisions) and :data:`RUSH_KEY` (this decision's rush plan, shared by the
candidates of one decision).
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any, Iterable, Mapping, Sequence

from bloonsim.decision.plan.types import Branch, Candidate, PlanContext

#: spec §4 table: "1 - the others (never below 0.2)" (the only hand-set weights, the spec's own)
NONE_FLOOR = 0.2
#: spec §4 table: the ``observed`` branch's weight 0.5 before the renormalisation
OBSERVED_PRIOR = 0.5
#: the branch order kept when more branches qualify than ``max_branches`` (``none`` and the survival branch first,
#: then the m14 takedown, his observed answers, the joint set, the pro rows)
PRIORITY: tuple[str, ...] = ("none", "rush", "takedown", "observed", "joint", "pro:0", "pro:1")
#: ``ctx.cache`` keys of this module
LEDGER_KEY = "opponent_branches.bank_ledger"
RUSH_KEY = "opponent_branches.rush"
#: the rush branch's quantile of the pro rush cost per round (rush_profile.json ``rounds[r].cost``; spec §4)
RUSH_COST_Q = "p75"
#: a pro response's first op -> its catalogue kind (humanreact.KINDS)
_OP_KIND = {"place": "place", "upgrade": "upgrade", "sell_eco": "sell_eco", "power": "power", "ability": "ability"}

__all__ = ["LEDGER_KEY", "NONE_FLOOR", "OBSERVED_PRIOR", "PRIORITY", "RUSH_KEY", "branches", "his_cash",
           "his_cash_parts", "his_loadout", "his_rush_on_our_field", "joint_reactions", "pro_responses",
           "rush_events_from", "rush_plan", "rush_rate", "threat_class_of"]


# ------------------------------------------------------------------------------------------------------------------
# his side: board, loadout, cash
# ------------------------------------------------------------------------------------------------------------------

def _him(ctx: PlanContext) -> int:
    return 1 - int(ctx.me)


def _his_board(ctx: PlanContext) -> list[tuple[int, str, int, int]]:
    """(id, type, p1, p2) of his towers: the Observation's board when visible, else the fork base's."""
    obs = ctx.obs
    towers = getattr(getattr(obs, "opponent_board", None), "towers", None) if obs is not None else None
    if towers is not None:
        return [(int(t.id), str(t.type_name), int(t.p1), int(t.p2)) for t in towers
                if getattr(t, "kind", "tower") == "tower"]
    out = []
    try:
        side = ctx.state.sides[_him(ctx)]
    except (AttributeError, IndexError, TypeError):
        return out
    for t in side.towers.values():
        if getattr(t, "kind", "tower") != "tower":
            continue
        seq = tuple(getattr(t, "upgrade_seq", ()) or ())
        out.append((int(t.id), str(t.type_name), seq.count(0), seq.count(1)))
    return out


def his_loadout(ctx: PlanContext) -> tuple[str, ...]:
    """His tower types: ``ctx.his_loadout``, else the Observation's (when visible), else the types on his board, else
    the fork base's loadout."""
    if ctx.his_loadout:
        return tuple(ctx.his_loadout)
    lo = getattr(getattr(ctx.obs, "opponent", None), "loadout_towers", None) if ctx.obs is not None else None
    if lo:
        return tuple(lo)
    seen = tuple(dict.fromkeys(t for _i, t, _a, _b in _his_board(ctx)))
    if seen:
        return seen
    try:
        return tuple(ctx.state.players[_him(ctx)].loadout.towers)
    except (AttributeError, IndexError, TypeError):
        return ()


def _ledger(ctx: PlanContext) -> Any:
    from bloonsim.decision.econ import BankLedger

    cache = ctx.cache if isinstance(ctx.cache, dict) else None
    led = cache.get(LEDGER_KEY) if cache is not None else None
    if led is None:
        led = BankLedger()
        if cache is not None:
            cache[LEDGER_KEY] = led
    return led


def his_cash_parts(ctx: PlanContext, *, exclude_banks: bool | None = None) -> dict[str, Any]:
    """His cash and where it came from: ``observed`` (``ctx.obs.opponent.cash``; None when hidden), ``base`` (the fork
    base's ``players[him].cash``: the belief's estimate, used when the Observation hides it), ``bank`` (his bank
    balances: the :class:`econ.BankLedger` over his x-3 / x-4 farms carried in ``ctx.cache`` -- per bank the larger of
    the ledger's lower bound and the fork base's ``TowerState.bank.balance`` when it carries one; a ``bank_withdrawn``
    event of his in the Observation empties that bank; the ledger is updated on every call so it keeps his history).

    ``excluded``: whether ``bank`` is subtracted. Default (``exclude_banks`` None): only from the ESTIMATE (source
    ``base``: the cash model credits bank deposits as cash, ``OpponentModel`` step 4); a measured cash (the memory
    feed / the engine's ``PlayerState.cash``) already excludes the balances (``engine.collectables.withdraw_bank`` moves
    them into cash) and is used as is (orchestrator decision 2026-11-05). True / False force it. ``cash`` =
    max(0, raw - bank) when excluded, else raw."""
    him = _him(ctx)
    obs = ctx.obs
    oc = getattr(getattr(obs, "opponent", None), "cash", None) if obs is not None else None
    base = None
    try:
        base = float(ctx.state.players[him].cash)
    except (AttributeError, IndexError, TypeError, ValueError):
        base = None
    src, raw = ("observed", float(oc)) if oc is not None else ("base", float(base or 0.0))
    excluded = (src == "base") if exclude_banks is None else bool(exclude_banks)
    # the ledger follows his board on every call (its history is needed the first time his cash is hidden)
    from bloonsim.decision.reactions import ECO_TOWERS

    led = _ledger(ctx)
    farms = [f for f in _his_board(ctx) if f[1] in ECO_TOWERS]
    try:
        led.update(ctx.gd, farms, int(ctx.round))
    except Exception:  # noqa: BLE001 -- no tier data for a type: its bank is not counted
        pass
    for e in (getattr(obs, "events", None) or ()) if obs is not None else ():
        kind = getattr(getattr(e, "kind", None), "value", getattr(e, "kind", None))
        if kind == "bank_withdrawn" and getattr(e, "player", None) == him:
            tid = (getattr(e, "data", None) or {}).get("tower")
            if tid is not None:
                led.withdrawn(int(tid))
    banks: dict[int, float] = {int(t): float(b) for t, b in led.balances.items()}
    try:
        side = ctx.state.sides[him]
        for tid in list(banks):
            t = side.towers.get(tid)
            st = getattr(t, "bank", None) if t is not None else None
            if st is not None:
                banks[tid] = max(banks[tid], float(getattr(st, "balance", 0.0) or 0.0))
    except (AttributeError, IndexError, TypeError):
        pass
    bank = sum(max(0.0, b) for b in banks.values())
    return {"source": src, "observed": oc, "base": base, "raw": raw, "bank": bank, "banks": banks,
            "excluded": excluded, "cash": max(0.0, raw - bank) if excluded else max(0.0, raw)}


def his_cash(ctx: PlanContext, *, exclude_banks: bool | None = None) -> float:
    """His cash for the branches: the observed cash as is, or the fork base's estimate minus his bank balances when
    the Observation hides it (:func:`his_cash_parts`), never below 0."""
    return float(his_cash_parts(ctx, exclude_banks=exclude_banks)["cash"])


def _his_income(ctx: PlanContext) -> float | None:
    inc = getattr(getattr(ctx.obs, "opponent", None), "income", None) if ctx.obs is not None else None
    if inc is not None:
        return float(inc)
    try:
        return float(ctx.state.players[_him(ctx)].income)
    except (AttributeError, IndexError, TypeError, ValueError):
        return None


# ------------------------------------------------------------------------------------------------------------------
# the catalogue (human_reactions.json) and the pro responses (human_responses.json)
# ------------------------------------------------------------------------------------------------------------------

def _model() -> Any:
    from bloonsim.decision.humanreact import load_model

    return load_model()


def _row(cls: str | None) -> tuple[Mapping[str, Any], str]:
    """(the catalogue row of threat class ``cls``, its name): the pooled row ``*`` when the class is unknown or has
    fewer than the model's ``min_n`` rushes (``HumanReactionModel.row``)."""
    m = _model()
    r = m.row(cls)
    return r, ("*" if r is m.data.get("all") else str(cls))


def _share(cls: str | None, kind: str) -> float:
    return float((_row(cls)[0].get("kinds") or {}).get(kind, 0.0))


def _delay(cls: str | None) -> tuple[int, str]:
    """(ticks, source) of his reaction delay against class ``cls``: the class's p10 first-spend delay
    (human_reactions.json, :data:`killfinder.DEFENDER_DELAY_Q`), else ``killfinder.defender_delay``'s."""
    from bloonsim.decision.killfinder import DEFENDER_DELAY_Q, defender_delay

    row, name = _row(cls)
    if row.get("delay_samples"):
        q = float(DEFENDER_DELAY_Q)
        return int(_model().delay(None if name == "*" else name, q)), \
            f"human_reactions.json {name} p{int(round(q * 100))}"
    return defender_delay(None, DEFENDER_DELAY_Q)


def threat_class_of(plan: Any, gd: Any) -> str | None:
    """The rush family of a plan's sends (``humanreact.threat_class``); None without a plan / sends."""
    if plan is None or not getattr(plan, "sends", None):
        return None
    from bloonsim.decision.humanreact import threat_class

    try:
        return threat_class(plan.sends, gd)
    except Exception:  # noqa: BLE001 -- an unknown bloonset: no class (the pooled row)
        return None


@lru_cache(maxsize=64)
def _response_sets(cash: float, loadout: tuple[str, ...]) -> dict[str, tuple[tuple[tuple[Any, ...], ...], ...]]:
    from bloonsim.decision.humanreact import load_responses, response_sets

    return response_sets(load_responses(), float(cash), loadout)


def pro_responses(ctx: PlanContext) -> dict[str, tuple[tuple[tuple[Any, ...], ...], ...]]:
    """The kill finder's ``pro_responses`` for HIS side (``humanreact.response_sets`` at :func:`his_cash` with
    :func:`his_loadout`): what the forker passes to ``KillFinder(pro_responses=...)`` so the ``pro:<i>`` branches
    replay the rows named here."""
    return _response_sets(round(his_cash(ctx), 1), tuple(his_loadout(ctx)))


def _pro_rows(ctx: PlanContext, cls: str | None) -> tuple[tuple[tuple[Any, ...], ...], str]:
    """(the response sequences of class ``cls``, the row name), as ``KillFinder.pro_sequence`` picks them: the class's
    rows, else the pooled ``""`` rows."""
    sets = pro_responses(ctx)
    if cls is not None and sets.get(str(cls)):
        return sets[str(cls)], str(cls)
    return sets.get("", ()), "pooled"


# ------------------------------------------------------------------------------------------------------------------
# reaction sets
# ------------------------------------------------------------------------------------------------------------------

def _power_left(ctx: PlanContext, power: str) -> bool:
    try:
        trackers = ctx.state.players[_him(ctx)].powers
    except (AttributeError, IndexError, TypeError):
        return False
    return any(str(t.power) == power and int(t.uses) < int(t.max_uses) for t in trackers or ())


def _other_defensive_power(ctx: PlanContext) -> bool:
    from bloonsim.decision.power_bait import RED_HOT_SPIKES, TOWER_BOOST
    from bloonsim.decision.reactions import DEFENSIVE_CATEGORIES

    try:
        trackers = ctx.state.players[_him(ctx)].powers
    except (AttributeError, IndexError, TypeError):
        return False
    gp = getattr(ctx.gd, "powers", None) or {}
    for t in trackers or ():
        if str(t.power) in (TOWER_BOOST, RED_HOT_SPIKES) or int(t.uses) >= int(t.max_uses):
            continue
        pd = gp.get(t.power) if hasattr(gp, "get") else None
        if pd is not None and getattr(pd, "category", None) in DEFENSIVE_CATEGORIES:
            return True
    return False


def joint_reactions(ctx: PlanContext) -> tuple[str, ...]:
    """The joint set on his side (``KillFinder.robust_sets()[0]``, the building defender's: every reaction he has
    together), in :data:`killfinder.KNOWN_REACTIONS` order: ``tower_boost`` / ``red_hot_spikes`` when he holds a use,
    ``sell_buy`` when an eco tower stands on his board, ``income`` (he builds from his loadout), ``powers`` when he
    holds another defensive power, ``abilities`` (with ``income``: ``KillFinder._available``)."""
    from bloonsim.decision.killfinder import KNOWN_REACTIONS
    from bloonsim.decision.power_bait import RED_HOT_SPIKES, TOWER_BOOST
    from bloonsim.decision.reactions import ECO_TOWERS

    got = {"income", "abilities"}
    if _power_left(ctx, TOWER_BOOST):
        got.add("tower_boost")
    if _power_left(ctx, RED_HOT_SPIKES):
        got.add("red_hot_spikes")
    if any(t in ECO_TOWERS for _i, t, _a, _b in _his_board(ctx)):
        got.add("sell_buy")
    if _other_defensive_power(ctx):
        got.add("powers")
    return tuple(r for r in KNOWN_REACTIONS if r in got)


def _joint_share(cls: str | None, reactions: Sequence[str]) -> tuple[float, str]:
    """The catalogue share of the joint set: the largest share among its own reactions (a power use for the
    powers, the eco sell for ``sell_buy``, a tower ability for ``abilities``; the building kinds when it holds only
    ``income``), i.e. a lower bound of the chance he answers with one of them."""
    kinds: list[str] = []
    if any(r in reactions for r in ("tower_boost", "red_hot_spikes", "powers")):
        kinds.append("power")
    if "sell_buy" in reactions:
        kinds.append("sell_eco")
    if "abilities" in reactions:
        kinds.append("ability")
    if not kinds:
        kinds = ["place", "upgrade"]
    best = max(kinds, key=lambda k: (_share(cls, k), k))
    return _share(cls, best), best


def _his_eco_types(ctx: PlanContext) -> tuple[str, ...]:
    from bloonsim.decision.reactions import ECO_TOWERS

    return tuple(dict.fromkeys(t for _i, t, _a, _b in _his_board(ctx) if t in ECO_TOWERS))


def _observed_branch(ctx: PlanContext, joint: tuple[str, ...], delay: tuple[int, str]) -> Branch | None:
    """``observed``: ``ctx.profile`` (``ResponseProfile.kw``: ``windows``, ``min_windows``, ``shown``,
    ``buys_per_window``, ``eco_windows``, ``keep``) with at least ``min_windows`` closed rush windows; the joint set
    through ``killfinder.observed_filter`` (a reaction kind he never showed is dropped, powers / ``keep`` stay); his
    sells = the types he sold (``sold_types`` when the profile carries them, else -- ``kw`` counts sells, not types --
    the eco types on his board, the only sell the fork models, when "sell" is shown; none otherwise)."""
    from bloonsim.decision.killfinder import observed_filter
    from bloonsim.decision.opponent import PROFILE_MIN_WINDOWS

    prof = ctx.profile
    if not prof:
        return None
    n = int(prof.get("windows", 0) or 0)
    need = int(prof.get("min_windows", PROFILE_MIN_WINDOWS) or PROFILE_MIN_WINDOWS)
    if n < need:
        return None
    kept, _notes = observed_filter((joint,), dict(prof, min_windows=need))
    rset = kept[0] if kept else ()
    shown = tuple(sorted(prof.get("shown") or ()))
    if prof.get("sold_types") is not None:
        sells = tuple(str(t) for t in prof.get("sold_types") or ())
    elif "sell" in shown:
        sells = _his_eco_types(ctx)
    else:
        sells = ()
    return Branch(key="observed", weight=OBSERVED_PRIOR, reaction_set=tuple(rset), his_sells=sells, delay=delay[0],
                  note=(f"observed: {n} rush windows, shown {','.join(shown) or 'nothing'}"
                        f"{'' if prof.get('buys_per_window') is None else ', %s buys/window' % prof['buys_per_window']}"
                        f" -> {'+'.join(rset) or 'none'}; prior {OBSERVED_PRIOR} (spec §4); delay {delay[0]} "
                        f"({delay[1]})"))


# ------------------------------------------------------------------------------------------------------------------
# his rush on our field / the rush branch
# ------------------------------------------------------------------------------------------------------------------

def _eco_wave(bloonset: Any, camo: Any = False, regrow: Any = False, bloon: Any = "") -> bool:
    """A pure eco wave by the project's own definition (``reactions.ECO_GROUP_SETS``, no camo / regrow; the
    eco_stream.json "pure eco" rule): never a rush. First headless run of the v2 planner (2026-11-06, park r2
    t1864): the meta opponent's RedGroup1 eco stream counted as "a rush on the field", so invariant (g) let the
    planner SELL ITS ONLY FARM for an Apprentice (hold 129/150 vs the fit's $1,063 per life); farms 0 for two rounds."""
    from bloonsim.decision.reactions import ECO_GROUP_SETS

    if str(bloonset or "") not in ECO_GROUP_SETS:
        return False
    if bool(camo) or bool(regrow):
        return False
    b = str(bloon or "")
    return "Camo" not in b and "Regrow" not in b and "Regen" not in b


def rush_events_from(obs: Any) -> list[tuple[int, str, str]]:
    """[W2 belief fix 6] His rush waves seen on OUR field in ``obs``: ``(first spawn tick, bloonset, bloon)`` of each
    ``own_field_sends`` entry that is not a pure eco wave (:func:`_eco_wave`). His send messages (``ms.network``
    ``sent_wave``, the mirror's queue) are never a rush event: a wave counts once its bloons are on our track."""
    out: list[tuple[int, str, str]] = []
    for ent in (getattr(obs, "own_field_sends", None) or ()) if obs is not None else ():
        try:
            tick, bloonset, bloon = int(ent[0]), str(ent[1]), str(ent[2])
        except (TypeError, IndexError, ValueError):
            continue
        if not _eco_wave(bloonset, False, False, bloon):
            out.append((tick, bloonset, bloon))
    return out


def his_rush_on_our_field(ctx: PlanContext) -> bool:
    """His RUSH against us now (pure eco waves never count: :func:`_eco_wave`), from what is on OUR field only
    ([W2 belief fix 6]: never from his send messages, ``ms.network``): a sent wave of his in our field's queue with
    bloons left, a wave of his first seen on our track in this Observation (:func:`rush_events_from`), or a
    ``send_started`` of his on our side within the last ``opponent.PROFILE_WINDOW_TICKS`` (his rush still
    crossing)."""
    from bloonsim.decision.opponent import PROFILE_WINDOW_TICKS

    me, him = int(ctx.me), _him(ctx)
    ms = ctx.state
    try:
        for w in ms.sides[me].spawner.send_queue:
            if (int(getattr(w, "remaining_count", 0) or 0) > 0 and getattr(w, "sender", him) in (him, None)
                    and not _eco_wave(getattr(w, "bloonset", ""), getattr(w, "camo", False),
                                      getattr(w, "regrow", False))):
                return True
    except (AttributeError, IndexError, TypeError):
        pass
    if rush_events_from(ctx.obs):
        return True
    try:
        for e in ms.events.since(int(ctx.tick) - int(PROFILE_WINDOW_TICKS)):
            kind = getattr(getattr(e, "kind", None), "value", None)
            if kind == "send_started" and e.side == me and e.player == him:
                data = getattr(e, "data", None) or {}
                get = data.get if isinstance(data, dict) else (lambda k, d=None: getattr(data, k, d))
                if not _eco_wave(get("bloonset", ""), get("camo", False), get("regrow", False)):
                    return True
    except (AttributeError, TypeError):
        pass
    return False


def _rush_cash(ctx: PlanContext) -> tuple[float, str]:
    from bloonsim.decision.power_bait import pro_rush_cost

    cash = his_cash(ctx)
    try:
        cap, r = pro_rush_cost(int(ctx.round), RUSH_COST_Q)
    except Exception:  # noqa: BLE001 -- no rush profile: his cash alone
        cap, r = None, None
    if cap is None:
        return cash, f"his cash ${cash:,.0f} (no rush_profile row)"
    use = min(cash, float(cap))
    return use, f"min(his cash ${cash:,.0f}, rush_profile.json r{r} cost.{RUSH_COST_Q} ${float(cap):,.0f})"


def rush_plan(ctx: PlanContext) -> tuple[Any, str]:
    """(his plan, note) of the ``rush`` branch, or (None, why): at ``c = min(his cash, the pro rush cost p75 of the
    round)`` the cheapest of his threat lattice's full-budget plans (``rushes.lattice_for_state(cash=c)``, level 0 =
    fraction 1.0: the plans that spend the p75 budget) and of the next round's MOAB-class plans
    (``rushes.upcoming_threat_plans`` over ``threats.due_families``); cost ties: the larger RBE, then the key. The
    lattice's own affordability rule (cash plus the payouts inside its dispatch window). Memoised per decision in
    ``ctx.cache[RUSH_KEY]``."""
    cache = ctx.cache if isinstance(ctx.cache, dict) else None
    c, why = _rush_cash(ctx)
    key = (int(ctx.tick), int(ctx.decision_seq), round(float(c), 2))
    if cache is not None:
        hit = cache.get(RUSH_KEY)
        if hit is not None and hit[0] == key:
            return hit[1]
    out = _rush_plan(ctx, c, why)
    if cache is not None:
        cache[RUSH_KEY] = (key, out)
    return out


def _rush_plan(ctx: PlanContext, c: float, why: str) -> tuple[Any, str]:
    from bloonsim.decision.rushes import lattice_for_state, upcoming_threat_plans
    from bloonsim.decision.threats import due_families

    if c <= 0:
        return None, f"rush: none ({why} = $0)"
    him, ms, gd = _him(ctx), ctx.state, ctx.gd
    inc = _his_income(ctx)
    cands: list[Any] = []
    lat = lattice_for_state(ms, him, gd, cash=float(c), income=inc)
    cands += [p for p in lat.plans(fractions=(1.0,)) if int(p.level) == 0]
    try:
        fams = due_families(int(ctx.round) + 1)
        cands += upcoming_threat_plans(ms, him, gd, cash=float(c), income=inc, families=fams or None)
    except Exception as e:  # noqa: BLE001 -- no pending round timer / profile: the lattice alone
        ctx.notes.append(f"opponent_branches: upcoming threat plans skipped ({type(e).__name__}: {e})")
    if not cands:
        return None, f"rush: none affordable at {why}"
    p = min(cands, key=lambda x: (float(x.cost), -int(x.rbe), str(x.key)))
    return p, f"rush: {p.key} ${float(p.cost):,.0f} (his cheapest full-budget plan at {why})"


def rush_rate(rnd: int) -> tuple[float, str]:
    """(weight, source) of the rush branch: the pro rushes per player-round of round ``rnd`` (rush_profile.json
    ``rounds[r].rate`` = rushes / player_rounds; e.g. r8 0.5566), pooled over every round (sum of rushes / sum of
    player-rounds) when the round is missing; at most 1 (r20 1.0078: more than one rush in some player-rounds)."""
    from bloonsim.decision.profiles import load_profile

    rounds = getattr(load_profile(), "rounds", None) or {}
    row = rounds.get(int(rnd)) or rounds.get(str(int(rnd)))
    if row is not None and row.get("rate") is not None:
        return min(1.0, float(row["rate"])), f"rush_profile.json r{int(rnd)} rate {float(row['rate']):.4f}"
    rushes = sum(float(r.get("rushes") or 0) for r in rounds.values())
    prs = sum(float(r.get("player_rounds") or 0) for r in rounds.values())
    if prs <= 0:
        return 0.0, "rush_profile.json: no rounds"
    return min(1.0, rushes / prs), f"rush_profile.json pooled rate {rushes / prs:.4f} (no r{int(rnd)} row)"


# ------------------------------------------------------------------------------------------------------------------
# the table
# ------------------------------------------------------------------------------------------------------------------

def _sends(candidate: Candidate) -> bool:
    p = candidate.plan
    return p is not None and bool(getattr(p, "sends", None))


def _moab_send(candidate: Candidate) -> bool:
    from bloonsim.decision.econ import moab_class

    p = candidate.plan
    return p is not None and moab_class(getattr(p, "composition", ()) or ())


def _takedown_type(ctx: PlanContext) -> str | None:
    from bloonsim.decision.killfinder import TAKEDOWN_TOWERS

    towers = getattr(ctx.gd, "towers", None)
    return next((t for t in his_loadout(ctx) if t in TAKEDOWN_TOWERS and (towers is None or t in towers)), None)


def _weigh(rows: list[Branch]) -> list[Branch]:
    """The weights of the table: the pro rows and ``joint`` together at most 1, every non-``none`` branch then scaled
    so that ``none`` (= 1 - the others) keeps at least :data:`NONE_FLOOR` (``rush`` included; it stays not
    plausible)."""
    from dataclasses import replace

    w = {b.key: float(b.weight) for b in rows if b.key != "none"}
    group = [k for k in w if k.startswith("pro:") or k == "joint"]
    gs = sum(w[k] for k in group)
    if gs > 1.0:
        for k in group:
            w[k] /= gs
    tot = sum(w.values())
    cap = 1.0 - NONE_FLOOR
    scale = cap / tot if tot > cap else 1.0
    for k in w:
        w[k] *= scale
    none_w = 1.0 - sum(w.values())
    out = []
    for b in rows:
        if b.key == "none":
            out.append(replace(b, weight=none_w, note=f"{b.note}; weight 1 - others = {none_w:.3f} (floor "
                                                      f"{NONE_FLOOR}, spec §4)"))
        else:
            nw = w[b.key]
            note = b.note if abs(nw - b.weight) < 1e-12 else f"{b.note}; renormalised {b.weight:.3f} -> {nw:.3f}"
            out.append(replace(b, weight=nw, plausible=b.key != "rush" and nw > 0.0, note=note))
    return out


def branches(ctx: PlanContext, candidate: Candidate, *, max_branches: int = 5) -> list[Branch]:
    """The branches ``candidate`` is forked under (module docstring; spec §4), at most ``max_branches`` by
    :data:`PRIORITY`, weights summing to 1 over every branch (``rush`` included, never plausible), ``none`` first."""
    sending = _sends(candidate)
    cls = threat_class_of(candidate.plan, ctx.gd) if sending else None
    delay = _delay(cls)
    rows: dict[str, Branch] = {"none": Branch(key="none", weight=1.0, note="none: nothing beyond the sends queued")}
    joint = joint_reactions(ctx)
    ob = _observed_branch(ctx, joint, delay)
    if ob is not None:
        rows["observed"] = ob
    if sending:
        seqs, rname = _pro_rows(ctx, cls)
        tail = ("income",) if "income" in joint else ()
        for i, seq in enumerate(seqs[:2]):
            if not seq:
                continue
            kind = _OP_KIND.get(str(seq[0][1]), "")
            s = _share(cls, kind) if kind else 0.0
            if s <= 0.0:
                continue
            rows[f"pro:{i}"] = Branch(
                key=f"pro:{i}", weight=s, reaction_set=(f"pro:{i}",) + tail, delay=delay[0],
                his_sells=_his_eco_types(ctx) if any(str(e[1]) == "sell_eco" for e in seq) else (),
                note=(f"pro:{i}: human_responses.json {rname} row {i} at his ${his_cash(ctx):,.0f} "
                      f"({len(seq)} actions, first {seq[0][1]} {seq[0][2] or seq[0][4]}); share {kind} {s:.3f} "
                      f"(human_reactions.json {_row(cls)[1]}); delay {delay[0]} ({delay[1]})"))
    if sending or his_rush_on_our_field(ctx):
        s, kind = _joint_share(cls, joint)
        if s > 0.0:
            rows["joint"] = Branch(
                key="joint", weight=s, reaction_set=joint, his_sells=_his_eco_types(ctx) if "sell_buy" in joint else (),
                delay=delay[0],
                note=(f"joint: {'+'.join(joint)} ({'our send' if sending else 'his rush on our field'}); share "
                      f"{kind} {s:.3f} (human_reactions.json {_row(cls)[1]}); delay {delay[0]} ({delay[1]})"))
    if sending and _moab_send(candidate):
        typ = _takedown_type(ctx)
        if typ is not None:
            from bloonsim.decision.power_bait import P_POWER_ANSWER

            rows["takedown"] = Branch(
                key="takedown", weight=float(P_POWER_ANSWER), reaction_set=("takedown",), delay=delay[0],
                note=(f"takedown: {typ} in his loadout vs our MOAB-class send; weight P_POWER_ANSWER "
                      f"{float(P_POWER_ANSWER)} (power_bait.py); delay {delay[0]} ({delay[1]})"))
    try:
        plan, rnote = rush_plan(ctx)
    except Exception as e:  # noqa: BLE001 -- the survival branch never stops a decision: logged, omitted
        plan, rnote = None, f"rush: lattice error {type(e).__name__}: {e}"
        ctx.notes.append(f"opponent_branches: {rnote}")
    if plan is not None:
        # [owner doctrine: a threat is a reserve, never a pre-emptive buy; m19 t8704, m21 r2: his measured $900 paid
        # an all-in that kills any one-tower board and the planner sold its farm for two towers] the rush NEVER bounds
        # survival (plausible False): it enters V as an expectation at the pro rush rate of the round
        # (:func:`rush_rate`), halved when his cash is estimated. Measured cash below the plan: no branch.
        parts = his_cash_parts(ctx)
        measured = parts["source"] == "observed"
        if measured and float(plan.cost) > float(parts["cash"]) + 1e-6:
            plan, rnote = None, f"{rnote}; dropped: his measured cash ${float(parts['cash']):,.0f} < plan"
        else:
            w, src = rush_rate(int(ctx.round))
            if not measured:
                w, src = w / 2.0, f"{src}, halved: his cash estimated"
            if w > 0.0:
                rows["rush"] = Branch(key="rush", weight=w, plausible=False, his_plan=plan, delay=0,
                                      note=f"{rnote}; weight {w:.3f} ({src}); never plausible (an expectation)")
    if plan is None and rnote and "dropped" in rnote:
        ctx.notes.append(f"opponent_branches: {rnote}")
    keep = [k for k in PRIORITY if k in rows][:max(1, int(max_branches))]
    return _weigh([rows[k] for k in keep])
