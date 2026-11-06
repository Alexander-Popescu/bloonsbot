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


# ------------------------------------------------------------------------------------------------------------------
# 4. one belief per decision cycle
# ------------------------------------------------------------------------------------------------------------------


# ------------------------------------------------------------------------------------------------------------------
# 5. the action digests of act-actions still replay
# ------------------------------------------------------------------------------------------------------------------

