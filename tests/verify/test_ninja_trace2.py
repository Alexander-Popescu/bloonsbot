"""Ninja Monkey against the second real Sandbox trace.  [VERIFY] [tv2-ninja]

Trace ``validation/btdb_20261017_030424_wattle_resorts_Sandbox_m1.btrace`` (wattle_resorts, local slot 1 = right
field, screen x - 256 = sim x). Ninja 613 (0/0 -> 4/0 -> 4/2, sold 9204) and Ninja 615 (0/0 -> 0/4 -> 2/4, Sabotage
Supply Lines used at 9746, sold 9898), one ZOMG (id 127) on the field. A forced-bloon replay of both towers (scratch
tool: the trace's bloons copied into the sim every tick) matches every tick: weapon phase/timer/target/shots, tower
RNG (Distraction rolls included), every shuriken and flash bomb (spawn point, path, pierce, target, death), the
flash bomb AoE centre/targets/damage/MultiLayerDamage, the Sabotage AoE status (15 s, x0.6 speed).

The fix pinned here: ``BloonSpawnedEvent`` (Sabotage Supply Lines' 15 s "new bloons are sabotaged" part) was not
implemented. ``CBloonSpawnedEventWeaponTask`` (FireAt @0x1003a00f4, HandleEvent @0x1003a0154, Process
@0x1003a0286) now lives ``Duration`` seconds and gives every bloon ``CBloonManager::Add`` spawns meanwhile its
StatusEffect, with the status time = the window's remaining time (``TimeRemaining`` @0x100396b94 +
``AllowTimeRemainingOverride``). No bloon was spawned during the trace's window, so the spawn handling is pinned by
the binary; the task's life (901 ticks, outliving the sale) is pinned by the trace.
"""

from __future__ import annotations

import pytest

TRACE = "btdb_20261017_030424_wattle_resorts_Sandbox_m1.btrace"
OX = 256.0
#: Ninja 615 (right field): position in the trace, purchase order 0/1..0/4 then 1/4, 2/4
NINJA_XY = (319.852294921875 - OX, 222.6522674560547)


@pytest.fixture(scope="module")
def sgd(game_data_root):
    from bloonsim.data.gamedata import load_game_data

    return load_game_data(game_data_root, "Sandbox", "ClassicRules")


def _match(gd, seq=(1, 1, 1, 1)):
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state

    cfg = MatchConfig(map_name="wattle_resorts", loadouts=(Loadout(("DartMonkey",)), Loadout(("NinjaMonkey",))),
                      mode="Sandbox", ruleset=gd.rules.ruleset, sandbox=True)
    tw = TowerSpec("NinjaMonkey", NINJA_XY[0], NINJA_XY[1], tuple(seq))
    ms = build_state(Scenario(config=cfg, round=0, time_into_round=0.0, natural_waves="none", trust_positions=True,
                              players=(PlayerSpec(0.0, 0.0, 100), PlayerSpec(0.0, 0.0, 100, towers=(tw,)))), gd)
    m = Match.from_state(ms, gd)
    return m, next(iter(ms.sides[1].towers.values()))


def _sabotage(m, gd):
    from bloonsim.match.actions import UseAbility

    tower = next(iter(m.state.sides[1].towers.values()))
    m.submit(1, [UseAbility(tower.id, 2)], at_tick=m.state.tick)
    m.step()
    ev = [t for t in m.state.sides[1].tasks.values() if getattr(t, "kind", "") == "bloon_spawned_event"]
    assert len(ev) == 1 and ev[0].alive
    return ev[0]


def _spawn(m, kind="Red"):
    from bloonsim.match.actions import SandboxSpawn

    side = m.state.sides[1]
    before = set(side.bloons.id[: side.bloons.n].tolist())
    m.submit(1, [SandboxSpawn(kind)], at_tick=m.state.tick)
    m.step()
    new = [int(b) for b in side.bloons.id[: side.bloons.n].tolist() if int(b) not in before]
    assert len(new) == 1
    return new[0]


def _sab_status(m, bid):
    from bloonsim.constants import STATUS_FLAGS

    return m.state.sides[1].bloons.statuses.get(bid, {}).get(STATUS_FLAGS["Sabotage"])


def test_new_bloons_get_sabotage_for_the_rest_of_the_window(sgd):
    """A bloon spawned 2 s into the ability gets Sabotage (x0.6) lasting the window's remaining ~13 s, not the
    JSON Duration -1 (permanent)."""
    m, _ = _match(sgd)
    ev = _sabotage(m, sgd)
    assert ev.remaining == pytest.approx(15.0)
    for _ in range(120):
        m.step()
    bid = _spawn(m, "Red")
    st = _sab_status(m, bid)
    assert st is not None and not st.permanent
    assert float(st.speed_scale) == pytest.approx(0.6)
    # set to the task's remaining time at the spawn; both counted down once since (BLOONS / TASKS of this tick)
    assert float(st.remaining) == pytest.approx(float(ev.remaining), abs=1e-5)
    assert 12.9 < float(st.remaining) < 13.0


def test_window_ends_after_duration_and_survives_the_sale(sgd):
    """The task outlives the tower's sale and ends 15 s after the ability (901 ticks with the float32 countdown,
    as in the trace); bloons spawned after that get nothing."""
    from bloonsim.match.actions import SellTower

    m, tower = _match(sgd)
    ev = _sabotage(m, sgd)
    m.submit(1, [SellTower(tower.id)], at_tick=m.state.tick)
    m.step()
    assert tower.id not in m.state.sides[1].towers and ev.alive
    bid = _spawn(m, "Blue")
    assert _sab_status(m, bid) is not None
    n = 2
    while ev.alive:
        m.step()
        n += 1
    assert n == 901
    bid = _spawn(m, "Red")
    assert _sab_status(m, bid) is None


@pytest.fixture(scope="module")
def spawn_task_life(game_data_root):
    """Ticks of the real BloonSpawnedEvent task of Ninja 615: (first frame, frame with the dead flag)."""
    path = game_data_root.parents[1] / "traces" / "validation" / TRACE
    if not path.is_file():
        pytest.skip(f"trace {TRACE} not found")
    from bloonsim.trace.reader import Trace

    tr = Trace.open(path)
    first = dead = None
    for fr in tr.frames(1):
        if fr.tick < 9740:
            continue
        cls = tr.classes
        ks = [k for k in fr.tasks if cls.get(k["vtable"], "").endswith("CBloonSpawnedEventWeaponTask")
              and k["owner_tower_id"] == 615]
        if ks and first is None:
            first = fr.tick
        if ks and ks[0]["dead"]:
            dead = fr.tick
            break
        if fr.tick > 10700:
            break
    return first, dead


def test_trace_spawn_event_task_life(sgd, spawn_task_life):
    """Real: the task appears in the ability frame (9746, LATE_ACTIONS) and is dead in 10647 (after the sale at
    9898). The sim's task ends in the same tick relative to the ability."""
    first, dead = spawn_task_life
    assert (first, dead) == (9746, 10647)
    m, tower = _match(sgd, seq=(1, 1, 1, 1, 0, 0))
    ev = _sabotage(m, sgd)
    n = 0
    while ev.alive:
        m.step()
        n += 1
    assert n == dead - first
