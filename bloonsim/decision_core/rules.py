"""The decision core over the status tables: :class:`RuleCoreV2` (``LIVE_CORE``, the table player's core), documented
on the class."""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from bloonsim.decision_core.interface import CoreContext, Decision

P_FLOOR = 0.02


def _num(x: Any, default: float = math.inf) -> float:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return default
    return v if math.isfinite(v) else default


def make_token(seq: int, label: str, actions: Sequence[Any]) -> str:
    """sha1 of (seq, label, the actions' reprs), 12 hex digits (``search.root.make_token``'s form)."""
    body = repr((int(seq), str(label), tuple(repr(a) for a in actions)))
    return hashlib.sha1(body.encode("utf-8")).hexdigest()[:12]


def _shift(rows: Sequence[tuple[int, Any]]) -> tuple[tuple[int, Any], ...]:
    """The rows by offset, the first at 0."""
    rs = sorted(((int(o), a) for o, a in rows), key=lambda x: x[0])
    if not rs:
        return ()
    m = rs[0][0]
    return tuple((o - m, a) for o, a in rs)


@dataclass
class _V2Memory:
    """RuleCoreV2's per-match state (cleared by :meth:`RuleCoreV2.reset`)."""

    power_tick: int | None = None                  # the last power use chosen
    lives: list = field(default_factory=list)      # (tick, our lives)
    saving: tuple | None = None                    # L: (line key, first step's cost, root tick) of the save chosen
    lines_logged_root: int | None = None           # M2: the line root whose rows the log carries already
    #: the line table of L's latest decision that read one (the live reaction's price): {"root", "round", "tick",
    #: "margin", "values": key -> V of every read, allowed, not refused line (wait included; the V the choice uses),
    #: "barred": the keys read but not allowed or refused}
    line_table: dict | None = None
    last_tick: int | None = None
    last_action_tick: int | None = None            # the tick of our last chosen action (rows must be newer)
    #: per decision with actions, oldest first: {"token", "tick", "set": {(field, key): [prior, value]}}, what it
    #: wrote to this memory (``RuleCoreV2.drop`` undoes one decision's writes by its token); the last UNDO_KEEP kept
    undo: list = field(default_factory=list)

    def clear(self) -> None:
        self.__init__()  # type: ignore[misc]

    def write(self, rec: dict, fld: str, value: Any) -> None:
        """Set ``fld`` to ``value`` and note the prior value in the decision's undo record ``rec``."""
        if fld in rec["set"]:
            rec["set"][fld][1] = value
        else:
            rec["set"][fld] = [getattr(self, fld), value]
        setattr(self, fld, value)


#: the decisions' undo records kept (a transaction that never ran is reported within seconds)
UNDO_KEEP = 256


