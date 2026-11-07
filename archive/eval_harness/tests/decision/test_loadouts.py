"""[archived 2026-11-07, last ran in bbeff39a] The line-Planner tests cut out of ``tests/decision/test_loadouts.py``
with ``decision/planner.py`` and ``loadouts.follow`` (``archive/eval_harness/bloonsim/decision/loadouts_follow.py``).
Revive: append them back to that file (``from bloonsim.decision.planner import Planner``; ``L.follow``)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from bloonsim.decision import loadouts as L
from bloonsim.decision.lines import bot_line, save_line, strategy_line
from bloonsim.decision.planner import Planner

META = ("Bloonchipper", "BananaFarm", "MonkeyApprentice")


def test_planner_line_for_resolves_map_then_pool_then_fallback(tmp_path):
    towers = ("GlueGunner", "BananaFarm", "NinjaMonkey")
    key = L.loadout_key(towers)
    meta = strategy_line("meta", rushes=False)
    pro_line = L.retarget_line(meta, tuple(sorted(towers)))
    plans = tmp_path / "plans"
    save_line(meta.with_(name="searched_park", map_name="park"), plans / "park.json")
    # 1. the (map, loadout) line
    save_line(pro_line.with_(name="pro_park"), plans / "pro" / "park" / f"{key}.json")
    save_line(pro_line.with_(name="pro_pool"), plans / "pro" / "_pool" / f"{key}.json")
    p = Planner(plans_dir=str(plans), pro_dir=str(plans / "pro"))
    assert p.line_for("park", towers).name == "pro_park" and p.source == f"pro:park/{key}"
    # 2. the pooled loadout line on a map without its own
    assert p.line_for("the_rift", towers).name == "pro_pool" and p.source == f"pro:_pool/{key}"
    # 3. no pro line for the loadout: [B1] no line prior (no build step), never a strategy's line
    other = ("DartMonkey", "BananaFarm", "TackTower")
    line = p.line_for("park", other)
    assert p.source == "none" and line.towers == other and line.build == () and line.meta == {"no_line": True}
    assert line.eco == bot_line().eco
    # the stored searched line stays the line of its own loadout
    assert p.line_for("park", META).name == "searched_park" and p.source == "plan:park"
    none = p.line_for("the_rift", META)
    assert none.name == "no_line" and none.build == () and p.source == "none"
    for fallback in ("meta", "easy"):  # the player's base name selects no line
        q = Planner(plans_dir=str(plans), pro_dir=str(plans / "pro"), fallback=fallback)
        assert q.line_for("the_rift", META) == none and q.source == "none"
        assert q.line_for("offside").name == "no_line" and q.source == "none"
    # no towers: today's Planner exactly
    assert p.line_for("park").name == "searched_park" and p.source == "plan:park"
    # a pro file whose line brings another loadout is refused
    save_line(pro_line, plans / "pro" / "offside" / f"{L.loadout_key(other)}.json")
    with pytest.raises(ValueError, match="brings"):
        p.line_for("offside", other)


def test_planner_attach_follows_the_towers_it_was_given(tmp_path):
    class _P:
        def __init__(self):
            self.cfg = SimpleNamespace(towers=META)
            self.line = None

        def set_line(self, line):
            self.line = line
            self.cfg = line.to_config()

    p = Planner(plans_dir=str(tmp_path), pro_dir=str(tmp_path / "pro"))
    pl = _P()
    assert p.attach(pl, "park").towers == META and p.towers is None  # no towers: the line's own loadout
    towers = ("NinjaMonkey", "BananaFarm", "GlueGunner")
    p.towers = towers
    assert p.attach(pl, "park").towers == towers and pl.cfg.towers == towers and not pl.cfg.build
    assert p.changes == ["line no_line (none)"]


def test_follow_gives_a_decision_player_a_planner_even_when_its_base_brings_the_loadout():
    """[B1 2026-11-05] A decision player always follows (its base config carries no build; the pro line does), as
    the live loop since da12aa7; a player without a line whose config brings the loadout is left alone."""
    plain = SimpleNamespace(line_planner=None, cfg=SimpleNamespace(towers=META), set_line=lambda line: None,
                            scfg=SimpleNamespace(base="none"))
    assert L.follow(plain, ("MonkeyApprentice", "Bloonchipper", "BananaFarm")) is True
    assert isinstance(plain.line_planner, Planner) and plain.line_planner.fallback == "none"
    assert L.follow(plain, ("NinjaMonkey", "BananaFarm", "GlueGunner")) is True
    assert plain.line_planner.towers == ("NinjaMonkey", "BananaFarm", "GlueGunner")
    assert L.follow(SimpleNamespace(cfg=SimpleNamespace(towers=META)), tuple(reversed(META))) is False
    with pytest.raises(ValueError, match="plays no line"):
        L.follow(SimpleNamespace(cfg=SimpleNamespace(towers=META)), ("NinjaMonkey", "BananaFarm", "GlueGunner"))
