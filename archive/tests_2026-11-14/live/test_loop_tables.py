"""[T9] ``--core tables``: the live loop's table player (``live.loop.make_search_player(core="tables")`` ->
``decision_core.player.make_tables_player``) and its CLI path (``live.run``), without opening anything:

* the live session's player is a ``TablesPlayer`` with the labs' background thread, the transaction handed to the
  loop (``own_schedule`` off) and its lab pool on every core (``workers="all"``, no core reserve: the rule core
  forks nothing), the pool replaced by a fake that records how it was built; ``_close_player`` closes it;
* ``replay`` without ``--core`` (the default is the table core; ``--core search`` the search root) on the synthetic
  trace of ``test_loop.py`` (the dry-run chain, in-process labs on their thread): exit 0, no plan error, the decision
  log in ``tables/1``.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from test_run import no_quartz  # noqa: E402,F401  (the fixture: no input backend can be built)

pytestmark = pytest.mark.needs_game_data


class _FakePool:
    """A ``ForkPool`` stand-in: records its arguments, opens no process."""

    made: list = []

    def __init__(self, gd, workers=None, *, reserve_core_workers=None, **kw):
        self.args = (workers, reserve_core_workers)
        self.workers = 0
        self.lab_capacity = 0
        self.closed = False
        _FakePool.made.append(self)

    def warm(self, state, ticks=60):
        return []

    def close(self):
        self.closed = True


def test_core_tables_builds_a_tables_player_on_every_core_without_opening_a_pool(gd, monkeypatch):
    import test_loop as tl

    import bloonsim.fork.pool as P
    from bloonsim.decision_core.player import TablesPlayer
    from bloonsim.live.loop import LivePlayer, make_search_player
    from bloonsim.live.run import CORES, DEFAULT_CORE, _close_player, core_workers
    from bloonsim.match.match import match_info

    _FakePool.made = []
    monkeypatch.setattr(P, "ForkPool", _FakePool)
    m = tl._match(gd)
    assert CORES == ("search", "tables") and core_workers("search", 8) == 8 and core_workers("tables", 8) == "all"
    assert DEFAULT_CORE == "tables"
    lp = make_search_player(gd, 0, match_info(m.state, gd, 0), workers=core_workers("tables", 8), core="tables",
                            echo=None)
    assert isinstance(lp, LivePlayer) and isinstance(lp.player, TablesPlayer)
    p = lp.player
    assert p.background and not p.own_schedule and p.lab_workers == "all"
    assert len(_FakePool.made) == 1 and _FakePool.made[0].args == ("all", 0)
    assert p.runner.executor is _FakePool.made[0] and p.runner.incremental and not p.runner.running
    assert tuple(p.cfg.towers) == tl.META
    _close_player(lp)
    assert _FakePool.made[0].closed and p.runner is None
    with pytest.raises(ValueError):
        make_search_player(gd, 0, match_info(m.state, gd, 0), workers=0, core="nope", echo=None)


def test_replay_core_tables_on_the_synthetic_match(no_quartz, gd, tmp_path):  # noqa: F811
    import test_loop as tl

    from bloonsim.decision_core.record import SCHEMA
    from bloonsim.live.declog import read_log
    from bloonsim.match.actions import SendBloons
    from bloonsim.trace.sim_export import export_match

    m = tl._match(gd)
    k = [0]

    def before(match):
        if k[0] in tl.SENDS:
            match.submit(1, [SendBloons(tl.SENDS[k[0]])], at_tick=match.state.tick)
        k[0] += 1

    path = export_match(m, tmp_path / "synthetic.btrace", tl.TICKS, before_step=before)
    lines = []
    # in real time (9 s of trace): the labs' thread needs the wall clock a fast replay does not give it
    rc = no_quartz.main(["replay", str(path), "--calib", "synthetic", "--workers", "0",
                         "--actuation-log", str(tmp_path / "act.jsonl"), "--latency-log", str(tmp_path / "lat.jsonl"),
                         "--decision-log", str(tmp_path / "dec.jsonl"), "--summary", str(tmp_path / "sum.json")],
                        out=lines.append)
    assert rc == 0, lines
    rep = json.loads((tmp_path / "sum.json").read_text())
    assert rep["plan_error_total"] == 0, rep
    assert rep["loop"]["decisions"] > 0 and not rep["loop"].get("errors"), rep["loop"]
    dec = read_log(tmp_path / "dec.jsonl")
    head = [r for r in dec if r.get("type") == "header"]
    rows = [r for r in dec if r.get("type") == "tables"]
    assert head and head[0]["schema"] == SCHEMA and head[0]["player"] == "tables"
    assert rows and all(r["schema"] == SCHEMA for r in rows)
    assert not [r for r in dec if r.get("type") == "decision" and r.get("schema", "").startswith("search")]
    print(f"\nreplay --core tables: {rep['loop']['decisions']} loop decisions, {len(rows)} tables/1 rows, "
          f"{sum(1 for r in rows if r.get('decision'))} decided, held back "
          f"{sorted({str(r.get('held_back'))[:40] for r in rows if r.get('held_back')})}, actions {rep['actions']}; "
          f"labs at the last decision: forks {rows[-1]['lab']['scheduler']['forks_run']}, rebases "
          f"{rows[-1]['lab'].get('rebases')}, pending {rows[-1]['lab'].get('pending')}, thread errors "
          f"{rows[-1]['lab'].get('thread_errors')} {rows[-1]['lab'].get('thread_last_error')!r}, scheduler errors "
          f"{rows[-1]['lab']['scheduler']['errors']} {rows[-1]['lab']['scheduler']['last_error']!r}")