@dataclass
class RuleCoreV2:
    """The line core (``docs/league/DECISION_DESIGN_2026-11-13.md``), every rule named in ``Decision.reason``.

    No hold row: None. **L**: the best of this root's line rows by ``decision_core.value`` (every option generated
    from the position, the answers, economy moves and sends as options, and the wait line, each forked to the start
    of round ``rnd + line_horizon_rounds`` under the scenarios): its first step (an answer or economy move whole)
    when the cash pays it, a hold while it saves for it, while the wait line or a stage-3 read is pending, or while an
    unread option's bound is above the best value read (until a deadline). The wait line best: from round
    ``lines_scenarios_from_round`` on, hold; before it **R5**: the round's eco chain when it keeps the reserve
    (``reserve_by_round``) and, before round ``early_eco_round``, ``early_eco_keep`` of the cash; else hold.
    The cash is our cash after the in-flight defence row's pending spend and proceeds (``CoreContext.inflight``).
    A decision that never ran is undone by :meth:`drop` with its token, that decision's writes only."""

    p_floor: float = P_FLOOR
    min_rush_forks: int = 3
    min_answer_forks: int = 1
    max_staleness_ticks: int = 600
    churn_ticks: int = 600
    power_gap_ticks: int = 600
    falling_window_ticks: int = 300
    prefer_window: float = 0.2
    kill_frac: float = 0.9
    template_frac: float = 0.5
    template_forced_x: float = 2.0
    boost_forced_x: float = 3.0
    boost_forced_min: float = 3000.0
    min_attack_round: int = 6
    #: R3's dollar trigger "defence value below this x the pros' p50" (R3 removed; kept as a parameter)
    defence_floor_share: float = 0.0
    eco_horizon: int | str = "end"
    early_eco_round: int = 8
    early_eco_keep: float = 0.25
    rush_field_ticks: int = 600
    #: R6: rushes funded by farm sales chosen per round at most (each sells farms; a kill that did not land is not
    #: paid for again with more farms in the same round)
    farm_sale_rush_per_round: int = 1
    opening_rounds: int = 2
    #: T2 (takeover loss reading 2026-11-13): the DefenceLab replays his waves seen on our track in the last this many
    #: ticks once more in every fork (hold, natural, answers): same sequence and spacing from the root tick, plain
    #: sends, only bloonsets still unlocked (``lab.defence.his_stream_rows``); 0 = off (the forks as before; the
    #: default on core-next: the league dropped def-stream at the position stage, run 4, and R2's forks stay the
    #: champion's until M4; the line forks replay his stream by ``stream_window_ticks``)
    his_stream_window_ticks: int = 0
    #: a stream send refused for a full queue is retried this many ticks later, the fork stepping in its normal
    #: chunks meanwhile (1: the next tick, one-tick steps, as the plan's sends)
    his_stream_retry_ticks: int = 10
    #: R9: rows that predate our last action hold back at most this many ticks after it (never while lives fall)
    max_holdback_ticks: int = 120
    #: the reserve's floor by round: (round, dollars), the last entry whose round <= the round applies. The numbers
    #: are the pro winners' median lowest cash inside a round (Boosts Only: $156 at round 5, $296 at 10, $578 at 15,
    #: $309 at 20; Default within $170 of those), rounded; the first values (1,000 from round 7) came from a strategy
    #: survey and sat above the winners' 75th percentile
    reserve_by_round: tuple[tuple[int, float], ...] = ((1, 0.0), (4, 150.0), (10, 300.0), (15, 500.0), (20, 350.0))
    #: dollars per life at 150 lives (scaled by 150 / our lives); no trusted price yet: a parameter (tuner $5-100)
    life_price: float = 20.0
    #: "lethal": rows within this P(death) of the lowest are tied (the tie goes to the largest net value)
    lethal_p_band: float = 0.02
    #: F3: a row whose expected leak is not at least this many lives below the hold's is no answer
    min_leak_drop: float = 1.0
    #: F6: R3 acts while the hold's expected leak (lives) is above this
    r3_leak_trigger: float = 0.0
    #: core-fix3's ``defence_floor_share`` (R3's dollar trigger; R3 removed)
    defence_floor_share_v1: float = 0.5
    #: B5: in "lethal" a row that lowers neither P(death) nor the capped leak (it only delays the death) is a candidate
    #: only when its net value (life price x uncapped lives saved - priced cost) is at least this many dollars; the
    #: replay DUDOLCK/0@12374 spent $1,900 / $1,250 / $1,400 / $2,000 on rows saving 1-5 uncapped lives without it.
    #: ``-inf``: any such row (B5 as first built)
    delay_net_min: float = 0.0
    swap_min_x: float = 2.0
    #: the DefenceLab's Red Hot Spikes spots (``opening.spike_spots``) moved by a seeded jitter of this many pixels
    spike_rows_max: int = 6
    spike_jitter_px: float = 6.0
    opening_delay_max_ticks: int = 360
    #: the RBE of his sends on our field that is a deadline of L's reading (when ``pi_react_rbe`` is None)
    emergency_sale_rush_rbe: float = 60.0
    opening_candidates_max: int = 6
    opening_wait_ticks: int = 720
    opening_value_rounds: int = 5
    opening_fork_ticks: int = 2400
    opening_round_ticks: float = 1269.0
    #: L (design §6): on every root the DefenceLab forks the line of every option generated from the position and
    #: the wait line, to the start of round ``rnd + line_horizon_rounds`` (``line_horizon_cap_ticks`` at most)
    line_horizon_rounds: int = 2
    line_horizon_cap_ticks: int = 6000
    #: the evaluation's parameters (``value.ValueParams``, design §4.1 at their starting values): dollars per life at
    #: 150 lives by round (the one life price, ``value.life_price``; the ladder's ``LIFE_PRICE_BY_ROUND``), rounds of
    #: income past the fork by round, dollars per logit of winning by round (() = unset: the dollar margin), a power
    #: use's worth by round (() = 0: the cheapest non-eco loadout tower's placement price), the ordering of dying lines
    life_price_by_round: tuple = ((1, 20.0),)
    fw_tail_rounds_by_round: tuple = ((1, 5.0),)
    #: round 10 decision C (the income tail): the income past a fork runs to the expected end of the match,
    #: ``tail(r) = max(fw_tail_min_rounds, fw_end_round - r)`` (``value.tail_rounds``; the ladder judge's end horizon);
    #: ``fw_tail_rounds_by_round`` stays the near horizon (the logged ``V_near``). None = the near horizon (before)
    fw_end_round: float | None = 20.0
    fw_tail_min_rounds: float = 5.0
    win_scale_by_round: tuple = ()
    use_worth_by_round: tuple = ()
    death_delay_eps: float = 0.01
    #: review item 6 (core-next 2026-11-13): a new send of his against us re-bases the DefenceLab this many ticks
    #: after its last base at the earliest (``LabRunner.rebase_on_send_min_ticks``; the player passes it). M2 (design
    #: §5.1: an event re-bases at once): 0
    rebase_on_send_min_ticks: int = 0
    #: M2 (design §5.3): the least gain of the best line over the wait line that moves the bot, by round (dollars
    #: while the win scale is unset); ((1, 0.0),) = off
    act_margin_by_round: tuple = ((1, 0.0),)
    #: M3 (design §1.3, §1.4, §3.3): the line forks play scenarios (the natural rounds with his stream going on, his
    #: rushes of the THREAT rows weighted by the send model, our reaction inside every fork) and the answers are line
    #: options (M4) from this round on; before it the forks play the natural rounds only, R5 acts when wait is best
    #: and the hold's P(death) is no reading deadline. Fitted on the round-1 ladder 2026-11-14 (64 -> 70 of 87 seats
    #: with the scenarios off in rounds 1-2); 0 or 1 = from the start
    lines_scenarios_from_round: int = 3
    #: M3: his sends seen on our track in the last this many ticks replayed in every line fork (``def-stream``'s
    #: replay, ``lab.defence.his_stream_rows``); 0 = no stream in the line forks
    stream_window_ticks: int = 600
    #: M3: the RBE of his sends started on our field that triggers our reaction in a line fork (the self policy's
    #: gate; ``emergency_sale_rush_rbe`` today, 60); None = the self policy's own arming
    pi_react_rbe: float | None = 60.0
    #: follow-up item 1 (design §3.4): L holds while an unread option's bound (the lab's ``best_unread_ub``) is above
    #: the best value read on the root, unless a deadline comes first (``_read_deadline``): wait's natural row leaks
    #: within this many ticks (the runner's longest gap between roots, ``runner.REBASE_TICKS``), our lives fall, or
    #: his sends on our field reach ``pi_react_rbe``
    read_deadline_ticks: int = 300
    #: round 3 item 4: a deadline too: hold's P(death) (the hold row's) above this; a reading hold never keeps cash
    #: unspent while the hold may die. None: off
    read_hold_pdeath: float | None = 0.05
    #: M8 (design §10): the chosen line is followed (``TablesPlayer._follow``): its fork's actions enacted at their
    #: ticks, a new decision only on a trigger (his unforeseen send, a life the fork did not lose, cash off by more
    #: than ``follow_cash_tol``, a step refused or later than ``follow_tick_tol``, the line's end, a round start, a
    #: line read better by the act margin, at least ``follow_act_margin``)
    follow_cash_tol: float = 500.0
    #: round 6 item 2: the line forks collect bananas every this many ticks (settled or near expiry), as the live
    #: player does (``search.player.RootPlayer._bananas``); 0: never (the fork's cash ran below the live game's)
    line_collect_ticks: int = 60
    #: round 7 item 6: his side in a line fork decides on an event (a wave of ours arriving on his field, a leak
    #: there, a result of his actions) or when a part asks, else every this many ticks; 0: every decision period
    line_his_quiet_ticks: int = 60
    #: round 9 item 1 (the typed mix): when the belief's second type weighs at least ``line_his_type2_min``, wait's
    #: row, every send row and the best ``line_his_types_top_rows`` rows of a root are forked again with his typed
    #: part played by that type; a row's V = w1 x V(top type) + w2 x V(second type) (the pair's weights normalised);
    #: a row that reads his side off wait's (a send, an option that sends nothing) is not forked again: its second
    #: view is its own read with his side off wait's second read (his type plays only his field); a row with neither
    #: moves by wait's (w2 x (V2 - V1) of wait). A minimum above 1: off; 0 rows: wait and the sends only
    line_his_types_top_rows: int = 3
    line_his_type2_min: float = 0.25
    #: round 9 item 3: his mirror's catalogue is built on his cash plus this many rounds of his income (the line's
    #: horizon), its own cash gate deciding inside the fork, and has the cash-only upgrades when he has no eco to sell;
    #: None: his cash at the root (a broke root had no mirror)
    line_his_mirror_cash_rounds: float | None = 2.0
    #: round 10 decision A: his typed part's burst RBE in our line forks (None: ``pi_react_rbe``; 0: the first wave)
    line_his_typed_rbe: float | None = None
    #: round 11 (coordinator: one trigger for every reaction): our reaction live and in the forks, his typed burst and
    #: his mirror in the forks fire on danger seen on the field (``opponent.danger``): a leak there, or live bloons
    #: past ``react_progress`` of their route whose RBE adds up to ``react_progress_rbe`` (None: ``pi_react_rbe``),
    #: read in the forks at most every ``react_check_ticks``
    react_progress: float = 0.6
    react_progress_rbe: float | None = None
    react_check_ticks: int = 30
    #: round 9 item 2 (death continuity, ``value.ValueParams.lives_sigma_by_round``): the forecast's lives spread by
    #: round; a row's value is P_s x V_alive + (1 - P_s) x V_dead with P_s = Phi((L_min - 0.5) / sigma). A placeholder
    #: for the fit (parity data: fork lives against live lives at the horizon); () = the hard death
    lives_sigma_by_round: tuple = ((1, 5.0),)
    follow_tick_tol: int = 120
    #: round 5 item 2: the switch margin while ``act_margin_by_round`` is 0 (the value's units: dollars while
    #: ``win_scale_by_round`` is unset, win probability once it is fitted); a placeholder for the coordinator's value
    follow_act_margin: float = 250.0
    #: round 3 item 1: the line rows of earlier roots whose dependencies hold are carried to the new root (no fork;
    #: ``DefenceLab._carry_holds``) while our cash is within this of its projection
    line_carry_cash_tol: float = 500.0
    #: round 3 item 2: the reading order (not the value): where wait dies, an option that adds defence and was not
    #: read on such a root is estimated at least this share of the way from wait's value to its bound; 0: off
    line_est_save_share: float = 0.5
    #: the stage-3 reads on demand (``DefenceLab._line_stage3``): the rows other than wait given a stage-3 job per
    #: root; a row is compared with wait only at the deepest depth both were read to (its advantage over wait: at stage
    #: 3 when both have a stage-3 read, else at stage 1/2), a row above wait chosen only on its stage-3 advantage when
    #: wait has a stage-3 read (held while its read is pending, skipped once the budget is spent or a deadline comes)
    line_stage3_max: int = 6
    #: the live reaction (``TablesPlayer._live_react``) is priced: its actions go out only when the core's latest line
    #: table of the round values its row ``line:react:<key>`` above every other line by the act margin; one that stayed
    #: unpriced (no line table of the round, or no row for its key) this many ticks is issued unpriced
    #: (``pi_unpriced_issued``); None: it waits for a price without limit
    live_react_unpriced_ticks: int | None = 120
    #: M7: placements at this many spots from the map's route per tower type (``options.route_spots``); 0: none
    route_spots: int = 3
    #: the match's random draws (the opening spikes' tick and route fraction; the spike jitter)
    seed: int = 1
    mem: _V2Memory = field(default_factory=_V2Memory, compare=False, repr=False)

    def reset(self) -> None:
        """A new match: the per-match state cleared."""
        self.mem.clear()

    def value_params(self, gd: Any = None, loadout: Sequence[str] = ()) -> Any:
        """The evaluation's parameters (``value.ValueParams``) from this core's fields; with ``use_worth_by_round``
        unset a power use is worth the cheapest non-eco loadout tower's placement price (``gd`` and ``loadout``
        needed; else 0)."""
        from bloonsim.decision_core.value import ValueParams

        uw = tuple(self.use_worth_by_round)
        if not uw and gd is not None and loadout:
            c = cheapest_tower_price(gd, loadout)
            if c is not None:
                uw = ((1, float(c)),)
        return ValueParams(life_price_by_round=tuple(self.life_price_by_round),
                           fw_tail_rounds_by_round=tuple(self.fw_tail_rounds_by_round),
                           win_scale_by_round=tuple(self.win_scale_by_round),
                           use_worth_by_round=uw,
                           death_delay_eps=float(self.death_delay_eps),
                           lives_sigma_by_round=tuple(self.lives_sigma_by_round or ()),
                           fw_end_round=None if self.fw_end_round is None else float(self.fw_end_round),
                           fw_tail_min_rounds=float(self.fw_tail_min_rounds))

    def _read_deadline(self, wait: Mapping[str, Any], state: Any, me: int, gd: Any, now: int,
                       falling: bool) -> str | None:
        """Item 1: why the root cannot wait for its unread options (None: it can): our lives fall now, wait's natural
        row leaks within ``read_deadline_ticks``, or his sends on our field (in flight, queued, alive) reach the
        reaction's gate (``pi_react_rbe``, else ``emergency_sale_rush_rbe``)."""
        if falling:
            return "lives_falling"
        lt = wait.get("leak_tick")
        if lt is not None and int(lt) <= int(now) + int(self.read_deadline_ticks):
            return f"leak_t{int(lt)}"
        if state is not None and gd is not None:
            from bloonsim.decision_core.his_sends import his_sends

            s = his_sends(state, me, gd)
            gate = self.pi_react_rbe if self.pi_react_rbe is not None else self.emergency_sale_rush_rbe
            if s.ok and float(s.rbe) >= float(gate) - 1e-9:
                return f"his_rush_rbe{float(s.rbe):.0f}"
        return None

    def _lines(self, snap: Any, hold: Mapping[str, Any], state: Any, me: int, ctx: CoreContext, rnd: int, now: int,
               cash: float, p1: dict[str, Any], flags: list[str], fin: dict[str, Any], *, ours: Any = None,
               falling: bool = False, scen_round_off: bool = False) -> Decision | None:
        """L (M1): the line rows of the hold's root valued by ``value.row_value``; the decision of the best line's
        first step, a hold while saving for it or while this root's wait line is not back; None when the wait line
        is the best (the rules below act). ``cash``: after the in-flight rows' pending cash."""
        from bloonsim.decision_core import value as VAL
        from bloonsim.decision_core.options import WAIT_KEY
        from bloonsim.economy.sells import ECO_TOWERS
        from bloonsim.lab.answers import action_from_dict, price_actions

        gd = ctx.gd
        hb = int(hold["base_tick"])
        rows = [r for r in getattr(snap, "answer", ()) or () if r.get("kind") == "line"
                and int(r.get("base_tick", -1)) >= hb]
        if rows:
            top = max(int(r["base_tick"]) for r in rows)
            rows = [r for r in rows if int(r["base_tick"]) == top]  # one root's rows, never mixed
        info: dict[str, Any] = {"rows": len(rows), "root": None if not rows else int(rows[0]["base_tick"])}
        p1["lines"] = info
        wait = next((r for r in rows if r["key"] == WAIT_KEY and not r.get("refused")), None)
        if wait is None or gd is None:
            flags.append("lines_pending")
            return self._make(kind="hold", how="line", key="hold", actions=(), cost=0.0, sells=(),
                              reason=f"L: waiting for the wait line of this root ({len(rows)} line rows back)", **fin)
        if wait.get("round") is not None and int(wait["round"]) != int(rnd):
            # round 9 item 4: a root's rows are valued in the root's round, as the lab valued them (a decision made
            # after the round turned read the root of the round before at the next round's clock and prices: wait's
            # value moved 2,035 between two roots 30 ticks apart, baggage_claim t6354 / t6384)
            flags.append("lines_root_round")
            rnd = int(wait["round"])
        if (float(wait.get("t2_w") or 0.0) > 0.0 and not falling
                and (wait.get("t2") or {}).get("type") != wait.get("t2_type")):
            # round 9 item 1: the root has a second type: its wait row's read under it is not back yet (24 of 79
            # decisions of the first smoke chose on the top type alone, the root's wait value then moved by w2 x 4,700)
            flags.append("lines_pending_t2")
            return self._make(kind="hold", how="line", key="hold", actions=(), cost=0.0, sells=(),
                              reason=f"L: waiting for the wait line's read under his second type "
                                     f"{wait.get('t2_type')} (w {float(wait.get('t2_w') or 0.0):.2f})", **fin)
        la = self.mem.last_action_tick
        if la is not None and int(info["root"]) <= int(la) and not falling:
            # item 7 (design §5.2): our pending actions are part of a root made after them (the player stamps them on
            # the fork base); a root from before our last action does not know it: no choice on it (R9's work)
            flags.append("lines_root_predates_action")
            return self._make(kind="hold", how="line", key="hold", actions=(), cost=0.0, sells=(),
                              reason=f"L: the rows of root t{info['root']} predate our last action (t{int(la)}): "
                                     f"waiting for the root that carries it", **fin)
        try:
            loadout = tuple(state.config.loadouts[int(me)].towers) if state is not None else ()
        except (AttributeError, IndexError):
            loadout = ()
        vp = self.value_params(gd, loadout)
        # coordinator (5): no power in the pre-game round 0 unless the wait line leaks before our first payout
        lt, fp = wait.get("leak_tick"), wait.get("first_payout_tick")
        pregame_block = int(rnd) == 0 and not (lt is not None and fp is not None and int(lt) <= int(fp))
        if pregame_block:
            flags.append("lines_no_pregame_power")
        # the line table (``value.line_table``, the one definition the lab's stage-3 choice reads too): each row's
        # value against wait, allowed, the typed mix over his top two types (round 9 item 1), the stage-3 values and
        # each row's advantage over wait at the deepest depth both were read to; the pre-game power block is the core's
        tab = VAL.line_table(rows, wait, gd, rnd, vp,
                             barred=(lambda r: r.get("option") == "power") if pregame_block else None)
        if tab is None:
            flags.append("lines_pending")
            return self._make(kind="hold", how="line", key="hold", actions=(), cost=0.0, sells=(),
                              reason=f"L: the wait line of root t{info['root']} is not readable", **fin)
        rt_w = wait.get("round_ticks")
        mix = tab["mix"]
        if mix is not None:
            info["typed_mix"] = {"type": mix["type"], "w2": round(float(mix["w2"]), 4),
                                 "wait_v1": round(float(mix["v1"]), 2), "wait_v2": round(float(mix["v2"]), 2),
                                 "wait_v2_ref": round(float(mix["v2_ref"]), 2),
                                 "shift": round(float(mix["shift"]), 2), "how": dict(tab["how"])}
        meta = dict((getattr(snap, "meta", None) or {}).get("lines") or {})
        if meta and int(meta.get("base_tick", -1)) != int(info["root"]):
            meta = {}
        n_opt = rows[0].get("options") if rows else None
        unread = None if n_opt is None else max(0, int(n_opt) + 1 - len(rows))
        if meta:
            info["search"] = meta
            if meta.get("unread") is not None:
                unread = int(meta["unread"])  # M3: pruned options are not unread (the lab's count)
        # M2: the log carries every line row of a root once (both sides' end states, scenario, weight, stage, UB), at
        # the first decision that reads it
        lg = self.mem.lines_logged_root
        if not lg or lg[0] != info["root"]:
            lg = (info["root"], set())
        # M3: a row merged with its stage-2 scenarios is logged again
        # round 9 item 1: and once more when its second-type read joins it
        new = [r for r in rows if (r["key"], int(r.get("stage") or 1), bool(r.get("t2"))) not in lg[1]]
        if new:
            info["rows_full"] = [dict(r) for r in new]
            lg[1].update((r["key"], int(r.get("stage") or 1), bool(r.get("t2"))) for r in new)
        self.mem.lines_logged_root = lg
        # item 11 (design §3.3 item 4), same depth: the table's stage-3 values and each row's advantage
        # over wait at the deepest depth both were read to, (adv, at stage 3, wait's value there)
        flags.extend(tab["flags"])
        if tab["s3_applied"]:
            info["stage3"] = {k: round(float(v), 2) for k, v in tab["v3"].items()}
        scored = [(float(e["V"]), float(e["D"]), e["row"], e["rv"], bool(e["allowed"])) for e in tab["scored"]]
        order = [(float(e["V"]), float(e["D"]), e["row"], e["rv"], bool(e["allowed"])) for e in tab["entries"]]
        adv: dict[int, tuple[float, bool, float]] = {id(e["row"]): (float(e["adv"]), bool(e["s3"]), float(e["wait_v"]))
                                                     for e in tab["entries"]}
        w12 = float(tab["w12"])
        vw = next(x for x in scored if x[2] is wait)
        # round 10 decision C: each row's value on the near horizon's tail too (the ladder judge's near measure; a
        # logged column, the choice reads V): the top type's read, before the typed mix and stage 3
        v_near: dict[str, float] = {}
        if getattr(vp, "fw_end_round", None) is not None:
            vpn = VAL.near_params(vp)
            for x in scored:
                r = x[2]
                if r.get("rush_row") is not None:
                    continue
                try:
                    if r.get("scen_def") or r.get("send"):
                        rn = VAL.line_scen_value(r, gd, rnd, vpn, wait=None if r is wait else wait,
                                                 dfw=float(r.get("dfw") or 0.0), wait_round_ticks=rt_w)
                    else:
                        rn = VAL.line_row_value(r, gd, rnd, vpn, wait_round_ticks=rt_w,
                                                ref_end_tick=None if r is wait else wait.get("end_tick"))
                except Exception:  # noqa: BLE001 - a logged column never stops the choice
                    rn = None
                if rn is not None:
                    v_near[str(r["key"])] = float(rn["V"])
        info.update(options=n_opt, unread=unread, wait_value=round(vw[0], 2),
                    values=[{"key": x[2]["key"], "label": x[2].get("label"), "funding": x[2].get("funding"),
                             "cost": x[2].get("cost"), "V": round(x[0], 2), "D": round(x[1], 2),
                             "lives_lost": x[2].get("lives_lost"), "dead": bool(x[3]["dead"]),
                             "end_round": x[2].get("end_round"), "allowed": bool(x[4]),
                             "s3": bool(adv[id(x[2])][1]), "adv": round(adv[id(x[2])][0], 2),
                             **({"V1": round(float(x[3]["V1"]), 2)} if "V1" in x[3] else {}),
                             **({"t2_how": x[3]["t2_how"]} if x[3].get("t2_how") else {}),
                             **({"V_near": round(v_near[str(x[2]["key"])], 2)} if str(x[2]["key"]) in v_near
                                else {}),
                             **({"scen_read": x[3]["read"], "scen_est": x[3]["est"],
                                 "e_lives_lost": round(float(x[3]["e_lives_lost"]), 2),
                                 "dead_w": round(float(x[3]["dead_w"]), 4)} if "per" in x[3] else {})}
                            for x in order])
        if unread:
            flags.append(f"lines_unread:{unread}")

        def top_note(k: int = 5) -> str:
            return "; ".join(f"{x[2].get('label')} {adv[id(x[2])][0]:+,.0f}" for x in order[:k])

        margin = float(VAL.by_round(self.act_margin_by_round, rnd, 0.0) or 0.0)
        # the stage-3 rule: when wait carries a usable stage-3 read, a row is chosen over wait only on its advantage
        # measured at stage 3; the lab reads the first candidate on demand (``stage3_state`` of its meta)
        w3_ok = tab["w3"] is not None
        st3 = str(meta.get("stage3_state") or "done") if meta else "done"
        if meta and meta.get("stage3_state") is not None:
            info["stage3_state"] = st3
        # wait has no usable stage-3 read: its job is out, or none yet while the lab is about to submit one (every
        # option not yet read or pruned): held as for a pending job; a refused read or stage 3 off: stage 1/2
        s3m = (meta.get("stage3") or {}) if meta else {}
        w3_pending = bool(meta) and not w3_ok and (
            (WAIT_KEY in s3m and s3m.get(WAIT_KEY) is None) or (WAIT_KEY not in s3m and st3 == "pending"))
        # D: the engine's global power lock since our last power: a row that starts with a power is not chosen
        plock_n = _power_lock_ticks(gd)
        plock = self.mem.power_tick is not None and plock_n > 0 and int(now) - int(self.mem.power_tick) <= plock_n
        if not plock and state is not None:
            # the engine's own lock (a power the live reaction fired is not in ``mem.power_tick``)
            try:
                plock = float(getattr(state.players[int(me)], "global_power_lock", 0.0) or 0.0) > 0.0
            except Exception:  # noqa: BLE001 - a stand-in state: the memory's lock only
                plock = False

        def choosable(x: Any) -> bool:
            if not x[4] or x[2].get("refused"):
                return False
            if plock and x[2] is not wait and _line_power(x[2]):
                return False
            if w3_ok and st3 != "budget" and x[2] is not wait and not adv[id(x[2])][1]:
                return False
            return True

        # this decision's line table, for the live reaction's price (the same V as the choice): each line's advantage
        # over wait at the depth both were read to (wait: 0); only the rows the choice may take (the stage-3 rule, the
        # power lock), every other read row barred
        self.mem.line_table = {
            "root": info["root"], "round": int(rnd), "tick": int(now), "margin": margin,
            "values": {str(x[2]["key"]): float(adv[id(x[2])][0]) for x in scored if choosable(x)},
            "barred": {str(x[2]["key"]) for x in scored if not choosable(x)}}
        self.mem.saving = None
        # follow-up item 1 (design §3.4): the root does not act while an unread option's bound is above the best value
        # read; a deadline (a leak or his rush on our field before the next root) acts on what is read, counted
        bu = meta.get("best_unread_ub") if meta else None
        n_unread = int(meta.get("unread") or 0) if meta else 0
        # the lab's bound is on the stage-1/2 scale (``line_ub``, the unread options have no stage-3 read): wait's
        # stage-1/2 value plus the best advantage read
        advs = [adv[id(x[2])][0] for x in scored if x[4]]  # id: a dict key, never an order
        best_read = w12 + max(advs, default=0.0)
        if bu is not None and n_unread > 0 and float(bu) > best_read + 1e-6:
            dl = self._read_deadline(wait, state, me, gd, now, falling)
            hpd = _num(p1.get("hold_p_death"), 0.0) if isinstance(p1, Mapping) else 0.0
            # before lines_scenarios_from_round the hold's P(death) (the scenario reading) is no deadline
            if dl is None and self.read_hold_pdeath is not None and not scen_round_off \
                    and hpd > float(self.read_hold_pdeath) + 1e-12:
                dl = f"hold_p_death{hpd:.3f}"
            info["reading"] = {"unread": n_unread, "best_unread_ub": round(float(bu), 2),
                               "best_read": round(best_read, 2), "deadline": dl}
            if dl is None:
                flags.append(f"lines_reading:{n_unread}")
                return self._make(kind="hold", how="line", key="hold", actions=(), cost=0.0, sells=(),
                                  reason=f"L: reading this root: {n_unread} options unread, the best bound "
                                         f"{float(bu):,.0f} above the best value read {best_read:,.0f} "
                                         f"(top: {top_note()})", **fin)
            abr = n_unread
        else:
            abr = 0
        dl3: list[str | None] = []
        skip3: dict[str, int] = {}
        skip3_at: dict[str, int] = {}
        partial3 = False

        def deadline3() -> str | None:
            # the unread-options hold's deadline (no hold P(death) part), read once a decision
            if not dl3:
                dl3.append(self._read_deadline(wait, state, me, gd, now, falling))
            return dl3[0]

        # the stage-3 budget spent: a row with no stage-3 read is compared with wait at stage 1/2 on both sides, after
        # every row with a stage-3 advantage (a second pass over those rows, ``lines_stage12_on_budget``)
        on_budget: list[Any] = []
        seq, i, second = list(order), 0, False
        while True:
            if i >= len(seq):
                if second or not on_budget:
                    break
                seq, i, second = on_budget, 0, True
                flags.append(f"lines_stage12_on_budget:{len(on_budget)}")
            v, _dd, r, _rv, ok = seq[i]
            i += 1
            if not ok:
                continue
            a_r, deep_r, vwr = adv[id(r)]
            if r["key"] == WAIT_KEY or a_r <= max(1e-9, margin):
                if on_budget and not second:
                    i = len(seq)
                    continue
                info.update(chosen=WAIT_KEY)
                flags.append("lines_wait_best")
                return None
            if plock and _line_power(r):
                # D: inside the engine's global power lock a power is refused: the next row
                if "lines_power_global_lock" not in flags:
                    flags.append("lines_power_global_lock")
                continue
            if not deep_r and not second:
                if w3_ok and st3 == "budget":
                    on_budget.append(seq[i - 1])
                    continue
                if w3_ok:
                    # a row above wait read only at stage 1/2 while wait has its stage-3 read: held while its read is
                    # pending, else skipped (a deadline, or no read coming)
                    cut = False
                    if st3 == "pending":
                        dl = deadline3()
                        info["stage3_reading"] = {"row": r["key"], "adv12": round(a_r, 2), "deadline": dl}
                        if dl is None:
                            flags.append("lines_reading_stage3")
                            return self._make(kind="hold", how="line", key="hold", actions=(), cost=0.0, sells=(),
                                              reason=f"L: reading stage 3 of {r.get('label')} (its advantage "
                                                     f"{a_r:+,.0f} over wait read at stage 1/2 only; top: "
                                                     f"{top_note()})", **fin)
                        cut = True
                    # skipped: a deadline cut its pending read (``lines_no_stage3_deadline``), or no read is coming
                    # (the lab done: ``lines_no_stage3``)
                    tag = "lines_no_stage3_deadline" if cut else "lines_no_stage3"
                    skip3[tag] = skip3.get(tag, 0) + 1
                    if tag not in skip3_at:
                        skip3_at[tag] = len(flags)
                        flags.append(f"{tag}:{skip3[tag]}")
                    else:
                        flags[skip3_at[tag]] = f"{tag}:{skip3[tag]}"
                    continue
                if w3_pending and not partial3:
                    # wait's own stage-3 read is pending: held the same way; on a deadline compared at stage 1/2
                    dl = deadline3()
                    info["stage3_reading"] = {"row": WAIT_KEY, "adv12": round(a_r, 2), "deadline": dl}
                    if dl is None:
                        flags.append("lines_reading_stage3")
                        return self._make(kind="hold", how="line", key="hold", actions=(), cost=0.0, sells=(),
                                          reason=f"L: reading wait's stage 3 before {r.get('label')} (its advantage "
                                                 f"{a_r:+,.0f} read at stage 1/2; top: {top_note()})", **fin)
                    partial3 = True
                    flags.append("lines_stage3_partial")
            # the pair the choice compared: the row's and wait's value at the depth both were read to
            dep = {"adv": round(a_r, 2), "s3": bool(deep_r), "wait": round(vwr, 2)}
            if abr:
                flags.append(f"acted_before_read:{abr}")  # the deadline case only, with the count unread
                abr = 0
            if r.get("rush_row") is not None:
                # M5: a send of the offence lab: its sales, then its sends (and boost) at their offsets
                rr = r["rush_row"]
                cost = _num(rr.get("cost"), 0.0)
                prc = _proceeds(ours)
                sells = [int(t) for t in rr.get("sells") or ()]
                got = sum(prc.get(t, 0.0) for t in sells)
                if cost > cash + got + 1e-6:
                    flags.append(f"lines_rush_unaffordable:{rr['key']}")
                    continue  # a send is not saved for (its timing is the root's): the next best
                acts = rush_actions(rr, state, int(me), gd, ours)
                info.update(chosen=r["key"], chosen_value=round(v, 2), first_cost=round(cost, 2), depth=dep)
                return self._make(kind="rush", how="line", key=str(rr["key"]), actions=acts, cost=cost,
                                  sells=tuple(sells),
                                  reason=(f"L: send {rr['key']} value {v:,.0f} vs wait {vwr:,.0f} (his death in "
                                          f"{_num(_rv.get('his_dead_w'), 0.0):.0%} of the branches, our change "
                                          f"${_num(_rv.get('d_me'), 0.0):,.0f}; top: {top_note()})"), **fin)
            if r.get("spec"):
                # M4: an answer of the enumeration, enacted whole (its sales, then its purchases: a transaction);
                # payable when the cash and its own sales cover it, else saved for
                head = (f"L: line {r.get('label')} value {v:,.0f} vs wait {vwr:,.0f} (best of {len(scored)} lines "
                        f"read" + (f", {unread} unread" if unread else "") + f"; top: {top_note()})")
                cost = float(r.get("cost") or 0.0)
                got = sum(float(s[1]) for s in r.get("sells") or () if isinstance(s, (list, tuple)) and len(s) > 1)
                info.update(chosen=r["key"], chosen_value=round(v, 2), first_cost=round(cost, 2), depth=dep)
                if cost > cash + got + 1e-6:
                    info["saving"] = True
                    flags.append("lines_saving")
                    self.mem.saving = (str(r["key"]), float(cost - got), int(r["base_tick"]))
                    return self._make(kind="hold", how="line", key="hold", actions=(), cost=0.0, sells=(),
                                      reason=f"{head}: saving for it (${cost:,.0f}, cash ${cash:,.0f} + sales "
                                             f"${got:,.0f})", **fin)
                acts, fl = answer_actions(r)
                flags.extend(fl)
                sells = tuple(int(s[0]) if isinstance(s, (list, tuple)) else int(s) for s in r.get("sells") or ())
                if r.get("answer_kind") == "economy":
                    # M5: an economy move (the eco chain, a farm move, a withdrawal) is a line like any other
                    return self._make(kind="economy", how="line", key=str(r["key"]), actions=acts, cost=cost,
                                      sells=sells, reason=f"{head}: the economy move ${cost:,.0f}", **fin)
                return self._make(kind="answer", how="line", key=str(r["key"]), actions=acts, cost=cost, sells=sells,
                                  reason=f"{head}: the answer ${cost:,.0f}"
                                  + (f" funded by sales ${got:,.0f}" if got else ""), **fin)
            try:
                act = action_from_dict(r["first_action"])
            except Exception:  # noqa: BLE001 - a row whose action cannot be rebuilt (noted): the next one
                flags.append(f"lines_unbindable:{r['key']}")
                continue
            n = type(act).__name__
            if n in ("PlaceTower", "UpgradeTower"):
                c = price_actions(state, me, gd, (act,)) if state is not None else r.get("first_cost")
                if c is None:
                    flags.append(f"lines_unbindable:{r['key']}")
                    continue
                cost = float(c)
            else:
                cost = 0.0
            info.update(chosen=r["key"], chosen_value=round(v, 2), first_cost=round(cost, 2), depth=dep)
            head = (f"L: line {r.get('label')} value {v:,.0f} vs wait {vwr:,.0f} (best of {len(scored)} lines read"
                    + (f", {unread} unread" if unread else "") + f"; top: {top_note()})")
            if cost > cash + 1e-6:
                info["saving"] = True
                flags.append("lines_saving")
                self.mem.saving = (str(r["key"]), float(cost), int(r["base_tick"]))
                return self._make(kind="hold", how="line", key="hold", actions=(), cost=0.0, sells=(),
                                  reason=f"{head}: saving for its first step (${cost:,.0f}, cash ${cash:,.0f})", **fin)
            typ = str(getattr(act, "tower", "") or "")
            if n == "UpgradeTower" and state is not None:
                t = state.sides[int(me)].towers.get(int(act.tower_id))
                typ = str(getattr(t, "type_name", ""))
            kind = "economy" if typ in ECO_TOWERS else "answer"
            return self._make(kind=kind, how="line", key=str(r["key"]), actions=((0, act),), cost=cost, sells=(),
                              reason=f"{head}: its first step ${cost:,.0f}", **fin)
        info.update(chosen=WAIT_KEY)
        flags.append("lines_wait_best")
        return None

    def drop(self, decision: Any = None) -> bool:
        """A decision that never ran (the player held it behind a running transaction, the live loop held or
        cancelled its transaction before any step went out): what that decision wrote to the memory (the power
        tick, the last-action tick) is undone, and nothing else. ``decision``: its token (``Decision.token``, the stamp on its actions), the Decision, or None for the
        newest decision. A value a later decision wrote over is kept (that decision's own undo then restores what
        was there before the dropped one). True when a record was found and undone."""
        m = self.mem
        if not m.undo:
            return False
        if decision is None:
            idx = len(m.undo) - 1
        else:
            tok = decision if isinstance(decision, str) else getattr(decision, "token", None)
            idx = next((i for i in range(len(m.undo) - 1, -1, -1) if m.undo[i]["token"] == tok), None)
            if idx is None:
                return False
        rec = m.undo.pop(idx)
        self._undo_keys(rec, list(rec["set"]), m.undo[idx:])
        return True

    def not_run(self, decision: Any, not_run: Sequence[Any], actions: Sequence[Any] = ()) -> list[str]:
        """Part of a decision never ran (the harness dropped its tail, the engine refused a step) while other steps
        did: the memory writes that depend only on the steps that did not run are undone, nothing else: the power tick
        when no power use ran. The last-action tick stays (the steps that ran must be seen by the next rows).
        ``decision``: its token or the Decision; ``not_run``: the actions that did not run; ``actions``: all its
        actions. Returns the memory keys undone."""
        m = self.mem
        tok = decision if isinstance(decision, str) else getattr(decision, "token", None)
        idx = next((i for i in range(len(m.undo) - 1, -1, -1) if m.undo[i]["token"] == tok), None)
        if idx is None:
            return []
        rec = m.undo[idx]
        gone = {id(a) for a in not_run}
        ran = [a for a in actions if id(a) not in gone]
        keys = []
        if any(type(a).__name__ == "ActivatePower" for a in not_run) and \
                not any(type(a).__name__ == "ActivatePower" for a in ran):
            keys = [k for k in ("power_tick",) if k in rec["set"]]
        self._undo_keys(rec, keys, m.undo[idx + 1:])
        return keys

    def _undo_keys(self, rec: dict, keys: Sequence[str], later: Sequence[dict]) -> None:
        """Undo ``rec``'s writes of ``keys`` (removed from it); a key a ``later`` record wrote over keeps its value
        and that record's prior is re-pointed to ours."""
        m = self.mem
        for k in keys:
            prior, mine = rec["set"].pop(k)
            over = next((r for r in later if k in r["set"]), None)
            if over is not None:
                over["set"][k][0] = prior  # the next writer of this field now restores what was before ours
            elif getattr(m, k) == mine:
                setattr(m, k, prior)

    # ---- memory ----
    def _falling(self, now: int, lives: int | None) -> bool:
        m = self.mem
        m.lives = [(t, v) for t, v in m.lives if now - t <= self.falling_window_ticks]
        if lives is None:
            return False
        falling = any(int(v) > int(lives) for _t, v in m.lives)
        m.lives.append((int(now), int(lives)))
        return falling

    def _reserve_floor(self, rnd: int) -> float:
        """``reserve_by_round``'s dollars at ``rnd`` (the last entry whose round <= ``rnd``; none: 0)."""
        out = 0.0
        for r, usd in sorted((int(r), float(v)) for r, v in self.reserve_by_round):
            if r <= int(rnd):
                out = usd
        return out

    # ---- the decision ----
    def decide(self, tables: Any, *, eco: Any = None, belief: Any = None, obs: Any = None, state: Any = None,
               me: int = 0, tick: int | None = None, ctx: CoreContext | Mapping[str, Any] | None = None
               ) -> Decision | None:
        from bloonsim.lab.defence import rows_for_core as defence_rows
        from bloonsim.lab.store import TableStore, thaw

        ctx = _ctx(ctx)
        snap = tables
        store = TableStore(snap)
        me = int(me)
        now = int(tick if tick is not None else (snap.published_tick or 0))
        mem = self.mem
        if mem.last_tick is not None and now < int(mem.last_tick) - 60:
            mem.clear()  # the clock went back: a new match
        mem.last_tick = now
        ours, _his = (tuple(eco) if eco is not None else tuple(snap.eco))
        threats, answers = defence_rows(store, min_confidence_forks=self.min_answer_forks,
                                        max_staleness_ticks=self.max_staleness_ticks, now_tick=now)
        hold = next((r for r in answers if r["key"] == "hold"), None)
        if hold is None:
            return None
        rnd = int(getattr(ours, "round", 0) or 0) if ours is not None else 0
        if not rnd and state is not None:
            rnd = int(state.round.current or 0)
        cash = float(ctx.cash if ctx.cash is not None else (
            ours.cash if ours is not None else (state.players[me].cash if state is not None else 0.0)))
        falling = self._falling(now, _lives_of(obs, state, me))
        floor = float(self.p_floor)

        def pd(r: Mapping[str, Any]) -> float:
            if falling:
                bh = r.get("p_death_by_horizon") or {}
                if "now" in bh:
                    return _num(bh.get("now"), 1.0)
            return _num(r.get("p_death_expected"), 1.0)

        hold_pd = pd(hold)
        hold_h = thaw(hold.get("p_death_by_horizon")) or {}
        base = dict(tick=now, round=rnd, table_versions=thaw(snap.table_versions), tables_version=int(snap.version))
        p1: dict[str, Any] = {"hold_p_death": round(hold_pd, 6), "p_floor": floor, "hold_passes": hold_pd <= floor,
                              "hold_by_horizon": hold_h, "lives_falling": bool(falling),
                              "horizon": "now" if falling else "worst of now/+1/+2",
                              "worst_threat": _worst_threat(threats)}
        flags: list[str] = []
        # ---- enact-fix: the in-flight defence row's pending cash ----
        inf = getattr(ctx, "inflight", None)
        if inf:
            ps, pp = _num(inf.get("spend"), 0.0), _num(inf.get("proceeds"), 0.0)
            p1["inflight"] = {"tokens": list(inf.get("tokens") or ()), "spend": round(ps, 2),
                              "proceeds": round(pp, 2), "cash_seen": round(cash, 2),
                              "paths": sorted((int(t), int(p)) for t, p in inf.get("paths") or ()),
                              "selling": sorted(int(t) for t in inf.get("selling") or ())}
            cash = cash + pp - ps
            flags.append("inflight_guard")
        # before lines_scenarios_from_round the scenario reading is off in all its forms: the hold's P(death) (his
        # hypothetical rushes, the natural fork with our board frozen past the round) is no reserve and no reading
        # deadline; L decides on the line table (the recourse options included)
        scen_round_off = int(rnd) < int(self.lines_scenarios_from_round)
        reserve = self._reserve_floor(rnd)
        # the hold's expected leak (raw fork lives weighted by his rush masses; a death read uncapped), for the log
        leak = expected_leak(hold, lives=_lives_of(obs, state, me) or 150, horizons=("now",) if falling else None,
                             uncapped=True)
        p1.update(reserve=round(reserve, 2), hold_expected_leak=round(leak, 3))
        fin = dict(ctx=ctx, rnd=rnd, now=now, p1=p1, flags=flags, base=base, state=state)

        # ---- L: the best line by the value ----
        d = self._lines(snap, hold, state, me, ctx, rnd, now, cash, p1, flags, fin, ours=ours, falling=bool(falling),
                        scen_round_off=scen_round_off)
        if d is not None:
            return d  # the line's first step, or a hold while saving for it / waiting for the wait line
        if not scen_round_off:
            # M5: the wait line is best over every line, answer, economy move and send: hold
            return self._make(kind="hold", how="hold", key="hold", actions=(), cost=0.0, sells=(),
                              reason="hold: the wait line is the best of the lines, answers, economy moves and sends "
                                     "(L)", **fin)

        # ---- R5: the eco send (before lines_scenarios_from_round) ----
        p2: dict[str, Any] = {"moves": len(ctx.economy_moves)}
        fin["p2"] = p2
        for m in ctx.economy_moves:
            if m.move != "eco.chain":
                continue
            after = cash - float(m.cost)
            ok = after >= -1e-6 and after >= reserve - 1e-6 and (
                rnd >= self.early_eco_round or after >= self.early_eco_keep * cash - 1e-6)
            if not ok:
                flags.append(f"r5_keeps_too_little:{m.key}")
                continue
            p2.update(eco=m.key)
            return self._make(kind="economy", how="r5", key=m.key, actions=_shift(m.actions), cost=float(m.cost),
                              sells=(), reason=f"R5: eco send {m.key} (${float(m.cost):,.0f}, cash left "
                                               f"${after:,.0f} >= reserve ${reserve:,.0f})", **fin)
        return self._make(kind="hold", how="hold", key="hold", actions=(), cost=0.0, sells=(),
                          reason="hold: the wait line is the best line (L), no eco send", **fin)

    def _make(self, *, kind: str, how: str, key: str, actions: Sequence[tuple[int, Any]], cost: float,
              sells: Sequence[int], reason: str, ctx: CoreContext, rnd: int, now: int, p1: Mapping[str, Any],
              flags: list[str], base: Mapping[str, Any], state: Any = None,
              p2: Mapping[str, Any] | None = None) -> Decision:
        full = {"answer": None, "rush": None, "economy": None}
        if kind != "hold":
            full[kind] = key
        label = str(key) if kind != "hold" else "hold"
        acts = tuple(actions)
        d = Decision(tick=int(base["tick"]), round=int(base["round"]), kind=kind, how=how, keys=full, actions=acts,
                     cost=float(cost), sells=tuple(int(t) for t in sells), reason=reason, p1=dict(p1), p3={},
                     p2=dict(p2 or {}), table_versions=dict(base["table_versions"]),
                     tables_version=int(base["tables_version"]), flags=tuple(flags),
                     token=make_token(ctx.seq, label, [a for _o, a in acts]), seq=int(ctx.seq))
        if acts:
            m = self.mem
            rec: dict[str, Any] = {"token": d.token, "tick": int(now), "set": {}}
            m.undo.append(rec)
            del m.undo[:-UNDO_KEEP]
            m.write(rec, "last_action_tick", int(now))
            if any(type(a).__name__ == "ActivatePower" for _o, a in acts):
                m.write(rec, "power_tick", int(now))
        return d


