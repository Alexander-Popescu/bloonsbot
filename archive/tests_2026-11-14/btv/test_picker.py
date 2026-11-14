"""bloonsim.btv.picker: the top-100 match picker of the Battles TV auto-recorder (design
docs/live/BATTLES_TV_AUTORECORD_2026-10-25.md section 1c, branch btv-picker). No game, no screen capture: leaderboard
and replay-list rows are rendered with the game's own bitmap fonts (assets_local/fonts, skipped when absent) and read
back through the repo's text reader; the three real Battles TV traces (git-ignored, skipped when absent) pin the
post-hoc acceptance and the early abort."""

from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np
import pytest

from bloonsim.btv import picker as P
from tests.conftest import needs_trace, trace_path

FONT = "oetztype_22_black_stroke"
PANEL = (34, 52, 96)  # flat row panel (the real colour is read off D2)
#: row geometry of the synthetic lists. A text field must hold the font's whole line (33 px for this font, with the
#: descenders of g / p / y): a clipped descender reads as another glyph (p -> n, g -> q), which D2's fit must avoid
ROW_H, PITCH, VISIBLE, SCROLL, DY = 40, 42, 24, 19, 3
FIXTURES = Path(__file__).parent / "fixtures" / "picker"

MINE = trace_path("battles_tv/btdb_20261017_163720_mine_Arena_m1.btrace")
SWAMP = trace_path("battles_tv/btdb_20261017_164552_swamp_Arena_m1.btrace")
PARK = trace_path("battles_tv/btdb_20261017_170603_park_Arena_m1.btrace")


# ---------------------------------------------------------------------------------------------------------------
# rendering helpers

@pytest.fixture(scope="module")
def art():
    from bloonsim.screen.art import default_art

    a = default_art()
    if a.font(FONT) is None:
        pytest.skip(f"font {FONT} not in assets_local/fonts (extract_assets.py not run)")
    return a


@pytest.fixture(scope="module")
def reader(art):
    return P.PanelTextReader(art)


def _blit_text(img, font, text, x, y):
    """Draw ``text`` glyph by glyph at pen position ``x`` like the game does: each glyph at ``x + xoffset`` (the
    stroke fonts have xoffset -4; ``render_text`` would clip the first glyph's left stroke)."""
    from bloonsim.screen.imaging import alpha_blit

    for ch in text:
        g = font.glyphs.get(ch) or font.glyphs.get("?")
        alpha_blit(img, g.rgba, x + g.xoffset, y + g.yoffset)
        x += g.xadvance


def _names(n=100):
    syl = ["Zap", "Mor", "Kev", "Tor", "Vex", "Nub", "Rad", "Sky", "Fox", "Gum", "Hex", "Jet", "Wub", "Pox", "Dax"]
    out = []
    for i in range(n):
        a, b = syl[i % len(syl)], syl[(i * 7 + 3) % len(syl)].lower()
        out.append(f"{a}{b}{i * 37 % 1000}" if i % 3 else f"{a}_{b}{i}")
    assert len(set(out)) == n
    return out


LB_LAYOUT = P.ListLayout(first_row=(20, 10, 520, ROW_H), pitch=PITCH, rows=VISIBLE,
                         fields={"rank": P.TextField((0, 0, 80, ROW_H), FONT, 1.0, P.DIGITS),
                                 "name": P.TextField((90, 0, 320, ROW_H), FONT, 1.0, P.NAME_CHARSET)},
                         frame_size=(560, 10 + VISIBLE * PITCH + 10))


def _board_strip(art, names, start_rank=1):
    """The whole leaderboard as one tall image (row i at y = 10 + i * PITCH); screens are windows of it."""
    font = art.font(FONT)
    h = 10 + len(names) * PITCH + VISIBLE * PITCH + 10
    img = np.zeros((h, 560, 3), np.uint8)
    img[:] = (12, 18, 30)
    for i, nm in enumerate(names):
        y = 10 + i * PITCH
        img[y:y + ROW_H, 20:540] = PANEL
        _blit_text(img, font, str(start_rank + i), 24, y + DY)
        _blit_text(img, font, nm, 114, y + DY)
    return img


