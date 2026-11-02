"""The flag-sign reader (``bloonsim/live/flagsign.py``; ACCOUNT_SAFETY_2026-11-01 §4.6, §5 item 8) on planted
screen texts: each sign alone, none, all, the unchecked inputs, the CLI."""

from __future__ import annotations

import json

import pytest

from bloonsim.live import flagsign as F

CLEAN = {"leaderboard": "1 ProPlayer 4120\n2 Other 3990", "version": "6.24"}


def test_no_sign():
    r = F.check(CLEAN, 45.0)
    assert r.ok and r.signs == [] and r.unchecked == []


@pytest.mark.parametrize("texts, wait, sign", [
    ({**CLEAN, "leaderboard": "Weekly Competition\nNo data found"}, 45.0, F.NO_DATA),
    ({**CLEAN, "leaderboard": "NODATAFOUND"}, 45.0, F.NO_DATA),  # the reader dropped the spaces
    ({**CLEAN, "version": "6.24 "}, 45.0, F.VERSION_SPACE),
    ({**CLEAN, "version": " 6.24"}, 45.0, F.VERSION_SPACE),
    ({**CLEAN, "version": "6. 24"}, 45.0, F.VERSION_SPACE),
    (CLEAN, 601.0, F.SLOW_MATCHMAKING),
])
def test_each_sign_alone(texts, wait, sign):
    r = F.check(texts, wait)
    assert not r.ok and r.signs == [sign] and sign in r.details


def test_all_signs():
    r = F.check({"leaderboard": "No data found", "version": "6.24 "}, 7200.0)
    assert not r.ok and r.signs == [F.NO_DATA, F.VERSION_SPACE, F.SLOW_MATCHMAKING]


def test_threshold_is_a_parameter_and_missing_inputs_are_unchecked():
    assert F.check(CLEAN, 120.0, wait_threshold_s=60.0).signs == [F.SLOW_MATCHMAKING]
    assert F.check(CLEAN, 600.0).ok  # at the threshold: not above it
    r = F.check({}, None)
    assert r.ok and r.signs == [] and r.unchecked == ["leaderboard", "version", "wait_s"]
    assert F.check({"version": "  "}, None).unchecked == ["leaderboard", "version", "wait_s"]


def test_cli_from_json(tmp_path, capsys):
    p = tmp_path / "cap.json"
    p.write_text(json.dumps({"texts": {"leaderboard": "No data found", "version": "6.24"}, "wait_s": 30}),
                 encoding="utf-8")
    assert F._main(["--from-json", str(p)]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["signs"] == [F.NO_DATA] and out["ok"] is False
    flat = tmp_path / "flat.json"
    flat.write_text(json.dumps({**CLEAN, "wait_s": 900}), encoding="utf-8")
    assert F._main(["--from-json", str(flat), "--wait-threshold", "1000"]) == 0
    bad = tmp_path / "bad.json"
    bad.write_text("[1, 2]", encoding="utf-8")
    assert F._main(["--from-json", str(bad)]) == 2
