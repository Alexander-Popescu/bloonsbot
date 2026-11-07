"""[archived 2026-11-07, last ran in bbeff39a] The Planner and ``prolines evaluate`` tests cut out of
``tests/decision/test_prolines.py`` with ``decision/planner.py`` and the evaluate section of ``prolines.py``
(``archive/eval_harness/bloonsim/decision/prolines_evaluate.py``). Revive: restore both modules (the evaluate section
back inside ``prolines.py``, so ``PL._main(["evaluate", ...], evaluate=...)`` and ``PL.pro_entries`` resolve) and put
these tests back into that file."""

from __future__ import annotations

import json  # noqa: F401  (the original module's imports)
from pathlib import Path  # noqa: F401

import pytest

from bloonsim.decision import prolines as PL
from bloonsim.decision.lines import ensure_steps_match, load_line
from tests.decision.test_prolines import KEY, LOADOUT, player_a, player_b, player_other, price


def test_planner_resolves_the_written_line(tmp_path):
    from bloonsim.decision.planner import Planner

    PL.write_lines(PL.build_all([player_a(), player_b()], price=price), tmp_path)
    p = Planner(pro_dir=str(tmp_path))
    line = p.line_for("park", LOADOUT)
    assert line.name == f"pro_park_{KEY}" and p.source == f"pro:park/{KEY}"
    pooled = p.line_for("the_rift", LOADOUT)
    assert pooled.name == f"pro__pool_{KEY}"


def test_planner_plays_an_opening_with_the_players_own_eco(tmp_path):
    """[pro-openings] The Planner replaces an opening's placeholder eco window by the player's own default eco
    (``lines.bot_line``); the build order is the opening's. A line that is not an opening keeps its own eco
    (``test_loadouts.test_planner_line_for_resolves_map_then_pool_then_fallback``). [B1 2026-11-05] Whatever base
    the player names, the eco is never a hand-built strategy's (``easy``'s differs from the bot's)."""
    from bloonsim.decision.lines import bot_line, strategy_line
    from bloonsim.decision.planner import Planner

    PL.write_lines(PL.build_all([player_a(), player_b()], price=price), tmp_path)
    stored = load_line(tmp_path / "park" / f"{KEY}.json")
    for fallback in ("none", "meta", "easy"):
        p = Planner(pro_dir=str(tmp_path), fallback=fallback)
        line = p.line_for("park", LOADOUT)
        assert line.eco == bot_line().eco and line.build == stored.build, fallback
        assert line.to_config().eco == bot_line().eco[0].policy
    assert strategy_line("easy").eco != bot_line().eco
    # no pro line for the loadout: no line prior, never the strategy's build
    other = ("DartMonkey", "TackTower", "BombTower")
    p = Planner(pro_dir=str(tmp_path), plans_dir=str(tmp_path / "none"), fallback="meta")
    line = p.line_for("park", other)
    assert p.source == "none" and line.build == () and line.towers == other


# ---------------------------------------------------------------------------------------------------- evaluate

def _write_pro(root):
    """Three pro lines under ``root``: park/KEY (2 members), mine/KEY (1 member), _pool/KEY (2 members)."""
    rows = [player_a(), player_b(), {**player_other(), "match_id": "m4", "map": "mine"}]
    return PL.write_lines(PL.build_all(rows, price=price), root)


def _fake_line_eval(m, *, held=True):
    from bloonsim.decision.planner import CheckpointResult, LineEval, TrajResult

    cps = tuple(CheckpointResult(round=r, tick=100 * r, lives=150, opp_cash=500.0, cash_bound=900.0, held=held or r < 8,
                                 worst="" if held else "10xPink|allout", worst_lost=0 if held else 40, worst_dead=False,
                                 worst_unresolved=False, tolerance=20, forks=12, fork_ticks=1000, evaluated=5,
                                 plans_total=5) for r in (4, 8))
    adv = TrajResult(kind="adversary", map_name=m, side=0, winner=None, reason=None, end_round=30, end_tick=9000,
                     lives=(150, 150), probes=(), checkpoints=cps, forks=24, fork_ticks=2000, wall_s=2.5)
    return LineEval(map_name=m, trajs=(adv,))


