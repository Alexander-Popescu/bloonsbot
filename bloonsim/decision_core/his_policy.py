"""M9 (``docs/league/DECISION_DESIGN_2026-11-13.md`` §11): his side acts in our line forks.

``HisSidePolicy`` plays his field inside a line fork (``VulnForker.run_vuln`` drives it beside our own policy, from
the line policy's ``his_policy``), with his real cash, loadout and board:

1. **typed**: his fitted defender type (``opponent.policy.OpponentPolicy`` of the belief's top type, latency and
   spend at their medians) where it triggers (a non-eco wave of ours started on his field);
2. **mirror**: the bot's own reaction policy run for his seat (``opponent.instant.ReactionPolicy`` armed with his
   monotone catalogue, the line forks' gate ``pi_react_rbe``), triggered by leaks on his field and by our waves
   there, eco waves included (no eco-stream exemption, no scan gate);
3. **economy** between reactions: the continuation our own lines use (``decision_core.line_policy.LinePolicy`` with
   no steps: the best farm tier / new farm by its closed-form gain), on his board with his farm spots, so he does
   not sit on unspent income (the fitted types carry no economy line of their own: [A-HIS]).

``mode`` (``RuleCoreV2.line_his_policy``): "static" (none of this: today's fork), "typed", "mirror",
"typed+mirror". Each part reads every action result (each matches its own). Plain data: pickled to the fork workers.
"""

from __future__ import annotations

import copy
from typing import Any, Mapping, Sequence

MODES = ("static", "typed", "mirror", "typed+mirror")


