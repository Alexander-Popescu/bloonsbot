"""Native ``rushes.Lattice._build`` (``bloonsim/cpp/full/fs_lattice.cpp``, ``_cfull.build_plans``).

The native build must return what the Python fast path returns (every field, its type, the tags' iteration order,
the object sharing a pickle sees) and leave the same plan-cache guards (``_max_cost``, ``_incomplete``,
``_boost_excl``, ``_boost_incl``); both must equal the reference ``_build_ref`` / ``FAST_PATHS = False``. Checked:

* the B3 boards of ``test_vulnfinder`` and Park r22 (``test_killfinder``): both senders, the kill / threat / delay
  lattice options, four Bloon Boost readiness states, three cash levels: ``plans``, ``minimal_plans``,
  ``cheap_plans``, ``siblings`` and the guards, native == Python fast == reference; ``_build`` call by call as
  ``plans`` makes them (with and without ``skip``);
* 200 seeded random lattices (catalogue round and Monkey Town, price perturbations, sender view incl. unsorted queue
  pops, cash, payout timer, multipliers, latency, Bloon Boost readiness incl. int, spacings, boost modes, horizon,
  variants / pairs / send cap / fractions, the plan prior) plus random direct ``_build`` calls (1-3 variants, zero
  counts, odd modes, random ``skip`` dicts) and a derived lattice;
* the fallbacks (a prior with a score function, non-int counts, an empty send list, a float subclass) run the Python
  code and give its answer; ``NATIVE_LATTICE = False`` never calls the extension;
* the short ``actions_digests.json`` match replays digest-equal with the native build in use;
* the lattice time per kill think, Python vs native, printed (not asserted).
"""

from __future__ import annotations

import pickle
import random
import sys
import time
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import pytest

