"""Oracle timeline of one evaluation game against the best-response rusher (diagnosis tooling, not a player).

Replays game ``--index`` of an evaluation (``bloonsim.eval.harness.build_jobs``: the same match seed, map, side,
jitter and opponent as ``tools/evaluate.py --seed S``) in this process, on the C++ engine, with the same player
loop as ``bloonsim.match.pool.play_match``, and records at every decision of both players what they thought and did.
Privileged reads (the opponent's TRUE cash, the true match state for oracle forks) are made here, outside
``bloonsim/decision/``; the players are never changed (the final ``state_hash`` equals the evaluation's, and the
oracle pass is checked against the plain pass).

Pass 1 (always): the timeline (``rows``): from ``--from-round``, for each decision of the bot that thought or
ordered something (and every ``--sample-s`` seconds): round / tick, bot lives and cash, the opponent's true cash and
income vs the bot's belief interval (``OpponentBelief.cash`` / ``wealth``), the lenient estimate and the cash the
live finders plan with (``bounds.live_cash``); the vulnerability finder's thinks (plans, verdicts, tolerance, armed
set, fix) summarised from ``vuln_trace``; orders (defend, accept-leak, kill, counter-rush, reactions); rush events
(first spawn, event, reaction, field verdicts); the bot's kill thinks; ``br``'s kill thinks and kill orders; leaks.
Per round: income, cash, board sell value, lives, spend on eco sends / attack sends / towers (``econ``).

Pass 2 (``--oracle``, the same game again, deterministic):

* at every vulnerability think of the bot from ``--from-round``: the vulnerability finder re-run on the bot's belief
  state with the opponent's TRUE cash, a wider lattice (``--oracle-plans``, spacings ``allout,spaced:2``, Bloon
  Boost at its earliest) and the bot's tolerance: does a breaking rush exist that the bot's own think did not see
  ("hole")?
* at the bot's last decision before each ``br`` kill order (pass 1): ``br``'s actual kill sends (the actions it
  submitted for that order, at their ticks) forked against (B) the TRUE state and (C) the bot's belief, with a copy
  of the bot's reaction policy as armed then (the vulnerability finder's own fork, ``VulnForker.run_vuln``), compared
  with what the match lost over the same window: a fork that holds while the match leaks is a finder correctness
  question (or a live behaviour the fork does not model).

Usage (from the worktree root, through tools/venv_run.py):
  tools/diagnose_game.py --index 3 [--seed 1] [--bot search] [--opponent br] [--variant k=v[,k=v]]
                         [--visibility memory|hidden|full]
                         [--from-round 15] [--oracle] [--oracle-plans 32] [--oracle-forks 32]
                         [--md PATH] [--json PATH]
Default outputs: docs/decision/results/diag_br_<match seed>.md / .json (``--variant`` adds a suffix).
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

TPS = 60


# ----------------------------------------------------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------------------------------------------------

def _f(x: Any, nd: int = 0) -> Any:
    if x is None:
        return None
    try:
        return round(float(x), nd) if nd else int(round(float(x)))
    except (TypeError, ValueError):
        return x


def _inner(slot: Any) -> Any:
    p = slot.player
    return getattr(p, "inner", p)


def _board_value(obs: Any) -> int:
    return int(sum(int(t.sell_value or 0) for t in (obs.my_board.towers or ()) if t.kind == "tower"))


def _action_cost(inner: Any, obs: Any, a: Any) -> tuple[str, float]:
    """(kind, cost) of an action the player submitted: eco send / attack send / tower / power / other."""
    from bloonsim.match.actions import ActivatePower, PlaceTower, SellTower, SendBloons, UpgradeTower

    if isinstance(a, SendBloons):
        opt = next((o for o in obs.send_menu if o.bloonset == a.bloonset), None)
        if opt is None:
            return "send", 0.0
        cost = float(opt.cost)
        if a.camo and opt.camo_cost is not None:
            cost = float(opt.camo_cost)
        if a.regrow and opt.regrow_cost is not None:
            cost = max(cost, float(opt.regrow_cost))
        return ("eco_send" if float(opt.income_change) > 0 else "attack_send"), cost
    k = getattr(inner, "knowledge", None)
    if isinstance(a, PlaceTower):
        return "tower", float(k.place_cost(a.tower)) if k is not None else 0.0
    if isinstance(a, UpgradeTower):
        t = next((t for t in (obs.my_board.towers or ()) if t.id == a.tower_id), None)
        if t is None or k is None:
            return "tower", 0.0
        try:
            return "tower", float(k.upgrade_cost(t.type_name, a.path, t.p1 if a.path == 0 else t.p2))
        except Exception:  # noqa: BLE001
            return "tower", 0.0
    if isinstance(a, SellTower):
        return "sell", 0.0
    if isinstance(a, ActivatePower):
        return "power:" + str(a.power), 0.0
    return type(a).__name__, 0.0


def _vuln_summary(recs: list[dict[str, Any]]) -> dict[str, Any]:
    """One vulnerability think's fork records (``SearchPlayer.vuln_trace``) summarised."""
    if not recs:
        return {}
    h = recs[0]
    plans: dict[str, dict[str, Any]] = {}
    for r in recs:
        p = plans.setdefault(r["plan"] if r.get("plan") else "<baseline>",
                             {"cost": r.get("cost"), "verdicts": {}, "max_lost": 0})
        p["verdicts"][r.get("set", "?")] = r.get("verdict")
        p["max_lost"] = max(p["max_lost"], int(r.get("lives_lost") or 0))
    real = {k: v for k, v in plans.items() if k not in ("<baseline>", "None", None)}
    costs = [v["cost"] for v in real.values() if v["cost"] is not None]
    worst = None
    for k, v in real.items():
        if all(x != "held" for x in v["verdicts"].values()):
            if worst is None or v["max_lost"] > worst[1]:
                worst = (k, v["max_lost"])
    return {"opp_cash": h.get("opp_cash"), "tolerance": h.get("tolerance"), "armed": h.get("armed"),
            "safe": h.get("safe"), "baseline_lost": h.get("baseline_lost"), "rush_event": h.get("rush_event"),
            "forks": len(recs), "plans": len(real), "max_plan_cost": max(costs) if costs else None,
            "families": sorted({k.split("|")[0] for k in real})[:12],
            "spacings": sorted({k.split("|")[1] for k in real if "|" in k}),
            "boosted": sum(1 for k in real if "boost" in k),
            "never_held": worst}