class FakeScroller:
    """A leaderboard of ``n`` rows; each scroll moves the list ``SCROLL`` rows, clamped at the bottom."""

    def __init__(self, strip, n):
        self.strip, self.n, self.top, self.grabs, self.scrolls = strip, n, 0, 0, 0

    def grab(self):
        self.grabs += 1
        y = self.top * PITCH
        return self.strip[y:y + 10 + VISIBLE * PITCH + 10].copy()

    def scroll(self):
        self.scrolls += 1
        self.top = min(self.top + SCROLL, max(0, self.n - VISIBLE))


# ---------------------------------------------------------------------------------------------------------------
# step A: leaderboard -> T100 cache

def test_100_rows_over_5_scrolled_screens_merge_into_exactly_100_entries(art, reader, tmp_path):
    names = _names(100) + ["Below_the_cut", "RankHundredTwo", "AlsoNotTop"]  # ranks 101-103 are visible too
    sc = FakeScroller(_board_strip(art, names), len(names))
    b = P.scan_leaderboard(sc, LB_LAYOUT, "global", reader=reader, now=1_800_000_000.0)
    assert b.screens == 5 and sc.scrolls == 4  # rank 100 is on the fifth screen: no sixth grab
    assert sorted(b.entries) == list(range(1, 101)) and b.complete() and b.missing() == []
    for k, e in b.entries.items():
        assert P.name_key(e.name) == P.name_key(names[k - 1]), (k, e.name, names[k - 1])
        assert not e.uncertain and e.read_score > 0.85
    # where each rank was first read (route B2 scrolls back there): screens start at list rows 0, 19, 38, 57, 76
    assert (b.entries[20].screen, b.entries[20].row) == (0, 19) and (b.entries[77].screen, b.entries[77].row) == (3, 19)
    assert (b.entries[100].screen, b.entries[100].row) == (4, 23)
    out = b.save(tmp_path)
    assert out.name == "t100_global_" + b.board_date.replace("-", "") + ".json"
    d = json.loads(out.read_text())
    assert d["complete"] and len(d["entries"]) == 100 and [e["rank"] for e in d["entries"]] == list(range(1, 101))
    assert (tmp_path / d["crops"]["1"]).is_file()  # the raw row screenshots are kept for review
    again = P.T100Board.load(out)
    assert {k: e.name for k, e in again.entries.items()} == {k: e.name for k, e in b.entries.items()}


def test_scan_stops_when_the_rows_stop_changing(art, reader):
    names = _names(30)
    sc = FakeScroller(_board_strip(art, names), len(names))
    b = P.scan_leaderboard(sc, LB_LAYOUT, "weekly", reader=reader)
    assert sorted(b.entries) == list(range(1, 31)) and not b.complete()
    assert b.screens == 3  # 0..23, 6..29, 6..29 again -> stop
    with pytest.raises(ValueError):
        P.scan_leaderboard(sc, LB_LAYOUT, "friends", reader=reader)  # only global / weekly boards count


def test_misread_short_and_unranked_rows_are_flagged_uncertain_and_kept(art, reader):
    from bloonsim.screen.imaging import add_noise

    font = art.font(FONT)
    names = ["CleanName", "NoisyName", "Xy", "NoRankRow", "Another1"]
    img = np.zeros((10 + VISIBLE * PITCH + 10, 560, 3), np.uint8)
    for i, nm in enumerate(names):
        y = 10 + i * PITCH
        img[y:y + ROW_H, 20:540] = PANEL
        if nm != "NoRankRow":
            _blit_text(img, font, str(41 + i), 24, y + DY)
        _blit_text(img, font, nm, 114, y + DY)
    y = 10 + PITCH  # row 1: the lower half of the name covered (an overlay / a half-scrolled row) plus noise
    img[y + 20:y + ROW_H, 110:420] = (180, 180, 180)
    img[y:y + ROW_H, 110:420] = add_noise(img[y:y + ROW_H, 110:420], 40.0, np.random.default_rng(3))
    rows = {r.row: r for r in P.read_leaderboard_rows(img, LB_LAYOUT, reader)}
    assert [rows[i].rank for i in range(5)] == [41, 42, 43, 44, 45]
    assert not rows[0].uncertain
    # misread (a stray glyph or a low score): kept, flagged
    assert rows[1].uncertain and rows[1].name != "NoisyName"
    assert rows[1].read_score < P.UNCERTAIN_SCORE or len(rows[1].name) < P.MIN_NAME_GLYPHS
    assert rows[2].uncertain and rows[2].name == "Xy"  # shorter than 3 glyphs
    assert rows[3].uncertain and rows[3].rank_inferred and rows[3].read_rank is None  # rank from its neighbours
    b = P.T100Board("global", "2026-10-25", 0.0)
    b.merge(rows.values())
    assert sorted(b.entries) == [41, 42, 43, 44, 45] and [b.entries[k].uncertain for k in (41, 42, 43, 44, 45)] == [
        False, True, True, True, False]