#: the live bot's core (the table player's default; ``tools/replay_session.py --core tables`` studies it)
LIVE_CORE = RuleCoreV2


def _lives_of(obs: Any, state: Any, me: int) -> int | None:
    try:
        v = getattr(getattr(obs, "me", None), "lives", None)
        if v is not None:
            return int(v)
    except (TypeError, ValueError):
        pass
    try:
        return int(state.players[int(me)].lives) if state is not None else None
    except Exception:  # noqa: BLE001 - a stand-in state
        return None


def expected_leak(row: Mapping[str, Any], *, lives: int = 150, horizons: Sequence[str] | None = None,
                  uncapped: bool = False) -> float:
    """F2 (loss reading 2026-11-12): an ANSWER row's expected lives lost, raw fork leaks (not calibrated): per
    horizon ``natural fork leak x p_none + sum over its THREAT readings of p x raw lives lost + p_drop x the row's
    largest read leak at that horizon (its readings and the natural fork)``, the worst horizon (of ``horizons`` when
    given and present: "now" while our lives fall, as P1). A failed fork (no reading) counts ``lives``. The masses
    come from the row (``per_threat[k].p`` / ``.horizon``, ``p_none_by_horizon``, ``p_drop_by_horizon``; the
    DefenceLab stamps them); a row without them: every reading at one horizon, ``p_none = 1 - sum p``, no drop.
    ``uncapped`` (B5): a reading in which we die counts its ``lives_uncapped`` (the
    natural fork its ``natural_lives_lost.uncapped``) instead of the lives we had, so a row that delays the death
    reads a smaller leak (``DefenceLab._uncapped``)."""
    from bloonsim.lab.store import thaw

    per = thaw(row.get("per_threat")) or {}
    nll = thaw(row.get("natural_lives_lost")) or {}
    nat = nll.get("fork")
    if uncapped and nll.get("uncapped") is not None:
        nat = nll.get("uncapped")
    nat_l = float(lives) if nat is None else float(nat)
    pn = thaw(row.get("p_none_by_horizon")) or {}
    pdrop = thaw(row.get("p_drop_by_horizon")) or {}
    by_h: dict[str, list[tuple[float, float]]] = {}
    for v in per.values():
        if not isinstance(v, Mapping):
            continue
        h = str(v.get("horizon") or "?")
        raw = v.get("lives_lost")
        if uncapped and v.get("lives_uncapped") is not None:
            raw = v.get("lives_uncapped")
        by_h.setdefault(h, []).append((_num(v.get("p"), 0.0), float(lives) if raw is None else float(raw)))
    hs = set(pn) | set(by_h)
    if not hs:
        hs = {"now"}
    if horizons:
        want = [h for h in hs if h in set(horizons)]
        if want:
            hs = set(want)
    out = 0.0
    for h in hs:
        rows = by_h.get(h, [])
        p_none = _num(pn.get(h), max(0.0, 1.0 - sum(p for p, _l in rows))) if h in pn else \
            max(0.0, 1.0 - sum(p for p, _l in rows))
        worst = max([lv for _p, lv in rows] + [nat_l])
        out = max(out, sum(p * lv for p, lv in rows) + p_none * nat_l + _num(pdrop.get(h), 0.0) * worst)
    return float(out)


