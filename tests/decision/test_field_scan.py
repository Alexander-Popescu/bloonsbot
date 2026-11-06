"""[dec-defence] The field survival scan (``player.SearchPlayer._scan_step``, ``vulnfinder.scan_field`` /
``scan_fix``, behaviour block ``scan`` of ``pro.json``).

E10 match 4 (``game_data/live_sessions/e10_match4``, supermonkey, our loadout Farm / Bloonchipper / Ace + the
lottery's Ninja): round 25 started at t31236 and its natural bloons (no opponent send after t30261) took all 112 lives
at t32704-32716 while $8,300-9,700 sat in the bank. Every threat think of round 25 said "early-defence accept" or
"no fix": the threat thinks judge the opponent's sends against a no-rush baseline whose fork stops at the break
(tolerance 0 from round 22 + allowance), so the baseline saw 4-9 lives and never the round's 112; the fix table
(``fix_candidates`` 7, cheapest first) did not even hold the purchase that saves the board.

The scan forks our field to death or the end of the round's spawning (+ tail), never stopped at a break, every
decision; when the board dies it searches the purchases the cash pays now and buys the cheapest that holds, before
the eco floor, the line and eco. The positions are the trace's own states (the importer's fork base at the tick).
"""

from __future__ import annotations

import json

import pytest

from tests.conftest import game_data_path

pytestmark = pytest.mark.needs_game_data

ME = 0
#: the session data is git-ignored: the first repository root that has it (a worktree, then the main checkout)
M4 = game_data_path("live_sessions/e10_match4/traces/validation/btdb_20261104_163025_supermonkey_Arena_m1.btrace")
#: the round-25 start decision (t31381: 2.4 s into the round, 112 lives, $8,326) and the last decisions before the
#: leak (t32459: $9,720, the bloons 4 s from the exit)
EARLY, LATE = 31381, 32459
ACE = 230  # the Ace (2/2)
DEATH = 32716  # the real game over
#: the live behaviour without the kill side (no fork for sends: the replays stay short)
PRESET = "default,behaviour=pro,kill_finder=0,attack=0,counter_rush=0"
_CACHE: dict = {}


def _need_trace() -> None:
    if not M4.is_file():
        pytest.skip(f"{M4} not present (live session data is git-ignored)")


def _bases() -> dict:
    """{tick: (fork base, gd)} at EARLY and LATE, read once from the trace."""
    if "bases" in _CACHE:
        return _CACHE["bases"]
    from bloonsim.live.importer import Importer, LiveContext, snapshots_of
    from bloonsim.live.state import fork_base
    from bloonsim.trace import dataset as DS

    tc = DS.open_context(str(M4))
    imp = Importer(LiveContext.from_trace_context(tc))
    want, out = [EARLY, LATE], {}
    for s in snapshots_of(tc.trace.frames()):
        imp.update(s)
        if s.tick >= want[0]:
            out[want.pop(0)] = (fork_base(imp), imp.gd)
            if not want:
                break
    _CACHE["bases"] = out
    return out


def _upgrades(ms, gd) -> list:
    """Every next-tier upgrade of our towers (the scan table's upgrade rows), cheapest first."""
    from bloonsim.analysis.eco import step_cost
    from bloonsim.decision.search import DefenceCandidate
    from bloonsim.match.actions import UpgradeTower

    out = []
    for t in ms.sides[ME].towers.values():
        if t.kind != "tower":
            continue
        td = gd.towers[t.type_name]
        for path in (0, 1):
            p = [list(t.upgrade_seq).count(0), list(t.upgrade_seq).count(1)]
            p[path] += 1
            if p[path] > len(td.upgrade_prices[path]) or (p[0], p[1]) not in td.legal_combos:
                continue
            acts = (UpgradeTower(t.id, path),)
            out.append(DefenceCandidate(actions=acts, cost=float(step_cost(ms, ME, acts, gd)),
                                        label=f"up:{t.type_name[:6]}#{t.id}.{path}->{p[0]}{p[1]}"))
    return sorted(out, key=lambda c: (c.cost, c.label))


def _horizon(ms) -> int:
    """The scan's horizon at ``ms`` as the player computes it (round 25's spawn window left + 20 s, at most 60 s)."""
    left = float(ms.sides[ME].round.spawn_window) - (float(ms.time) - float(ms.round.round_started_at))
    return int(round(min(60.0, max(10.0, max(0.0, left) + 20.0)) * 60))


def _replay(tmp_path, preset, name):
    from bloonsim.live import run as R

    act = tmp_path / f"{name}.jsonl"
    code = R.main(["replay", str(M4), "--calib", "synthetic", "--fast", "--preset", preset, "--skip-ticks", "31250",
                   "--max-ticks", "400", "--actuation-log", str(act)], out=lambda s: None)
    assert code == 0
    return [json.loads(x) for x in act.read_text().splitlines() if x.strip()]


def test_match4_dry_chain_buys_defence_at_round_start(tmp_path):
    """The dry chain (planned clicks, synthetic layout) on the trace from t31250 for 400 ticks: with the scan the
    first decision of round 25 forecasts the death and the next one plans the Ace's upgrade, no eco send while it
    is out; without it (``b:scan.on=0``, the live run's rule) no defence purchase and the eco sends go on."""
    _need_trace()
    after = _replay(tmp_path, PRESET, "after")
    before = _replay(tmp_path, PRESET + ",b:scan.on=0", "before")
    up = [r for r in after if r["kind"] == "UpgradeTower"]
    assert up and f"tower_id={ACE}" in up[0]["action"], after
    assert int(up[0]["tick"]) <= 31250 + 180, up[0]  # within three decisions of the first scan
    assert not [r for r in after if r["kind"] == "SendBloons" and int(r["tick"]) <= int(up[0]["tick"])], after
    assert not [r for r in before if r["kind"] in ("UpgradeTower", "PlaceTower") and "tower_id=230" in r["action"]]
    assert [r for r in before if r["kind"] == "SendBloons"], before


def test_scan_need_outranks_and_survives_the_threat_verdicts(gd):
    """A scan need (source ``scan``): a threat think's need does not replace it, a "safe" report does not drop it,
    and it is field danger (the eco floor stands down)."""
    from bloonsim.decision.actions import FixNeed
    from bloonsim.decision.search import DefenceCandidate
    from bloonsim.match.actions import UpgradeTower
    from tests.decision.test_enact_reactions import Driver, _match

    d = Driver(gd, _match(gd))
    try:
        p = d.p
        obs = d.obs()
        now = int(obs.tick)
        mine = DefenceCandidate(actions=(UpgradeTower(1, 0),), cost=300.0, label="scan-buy")
        other = DefenceCandidate(actions=(UpgradeTower(1, 1),), cost=200.0, label="threat-buy")
        p._need = FixNeed(cand=mine, created=now, expires=now + 1200, needed_by=now, source="scan", plans=("field",))
        p._set_need(obs, other, now + 60, "threat", ("x",))
        assert p._need.cand.label == "scan-buy"
        assert any("deferred: the scan's scan-buy comes first" in o for o in p.orders)
        assert p._field_danger(obs)
        p._need.source = "threat"  # the rule before for a threat need: replaced
        p._set_need(obs, other, now + 60, "threat", ("x",))
        assert p._need.cand.label == "threat-buy"
    finally:
        d.close()


def test_scan_off_outside_the_pro_behaviour():
    """The block is the pro behaviour's only: default (champion 0) has no ``scan.on``."""
    from bloonsim.decision.behaviour import load_behaviour

    assert load_behaviour("pro").get("scan.on") is True
    assert load_behaviour("default").get("scan.on") is None
