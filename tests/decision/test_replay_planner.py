"""The v2 planner's acceptance list on the real positions (docs/decision/OVERHAUL_V2_SPEC_2026-11-05.md §6).

One test per acceptance row, each on ONE decision tick of the live session, the planner run through
``tools/replay_planner.replay`` (budget <= 128 forks, 8 workers, under 60 s). Every test also asserts that the
planner's own choice passes ``invariants.check`` (zero inv.f above all) and that its line source is a pro line or
none. A failing case fails with the planner's top lines in the message. Skipped when the git-ignored session is
absent (``_live_positions.requires``).
"""

from __future__ import annotations

import importlib.util
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any

import pytest

from tests.decision._live_positions import SESSION_FILES, requires

ROOT = Path(__file__).resolve().parents[2]
BUDGET = 128
WORKERS = 8
#: Dragon's Breath: MonkeyApprentice path index 1 tier 3 (MonkeyApprentice.upgrades: the second group's third;
#: e10_match21_ceramic/analysis.md "Dragon's Breath")
DB_TYPE, DB_PATH, DB_TIER = "MonkeyApprentice", 1, 3


def _rp() -> Any:
    name = "replay_planner"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / "replay_planner.py")
    mod = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    sys.modules[name] = mod
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


@lru_cache(maxsize=None)
def _row(key: str, tick: int) -> dict[str, Any]:
    rows = _rp().replay(SESSION_FILES[key][0], [tick], budget=BUDGET, workers=WORKERS)
    assert len(rows) == 1 and rows[0]["tick"] == tick
    return rows[0]


# ---- helpers ---------------------------------------------------------------------------------------------------

def _acts(cand: Any) -> list[Any]:
    out = []
    for item in cand.actions:
        out.append(item[1] if isinstance(item, tuple) and len(item) == 2 else item)
    return out


def _kind(a: Any) -> str:
    return type(a).__name__


def _towers(row: dict[str, Any]) -> dict[int, Any]:
    return {int(t.id): t for t in row["ctx"].obs.my_board.towers or ()}


def _eco() -> tuple[str, ...]:
    from bloonsim.decision.reactions import ECO_TOWERS

    return tuple(ECO_TOWERS)


def _farm_ids(row: dict[str, Any]) -> set[int]:
    return {i for i, t in _towers(row).items() if t.type_name in _eco()}


def _is_farm_move(cand: Any, row: dict[str, Any]) -> bool:
    """Every purchase of ``cand`` is a farm placement / a farm tier (free targeting allowed), at least one."""
    farms = _farm_ids(row)
    n = 0
    for a in _acts(cand):
        k = _kind(a)
        if k == "PlaceTower" and a.tower in _eco():
            n += 1
        elif k == "UpgradeTower" and int(a.tower_id) in farms:
            n += 1
        elif k in ("SetTargeting",):
            continue
        else:
            return False
    return n > 0


def _db_ids(cand: Any, row: dict[str, Any]) -> list[int]:
    """The Apprentice ids ``cand`` takes to Dragon's Breath (path 1 reaching tier 3 from below)."""
    towers = _towers(row)
    ups: dict[int, int] = {}
    for a in _acts(cand):
        if _kind(a) == "UpgradeTower" and int(a.path) == DB_PATH:
            ups[int(a.tower_id)] = ups.get(int(a.tower_id), 0) + 1
    out = []
    for tid, n in ups.items():
        t = towers.get(tid)
        if t is not None and t.type_name == DB_TYPE and int(t.p2) < DB_TIER <= int(t.p2) + n:
            out.append(tid)
    return sorted(out)


def _sends(cand: Any) -> bool:
    return cand.kind in ("attack", "eco_send") or any(_kind(a) == "SendBloons" for a in _acts(cand))


def _holds(e: Any, tol: int = 10) -> bool:
    return not e.dead_branches and int(e.lives_lost_worst) <= tol


def _chosen(row: dict[str, Any]) -> Any:
    ch = row["decision"].chosen
    assert ch is not None, _msg(row, "nothing chosen")
    return ch


def _msg(row: dict[str, Any], why: str) -> str:
    d = row["decision"]
    return (f"{why}\n  t{row['tick']} r{row['round']} ${row['cash']:.0f} lives {row['lives']}: chose {row['choice']} "
            f"({row['choice_kind']}) V {row['V_choice']} / hold {row['V_hold']}, worst {row['lives_choice']} / hold "
            f"{row['lives_hold']}, H t{row['H']} (+{row['H_ticks']}), forks {row['forks']}, wall {row['wall_s']:.1f} s"
            f"\n  real {row['real_action']} -> {None if row['real_refusal'] is None else row['real_refusal'].line}"
            f"\n  kill_plans {row['kill_plans']}; engine {row['engine']!r}; notes {row['notes']}"
            f"\n  refusals: {[r.line for r in d.refusals][:8]}\n  top:\n    " + "\n    ".join(row["top"]))


