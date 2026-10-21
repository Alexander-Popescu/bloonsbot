"""Asynchronous thinks (``bloonsim/decision/thinks.py``, branch ``live-async``; ``docs/live/G3_PLAN_2026-10-21.md``
§3.1 tests 2-4; docs/decision/DESIGN.md "Asynchronous thinks").

``SearchConfig.think_mode="deferred"``: a think launched at tick t is prepped in the launching act, run by the think
runner (the harness: ``thinks.InlineRunner(deferred=True)``, at submit) and finished, with every side effect, at its
ready tick. Pinned here:

* the deferred harness is deterministic: the B3 ``base`` board and a park round-8 headless match give identical
  decision / fork records twice in a row and on 0 and 2 fork workers;
* every applied ``_Due`` of a deferred harness run applies at its ready tick (the decision cadence is on the 6-tick
  grid there), every finished think has ``late_ticks == 0`` and ``finish_tick == ready_tick``;
* a think's run stage touches no player state: after ``_prep_X`` the player's mutable attributes are replaced with
  objects that raise on any access, no input references one of them, and ``run_X`` gives the same output as before;
* the inline default leaves the records as they were (the fixtures of ``test_declog.py`` and the digests of
  ``test_actions.py`` pin it; here: the config validation and the runner protocol).
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from bloonsim.match.actions import SendBloons

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for p in (str(HERE), str(ROOT / "tools"), str(ROOT / "tests" / "live")):
    if p not in sys.path:
        sys.path.insert(0, p)
import replay_decisions as rd  # noqa: E402  (tools/replay_decisions.py: the B3 positions)

DEFERRED = "default,think_mode=deferred"
#: small budgets for the park match (the plumbing, not the verdicts; test_loop.SMALL)
SMALL = dict(vuln_forks=6, vuln_plans=6, threat_offset_budget=1.0, kill_finder_forks=6, kill_finder_plans=32,
             vuln_fix_forks=4, threat_start_offsets="0", kill_finder_refine=2)
SENDS = {40: "GreenGroup1", 41: "GreenGroup1", 300: "YellowGroup1", 301: "YellowGroup1", 302: "YellowGroup1",
         420: "YellowGroup1"}


class _Sender:
    """The opponent of the park match: sends ``SENDS`` (match tick offset from the start -> bloonset)."""

    name = "sender"

    def __init__(self) -> None:
        self.t0: int | None = None

    def reset(self, info) -> None:  # noqa: ANN001
        self.t0 = None

    def act(self, obs):  # noqa: ANN001
        if self.t0 is None:
            self.t0 = int(obs.tick)
        b = SENDS.get(int(obs.tick) - self.t0)
        return [SendBloons(b)] if b else []


def _park_match(gd, *, workers: int = 0, spec: str = DEFERRED, ticks: int = 720, applied: list | None = None):
    """The park round-8 board of ``tests/live/test_loop.py`` as a headless match: the decision player (``spec`` +
    ``SMALL``) on side 0 against ``_Sender``; returns (player, records)."""
    import test_loop as tl

    from bloonsim.decision.config import preset
    from bloonsim.decision.declog import MemorySink
    from bloonsim.decision.forkpool import executor_for
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.match.runner import PlayerSlot, drive, start_players

    m = tl._match(gd)
    sink = MemorySink()
    p = SearchPlayer(preset(spec).with_(**SMALL), gd=gd, fork_executor=executor_for(workers, gd), log_sink=sink)
    p.log_match_id, p.log_seed = "park_r8", 1
    p.bind_match(m, 0)
    if applied is not None:
        _spy_dues(p, applied)
    slots = (PlayerSlot(p, 6), PlayerSlot(_Sender(), 1))
    start_players(m, slots)
    drive(m, slots, ticks)
    p.log.close()
    return p, sink.records


def _b3(gd, workers: int, spec: str = DEFERRED, applied: list | None = None):
    from bloonsim.decision.declog import MemorySink

    sink = MemorySink()
    pos = rd.position_spec(f"b3:base:{spec}")
    if applied is None:
        p = rd.play_position(pos, gd, sink, workers=workers)
        return p, sink.records
    real = rd._player

    def player(*a, **kw):  # noqa: ANN002, ANN003
        pl = real(*a, **kw)
        _spy_dues(pl, applied)
        return pl

    rd._player = player
    try:
        p = rd.play_position(pos, gd, sink, workers=workers)
    finally:
        rd._player = real
    return p, sink.records


def _spy_dues(p, applied: list) -> None:
    """Record (act tick, due ready tick, kind) of every ``_Due`` the player applies."""
    real = p._apply_due

    def spy(obs, *, skip=None, only=None):  # noqa: ANN001
        before = list(p._due)
        real(obs, skip=skip, only=only)
        left = {id(d) for d in p._due}
        applied.extend((int(obs.tick), int(d.ready), d.kind) for d in before if id(d) not in left)

    p._apply_due = spy


# ------------------------------------------------------------------------------------------------------------------
# test 2: the deferred harness is deterministic
# ------------------------------------------------------------------------------------------------------------------

@pytest.mark.needs_game_data
def test_deferred_harness_is_deterministic(gd):
    from bloonsim.decision.declog import diff_records, typed

    pa, ra = _b3(gd, 0)
    pb, rb = _b3(gd, 2)
    assert pa.scfg.think_mode == "deferred" and typed(ra)["forks"], "the B3 board exercises the finders"
    assert not diff_records(ra, rb), diff_records(ra, rb)[:10]
    assert pa.orders == pb.orders and [t.outcome for t in pa.thinks] == [t.outcome for t in pb.thinks]
    qa, sa = _park_match(gd, workers=0)
    qb, sb = _park_match(gd, workers=0)
    qc, sc = _park_match(gd, workers=2)
    assert typed(sa)["forks"] and qa.thinks, "the park match thinks"
    assert not diff_records(sa, sb), diff_records(sa, sb)[:10]
    assert not diff_records(sa, sc), diff_records(sa, sc)[:10]
    assert qa.orders == qb.orders == qc.orders
    # deferred records: the launch act lists its thinks, the finish act's think entries carry the ticks
    decs = typed(ra)["decisions"]
    launched = [q for d in decs for q in (d.thinks_launched or ())]
    finished = [t for d in decs for t in d.thinks if not t.get("cancelled")]
    assert launched and finished
    assert {t["query_id"] for t in finished} <= set(launched)
    for t in finished:
        assert t["launch_tick"] == t["tick"] and t["ready_tick"] >= t["launch_tick"] and t["late_ticks"] == 0
    # every fork record joins the decision that launched its think
    forks = typed(ra)["forks"]
    ids = {d.ids["decision_id"] for d in decs if d.thinks_launched}
    assert all(f.ids["decision_id"] in ids for f in forks), "fork rows join the launch decision"


# ------------------------------------------------------------------------------------------------------------------
# test 3: every applied due at its ready tick
# ------------------------------------------------------------------------------------------------------------------

@pytest.mark.needs_game_data
def test_deferred_applies_at_ready_tick(gd):
    for run in (lambda a: _b3(gd, 0, applied=a), lambda a: _park_match(gd, applied=a)):
        applied: list = []
        p, _records = run(applied)
        assert applied, "dues were applied"
        late = [(t, r, k) for t, r, k in applied if t != r]
        assert not late, late[:10]
        th = [t for t in p.thinks if t.ready_tick is not None]
        assert th and len(th) == len(p.thinks)
        assert all(t.late_ticks == 0 and t.finish_tick == t.ready_tick > t.launch_tick == t.tick for t in th), \
            [(t.query_id, t.ready_tick, t.finish_tick, t.late_ticks) for t in th if t.late_ticks]


# ------------------------------------------------------------------------------------------------------------------
# test 4: the run stage touches no player state
# ------------------------------------------------------------------------------------------------------------------

class _Raiser:
    """Raises on any attribute access (and on the special methods a list / dict / object use would call)."""

    def __init__(self, name: str) -> None:
        object.__setattr__(self, "_name", name)

    def __getattr__(self, item):  # noqa: ANN001
        raise AssertionError(f"the run stage read player.{object.__getattribute__(self, '_name')}.{item}")

    def _boom(self, *a, **kw):  # noqa: ANN002, ANN003
        raise AssertionError(f"the run stage used player.{object.__getattribute__(self, '_name')}")

    __len__ = __iter__ = __bool__ = __getitem__ = __contains__ = __call__ = _boom


MUTABLE = ("model", "reactions", "_counter", "_pending", "verdicts", "_kill_gate", "queries", "thinks", "kill_trace",
           "vuln_trace", "spend_trace", "spend_records", "orders", "rush_events", "kill_curve", "_due", "_event_rec",
           "_cycle", "_kill_hold", "_need", "_spend_log", "option_log", "cycle_log", "spend_stats", "kill_gate_stats")


def _refs(obj, depth: int = 0, out: set | None = None) -> set:
    """ids of the objects reachable from ``obj`` through mappings / sequences / plain objects (bounded depth)."""
    out = set() if out is None else out
    if depth > 4 or id(obj) in out or obj is None or isinstance(obj, (str, bytes, int, float, bool)):
        return out
    out.add(id(obj))
    if isinstance(obj, dict):
        for v in obj.values():
            _refs(v, depth + 1, out)
    elif isinstance(obj, (list, tuple, set, frozenset)):
        for v in obj:
            _refs(v, depth + 1, out)
    return out


def _check_run(p, inp, run):
    """Run ``run(inp)`` with the real player, then with every mutable player attribute replaced by a raiser:
    the same output summary both times, and no input references a player object."""
    from types import MappingProxyType

    ctx = p._think_ctx()
    owned = {id(getattr(p, n)) for n in MUTABLE if getattr(p, n, None) is not None}
    reach = _refs(dict(inp.params)) | _refs(dict(inp.extra))
    assert not (owned & reach), [n for n in MUTABLE if id(getattr(p, n, None)) in reach]
    assert isinstance(inp.extra, (dict, MappingProxyType))
    a = run(inp, None, ctx)
    saved = {n: getattr(p, n) for n in MUTABLE}
    try:
        for n in MUTABLE:
            setattr(p, n, _Raiser(n))
        b = run(inp, None, ctx)
    finally:
        for n, v in saved.items():
            setattr(p, n, v)

    def view(o):
        ans = o.answer
        if hasattr(ans, "vulns"):
            ans = (ans.armed_key, ans.status, [(v.plan.key, v.verdict) for v in ans.vulns])
        elif hasattr(ans, "evaluated"):
            ans = (ans.verdict, [(v.plan.key, v.verdict, v.lives_taken) for v in ans.evaluated])
        fix = (o.extra or {}).get("fix")
        return ([(n["kind"], n["forks"], n["ticks"], n["answer"], n["complete"]) for n in o.notes], o.spends, ans,
                None if fix is None else (getattr(fix.choice, "label", None), fix.table))

    assert view(a) == view(b)
    return a


@pytest.mark.needs_game_data
def test_run_stage_touches_no_player_state(gd):
    import test_queries as tq

    from bloonsim.decision import thinks

    p, m, obs = tq._bound_player(gd, tq._b3(gd, "base"), spec=f"{DEFERRED},threat_start_offsets=0,vuln_forks=8,"
                                                              "kill_finder_forks=6,vuln_fix_forks=4")
    # the periodic threat think (THREAT + the FIX search when it fails)
    tk, inp = p._prep_threat(obs, None, False)
    assert tk.kind == "threat" and tk.ready_tick == obs.tick + p.scfg.latency_ticks and tk.query_id == f"threat@{obs.tick}"
    out = _check_run(p, inp, thinks.run_threat)
    assert out.answer.forks > 0 and out.spends[0][0] == "threat"
    # the kill think on the kill gate's plans
    cash = float(obs.me.cash or 0.0)
    belief = p._belief("kill")
    gate = p._kill_gate_check(obs, belief, cash)
    tk, inp = p._prep_kill(obs, belief, cash, gate, None, p._kill_signature(obs, cash))
    assert tk.kind == "kill" and inp.qkind == "KILL"
    _check_run(p, inp, thinks.run_kill)
    # the anytime loop's tick (the verdict cache's writes staged)
    q, _m, obs2 = tq._bound_player(gd, tq._b3(gd, "base"), spec="anytime,think_mode=deferred,threat_start_offsets=0")
    got = q._prep_loop(obs2, None)
    assert got is not None, "the anytime loop has tasks on the B3 board"
    tk, inp = got
    assert tk.kind == "loop" and tk.ready_tick == obs2.tick + q.scfg.tick_latency_ticks
    out = _check_run(q, inp, thinks.run_loop)
    staged = inp.params["cache"]
    assert staged.staged and not q.verdicts.entries, "the loop's verdicts wait in the staging cache"
    q._finish_loop(obs2, inp, out, None)
    assert q.verdicts.entries and q.verdicts.last["tick"] == obs2.tick


# ------------------------------------------------------------------------------------------------------------------
# the inline default and the config
# ------------------------------------------------------------------------------------------------------------------

def test_think_mode_config(gd):
    from bloonsim.decision.config import preset
    from bloonsim.decision.declog import BEHAVIOUR_FIELDS, compute_hash
    from bloonsim.decision.player import SearchPlayer

    assert preset("default").think_mode == "inline" and "think_mode" not in BEHAVIOUR_FIELDS
    assert compute_hash(preset(DEFERRED)) != compute_hash(preset("default"))
    with pytest.raises(ValueError, match="think_mode"):
        SearchPlayer(preset("default,think_mode=async"), gd=gd)
    with pytest.raises(ValueError, match="checkpoint_reserve"):
        SearchPlayer(preset("planner,think_mode=deferred"), gd=gd)
    SearchPlayer(preset("anytime,think_mode=deferred"), gd=gd)  # the anytime loop runs deferred (staged cache)


def test_inline_runner_protocol():
    from bloonsim.decision.thinks import InlineRunner, ticket

    r = InlineRunner(deferred=True)
    a, b, c = ticket("threat", 10, 40), ticket("event", 12, 24), ticket("loop", 12, 18)
    for t in (a, b, c):
        r.submit(t, lambda stop, t=t: (t.query_id, stop))
    assert [t.query_id for t, _o, _tm in r.ready(23)] == ["loop@12"]
    assert [x[1] for x in r.ready(30)] == [("event@12", None)]
    assert [t.query_id for t in r.cancel({"threat"})] == ["threat@10"] and r.ready(100) == []

    def bad(stop):  # noqa: ANN001
        raise KeyError("x")

    r.submit(ticket("kill", 20, 50), bad)
    (t, out, tm), = r.ready(50)
    assert isinstance(out, KeyError) and tm.error.startswith("KeyError")
    inline = InlineRunner(deferred=False)
    inline.submit(ticket("kill", 20, 50), lambda stop: 7)
    assert [o for _t, o, _tm in inline.ready(20)] == [7]  # inline: at once, whatever the ready tick
    with pytest.raises(KeyError):
        inline.submit(ticket("kill", 26, 56), bad)