def test_a_misread_rank_is_corrected_from_its_neighbours_and_never_overwrites_a_read_entry(monkeypatch):
    # ten rows 91..100 as the field reader returns them, rank 100 misread as "10" (the reader is stubbed: the
    # rank pass of read_leaderboard_rows is what is under test)
    reads = []
    for i in range(10):
        reads += [("10" if i == 9 else str(91 + i), 0.9), (f"Player{91 + i}", 0.95)]
    seq = iter(reads)
    monkeypatch.setattr(P, "_read_field", lambda *a, **k: next(seq))
    lay = P.ListLayout((0, 0, 10, 10), 10, 10, {"rank": P.TextField((0, 0, 1, 1)), "name": P.TextField((0, 0, 1, 1))})
    rows = P.read_leaderboard_rows(np.zeros((10, 10, 3), np.uint8), lay, reader=object())
    assert [r.rank for r in rows] == list(range(91, 101))
    assert rows[9].rank_inferred and rows[9].read_rank == 10 and rows[9].uncertain and not rows[8].uncertain
    b = P.T100Board("global", "2026-10-25", 0.0)
    b.entries[10] = P.T100Entry(10, "TenthPlayer", read_score=0.9)
    b.merge(rows)
    assert b.entries[10].name == "TenthPlayer" and b.entries[100].name == "Player100"
    # an inferred rank never replaces an entry whose rank was read
    b.merge([P.LeaderRow(100, "Impostor", 0.99, rank_inferred=True, uncertain=True)])
    assert b.entries[100].name == "Player100" and b.entries[100].alt_names == ["Impostor"]
    assert b.entries[100].uncertain  # two names were read for one rank


def test_cache_expires_after_24_hours(tmp_path):
    b = P.T100Board("global", "2026-10-25", 1_000_000.0)
    b.entries[1] = P.T100Entry(1, "TopDog", read_score=0.95)
    b.save(tmp_path)
    assert P.load_fresh_board(tmp_path, "global", now=1_000_000.0 + 23.9 * 3600).entries[1].name == "TopDog"
    assert P.load_fresh_board(tmp_path, "global", now=1_000_000.0 + 24.1 * 3600) is None
    assert P.load_fresh_board(tmp_path, "weekly", now=1_000_000.0) is None
    stale = P.Picker(b, route="C", now=lambda: 1_000_000.0 + 25 * 3600)
    assert isinstance(stale.plan(), P.NoneAvailable)  # a stale board is never used


# ---------------------------------------------------------------------------------------------------------------
# name matching

def _board(names, uncertain=()):
    b = P.T100Board("global", "2026-10-25", 1_000.0)
    for i, n in enumerate(names, 1):
        b.entries[i] = P.T100Entry(i, n, read_score=0.95, uncertain=n in uncertain)
    return b


def test_name_matching_case_fold_confusables_levenshtein_and_prefix():
    assert P.name_key("The BloonMaster") == P.name_key("theb1oonmaster") == P.name_key("TheBIoonMaster")
    assert P.levenshtein("kitten", "sitting") == 3 and P.levenshtein("abc", "abc") == 0
    assert P.levenshtein("abcdefgh", "a", cap=1) == 2
    ix = P.T100Index(_board(["NinjaKiwi99", "Bob", "Sk8rBoi", "LongTruncatedName"], uncertain=("LongTruncatedName",)))
    assert ix.lookup("ninjakiwi99")[1] == "exact" and ix.lookup("NINJAKIWl99")[0].rank == 1
    assert ix.lookup("NinjaKiwi9")[1] == "fuzzy"  # one glyph lost, 6+ glyphs
    assert ix.lookup("NinjaKiwi9X8") is None  # distance 2
    assert ix.lookup("Bobb") is None  # names under 6 glyphs match exactly only
    assert ix.lookup("Sk8rBoy")[1] == "fuzzy"
    assert ix.lookup("LongTrunc")[1] == "prefix"  # uncertain entries also match a 5+ glyph prefix
    assert ix.lookup("NinjaK") is None  # certain entries never match by prefix
    assert ix.lookup("") is None and ix.lookup("RandomPlayer") is None


