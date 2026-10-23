"""``CounterTable.merge`` (branch ``train-league``; G4 stages-4/5 plan §3.3 replan step 2): two planted tables,
hand-checked: the newer row wins a shared key when its ``n`` is at least the base row's, else the base row stays;
keys of one table only are kept; the kept row's alternatives gain the other row's fix (deduplicated, cut to 3);
``keep`` / ``replace`` policies; the merged dict loads back and writes deterministically."""

from __future__ import annotations

import pytest

from bloonsim.decision.counters import CounterTable, cover_fix, write_table


def _row(family, rnd, pf, n, label, cost, frac=1.0, alts=()):
    return {"family": family, "round": rnd, "plan_family": pf, "n": n,
            "fix": {"label": label, "kind": label.split(":")[0], "cost": cost, "actions": []},
            "held_frac": frac, "lives_lost_max": 0, "leak_margin_ticks": None,
            "alternatives": [{"label": a, "cost": c, "held_frac": f} for a, c, f in alts], "flagged": frac < 1.0}


def _table(name, rows, families=()):
    return CounterTable.from_dict({"schema": 1, "name": name, "built": {"positions": 10, "plan_families": list(families)},
                                   "rows": rows}, hash=f"h_{name}")


F = "Bloonchipper:20,F1-2"


@pytest.fixture
def tables():
    base = _table("v1", [
        _row(F, 18, "ZebraGroup|spaced", 6, "up:Bloonchipper:20.0", 450.0, alts=[("new:Bloonchipper", 600.0, 1.0)]),
        _row(F, 20, "MOAB|allout", 8, "up2:Bloonchipper:20.1", 900.0),
        _row(F, 22, "BFB|allout", 4, "sell_up", 0.0),
    ], families=["ZebraGroup|spaced", "MOAB|allout", "BFB|allout"])
    new = _table("league_g1", [
        _row(F, 18, "ZebraGroup|spaced", 6, "up2:Bloonchipper:20.0", 1100.0,
             alts=[("up:Bloonchipper:20.0", 450.0, 0.5), ("new:Ninja", 500.0, 0.5)]),  # n equal: the new row wins
        _row(F, 20, "MOAB|allout", 3, "new:Ninja", 500.0),  # n 3 < 8: the base row stays
        _row(F, 25, "ZOMG|allout", 2, "new:Ninja", 500.0, frac=0.5),  # new key
    ], families=["ZebraGroup|spaced", "MOAB|allout", "ZOMG|allout"])
    return base, new


def test_merge_newer_wins_on_n_and_keeps_both_sides(tables):
    base, new = tables
    d = CounterTable.merge(base, new, name="lg1")
    t = CounterTable.from_dict(d)
    assert [(r.round, r.plan_family) for r in t.rows] == [(18, "ZebraGroup|spaced"), (20, "MOAB|allout"),
                                                         (22, "BFB|allout"), (25, "ZOMG|allout")]
    r18 = t.lookup(F, 18, "ZebraGroup|spaced")
    assert r18.label == "up2:Bloonchipper:20.0" and r18.cost == 1100.0  # n_new 6 >= n_base 6
    # its own alternatives first; the base row's fix is already named; the base's alternative appended; cut to 3
    assert [a["label"] for a in r18.alternatives] == ["up:Bloonchipper:20.0", "new:Ninja", "new:Bloonchipper"]
    r20 = t.lookup(F, 20, "MOAB|allout")
    assert r20.label == "up2:Bloonchipper:20.1" and r20.n == 8  # n_new 3 < 8: kept
    assert [a["label"] for a in r20.alternatives] == ["new:Ninja"]  # the newer sample's fix stays visible
    assert t.lookup(F, 22, "BFB|allout").label == "sell_up"  # base only
    assert t.lookup(F, 25, "ZOMG|allout").flagged  # new only
    m = d["built"]["merge"]
    assert (m["kept"], m["replaced"], m["added"], m["base_only"]) == (1, 1, 1, 1)
    assert m["base"] == {"name": "v1", "hash": "h_v1"} and m["new"] == {"name": "league_g1", "hash": "h_league_g1"}
    assert d["built"]["plan_families"] == ["BFB|allout", "MOAB|allout", "ZOMG|allout", "ZebraGroup|spaced"]
    assert d["name"] == "lg1" and d["built"]["positions"] == 20
    # the appended alternative keeps its held_frac 1 (it held every position of the newer sample), so cover_fix
    # sees it: the cheaper fix of the smaller sample covers the cell too
    assert cover_fix([r20]) == ("new:Ninja", 500.0)


def test_merge_policies_and_no_base(tables, tmp_path):
    base, new = tables
    keep = CounterTable.from_dict(CounterTable.merge(base, new, name="k", policy="keep"))
    assert keep.lookup(F, 18, "ZebraGroup|spaced").label == "up:Bloonchipper:20.0"
    rep = CounterTable.from_dict(CounterTable.merge(base, new, name="r", policy="replace"))
    assert rep.lookup(F, 20, "MOAB|allout").label == "new:Ninja"
    alone = CounterTable.merge(None, new, name="lg1")
    assert [r["fix"]["label"] for r in alone["rows"]] == [r.label for r in new.rows]
    assert alone["built"]["merge"]["base"] is None and alone["built"]["merge"]["added"] == 3
    with pytest.raises(ValueError, match="policy"):
        CounterTable.merge(base, new, name="x", policy="newest")
    # deterministic bytes, loads back
    a = write_table(CounterTable.merge(base, new, name="lg1"), tmp_path / "a.json.gz")
    b = write_table(CounterTable.merge(base, new, name="lg1"), tmp_path / "b.json.gz")
    assert a == b
    assert CounterTable.load(str(tmp_path / "a.json.gz")).lookup(F, 25, "ZOMG|allout") is not None
