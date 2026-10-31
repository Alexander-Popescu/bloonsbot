"""[follow-loadout] The pro yardstick's seat plays the position's loadout and pro line (``propos.score_decision``
``follow_loadout``; ``tools/pro_positions.py score --follow-loadout``), on the synthetic planted record of
``tests/decision/test_pro_positions.py`` (no real match data).

* with ``follow_loadout=True`` the seated SearchPlayer's ``line_planner.towers`` is the actor's recorded loadout
  (the line's ``loadouts``), with False the seat is untouched (no Planner: the ``selfplay`` preset's bare player);
  a position without a loadout keeps the bare seat and is marked ``no_loadout``;
* the CLI: ``--follow-loadout`` reaches ``score``, the report and the markdown header record ``follow_loadout``, the
  files get the ``_follow`` suffix (the default score's names are not written).
"""

from __future__ import annotations

import copy
import sys
from pathlib import Path

import pytest

from bloonsim.trace import propos as P
from tests.decision import _d9_planted as D9

pytestmark = pytest.mark.needs_game_data

ROOT = Path(__file__).resolve().parents[2]
OTHER = ("NinjaMonkey", "BananaFarm", "GlueGunner")


@pytest.fixture(scope="module")
def planted():
    from tests.decision.test_pro_positions import make_record

    rec, timed = make_record()
    lines, _ = P.build_record(rec, timed, per_match=4)
    x = next(x for x in lines if x["kind"] == "place")
    gd = P.game_data(rec)
    ms = P.replay_record(rec, timed, gd, [x["tick"]]).states[x["tick"]]
    return rec, timed, lines, x, ms, gd


@pytest.fixture()
def seated(monkeypatch):
    """Every SearchPlayer the yardstick seats, captured; a 2 s decision window."""
    from bloonsim.decision import player as PL

    got = []

    class _Seat(PL.SearchPlayer):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            got.append(self)

    monkeypatch.setattr(PL, "SearchPlayer", _Seat)
    monkeypatch.setattr(P, "DECISION_WINDOW_S", 2)
    return got


def test_seat_follows_the_position_loadout(planted, seated):
    rec, _, _, x, ms, gd = planted
    assert x["loadouts"][x["actor"]] == list(D9.TOWERS)
    assert P.position_loadout(x) == D9.TOWERS
    # off (default): the bare seat, rows as before
    s0 = P.score_position(x, ms, gd)
    assert "error" not in s0, s0.get("traceback")
    assert seated[-1].line_planner is None and "loadout" not in s0["decision"] and "no_loadout" not in s0
    # on: the recorded loadout, played through a Planner (also when the strategy brings the same towers)
    s1 = P.score_position(x, ms, gd, follow_loadout=True)
    assert "error" not in s1, s1.get("traceback")
    assert seated[-1].line_planner is not None and seated[-1].line_planner.towers == D9.TOWERS
    lo = s1["decision"]["loadout"]
    assert lo["towers"] == list(D9.TOWERS) and lo["following"] is True and lo["line"]
    # another recorded loadout: that one, not the strategy's
    y = copy.deepcopy(x)
    y["loadouts"][y["actor"]] = list(OTHER) + ["DartMonkey"]  # the lottery roll (4th) is not part of it
    s2 = P.score_position(y, ms, gd, follow_loadout=True)
    assert "error" not in s2, s2.get("traceback")
    assert seated[-1].line_planner.towers == OTHER
    # no loadout in the line nor the record: the bare seat, counted
    z = copy.deepcopy(x)
    z["loadouts"] = [[], []]
    assert P.position_loadout(z) is None and P.position_loadout(z, rec) == D9.TOWERS
    s3 = P.score_position(z, ms, gd, follow_loadout=True)
    assert s3.get("no_loadout") is True and seated[-1].line_planner is None
    assert s3["decision"]["loadout"] == {"towers": None, "following": False, "line": None}


def test_cli_follow_loadout_suffix_and_report_field(planted, seated, tmp_path, monkeypatch):
    sys.path.insert(0, str(ROOT / "tools"))
    import pro_positions as T

    rec, timed, lines, x, _, _ = planted
    old = {k: x.pop(k) for k in ("loadouts",)}  # a file built before the field: the record's towers are used
    try:
        P.write_positions(tmp_path / "pro.jsonl", {"code_commit": None, "rooms": "pro", "resync": True}, [x])
    finally:
        x.update(old)
    kw = dict(recs=[rec], inputs={rec["match_id"]: timed}, max_positions=1)
    rep = T.score(tmp_path, tmp_path, follow_loadout=True, **kw)
    assert rep["follow_loadout"] is True and rep["no_loadout"] == 0
    assert rep["rows"][0]["decision"]["loadout"]["towers"] == list(D9.TOWERS)
    assert (tmp_path / "pro_score_default_follow.json").is_file()
    md = (tmp_path / "pro_score_default_follow.md").read_text(encoding="utf-8")
    assert "follow_loadout: True" in md and "seat follows the loadout" in md.splitlines()[0]
    assert not (tmp_path / "pro_score_default.json").exists()
    assert T.score_paths(tmp_path, "pro", "default")[0].name == "pro_score_default.json"
    # the flag reaches score()
    seen = {}

    def fake(*a, **k):
        seen.update(k)
        return rep

    monkeypatch.setattr(T, "score", fake)
    assert T.main(["score", "--positions", str(tmp_path), "--dataset", str(tmp_path), "--follow-loadout"]) == 0
    assert seen["follow_loadout"] is True
    assert T.main(["score", "--positions", str(tmp_path), "--dataset", str(tmp_path)]) == 0
    assert seen["follow_loadout"] is False