# ---------------------------------------------------------------------------------------------------------------
# replay list rows + route strategy

RL_LAYOUT = P.ListLayout(first_row=(10, 10, 900, ROW_H), pitch=PITCH, rows=6,
                         fields={"left": P.TextField((0, 0, 280, ROW_H), FONT, 1.0, P.NAME_CHARSET),
                                 "right": P.TextField((300, 0, 280, ROW_H), FONT, 1.0, P.NAME_CHARSET),
                                 "map": P.TextField((600, 0, 170, ROW_H), FONT, 1.0, P.NAME_CHARSET),
                                 "kind": P.TextField((780, 0, 120, ROW_H), FONT, 1.0, words=("LIVE", "REPLAY"))})


def _list_frame(art, rows):
    font = art.font(FONT)
    img = np.zeros((10 + RL_LAYOUT.rows * PITCH + 10, 920, 3), np.uint8)
    for i, (l, r, m, k) in enumerate(rows):
        y = 10 + i * PITCH
        img[y:y + ROW_H, 10:910] = PANEL
        for x, t in ((16, l), (316, r), (616, m), (796, k)):  # pen 6 px inside each field: the -4 px stroke fits
            if t:
                _blit_text(img, font, t, x, y + DY)
    return img


T100 = ["NinjaKiwi99", "Sk8rBoi", "MoabSlayer", "FarmLord", "TackAttack"]


def test_list_row_with_a_cached_name_on_either_side_is_selected_never_one_without(art, reader):
    rows = P.read_replay_rows(_list_frame(art, [("RandoOne", "Nobody42", "park", "REPLAY"),
                                                ("Casual7", "MoabSlayer", "mine", "LIVE"),
                                                ("Sk8rBoi", "Someone", "swamp", "REPLAY")]), RL_LAYOUT, reader)
    truth = [("RandoOne", "Nobody42", "park", "recorded"), ("Casual7", "MoabSlayer", "mine", "live"),
             ("Sk8rBoi", "Someone", "swamp", "recorded")]
    assert [(r.map, r.kind) for r in rows] == [t[2:] for t in truth]
    # names read within one edit of the truth (the reader can drop a glyph whose strokes overlap its neighbours:
    # "MoabSlayer" -> "MoabSlyer"); the fuzzy match below is what absorbs that
    for r, t in zip(rows, truth):
        for got, want in ((r.left, t[0]), (r.right, t[1])):
            assert P.levenshtein(P.name_key(got), P.name_key(want)) <= 1, (got, want)
    log = []
    pk = P.Picker(_board(T100), route="C", session_id="s1", now=lambda: 2_000.0, log=log.append)
    a = pk.plan()
    assert a == P.ScanList("popular")
    got = pk.choose(rows, a)
    assert isinstance(got, P.OpenRow) and got.index == 1  # row 0 has no T100 name: skipped
    p = got.pick
    # the cached spelling is the attribution; the opponent is the other side as read
    assert (p.t100_player, p.rank, P.name_key(p.opponent), p.picked_via, p.replay_kind, p.category) == (
        "MoabSlayer", 3, P.name_key("Casual7"), "C", "live", "popular")
    got2 = pk.choose(rows, a)  # the same screen again: row 1 is recorded now, row 2 (left side) next
    assert got2.index == 2 and got2.pick.t100_player == "Sk8rBoi" and P.name_key(got2.pick.opponent) == "someone"
    third = pk.choose(rows, a)
    assert isinstance(third, P.Scroll)  # nothing new on this screen: never row 0
    assert [e["event"] for e in log] == ["picked", "picked"]