def _family(key: str) -> str:
    from bloonsim.eval.players import key_family

    return key_family(key)


# ----------------------------------------------------------------------------------------------------------------
# the game
# ----------------------------------------------------------------------------------------------------------------

def make_job(args: argparse.Namespace, gd: Any) -> tuple[Any, Any, str]:
    from bloonsim.eval.harness import EvalConfig, build_jobs, variant_spec

    from bloonsim.eval.harness import with_behaviour

    bot = with_behaviour(args.bot, getattr(args, "behaviour", None))
    bot = variant_spec(bot, args.variant) if args.variant else bot
    cfg = EvalConfig(bot=bot, opponent=args.opponent, maps=tuple(m for m in args.maps.split(",") if m),
                     seed=args.seed, max_minutes=args.max_minutes, visibility=getattr(args, "visibility", "memory"))
    jobs, metas = build_jobs(cfg, gd, args.index, 1)
    return jobs[0], metas[0], bot


class Diag:
    """One pass over the game (see the module docstring)."""

    def __init__(self, args: argparse.Namespace, gd: Any, job: Any, meta: Any, *, oracle: bool = False,
                 attempts: list[dict[str, Any]] | None = None,
                 decomp_targets: list[dict[str, Any]] | None = None) -> None:
        self.args, self.gd, self.job, self.meta = args, gd, job, meta
        self.b = meta.bot_side
        self.o = 1 - self.b
        self.oracle = oracle
        self.attempts_p1 = attempts or []
        self.rows: list[dict[str, Any]] = []
        self.econ: dict[int, dict[str, Any]] = {}
        self.spend: dict[int, dict[str, float]] = {}
        self.br_actions: list[dict[str, Any]] = []  # (tick, action repr, kill-order label) of br's kill sends
        self.br_kill_actions: list[tuple[int, Any, str]] = []
        self.oracle_holes: list[dict[str, Any]] = []
        self.replays: list[dict[str, Any]] = []
        self.lives_hist: list[tuple[int, int, int]] = []  # (tick, round, bot lives)
        self._n = {"bthinks": 0, "borders": 0, "bvuln": 0, "othinks": 0, "oorders": 0}
        self._last_sample = -10 ** 9
        self._last_lives: int | None = None
        self._pre_dec: dict[int, int] = {}  # attempt tick -> the bot's last decision tick before it (pass 2)
        self.vuln_reports: list[dict[str, Any]] = []  # every VulnReport of the bot (find_vulnerabilities wrapper)
        self._in_oracle = False
        self.actions_log: list[tuple[int, int, int, Any]] = []  # (decision tick, apply tick, player, action)
        self.kill_actions: list[tuple[int, int, Any, str]] = []  # (apply tick, player, action, kill order label)
        self.decomp_targets: list[dict[str, Any]] = decomp_targets or []
        self.decomps: dict[int, dict[str, Any]] = {}
        self.hook: Any = None

    # -- the loop (bloonsim.match.pool._play with hooks) --
    def play(self) -> dict[str, Any]:
        from bloonsim.fast import Rollout
        from bloonsim.match.match import match_info, new_state
        from bloonsim.match.pool import _bind, _native_config, _slots

        job, gd = self.job, self.gd
        r = Rollout(new_state(_native_config(job.config), gd), gd, copy=False, require_native=True)
        slots = _slots(job, gd)
        _bind(slots, r)
        st = r.state
        vis = st.config.visibility
        for i, s in enumerate(slots):
            s.player.reset(match_info(st, gd, i))
            s.next_decision_tick = max(s.next_decision_tick, st.tick)
            s.last_observed_tick = st.tick
        self.r, self.slots = r, slots
        targets = sorted(a["tick"] for a in self.attempts_p1)
        t_wall = time.perf_counter()
        import bloonsim.decision.vulnfinder as vfmod

        orig = vfmod.find_vulnerabilities
        self._orig_fv = orig
        diag = self

        def recording_fv(state: Any, me: int, plans: Any, *a: Any, **kw: Any) -> Any:
            # observation only: the report is returned unchanged; records whether the plan loop ran out of budget
            # (VulnReport.exhausted: plans after the cut are unjudged, and the report still reads safe)
            rep = orig(state, me, plans, *a, **kw)
            if me == diag.b and not diag._in_oracle:
                n_eval = len(rep.vulns)
                diag.vuln_reports.append({
                    "tick": int(state.tick), "plans_total": len(plans), "evaluated": n_eval,
                    "exhausted": bool(rep.exhausted), "forks": rep.forks, "safe": rep.safe,
                    "plans": [p.key for p in plans], "unjudged": [p.key for p in list(plans)[n_eval:]],
                    "verdicts": {v.plan.key: v.verdict + (f" ({v.inferred})" if v.inferred else "")
                                 for v in rep.vulns}})
            return rep

        vfmod.find_vulnerabilities = recording_fv
        try:
            return self._loop(r, slots, vis, targets, t_wall)
        finally:
            vfmod.find_vulnerabilities = orig

    def _loop(self, r: Any, slots: Any, vis: Any, targets: list[int], t_wall: float) -> dict[str, Any]:
        dec_targets = {x["tick"]: x for x in self.decomp_targets}
        while not r.over:
            t = r.tick
            if t in dec_targets and t not in self.decomps:
                self._decompose(dec_targets[t])
            if any(t >= s.next_decision_tick for s in slots):
                for i, s in enumerate(slots):
                    if t < s.next_decision_tick:
                        continue
                    obs = r.observe(i, vis[i], s.last_observed_tick, native=True)
                    s.last_observed_tick = t
                    if i == self.b and self.oracle and targets:
                        # the bot's last decision before a br kill order: fork br's actual sends from here
                        nxt = s.next_decision_tick + max(1, s.decision_period_ticks)
                        for T in targets:
                            if t < T <= nxt and T not in self._pre_dec:
                                self._pre_dec[T] = t
                                self._in_oracle = True
                                try:
                                    self._replay_attempt(T, obs)
                                finally:
                                    self._in_oracle = False
                    if self.hook is not None:
                        self.hook(self, i, t, obs)  # tooling hook (tools/diag_kill_repro.py); must not mutate
                    pre = self._pre(i, obs)
                    acts = s.player.act(obs)
                    at = t + max(0, s.reaction_delay_ticks)
                    for a in acts:
                        r.submit(i, a, at_tick=at)
                        self.actions_log.append((t, at, i, a))
                    self._log_kill_actions(i, acts, at, pre)
                    self._post(i, obs, acts, at, pre)
                    s.next_decision_tick = t + max(1, s.decision_period_ticks)
            nxt = min(s.next_decision_tick for s in slots)
            r.step(max(1, nxt - t))
        oc = r.outcome()
        return {"winner": oc.winner, "reason": oc.reason, "end_tick": oc.tick, "end_round": oc.round,
                "lives": list(oc.lives), "state_hash": r.state_hash(), "wall_s": round(time.perf_counter() - t_wall, 1)}

    # -- kill orders: the actions each player submitted for them, and the decomposition forks --
    def _log_kill_actions(self, i: int, acts: Any, at: int, pre: dict[str, Any]) -> None:
        from bloonsim.match.actions import ActivatePower, SendBloons

        inner = _inner(self.slots[i])
        orders = getattr(inner, "orders", ())
        new_orders = orders[pre["orders"]:]
        k = getattr(inner, "_kill", None) or pre["kill"]
        if k is None and not any(" kill " in o for o in new_orders):
            return
        label = k.label if k is not None else next(o.split()[3] for o in new_orders if " kill " in o)
        for a in acts or ():
            if isinstance(a, SendBloons) or (isinstance(a, ActivatePower) and "Bloon" in str(a.power)
                                             and "Boost" in str(a.power)):
                self.kill_actions.append((at, i, a, label))

    def _decompose(self, tg: dict[str, Any]) -> None:
        """Fork the true state at the tick a kill order was created (before any decision at that tick) and replay
        from the pass-1 action log: (1) the attacker's kill actions only (the defender passive: what both finders'
        forks assume, minus reactions), (2) plus the defender's power activations, (3) plus every defender action
        (its builds, upgrades, sells, sends: the live play the forks do not model), (4) every action of both
        players (= the match; sanity). Defender lives lost by the horizon in each."""
        from bloonsim.match.actions import ActivatePower

        T, att = tg["tick"], tg["attacker"]
        dfd = 1 - att
        kill = [(at, a) for (at, a) in tg["actions"]]
        if not kill:
            return
        end = min(max(at for at, _ in kill) + int(self.args.replay_window_s * TPS), tg.get("end", 10 ** 9))
        log = [(dec, at, p, a) for (dec, at, p, a) in tg["log"] if dec >= T and at <= end]
        variants = {
            "kill_only": [(at, att, a) for at, a in kill],
            "plus_def_powers": [(at, att, a) for at, a in kill]
            + [(at, p, a) for (_d, at, p, a) in log if p == dfd and isinstance(a, ActivatePower)],
            "plus_def_all": [(at, att, a) for at, a in kill] + [(at, p, a) for (_d, at, p, a) in log if p == dfd],
            "full_match": [(at, p, a) for (_d, at, p, a) in log],
        }
        out: dict[str, Any] = {"tick": T, "attacker": "bot" if att == self.b else "br", "label": tg["label"],
                               "end_tick": end, "lives0": int(self.r.lives(dfd))}
        for name, acts in variants.items():
            rr = self.r.clone()
            for at, p, a in sorted(acts, key=lambda x: x[0]):
                rr.submit(p, a, at_tick=max(at, rr.tick))
            while not rr.over and rr.tick < end:
                rr.step(min(600, end - rr.tick))
            out[name] = {"lost": int(out["lives0"] - rr.lives(dfd)), "dead": bool(rr.game_over(dfd))}
        self.decomps[T] = out

    # -- per decision --
    def _pre(self, i: int, obs: Any) -> dict[str, Any]:
        inner = _inner(self.slots[i])
        return {"kill": getattr(inner, "_kill", None), "orders": len(getattr(inner, "orders", ()))}

    def _cash_view(self, inner: Any) -> dict[str, Any]:
        from bloonsim.decision.belief import OpponentBelief
        from bloonsim.decision.bounds import live_cash, model_for

        m = inner.model
        out: dict[str, Any] = {"true_cash": _f(self.r.cash(self.o)), "true_income": _f(self.r.income(self.o))}
        if m is None:
            return out
        try:
            out["planned"] = _f(live_cash(m, inner.scfg))
            out["worst_case"] = _f(m.cash_hi(inner.scfg.opp_cash_margin, inner.scfg.opp_cash_abs))
            if isinstance(m, OpponentBelief):
                c, w, inc = m.cash(), m.wealth(), m.income()
                out["belief_cash"] = [_f(c.lo), _f(c.hi)]
                out["belief_wealth"] = [_f(w.lo), _f(w.hi)]
                out["belief_income"] = [_f(inc.lo), _f(inc.hi)]
                out["lenient"] = _f(model_for("lenient").estimate(m).cash)
        except Exception as e:  # noqa: BLE001 - diagnosis must not stop the game
            out["err"] = f"{type(e).__name__}: {e}"
        return out

    def _post(self, i: int, obs: Any, acts: Any, at: int, pre: dict[str, Any]) -> None:
        inner = _inner(self.slots[i])
        rnd = int(obs.round)
        if i == self.b:
            self._econ(obs, inner, acts)
            lives = int(obs.me.lives or 0)
            if self._last_lives is not None and lives < self._last_lives:
                self.lives_hist.append((int(obs.tick), rnd, self._last_lives - lives))
                if rnd >= self.args.from_round:
                    self.rows.append({"tick": int(obs.tick), "round": rnd, "who": "bot", "kind": "leak",
                                      "text": f"-{self._last_lives - lives} lives -> {lives}"})
            self._last_lives = lives
            n = self._n
            new_thinks = inner.thinks[n["bthinks"]:]
            new_orders = inner.orders[n["borders"]:]
            new_vuln = inner.vuln_trace[n["bvuln"]:]
            n["bthinks"], n["borders"], n["bvuln"] = len(inner.thinks), len(inner.orders), len(inner.vuln_trace)
            if rnd < self.args.from_round:
                return
            base = {"tick": int(obs.tick), "round": rnd, "who": "bot", "lives": lives,
                    "cash": _f(obs.me.cash), "income": _f(obs.me.income)}
            cv = None
            if new_thinks or new_orders or obs.tick - self._last_sample >= int(self.args.sample_s * TPS):
                cv = self._cash_view(inner)
                self._last_sample = int(obs.tick)
            for th in new_thinks:
                row = {**base, "kind": f"think-{th.kind}", "text": th.outcome, "forks": th.forks,
                       "cash_regime": getattr(th, "cash_regime", None), **(cv or {})}
                if th.kind == "threat":
                    row["vuln"] = _vuln_summary([v for v in new_vuln if v.get("tick") == th.tick]) or None
                    vr = next((x for x in reversed(self.vuln_reports) if x["tick"] == th.tick), None)
                    if vr is not None:
                        row["judged"] = {"evaluated": vr["evaluated"], "plans_total": vr["plans_total"],
                                         "exhausted": vr["exhausted"]}
                    if self.oracle:
                        self._in_oracle = True
                        try:
                            row["oracle"] = self._oracle_hole(inner, obs)
                        finally:
                            self._in_oracle = False
                self.rows.append(row)
            for o in new_orders:
                self.rows.append({**base, "kind": "order", "text": o, **(cv or {})})
            if not new_thinks and not new_orders and cv is not None:
                self.rows.append({**base, "kind": "sample", "text": "", **cv})
        else:
            n = self._n
            new_thinks = inner.thinks[n["othinks"]:]
            new_orders = inner.orders[n["oorders"]:]
            n["othinks"], n["oorders"] = len(inner.thinks), len(inner.orders)
            kill_active = pre["kill"] is not None or getattr(inner, "_kill", None) is not None or any(
                " kill " in o for o in new_orders)
            if kill_active and acts:
                from bloonsim.match.actions import ActivatePower, SendBloons

                label = (getattr(inner, "_kill", None) or pre["kill"])
                label = label.label if label is not None else next(
                    (o.split()[3] for o in new_orders if " kill " in o), "?")
                for a in acts:
                    if isinstance(a, SendBloons) or (isinstance(a, ActivatePower) and "Boost" in str(a.power)
                                                     and "Bloon" in str(a.power)):
                        self.br_kill_actions.append((at, a, label))
                        self.br_actions.append({"tick": at, "round": rnd, "label": label, "action": repr(a)})
            if rnd < self.args.from_round:
                return
            tc = _f(self.r.cash(i))
            for th in new_thinks:
                if th.kind == "kill":
                    self.rows.append({"tick": int(obs.tick), "round": rnd, "who": "br", "kind": "br-kill-think",
                                      "text": th.outcome, "br_cash": tc, "forks": th.forks})
            for o in new_orders:
                self.rows.append({"tick": int(obs.tick), "round": rnd, "who": "br", "kind": "br-order", "text": o,
                                  "br_cash": tc})

    def _econ(self, obs: Any, inner: Any, acts: Any) -> None:
        rnd = int(obs.round)
        if rnd not in self.econ:
            self.econ[rnd] = {"tick": int(obs.tick), "income": _f(obs.me.income), "cash": _f(obs.me.cash),
                              "board": _board_value(obs), "lives": int(obs.me.lives or 0),
                              "opp_income": _f(self.r.income(self.o)), "opp_cash": _f(self.r.cash(self.o))}
        sp = self.spend.setdefault(rnd, {})
        for a in acts or ():
            k, c = _action_cost(inner, obs, a)
            sp[k] = sp.get(k, 0.0) + c

    # -- oracle (pass 2) --
    def _oracle_hole(self, inner: Any, obs: Any) -> dict[str, Any] | None:
        """The vulnerability finder on the bot's belief with the opponent's TRUE cash and a wider lattice."""
        from bloonsim.decision.belief import build_belief
        from bloonsim.decision.vulnfinder import VulnBudget, find_vulnerabilities, opponent_plans

        if inner.model is None:
            return None
        cfg = inner.scfg
        me = self.b
        try:
            belief = build_belief(self.r.state, self.gd, me, inner.model, cfg)
            cash = float(self.r.cash(self.o))
            inc = float(self.r.income(self.o))
            plans = opponent_plans(belief, me, self.gd, cash=cash, income=inc, belief=inner.model,
                                   spacing_options="allout,spaced:2", max_plans=self.args.oracle_plans,
                                   max_variants=8, max_pairs=8, horizon_s=cfg.threat_horizon_s, boost="earliest")
            if not plans:
                return {"cash": _f(cash), "plans": 0, "safe": True}
            pol = inner.reactions if inner.reactions is not None else inner._make_reaction_policy(me)
            tol = inner._tolerance(obs)
            period = max(1, int(getattr(inner, "_dec_period", 6)))
            rep = find_vulnerabilities(belief, me, plans, pol, VulnBudget(max_forks=self.args.oracle_forks,
                                                                          max_ticks=None),
                                       gd=self.gd, opp_cash=cash, tolerance=tol, sim_s=cfg.threat_sim_s,
                                       armed_from=int(obs.tick) + cfg.latency_ticks,
                                       next_decision=int(obs.tick) + period, period=period,
                                       stamp_delay=cfg.react_stamp_ticks)
            fail = rep.failing
            planned = None
            try:
                from bloonsim.decision.bounds import live_cash

                planned = float(live_cash(inner.model, cfg))
            except Exception:  # noqa: BLE001
                pass
            out = {"cash": _f(cash), "planned": _f(planned), "plans": len(plans), "forks": rep.forks,
                   "safe": rep.safe, "armed": rep.armed_key, "tolerance": tol,
                   "failing": [{"plan": v.plan.key, "cost": _f(v.plan.cost), "verdict": v.verdict,
                                "lost": (v.outcome or v.base).lives_lost if (v.outcome or v.base) else None,
                                "affordable_by_planned": planned is not None and v.plan.cost <= planned,
                                "spacing": v.plan.spacing, "boost": v.plan.boost}
                               for v in fail[:6]]}
            if not rep.safe:
                self.oracle_holes.append({"tick": int(obs.tick), "round": int(obs.round), **out})
            return out
        except Exception as e:  # noqa: BLE001
            return {"error": f"{type(e).__name__}: {e}"}

    def _replay_attempt(self, T: int, obs: Any) -> None:
        """br's actual kill sends of the order created at tick T, forked from the bot's decision before it."""
        from bloonsim.analysis._core import SendOrder
        from bloonsim.decision.belief import build_belief
        from bloonsim.decision.rushes import RushPlan
        from bloonsim.decision.vulnfinder import VulnForker
        from bloonsim.match.actions import SendBloons
        from bloonsim.match.snapshot import clone_state
        from bloonsim.decision.reactions import send_rbe

        att = next(a for a in self.attempts_p1 if a["tick"] == T)
        acts = [(t, a) for (t, a, lab) in att["actions"]]
        inner = _inner(self.slots[self.b])
        cfg = inner.scfg
        me = self.b
        rec: dict[str, Any] = {"attempt_tick": T, "decision_tick": int(obs.tick), "round": int(obs.round),
                               "label": att["label"], "family": _family(att["label"]), "n_actions": len(acts)}
        try:
            sends = [(t, a) for t, a in acts if isinstance(a, SendBloons)]
            boost = next((t for t, a in acts if not isinstance(a, SendBloons)), None)
            if not sends:
                rec["error"] = "no sends recorded"
                self.replays.append(rec)
                return
            plan = RushPlan(sends=tuple(SendOrder(a.bloonset, camo=bool(a.camo), regrow=bool(a.regrow))
                                        for _, a in sends),
                            purchase_ticks=tuple(int(t) for t, _ in sends), wave_starts=(), wave_pops=(),
                            first_spawn_tick=int(sends[0][0]), boost_tick=boost, composition=(("replay", len(sends)),),
                            spacing="replay", boost="first" if boost is not None else "none", fraction=1.0, level=0,
                            cost=float(att.get("cost") or 0.0), eco=0.0,
                            rbe=int(sum(send_rbe(self.gd, a.bloonset) for _, a in sends)), prior=0.0,
                            tick0=int(obs.tick))
            window = int(self.args.replay_window_s * TPS)
            end = int(sends[-1][0]) + window
            rec["end_tick"] = end
            pol = inner.reactions if inner.reactions is not None else inner._make_reaction_policy(me)
            tol = inner._tolerance(obs)
            period = max(1, int(getattr(inner, "_dec_period", 6)))
            rec["armed_at_decision"] = getattr(inner.reactions, "armed", None) and "+".join(
                x.key for x in inner.reactions.armed) or "none"
            rec["tolerance"] = tol
            for name, state, cash in (
                    ("true", clone_state(self.r.state, drop_events=True), float(self.r.cash(self.o))),
                    ("belief", build_belief(self.r.state, self.gd, me, inner.model, cfg) if inner.model else None,
                     float(self.r.cash(self.o)))):
                if state is None:
                    continue
                vf = VulnForker(state, me, self.gd, sim_s=cfg.threat_sim_s, attacker_cash=cash + 10000.0,
                                tolerance=10 ** 6, next_decision=int(obs.tick) + period, period=period,
                                stamp_delay=cfg.react_stamp_ticks)
                try:
                    o_armed = vf.run_vuln(plan, pol.fork_copy(), set_key="armed-now", end_tick=end)
                    o_none = vf.run_vuln(plan, None, set_key="none", end_tick=end)
                    o_base = vf.run_vuln(None, None, set_key="no-rush", end_tick=end)
                finally:
                    vf.close()
                rec[name] = {"armed_now": {"lost": o_armed.lives_lost, "verdict": o_armed.verdict,
                                           "leak_tick": o_armed.leak_tick, "death_tick": o_armed.death_tick,
                                           "bought": o_armed.bought, "rejected": list(o_armed.rejected),
                                           "reactions": [x[1][:60] for x in o_armed.reactions][:8]},
                             "no_reaction": {"lost": o_none.lives_lost, "verdict": o_none.verdict,
                                             "death_tick": o_none.death_tick, "bought": o_none.bought},
                             "no_rush": {"lost": o_base.lives_lost, "verdict": o_base.verdict}}
            rec["match_lost_by_end"] = None  # filled after the game (lives history)
        except Exception as e:  # noqa: BLE001
            rec["error"] = f"{type(e).__name__}: {e}"
        self.replays.append(rec)


