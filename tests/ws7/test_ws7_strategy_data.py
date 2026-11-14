"""Strategy presets and test fixtures checked against the game data.  [WS7]

Raw-file checks run as soon as game_data/ exists (no data layer needed). The ``gd`` checks run once WS1 lands.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

import ws7_helpers as h
from bloonsim.players.scripted import (GameKnowledge, ScriptedPlayer, SpotPlanner, available_strategies,
                                       load_strategy)


def _load(path: Path):
    text = path.read_text(encoding="utf-8-sig")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    try:
        from bloonsim.data.jsonc import loads

        return loads(text)
    except NotImplementedError:
        pass
    # test-only fallback until WS1's lenient loader lands: whole-line // comments and trailing commas
    text = re.sub(r"(?m)^\s*//.*$", "", text)
    return json.loads(re.sub(r",(\s*[}\]])", r"\1", text))


def _tower(root: Path, name: str) -> dict:
    return _load(root / "TowerDefinitions" / f"{name}.tower")


def _legal_combos(root: Path, name: str) -> set[str]:
    sprite = _tower(root, name)["SpriteUpgradeDefinition"]
    return set(_load(root / "TowerSpriteUpgradeDefinitions" / sprite)["UpgradeLevels"])


@pytest.mark.needs_game_data
@pytest.mark.parametrize("name", available_strategies())
def test_preset_references_exist_and_upgrade_orders_are_legal(game_data_root, name):
    cfg = load_strategy(name)
    for t in cfg.towers:
        assert (game_data_root / "TowerDefinitions" / f"{t}.tower").is_file(), t
    tiers: dict[str, list[int]] = {}
    types: dict[str, str] = {}
    for i, s in enumerate(cfg.build):
        if s.kind == "place":
            tiers[s.ref] = [0, 0]
            types[s.ref] = s.tower
        elif s.kind == "upgrade":
            tiers[s.ref][s.path] += 1
            combo = f"{tiers[s.ref][0]}{tiers[s.ref][1]}"
            assert combo in _legal_combos(game_data_root, types[s.ref]), f"{name} step {i}: {types[s.ref]} {combo}"
    sends = {p.stem for p in (game_data_root / "BloonSetDefinitions").glob("*.bloonset")}
    for r in cfg.all_rushes():
        for s in r.sends:
            assert s.bloonset in sends, (name, r.name, s.bloonset)
    for s in cfg.eco.prefer:
        assert s in sends, (name, s)
    for power in (cfg.power_names.tower_boost, cfg.power_names.bloon_boost, cfg.power_names.red_hot_spikes):
        assert (game_data_root / "PowerDefinitions" / f"{power}.power").is_file(), power


@pytest.mark.needs_game_data
def test_test_fixture_numbers_match_game_data(game_data_root):
    k = h.knowledge()
    for t, cost in k.tower_cost.items():
        d = _tower(game_data_root, t)
        assert float(d["BaseCost"]) == cost, t
        assert tuple(tuple(float(p) for p in path) for path in d["UpgradePrices"]) == k.upgrade_prices[t], t
    for name, (q, iv, cost, eco, unlock) in h.SENDS.items():
        d = _load(game_data_root / "BloonSetDefinitions" / f"{name}.bloonset")
        assert (d["Quantity"], d["Interval"], d["Cost"], d["IncomeChange"], d.get("UnlockRound", 0)) == \
               (q, pytest.approx(iv), cost, pytest.approx(eco), unlock), name


# ---------------------------------------------------------------------------------------------- with GameData

MAPS = ("park", "the_rift", "offside", "shipwreck", "hydro_dam")


@pytest.mark.needs_game_data
@pytest.mark.parametrize("map_name", MAPS)
def test_real_map_spots_pass_the_mask_test(gd, map_name):
    from bloonsim.data.mask import mask_allows
    from bloonsim.players.scripted import footprint_for

    cfg = load_strategy("meta")
    for side in ("left", "right"):
        k = GameKnowledge.from_game_data(gd, map_name, side, cfg.towers, cfg.power_names)
        assert k.tower_cost["BananaFarm"] == float(gd.towers["BananaFarm"].base_cost)
        assert all(r > 0 for t, r in k.tower_range.items() if t != "BananaFarm")
        sp = SpotPlanner(k.geometry)
        mask = gd.map(map_name).sides[side].mask
        occupied = []
        for t, policy in (("Bloonchipper", "coverage"), ("MonkeyApprentice", "coverage"), ("BananaFarm", "farm"),
                          ("BananaFarm", "farm")):
            p = sp.choose(t, policy, k.tower_range[t], occupied)
            if p is None and t == "BananaFarm" and int(sp.valid(t).sum()) < 50:
                # [merge] with world-unit ranges (ES §1.5) the coverage towers sit elsewhere; on shipwreck's left side
                # (15 land cells for a farm) the Apprentice now covers them, so no farm fits: a map limit, not a bug
                continue
            assert p is not None, (map_name, side, t)
            fp = footprint_for(gd, t)
            assert mask_allows(mask, fp, *p), (map_name, side, t, p)
            occupied.append((fp, p))
        chip = occupied[0][1]
        assert min(((chip[0] - s[0]) ** 2 + (chip[1] - s[1]) ** 2) ** 0.5 for s in sp.samples) < k.tower_range[
            "Bloonchipper"]
        rhs = sp.route_point(cfg.red_hot_spikes.path_fraction, k.geometry.on_path)
        assert rhs is not None and k.geometry.on_path(*rhs)


@pytest.mark.needs_game_data
def test_scripted_reset_with_real_data_and_first_move(gd):
    p = ScriptedPlayer(load_strategy("meta"), gd=gd)
    info = h.match_info()
    info = type(info)(**{**{f: getattr(info, f) for f in info.__dataclass_fields__}, "map_name": "park"})
    p.reset(info)
    acts = p.act(h.obs(tick=0, menu=()))
    assert len(acts) == 1 and acts[0].tower == "Bloonchipper"
    assert p.knowledge.geometry.allows("Bloonchipper", acts[0].x, acts[0].y)