def test_with_no_t100_row_the_answer_is_none_available_never_an_arbitrary_row(art, reader):
    rows = P.read_replay_rows(_list_frame(art, [("RandoOne", "Nobody42", "park", "REPLAY"),
                                                ("Casual7", "Pleb3000", "mine", "LIVE")]), RL_LAYOUT, reader)
    pk = P.Picker(_board(T100), route="C", now=lambda: 2_000.0)
    actions = []
    a = pk.plan()
    for _ in range(20):
        actions.append(a)
        if isinstance(a, P.NoneAvailable):
            break
        nxt = pk.choose(rows, a if isinstance(a, P.ScanList) else P.ScanList(a.category))
        a = nxt
    assert not any(isinstance(x, P.OpenRow) for x in actions)
    assert isinstance(actions[-1], P.NoneAvailable) and "no T100 match available" in actions[-1].reason
    # 3 screens of Popular, then 3 of Recent, then nothing
    kinds = [(type(x).__name__, getattr(x, "category", None)) for x in actions]
    assert kinds == [("ScanList", "popular"), ("Scroll", "popular"), ("Scroll", "popular"), ("ScanList", "recent"),
                     ("Scroll", "recent"), ("Scroll", "recent"), ("NoneAvailable", None)]
    assert isinstance(P.Picker(None, route="C").plan(), P.NoneAvailable)  # no board read -> nothing recorded


def _row(i, left, right, kind="recorded", score=0.95, date="25.10."):
    return P.ReplayRow(i, left, right, "park", None, date, kind, score, score, score)


def test_route_b1_searches_round_robin_and_disables_itself_after_three_empty_searches():
    pk = P.Picker(_board(T100), route="auto", caps=P.Capabilities(user_search=None), now=lambda: 2_000.0)
    a = pk.plan()
    assert a == P.SearchName("NinjaKiwi99", 1)
    got = pk.choose([_row(0, "Nobody", "Whoever"), _row(1, "Pleb", "NinjaKiwi99"), _row(2, "NinjaKiwi99", "X")], a)
    assert got.index == 1 and got.pick.picked_via == "B1" and got.pick.opponent == "Pleb"
    a = pk.plan()
    assert a == P.SearchName("Sk8rBoi", 2)  # round-robin from rank 1
    for name in ("Sk8rBoi", "MoabSlayer", "FarmLord"):
        assert a.name == name and isinstance(pk.choose([], a), P.NextPlayer)
        a = pk.plan()
    assert pk.b1_disabled and a == P.ScanList("popular")  # B1 off -> route C
    fixed = P.Picker(_board(T100), route="B1", now=lambda: 2_000.0)
    for _ in range(3):
        fixed.choose([], fixed.plan())
    assert isinstance(fixed.plan(), P.NoneAvailable)


def test_route_b1_skips_a_player_whose_results_are_all_recorded_and_wraps():
    seen = P.SeenRows()
    seen.add(_row(0, "NinjaKiwi99", "Pleb").row_text)
    pk = P.Picker(_board(T100[:2]), route="B1", seen=seen, now=lambda: 2_000.0)
    a = pk.plan()
    assert isinstance(pk.choose([_row(0, "NinjaKiwi99", "Pleb")], a), P.NextPlayer)  # recorded on an earlier visit
    a = pk.plan()
    assert a.rank == 2
    assert isinstance(pk.choose([_row(0, "Sk8rBoi", "Pleb", date="24.10.")], a), P.OpenRow)
    a = pk.plan()
    assert a.rank == 2  # rank 1 is exhausted, rank 2 again (wrap)
    assert isinstance(pk.choose([_row(0, "Sk8rBoi", "Pleb", date="24.10.")], a), P.NextPlayer)
    assert isinstance(pk.plan(), P.NoneAvailable)


def test_route_b2_trusts_the_player_filtered_list_only_without_contradicting_names():
    b = _board(T100)
    b.entries[3].screen, b.entries[3].row = 0, 2
    pk = P.Picker(b, route="auto", caps=P.Capabilities(stats_replays=True), now=lambda: 2_000.0)
    pk.cursor = 2
    a = pk.plan()
    assert a == P.OpenStats("MoabSlayer", 3, 0, 2)
    unread = _row(0, "", "", score=0.0)
    unread.left, unread.right = "Mo", "a"  # glyph soup: no readable name
    unread.left_score = unread.right_score = 0.4
    contradict = _row(1, "Stranger", "Danger")
    got = pk.choose([contradict, unread], a)
    assert got.index == 0 and got.pick.matched_by == "list filter" and got.pick.t100_player == "MoabSlayer"
    assert got.pick.picked_via == "B2" and got.pick.opponent is None
    a = pk.plan()
    assert isinstance(pk.choose([contradict], a), P.NextPlayer)  # readable, no T100 name: never opened
    rows = [P.LeaderRow(1 + i, n, 0.95, row=i) for i, n in enumerate(T100)]
    assert pk.locate_rank(rows, 3, "MoabSIayer") == 2 and pk.locate_rank(rows, 3, "Other") is None


