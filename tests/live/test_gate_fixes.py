"""Importer fixes for two gate builder mismatch sets (branch ``live-netcash``).

* A CreateTower sub-tower (Engineer sentry) whose parent was sold is listed one more frame with ``removed`` = 1: the
  engine keeps it in ``side.towers`` with ``flags["sold"]`` and the parent nulled until its next Process
  (``engine.towers.remove_tower``), so the importer keeps it for that frame too (trace btdb_20261017_030424 tick 30703:
  37 builder mismatches on the tower lists before).
* A client config's mirror field (``MatchConfig.local_slot``, session P's slot 0) gets no LIVES_LOST: the engine's
  ``economy.lose_lives`` returns at once on a mirror (trace btdb_20261021_163615: 56 builder mismatches before); several
  leaks in one tick of our own field are one frame delta (the gate documents them when the tick's totals agree:
  ``gate.MULTI_LEAK``, 20 on that trace).
"""

from __future__ import annotations

import dataclasses
import math
from types import SimpleNamespace

import pytest

from tests.conftest import require_trace, trace_path

pytestmark = pytest.mark.needs_game_data

TOWERS = ("MonkeyEngineer", "DartMonkey", "MonkeyApprentice")
SANDBOX = trace_path("validation/btdb_20261017_030424_wattle_resorts_Sandbox_m1.btrace")
GUEST = trace_path("validation/btdb_20261021_163615_wattle_resorts_Assault_m1.btrace")


def _importer(gd, *, local_slot=0, client=False, spectator=False):
    from bloonsim.live.importer import Importer, LiveContext
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.trace.sim_export import SimExporter
    from bloonsim.trace.view import Names

    ex = SimExporter(gd)
    lo = Loadout(TOWERS)
    cfg = MatchConfig(map_name="park", loadouts=(lo, lo), seed=0, mode="Assault", ruleset="FreePowerups_BoostsOnly",
                      local_slot=local_slot if client else None, spectator=spectator)
    names = Names(ex.tower_names, ex.power_names, 0, 1)
    return Importer(LiveContext(gd=gd, config=cfg, names=names, local_slot=-1 if spectator else local_slot,
                                offset=0, rects=None, path_index_is_route=True)), ex


def _tower(ex, gid, name, x, y, removed=0):
    # tower_mode 0: the type is the flag 1 << index
    return {"id": gid, "type": 1 << ex.tower_names.index(name), "x": x, "y": y, "ul0": 0, "ul1": 0, "spent": 0,
            "target_mode": 0, "rng": 1, "removed": removed, "weapons": [], "manual_x": math.nan,
            "manual_y": math.nan, "angle": math.nan}


def _frame(slot, tick, towers=(), lives=150):
    from bloonsim.trace.reader import Frame

    return Frame(slot=slot, tick=tick, frame={"slot": slot, "tick": tick, "clock": tick / 60.0},
                 player={"cash": 650.0, "income": 250.0, "income_mult": 1.0, "lives": lives, "income_timer": 0.5,
                         "net_income_timer": math.nan, "global_cd": 0.0},
                 towers=list(towers), complete=True)


def test_sentry_of_a_sold_engineer_is_kept_for_its_removed_frame(gd):
    """Frame 1: an Engineer and its sentry; frame 2: the Engineer sold, the sentry listed ``removed`` = 1 (kept, as
    the engine: ``flags["sold"]``, parent nulled, listed by the Observation); frame 3: gone."""
    from bloonsim.live.memstate import LiveSnapshot
    from bloonsim.match.config import VisibilityConfig
    from bloonsim.match.observation import build_observation

    imp, ex = _importer(gd)
    eng = _tower(ex, 648, "MonkeyEngineer", 49.9, 233.6)
    sentry = _tower(ex, 10650, "MonkeyEngineerSentry", 101.9, 239.3)
    frames = [[eng, sentry], [dict(sentry, removed=1)], []]
    seen = []
    for t, tw in enumerate(frames):
        imp.update(LiveSnapshot(tick=t, frames={0: _frame(0, t, tw), 1: _frame(1, t)}, seq=t))
        towers = build_observation(imp.ms, gd, 0, VisibilityConfig.memory(), 0).my_board.towers
        seen.append([(v.type_name, v.kind) for v in towers])
        if t == 1:
            (st,) = imp.ms.sides[0].towers.values()
            assert st.flags.get("sold") and st.parent_id is None and st.kind == "subtower"
    assert seen == [[("MonkeyEngineer", "tower"), ("MonkeyEngineerSentry", "subtower")],
                    [("MonkeyEngineerSentry", "subtower")], []]
    sold = [e for e in imp.ms.events.events if e.kind.value == "tower_sold"]
    assert [e.data["type"] for e in sold] == ["MonkeyEngineer"]  # the sentry never emits one (engine: no event)