# ----------------------------------------------------------------------------------------------------------------
# summary and output
# ----------------------------------------------------------------------------------------------------------------

def is_kill_order(parts: list[str]) -> bool:
    """An order-log line (split) that places a kill order: ``t<T> r<R> kill <plan key> ...``. Since main's order
    executor (``live-sends``) the log also has ``kill issued <key>: ...`` / ``kill dropped ...`` follow-ups, which
    are not orders: a plan key always contains "|"."""
    return len(parts) >= 4 and parts[2] == "kill" and "|" in parts[3]


def attempts_of(d: Diag) -> list[dict[str, Any]]:
    """br's kill orders (from its order log) with the actions it submitted for each."""
    inner = _inner(d.slots[d.o])
    out = []
    for o in inner.orders:
        parts = o.split()
        if is_kill_order(parts):
            T = int(parts[0][1:])
            cost = float(parts[4].lstrip("$")) if len(parts) > 4 and parts[4].startswith("$") else None
            out.append({"tick": T, "round": int(parts[1][1:]), "label": parts[3], "cost": cost, "actions": []})
    for at, a, lab in d.br_kill_actions:
        cands = [x for x in out if x["label"] == lab and x["tick"] <= at]
        if cands:
            cands[-1]["actions"].append((at, a, lab))
    return out