def test_prefer_recorded_and_both_sides_t100():
    pk = P.Picker(_board(T100), route="B1", prefer_recorded=True, now=lambda: 2_000.0)
    a = pk.plan()
    got = pk.choose([_row(0, "NinjaKiwi99", "Sk8rBoi", kind="live"), _row(1, "NinjaKiwi99", "Pleb", kind="recorded")], a)
    assert got.index == 1
    got = pk.choose([_row(0, "NinjaKiwi99", "Sk8rBoi", kind="live")], a)
    assert got.pick.rank == 1 and got.pick.opponent == "Sk8rBoi" and got.pick.opponent_rank == 2
    pk.release(got.pick, "spectate failed")
    assert got.pick.row_text not in pk.seen


# ---------------------------------------------------------------------------------------------------------------
# attribution

def test_sidecar_and_session_log_row_hold_player_rank_board_route(tmp_path):
    pk = P.Picker(_board(T100), route="B1", session_id="sess-7", now=lambda: 3_000.0)
    got = pk.choose([_row(4, "Pleb", "NinjaKiwi99", kind="recorded")], pk.plan())
    trace = tmp_path / "battles_tv" / "btdb_20261025_101010_park_Arena_m1.btrace"
    trace.parent.mkdir()
    trace.write_bytes(b"")
    side = P.write_sidecar(trace, got.pick, extra={"recording_line": "recording match 1 to ..."})
    assert side == trace.with_name("btdb_20261025_101010_park_Arena_m1.meta.json")
    d = P.read_sidecar(trace)
    assert all(k in d for k in P.Pick.REQUIRED)
    assert (d["t100_player"], d["rank"], d["board"], d["board_date"], d["opponent"], d["picked_via"],
            d["row_text"], d["replay_kind"], d["session_id"], d["trace"]) == (
        "NinjaKiwi99", 1, "global", "2026-10-25", "Pleb", "B1", "Pleb | NinjaKiwi99 | park | 25.10.", "recorded",
        "sess-7", trace.name)
    log = tmp_path / "session.jsonl"
    P.append_jsonl(log, P.session_log_row(got.pick, "recording", trace=trace, now=3_001.0))
    rows = [json.loads(x) for x in log.read_text().splitlines()]
    assert len(rows) == 1 and rows[0]["event"] == "recording" and all(k in rows[0] for k in P.Pick.REQUIRED)
    assert sorted(trace.parent.glob("*.btrace")) == [trace]  # build_dataset's glob does not see the sidecar


# ---------------------------------------------------------------------------------------------------------------
# user rule: no medal / badge / prestige / flag art anywhere

def test_no_medal_badge_prestige_or_flag_sprite_in_the_template_set():
    assert P.TEMPLATE_SET == frozenset()
    for lay in (LB_LAYOUT, RL_LAYOUT):
        P.assert_no_rank_art(lay.names_used())
    # every identifier-like string the module could hand to a template / frame lookup
    idents = [s for s in P.string_constants() if re.fullmatch(r"[A-Za-z0-9_./#-]+", s)]
    assert idents and not [s for s in idents if P.FORBIDDEN_ART.search(s)]
    src = Path(P.__file__).read_text()
    assert "locate_multiscale" not in src and ".frame(" not in src  # no sprite matching at all
    bad = RL_LAYOUT.to_dict()
    bad["fields"]["kind"]["words"] = ["badge_rank"]
    with pytest.raises(ValueError, match="never used"):
        P.ListLayout.from_dict(bad)
    with pytest.raises(ValueError):
        P.assert_no_rank_art(["local_gold_flag", "leaderboard_prestige_3", "medal_icon"])