def test_removed_record_of_a_placed_tower_is_not_kept(gd):
    """Only sub-towers outlive their removal frame in the engine (a sold tower leaves after its own Process in the
    sell tick): a placed tower listed ``removed`` = 1 is dropped at once and still emits TOWER_SOLD."""
    from bloonsim.live.memstate import LiveSnapshot

    imp, ex = _importer(gd)
    dart = _tower(ex, 631, "DartMonkey", 202.4, 175.7)
    for t, tw in enumerate([[dart], [dict(dart, removed=1)]]):
        imp.update(LiveSnapshot(tick=t, frames={0: _frame(0, t, tw), 1: _frame(1, t)}, seq=t))
    assert not imp.ms.sides[0].towers
    assert [e.data["type"] for e in imp.ms.events.events if e.kind.value == "tower_sold"] == ["DartMonkey"]


@pytest.mark.parametrize("mode", ["client", "lockstep", "spectator"])
def test_lives_lost_only_on_fields_that_are_not_mirrors(gd, mode):
    """Both fields lose lives between two frames: LIVES_LOST for each authoritative field (``match.client.is_mirror``):
    client (local 1) -> slot 1 only; lockstep (Training / Sandbox traces) -> both; spectator -> none."""
    from bloonsim.live.memstate import LiveSnapshot

    imp, _ex = _importer(gd, local_slot=1, client=mode == "client", spectator=mode == "spectator")
    for t, lv in enumerate((150, 149)):
        imp.update(LiveSnapshot(tick=t, frames={0: _frame(0, t, lives=lv), 1: _frame(1, t, lives=lv - 1)}, seq=t))
    got = sorted(e.player for e in imp.ms.events.events if e.kind.value == "lives_lost")
    assert got == {"client": [1], "lockstep": [0, 1], "spectator": []}[mode]


def test_multi_leak_is_documented_only_when_the_tick_totals_agree():
    from bloonsim.live.gate import _multi_leak
    from bloonsim.match.events import Event, EventKind

    def obs(*leaks):
        return SimpleNamespace(events=[Event(kind=EventKind.LIVES_LOST, tick=t, player=1, side=1,
                                             data={"amount": a, "lives": lv}) for t, a, lv in leaks])

    live = obs((17769, 8, 100))
    eng = obs((17769, 5, 103), (17769, 3, 100))
    key = ("lives_lost", 17769, 1, 1, 3, 100)
    assert _multi_leak((key, 0), (key, 1), live, eng)
    assert not _multi_leak((key, 0), (key, 1), live, obs((17769, 5, 103), (17769, 4, 99)))  # totals differ
    assert not _multi_leak((key, 0), (key, 1), obs(), eng)  # the importer saw no leak at all


@pytest.mark.slow
@pytest.mark.parametrize("path", [SANDBOX, GUEST], ids=["wattle_sandbox", "guest_P"])
def test_gate_has_no_builder_mismatch(path):
    from bloonsim.live.gate import run_gate

    require_trace(path)
    rep = run_gate(path, every=6)
    assert rep.builder_mismatches == 0, rep.format()


def test_dataclass_field_net_hook_defaults_off():
    from bloonsim.live.importer import LiveContext

    f = {x.name: x for x in dataclasses.fields(LiveContext)}
    assert f["net_hook"].default is False