class HisSidePolicy:
    """His side's policy in a line fork (module docstring)."""

    plan_free = True
    #: round 7 item 6: the fork wakes his side every this many ticks when no event and no part asks
    #: (``RuleCoreV2.line_his_quiet_ticks``); 0 = every decision period (round 6)
    quiet_ticks = 0

    def __init__(self, *, typed: Any = None, mirror: Any = None, cont: Any = None, mode: str = "typed+mirror") -> None:
        self.typed = typed
        self.mirror = mirror
        self.cont = cont
        self.mode = str(mode)
        self.log: list[tuple[int, str, int]] = []  # (tick, part, actions issued)
        self.types_info: dict[str, Any] | None = None  # round 7 item 3: the belief's top two types (belief_top_two)
        self.his_buys: tuple[str, ...] = ()  # round 7 item 1: the mirror's new-tower reactions
        #: round 10 decision A: the typed part sees a wave of ours only when it is not an eco send (the send
        #: catalogue's eco > 0: ``typed_eco_names``, our bloonsets; None = the belief's own Group-set rule), and its
        #: burst fires only once the threat on his field reaches ``typed_gate_rbe`` (``line_his_typed_rbe``) within
        #: ``typed_window_ticks`` (the reaction window); None = the first non-eco wave (before round 10)
        self.typed_eco_names: frozenset[str] | None = None
        self.typed_gate_rbe: float | None = None
        self.typed_window_ticks: int = 480
        self._tw: list[tuple[int, float, str]] = []
        self._typed_on = False
        self.typed_held = 0  # waves of ours the gate kept from the typed part (meta)
        #: round 10 decision A: the mirror reads the same threat waves (our eco sends left out;
        #: ``RuleCoreV2.line_his_mirror_eco_filter``); False = every wave of ours (round 7 to 9)
        self.mirror_eco_filter = False
        self.eco_waves_dropped = 0
        #: round 11 (``opponent.danger``): his typed burst and his mirror fire on danger on his field (a leak there,
        #: or our bloons past ``danger_progress`` of the route with ``danger_rbe`` RBE), never on a wave's class; the
        #: eco filters above are dormant. False: the round-10 triggers
        self.danger_mode = False
        self.danger_rbe = 60.0
        self.danger_progress = 0.6
        self.danger_check_ticks = 30
        self._last_lives: int | None = None
        self.danger_fired: int | None = None  # the tick his typed burst was triggered by danger (meta)

    @property
    def idle(self) -> bool:
        return all(p is None or bool(getattr(p, "idle", True)) for p in (self.typed, self.mirror, self.cont))

    @property
    def wants_towers(self) -> bool:
        return any(p is not None and bool(getattr(p, "wants_towers", False))
                   for p in (self.typed, self.mirror, self.cont))

    def fork_copy(self, *_a: Any, **_k: Any) -> "HisSidePolicy":
        out = copy.copy(self)
        out.typed = None if self.typed is None else self.typed.fork_copy()
        out.mirror = None if self.mirror is None else self.mirror.fork_copy()
        out.cont = None if self.cont is None else self.cont.fork_copy()
        out.log = list(self.log)
        out._tw = list(self._tw)
        return out

    def _threat_waves(self, view: Any) -> list[tuple[float, str]]:
        """Round 10 decision A: the (RBE, bloonset) of the waves of ``view`` that are a threat on his field: our eco
        sends (``typed_eco_names``: the send catalogue's eco > 0) left out."""
        names = list(getattr(view, "names", ()) or ())
        started = list(getattr(view, "started", ()) or ())
        eco = self.typed_eco_names or frozenset()
        out = [(float(r), str(names[i]) if i < len(names) else "") for i, r in enumerate(started)
               if not (i < len(names) and str(names[i]) in eco)]
        self.eco_waves_dropped += len(started) - len(out)
        return out

    def _mirror_view(self, view: Any) -> Any:
        """Round 10 decision A: ``view`` as the mirror reads it (``mirror_eco_filter``): our eco sends left out (a
        leak they cause still triggers it: ``on_leak``), the same eco test as the typed part."""
        if not self.mirror_eco_filter or not self.typed_eco_names:
            return view
        from dataclasses import replace

        keep = self._threat_waves(view)
        return replace(view, started=[int(r) for r, _ in keep], names=[n for _, n in keep])

    def _typed_view(self, view: Any) -> Any:
        """Round 10 decision A: ``view`` as the typed part reads it: our eco sends left out, and no wave at all until
        the window's threat RBE reaches the gate (then every wave of the window at once: the trigger)."""
        if self.typed_eco_names is None and self.typed_gate_rbe is None:
            return view
        from dataclasses import replace

        keep = self._threat_waves(view)
        if self._typed_on or self.typed_gate_rbe is None:
            return replace(view, started=[r for r, _ in keep], names=[n for _, n in keep])
        now = int(getattr(view, "tick", 0) or 0)
        self._tw = [w for w in self._tw if now - w[0] <= int(self.typed_window_ticks)] + [(now, r, n) for r, n in keep]
        if sum(w[1] for w in self._tw) + 1e-9 >= float(self.typed_gate_rbe):
            self._typed_on = True
            out = replace(view, started=[w[1] for w in self._tw], names=[w[2] for w in self._tw])
            self._tw = []
            return out
        self.typed_held += len(keep)
        return replace(view, started=[], names=[])

    def wake(self, now: int, period: int) -> int | None:
        """Round 7 item 6: the next tick a part needs a call of its own (None: only an event wakes it: a wave of
        ours arriving on his field, a leak there, a result of his actions; the economy part runs on the fork's quiet
        cadence). typed: its burst at trigger + latency, a reburst, the tiers of a new tower or a retry (every
        period); mirror: every period while it responds (``ReactionPolicy.responding_at``: actions queued, held for
        cash or waiting, or the response delay running)."""
        out: list[int] = []
        p = self.typed
        if p is not None and not bool(getattr(p, "idle", True)):
            trig = getattr(p, "trigger", None)
            if trig is not None:
                if not bool(getattr(p, "fired", False)):
                    out.append(int(trig) + int(getattr(p, "latency_ticks", 0) or 0))
                elif getattr(p, "pending_new", None) or not bool(getattr(p, "retried", True)):
                    out.append(int(now) + int(period))
                else:
                    nb = getattr(p, "next_burst", None)
                    if nb is not None:
                        out.append(int(nb))
        m = self.mirror
        if m is not None and getattr(m, "triggered_at", None) is not None:
            try:
                d0 = int(m.triggered_at) + int(getattr(m.cfg, "delay_ticks", 0) or 0)
                if int(now) < d0:
                    out.append(d0)
                elif m.responding_at(int(now)):
                    out.append(int(now) + int(period))
            except Exception:  # noqa: BLE001 - unknown state: every period
                out.append(int(now) + int(period))
        return max(int(now) + 1, min(out)) if out else None

    def _danger_typed_view(self, view: Any) -> Any:
        """Round 11: ``view`` as the typed part reads it in danger mode: no wave of ours triggers it by itself; at the
        first danger on his field (``opponent.danger.in_danger``: a leak, or the deep RBE at ``danger_rbe``) its
        trigger is set and the RBE of our waves of the reaction window counts as the rush it answers; after that it
        reads every wave."""
        from dataclasses import replace

        from bloonsim.opponent.danger import in_danger

        now = int(getattr(view, "tick", 0) or 0)
        lives = int(getattr(view, "lives", 0) or 0)
        leak = self._last_lives is not None and lives < self._last_lives
        self._last_lives = lives
        names = list(getattr(view, "names", ()) or ())
        started = list(getattr(view, "started", ()) or ())
        self._tw = [w for w in self._tw if now - w[0] <= int(self.typed_window_ticks)] + [
            (now, float(r), str(names[i]) if i < len(names) else "") for i, r in enumerate(started)]
        p = self.typed
        if p is None or getattr(p, "trigger", None) is not None:
            return view
        if in_danger(getattr(view, "deep_rbe", None), leak, float(self.danger_rbe)):
            p.trigger = now
            p.rush_rbe = float(getattr(p, "rush_rbe", 0.0) or 0.0) + sum(w[1] for w in self._tw)
            log = getattr(p, "log", None)
            if isinstance(log, list):
                log.append((now, "trigger danger"))
            self.danger_fired = now
        return replace(view, started=[], names=[])

    def decide(self, view: Any) -> list[Any]:
        now = int(getattr(view, "tick", 0) or 0)
        for name in ("typed", "mirror"):
            p = getattr(self, name)
            if p is None:
                continue
            try:
                if self.danger_mode:  # round 11: the danger trigger (the mirror reads ``deep_rbe`` itself)
                    v = self._danger_typed_view(view) if name == "typed" else view
                else:
                    v = self._typed_view(view) if name == "typed" else self._mirror_view(view)
                acts = list(p.decide(v) or ())
            except Exception:  # noqa: BLE001 - a part that fails leaves the fork (his side plays on without it)
                setattr(self, name, None)
                acts = []
            if acts:
                self.log.append((now, name, len(acts)))
                if self.cont is not None:
                    self.cont._line_decide(view, issue=False)  # its results are still read
                return acts
        if self.cont is None:
            return []
        try:
            acts = list(self.cont.decide(view) or ())
        except Exception:  # noqa: BLE001
            self.cont, acts = None, []
        if acts:
            self.log.append((now, "eco", len(acts)))
        return acts


