"""Branch ``train-followups``: the decision side of the stage-3/4/5 follow-ups.

* ``plans.suffix`` (train-league's re-planned lines): a behaviour naming a plans directory makes ``SearchPlayer``'s
  Planner read its lines there (and builds the Planner on a preset with ``planner`` off); a copy of the packaged
  lines plays digest-equal to the packaged planner run, a copy with park's line changed plays the changed line;
  a missing directory is refused at construction.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _short_row() -> dict:
    rows = json.loads((FIXTURES / "actions_digests.json").read_text())
    return next(r for r in rows if r["p0"] == "search:default,defence=0")


def _copy_plans(dst: Path, change_park: bool = False) -> Path:
    from bloonsim.decision.lines import PLANS_DIR

    dst.mkdir(parents=True)
    for p in sorted(PLANS_DIR.glob("*.json")):
        d = json.loads(p.read_text(encoding="utf-8"))
        if change_park and p.stem == "park":
            d["name"] = "park_changed"
            d["build"][0]["tower"] = "MonkeyApprentice"  # the opening Bloonchipper becomes a wizard
        (dst / p.name).write_text(json.dumps(d, indent=1) + "\n", encoding="utf-8")
    return dst


def _play(gd, preset_text: str, overrides: dict, until_round: int = 4):
    from bloonsim.decision.arena import loadout_towers, make_player
    from bloonsim.decision.behaviour import behaviour_for
    from bloonsim.decision.config import preset
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players

    row = _short_row()
    scfg = preset(preset_text)
    p0 = SearchPlayer(scfg, gd=gd, behaviour=behaviour_for(scfg).with_params(overrides))
    p1 = make_player(row["p1"], gd)
    ps = [p0, p1]
    cfg = MatchConfig(map_name="park", seed=row["seed"], core="cpp_full",
                      loadouts=(Loadout(loadout_towers(ps[0])), Loadout(loadout_towers(ps[1]))))
    m = Match.new(cfg, gd)
    p0.bind_match(m, 0)
    slots = tuple(PlayerSlot(player=p, decision_period_ticks=6) for p in ps)
    start_players(m, slots)
    while m.result is None and m.state.round.current < until_round:
        drive(m, slots, 600)
    return m, p0


def test_no_suffix_builds_todays_planner():
    from bloonsim.decision.config import preset
    from bloonsim.decision.player import SearchPlayer

    assert SearchPlayer(preset("default")).line_planner is None
    p = SearchPlayer(preset("default,planner=1"))
    assert p.line_planner is not None and p.line_planner.plans_dir is None


def test_suffix_names_the_plans_dir_and_turns_the_planner_on(tmp_path):
    from bloonsim.decision.behaviour import load_behaviour
    from bloonsim.decision.config import preset
    from bloonsim.decision.lines import PLANS_DIR
    from bloonsim.decision.player import SearchPlayer

    d = _copy_plans(tmp_path / "plans_copy")
    b = load_behaviour("default").with_params({"plans.suffix": str(d)})
    p = SearchPlayer(preset("default"), behaviour=b)
    assert p.line_planner is not None and Path(p.line_planner.plans_dir) == d  # an absolute suffix as is
    rel = load_behaviour("default").with_params({"plans.suffix": "no_such_league_dir"})
    with pytest.raises(FileNotFoundError, match="no_such_league_dir"):
        SearchPlayer(preset("default"), behaviour=rel)
    assert not (PLANS_DIR / "no_such_league_dir").exists()


@pytest.mark.needs_game_data
def test_suffix_plays_the_lines_of_its_dir(gd, tmp_path):
    """Park to round 4 vs ``meta``: the packaged planner run (``planner=1``, no suffix), a suffix pointing at a copy
    of the packaged lines (on ``default``, planner off: the suffix turns it on) and a suffix pointing at a copy with
    park's opening step changed. The copy is digest-equal to the packaged run; the changed copy attaches the changed
    line and plays it (its first placement is the wizard)."""
    same = _copy_plans(tmp_path / "same")
    changed = _copy_plans(tmp_path / "changed", change_park=True)
    m0, p0 = _play(gd, "default,defence=0,planner=1", {})
    m1, p1 = _play(gd, "default,defence=0", {"plans.suffix": str(same)})
    m2, p2 = _play(gd, "default,defence=0", {"plans.suffix": str(changed)})
    assert p0.line_planner.source == p1.line_planner.source == p2.line_planner.source == "plan:park"
    assert p0._line.name == p1._line.name == "meta+park+g4" and p2._line.name == "park_changed"
    assert m1.digest() == m0.digest() and int(m1.tick) == int(m0.tick)
    assert list(p1.orders) == list(p0.orders)
    assert m2.digest() != m0.digest()

    def types(m):
        return sorted(t.type_name for t in m.observe(0).my_board.towers if getattr(t, "kind", "tower") == "tower")

    assert "Bloonchipper" in types(m0) and "Bloonchipper" not in types(m2), (types(m0), types(m2))
    assert types(m2).count("MonkeyApprentice") > types(m0).count("MonkeyApprentice")