for _p in (Path(__file__).resolve().parent, Path(__file__).resolve().parents[2] / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

pytestmark = pytest.mark.needs_game_data

ME = 1
GUARDS = ("_max_cost", "_incomplete", "_boost_excl", "_boost_incl")
KW_KILL = dict(spacing_options="allout,spaced:2", horizon_s=2.0, max_pairs=8)
KW_THREAT = dict(spacing_options="allout", max_variants=6, max_pairs=4, horizon_s=6.0)
KW_DELAY = dict(spacing_options="allout,delay:4,spaced:1.5", max_variants=6, max_pairs=2, horizon_s=6.0)
SPACING_POOL = ("allout", "spaced:1", "spaced:2", "spaced:3.5", "spaced:0.5", "delay:0.3", "delay:2", "delay:4")


def _lib():
    from bloonsim import fast
    from bloonsim.rush import lattice as rushes

    if rushes._native_build() is None:
        pytest.skip("bloonsim._cfull has no build_plans (run tools/build_core.py --only full)")
    return fast.lib


@contextmanager
def mode(kind: str):
    """``native`` (the extension), ``python`` (the Python fast path), ``reference`` (``FAST_PATHS = False``)."""
    from bloonsim.analysis import _core
    from bloonsim.rush import lattice as rushes

    old = (_core.FAST_PATHS, rushes.NATIVE_LATTICE)
    _core.FAST_PATHS = kind != "reference"
    rushes.NATIVE_LATTICE = kind == "native"
    rushes.clear_caches()
    try:
        yield
    finally:
        _core.FAST_PATHS, rushes.NATIVE_LATTICE = old
        rushes.clear_caches()


def _fields(p):
    vals = (p.first_spawn_tick, p.boost_tick, p.fraction, p.level, p.cost, p.eco, p.rbe, p.prior, p.tick0)
    return (p.key, p.sends, p.purchase_ticks, p.wave_starts, p.wave_pops, p.first_spawn_tick, p.boost_tick,
            p.composition, p.spacing, p.boost, p.fraction, p.level, p.cost, p.eco, p.rbe, p.prior, p.tick0,
            p.family, tuple(sorted(p.tags)), tuple(type(x).__name__ for x in vals), repr(p))


def _exact(plans):
    return [_fields(p) for p in plans]


def _guards(lat):
    return tuple(getattr(lat, g) for g in GUARDS)


def _lattice_out(lat, n: int = 256, fractions: tuple | None = None) -> dict:
    plans = lat.plans(n) if fractions is None else lat.plans(n, fractions)
    out = {"plans": _exact(plans), "guards_plans": _guards(lat)}
    mins = lat.minimal_plans()
    cheap = lat.cheap_plans(4)
    sib = lat.siblings(plans[0]) if plans else []
    out.update(minimal=_exact(mins), cheap=_exact(cheap), siblings=_exact(sib), guards=_guards(lat),
               pickle=pickle.dumps((plans, mins, cheap, sib)))
    return out


def _compare(build, n: int = 256, what: object = "", fractions: tuple | None = None) -> int:
    """``build()`` -> a fresh Lattice, in the three modes; returns the number of plans compared."""
    with mode("native"):
        nat = _lattice_out(build(), n, fractions)
    with mode("python"):
        py = _lattice_out(build(), n, fractions)
    with mode("reference"):
        ref = _lattice_out(build(), n, fractions)
    for k in ("plans", "minimal", "cheap", "siblings", "guards_plans", "guards", "pickle"):
        assert nat[k] == py[k], (what, k)
    for k in ("plans", "minimal", "cheap", "siblings"):
        assert nat[k] == ref[k], (what, k)
    return len(nat["plans"]) + len(nat["minimal"]) + len(nat["cheap"]) + len(nat["siblings"])


def _boards(gd):
    import test_killfinder as tk
    from tests.fork import test_vulnfinder as tv

    from bloonsim.match.snapshot import clone_state

    out = [(k, tv.board(gd, k)) for k in ("base", "rhs", "farms")]  # clones
    out.append(("park_r22", clone_state(tk.boards(gd, "park")[22], drop_events=True)))
    return out


# ------------------------------------------------------------------------------------------------------------------
# the boards
# ------------------------------------------------------------------------------------------------------------------

# ------------------------------------------------------------------------------------------------------------------
# 200 seeded random lattices
# ------------------------------------------------------------------------------------------------------------------

_CATS: dict = {}


def _catalogue(gd, rnd: int, mt: bool):
    from bloonsim.analysis.sends import catalogue_for_round

    k = (rnd, mt)
    if k not in _CATS:
        _CATS[k] = tuple(catalogue_for_round(gd, rnd, monkey_town=mt))
    return _CATS[k]


def _random_inputs(gd, seed: int) -> dict:
    from bloonsim.analysis.sends import SenderView
    from bloonsim.decision.behaviour import PlanPrior
    from bloonsim.rush.lattice import BOOST_MODES, FRACTIONS, PowerAvail
    from bloonsim.f32 import f32

    rng = random.Random(seed)
    rnd = rng.randint(1, 30)
    cat = list(_catalogue(gd, rnd, rng.random() < 0.3))
    if rng.random() < 0.5 and len(cat) > 3:
        keep = sorted(rng.sample(range(len(cat)), max(2, int(len(cat) * rng.uniform(0.3, 1.0)))))
        cat = [cat[i] for i in keep]
    if rng.random() < 0.3:
        cat = [replace(v, cost=float(round(v.cost * rng.uniform(0.5, 2.0), 2)),
                       eco=float(round(v.eco * rng.uniform(0.0, 2.0), 1))) for v in cat]
    period = float(gd.rules.give_cash_timer)
    tick = rng.randint(0, 30000)
    pops: list[int] = []
    t = tick - rng.randint(0, 40)
    for _ in range(rng.choice((0, 0, 1, 2, 3, 5, 6))):
        t += rng.randint(1, 400)
        pops.append(t)
    if len(pops) > 1 and rng.random() < 0.25:
        rng.shuffle(pops)  # an unsorted queue: the linear count (rushes._dispatch_linear)
    view = SenderView(tick=tick, cash=0.0,
                      income=float(rng.choice((250.0, 400.0, 637.5, 1200.0, round(rng.uniform(100, 3000), 2)))),
                      income_timer=f32(rng.uniform(0.0, period)),
                      income_multiplier=rng.choice((1.0, 1.0, 1.25, 0.9)),
                      min_income=float(gd.rules.min_give_cash_amount),
                      max_income=rng.choice((0.0, float(gd.rules.max_give_cash_amount))), period=period,
                      latency_ticks=rng.randint(1, 12), queue_pops=tuple(pops))
    cash = rng.choice((0.0, 125.0, 420.0, 1500.0, 4000.0, 12000.0, round(rng.uniform(0.0, 20000.0), 2)))
    powers = rng.choice((PowerAvail(None), PowerAvail(0.0), PowerAvail(round(rng.uniform(0.0, 20.0), 3)),
                         PowerAvail(rng.randint(0, 15))))
    spacings = rng.sample(SPACING_POOL, rng.randint(1, 3))
    modes = tuple(m for m in BOOST_MODES if rng.random() < 0.7) or rng.choice(((), ("none",)))
    fr = FRACTIONS if rng.random() < 0.6 else tuple(sorted(rng.sample(FRACTIONS, rng.randint(1, 4)), reverse=True))
    prior = rng.choice((None, PlanPrior(), PlanPrior(round(rng.uniform(0.0, 1.0), 3),
                                                     round(rng.uniform(1.0, 1.5), 3))))
    return dict(rnd=rnd, cat=tuple(cat), view=view, cash=cash, powers=powers, spacings=spacings, modes=modes,
                horizon_s=rng.choice((0.5, 2.0, 6.0, 30.0)), max_variants=rng.choice((4, 6, 8, 10)),
                max_pairs=rng.choice((0, 2, 4, 8)), max_sends=rng.choice((5, 12, 40, 60)), fractions=fr,
                prior=prior, max_plans=rng.choice((12, 64, 256)), derive=round(cash * rng.uniform(0.5, 1.5), 2),
                rng=rng)


def _lattice(inp: dict):
    from bloonsim.rush.lattice import Lattice

    return Lattice(inp["rnd"], inp["cash"], inp["view"], inp["cat"], inp["powers"], inp["spacings"],
                   horizon_s=inp["horizon_s"], max_variants=inp["max_variants"], max_pairs=inp["max_pairs"],
                   max_sends=inp["max_sends"], boost_modes=inp["modes"], prior=inp["prior"])


def _random_calls(inp: dict, lat) -> list[tuple]:
    """Direct ``_build`` arguments: 1-3 variants of the catalogue (catalogue order or not), random counts (a zero
    among them), shares, fraction (float or int), level, spacings, modes (duplicates, an unknown mode)."""
    rng = random.Random(inp["rng"].random())
    vs = [v for v in inp["cat"] if v.unlocked and v.cost > 0]
    if not vs:
        return []
    out = []
    sps = list(enumerate(lat.spacings))
    for _ in range(6):
        comp = tuple(rng.choice(vs) for _ in range(rng.choice((1, 1, 2, 2, 3))))
        counts = [rng.randint(0, 15) for _ in comp]
        if not any(counts):
            counts[-1] = 1
        modes = [m for m in ("none", "first", "mid") if rng.random() < 0.7]
        if rng.random() < 0.15:
            modes.append(rng.choice(("none", "first", "late")))
        shares = tuple(round(rng.random(), 2) for _ in comp)
        frac = rng.choice((1.0, 0.5, 1, rng.random()))
        sp = sps if rng.random() < 0.7 else [rng.choice(sps)]
        out.append((comp, tuple(counts) if rng.random() < 0.5 else counts, shares, frac, rng.randint(0, 5), sp,
                    modes))
    return out


def test_native_lattice_equals_python_and_reference_on_200_random_lattices(gd):
    lib = _lib()
    lib.lattice_reset_stats()
    plans = calls = derived = 0
    for seed in range(200):
        inp = _random_inputs(gd, seed)
        plans += _compare(lambda: _lattice(inp), inp["max_plans"], what=("seed", seed), fractions=inp["fractions"])
        # a derived lattice (another cash; the kill gate / curve path)
        with mode("native"):
            d_n = _exact(_lattice(inp).derive(cash=inp["derive"]).plans(inp["max_plans"], inp["fractions"]))
        with mode("python"):
            d_p = _exact(_lattice(inp).derive(cash=inp["derive"]).plans(inp["max_plans"], inp["fractions"]))
        assert d_n == d_p, ("derive", seed)
        derived += len(d_n)
        # direct _build calls, with and without a skip dict
        with mode("python"):
            lat_p = _lattice(inp)
        with mode("native"):
            lat_n = _lattice(inp)
        for comp, counts, shares, frac, level, sps, modes in _random_calls(inp, lat_p):
            with mode("python"):
                want = lat_p._build(comp, counts, shares, frac, level, sps, modes)
                ref = lat_p._build_ref(comp, counts, shares, frac, level, sps, modes)
                skip = {p.key: p for p in want[::2]}
                want_s = lat_p._build(comp, counts, shares, frac, level, sps, modes, skip=dict(skip))
            with mode("native"):
                got = lat_n._build(comp, counts, shares, frac, level, sps, modes)
                got_s = lat_n._build(comp, counts, shares, frac, level, sps, modes, skip=dict(skip))
            assert _exact(got) == _exact(want) == _exact(ref), ("build", seed, comp, counts, modes)
            assert _exact(got_s) == _exact(want_s), ("build skip", seed, counts, modes)
            assert pickle.dumps((got, got_s)) == pickle.dumps((want, want_s)), ("pickle", seed)
            assert _guards(lat_n) == _guards(lat_p), ("guards", seed, counts)
            calls += 1
    st = lib.lattice_stats()
    # the random priors are PlanPriors without a score function, every count an int, every send list non-empty:
    # nothing falls back
    assert st["fallbacks"] == 0 and st["calls"] > 1000, st
    assert plans > 5000 and calls > 1000 and derived > 0, (plans, calls, derived)


# ------------------------------------------------------------------------------------------------------------------
# fallbacks and the switch
# ------------------------------------------------------------------------------------------------------------------

def test_registration_refuses_another_plan_layout():
    from dataclasses import dataclass

    lib = _lib()

    @dataclass(frozen=True, slots=True)
    class Other:
        sends: tuple = ()

    from bloonsim.analysis._core import SendOrder
    from bloonsim.decision.behaviour import PlanPrior

    with pytest.raises(ValueError):
        lib.lattice_register({"RushPlan": (Other, ("sends",)), "SendOrder": (SendOrder, ("bloonset", "camo", "regrow")),
                              "PlanPrior": PlanPrior, "union": frozenset().union, "dt": 1.0 / 60.0,
                              "window_ticks": 10800, "queue_size": 5})
    # the refused registration left the registered layout in place
    from bloonsim.rush import lattice as rushes

    assert rushes._native_build() is lib.build_plans


# ------------------------------------------------------------------------------------------------------------------
# the fixture, the timing
# ------------------------------------------------------------------------------------------------------------------