def decomp_targets_of(d: Diag, args: argparse.Namespace, res: dict[str, Any]) -> list[dict[str, Any]]:
    """Every kill order of either player from ``--from-round`` (pass 1) with the actions submitted for it."""
    out = []
    for i in (0, 1):
        inner = _inner(d.slots[i])
        orders = []
        for o in inner.orders:
            p = o.split()
            if is_kill_order(p):
                orders.append((int(p[0][1:]), int(p[1][1:]), p[3]))
        for j, (T, rnd, label) in enumerate(orders):
            if rnd < args.from_round:
                continue
            nxt = orders[j + 1][0] if j + 1 < len(orders) else 10 ** 9
            acts = [(at, a) for (at, p, a, lab) in d.kill_actions if p == i and lab == label and T <= at < nxt]
            out.append({"tick": T, "attacker": i, "label": label, "actions": acts, "log": d.actions_log,
                        "end": res["end_tick"]})
    return out


def _shape(key: str) -> tuple:
    """A plan key without counts: (variant names, spacing, boost)."""
    import re

    parts = key.split("|")
    names = tuple(re.sub(r"^\d+x", "", t) for t in parts[0].split("+"))
    return names, (parts[1] if len(parts) > 1 else "allout"), next((p for p in parts[2:] if p.startswith("boost")),
                                                                    "")


