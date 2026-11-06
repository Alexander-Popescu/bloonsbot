"""Per-decision caches of branch ``act-fast`` (docs/ACTION_SPACE_SCOPING_2026-10-19.md §3, DESIGN.md "Per-decision
overhead"). Every cache is exact: the tests compare each cached answer with a fresh computation on the planted boards
(the B3 boards of ``test_vulnfinder``, the Park boards of ``test_killfinder``) after every change of an input.

* ``rushes.Lattice.derive`` (the kill gate's second horizon, the kill curve's levels): plans, minimal / cheap plans,
  siblings, ``avail`` and ``pays`` equal a fresh ``lattice_for_state`` at every cash (1 % bucket boundaries included)
  and horizon, on the fast and the reference paths; the derived lattice is memoised under the fresh call's key;
* ``reactions.reaction_catalogue_cached``: equal to ``reaction_catalogue`` after a placement, an upgrade, a sell, a
  power use, a round change, a cash / lives change and a candidate change (a miss each time), a hit otherwise;
* the signatures (``_kill_gate_sig``, ``_skip_threat``'s, ``_kill_signature``, ``_verdict_sigs``): identical to the
  per-call code of main ``2843d47`` (copied verbatim below) on several observations and belief updates;
* one belief per decision cycle: at most one belief per consumer per ``act``, identical traces with the memo off,
  and the pool's ``base_sends`` unchanged (every forker ships its own base: the prediction);
* the ``actions_digests.json`` short fixture still replays digest-equal (the replay fixtures of ``act-log`` are
  ``test_declog.py``'s gate).
"""

from __future__ import annotations

import math
import sys
from contextlib import contextmanager
from pathlib import Path

import pytest