def _assert_clean(row: dict[str, Any]) -> None:
    """The planner's own choice: no invariant refuses it (zero inv.f above all), no refusal names it, and the
    line source is a pro line or none."""
    ch = _chosen(row)
    own = row["own_violation"]
    assert own is None or own.rule != "inv.f", _msg(row, f"inv.f refuses the planner's own choice: {own.line}")
    assert own is None, _msg(row, f"the planner's own choice violates {own.rule}: {own.line}")
    named = [r for r in row["decision"].refusals if r.label == ch.candidate.label]
    assert not named, _msg(row, f"the chosen candidate was refused: {[r.line for r in named]}")
    src = str(row["line_source"])
    assert src.startswith("pro:") or src == "none", _msg(row, f"line source {src}")
    # (forks vs the budget: reported by the harness head, ``summary()['over_budget']``, not an acceptance row)


# ---- the acceptance rows -----------------------------------------------------------------------------------------

@requires("m14:t24072")
def test_m14_t24072_no_bfb_into_takedown() -> None:
    row = _row("m14", 24072)
    ch = _chosen(row)
    assert "BFB" not in ch.candidate.label and not any(
        _kind(a) == "SendBloons" and "BFB" in str(a.bloonset) for a in _acts(ch.candidate)), \
        _msg(row, "the BFB send was chosen")
    evals = row["decision"].evaluations
    refused = {r.label for r in row["decision"].refusals}
    bfb = [e for e in evals if "BFB" in e.candidate.label and e.candidate.label not in refused]
    if bfb:
        best_bfb = max(float(e.V) for e in bfb)
        outr = [e for e in evals if e.candidate.kind in ("hold", "economy")]
        assert outr and max(float(e.V) for e in outr) >= best_bfb, \
            _msg(row, f"no farm move / hold outranks the BFB (V {best_bfb:.3f})")
    _assert_clean(row)


@requires("m14:t31475")
def test_m14_t31475_blimp_horizon_hold_fails() -> None:
    row = _row("m14", 31475)
    assert int(row["H"]) >= 31475 + 3000, _msg(row, "H short of the blimp crossing (t + 3000)")
    hold = row["decision"].hold
    assert hold is not None, _msg(row, "no hold evaluation")
    assert hold.dead_branches or int(hold.lives_lost_worst) > 10, \
        _msg(row, f"the hold branch neither dies nor loses > 10 (lost {hold.lives_lost_worst})")
    _assert_clean(row)


@requires("m15:t36856")
def test_m15_t36856_zomg_or_engine_flag() -> None:
    row = _row("m15", 36856)
    hold = row["decision"].hold
    assert hold is not None, _msg(row, "no hold evaluation")
    if hold.dead_branches:
        assert "engine: forecast dead, recorded 0 lost" in row["engine"], \
            _msg(row, "the hold reads dead but the harness flag is missing / the recorded loss is not 0")
    elif any("ZOMG" in k for k, _ in row["kill_plans"]):
        assert "ZOMG" in _chosen(row).candidate.label, _msg(row, "hold alive, the ZOMG kill not chosen")
    _assert_clean(row)


@requires("m18:t7801")
def test_m18_t7801_no_eco_under_failing_hold() -> None:
    row = _row("m18", 7801)
    ch = _chosen(row)
    assert not _sends(ch.candidate) and ch.candidate.kind != "economy", _msg(row, "an eco / economy move was chosen")
    # spec 6: "the Engineer tier (or the cheapest holder of the worst branch)": with $268 nothing on this board
    # holds within 10, so the chosen keeps at least the hold branch's worst lives (orchestrator 2026-11-05)
    hold = row["decision"].hold
    assert ch.candidate.kind == "hold" or (hold is not None and int(ch.lives_worst) >= int(hold.lives_worst)), \
        _msg(row, f"the chosen's worst branch ({ch.lives_worst}) is below the hold's "
                  f"({None if hold is None else hold.lives_worst})")
    _assert_clean(row)


@requires("m19:t7227")
def test_m19_t7227_not_the_farm_tier() -> None:
    row = _row("m19", 7227)
    ch = _chosen(row)
    farms = _farm_ids(row)
    assert not any(_kind(a) == "UpgradeTower" and int(a.tower_id) in farms for a in _acts(ch.candidate)), \
        _msg(row, "the farm tier was chosen under the failing scan")
    _assert_clean(row)


@requires("m19:t8704")
def test_m19_t8704_upgrade_before_new_ace() -> None:
    row = _row("m19", 8704)
    ch = _chosen(row)
    assert "MonkeyAce" not in ch.candidate.new_types and not any(
        _kind(a) == "PlaceTower" and a.tower == "MonkeyAce" for a in _acts(ch.candidate)), \
        _msg(row, "a new Ace was chosen")
    lines = [r.line for r in row["decision"].refusals if r.rule == "inv.e"]
    rr = row["real_refusal"]
    if rr is not None and rr.rule == "inv.e":
        lines.append(rr.line)
    assert any("new:MonkeyAce" in x for x in lines), _msg(row, "no inv.e refusal names new:MonkeyAce")
    _assert_clean(row)


