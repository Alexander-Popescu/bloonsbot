"""The screen CLI's offline commands on a saved frame. Nothing touches the real screen or input."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.needs_game_data


def test_cli_offline_commands(spg, gd, renderer, tmp_path, capsys):
    from bloonsim.screen.__main__ import main
    from bloonsim.screen.imaging import save_png
    from bloonsim.screen.synth import Degrade, embed, make_observation

    frame, _geo = embed(renderer.render(make_observation(gd, cash=777, lives=150, rnd=4)),
                        Degrade(1.2, (11, 22), (5, 5), noise=2.0))
    shot, calib, overlay = tmp_path / "shot.png", tmp_path / "calib.json", tmp_path / "overlay.png"
    save_png(shot, frame)
    assert main(["calibrate", "--frame", str(shot), "--map", "park", "--layout", "sim_ui", "--side", "left",
                 "--out", str(calib), "--overlay", str(overlay)]) == 0
    assert calib.is_file() and overlay.is_file()
    capsys.readouterr()
    assert main(["read", "--calib", str(calib), "--frame", str(shot)]) == 0
    out = capsys.readouterr().out
    assert "round=4" in out and "cash=777" in out and "lives=150" in out
    assert main(["dryrun", "--calib", str(calib), "--frame", str(shot), "--action", "SendBloons:RedGroup1",
                 "--action", "UpgradeTower:5:0"]) == 0
    out = capsys.readouterr().out
    assert "click left" in out and "not planned" in out