def _power_lock_ticks(gd: Any) -> int:
    """The rules' global power cooldown (``PowerGlobalCooldown``: 4 s in Default, 0 in Boosts Only) in ticks (0: no
    game data)."""
    try:
        from bloonsim.constants import DT

        return int(math.ceil(float(getattr(gd.rules, "power_global_cooldown", 0.0) or 0.0) / float(DT) - 1e-9))
    except Exception:  # noqa: BLE001 - no game data (synthetic tables)
        return 0


def cheapest_tower_price(gd: Any, loadout: Sequence[str]) -> float | None:
    """The placement price (base cost x the price modifier, multiples of 5) of the cheapest non-eco, non-manual-aim
    tower type of ``loadout``; None when it has none (coordinator 2026-11-13 (5): a power use's starting worth)."""
    from bloonsim.economy.sells import ECO_TOWERS

    try:
        from bloonsim.loadout.loadouts import MANUAL_AIM_TOWERS
    except Exception:  # noqa: BLE001
        MANUAL_AIM_TOWERS = ()  # noqa: N806
    pm = float(getattr(gd.rules, "price_modifier", 1.0))
    prices = [round(float(gd.towers[t].base_cost) * pm / 5.0) * 5.0 for t in loadout
              if t in gd.towers and t not in ECO_TOWERS and t not in MANUAL_AIM_TOWERS]
    return min(prices) if prices else None