class FakeEvaluate:
    """An ``evaluate_lines`` stand-in: records the calls; a call containing a line named in ``fail`` raises
    ``PlanError`` (as the real one does for the whole call)."""

    def __init__(self, fail=()):
        self.fail = set(fail)
        self.calls = []

    def __call__(self, items, ecfg, *, workers=8, gd=None):
        from bloonsim.decision.planner import PlanError

        self.calls.append([(ln.name, m) for ln, m in items])
        for ln, m in items:
            if ln.name in self.fail:
                raise PlanError("native", f"adversary trajectory of {ln.name!r} on {m}: boom", "trace")
        return [_fake_line_eval(m) for _, m in items]


def _snap(root):
    return {p.relative_to(root).as_posix(): p.read_text() for p in sorted(root.rglob("*.json"))}


def test_evaluate_writes_eval_into_the_pro_lines(tmp_path, capsys):
    from bloonsim.decision.planner import EvalConfig, eval_config_from_dict

    root = tmp_path / "pro"
    _write_pro(root)
    before = {p: load_line(root / p) for p in _snap(root)}
    fake = FakeEvaluate()
    rep = tmp_path / "rep.md"
    assert PL._main(["evaluate", "--plans-dir", str(root), "--batch", "2", "--report", str(rep)], evaluate=fake) == 0
    # per-map lines first (path order), then the pool; batches of two; pool lines judged on park
    assert fake.calls == [[(f"pro_mine_{KEY}", "mine"), (f"pro_park_{KEY}", "park")], [(f"pro__pool_{KEY}", "park")]]
    out = capsys.readouterr().out
    assert "evaluated 2/3, wall" in out and "evaluated 3/3, wall" in out
    for rel, old in before.items():
        line = load_line(root / rel)
        assert line == old and ensure_steps_match(line.build, old.build)  # same line, only meta grew
        meta = line.meta
        assert meta["pro"] == old.meta["pro"]
        assert meta["eval"]["start"] == meta["eval"]["best"] and meta["eval"]["best"]["checkpoints"]
        assert all(c["complete"] is True for c in meta["eval"]["best"]["checkpoints"])
        assert eval_config_from_dict(meta["eval_config"]) == EvalConfig() and "no search" in meta["eval_note"]
        assert ("eval_map" in meta) == rel.startswith("_pool/")
    assert load_line(root / "_pool" / f"{KEY}.json").meta["eval_map"] == "park"
    md = rep.read_text()
    rows = [x for x in md.splitlines() if x.startswith("| ") and not x.startswith("| line")]
    assert len(rows) == 3 and rows[0].startswith(f"| mine/{KEY}.json | mine | 1 | 0.5 | 0 | 0 |  | ")
    assert any(r.startswith(f"| _pool/{KEY}.json | park | 2 | 1.25 |") for r in rows)


def test_evaluate_dry_writes_nothing(tmp_path, capsys):
    root = tmp_path / "pro"
    _write_pro(root)
    snap = _snap(root)
    fake = FakeEvaluate()
    rep = tmp_path / "rep.md"
    assert PL._main(["evaluate", "--plans-dir", str(root), "--dry", "--report", str(rep)], evaluate=fake) == 0
    assert _snap(root) == snap and not fake.calls and not rep.exists()
    out = capsys.readouterr().out
    assert "3 pro lines to evaluate" in out and f"park/{KEY}.json on park" in out and f"_pool/{KEY}.json on park" in out


def test_evaluate_selection_flags(tmp_path):
    root = tmp_path / "pro"
    _write_pro(root)
    sel, skipped = PL.pro_entries(root, min_members=2)
    assert [e.rel for e in sel] == [f"park/{KEY}.json", f"_pool/{KEY}.json"] and [e.rel for e in skipped] == \
           [f"mine/{KEY}.json"]
    fake = FakeEvaluate()
    assert PL._main(["evaluate", "--plans-dir", str(root), "--min-members", "2"], evaluate=fake) == 0
    assert [n for c in fake.calls for n, _ in c] == [f"pro_park_{KEY}", f"pro__pool_{KEY}"]
    assert "eval" not in load_line(root / "mine" / f"{KEY}.json").meta
    assert [e.rel for e in PL.pro_entries(root, maps=["mine"])[0]] == [f"mine/{KEY}.json", f"_pool/{KEY}.json"]
    assert [e.rel for e in PL.pro_entries(root, pool=False)[0]] == [f"mine/{KEY}.json", f"park/{KEY}.json"]
    assert [e.rel for e in PL.pro_entries(root, per_map=False, pool_map="the_rift")[0]] == [f"_pool/{KEY}.json"]
    assert PL.pro_entries(root, per_map=False, pool_map="the_rift")[0][0].map == "the_rift"
    fake = FakeEvaluate()
    assert PL._main(["evaluate", "--plans-dir", str(root), "--limit", "1", "--dry"], evaluate=fake) == 0
    assert PL._main(["evaluate", "--plans-dir", str(root), "--pool-only", "--pool-map", "the_rift"],
                    evaluate=fake) == 0
    assert fake.calls == [[(f"pro__pool_{KEY}", "the_rift")]]
    assert load_line(root / "_pool" / f"{KEY}.json").meta["eval_map"] == "the_rift"


