"""The lab table store (bloonsim/lab/store.py): immutable copy-on-write snapshots, the common-field contract,
top(n) ranking for the decision record and the tables/1 JSON round trip. No game data needed."""

from __future__ import annotations

import json
import threading

import pytest

from bloonsim.lab.store import SCHEMA, Row, TableError, TableSet, TableStore


def _row(key, tick=100, rank=None, **kw):
    r = {"key": key, "base_tick": tick, "kind": "rush", "confidence": {"branches": 5, "bins": 40, "stale": 0}}
    if rank is not None:
        r["rank"] = rank
    r.update(kw)
    return r


def _eco(side, cash):
    from bloonsim.economy.eco_table import SCHEMA as ECO_SCHEMA, EcoRow

    return EcoRow(schema=ECO_SCHEMA, side=side, tick=100, round=10, cash=float(cash), cash_is_estimate=bool(side),
                  cash_interval=(cash - 50.0, cash + 50.0), income=400.0, income_multiplier=1.0, ticks_to_payout=120,
                  horizons=("+1", "+2", "+3", "end"), horizon_ticks=(120, 480, 840, 9000),
                  horizon_rounds=(11, 12, 13, 30), farms=(), banks=(), defence=(), bank_balance=0.0,
                  sellable_eco=0.0, sellable_defence=250.0, eco_sell_order=(), liquid_l0=float(cash),
                  liquid_l1=float(cash), liquid_l1_banks=float(cash), liquid_l2=(float(cash) + 250.0,),
                  e_hold=(1.0, 2.0, 3.0, 4.0), e_hold_lo=(1.0, 2.0, 3.0, 4.0), e_hold_hi=(1.0, 2.0, 3.0, 4.0))


def test_publish_is_copy_on_write_and_snapshots_are_immutable():
    st = TableStore()
    s0 = st.latest()
    assert s0.version == 0 and s0.rush == () and s0.eco == (None, None)

    s1 = st.publish(lambda d: d.put_many("rush", [_row("a", rank=1.0, tags=["x", "y"]), _row("b", rank=2.0)]),
                    tick=100)
    assert st.latest() is s1 and s1.version == 1 and s1.published_tick == 100
    assert s0.rush == () and s0.version == 0  # the old snapshot is untouched
    a = s1.row("rush", "a")
    assert isinstance(a, Row) and a["tags"] == ("x", "y") and isinstance(a["confidence"], Row)
    with pytest.raises(TypeError):
        a["rank"] = 5.0  # type: ignore[index]
    with pytest.raises(AttributeError):
        a._d = {}  # type: ignore[misc]
    with pytest.raises(Exception):
        s1.version = 7  # type: ignore[misc]
    src = _row("c", rank=3.0)
    s2 = st.publish(lambda d: d.put("rush", src))
    src["rank"] = -1.0  # the caller's dict is copied on entry
    assert s2.row("rush", "c")["rank"] == 3.0

    # untouched tables are carried over as the same objects; touched ones get the new version
    assert s2.threat is s1.threat and s2.row("rush", "a") is a
    assert s2.table_versions["rush"] == 2 and s2.table_versions["threat"] == 0
    s3 = st.publish(lambda d: setattr(d, "eco", (_eco(0, 900.0), None)))
    assert s3.rush is s2.rush and s3.table_versions["eco"] == 3 and s3.table_versions["rush"] == 2
    assert s3.ours.cash == 900.0 and s3.his is None

    # replace by key keeps the position; drop / retain
    s4 = st.publish(lambda d: d.put("rush", _row("a", tick=130, rank=9.0)))
    assert [r["key"] for r in s4.rush] == ["a", "b", "c"] and s4.row("rush", "a")["base_tick"] == 130
    s5 = st.publish(lambda d: (d.drop("rush", "b"), d.retain("rush", lambda r: r["rank"] > 5)))
    assert [r["key"] for r in s5.rush] == ["a"] and len(s4.rush) == 3

    # a mutator that raises publishes nothing
    def bad(d):
        d.put("rush", _row("z"))
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        st.publish(bad)
    assert st.latest() is s5