def _sell_mod(gd: Any) -> float:
    try:
        return float(getattr(gd.rules, "sell_price_modifier", 0.8) or 0.8)
    except AttributeError:
        return 0.8


# ------------------------------------------------------------------------------------------------------------------
# helpers
# ------------------------------------------------------------------------------------------------------------------

def _ctx(ctx: Any) -> CoreContext:
    if ctx is None:
        return CoreContext()
    if isinstance(ctx, CoreContext):
        return ctx
    if isinstance(ctx, Mapping):
        return CoreContext(gd=ctx.get("gd"), economy_moves=tuple(ctx.get("economy_moves") or ()),
                           cash=ctx.get("cash"), seq=int(ctx.get("seq", 0) or 0), inflight=ctx.get("inflight"))
    return CoreContext(gd=getattr(ctx, "gd", None), economy_moves=tuple(getattr(ctx, "economy_moves", ()) or ()),
                       cash=getattr(ctx, "cash", None), seq=int(getattr(ctx, "seq", 0) or 0),
                       inflight=getattr(ctx, "inflight", None))


def _line_power(r: Mapping[str, Any]) -> bool:
    """A line row whose actions start with a power (a power option, an answer with a power, a reaction whose first
    action is ``ActivatePower``, e.g. ``line:react:RedHotSpikes``): the engine's global power lock refuses it."""
    if r.get("option") == "power" or r.get("power"):
        return True
    sp = r.get("spec")
    if isinstance(sp, Mapping) and sp.get("power"):
        return True
    fa = r.get("first_action")
    return isinstance(fa, Mapping) and str(fa.get("type")) == "ActivatePower"


