"""[react-scan-first] The scan need's holding purchase fed to the reaction policy, and its issued copy tagged
``fix:scan`` with the need's deadline (stub player, no forks)."""

from __future__ import annotations

from types import SimpleNamespace as NS

from bloonsim.decision.player import SearchPlayer
from bloonsim.match.actions import PlaceTower, UpgradeTower


def _player(need, pol):
    return NS(reactions=pol, _need=need, _scan=None)


def test_feed_sets_and_clears_the_scan_hold():
    pol = NS(cfg=NS(sale_confirm=False, scan_gated=False), income=0.0, scan_hold_actions=(), scan_hold_deadline=None)
    acts = (UpgradeTower(44, 1), UpgradeTower(44, 1))
    need = NS(source="scan", cand=NS(actions=acts), needed_by=16800)
    p = _player(need, pol)
    SearchPlayer._farm_scan_feed(p, NS(me=NS(income=300.0)))
    assert pol.scan_hold_actions == acts and pol.scan_hold_deadline == 16800
    p._need = NS(source="threat", cand=NS(actions=acts), needed_by=17000)  # not the scan's: cleared
    SearchPlayer._farm_scan_feed(p, NS(me=NS(income=300.0)))
    assert pol.scan_hold_actions == () and pol.scan_hold_deadline is None


def test_issued_fix_tagged_fix_scan_with_the_deadline():
    hold = (UpgradeTower(44, 1), UpgradeTower(44, 1))
    pol = NS(issued_fix=hold, scan_hold_deadline=16800)
    p = NS(reactions=pol)
    rt = {"urgency": "urgent", "why": "react", "deadline_tick": 16900}
    react = [UpgradeTower(44, 1), UpgradeTower(44, 1), PlaceTower("Bloonchipper", 1.0, 2.0)]
    tags = SearchPlayer._react_tags(p, react, rt)
    assert [t["why"] for _, t in tags] == ["fix:scan", "fix:scan", "react"]
    assert tags[0][1]["deadline_tick"] == 16800 and tags[2][1] is rt
    pol.issued_fix = ()
    assert all(t is rt for _, t in SearchPlayer._react_tags(p, react, rt))