class _Buy:
    """A new-tower purchase his mirror may make (``reaction_catalogue(candidates=...)``: ``actions``, ``cost``,
    ``label``, as ``search.evaluate._Buy``). Plain data: pickled to the fork workers."""

    __slots__ = ("actions", "cost", "label")

    def __init__(self, actions: tuple, cost: float, label: str) -> None:
        self.actions, self.cost, self.label = actions, float(cost), str(label)


def his_new_tower_buys(state: Any, him: int, gd: Any, his_loadout: Sequence[str],
                       notes: list[str] | None = None) -> list[_Buy]:
    """Round 7 item 1: one PlaceTower per placeable non-eco type of his loadout (no manual-aim tower) at his pro spot
    on his own field (the pro line's recorded steps, then the pro book: ``maps_ai.placement.pro_spot`` on his map
    side), else the coverage spot (``best_spot``): the same spot generator our options use
    (``options.place_spot``), read on his side; priced at the list price."""
    from bloonsim.decision_core import options as O
    from bloonsim.economy.sells import ECO_TOWERS
    from bloonsim.match.actions import PlaceTower

    out: list[_Buy] = []
    for typ in O._types(gd, his_loadout):
        if typ in ECO_TOWERS:
            continue
        try:
            spot = O.place_spot(state, him, gd, his_loadout, typ, "pro") \
                or O.place_spot(state, him, gd, his_loadout, typ, "coverage")
            if spot is None:
                continue
            cost = O._price(gd, float(gd.towers[typ].base_cost))
        except Exception as e:  # noqa: BLE001 - no spot / price for this type: left out (noted)
            if notes is not None:
                notes.append(f"his buys {typ}: {type(e).__name__}: {e}")
            continue
        out.append(_Buy((PlaceTower(typ, float(spot[0]), float(spot[1])),), cost, f"new:{typ}"))
    return out


def his_cash_within(state: Any, him: int, gd: Any, rounds: float) -> float:
    """Round 9 item 3: ``him``'s cash now plus ``rounds`` rounds of his income (income per payout x multiplier x the
    payouts in a round of the game data's length, ``economy.ledger.round_ticks``)."""
    from bloonsim.decision_core import value as V
    from bloonsim.economy import ledger as L

    pl = state.players[int(him)]
    cash = float(pl.cash)
    try:
        rnd = max(1, int(state.round.current or 1))
        per = float(pl.income) * float(getattr(pl, "income_multiplier", 1.0) or 1.0) \
            * V.payouts_per_round(gd, float(L.round_ticks(gd, rnd)))
    except Exception:  # noqa: BLE001 - a stand-in state: his cash now
        per = 0.0
    return cash + max(0.0, float(rounds)) * max(0.0, per)