def _worst_threat(threats: Sequence[Any]) -> dict[str, Any] | None:
    if not threats:
        return None
    t = threats[0]  # by rank = p x p_death_hold, highest first
    return {"key": t["key"], "p": _num(t.get("p"), 0.0), "p_death_hold": t.get("p_death_hold"),
            "family": t.get("family"), "moab": bool(t.get("moab"))}


def _proceeds(ours: Any) -> dict[int, float]:
    """Per tower id what selling it pays (an eco tower's sell value plus a bank's withdrawable balance, a defence
    tower's sell value) from our ECO row."""
    if ours is None:
        return {}
    out = {int(f.tower_id): float(f.sell_value) for f in getattr(ours, "farms", ()) or ()}
    for b in getattr(ours, "banks", ()) or ():
        out[int(b.tower_id)] = out.get(int(b.tower_id), 0.0) + float(b.withdrawable)
    for d in getattr(ours, "defence", ()) or ():
        out[int(d.tower_id)] = float(d.sell_value)
    return out


def answer_actions(row: Mapping[str, Any]) -> tuple[tuple[tuple[int, Any], ...], list[str]]:
    """An ANSWER row's actions (its ``AnswerSpec``; the tiers naming ``NEW_TOWER`` left out and flagged), the first
    at offset 0."""
    from bloonsim.lab.answers import NEW_TOWER, AnswerSpec
    from bloonsim.lab.store import thaw

    spec = AnswerSpec.from_dict(thaw(row["spec"]))
    keep = [(o, a) for o, a in spec.actions if getattr(a, "tower_id", None) != NEW_TOWER]
    flags = ["new_tower_tiers_deferred"] if len(keep) < len(spec.actions) else []
    return _shift(keep), flags


