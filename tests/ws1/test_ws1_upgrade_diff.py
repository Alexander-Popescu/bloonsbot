"""WS1: the committed incremental-vs-rebuild diff report is current and the rebuild port matches research."""

from __future__ import annotations

from pathlib import Path

import pytest

from bloonsim.data.upgrade_diff import build_report, evidence_rows

REPORT = Path(__file__).resolve().parents[2] / "docs" / "simulator" / "upgrade_diff_report.md"


@pytest.fixture(scope="module")
def report(gd):
    return build_report(gd)


def test_report_is_current(report):
    text, _ = report
    assert REPORT.is_file()
    assert REPORT.read_text(encoding="utf-8") == text, \
        "regenerate: python -m bloonsim.data.upgrade_diff --out docs/simulator/upgrade_diff_report.md"


@pytest.mark.conformance
def test_rebuild_port_matches_research_generators(report):
    _, s = report
    assert s.research_checked == 462 and s.research_mismatches == 0


def test_headline_counts(report):
    _, s = report
    assert (s.towers, s.combos, s.sequences) == (22, 462, 2002)
    assert 0 < s.combos_differing <= s.combos
    assert s.replay_combos_differing < s.combos_differing
    assert s.rebuild_natural_order_differing == 0


def test_evidence_rows(gd):
    rows = {label: vals for label, vals, _, _ in evidence_rows(gd)}
    # [RE-UPG] a fifth column: the CONFIRMED "binary" model
    assert rows["Bank 2/3 deposits, order 11222"] == [45, 63, 63, 63, 63]
    assert rows["Sub 1/2 Barbed Darts vs Airburst, order 221"][-1] == 1
    assert rows["Tack 4/1 RoF AoE range, Extra Range Tacks bought last (11112)"][-1] == 90