def test_common_fields_are_checked():
    st = TableStore()
    for broken in ({"key": "x", "base_tick": 1, "kind": "rush"},            # no confidence
                   _row(None), _row(["unhashable", {"a": 1}][1:]),          # key None / a dict key (frozen: Row)
                   _row("x", tick=-1), _row("x", tick=1.5), _row("x", tick=True),
                   _row("x", kind=""), _row("x", confidence="high"), _row("x", confidence=float("nan"))):
        with pytest.raises(TableError):
            st.publish(lambda d, r=broken: d.put("rush", r))
    with pytest.raises(TableError):
        st.publish(lambda d: d.put("eco", _row("x")))
    assert st.latest().version == 0
    st.publish(lambda d: d.put("answer", _row(("hold", 0), confidence=0.7)))  # a tuple key, a number confidence
    assert st.latest().row("answer", ["hold", 0])["confidence"] == 0.7  # looked up by its frozen form


def test_top_ranks_each_table_by_its_rank_field():
    st = TableStore(rank_fields={"threat": ("p_death", True), "answer": ("cost", False)})
    st.publish(lambda d: (
        d.put_many("rush", [_row(f"r{i}", rank=r) for i, r in enumerate([0.2, 0.9, None, 0.5, 0.9])]),
        d.put_many("threat", [_row(f"t{i}", p_death=p) for i, p in enumerate([0.01, 0.3, 0.05])]),
        d.put_many("answer", [_row(f"a{i}", cost=c) for i, c in enumerate([900, 150, 400])]),
    ), tick=200)
    top = st.top(3)
    assert top["schema"] == SCHEMA and top["version"] == 1 and top["published_tick"] == 200
    assert [r["key"] for r in top["rush"]] == ["r1", "r4", "r3"]  # ties by key, rows without a rank last
    assert [r["key"] for r in st.latest().ranked("rush")][-1] == "r2"
    assert [r["key"] for r in top["threat"]] == ["t1", "t2", "t0"]
    assert [r["key"] for r in top["answer"]] == ["a1", "a2", "a0"]  # ascending cost
    assert top["counts"] == {"rush": 5, "threat": 3, "answer": 3}
    assert isinstance(top["rush"][0], dict) and isinstance(top["rush"][0]["confidence"], dict)
    json.dumps(top, allow_nan=False)  # JSON-safe as the decision record needs it
    assert len(st.top(1)["rush"]) == 1


def test_json_round_trip(tmp_path):
    st = TableStore()
    st.publish(lambda d: (
        setattr(d, "eco", (_eco(0, 1200.0), _eco(1, 800.0))),
        d.put_many("rush", [_row(("RBG", "L1", 1.0), rank=0.4, p_kill=0.61, branches=[[0.1, 0.5], [0.9, 0.7]]),
                            _row(("MOAB", "L0", 0.5), rank=float("inf"))]),
        d.put("threat", _row("his|ceramic", kind="threat", p=0.2)),
        d.meta.update({"root_tick": 1234, "lab": {"workers": 6}}),
    ), tick=1234)
    s = st.latest()
    back = TableSet.from_json(s.to_json())
    assert back.version == s.version and back.published_tick == 1234 and back.table_versions == s.table_versions
    assert back.eco == s.eco and back.ours.cash_interval == (1150.0, 1250.0)
    assert back.threat == s.threat and back.meta == s.meta
    assert back.row("rush", ("RBG", "L1", 1.0)) == s.row("rush", ("RBG", "L1", 1.0))
    assert back.row("rush", ("MOAB", "L0", 0.5))["rank"] is None  # a non-finite float is written as null
    p = tmp_path / "tables.json"
    st.dump(p)
    st2 = TableStore.load(p)
    assert st2.latest().to_dict() == s.to_dict()
    assert json.loads(p.read_text())["schema"] == "tables/1"
    with pytest.raises(TableError):
        TableSet.from_dict({**s.to_dict(), "schema": "search/1"})


def test_readers_see_whole_snapshots_while_a_writer_publishes():
    st = TableStore()
    stop = threading.Event()
    bad = []

    def reader():
        while not stop.is_set():
            s = st.latest()
            keys = [r["key"] for r in s.rush]
            if keys != [f"k{i}" for i in range(len(keys))] or any(r["rank"] != s.version for r in s.rush):
                bad.append((s.version, keys))

    th = threading.Thread(target=reader)
    th.start()
    for v in range(1, 200):
        st.publish(lambda d, v=v: (d.clear("rush"),
                                   d.put_many("rush", [_row(f"k{i}", rank=float(v)) for i in range(v % 7 + 1)])))
    stop.set()
    th.join()
    assert bad == [] and st.latest().version == 199