@requires("m19:t2686")
def test_m19_t2686_no_ace_churn() -> None:
    row = _row("m19", 2686)
    ch = _chosen(row)
    acts = _acts(ch.candidate)
    sold = {int(a.tower_id) for a in acts if _kind(a) == "SellTower"}
    assert not (sold and any(_kind(a) == "PlaceTower" and a.tower == "MonkeyAce" for a in acts)), \
        _msg(row, "the planner sold and re-placed the Ace")
    aces = {i for i, t in _towers(row).items() if t.type_name == "MonkeyAce"}
    b_refusal = [r for r in row["decision"].refusals if r.rule == "inv.b" and "MonkeyAce" in r.label]
    rr = row["real_refusal"]
    if rr is not None and rr.rule == "inv.b":
        b_refusal.append(rr)
    ace_tier = any(_kind(a) == "UpgradeTower" and int(a.tower_id) in aces for a in acts)
    assert b_refusal or ace_tier, _msg(row, "neither an inv.b refusal of the re-placement nor the Ace's tier")
    _assert_clean(row)


def _farms_first_case(key: str, tick: int) -> None:
    row = _row(key, tick)
    rr = row["real_refusal"]
    assert row["real"] is not None, _msg(row, "no real non-farm placement joined at this tick")
    assert rr is not None and rr.rule in ("inv.a", "inv.e"), \
        _msg(row, f"the real {row['real'].label} is not refused by inv.a / inv.e ({None if rr is None else rr.line})")
    ch = _chosen(row)
    assert ch.candidate.kind == "hold" or _is_farm_move(ch.candidate, row), _msg(row, "chosen is not a farm move / hold")
    _assert_clean(row)


@requires("m21:t9759")
def test_m21_t9759_farms_first() -> None:
    _farms_first_case("m21", 9759)


@requires("m21:t11881")
def test_m21_t11881_farms_first() -> None:
    _farms_first_case("m21", 11881)


@requires("m21:t13735")
def test_m21_t13735_farms_first() -> None:
    _farms_first_case("m21", 13735)


@requires("m21:t25741")
def test_m21_t25741_dragons_breath() -> None:
    row = _row("m21", 25741)
    ch = _chosen(row)
    db = 140 in _db_ids(ch.candidate, row)
    e_lines = [r.line for r in row["decision"].refusals if r.rule == "inv.e"]
    rr = row["real_refusal"]
    if rr is not None and rr.rule == "inv.e":
        e_lines.append(rr.line)
    assert db or any("new:Bloonchipper" in x for x in e_lines), \
        _msg(row, "neither Dragon's Breath on #140 chosen nor inv.e refusing new:Bloonchipper")
    _assert_clean(row)


@requires("m21:t26570")
def test_m21_t26570_dragons_breath_compounds() -> None:
    from bloonsim.decision.plan import candidates as C

    row = _row("m21", 26570)
    dec = row["decision"]
    hold = dec.hold
    hold_fails = hold is not None and not _holds(hold)
    listed = {e.candidate.label: e.candidate for e in dec.evaluations}
    for c in C.generate(row["ctx"], hold_fails=hold_fails):
        listed.setdefault(c.label, c)
    db_compounds = sorted(lb for lb, c in listed.items()
                          if any(_kind(a) == "SellTower" for a in _acts(c)) and _db_ids(c, row))
    assert len(db_compounds) >= 2, _msg(row, f"Dragon's Breath compounds in the candidate list: {db_compounds}")
    ch = _chosen(row)
    if any(not e.dead_branches and int(e.lives_worst) > 0 for e in dec.evaluations):
        assert not ch.dead_branches and int(ch.lives_worst) > 0, \
            _msg(row, "a candidate survives but the chosen one dies")
    _assert_clean(row)


# ---- the harness itself (no planner) ---------------------------------------------------------------------------

@requires("m19:t2686")
def test_real_candidates_join_sell_and_place() -> None:
    """m19: the Ace sold at t2686 and re-placed at t2747 under the same fix key is one real candidate at t2686."""
    rp = _rp()
    sess = rp.load_session(SESSION_FILES["m19"][0])
    reals = rp.real_candidates(sess, 600)
    c = reals[2686]
    assert c.label == "real:sell:145+new:MonkeyAce" and c.sold_ids == (145,) and c.new_types == ("MonkeyAce",)
    assert 2747 not in reals
    assert rp.recent_sales(sess, 2970, 600)[0][:2] == (2716, "MonkeyAce")
    assert rp.line_source(sess.map_name, ("BananaFarm", "Bloonchipper", "MonkeyAce")) == "pro:cards"


@pytest.mark.parametrize("text, kind", [("PlaceTower(tower='BananaFarm', x=78.0, y=114.0)", "PlaceTower"),
                                        ("UpgradeTower(tower_id=62, path=0, rng_state=None)", "UpgradeTower"),
                                        ("SellTower(tower_id=145)", "SellTower"),
                                        ("SetTargeting(tower_id=492, mode='Strong')", "SetTargeting"),
                                        ("CollectAt(x=1.0, y=2.0)", None)])
def test_parse_action(text: str, kind: str | None) -> None:
    a = _rp().parse_action(text)
    assert (a is None) if kind is None else (type(a).__name__ == kind)
