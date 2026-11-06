"""The candidate generator (``bloonsim/search/candidates.py``) on planted positions: the round-1 opening on an empty
board, then a round-6 board (a 2-0 farm and a Chipper at the opening's pro spots, $3,000) yields the hold, economy,
defence and attack kinds within the 5-15 cap, deterministically, and never a manual-aim tower."""

from __future__ import annotations

import bloonsim.fast
from bloonsim.search import opponent_api
from bloonsim.search import candidates as C

US = ("BananaFarm", "Bloonchipper", "MonkeyAce")
NATIVE = bloonsim.fast.lib is not None


def _ctx(gd, *, rnd: int, cash: float, towers=()) -> C.SearchContext:
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.observation import build_observation
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state

    cfg = MatchConfig(map_name="park", loadouts=(Loadout(US), Loadout(US)), seed=1)
    sc = Scenario(config=cfg, round=rnd, time_into_round=0.0,
                  players=(PlayerSpec(cash=cash, income=400.0, lives=150, towers=tuple(towers)),
                           PlayerSpec(cash=cash, income=400.0, lives=150)),
                  natural_waves="none")
    ms = build_state(sc, gd)
    obs = build_observation(ms, gd, 0, ms.config.visibility[0], ms.tick)
    return C.SearchContext.from_obs(obs, ms, gd, 0, seed=5)


def _belief():
    return opponent_api.Belief(opponent_api.load_types())


def _placed(c: C.Candidate) -> list:
    return [a for _o, a in c.actions if type(a).__name__ == "PlaceTower"]


def test_opening_then_planted_board_kinds(gd):
    from bloonsim.decision.loadouts import MANUAL_AIM_TOWERS
    from bloonsim.match.scenario import TowerSpec

    pri = C.Priors.load()
    c1 = _ctx(gd, rnd=1, cash=1200.0)
    first = C.generate(c1, _belief(), pri)
    assert first[0].id == "hold"
    farm = next(c for c in first if any(a.tower == "BananaFarm" for a in _placed(c)))
    assert farm.kind == "economy" and farm.choice == "farm.place"
    chip = next((c for c in first if any(a.tower == "Bloonchipper" for a in _placed(c))), None)
    assert chip is not None, [c.id for c in first]

    fa, ca = _placed(farm)[0], _placed(chip)[0]
    ctx = _ctx(gd, rnd=6, cash=3000.0, towers=(TowerSpec("BananaFarm", fa.x, fa.y, upgrade_seq=(0, 0)),
                                               TowerSpec("Bloonchipper", ca.x, ca.y)))
    cands = C.generate(ctx, _belief(), pri)
    kinds = C.counts(cands)
    assert cands[0].id == "hold"
    assert 5 <= len(cands) <= C.CAP, (kinds, ctx.notes)
    assert {"hold", "economy", "attack"} <= set(kinds), (kinds, ctx.notes)
    assert len({c.id for c in cands}) == len(cands)
    if NATIVE:  # the tier probes (path_chains -> upgrades_native) need bloonsim._cfull
        assert "defence" in kinds, (kinds, ctx.notes)
        chip_id = next(t for t, v in ctx.state.sides[0].towers.items() if v.type_name == "Bloonchipper")
        assert any(c.choice.startswith(f"tier:{chip_id}:") for c in cands), [c.id for c in cands]
    assert all(c.actions == tuple(sorted(c.actions, key=lambda x: x[0])) for c in cands)
    assert not any(a.tower in MANUAL_AIM_TOWERS for c in cands for a in _placed(c))
    # determinism: the same context gives the same ids and actions
    again = C.generate(_ctx(gd, rnd=6, cash=3000.0, towers=(TowerSpec("BananaFarm", fa.x, fa.y, upgrade_seq=(0, 0)),
                                                             TowerSpec("Bloonchipper", ca.x, ca.y))), _belief(), pri)
    assert [c.id for c in again] == [c.id for c in cands]
    assert [tuple(map(repr, c.actions)) for c in again] == [tuple(map(repr, c.actions)) for c in cands]


def test_economy_schedules_on_the_planted_board(gd):
    from bloonsim.match.scenario import TowerSpec

    pri = C.Priors.load()
    c1 = _ctx(gd, rnd=1, cash=1200.0)
    farm = next(c for c in C.generate(c1, _belief(), pri) if c.choice == "farm.place")
    fa = _placed(farm)[0]
    ctx = _ctx(gd, rnd=6, cash=3000.0, towers=(TowerSpec("BananaFarm", fa.x, fa.y, upgrade_seq=(0, 0)),))
    model, start = C.eco_model(ctx, pri)
    assert len(model.pays) == 6 and all(b > a for a, b in zip(model.pays, model.pays[1:]))
    scheds = C.economy_schedules(ctx, pri)
    assert 2 <= len(scheds) <= 3, (ctx.notes, ctx.cache.get("boss"))
    for s in scheds:
        assert s.kind == "economy" and s.choice.startswith("sched:") and s.checkpoints and s.actions
        assert s.cost > 0 and s.checkpoints[0] >= 0
    finals, stats = C.boss(model, start)
    assert finals and finals[0][1].steps, stats
    assert C.upper_bound(model, start, 0) >= finals[0][0] - 1e-6
    assert finals[0][0] > C.nothing_score(model, start, 0)