def judged_before(reports: list[dict[str, Any]], killer: dict[str, Any], window_s: float = 60.0
                  ) -> list[dict[str, Any]]:
    """The bot's vulnerability reports in the ``window_s`` before the killing order: exhausted?, and where the
    killing plan's key (exact, or the same variants / spacing / boost at other counts) was: judged (verdict),
    unjudged (after the budget cut) or not in the lattice."""
    T = killer["tick"]
    kk = killer["label"]
    ks = _shape(kk)
    out = []
    for vr in reports:
        if not (T - window_s * TPS <= vr["tick"] < T):
            continue
        exact = "judged" if kk in vr["verdicts"] else "unjudged" if kk in vr["unjudged"] else "absent"
        same = [k for k in vr["plans"] if _shape(k) == ks]
        same_judged = {k: vr["verdicts"][k] for k in same if k in vr["verdicts"]}
        same_unjudged = [k for k in same if k in vr["unjudged"]]
        out.append({"tick": vr["tick"], "plans_total": vr["plans_total"], "evaluated": vr["evaluated"],
                    "exhausted": vr["exhausted"], "safe": vr["safe"], "forks": vr["forks"],
                    "killer_exact": exact, "killer_verdict": vr["verdicts"].get(kk),
                    "same_shape_judged": dict(list(same_judged.items())[:4]),
                    "same_shape_unjudged": same_unjudged[:4]})
    return out


