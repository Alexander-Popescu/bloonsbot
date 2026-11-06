"""[loadout-by-map] loadouts.best_for_map: per-map best win rate with n >= 3, manual-aim banned, line required."""
from bloonsim.decision import loadouts as LO


def _row(towers, n, w, l):
    return {"key": LO.loadout_key(towers), "towers": sorted(towers), "n": n, "wins": w, "losses": l}


A = ["BananaFarm", "Bloonchipper", "MonkeyAce"]
B = ["BananaFarm", "BoomerangThrower", "NinjaMonkey"]
D = ["BananaFarm", "DartlingGun", "NinjaMonkey"]
TABLE = {"maps": {"patch": {"n": 12, "any": [_row(A, 6, 3, 3), _row(B, 4, 3, 1), _row(D, 5, 5, 0)]},
                  "thin": {"n": 2, "any": [_row(D, 2, 2, 0)]},
                  "*": {"n": 50, "any": [_row(A, 30, 18, 12), _row(B, 20, 10, 10)]}}}


def _plans(tmp_path, keys):
    (tmp_path / "_pool").mkdir()
    for k in keys:
        (tmp_path / "_pool" / f"{LO.loadout_key(k)}.json").write_text("{}")
    return tmp_path


def test_best_for_map(tmp_path):
    plans = _plans(tmp_path, [A, B, D])
    c = LO.best_for_map("patch", table=TABLE, plans=plans)
    assert c["towers"] == tuple(sorted(B)) and c["source"] == "map:patch"  # D (5-0) banned, B 0.75 > A 0.5
    c = LO.best_for_map("thin", table=TABLE, plans=plans)
    assert c["towers"] == tuple(sorted(A)) and c["source"] == "pool"


def test_best_for_map_needs_line(tmp_path):
    plans = _plans(tmp_path, [A])
    c = LO.best_for_map("patch", table=TABLE, plans=plans)
    assert c["towers"] == tuple(sorted(A)) and c["source"] == "map:patch"
