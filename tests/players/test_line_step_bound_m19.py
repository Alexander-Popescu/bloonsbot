"""[line-bound-m19] A line place step whose tower another rung bought binds to that tower (``_resolve_refs``).

E10 match 19 (``game_data/live_sessions/e10_match19_moab``, LOSS r12): the reaction policy's ``buy:plan:1`` placed
the line's Chipper (#534, t4709) and the scan's ``sell:492+plan:2`` the line's Ace (#1930, t8759); neither bound the
step's ref, so ``line:1:place:Bloonchipper`` placed a third Chipper at t5427 and ``line:2:place:MonkeyAce`` a third
Ace at t11021. An open place step now binds to an own tower of its type that no ref names.
"""

from __future__ import annotations

from types import SimpleNamespace

from bloonsim.players import scripted as S

CHIP = (110.01, 90.11)
ACE = (108.38, 223.1)


def _player(build) -> S.ScriptedPlayer:
    geom = S.FieldGeometry(routes=(), allows=lambda t, x, y: True, footprints={}, overlaps=lambda *a: False,
                           on_path=lambda x, y: False)
    k = S.GameKnowledge(tower_cost={}, upgrade_prices={}, tower_range={}, send_occupancy_s={}, bloon_rbe={},
                        geometry=geom)
    cfg = S.ScriptConfig(towers=("BananaFarm", "Bloonchipper", "MonkeyAce"), build=tuple(build))
    return S.ScriptedPlayer(cfg, knowledge=k)


def _obs(tick, *towers):
    return SimpleNamespace(tick=tick, my_board=SimpleNamespace(
        towers=tuple(SimpleNamespace(id=i, type_name=n, x=x, y=y) for i, n, x, y in towers)))


def _line():
    return [S.BuildStep(kind="place", tower="BananaFarm", ref="t0", position=(216.54, 298.42)),
            S.BuildStep(kind="place", tower="Bloonchipper", ref="t2", position=CHIP),
            S.BuildStep(kind="place", tower="MonkeyAce", ref="t3", position=ACE)]


def test_chipper_bought_by_another_rung_binds_the_step():
    pl = _player(_line())
    pl._refs["t0"] = 10
    pl._step_done[0] = True
    obs = _obs(4709, (10, "BananaFarm", 216.5, 298.4), (492, "Bloonchipper", 60.0, 150.0),
               (534, "Bloonchipper", 110.01, 90.11))
    pl._resolve_refs(obs)
    assert pl._refs["t2"] == 534  # the unnamed Chipper nearest the step's pro spot
    assert pl._step_done[1]
    assert "t3" not in pl._refs  # no Ace on the board: the Ace step stays open
    assert pl._next_step(obs) == 2
    assert any("step 1 ref t2 bound to tower 534 (Bloonchipper) placed outside the line" in n for n in pl.log)


def test_one_standing_chipper_binds_one_of_two_steps():
    build = _line()[:2] + [S.BuildStep(kind="place", tower="Bloonchipper", ref="t4", position=(50.0, 50.0))]
    pl = _player(build)
    obs = _obs(5427, (10, "BananaFarm", 216.5, 298.4), (534, "Bloonchipper", 110.0, 90.0))
    pl._resolve_refs(obs)
    assert pl._refs == {"t0": 10, "t2": 534}
    assert not pl._step_done[2]
    assert pl._next_step(obs) == 2


def test_pending_line_placement_is_not_bound():
    pl = _player(_line())
    act = SimpleNamespace(tower="Bloonchipper", x=CHIP[0], y=CHIP[1])
    pl._pending.append(S._Pending(action=act, tick=5400, kind="place", step=1, ref="t2"))
    obs = _obs(5427, (534, "Bloonchipper", 60.0, 150.0))
    pl._resolve_refs(obs)
    assert "t2" not in pl._refs
    assert not pl._step_done[1]