def summarize(d: Diag, res: dict[str, Any], meta: Any, bot_spec: str) -> dict[str, Any]:
    bot = _inner(d.slots[d.b])
    br = _inner(d.slots[d.o])
    b = d.b
    dead = res["winner"] == 1 - b and res["reason"] == "lives"
    atts = attempts_of(d)
    # br's kill thinks: first lethal verdict and the run of lethal verdicts before each attempt
    kthinks = [(t.tick, t.round, t.outcome) for t in br.thinks if t.kind == "kill"]
    for a in atts:
        before = [k for k in kthinks if k[0] <= a["tick"]]
        streak_start = None
        for k in reversed(before):
            if k[2].startswith("lethal"):
                streak_start = k[0]
            else:
                break
        a["lethal_streak_from"] = streak_start
        a["lethal_for_s"] = round((a["tick"] - streak_start) / TPS, 1) if streak_start is not None else None
        a["br_cash_at"] = None
        a["family"] = _family(a["label"])
        a["n_actions"] = len(a.pop("actions"))
    killer = None
    for rp in d.replays:
        rp["match_lost_by_end"] = sum(n for (t, _r, n) in d.lives_hist if rp["decision_tick"] < t <= rp.get("end_tick", 0))
    if dead:
        win = [a for a in atts if a["tick"] <= res["end_tick"] and res["end_tick"] - a["tick"] <= 60 * TPS]
        killer = win[-1] if win else None
        # the decisive order: the last one in the window from whose decision the bot survives without it (the
        # true-state no-rush replay fork is not dead: the bot was not already doomed by sends queued earlier)
        reps = {rp["attempt_tick"]: rp for rp in d.replays if not rp.get("error")}
        ok = [a for a in win if a["tick"] in reps and (reps[a["tick"]].get("true") or {}).get("no_rush", {})
              .get("verdict") != "dead"]
        if ok:
            killer = ok[-1]
        for a in win:
            a["judged_before"] = judged_before(d.vuln_reports, a, window_s=60.0)
            rp = reps.get(a["tick"])
            if rp is not None:
                a["true_no_rush"] = (rp.get("true") or {}).get("no_rush")
                a["belief_no_rush"] = (rp.get("belief") or {}).get("no_rush")
        s_window = [{k: a.get(k) for k in ("tick", "round", "label", "cost", "true_no_rush", "belief_no_rush")}
                    for a in win]
    else:
        s_window = []
    br_leaks = list(getattr(d.slots[d.o].player, "_leaks", []))
    bot_kill_res = []
    for o in bot.orders:
        p = o.split()
        if is_kill_order(p):
            t0 = int(p[0][1:])
            bot_kill_res.append({"tick": t0, "round": int(p[1][1:]), "label": p[3],
                              "br_lives_lost_60s": sum(n for (t, _r, n) in br_leaks if t0 <= t <= t0 + 60 * TPS)})
    counter = {"found": [int(o.split()[0][1:]) for o in bot.orders if "counter-rush found" in o],
               "dropped": [int(o.split()[0][1:]) for o in bot.orders if "counter-rush dropped" in o],
               "sent": [int(o.split()[0][1:]) for o in bot.orders if " counter-rush after" in o]}
    if killer is not None:
        killer["br_cash_at"] = next((row.get("br_cash") for row in d.rows if row["who"] == "br"
                                     and row["tick"] == killer["tick"] and row["kind"] == "br-order"), None)
        killer["judged_before"] = judged_before(d.vuln_reports, killer, window_s=60.0)
    first_br_lethal = next((k for k in kthinks if k[2].startswith("lethal")), None)
    bot_kills = [(t.tick, t.round, t.outcome) for t in bot.thinks if t.kind == "kill" and t.outcome.startswith("lethal")]
    bot_kill_orders = [o for o in bot.orders if is_kill_order(o.split())]
    leaks = d.lives_hist
    first_leak_after = None
    if killer is not None:
        first_leak_after = next((x for x in leaks if x[0] >= killer["tick"]), None)
    rush = []
    for e in bot.rush_events:
        if e.get("round", 0) >= d.args.from_round:
            rush.append({k: e.get(k) for k in ("tick", "first_tick", "round", "cost", "rbe", "reason", "armed",
                                                 "reaction_tick", "reaction", "counter_tick", "opp_cash_hi_now")}
                        | {"vuln": [{k: v.get(k) for k in ("tick", "field", "field_lost", "safe", "armed", "fix",
                                                            "applied", "mode", "lives_left")}
                                    for v in (e.get("vuln") or [])]})
    return {"index": meta.index, "map": meta.map_name, "bot_side": b, "seed": meta.seed, "bot": bot_spec,
            "opponent": meta.opponent, "visibility": getattr(d.args, "visibility", "memory"), "jitter": {"bot": list(meta.jitter[b]), "opp": list(meta.jitter[1 - b])},
            "result": res, "bot_won": res["winner"] == b, "bot_dead": dead, "killer": killer, "attempts": atts,
            "death_window": s_window, "br_leaks": br_leaks, "bot_kill_results": bot_kill_res,
            "decompositions": sorted(d.decomps.values(), key=lambda x: x["tick"]), "counter_rush": counter,
            "first_br_lethal": first_br_lethal, "bot_lethal_thinks": bot_kills[:20],
            "bot_kill_orders": bot_kill_orders[:20], "first_leak_after_killer": first_leak_after,
            "leaks": leaks, "rush_events": rush, "econ": d.econ,
            "spend": {k: {kk: round(vv) for kk, vv in v.items()} for k, v in d.spend.items()},
            "oracle_holes": d.oracle_holes, "replays": d.replays, "br_kill_actions": d.br_actions,
            "vuln_reports": {"n": len(d.vuln_reports), "exhausted": sum(1 for v in d.vuln_reports if v["exhausted"]),
                             "exhausted_unsafe_hidden": sum(1 for v in d.vuln_reports if v["exhausted"] and v["safe"])},
            "bot_orders_all": bot.orders, "rows": d.rows}