for _p in (Path(__file__).resolve().parent, Path(__file__).resolve().parents[2] / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

pytestmark = pytest.mark.needs_game_data

ME = 1
PERIOD = 6


# ------------------------------------------------------------------------------------------------------------------
# helpers
# ------------------------------------------------------------------------------------------------------------------

def _plan_fields(p):
    return (p.key, p.sends, p.purchase_ticks, p.wave_starts, p.wave_pops, p.first_spawn_tick, p.boost_tick,
            p.composition, p.spacing, p.boost, p.fraction, p.level, p.cost, p.eco, p.rbe, p.prior, p.tick0,
            p.family, tuple(sorted(p.tags)))


def _lattice_fields(lat, n=256):
    plans = lat.plans(n)
    return ([_plan_fields(p) for p in plans], [_plan_fields(p) for p in lat.minimal_plans()],
            [_plan_fields(p) for p in lat.cheap_plans(4)],
            [_plan_fields(p) for p in (lat.siblings(plans[0]) if plans else [])], lat.avail, lat.pays, lat.modes,
            lat.view, [v.key for v in lat.front])


@contextmanager
def reference_paths():
    from bloonsim.analysis import _core
    from bloonsim.decision import rushes

    old = _core.FAST_PATHS
    _core.FAST_PATHS = False
    rushes.clear_caches()
    try:
        yield
    finally:
        _core.FAST_PATHS = old
        rushes.clear_caches()


def _boards(gd):
    import test_killfinder as tk
    import test_vulnfinder as tv

    out = [(k, tv.board(gd, k)) for k in ("base", "rhs", "farms")]
    park = tk.boards(gd, "park")
    out += [("park_r13", park[13]), ("park_r22", park[22])]
    return out


def _bound(gd, ms, spec="default", workers=0):
    import test_queries as tq

    return tq._bound_player(gd, ms, spec=spec, workers=workers)


def _next_obs(gd, m, p, ticks=PERIOD):
    """Step the match and feed the player's model the new observation (as ``act`` does)."""
    from bloonsim.match.observation import build_observation

    m.step(ticks)
    obs = build_observation(m.state, gd, ME, m.state.config.visibility[ME], m.state.tick)
    p.model.update(obs)
    if p.reactions is not None:
        p.reactions.observe(obs)
    if p.verdicts is not None:
        p.verdicts.observe(obs)
    return obs


# ------------------------------------------------------------------------------------------------------------------
# 1. the derived lattice
# ------------------------------------------------------------------------------------------------------------------

KW_KILL = dict(spacing_options="allout,spaced:2", max_pairs=8)
KW_THREAT = dict(spacing_options="allout", max_variants=6, max_pairs=4)


def test_derived_lattice_equals_fresh_at_every_cash_and_horizon(gd):
    """``first.derive(cash, horizon)`` == ``lattice_for_state(cash, horizon)`` built fresh, on every planted board,
    for both senders, at cash levels around the 1 % buckets (c, 1.01 c, 1.01 c + 1 cent, 0.99 c, c + the sell value
    of a farm) and at the gate's horizons (the kill horizon, the next-payout horizon, a long one)."""
    from bloonsim.decision import rushes
    from bloonsim.decision.rushes import lattice_for_state

    checked = 0
    for name, ms in _boards(gd):
        for side, kw in ((ME, KW_KILL), (1 - ME, KW_THREAT)):
            for cash in (420.0, 1500.0, 2000.0):
                for h0 in (2.0, 6.0):
                    rushes.clear_caches()
                    first = lattice_for_state(ms, side, gd, cash=cash, horizon_s=h0, **kw)
                    pays = first.pays
                    tick = int(first.view.tick)
                    nxt = next((p for p in pays if p >= tick + 120), tick + 360)
                    horizons = (h0, max(h0, (nxt + 2 - tick) / 60.0), 30.0)
                    cashes = (cash, cash * 1.01, cash * 1.01 + 0.01, cash * 0.99, cash + 1.0, cash + 640.0)
                    for h in horizons:
                        for c in cashes:
                            d = first.derive(cash=c, horizon_s=h)
                            got = _lattice_fields(d)
                            rushes.clear_caches()
                            fresh = lattice_for_state(ms, side, gd, cash=c, horizon_s=h, **kw)
                            assert got == _lattice_fields(fresh), (name, side, cash, h0, h, c)
                            assert d.horizon_s == h and d.view.cash == float(c)
                            checked += 1
                            rushes.clear_caches()
                            first = lattice_for_state(ms, side, gd, cash=cash, horizon_s=h0, **kw)
    assert checked > 300
    rushes.clear_caches()


def test_derived_lattice_equals_fresh_on_the_reference_paths(gd):
    from bloonsim.decision import rushes
    from bloonsim.decision.rushes import lattice_for_state

    ms = _boards(gd)[0][1]
    rushes.clear_caches()
    fast = _lattice_fields(lattice_for_state(ms, ME, gd, cash=1500.0, horizon_s=2.0, **KW_KILL)
                           .derive(cash=1510.0, horizon_s=8.05))
    with reference_paths():
        ref_first = lattice_for_state(ms, ME, gd, cash=1500.0, horizon_s=2.0, **KW_KILL)
        ref = _lattice_fields(ref_first.derive(cash=1510.0, horizon_s=8.05))
        ref2 = _lattice_fields(lattice_for_state(ms, ME, gd, cash=1510.0, horizon_s=8.05, **KW_KILL))
    assert fast == ref == ref2
    rushes.clear_caches()


def test_derived_lattice_is_memoised_under_the_fresh_key(gd):
    from bloonsim.decision import rushes
    from bloonsim.decision.rushes import LATTICE_STATS, lattice_for_state

    ms = _boards(gd)[0][1]
    rushes.clear_caches()
    first = lattice_for_state(ms, ME, gd, cash=1500.0, horizon_s=2.0, **KW_KILL)
    d = first.derive(cash=1500.0, horizon_s=8.05)
    assert d is not first and first.derive() is first and first.derive(cash=1500.0, horizon_s=2.0) is first
    assert LATTICE_STATS["derived"] == 1
    again = lattice_for_state(ms, ME, gd, cash=1500.0, horizon_s=8.05, **KW_KILL)
    assert again is d and LATTICE_STATS["hits"] == 1 and LATTICE_STATS["misses"] == 1
    # the static part and the payout ticks are shared, the plans memo is the derived lattice's own
    assert d.pays is first.pays and d.comps is first.comps and d._plans_memo is not first._plans_memo
    rushes.clear_caches()


def test_kill_gate_and_curve_derive_their_lattices(gd, monkeypatch):
    """The player's kill gate builds the first lattice through ``lattice_for_state`` and derives the second horizon;
    the kill curve derives its levels: the gate's check and the curve's levels equal those of a player without the
    derivation (a LATTICE query per lattice either way)."""
    from dataclasses import replace

    from bloonsim.decision import queries, rushes
    from bloonsim.decision.forkpool import CycleBudget

    ms = _boards(gd)[0][1]
    for pl in ms.players:
        pl.cash = max(float(pl.cash), 2000.0)
    orig_runner = queries._RUNNERS["LATTICE"]

    def no_derive(state, spec, gd_, logex, dl):  # the LATTICE query as before act-fast: lattice_for_state each time
        return orig_runner(state, replace(spec, params={k: v for k, v in spec.params.items() if k != "derive_from"}),
                           gd_, logex, dl)

    def run(derive):
        rushes.clear_caches()
        if derive:
            monkeypatch.setitem(queries._RUNNERS, "LATTICE", orig_runner)
        else:
            monkeypatch.setitem(queries._RUNNERS, "LATTICE", no_derive)
        p, m, obs = _bound(gd, ms, spec="default,kill_save_payouts=2")
        belief = p._belief("kill")
        cash = float(obs.me.cash or 0.0)
        gate = p._kill_gate_check(obs, belief, cash)
        p._cycle = CycleBudget()
        p._kill_curve_step(obs, belief, cash)
        plans = [pl.key for pl in gate.plans] if gate.run else []
        return (gate.run, gate.reason, plans, round(float(gate.bound or 0.0), 2), dict(gate.funding or {}),
                [{k: v for k, v in rec.items() if k != "forks"} for rec in p.kill_curve],
                [q["kind"] for q in p.queries], [t.outcome for t in p.thinks], dict(rushes.LATTICE_STATS))

    with_derive = run(True)
    without = run(False)
    assert with_derive[:8] == without[:8]
    assert with_derive[8]["derived"] >= 1 and without[8]["derived"] == 0
    assert with_derive[6].count("LATTICE") >= 3
    rushes.clear_caches()


@pytest.mark.parametrize("name", ["base", "park_r22"])
def test_plan_cache_equals_fresh_on_moving_matches(gd, name):
    """The cross-decision plan cache (``rushes._PLANS``): on moving matches of the ``base`` and the Park r22 boards,
    at every decision tick, our kill lattice's and the opponent's threat lattice's plans (the cache may serve them
    shifted from an earlier tick) equal a fresh enumeration with the caches emptied; the cache hits on a good share
    of the decisions (the previous enumeration shifted), and the guards keep every miss a fresh build.
    One board per test id and a match to 2 s past the first spawn (was both boards x 12 s in one test, 133 s; base
    alone: 8 s 72 s / 520 checks / 176 plan hits, 4 s 54 s / 360 / 137: over the 60 s cap per pytest call; ``-k "plan_cache and base"`` / ``-k "plan_cache
    and park"``)."""
    import bench_decision as bd

    from bloonsim.decision import rushes
    from bloonsim.decision.config import preset
    from bloonsim.decision.forkpool import executor_for
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.decision.rushes import LATTICE_STATS, lattice_for_state
    from bloonsim.decision.vulnfinder import PlanSender
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players
    from bloonsim.match.snapshot import clone_state

    for name in (name,):
        ms = bd.board_state(gd, name, 2000.0)
        plan = bd.opponent_plan(gd, name, ms)
        m = Match.from_state(clone_state(ms), gd)
        p = SearchPlayer(preset("default"), gd=gd, fork_executor=executor_for(0, gd))
        p.bind_match(m, ME)
        rushes.clear_caches()
        checked = [0]
        orig = SearchPlayer.act

        def act(self, obs):
            out = orig(self, obs)
            st = m.state
            for side, kw, n in ((ME, dict(KW_KILL, horizon_s=2.0), 256), (1 - ME, dict(KW_THREAT, horizon_s=6.0), 12)):
                for cash in (float(st.players[side].cash), 1500.0):
                    got = lattice_for_state(st, side, gd, cash=cash, **kw)
                    a = _lattice_fields(got, n)
                    saved = (dict(rushes._PLANS), dict(rushes._LATTICES))
                    rushes._PLANS.clear()
                    rushes._LATTICES.clear()
                    fresh = lattice_for_state(st, side, gd, cash=cash, **kw)
                    assert fresh is not got
                    assert a == _lattice_fields(fresh, n), (name, side, cash, int(st.tick))
                    rushes._PLANS.update(saved[0])
                    rushes._LATTICES.update(saved[1])
                    checked[0] += 1
            return out

        SearchPlayer.act = act
        try:
            slots = (PlayerSlot(player=PlanSender(plan), decision_period_ticks=1),
                     PlayerSlot(player=p, decision_period_ticks=PERIOD))
            start_players(m, slots)
            end = int(plan.first_spawn_tick) + 2 * 60
            while m.result is None and m.state.tick < end:
                drive(m, slots, 60)
        finally:
            SearchPlayer.act = orig
        print(f"{name}: {checked[0]} checks, {dict(LATTICE_STATS)}")
        assert checked[0] >= 100, name
        assert LATTICE_STATS["plan_hits"] > 20, (name, dict(LATTICE_STATS))
    rushes.clear_caches()


# ------------------------------------------------------------------------------------------------------------------
# 2. the reaction catalogue cache
# ------------------------------------------------------------------------------------------------------------------

def _cat_setup(gd, ms):
    from bloonsim.decision.reactions import clear_catalogue_cache
    from bloonsim.decision.vulnfinder import VulnForker

    p, m, obs = _bound(gd, ms)
    belief = p._belief()
    cands = p._defence_candidates(obs, belief)
    vf = VulnForker(belief, ME, gd, attacker_cash=1500.0, tolerance=0, next_decision=belief.tick, period=PERIOD)
    clear_catalogue_cache()
    return p, vf._ms, cands


def _same_catalogue(gd, st, cfg, cands):
    from bloonsim.decision.reactions import reaction_catalogue, reaction_catalogue_cached

    a = reaction_catalogue_cached(st, gd, ME, cfg, candidates=cands)
    b = reaction_catalogue(st, gd, ME, cfg, candidates=cands)
    assert a == b and a is not b
    return a


def test_catalogue_cache_equals_fresh_after_every_board_change(gd):
    """A hit while nothing the build reads changed; a miss, equal to a fresh build, after each change of the board
    (place, upgrade, sell), of a power (a use, the cooldown advancing), of the round, the cash, the lives and the
    candidates."""
    from bloonsim.decision.reactions import CATALOGUE_STATS, reaction_catalogue_key
    from bloonsim.match.actions import PlaceTower, SellTower, UpgradeTower
    from bloonsim.match.match import Match
    from bloonsim.match.snapshot import clone_state

    for name, ms in _boards(gd)[:3]:
        p, st, cands = _cat_setup(gd, ms)
        cfg = p.reactions.cfg
        k0 = reaction_catalogue_key(st, gd, ME, cfg, cands)
        assert k0 is not None and hash(k0)
        base = _same_catalogue(gd, st, cfg, cands)
        assert base, name
        _same_catalogue(gd, clone_state(st, drop_events=True), cfg, cands)  # another clone, same inputs: a hit
        assert CATALOGUE_STATS == {"hits": 1, "misses": 1}, (name, CATALOGUE_STATS)
        misses = 1

        def changed(state, cs=cands, what=""):
            nonlocal misses
            misses += 1
            _same_catalogue(gd, state, cfg, cs)
            assert CATALOGUE_STATS["misses"] == misses, (name, what, CATALOGUE_STATS)

        # the board: an upgrade, a sell and a placement applied through the match (the catalogue's sell values,
        # upgrades and targeting reactions read the tower states); each must be accepted
        towers = [t for t in st.sides[ME].towers.values() if t.kind == "tower"]
        assert towers
        t0 = towers[0]
        spot = next(((float(t.x), float(t.y)) for t in towers), None)
        for action, what in ((UpgradeTower(t0.id, 0), "upgrade"), (SellTower(t0.id), "sell"),
                             (PlaceTower(t0.type_name, spot[0] + 60.0, spot[1]), "place"),
                             (PlaceTower(t0.type_name, spot[0] - 60.0, spot[1]), "place")):
            mm = Match.from_state(clone_state(st, drop_events=True), gd)
            mm.state.players[ME].cash += 5000.0
            sa = mm.submit(ME, [action])[0]
            mm.step(2)
            ok = any(r.seq == sa.seq and r.accepted for r in mm.state.action_results)
            if not ok and what == "place":
                continue  # one of the two spots is free on every B3 board
            assert ok, (name, what, [r for r in mm.state.action_results if r.seq == sa.seq])
            mm.state.players[ME].cash = st.players[ME].cash
            changed(mm.state, what=what)
        # a power use and its cooldown advancing
        pw = clone_state(st, drop_events=True)
        t = next((x for x in pw.players[ME].powers if x.uses < x.max_uses), pw.players[ME].powers[0])
        t.uses = int(t.uses) + 1 if t.uses < t.max_uses else int(t.uses) - 1  # (rhs: Tower Boost is exhausted)
        changed(pw, what="power use")
        pw2 = clone_state(st, drop_events=True)
        pw2.players[ME].powers[0].elapsed = float(pw2.players[ME].powers[0].elapsed) + 1.0
        changed(pw2, what="power cooldown")
        # the round, the cash, the lives, the candidates
        r = clone_state(st, drop_events=True)
        r.round.current = int(r.round.current) + 1
        changed(r, what="round")
        c = clone_state(st, drop_events=True)
        c.players[ME].cash = float(c.players[ME].cash) + 1.0
        changed(c, what="cash")
        lv = clone_state(st, drop_events=True)
        lv.players[ME].lives = max(1, int(lv.players[ME].lives) - 1)
        changed(lv, what="lives")
        changed(clone_state(st, drop_events=True), cs=cands[:-1] if len(cands) > 1 else (), what="candidates")
        # the original inputs again: still the first entry
        hits = CATALOGUE_STATS["hits"]
        _same_catalogue(gd, st, cfg, cands)
        assert CATALOGUE_STATS["hits"] == hits + 1
    # the reference paths: the cache is bypassed
    with reference_paths():
        from bloonsim.decision.reactions import clear_catalogue_cache

        clear_catalogue_cache()
        _same_catalogue(gd, st, cfg, cands)
        assert CATALOGUE_STATS == {"hits": 0, "misses": 0}


def test_threat_think_uses_the_catalogue_cache_and_reports_the_same(gd):
    """The vulnerability finder's catalogue comes from the cache: the report (armed set, catalogue, verdicts, forks)
    equals the one without the cache (the function patched to the plain build)."""
    from bloonsim.decision import vulnfinder
    from bloonsim.decision.forkpool import CycleBudget
    from bloonsim.decision.reactions import CATALOGUE_STATS, clear_catalogue_cache, reaction_catalogue

    ms = _boards(gd)[0][1]

    def run(cached):
        clear_catalogue_cache()
        p, m, obs = _bound(gd, ms)
        if not cached:
            vulnfinder.reaction_catalogue_cached = lambda st, g, side, cfg, *, candidates=(): reaction_catalogue(
                st, g, side, cfg, candidates=candidates)
        try:
            p._cycle = CycleBudget()
            p._vuln_think(obs)
            p._cycle = CycleBudget()
            p._vuln_think(obs)  # the second think of the same state: the catalogue is a hit
        finally:
            vulnfinder.reaction_catalogue_cached = _orig
        return ([t.outcome for t in p.thinks], [r for r in p.vuln_trace], dict(CATALOGUE_STATS))

    _orig = vulnfinder.reaction_catalogue_cached
    a = run(True)
    b = run(False)
    assert a[:2] == b[:2]
    assert a[2]["misses"] >= 1 and a[2]["hits"] >= 1 and b[2] == {"hits": 0, "misses": 0}


# ------------------------------------------------------------------------------------------------------------------
# 3. the signatures: identical to the per-call code of main 2843d47 (verbatim)
# ------------------------------------------------------------------------------------------------------------------

def _old_kill_gate_sig(self, obs):
    towers = tuple(sorted((t.type_name, t.p1, t.p2) for t in (obs.opponent_board.towers or ())))
    lives = obs.opponent.lives
    if lives is None and self.model is not None:
        lives = self.model.lives
    sig = (obs.round, towers, lives)
    if self.model is not None:
        ocash = self.model.cash_hi(self.scfg.opp_cash_margin, self.scfg.opp_cash_abs)
        sig += (len(getattr(self.model, "activations", ())), int(math.log(max(ocash, 1.0)) / math.log(1.25)),
                self._regime_kind())
    return sig


def _old_threat_sig(self, obs):
    cfg = self.scfg
    tb = next((p for p in (obs.me.powers or ()) if p.power == self.cfg.power_names.tower_boost), None)
    cash = self.model.cash_hi(cfg.opp_cash_margin, cfg.opp_cash_abs)
    return (obs.round, tuple(sorted((t.type_name, t.p1, t.p2) for t in self._my_towers(obs))),
            int(obs.me.lives or 0) // 10, bool(tb and tb.uses_left > 0 and tb.ready_in <= 0),
            int(math.log(max(cash, 1.0)) / math.log(1.10)), self._regime_kind())


def _old_kill_signature(self, obs, cash):
    bb = next((p for p in (obs.me.powers or ()) if p.power == self.cfg.power_names.bloon_boost), None)
    towers = tuple(sorted((t.type_name, t.p1, t.p2) for t in (obs.opponent_board.towers or ())))
    lives = obs.opponent.lives
    if lives is None and self.model is not None:
        lives = self.model.lives
    sig = (obs.round, int(math.log(max(cash, 1.0)) / math.log(1.15)), towers, lives,
           bool(bb and bb.uses_left > 0 and bb.ready_in <= 0))
    if self.scfg.kill_finder and self.model is not None:
        ocash = self.model.cash_hi(self.scfg.opp_cash_margin, self.scfg.opp_cash_abs)
        sig += (len(self.model.activations), int(math.log(max(ocash, 1.0)) / math.log(1.25)))
    return sig


def _old_verdict_sigs(self, obs):
    from bloonsim.decision.bounds import live_cash
    from bloonsim.decision.verdicts import (KILL, THREAT, Signature, board_key, cash_need, log_bucket, opp_boost_key,
                                            opp_powers_key, own_cash_field, policy_key, powers_key, queue_key)
    from bloonsim.decision.vulnfinder import parse_offsets

    cfg = self.scfg
    m = self.model
    ocash = live_cash(m, cfg) if m is not None else 0.0
    oinc = float(getattr(m, "income_est", 0.0) or 0.0) if m is not None else 0.0
    acts = tuple(getattr(m, "activations", ())) if m is not None else ()
    lives = obs.opponent.lives
    if lives is None and m is not None:
        lives = m.lives
    cash = self._own_cash(obs)
    b = self.verdicts.buckets
    regime = self._regime_kind() if m is not None else ""
    bloon_boost = self.cfg.power_names.bloon_boost
    k_hard = (("round", int(obs.round)), ("phase", str(obs.round_phase)),
              ("opp_board", board_key(obs.opponent_board.towers)), ("opp_lives", lives),
              ("opp_powers", tuple((int(t), str(p)) for t, p in acts)),
              ("opp_ready", opp_powers_key(m, obs.tick, b.ready_slack_s)), ("regime", str(regime)),
              ("opp_cash", log_bucket(ocash, b.opp_cash)),
              ("own_powers", powers_key(obs.me.powers, b.ready_slack_s, only_ready=(bloon_boost,))),
              ("opp_queue", queue_key(obs.opponent_board.incoming_sends)))
    k_soft = (("tick", int(obs.tick)), ("own_cash", round(float(cash), 2)), ("opp_cash", round(float(ocash), 2)))
    need = cash_need(self.reactions, obs)
    t_hard = (("round", int(obs.round)), ("phase", str(obs.round_phase)),
              ("own_board", board_key(obs.my_board.towers)), ("own_lives", obs.me.lives),
              ("own_powers", powers_key(obs.me.powers, b.ready_slack_s)),
              ("opp_powers", tuple((int(t), str(p)) for t, p in acts)),
              ("opp_boost", opp_boost_key(m, obs.tick, bloon_boost, b.ready_slack_s)), ("regime", str(regime)),
              ("own_cash", own_cash_field(cash, need, b.own_cash)),
              ("waves", int(self.verdicts.waves_seen)), ("own_queue", queue_key(obs.my_board.incoming_sends)),
              ("policy", tuple(policy_key(self.reactions, obs.tick))), ("tolerance", int(self._tolerance(obs))),
              ("allowance", int(self._last_baseline_lost)), ("offsets", parse_offsets(cfg.threat_start_offsets)))
    t_soft = (("tick", int(obs.tick)), ("own_cash", round(float(cash), 2)), ("opp_cash", round(float(ocash), 2)),
              ("opp_income", round(float(oinc), 2)), ("opp_cash_band", log_bucket(ocash, b.opp_cash)),
              ("opp_income_band", log_bucket(oinc, b.opp_income)))
    return {KILL: Signature(k_hard, k_soft), THREAT: Signature(t_hard, t_soft)}


def _check_sigs(p, obs, cash):
    assert p._kill_gate_sig(obs) == _old_kill_gate_sig(p, obs)
    assert p._kill_signature(obs, cash) == _old_kill_signature(p, obs, cash)
    assert p._kill_pending_sig(obs) == (lambda s: s[1:3] + (s[3],) if len(s) > 3 else s[1:3])(_old_kill_gate_sig(p, obs))
    # the threat skip's signature is what it stores in _threat_sig when it does not skip
    p._threat_sig, p._threat_safe = None, False
    assert p._skip_threat(obs) is False and p._threat_sig == _old_threat_sig(p, obs)
    if p.verdicts is not None:
        new, old = p._verdict_sigs(obs), _old_verdict_sigs(p, obs)
        assert new == old, (new, old)


def test_signatures_equal_the_per_call_values(gd):
    """On every planted board, with and without a verdict cache: the four signatures equal the old per-call code on
    the first observation, on later observations of a moving match (the memo is keyed on the Observation and the
    belief's version), after a belief update on the same observation object, after a reaction is armed, after our
    cash moves (pending purchases) and after a baseline allowance changes (the per-call fields)."""
    from bloonsim.decision.reactions import Reaction
    from bloonsim.match.actions import ActivatePower

    for name, ms in _boards(gd):
        for spec in ("default", "anytime"):
            p, m, obs = _bound(gd, ms, spec=spec)
            cash = float(obs.me.cash or 0.0)
            _check_sigs(p, obs, cash)
            _check_sigs(p, obs, cash * 1.2)  # another cash: the memo serves the shared parts
            k1 = p._obs_keys(obs)
            assert p._obs_keys(obs) is k1
            for _ in range(3):
                obs = _next_obs(gd, m, p)
                _check_sigs(p, obs, float(obs.me.cash or 0.0))
            assert p._obs_keys(obs) is not k1
            # a belief update on the same observation object: recomputed (the version moved)
            k2 = p._obs_keys(obs)
            p.model.update(obs)
            assert p._obs_keys(obs) is not k2
            _check_sigs(p, obs, float(obs.me.cash or 0.0))
            # per-call inputs: a pending purchase (``_own_cash`` reads its cost), an armed cash-spending reaction,
            # another allowance
            from types import SimpleNamespace  # noqa: PLC0415

            p._pending.append(SimpleNamespace(cost=200.0, kind="step", tick=obs.tick))
            p._last_baseline_lost = 3
            if p.reactions is not None:
                p.reactions.arm((Reaction(key="buy:test", kind="buy", actions=(ActivatePower("x"),), price=1.0,
                                          cost=300.0),), obs.tick, 120.0)
            _check_sigs(p, obs, float(obs.me.cash or 0.0))
        break_after = name  # every board runs; the loop variable is kept for the assertion message
    assert break_after == "park_r22"


# ------------------------------------------------------------------------------------------------------------------
# 4. one belief per decision cycle
# ------------------------------------------------------------------------------------------------------------------

def _play(gd, name, ms, spec, workers, memo, seconds=8.0, record=None):
    """A short moving match on a planted board (bench_decision's driver): the player's traces and the belief / base
    counts per act."""
    import bench_decision as bd

    from bloonsim.decision import belief as bmod
    from bloonsim.decision import player as pmod
    from bloonsim.decision.config import preset
    from bloonsim.decision.forkpool import executor_for, resolve_executor
    from bloonsim.decision.vulnfinder import PlanSender
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players
    from bloonsim.match.snapshot import clone_state

    plan = bd.opponent_plan(gd, name, ms)
    m = Match.from_state(clone_state(ms), gd)
    ex = executor_for(workers, gd)
    p = pmod.SearchPlayer(preset(spec), gd=gd, fork_executor=ex)
    p.bind_match(m, ME)
    stats = getattr(resolve_executor(ex), "stats", None)
    per_act: list[tuple[int, int]] = []
    count = [0]
    orig_build = bmod.build_belief
    orig_act = pmod.SearchPlayer._act

    def build(*a, **k):
        count[0] += 1
        return orig_build(*a, **k)

    def _act(self, obs):
        if not memo:
            self._belief_memo = None
        n0, b0 = count[0], int(getattr(stats, "base_sends", 0) or 0)
        f0 = int(getattr(stats, "bases", 0) or 0)
        try:
            return orig_act(self, obs)
        finally:
            per_act.append((count[0] - n0, int(getattr(stats, "base_sends", 0) or 0) - b0,
                            int(getattr(stats, "bases", 0) or 0) - f0))

    bmod.build_belief = build
    pmod.SearchPlayer._act = _act
    try:
        slots = (PlayerSlot(player=PlanSender(plan), decision_period_ticks=1),
                 PlayerSlot(player=p, decision_period_ticks=PERIOD))
        start_players(m, slots)
        end = int(plan.first_spawn_tick) + int(seconds * 60)
        while m.result is None and m.state.tick < end:
            drive(m, slots, 60)
    finally:
        bmod.build_belief = orig_build
        pmod.SearchPlayer._act = orig_act
    traces = (list(p.orders), [t.outcome for t in p.thinks], list(p.kill_trace), list(p.vuln_trace),
              list(p.spend_trace), dict(p.spend_stats), [q["kind"] for q in p.queries], m.digest())
    return traces, per_act


@pytest.mark.slow  # two in-process v2-planner matches per spec: over 60 s per call even at 3 s (deselect: -m "not slow")
@pytest.mark.parametrize("spec", ["default", "anytime,checkpoint_reserve=1"])
def test_one_belief_per_cycle_changes_nothing(gd, spec):
    """With the memo: at most one belief per consumer per ``act`` (two: ``vuln`` for the threat think / checkpoints,
    ``kill`` for the kill think / curve / loop) and fewer builds overall; every trace and the match digest equal the
    run with the memo off."""
    ms = _boards(gd)[0][1]
    for pl in ms.players:
        pl.cash = max(float(pl.cash), 2000.0)
    # 3 s past the first spawn (was the 8 s default: over the 60 s cap per pytest call); one spec per -k call
    with_memo, per_on = _play(gd, "base", ms, spec, 0, True, seconds=3.0)
    without, per_off = _play(gd, "base", ms, spec, 0, False, seconds=3.0)
    assert with_memo == without
    assert max(n for n, _, _ in per_on) <= 2
    if spec == "default":
        # before the v2 planner swap (d406605) the kill and the threat think of a cycle used different consumers
        # (nothing to share: equal counts); since the swap the act builds beliefs the memo does share (measured 23
        # builds with the memo vs 31 without on this board). The pin is the memo's contract: never more builds,
        # every trace and the digest equal (asserted above)
        assert sum(n for n, _, _ in per_on) <= sum(n for n, _, _ in per_off)
    else:
        # the anytime loop and the kill think of a cycle share the "kill" belief, the checkpoints the "vuln" one
        assert sum(n for n, _, _ in per_on) < sum(n for n, _, _ in per_off)
        assert any(n >= 3 for n, _, _ in per_off), "the memo-off run built a belief per think"


@pytest.mark.slow  # three 6 s matches on the 8-worker pool (deselect: -m "not slow")
def test_pool_base_sends_as_predicted(gd):
    """The prediction: the bases the pool ships do not fall with the belief memo, because every forker ships its own
    base (the belief clone after its own edits: attacker cash, keep-alive, a candidate's purchase), not the belief;
    sharing one base needs a worker-side recipe (DESIGN "as of act-fast", open). ``PoolStats.bases`` (one blob per
    forker) is equal per decision; ``base_sends`` (one per forker and worker that ran one of its jobs) depends on
    which idle worker took a job and is compared in total. [live-resident] The recipe was built: the prediction is
    pinned on the full-base path (``ForkPool.recipes = False``); with recipes (the default) no full base is shipped
    at all and the decisions are the same (``tests/decision/test_resident.py``)."""
    from bloonsim.decision.forkpool import shared_pool

    ms = _boards(gd)[0][1]
    for pl in ms.players:
        pl.cash = max(float(pl.cash), 2000.0)
    pool = shared_pool(8, gd)
    pool.recipes = False
    try:
        on, per_on = _play(gd, "base", ms, "default", 8, True, seconds=6.0)
        off, per_off = _play(gd, "base", ms, "default", 8, False, seconds=6.0)
    finally:
        pool.recipes = True
    assert on == off
    assert [f for _, _, f in per_on] == [f for _, _, f in per_off]
    sends_on, sends_off = sum(b for _, b, _ in per_on), sum(b for _, b, _ in per_off)
    assert sends_on > 0 and abs(sends_on - sends_off) <= 0.1 * max(sends_on, sends_off)
    rec, per_rec = _play(gd, "base", ms, "default", 8, True, seconds=6.0)
    assert rec == on and sum(b for _, b, _ in per_rec) == 0 and sum(f for _, _, f in per_rec) == 0


# ------------------------------------------------------------------------------------------------------------------
# 5. the action digests of act-actions still replay
# ------------------------------------------------------------------------------------------------------------------

def test_actions_digest_fixture_unchanged(gd):
    import test_actions as ta

    # test_actions._check_fixture went with the arbiter (d406605): the short row re-pinned there replays here by
    # its digest and tick (the full record checks: test_actions.test_headless_match_digest_short)
    row = next(r for r in ta._fixture_rows() if r["p0"] == "search:default,defence=0")
    m, _ = ta._play_fixture_match(gd, row)
    assert m.digest() == row["digest"] and int(m.tick) == row["tick"]