def test_evaluate_failure_leaves_the_file_unchanged(tmp_path, capsys):
    root = tmp_path / "pro"
    _write_pro(root)
    snap = _snap(root)
    fake = FakeEvaluate(fail={f"pro_park_{KEY}"})
    rep = tmp_path / "rep.md"
    assert PL._main(["evaluate", "--plans-dir", str(root), "--report", str(rep)], evaluate=fake) == 1
    # the failing batch is re-run line by line: the other two lines are still written
    assert fake.calls[0] == [(f"pro_mine_{KEY}", "mine"), (f"pro_park_{KEY}", "park"), (f"pro__pool_{KEY}", "park")]
    assert len(fake.calls) == 4
    after = _snap(root)
    assert after[f"park/{KEY}.json"] == snap[f"park/{KEY}.json"]
    assert after[f"mine/{KEY}.json"] != snap[f"mine/{KEY}.json"] and "eval" in load_line(root / "mine" / f"{KEY}.json").meta
    row = next(x for x in rep.read_text().splitlines() if x.startswith(f"| park/{KEY}.json"))
    assert "failed: native: adversary trajectory of" in row and "boom" in row
    assert f"failed park/{KEY}.json: native:" in capsys.readouterr().out


def test_reevaluation_keeps_the_previous_evaluation(tmp_path):
    root = tmp_path / "pro"
    _write_pro(root)
    (e,) = [x for x in PL.pro_entries(root)[0] if x.rel == f"park/{KEY}.json"]
    PL.evaluate_pro_lines([e], evaluate=FakeEvaluate(), log=lambda s: None)
    (e2,) = [x for x in PL.pro_entries(root)[0] if x.rel == f"park/{KEY}.json"]
    PL.evaluate_pro_lines([e2], evaluate=lambda items, ecfg, **kw: [_fake_line_eval(m, held=False) for _, m in items],
                          log=lambda s: None)
    meta = load_line(e.path).meta
    assert meta["eval"]["best"]["broken"] == 1 and meta["previous"]["eval"]["best"]["broken"] == 0
    assert meta["previous"]["name"] == f"pro_park_{KEY}"


def test_written_pro_lines_pass_the_stored_lines_budget_gate(tmp_path, monkeypatch):
    """The real ``test_planner.test_stored_lines_record_the_default_budget[plans/pro]`` on a temp plans directory
    (``lines.PLANS_DIR`` -> ``<tmp>/plans``): it fails before ``evaluate`` (no ``meta.eval``) and passes after."""
    import importlib.util
    from pathlib import Path

    from bloonsim.decision import lines

    spec = importlib.util.spec_from_file_location("_tp_gate", Path(__file__).with_name("test_planner.py"))
    tp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tp)
    root = tmp_path / "plans" / "pro"
    _write_pro(root)
    monkeypatch.setattr(lines, "PLANS_DIR", tmp_path / "plans")
    assert [(m, p.relative_to(root).as_posix()) for m, p in tp.stored_lines("plans/pro")] == [
        ("park", f"_pool/{KEY}.json"), ("mine", f"mine/{KEY}.json"), ("park", f"park/{KEY}.json")]
    with pytest.raises(AssertionError, match="not evaluated"):
        tp.test_stored_lines_record_the_default_budget("plans/pro")
    assert PL._main(["evaluate", "--plans-dir", str(root), "--pool-map", "the_rift"], evaluate=FakeEvaluate()) == 0
    assert tp.stored_lines("plans/pro")[0][0] == "the_rift"  # the pool line judged on its recorded map
    tp.test_stored_lines_record_the_default_budget("plans/pro")
    # a non-default finder budget is refused by the gate
    assert PL._main(["evaluate", "--plans-dir", str(root), "--vuln-forks", "32"], evaluate=FakeEvaluate()) == 0
    with pytest.raises(AssertionError):
        tp.test_stored_lines_record_the_default_budget("plans/pro")