def to_md(s: dict[str, Any]) -> str:
    r = s["result"]
    L = [f"# diag-br game {s['index']}: {s['map']} bot side {s['bot_side']} seed {s['seed']}", "",
         f"Bot `{s['bot']}` vs `{s['opponent']}`, visibility {s.get('visibility', 'hidden')}; jitter bot "
         f"{s['jitter']['bot']} opp {s['jitter']['opp']} (period, phase, delay). Result: winner {r['winner']} ({r['reason']}) at round {r['end_round']} tick "
         f"{r['end_tick']}, lives {r['lives']}, state hash {r['state_hash']}.", ""]
    k = s["killer"]
    if k:
        L += [f"**Killing attempt:** br order t{k['tick']} r{k['round']} `{k['label']}` ({k['family']}) "
              f"${k['cost']}; br's kill finder called it lethal from t{k['lethal_streak_from']} "
              f"({k['lethal_for_s']} s before the order). First leak after it: {s['first_leak_after_killer']}.", ""]
    if k and k.get("judged_before"):
        L += ["Bot vulnerability reports in the 60 s before the killing order (exhausted = the plan loop ran out "
              "of budget; plans after the cut are unjudged and the report still reads safe):", "",
              "| tick | evaluated / plans | exhausted | safe | killing key | its verdict | same shape judged | "
              "same shape unjudged |", "|---|---|---|---|---|---|---|---|"]
        for j in k["judged_before"]:
            L.append(f"| {j['tick']} | {j['evaluated']} / {j['plans_total']} | {j['exhausted']} | {j['safe']} | "
                     f"{j['killer_exact']} | {j['killer_verdict']} | "
                     f"{json.dumps(j['same_shape_judged']).replace('|', '/')} | "
                     f"{json.dumps(j['same_shape_unjudged']).replace('|', '/')} |")
        L.append("")
    fl = s["first_br_lethal"]
    L += [f"br first lethal verdict: {fl}. Bot lethal kill thinks: {s['bot_lethal_thinks'][:5]}; bot kill orders: "
          f"{s['bot_kill_orders'][:5]}.", ""]
    L += ["## Economy by round (bot)", "", "| round | tick | income | cash | board | lives | opp income | opp cash | "
          "spend eco / attack / towers |", "|---|---|---|---|---|---|---|---|---|"]
    for rnd in sorted(s["econ"], key=int):
        e = s["econ"][rnd]
        sp = s["spend"].get(rnd, {})
        L.append(f"| {rnd} | {e['tick']} | {e['income']} | {e['cash']} | {e['board']} | {e['lives']} | "
                 f"{e['opp_income']} | {e['opp_cash']} | {sp.get('eco_send', 0)} / {sp.get('attack_send', 0)} / "
                 f"{sp.get('tower', 0)} |")
    if s["replays"]:
        L += ["", "## br's kill sends replayed in forks (from the bot's last decision before the order)", ""]
        for rp in s["replays"]:
            L.append(f"- order t{rp['attempt_tick']} `{rp['label']}` from decision t{rp['decision_tick']} "
                     f"(armed {rp.get('armed_at_decision')}, tolerance {rp.get('tolerance')}): match lost "
                     f"{rp.get('match_lost_by_end')} by t{rp.get('end_tick')}; true-state fork "
                     f"{json.dumps(rp.get('true'))}; belief fork {json.dumps(rp.get('belief'))}"
                     + (f"; error {rp['error']}" if rp.get("error") else ""))
    if s.get("decompositions"):
        L += ["", "## Kill orders decomposed (true state at the order; defender lives lost by the horizon)", "",
              "| order tick | attacker | plan | lives | kill sends only | + defender powers | + every defender "
              "action | full match |", "|---|---|---|---|---|---|---|---|"]
        for x in s["decompositions"]:
            def c(v: dict[str, Any] | None) -> str:
                return "-" if not v else f"{v['lost']}{' DEAD' if v['dead'] else ''}"
            L.append(f"| {x['tick']} | {x['attacker']} | {x['label'].replace('|', '/')} | {x['lives0']} | "
                     f"{c(x.get('kill_only'))} | {c(x.get('plus_def_powers'))} | {c(x.get('plus_def_all'))} | "
                     f"{c(x.get('full_match'))} |")
    if s["rush_events"]:
        L += ["", "## Rush events (bot)", ""]
        for e in s["rush_events"]:
            L.append(f"- event t{e['tick']} (first spawn t{e['first_tick']}, r{e['round']}, ${e['cost']}, rbe "
                     f"{e['rbe']}, {e['reason']}, armed {e['armed']}): reaction t{e['reaction_tick']} "
                     f"{e['reaction']}; counter t{e['counter_tick']}; re-checks {e['vuln']}")
    L += ["", "## Timeline from round " + str(s.get("from_round", "")), "",
          "| tick | r | who | kind | lives | cash | opp true $ | planned $ | lenient | belief cash | what |",
          "|---|---|---|---|---|---|---|---|---|---|---|"]
    for row in s["rows"]:
        what = str(row.get("text", ""))
        v = row.get("vuln")
        if v:
            what += (f" [plans {v['plans']} max ${v['max_plan_cost']} tol {v['tolerance']} armed {v['armed']} "
                     f"boosted {v['boosted']} spacings {v['spacings']}]")
        jd = row.get("judged")
        if jd:
            what += f" [judged {jd['evaluated']}/{jd['plans_total']}{' EXHAUSTED' if jd['exhausted'] else ''}]"
        orc = row.get("oracle")
        if orc:
            if orc.get("error"):
                what += f" ORACLE error {orc['error']}"
            else:
                what += (f" ORACLE(true ${orc.get('cash')}): {'safe' if orc.get('safe') else 'HOLE'} "
                         + (", ".join(f"{x['plan']} {x['verdict']} -{x['lost']} ${x['cost']}"
                                      + ("" if x['affordable_by_planned'] else " >planned")
                                      for x in orc.get('failing', [])[:3])))
        if row["who"] == "br":
            what = f"[br ${row.get('br_cash')}] " + what
        what = what.replace("|", "/")
        L.append(f"| {row['tick']} | {row['round']} | {row['who']} | {row['kind']} | {row.get('lives', '')} | "
                 f"{row.get('cash', '')} | {row.get('true_cash', '')} | {row.get('planned', '')} | "
                 f"{row.get('lenient', '')} | {row.get('belief_cash', '')} | {what} |")
    return "\n".join(L) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--index", type=int, required=True)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--bot", default="search")
    ap.add_argument("--opponent", default="br")
    ap.add_argument("--variant", default=None, help="SearchConfig overrides of the bot, k=v[,k=v] (b:<param>=v for "
                                                    "a behaviour parameter)")
    ap.add_argument("--behaviour", default=None, help="behaviour file of the bot (decision/behaviours/<name>.json)")
    ap.add_argument("--visibility", default="memory", choices=("memory", "hidden", "full"),
                    help="both players' view (default memory, the live feed; hidden = the runs before 2026-10-19)")
    ap.add_argument("--maps", default="park,the_rift,offside,shipwreck,hydro_dam")
    ap.add_argument("--max-minutes", type=float, default=40.0)
    ap.add_argument("--from-round", type=int, default=15)
    ap.add_argument("--sample-s", type=float, default=4.0)
    ap.add_argument("--oracle", action="store_true")
    ap.add_argument("--oracle-plans", type=int, default=32)
    ap.add_argument("--oracle-forks", type=int, default=32)
    ap.add_argument("--replay-window-s", type=float, default=40.0)
    ap.add_argument("--tag", default="")
    ap.add_argument("--md", default=None)
    ap.add_argument("--json", default=None)
    ap.add_argument("--no-md", action="store_true")
    a = ap.parse_args(argv)
    from bloonsim.data.gamedata import load_game_data

    gd = load_game_data()
    job, meta, bot_spec = make_job(a, gd)
    d1 = Diag(a, gd, job, meta)
    res1 = d1.play()
    print(f"pass 1: game {a.index} {meta.map_name} side {meta.bot_side} seed {meta.seed}: winner {res1['winner']} "
          f"round {res1['end_round']} hash {res1['state_hash']} ({res1['wall_s']} s)", flush=True)
    d, res = d1, res1
    if a.oracle:
        atts = [x for x in attempts_of(d1) if x["round"] >= a.from_round and x["actions"]]
        d2 = Diag(a, gd, job, meta, oracle=True, attempts=atts, decomp_targets=decomp_targets_of(d1, a, res1))
        res2 = d2.play()
        print(f"pass 2 (oracle): hash {res2['state_hash']} ({res2['wall_s']} s)"
              + ("" if res2["state_hash"] == res1["state_hash"] else " MISMATCH: the oracle perturbed the game"),
              flush=True)
        if res2["state_hash"] != res1["state_hash"]:
            return 3
        d, res = d2, res2
    s = summarize(d, res, meta, bot_spec)
    s["from_round"] = a.from_round
    suffix = a.tag or ""
    out = ROOT / "docs" / "decision" / "results"
    jp = Path(a.json) if a.json else out / f"diag_br_{meta.seed}{suffix}.json"
    mp = Path(a.md) if a.md else out / f"diag_br_{meta.seed}{suffix}.md"
    jp.write_text(json.dumps(s, indent=1, default=str) + "\n", encoding="utf-8")
    if not a.no_md:
        mp.write_text(to_md(s), encoding="utf-8")
    k = s["killer"]
    print(f"result: bot {'won' if s['bot_won'] else 'dead' if s['bot_dead'] else 'lost/limit'}; killer "
          f"{k['label'] if k else None}; holes {len(s['oracle_holes'])}; replays {len(s['replays'])}; wrote {jp}",
          flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