def eco_send_sets(state: Any, side: int, gd: Any) -> frozenset[str] | None:
    """Round 10 decision A: the bloonsets of ``side``'s sends whose eco is > 0 in the send catalogue
    (``analysis.sends.catalogue``, plain sends: the test our eco-send options use), whatever their Group / Spaced
    set; None when the catalogue cannot be read."""
    try:
        from bloonsim.analysis.sends import catalogue

        return frozenset(str(v.bloonset) for v in catalogue(state, int(side), gd, modifiers=((False, False),))
                         if float(v.eco) > 0.0)
    except Exception:  # noqa: BLE001 - a stand-in state: the belief's own rule
        return None


def typed_part(state: Any, me: int, gd: Any, belief: Any, name: str, *, his_loadout: Sequence[str], tick: int,
               notes: list[str] | None = None) -> Any:
    """His fitted defender type ``name`` of ``belief`` as a fork policy (latency and spend at their medians); None
    (noted) when the belief has no such type or it cannot be built."""
    him = 1 - int(me)
    try:
        from bloonsim.opponent.policy import make_policy
        from bloonsim.opponent.types import band_of

        dt = dict(getattr(belief, "types", {}) or {}).get(str(name))
        if dt is None:
            if notes is not None:
                notes.append(f"his typed policy: no type {name!r}")
            return None
        band = band_of(int(state.round.current or state.sides[him].round.round or 1))
        return make_policy(dt, state, him, gd, band=band, cls=None, u_latency=0.5, u_spend=0.5,
                           tick0=int(tick), loadout=tuple(his_loadout))
    except Exception as e:  # noqa: BLE001
        if notes is not None:
            notes.append(f"his typed policy: {type(e).__name__}: {e}")
        return None


def second_type_policy(base: "HisSidePolicy", state: Any, me: int, gd: Any, belief: Any, *,
                       his_loadout: Sequence[str], tick: int, w_min: float,
                       notes: list[str] | None = None) -> tuple["HisSidePolicy", float, float] | None:
    """Round 9 item 1 (the typed mix): ``base`` with its typed part played by the belief's second type (mirror and
    economy as in ``base``), and the two types' weights normalised over the pair; None when ``base`` has no typed
    part, the belief has no second type, or its weight is under ``w_min`` (``RuleCoreV2.line_his_type2_min``)."""
    info = getattr(base, "types_info", None) or belief_top_two(belief)
    if base is None or base.typed is None or not info or not info.get("second"):
        return None
    w1, w2 = float(info.get("w_top") or 0.0), float(info.get("w_second") or 0.0)
    if w2 < float(w_min) or w1 + w2 <= 0.0:
        return None
    t2 = typed_part(state, me, gd, belief, str(info["second"]), his_loadout=his_loadout, tick=tick, notes=notes)
    if t2 is None:
        return None
    out = base.fork_copy()
    out.typed = t2
    out.log = []
    s = w1 + w2
    return out, w1 / s, w2 / s