def test_layout_file_round_trip():
    lays = P.load_layouts(FIXTURES / "picker_layout.json")
    assert set(lays) == {"leaderboard", "replay_list"}
    assert lays["leaderboard"].fields["rank"].charset == P.DIGITS and lays["replay_list"].fields["kind"].words == (
        "LIVE", "REPLAY")
    assert P.ListLayout.from_dict(lays["replay_list"].to_dict()) == lays["replay_list"]
    assert lays["leaderboard"].field_rect(2, "name") == (110, 10 + 2 * 36, 320, 34)


def test_plain_stroke_less_fonts_read_through_the_panel_reader(art):
    from bloonsim.screen.readers.text import TextReader

    font = art.font("oetztype_24")
    if font is None:
        pytest.skip("oetztype_24 not extracted")
    img = np.zeros((44, 360, 3), np.uint8)
    img[:] = PANEL
    _blit_text(img, font, "FarmLord77", 8, 6)
    assert TextReader(art).read(img, "oetztype_24", 1.0, P.NAME_CHARSET).text == ""  # masked NCC: no contrast
    r = P.PanelTextReader(art).read(img, "oetztype_24", 1.0, P.NAME_CHARSET)
    assert P.name_key(r.text) == P.name_key("FarmLord77") and r.score > 0.8


# ---------------------------------------------------------------------------------------------------------------
# acceptance: the three real Battles TV traces + planted setup rules

@pytest.mark.needs_game_data
@needs_trace(MINE)
@needs_trace(SWAMP)
@needs_trace(PARK)
def test_the_three_real_battles_tv_traces_are_classified_and_not_useful(game_data_root):
    got = {}
    for p in (MINE, SWAMP, PARK):
        v, s = P.accept_trace(p, full=True)
        got[p.stem.split("_")[3]] = (v.kind, v.group, v.ended, v.useful, s["result"]["final_round"],
                                     s["result"]["final_lives"])
    assert got == {"mine": ("battles_tv", "Arena/Default", "trace_end", False, 19, [65, 47]),
                   "swamp": ("battles_tv", "Arena/Speed_Bananza", "trace_end", False, 34, [14, 59]),
                   "park": ("battles_tv", "Arena/Default", "trace_end", False, 20, [139, 1])}
    v, s = P.accept_trace(SWAMP)  # without full: the rules reject it before any frame is decoded
    assert s["result"] is None and not v.useful and any("Speed_Bananza" in r for r in v.reasons)
    # the same record, finished by lives at round 19, would be useful
    rec = {"kind": "battles_tv", "mode": "Arena", "ruleset": "Default",
           "result": {"ended": "lives", "winner": 1, "final_round": 19}}
    assert P.accept_record(rec).useful
    assert not P.accept_record({**rec, "result": {"ended": "lives", "winner": 1, "final_round": 11}}).useful
    assert not P.accept_record({**rec, "kind": "private"}).useful


@pytest.mark.needs_game_data
def test_early_abort_from_planted_setup_rules(game_data_root):
    base = ["Default/Default.mode", "Difficulty/Medium.mode", "Modes/Arena.mode", "Modes/FreePowerups.mode"]

    def setups(extra):
        return {s: {"slot": s, "game_mode_name": "Arena", "rules": base + extra} for s in (0, 1)}

    assert P.early_rules_check(setups([])).action == "accept"
    sb = P.early_rules_check(setups(["Modes/Speed.mode", "Modes/Bananza.mode"]))
    assert (sb.action, sb.ruleset) == ("abort", "Speed_Bananza")
    assert P.early_rules_check(setups(["Modes/SuddenDeath.mode"])).action == "abort"
    assert P.early_rules_check({}).action == "wait"
    mixed = setups([])
    mixed[1] = {**mixed[1], "rules": base + ["Modes/Speed.mode"]}
    assert P.early_rules_check(mixed).action == "abort"  # slots disagree


@pytest.mark.needs_game_data
@needs_trace(MINE)
@needs_trace(SWAMP)
@needs_trace(PARK)
def test_early_abort_on_the_real_traces_head(game_data_root):
    acts = {p.stem.split("_")[3]: P.early_rules_check(P.head_meta(p)[1]).action for p in (MINE, SWAMP, PARK)}
    assert acts == {"mine": "accept", "swamp": "abort", "park": "accept"}
    match, setups = P.head_meta(MINE)
    assert match["spectating"] == 1 and match["local_slot"] == -1 and set(setups) == {0, 1}