def rush_actions(row: Mapping[str, Any], state: Any, me: int, gd: Any, ours: Any) -> tuple[tuple[int, Any], ...]:
    """A RUSH row's actions: its funding sales at offset 0 (a bank withdrawn first), then the plan's sends at their
    purchase offsets from the row's base tick and its Bloon Boost (``fork.forker.plan_actions``)."""
    from bloonsim.lab.offence import sell_actions
    from bloonsim.lab.store import thaw
    from bloonsim.rush.enumerate import _plan_from_dict

    banks = {int(b.tower_id) for b in getattr(ours, "banks", ()) or ()} if ours is not None else set()
    sells = [(int(t), 0.0, int(t) in banks) for t in row.get("sells") or ()]
    out = list(sell_actions(sells, 0))
    plan = _plan_from_dict(thaw(row["spec"])["plan"])
    base = int(row["base_tick"])
    if state is not None and gd is not None:
        from bloonsim.fork.forker import plan_actions

        out += plan_actions(plan, state, int(me), gd, base)
    else:
        from bloonsim.match.actions import SendBloons

        out += [(int(t) - base, SendBloons(so.bloonset, camo=so.camo, regrow=so.regrow))
                for so, t in zip(plan.sends, plan.purchase_ticks)]
    return _shift(out)


__all__ = ["LIVE_CORE", "P_FLOOR", "RuleCoreV2", "answer_actions", "expected_leak", "make_token", "rush_actions"]