def make_his_policy(state: Any, me: int, gd: Any, *, mode: str, his_loadout: Sequence[str], belief: Any = None,
                    gate_rbe: float | None = None, value_rounds: float, sell_mod: float, tick: int,
                    notes: list[str] | None = None, type_name: str | None = None,
                    mirror_cash_rounds: float | None = None, typed_gate_rbe: float | None = None,
                    typed_eco_catalogue: bool = False, mirror_eco_filter: bool = False,
                    danger: Mapping[str, Any] | None = None) -> HisSidePolicy | None:
    """His side's policy for the line forks of a root (``me`` = our seat; None for "static" or when no part can be
    built). Notes say what was left out."""
    from dataclasses import replace

    mode = str(mode)
    if mode not in MODES or mode == "static":
        return None
    him = 1 - int(me)
    notes = notes if notes is not None else []
    typed = mirror = cont = None
    types_info = None
    buy_keys: list[str] = []
    if "typed" in mode and belief is not None:
        name = str(belief.top()) if type_name is None else str(type_name)
        types_info = belief_top_two(belief)
        typed = typed_part(state, me, gd, belief, name, his_loadout=his_loadout, tick=tick, notes=notes)
    if "mirror" in mode:
        try:
            from bloonsim.opponent.instant import ReactionConfig, ReactionPolicy, reaction_catalogue
            from bloonsim.search.evaluate import P1_KINDS

            cfg = ReactionConfig(sell_rush_only=True)
            # his field: a leak or our waves (eco ones included) trigger it; no scan gate (the scan is ours)
            cfg = replace(cfg, on_leak=True, eco_stream_max_rbe=0.0, scan_gated=False)
            base = ReactionPolicy(gd, him, cfg)
            buys = his_new_tower_buys(state, him, gd, tuple(his_loadout), notes)
            # round 9 item 3: the catalogue on the cash he has within the line (his cash + mirror_cash_rounds of his
            # income), not his cash at the root: the mirror's own cash gate decides inside the fork (a broke root
            # had no mirror); None: his cash now (before round 9)
            mcash = None if mirror_cash_rounds is None else his_cash_within(state, him, gd, float(mirror_cash_rounds))
            cat = reaction_catalogue(state, gd, him, cfg, candidates=buys, cash=mcash,
                                     cash_upgrades=mirror_cash_rounds is not None)
            joint = tuple(r for r in cat if r.kind in P1_KINDS)
            buy_keys = [str(r.key) for r in joint if r.kind == "buy"]
            if joint:
                mirror = base.fork_copy()
                if gate_rbe is None:
                    mirror.arm(joint, from_tick=int(tick))
                else:
                    mirror.arm(joint, from_tick=int(tick), gate_rbe=float(gate_rbe))
            else:
                notes.append("his mirror: no monotone reaction in his catalogue")
        except Exception as e:  # noqa: BLE001
            notes.append(f"his mirror: {type(e).__name__}: {e}")
    try:
        from bloonsim.decision_core import options as O

        spots = O.continuation_farm_spots(state, him, gd, tuple(his_loadout))
        cont = O.make_line_policy(None, state, him, gd, tuple(his_loadout), value_rounds=value_rounds,
                                  sell_mod=sell_mod, farm_spots=spots, stop_round=None)
        if getattr(cont, "cont", None) is None:
            notes.append("his economy: no continuation (no eco tower in his loadout)")
    except Exception as e:  # noqa: BLE001
        notes.append(f"his economy: {type(e).__name__}: {e}")
        cont = None
    if typed is None and mirror is None and cont is None:
        return None
    out = HisSidePolicy(typed=typed, mirror=mirror, cont=cont, mode=mode)
    if typed_eco_catalogue:
        out.typed_eco_names = eco_send_sets(state, me, gd)  # round 10 decision A: our sends as his field sees them
    out.mirror_eco_filter = bool(mirror_eco_filter)
    out.typed_gate_rbe = None if typed_gate_rbe is None else float(typed_gate_rbe)
    if danger:  # round 11: the one danger trigger for his typed burst and his mirror (``opponent.danger``)
        out.danger_mode = True
        out.danger_rbe = float(danger.get("rbe", 60.0))
        out.danger_progress = float(danger.get("progress", 0.6))
        out.danger_check_ticks = int(danger.get("check_ticks", 30))
        if out.mirror is not None:
            out.mirror.danger_mode = True
            out.mirror.danger_rbe = out.danger_rbe
            out.mirror.danger_progress = out.danger_progress
    out.types_info = types_info
    out.his_buys = tuple(buy_keys)  # round 7 item 1: the new-tower reactions the mirror is armed with
    return out


#: the fields of a fitted defender type that decide what it does (not when or how much): two types with the same
#: values act alike in a fork (round 7 item 3)
ACTION_FIELDS = ("family", "sells", "boosts", "abilities", "spikes", "powers", "new_tiers", "rebursts")


def belief_top_two(belief: Any) -> dict[str, Any] | None:
    """Round 7 item 3: the belief's top two types (``Belief.support``: weight at least ``SUPPORT_MIN``), their weights,
    and whether they differ in action (:data:`ACTION_FIELDS`; the first family preference counts for ``family``);
    None when the belief has one type in support."""
    try:
        sup = list(belief.support(2))
    except Exception:  # noqa: BLE001 - no support: nothing to compare
        return None
    if len(sup) < 2:
        return {"top": str(sup[0][0]) if sup else None, "w_top": 1.0, "second": None, "w_second": 0.0,
                "differ": False, "fields": []}
    (n1, w1), (n2, w2) = sup[0], sup[1]
    t1, t2 = belief.types.get(n1), belief.types.get(n2)
    diff: list[str] = []
    for f in ACTION_FIELDS:
        v1, v2 = getattr(t1, f, None), getattr(t2, f, None)
        if f == "family":
            v1, v2 = (tuple(v1 or ())[:1], tuple(v2 or ())[:1])
        if v1 != v2:
            diff.append(f)
    return {"top": str(n1), "w_top": round(float(w1), 3), "second": str(n2), "w_second": round(float(w2), 3),
            "differ": bool(diff), "fields": diff}


__all__ = ["HisSidePolicy", "MODES", "his_new_tower_buys", "make_his_policy", "second_type_policy", "typed_part"]
