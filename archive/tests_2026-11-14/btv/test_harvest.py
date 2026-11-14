"""Branch btv-headless: the headless Battles TV harvest (``bloonsim.btv.harvest`` + the recorder dylib's ``harvest``
feature; docs/live/BTV_HEADLESS_2026-10-29.md). Offline: no game. The segment layout is pinned against recorder.cpp's
``static_assert`` offsets, the drain's safety rules against its source, the log lines against process.parse_line, and
the harvest loop runs against a fake game (the Python drain mirror + a recorder.log the fake writes)."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest

from bloonsim.btv import harvest as H
from bloonsim.btv import process as P

ROOT = Path(__file__).resolve().parents[2]
RECORDER = ROOT / "tools" / "trace" / "recorder.cpp"
GEN_LAYOUT = ROOT / "tools" / "trace" / "gen_layout.py"


def _src() -> str:
    return RECORDER.read_text(encoding="utf-8")


def _fn(src: str, start: str, end: str) -> str:
    return src[src.index(start):src.index(end, src.index(start))]


# ---- layout: Python == recorder.cpp ------------------------------------------------------------------------------
def test_segment_layout_matches_recorder_static_asserts():
    src = _src()
    seg = {m.group(1): int(m.group(2)) for m in re.finditer(r"offsetof\(HrvSeg, (\w+)\) == (\d+)", src)}
    assert seg == {"version": H.OFF_VERSION, "size": H.OFF_SIZE, "cmd_seq": H.OFF_CMD_SEQ, "done_seq": H.OFF_DONE_SEQ,
                   "flags": H.OFF_FLAGS, "last_error": H.OFF_LAST_ERROR, "last_err_seq": H.OFF_LAST_ERR_SEQ,
                   "heartbeat_wall_ns": H.OFF_HEARTBEAT, "pid": H.OFF_PID, "n_slots": H.OFF_N_SLOTS,
                   "requests": H.OFF_REQUESTS, "answered": H.OFF_ANSWERED,
                   "last_request_wall_ns": H.OFF_LAST_REQUEST, "cmds": H.OFF_CMDS}
    cmd = {m.group(1): int(m.group(2)) for m in re.finditer(r"offsetof\(HrvCmd, (\w+)\) == (\d+)", src)}
    assert cmd == {"seq": H.C_SEQ, "kind": H.C_KIND, "category": H.C_CATEGORY, "filter": H.C_FILTER,
                   "page": H.C_PAGE, "limit": H.C_LIMIT, "text": H.C_TEXT, "issued_wall_ns": H.C_ISSUED,
                   "result": H.C_RESULT, "crc": H.C_CRC}
    assert re.search(r"sizeof\(HrvCmd\) == (\d+)", src).group(1) == str(H.CMD_SIZE)
    assert re.search(r"sizeof\(HrvSeg\) == (\d+)", src).group(1) == str(H.SEGMENT_END)
    assert "uint8_t reserved1[16];" in src and H.CRC_LEN == 232  # crc32 over [seq, reserved1)
    assert "kHrvCrcLen = offsetof(HrvCmd, reserved1)" in src
    consts = dict(re.findall(r"constexpr \w+ (kHrv[\w\[\]]+) = ([^;]+);", src))
    assert consts["kHrvMagic[9]"] == '"BTDBHRV1"' and H.MAGIC == b"BTDBHRV1"
    assert int(consts["kHrvVersion"]) == H.VERSION and int(consts["kHrvSize"]) == H.SIZE
    assert int(consts["kHrvSlots"]) == H.N_SLOTS and int(consts["kHrvTextLen"]) == H.TEXT_LEN
    assert consts["kHrvStaleNs"] == "10000000000ull" and H.STALE_S == 10.0
    assert consts["kHrvMinGapNs"] == "5000000000ull" and H.MIN_GAP_S == 5.0
    assert consts["kHrvTimeoutNs"] == "120000000000ull" and H.REQUEST_TIMEOUT_S == 120.0
    assert int(consts["kHrvTornTicks"]) == H.TORN_TICKS and int(consts["kHrvMaxLimit"]) == H.MAX_LIMIT
    assert int(consts["kHrvMaxPage"]) == H.MAX_PAGE and int(consts["kHrvPending"].rstrip("u"), 16) == H.PENDING
    bits = {k: 1 << int(v.split("<<")[1]) for k, v in consts.items() if "<<" in v}
    assert (bits["kHrvFlagActive"], bits["kHrvFlagDormant"], bits["kHrvFlagMainThread"], bits["kHrvFlagBusy"]) == \
        (H.FLAG_ACTIVE, H.FLAG_DORMANT, H.FLAG_MAIN_THREAD, H.FLAG_BUSY)
    enum = dict((k, int(v)) for k, v in re.findall(r"^\s+(kHrv\w+) = (\d+),", src, re.M))
    assert (enum["kHrvList"], enum["kHrvFetch"]) == (H.LIST, H.FETCH)
    names = ("kHrvOk", "kHrvStale", "kHrvDormant", "kHrvNotReady", "kHrvBadKind", "kHrvCorrupt", "kHrvBusy",
             "kHrvTooSoon", "kHrvBadArg", "kHrvFailed")
    assert [enum[n] for n in names] == [H.OK, H.STALE, H.DORMANT, H.NOT_READY, H.BAD_KIND, H.CORRUPT, H.BUSY,
                                        H.TOO_SOON, H.BAD_ARG, H.FAILED]
    assert '"btdb_harvest"' in src and H.DEFAULT_NAME == "btdb_harvest"
    # the category / filter names and hints of the log lines = the client's tables (gen_layout STRINGS)
    assert 'kHrvCategory[] = {"NULL", "Live", "Trending", "Popular", "Followed"}' in src
    assert 'kHrvFilter[] = {"NULL", "Any", "Prestige", "Assault", "Long"}' in src
    assert H.CATEGORY_NAMES == {1: "Live", 2: "Trending", 3: "Popular", 4: "Followed"}
    assert H.FILTER_NAMES == {1: "Any", 2: "Prestige", 3: "Assault", 4: "Long"}
    gl = GEN_LAYOUT.read_text(encoding="utf-8")
    for s in ("category_live", "category_trending", "category_popular", "category_followed"):
        assert f'"{s}"' in src and f'"{s}"' in gl


def test_search_filter_mirror_is_the_verified_layout():
    """HrvFilter (the dylib's Replays::CSearchFilter) is pinned by static_asserts against SFILTER_*, which
    gen_layout.py verifies against the manager's reads and UpdateFilter's stores."""
    src = _src()
    sa = _fn(src, "struct HrvFilter {", "typedef void (*fn_search_replays_t)")
    for f, k in (("versions", "VERSIONS"), ("exists", "EXISTS"), ("state", "STATE"), ("mode", "MODE"),
                 ("search", "SEARCH"), ("players", "PLAYERS"), ("max_age_ms", "MAX_AGE"), ("min_live_ms", "MIN_LIVE"),
                 ("min_replay_ms", "MIN_REPLAY"), ("prestige", "PRESTIGE"), ("open_id", "OPEN_ID"), ("sort", "SORT"),
                 ("desc", "DESC")):
        assert f"offsetof(HrvFilter, {f}) == SFILTER_{k}" in sa, f
    assert "sizeof(HrvFilter) == SFILTER_SIZE" in sa
    gl = GEN_LAYOUT.read_text(encoding="utf-8")
    m = re.search(r'"SFILTER": \{(.*?)\}', gl, re.S)
    assert m and '"SEARCH": 0x60' in m.group(1) and '"DESC": 0xD0' in m.group(1) and '"SIZE": 0xD8' in m.group(1)


# ---- the drain's safety rules, statically ------------------------------------------------------------------------
def test_drain_runs_on_the_main_run_loop_refuses_when_dormant_and_paces():
    src = _src()
    op = _fn(src, "void harvest_open()", "void harvest_close()")
    assert "CFRunLoopTimerCreate(" in op and "&harvest_tick" in op
    assert "CFRunLoopAddTimer(CFRunLoopGetMain(), t, kCFRunLoopCommonModes)" in op
    assert op.index("s->flags = kHrvFlagActive;") < op.index("__atomic_store_n(reinterpret_cast<uint64_t*>(s->magic)")
    assert "bool harvest_refusing() { return g_dormant || g_live_online; }" in src
    tick = _fn(src, "void harvest_tick(", "void harvest_open()")
    assert "pthread_main_np() == 1" in tick and "heartbeat_wall_ns" in tick and "crc != c.crc" in tick
    assert "g_hrv.on_main ? harvest_exec(c, now) : kHrvNotReady" in tick  # nothing off the main thread
    assert "kHrvTimeoutNs" in tick  # an unanswered request is given up
    ex = _fn(src, "uint32_t harvest_exec(", "void harvest_complete(")
    order = [ex.index(s) for s in ("return kHrvBadKind;", "if (harvest_refusing()) return kHrvDormant;",
                                   "return kHrvStale;", "return kHrvBusy;", "return kHrvTooSoon;",
                                   "harvest_manager(&why)", "D_Replays_Settings_bSettingsInitialised",
                                   "harvest_list(mgr, c, text, now) : harvest_fetch(mgr, text, now)")]
    assert order == sorted(order)
    assert "kHrvMinGapNs" in ex
    # one request at a time: begin refuses while one is outstanding; an answer or the timeout ends it
    assert "if (g_hrv.outstanding) return false;" in _fn(src, "bool harvest_begin(", "void harvest_issued(")
    for fn in ("uint32_t harvest_list(", "uint32_t harvest_fetch("):
        body = _fn(src, fn, "uint32_t harvest_" + ("fetch(" if "list" in fn else "exec("))
        assert body.index("harvest_begin(&token") < body.index("slid(CALL_CReplayManager_")
        assert "harvest_abort(token)" in body
    # the answers write nothing while dormant / during a live match
    for fn, end in (("void harvest_on_list(", "void harvest_on_data("), ("void harvest_on_data(", "bool harvest_begin(")):
        assert "if (g_dormant || g_live_online) {" in _fn(src, fn, end)
    gd = _fn(src, "void go_dormant(", "void end_match(")
    assert gd.index("g_dormant = true;") < gd.index("harvest_mark(kHrvFlagDormant, 0);")
    init = _fn(src, "void recorder_init()", "__attribute__((destructor))")
    assert "if (g_feat_trace || g_feat_input || g_feat_replay || g_feat_harvest) {" in init
    assert init.index("g_gs_hook_installed = write_ptr(") < init.index("harvest_open();")
    assert "if (g_feat_harvest && !g_feat_replay)" in init  # harvest needs the replay writer
    assert "harvest_close();" in _fn(src, "void recorder_fini()", "struct RecorderInit")
    assert "bool g_feat_harvest = false;" in src
    assert 'else if (tok == "harvest") g_feat_harvest = true;' in src
    # no raw HTTP of our own: the only network path is the client's own request functions
    for api in ("curl_", "NSURLSession", "CFHTTP", "socket(", "connect("):
        assert api not in src, api
    # the fetch goes through the shared replay writer (same files, same log lines)
    assert "write_replay(m, bytes.empty() ? nullptr : bytes.data()" in src
    assert 'write_replay(replay_meta(replay), reinterpret_cast<const void*>(b), n, nk_error,' in src


def test_launcher_knows_the_feature():
    lt = P.launcher()
    assert "harvest" in lt.FEATURES and lt.features_env(H.HARVEST_FEATURES) == "replay,harvest"


# ---- log lines ---------------------------------------------------------------------------------------------------
LINES = {
    "harvest btdb_harvest armed (15-slot command ring, 4096 bytes, drain every 50 ms on the main run loop)":
        ("harvest_armed", {"name": "btdb_harvest", "slots": 15, "bytes": 4096}),
    "harvest drain running: main_thread=1": ("harvest_drain", {"main_thread": True}),
    "harvest list Popular/Assault page 2 requested (limit 100, offset 200, search 'Pro One')":
        ("harvest_list_req", {"category": "Popular", "filter": "Assault", "page": 2, "limit": 100, "offset": 200,
                              "search": "Pro One"}),
    "harvest list Live/Any page 0: 3 entries": ("harvest_list", {"category": "Live", "filter": "Any", "page": 0,
                                                                 "entries": 3, "note": ""}),
    "harvest entry DUAHLFW map=offside players='Pro One' vs 'x_y' room='ZOMG Club' icon='rules_zomg' mode='Assault' "
    "state=finished live=0 dur=1234 views=56 likes=7 created=1761746400000":
        ("harvest_entry", {"match_id": "DUAHLFW", "map": "offside", "p0": "Pro One", "p1": "x_y", "room": "ZOMG Club",
                           "icon": "rules_zomg", "mode": "Assault", "state": "finished", "live": False,
                           "dur_s": 1234, "views": 56, "likes": 7, "created_ms": 1761746400000}),
    "harvest fetch DUAHLFW requested": ("harvest_fetch_req", {"match_id": "DUAHLFW"}),
    "harvest fetch DUAHLFW done: bytes=12345 nk_error=0 listed=1": (
        "harvest_fetch_done", {"match_id": "DUAHLFW", "bytes": 12345, "nk_error": False, "listed": True,
                               "note": ""}),
    "harvest 4 refused: too soon": ("harvest_refused", {"seq": 4, "reason": "too soon"}),
    "harvest fetch DUAHLFW timed out after 120 s (no answer)": ("harvest_timeout", {"what": "fetch DUAHLFW",
                                                                                     "seconds": 120}),
    "harvest 3: not ready: no AppDelegate yet": ("harvest_note", {"seq": 3, "text": "not ready: no AppDelegate yet"}),
    "harvest off: the recorder is dormant, every further command is refused": ("harvest_off", None),
    "harvest segment off: the harvest feature needs the replay feature": ("harvest_off", None),
}


def test_harvest_lines_parse():
    for line, (kind, data) in LINES.items():
        e = P.parse_line("[2026-10-29 20:00:00] " + line)
        assert e.kind == kind, line
        if data is not None:
            assert e.data == data, line


def test_every_harvest_format_string_is_typed():
    from tests.btv.test_process import _c_formats, _render

    fmts = [f for f in _c_formats(_src()) if f.startswith("harvest")]
    assert len(fmts) >= 20
    for f in fmts:
        e = P.parse_line("[2026-10-29 20:00:00] " + _render(f))
        assert e is not None and e.kind.startswith("harvest_"), f


# ---- producer <-> drain mirror -----------------------------------------------------------------------------------
def _now(t_s: float) -> int:
    return 100_000_000_000 + int(t_s * 1e9)


def test_round_trip_through_a_real_segment_and_the_pace_rules():
    name = f"btdb_hrv_t{os.getpid() % 100000}"
    d = H.HarvestDrain.create(name, pid=4242)
    try:
        seg = H.HarvestSeg.attach(name)
        try:
            h = seg.header()
            assert seg.ready() and h.active and not h.dormant and h.pid == 4242 and h.n_slots == H.N_SLOTS
            s1 = seg.issue(H.LIST, category=3, filter=3, page=0, text="Pro One", now_ns=_now(0))
            c = seg.command(s1)
            assert (c.kind, c.category, c.filter, c.text, c.result) == (H.LIST, 3, 3, "Pro One", H.PENDING)
            assert d.tick(_now(0.05)) == 1 and seg.result(s1) == H.OK and seg.header().busy
            s2 = seg.issue(H.FETCH, text="DUAHLFW", now_ns=_now(0.1))
            d.tick(_now(0.15))
            assert seg.result(s2) == H.BUSY  # one request outstanding
            d.answer()
            s3 = seg.issue(H.FETCH, text="DUAHLFW", now_ns=_now(1.0))
            d.tick(_now(1.05))
            assert seg.result(s3) == H.TOO_SOON  # less than 5 s after the list request
            s4 = seg.issue(H.FETCH, text="DUAHLFW", now_ns=_now(5.2))
            d.tick(_now(5.25))
            assert seg.result(s4) == H.OK and seg.header().requests == 2
        finally:
            seg.close()
    finally:
        d.close()


def test_refusals():
    d = H.HarvestDrain(pid=1)
    seg = H.HarvestSeg(d.buf)
    cases = [(dict(kind=H.LIST, category=0), H.BAD_ARG), (dict(kind=H.LIST, category=5), H.BAD_ARG),
             (dict(kind=H.LIST, category=1, page=10), H.BAD_ARG), (dict(kind=H.FETCH, text="DU AH"), H.BAD_ARG),
             (dict(kind=H.FETCH, text=""), H.BAD_ARG)]
    t = 0.0
    for kw, want in cases:
        kind = kw.pop("kind")
        s = seg.issue(kind, now_ns=_now(t), **kw)
        d.tick(_now(t + 0.01))
        assert seg.result(s) == want, kw
        t += 0.1
    s = seg.issue(H.LIST, category=1, now_ns=_now(t - 11))  # issued 11 s ago
    d.tick(_now(t))
    assert seg.result(s) == H.STALE
    d.go_dormant()
    s = seg.issue(H.LIST, category=1, now_ns=_now(t))
    d.tick(_now(t + 0.01))
    assert seg.result(s) == H.DORMANT and seg.header().dormant
    with pytest.raises(H.HarvestRefused) as ei:
        seg.wait_done(s, 0.1)
    assert ei.value.dormant
    # a torn slot (crc mismatch) is refused as corrupt after TORN_TICKS ticks
    d2 = H.HarvestDrain(pid=1)
    seg2 = H.HarvestSeg(d2.buf)
    s = seg2.issue(H.LIST, category=2, now_ns=_now(0))
    off = H.OFF_CMDS + (s - 1) % H.N_SLOTS * H.CMD_SIZE
    d2.buf[off + H.C_PAGE] = 1  # changed after the crc
    for _ in range(H.TORN_TICKS - 1):
        assert d2.tick(_now(0.01)) == 0
    assert d2.tick(_now(0.01)) == 1 and seg2.result(s) == H.CORRUPT
    with pytest.raises(ValueError):
        H.pack_command(1, H.LIST, text="x" * H.TEXT_LEN)


def test_helpers(tmp_path):
    assert H.parse_lists("popular,trending/assault,LIVE/Prestige") == [(3, 1), (2, 3), (1, 2)]
    for bad in ("recent", "popular/fast", ""):
        with pytest.raises(ValueError):
            H.parse_lists(bad)
    assert H.valid_match_id("DUAHLFW") and H.valid_match_id("a-b_9") and not H.valid_match_id("a b")
    assert not H.valid_match_id("x" * 65) and not H.valid_match_id("é")
    rd = tmp_path / "replays"
    rd.mkdir()
    (rd / "AAA.btdbreplay").write_bytes(b"x")
    (rd / "BBB_1234abcd.btdbreplay").write_bytes(b"x")
    assert H.on_disk(rd, "AAA") and H.on_disk(rd, "BBB") and not H.on_disk(rd, "CCC")
    assert not H.on_disk(tmp_path / "missing", "AAA")
    assert H.room_ok({"room": "ZOMG_Club", "icon": ""}, "zomg,ceramic") is True
    assert H.room_ok({"room": "Lead_Club", "icon": "lead"}, "zomg,ceramic") is False
    assert H.room_ok({"room": "", "icon": ""}, "zomg") is None


# ---- the harvest loop against a fake game --------------------------------------------------------------------------
class FakeGame:
    """The game + dylib: a Python drain on a plain buffer, a recorder.log the fake writes, a clock that only moves
    when the loop sleeps; a list answers 1 s after the request, a fetch 2 s after."""

    def __init__(self, traces: Path, entries: dict[tuple[str, str, int], list[dict]], *, answer_fetch: bool = True,
                 armed: bool = True, fetch_answer=None, t0: float = 0.0, stop_at: float | None = None):
        """``entries`` values may be ``f(t) -> list`` (a list that changes over time); ``fetch_answer(id, n) ->
        "ok" | "nk_error" | "empty"`` (n = the n-th fetch of that id, from 1); ``stop_at``: the stop file appears then."""
        self.traces = traces
        self.t = t0
        self.fetch_answer = fetch_answer
        self.fetch_counts: dict[str, int] = {}
        self.stop_at = stop_at
        self.logpath = traces / "recorder.log"
        self.entries = entries
        self.answer_fetch = answer_fetch
        self.armed = armed
        self.drain = H.HarvestDrain(pid=4242, execute=self.execute)
        self.due: list[tuple[float, list[str], bool]] = []
        self.requests: list[tuple[str, float]] = []
        self.quit_how = None
        self.pid = 4242
        self.log = P.RecorderLog(self.logpath)

    # clock / sleep
    def clock(self) -> float:
        return self.t

    def now_ns(self) -> int:
        return _now(self.t)

    def sleep(self, s: float) -> None:
        self.t += max(float(s), 0.01)
        if self.stop_at is not None and self.t >= self.stop_at:
            (self.traces / "STOP").write_text("")
        self.drain.tick(_now(self.t))
        for item in list(self.due):
            at, lines, ans = item
            if at <= self.t:
                self.due.remove(item)
                if ans:
                    self.drain.answer()
                self.write(*lines)

    def write(self, *lines: str) -> None:
        with self.logpath.open("a", encoding="utf-8") as f:
            for ln in lines:
                f.write(f"[2026-10-29 20:00:00] {ln}\n")

    # the dylib
    def execute(self, c: H.Command) -> int:
        if c.kind == H.LIST:
            cat, filt = H.CATEGORY_NAMES[c.category], H.FILTER_NAMES[c.filter or 1]
            self.requests.append((f"list {cat}/{filt} {c.page}", self.t))
            self.write(f"harvest list {cat}/{filt} page {c.page} requested (limit 100, offset {c.page * 100}, "
                       f"search '{c.text}')")
            got = self.entries.get((cat, filt, c.page), [])
            if callable(got):
                got = got(self.t)
            lines = [f"harvest list {cat}/{filt} page {c.page}: {len(got)} entries"]
            for e in got:
                lines.append(f"harvest entry {e['id']} map=offside players='{e.get('p0', 'a')}' vs 'b' "
                             f"room='{e.get('room', '')}' icon='' mode='{e.get('mode', 'Assault')}' "
                             f"state={e.get('state', 'finished')} live={1 if e.get('state') == 'running' else 0} "
                             f"dur=600 views=1 likes=2 created={e.get('created', 3)}")
            self.due.append((self.t + 1.0, lines, True))
        else:
            self.requests.append((f"fetch {c.text}", self.t))
            self.write(f"harvest fetch {c.text} requested")
            n = self.fetch_counts[c.text] = self.fetch_counts.get(c.text, 0) + 1
            how = self.fetch_answer(c.text, n) if self.fetch_answer is not None else "ok"
            if how != "ok":  # the server has no file (yet): an NK error / an empty download, nothing written
                self.due.append((self.t + 1.0, [f"replay {c.text} bytes=0 map=offside players='a' vs 'b' room='' "
                                                f"icon=''", "replay skipped: 0 bytes (empty download)",
                                                f"harvest fetch {c.text} done: bytes=0 "
                                                f"nk_error={1 if how == 'nk_error' else 0} listed=1"], True))
            elif self.answer_fetch:
                path = self.traces / "replays" / f"{c.text}.btdbreplay"
                path.parent.mkdir(exist_ok=True)
                path.write_bytes(b"replay")
                self.due.append((self.t + 2.0, [f"replay {c.text} bytes=6 map=offside players='a' vs 'b' room='' "
                                                f"icon=''", f"replay saved {path} sha256=abcd",
                                                f"harvest fetch {c.text} done: bytes=6 nk_error=0 listed=1"], True))
        return H.OK

    # the process
    def launch(self) -> "FakeGame":
        self.write("recorder loaded into pid 4242 image /x/BTDB-Steam",
                   f"hooks armed: slide=0x1000 every=1 zlevel=1 allow_online=0 dir={self.traces}",
                   f"replay hook armed (DownloadedReplay callback): files to {self.traces}/replays")
        if self.armed:
            self.write("harvest btdb_harvest armed (15-slot command ring, 4096 bytes, drain every 50 ms on the main "
                       "run loop)", "harvest drain running: main_thread=1")
        else:
            self.write("harvest segment off: the harvest feature needs the replay feature")
        return self

    def alive(self) -> bool:
        return self.quit_how is None

    def quit(self, grace_s: float = 10.0) -> str:
        self.quit_how = "term"
        return "term"

    def wait_recorder_ready(self, timeout_s: float = 20.0):
        return P.ReadyResult(True)

    def attach(self, name: str) -> H.HarvestSeg:
        assert name == "btdb_harvest"
        return H.HarvestSeg(self.drain.buf)


def _harvester(game: FakeGame, cfg: H.HarvestConfig, log=None):
    from bloonsim.btv.session import SessionLog

    log = log or SessionLog(None)
    return H.Harvester(cfg, launch=game.launch, attach=game.attach, log=log, sleep=game.sleep, clock=game.clock,
                       now_ns=game.now_ns, wall=game.clock), log


ENTRIES = {
    ("Popular", "Any", 0): [{"id": "AAA", "room": "ZOMG_Club"}, {"id": "BBB", "room": "Lead_Club"},
                            {"id": "LIV", "state": "running"}, {"id": "OLD"}],
    ("Trending", "Assault", 0): [{"id": "AAA"}, {"id": "CCC"}],
}


def test_dry_lists_and_fetches_nothing(tmp_path):
    game = FakeGame(tmp_path, ENTRIES)
    (tmp_path / "replays").mkdir()
    (tmp_path / "replays" / "OLD.btdbreplay").write_bytes(b"x")
    cfg = H.HarvestConfig(traces=tmp_path, lists=[(3, 1), (2, 3)], dry=True)
    h, log = _harvester(game, cfg)
    s = h.run()
    assert s["exit"] == H.EXIT_OK and s["lists"] == 2 and s["entries"] == 5 and s["fetched"] == 0
    assert s["candidates"] == 3  # AAA, BBB, CCC (LIV running, OLD on disk)
    assert [r for r, _ in game.requests] == ["list Popular/Any 0", "list Trending/Assault 0"]
    assert game.requests[1][1] - game.requests[0][1] >= cfg.list_pace_s
    assert game.quit_how == "term"
    skips = {r["match_id"]: r["why"] for r in log.kinds("skip")}
    assert skips == {"LIV": "live", "OLD": "on disk"}
    assert log.kinds("list")[0]["ids"] == ["AAA", "BBB", "LIV", "OLD"]


def test_fetches_paced_with_room_filter_and_cap(tmp_path):
    game = FakeGame(tmp_path, ENTRIES)
    cfg = H.HarvestConfig(traces=tmp_path, lists=[(3, 1), (2, 3)], rooms="zomg", max_fetches=2, pace_s=25.0)
    h, log = _harvester(game, cfg)
    s = h.run()
    # BBB is in a non-matching room; AAA (ZOMG) and CCC (no room: kept) are fetched, LIV / OLD... OLD is new here
    fetched = [r for r, _ in game.requests if r.startswith("fetch")]
    assert fetched == ["fetch AAA", "fetch OLD"] and s["fetched"] == 2 and s["saved"] == 2
    times = [t for r, t in game.requests]
    assert all(b - a >= 5.0 for a, b in zip(times, times[1:]))  # the dylib's floor, never hit
    ft = [t for r, t in game.requests if r.startswith("fetch")]
    assert ft[1] - ft[0] >= cfg.pace_s
    rows = log.kinds("fetch")
    assert rows[0]["saved"].endswith("AAA.btdbreplay") and rows[0]["done"] and rows[0]["bytes"] == 6
    assert {r["match_id"] for r in log.kinds("skip")} == {"BBB", "LIV"}


def test_fetch_timeout_is_logged_and_the_loop_goes_on(tmp_path):
    game = FakeGame(tmp_path, {("Popular", "Any", 0): [{"id": "AAA"}, {"id": "BBB"}]}, answer_fetch=False)
    cfg = H.HarvestConfig(traces=tmp_path, lists=[(3, 1)], fetch_timeout_s=30.0)

    real_execute = game.execute

    def execute(c):  # the dylib frees the request itself after its timeout; here: answer silently after 20 s
        r = real_execute(c)
        if c.kind == H.FETCH:
            game.due.append((game.t + 20.0, [], True))
        return r

    game.drain.execute = execute
    h, log = _harvester(game, cfg)
    s = h.run()
    assert s["fetched"] == 2 and s["timeouts"] == 2 and s["saved"] == 0
    assert all(r.get("timeout") for r in log.kinds("fetch"))


def test_stop_file_and_unarmed_segment(tmp_path):
    game = FakeGame(tmp_path, ENTRIES)
    cfg = H.HarvestConfig(traces=tmp_path, lists=[(3, 1)])
    (tmp_path / "STOP").write_text("")
    h, log = _harvester(game, cfg)
    s = h.run()
    assert s["stopped"] and game.requests == [] and s["exit"] == H.EXIT_OK
    (tmp_path / "STOP").unlink()
    game2 = FakeGame(tmp_path, ENTRIES, armed=False)
    h2, _ = _harvester(game2, cfg)
    s2 = h2.run()
    assert s2["exit"] == H.EXIT_FAILED and "not armed" in s2["error"] and game2.quit_how == "term"


def test_not_ready_is_retried(tmp_path):
    game = FakeGame(tmp_path, ENTRIES)
    real_execute = game.execute
    calls = {"n": 0}

    def execute(c):  # the first two commands: the game has not loaded its BTV settings yet
        calls["n"] += 1
        return H.NOT_READY if calls["n"] <= 2 else real_execute(c)

    game.drain.execute = execute
    cfg = H.HarvestConfig(traces=tmp_path, lists=[(3, 1)], dry=True)
    h, log = _harvester(game, cfg)
    s = h.run()
    assert s["exit"] == H.EXIT_OK and s["entries"] == 4 and len(log.kinds("refused")) == 2


class _FakeCaffeinate:
    def __init__(self) -> None:
        self.pids: list[int] = []
        self.terminated = 0
        self.exited = False

    def __call__(self, pid: int):
        self.pids.append(pid)
        return self

    def poll(self):
        return 0 if self.exited else None

    def terminate(self) -> None:
        self.terminated += 1


def test_keep_awake_runs_for_the_game_pid_and_is_stopped_at_quit(tmp_path):
    game = FakeGame(tmp_path, ENTRIES)
    caf = _FakeCaffeinate()
    h, log = _harvester(game, H.HarvestConfig(traces=tmp_path, lists=[(3, 1)], dry=True))
    h._keep_awake = caf
    s = h.run()
    assert s["exit"] == H.EXIT_OK and caf.pids == [game.pid] and caf.terminated == 1 and h.awake_proc is None
    row = log.kinds("awake")[0]
    assert row["ok"] is True and row["pid"] == game.pid
    # --no-awake / awake=False: never started; a keep-awake that cannot start is logged, the run goes on
    game2 = FakeGame(tmp_path, ENTRIES)
    caf2 = _FakeCaffeinate()
    h2, log2 = _harvester(game2, H.HarvestConfig(traces=tmp_path, lists=[(3, 1)], dry=True, awake=False))
    h2._keep_awake = caf2
    assert h2.run()["exit"] == H.EXIT_OK and caf2.pids == [] and log2.kinds("awake") == []
    game3 = FakeGame(tmp_path, ENTRIES)
    h3, log3 = _harvester(game3, H.HarvestConfig(traces=tmp_path, lists=[(3, 1)], dry=True))
    h3._keep_awake = lambda pid: None
    assert h3.run()["exit"] == H.EXIT_OK and log3.kinds("awake")[0]["ok"] is False
    assert H.HarvestConfig(traces=tmp_path).awake is True
    assert H.real_harvester(H.HarvestConfig(traces=tmp_path), log)._keep_awake is H.caffeinate


def test_cli_harvest(tmp_path, capsys):
    from bloonsim.btv.__main__ import main

    game = FakeGame(tmp_path, ENTRIES)
    made = {}

    def factory(cfg, log):
        made["cfg"] = cfg
        return H.Harvester(cfg, launch=game.launch, attach=game.attach, log=log, sleep=game.sleep, clock=game.clock,
                           now_ns=game.now_ns)

    rc = main(["harvest", "--dry", "--lists", "popular/any", "--traces", str(tmp_path), "--log",
               str(tmp_path / "h.jsonl"), "--quiet", "--rooms", "pro", "--pace-s", "1", "--no-awake"],
              harvester=factory)
    assert rc == 0
    assert made["cfg"].awake is False
    cfg = made["cfg"]
    assert cfg.lists == [(3, 1)] and cfg.dry and cfg.pace_s == H.MIN_GAP_S + 1.0  # floor above the dylib's 5 s
    assert "zomg" in cfg.rooms
    out = json.loads(capsys.readouterr().out)
    assert out["entries"] == 4
    rows = [json.loads(ln) for ln in (tmp_path / "h.jsonl").read_text().splitlines()]
    assert rows[-1]["kind"] == "summary"
    assert main(["harvest", "--lists", "recent", "--traces", str(tmp_path), "--quiet",
                 "--log", str(tmp_path / "x.jsonl")], harvester=factory) == 2
    assert cfg.hide == "invisible"  # btv-invisible: ordered in below the desktop (policy made the game quit)


# ---- btv-hide: the hidden game window (BTDB_HIDE) ------------------------------------------------------------------
OFFSCREEN_SLIVER = ("hide offscreen: applied (window 72497 moved from (0.0, 0.0) to frame (-1049.0, -742.0, 1089.0, "
                    "770.0): on screen 40x28 px (sliver), visible=1; activation policy 0; App Nap held off)")
INVISIBLE_LINE = ("hide invisible: applied (window 72497 level -2147483628 (desktop - 1), behavior 0x51, frame "
                  "(-1049.0, -742.0, 1089.0, 770.0): on screen 40x28 px (sliver), visible=1, occlusion 0 (visible bit "
                  "0); activation policy 0; App Nap held off)")
POLICY_WARNING = ("hide policy: warning (this game quits when its window is ordered out: on 2026-10-29 21:06 it exited "
                  "within the second of the order-out; use invisible)")
HIDE_LINES = {
    "hide policy: applied (window 1234 ordered out: visible=0; activation policy 2; App Nap held off)":
        ("hide", {"mode": "policy", "ok": True,
                  "note": "window 1234 ordered out: visible=0; activation policy 2; App Nap held off"}),
    "hide offscreen: failed (window 7 moved from (0.0, 0.0) to frame (0.0, 0.0, 1280.0, 800.0), visible=1)":
        ("hide", {"mode": "offscreen", "ok": False,
                  "note": "window 7 moved from (0.0, 0.0) to frame (0.0, 0.0, 1280.0, 800.0), visible=1",
                  "frame": (0.0, 0.0, 1280.0, 800.0), "visible": True}),
    # btv-invisible: the clamp of 2026-10-29 21:15 counts as off screen (a 40x28 px sliver)
    OFFSCREEN_SLIVER:
        ("hide", {"mode": "offscreen", "ok": True,
                  "note": "window 72497 moved from (0.0, 0.0) to frame (-1049.0, -742.0, 1089.0, 770.0): on screen "
                          "40x28 px (sliver), visible=1; activation policy 0; App Nap held off",
                  "frame": (-1049.0, -742.0, 1089.0, 770.0), "on_screen": (40, 28), "off_screen": True,
                  "visible": True}),
    "hide offscreen: failed (window 7 moved from (0.0, 0.0) to frame (-200.0, -100.0, 1089.0, 770.0): on screen "
    "889x670 px (NOT off screen), visible=1; after 2 attempts)":
        ("hide", {"mode": "offscreen", "ok": False,
                  "note": "window 7 moved from (0.0, 0.0) to frame (-200.0, -100.0, 1089.0, 770.0): on screen 889x670 "
                          "px (NOT off screen), visible=1; after 2 attempts",
                  "frame": (-200.0, -100.0, 1089.0, 770.0), "on_screen": (889, 670), "off_screen": False,
                  "visible": True}),
    INVISIBLE_LINE:
        ("hide", {"mode": "invisible", "ok": True,
                  "note": INVISIBLE_LINE[len("hide invisible: applied ("):-1],
                  "level": -2147483628, "level_name": "desktop - 1", "frame": (-1049.0, -742.0, 1089.0, 770.0),
                  "on_screen": (40, 28), "off_screen": True, "visible": True, "occlusion": 0,
                  "occlusion_visible": False}),
    "hide invisible: applied (re-applied 1: window 9 level -2147483608 (desktop icon - 1), behavior 0x51, frame "
    "(-1049.0, -742.0, 1089.0, 770.0): on screen 40x28 px (sliver), visible=1, occlusion 0x2 (visible bit 1))":
        ("hide", {"mode": "invisible", "ok": True,
                  "note": "re-applied 1: window 9 level -2147483608 (desktop icon - 1), behavior 0x51, frame "
                          "(-1049.0, -742.0, 1089.0, 770.0): on screen 40x28 px (sliver), visible=1, occlusion 0x2 "
                          "(visible bit 1)",
                  "level": -2147483608, "level_name": "desktop icon - 1", "frame": (-1049.0, -742.0, 1089.0, 770.0),
                  "on_screen": (40, 28), "off_screen": True, "visible": True, "occlusion": 2,
                  "occlusion_visible": True}),
    POLICY_WARNING:
        ("hide_warning", {"mode": "policy", "note": POLICY_WARNING[len("hide policy: warning ("):-1]}),
    "hide hide: applied (re-applied 2: [NSApp hide:nil] window 7: hidden=1 visible=0)":
        ("hide", {"mode": "hide", "ok": True, "note": "re-applied 2: [NSApp hide:nil] window 7: hidden=1 visible=0"}),
    "hide none: failed (BTDB_HIDE 'x' is not none, policy, hide, offscreen or invisible: the window is left as it is)":
        ("hide", {"mode": "none", "ok": False,
                  "note": "BTDB_HIDE 'x' is not none, policy, hide, offscreen or invisible: the window is left as it "
                          "is"}),
    "hide pump on: no CApp::DrawView for 250 ms (frame 912): CCurlHttpRequestManager::Process at 60 Hz":
        ("hide_pump", {"on": True,
                       "note": "no CApp::DrawView for 250 ms (frame 912): CCurlHttpRequestManager::Process at 60 Hz"}),
    "hide pump off: the game's frame runs again (CApp::DrawView 913), 42 pumped updates":
        ("hide_pump", {"on": False, "note": "the game's frame runs again (CApp::DrawView 913), 42 pumped updates"}),
}


def test_hide_lines_parse_and_every_hide_format_is_typed():
    from tests.btv.test_process import _c_formats, _render

    for line, (kind, data) in HIDE_LINES.items():
        e = P.parse_line("[2026-10-29 20:00:00] " + line)
        assert (e.kind, e.data) == (kind, data), line
    fmts = [f for f in _c_formats(_src()) if f.startswith("hide")]
    assert len(fmts) >= 12
    kinds = set()
    for f in fmts:
        e = P.parse_line("[2026-10-29 20:00:00] " + _render(f))
        assert e is not None and e.kind in ("hide", "hide_pump", "hide_warning"), f
        kinds.add(e.kind)
    assert kinds == {"hide", "hide_pump", "hide_warning"}
    # every applied / failed / warning line names the mode first and puts the detail in parentheses
    for f in fmts:
        if not f.startswith("hide pump"):
            assert re.match(r"^hide (%s|none|policy|hide|offscreen|invisible): (applied|failed|warning) \(.*\)$", f), f
    # the window state is parsed only for the modes that move the window (policy's "visible=0" stays a note)
    assert set(P.parse_line("[2026-10-29 20:00:00] " + next(iter(HIDE_LINES))).data) == {"mode", "ok", "note"}
    assert set(H.WINDOW_KEYS) == set(HIDE_LINES[INVISIBLE_LINE][1]) - {"mode", "ok", "note"}


def test_invisible_and_offscreen_notes_match_the_source():
    """The notes the dylib writes (snprintf in hide_apply / hide_is_off, not logf formats) carry the fields the
    parser reads, in the order and spelling of the source."""
    src = _src()
    ap = re.sub(r'"\s*\n\s*"', "", _fn(src, "bool hide_apply(", "void hide_pump("))  # adjacent literals joined
    assert ('"window %ld level %ld (%s), behavior %#lx, frame (%.1f, %.1f, %.1f, %.1f): %s, visible=%d, '
            'occlusion %#lx (visible bit %d)"') in ap
    assert '"window %ld moved from (%.1f, %.1f) to frame (%.1f, %.1f, %.1f, %.1f): %s, visible=%d"' in ap
    assert '"on screen %.0fx%.0f px (%s)", bw, bh, !sliver ? "NOT off screen" : bw > 0 ? "sliver" : "none"' in src
    assert 'names[2] = {"desktop - 1", "desktop icon - 1"}' in ap


def test_hide_modes_and_safety_rules_in_the_source():
    src = _src()
    assert 'kHideNames[] = {"none", "policy", "hide", "offscreen", "invisible"}' in src
    lt = P.launcher()
    assert lt.HIDE_MODES == H.HIDE_MODES == ("none", "policy", "hide", "offscreen", "invisible")
    assert H.DEFAULT_HIDE == "invisible"
    assert 'getenv("BTDB_HIDE")' in src
    op = _fn(src, "void hide_open()", "void hide_close()")
    assert "CFRunLoopAddTimer(CFRunLoopGetMain(), t, kCFRunLoopCommonModes)" in op and "&hide_tick" in op
    assert op.index("if (mode == kHideNone) {") < op.index("CFRunLoopTimerCreate(")  # none: no timer at all
    tick = _fn(src, "void hide_tick(", "void hide_open()")
    # dormant rule: before any AppKit call or game call, the tick returns once dormant or in a live match
    first = tick.index("if (g_dormant || g_live_online) {")
    for call in ("hide_find(", "setActivationPolicy:", "hide_apply(", "hide_pump("):
        assert first < tick.index(call), call
    assert "pthread_main_np() != 1" in tick
    ap = _fn(src, "bool hide_apply(", "void hide_pump(")
    for s in ('sel("orderOut:")', 'sel("hide:")'):
        assert s in ap, s
    assert "kHidePolicyProhibited = 2;" in src  # NSApplicationActivationPolicyProhibited
    # btv-invisible: the window stays ordered in (nothing orders it out or hides the app) below the desktop picture
    inv = ap[ap.index("case kHideInvisible: {"):]
    for s in ('dlsym(RTLD_DEFAULT, "CGWindowLevelForKey")', "for_key(kHideDesktopLevelKey)) - 1",
              "for_key(kHideDesktopIconLevelKey)) - 1", 'sel("setLevel:")', 'sel("setCollectionBehavior:")',
              'sel("setHidesOnDeactivate:"), 0', 'sel("occlusionState")', "hide_move_off(win)"):
        assert s in inv, s
    for s in ('"orderOut:"', '"hide:"', "setActivationPolicy"):
        assert s not in inv, s
    assert "kHideDesktopLevelKey = 2, kHideDesktopIconLevelKey = 18;" in src  # CGWindowLevelKey values
    assert "kHideBehaviorSet = (1ul << 0) | (1ul << 4) | (1ul << 6);" in src  # all Spaces | Stationary | IgnoresCycle
    assert "kHideOcclusionVisible = 1ul << 1;" in src
    # the clamp: a part at most 64 px wide or tall is off screen; the same clamped frame twice ends the attempts
    mv = _fn(src, "HideMove hide_move_off(", "bool hide_apply(")
    assert 'sel("setFrameOrigin:")' in mv and "if (m.off) return m;" in mv
    assert "if (g_hide.same >= kHideSameResults && hide_same(m.from, g_hide.last)) return m;" in mv
    assert "kHideSliverPx = 64.0;" in src and "kHideSameResults = 2;" in src
    assert "if (w > kHideSliverPx && h > kHideSliverPx) sliver = false;" in _fn(src, "bool hide_is_off(",
                                                                               "struct HideMove")
    assert "(g_hide.mode == kHideOffscreen && g_hide.same >= kHideSameResults)" in tick
    # policy: still applied as asked, with the warning that this game quits
    op_policy = op[op.index("if (mode == kHidePolicy)"):op.index("CFRunLoopTimerCreate(")]
    assert '"hide policy: warning (this game quits when its window is ordered out' in op_policy
    assert "i < kHideNumModes" in op
    # the pump: harvest only, never refusing (dormant / live match), only while the frame is stalled, only on the
    # verified objects, and it calls the game's own HTTP update (nothing of ours goes to the network)
    pump = _fn(src, "void hide_pump(", "void hide_tick(")
    assert "if (!g_feat_harvest || !g_hrv.seg || g_hide.pump_broken || !capp || harvest_refusing()) return;" in pump
    # every mode with a timer (invisible included) arms the pump once frames stop: the pump is not mode-gated and the
    # tick calls it after the window steps, whatever their outcome
    assert "g_hide.mode" not in pump and "kHide" in pump  # (kHideStallNs only)
    assert tick.index("hide_pump(capp, now);") > tick.rindex("hide_apply(")
    assert "rd<uint32_t>(capp, APP_FRAMES)" in pump and "kHideStallNs" in pump
    checks = pump.index("slid(D_vtable_for_CCurlHttpRequestManager) + 0x10")
    assert checks < pump.index("reinterpret_cast<void (*)(void*)>(slid(CALL_CCurlHttpRequestManager_Process))")
    assert "rd<uintptr_t>(vt, 0x20) != slid(CALL_CCurlHttpRequestManager_Process)" in pump
    init = _fn(src, "void recorder_init()", "__attribute__((destructor))")
    assert init.index("harvest_open();") < init.index("hide_open();")
    assert "hide_close();" in _fn(src, "void recorder_fini()", "struct RecorderInit")
    # the layout the pump reads is generated and statically verified (gen_layout hide.* evidence)
    gl = GEN_LAYOUT.read_text(encoding="utf-8")
    assert '"APP": {"SCREEN_MANAGER": 0x38, "GSP": 0x298, "HTTP": 0xA0, "FRAMES": 0xFC}' in gl
    assert '"CCurlHttpRequestManager_Process": (0x10088B49E, "CCurlHttpRequestManager::Process()")' in gl
    for row in ("hide.http_store", "hide.frame_count", "hide.frame_http_process", "hide.http_nk_store",
                "hide.process_complete", "hide.file_complete", "hide.list_manager_cb"):
        assert f'("{row}", 0x' in gl, row
    for api in ("curl_", "NSURLSession", "CFHTTP", "socket(", "connect("):
        assert api not in src, api


def test_launcher_hide_env(monkeypatch):
    lt = P.launcher()
    base = {"PATH": "/bin", "BTDB_HIDE": "hide"}  # inherited: never passed on
    env = lt.build_env("/tmp/t", 1, "btdb_live", True, base=base, features=H.HARVEST_FEATURES)
    assert "BTDB_HIDE" not in env and env["BTDB_TRACE_FEATURES"] == "replay,harvest"
    for mode in H.HIDE_MODES:
        env = lt.build_env("/tmp/t", 1, "btdb_live", True, base=base, features=H.HARVEST_FEATURES, hide=mode)
        assert env["BTDB_HIDE"] == mode
    assert lt.build_env("/tmp/t", 1, "btdb_live", True, base={}, hide=" Policy ")["BTDB_HIDE"] == "policy"
    with pytest.raises(ValueError, match="one of"):
        lt.build_env("/tmp/t", 1, "btdb_live", True, base={}, hide="bogus")
    assert lt.build_env("/tmp/t", 1, "btdb_live", True, base={}, hide="invisible")["BTDB_HIDE"] == "invisible"
    with pytest.raises(ValueError, match="recorder"):
        lt.build_env("/tmp/t", 1, "btdb_live", False, base=base, hide="policy")
    env = lt.build_env("/tmp/t", 1, "btdb_live", False, base=base)  # no recorder: nothing of the dylib's
    assert "BTDB_HIDE" not in env and env["BTDB_TRACE_DISABLE"] == "1"
    with pytest.raises(ValueError):
        lt.launch("/tmp/t", 1, "btdb_live", False, hide="policy")  # refused before anything starts
    assert "BTDB_HIDE" in (lt.__doc__ or "")


def test_real_harvester_launches_with_hide(tmp_path, monkeypatch):
    seen = {}

    def fake_launch(**kw):
        seen.update(kw)
        raise RuntimeError("stop here")

    monkeypatch.setattr(P, "launch", fake_launch)
    from bloonsim.btv.session import SessionLog

    for mode in ("policy", "offscreen", "invisible"):
        h = H.real_harvester(H.HarvestConfig(traces=tmp_path, hide=mode), SessionLog(None))
        with pytest.raises(RuntimeError):
            h._launch()
        assert seen["hide"] == mode and seen["features"] == "replay,harvest" and seen["recorder"] is True
    h = H.real_harvester(H.HarvestConfig(traces=tmp_path), SessionLog(None))  # the default
    with pytest.raises(RuntimeError):
        h._launch()
    assert seen["hide"] == "invisible"
    with pytest.raises(ValueError):
        H.HarvestConfig(traces=tmp_path, hide="bogus")


def test_session_logs_the_hide_lines(tmp_path, capsys):
    from bloonsim.btv.__main__ import main

    game = FakeGame(tmp_path, ENTRIES)
    real_launch = game.launch

    def launch():
        g = real_launch()
        g.write("hide policy: applied (window 1234 ordered out: visible=0; activation policy 2; App Nap held off)",
                "hide pump on: no CApp::DrawView for 250 ms (frame 912): CCurlHttpRequestManager::Process at 60 Hz")
        return g

    game.launch = launch
    made = {}

    def factory(cfg, log):
        made["cfg"] = cfg
        return H.Harvester(cfg, launch=game.launch, attach=game.attach, log=log, sleep=game.sleep, clock=game.clock,
                           now_ns=game.now_ns)

    rc = main(["harvest", "--dry", "--lists", "popular/any", "--traces", str(tmp_path), "--log",
               str(tmp_path / "h.jsonl"), "--quiet", "--hide", "offscreen"], harvester=factory)
    assert rc == 0 and made["cfg"].hide == "offscreen"
    out = json.loads(capsys.readouterr().out)
    assert out["hide"] == {"mode": "offscreen", "ok": True, "lines": 1,
                           "note": "window 1234 ordered out: visible=0; activation policy 2; App Nap held off"}
    assert (out["pump_on"], out["pump_off"]) == (1, 0)
    rows = [json.loads(ln) for ln in (tmp_path / "h.jsonl").read_text().splitlines()]
    assert rows[0]["kind"] == "launched" and rows[0]["hide"] == "offscreen"
    events = [r.get("event") for r in rows if r["kind"] == "recorder"]
    assert "hide" in events and "hide_pump" in events
    with pytest.raises(SystemExit):
        main(["harvest", "--hide", "bogus", "--traces", str(tmp_path), "--quiet"], harvester=factory)


def test_session_reads_the_invisible_window_state(tmp_path, capsys):
    """btv-invisible: the default --hide is invisible; the summary carries the parsed window state of the last hide
    line and the dylib's policy warning."""
    from bloonsim.btv.__main__ import main

    game = FakeGame(tmp_path, ENTRIES)
    real_launch = game.launch

    def launch():
        g = real_launch()
        g.write(POLICY_WARNING, INVISIBLE_LINE)
        return g

    game.launch = launch
    made = {}

    def factory(cfg, log):
        made["cfg"] = cfg
        return H.Harvester(cfg, launch=game.launch, attach=game.attach, log=log, sleep=game.sleep, clock=game.clock,
                           now_ns=game.now_ns)

    rc = main(["harvest", "--dry", "--lists", "popular/any", "--traces", str(tmp_path), "--log",
               str(tmp_path / "h.jsonl"), "--quiet"], harvester=factory)
    assert rc == 0 and made["cfg"].hide == H.DEFAULT_HIDE == "invisible"
    out = json.loads(capsys.readouterr().out)
    hide = out["hide"]
    assert hide["mode"] == "invisible" and hide["ok"] is True and hide["lines"] == 1
    assert hide["window"] == {"level": -2147483628, "level_name": "desktop - 1",
                              "frame": [-1049.0, -742.0, 1089.0, 770.0], "on_screen": [40, 28], "off_screen": True,
                              "visible": True, "occlusion": 0, "occlusion_visible": False}
    assert hide["warnings"] == [POLICY_WARNING[len("hide policy: warning ("):-1]]
    rows = [json.loads(ln) for ln in (tmp_path / "h.jsonl").read_text().splitlines()]
    rec = {r["event"]: r for r in rows if r["kind"] == "recorder" and r.get("event", "").startswith("hide")}
    assert rec["hide"]["level"] == -2147483628 and rec["hide"]["off_screen"] is True
    assert rec["hide_warning"]["mode"] == "policy"


# ---- btv-livewatch: the live watch (--watch-live) ------------------------------------------------------------------
PRO = {"id": "PROLIV", "room": "ZOMG_Club", "mode": "Arena", "state": "running", "created": 1000}
LOW = {"id": "LOWLIV", "room": "Lead_Club", "mode": "Arena", "state": "running", "created": 1001}
CARD = {"id": "CARDLIV", "room": "CardBattle_Ceramic", "mode": "CardBattle", "state": "running", "created": 1002}
NEXT = {"id": "NEXTLIV", "room": "Rainbow", "mode": "Arena", "state": "running", "created": 2000}


def _watch_cfg(tmp_path, **kw):
    base = dict(traces=tmp_path, lists=[(3, 1)], rooms="zomg,ceramic", watch_live=True, watch_s=900.0,
                live_poll_s=120.0, every_s=900.0, settle_s=90.0, pace_s=25.0)
    base.update(kw)
    return H.HarvestConfig(**base)


def _requests_paced(game, gap):
    times = [t for _, t in game.requests]
    return all(b - a >= gap - 1e-6 for a, b in zip(times, times[1:]))


def test_watch_changing_live_list_pending_fetched_after_it_ended(tmp_path):
    def live(t):  # PRO runs until ~300 s; one poll answers no entries (an NK error): it must not end anything
        if t < 300:
            return [PRO, LOW, CARD]
        if t < 420:
            return []
        return [NEXT]

    game = FakeGame(tmp_path, {("Live", "Any", 0): live,
                               ("Popular", "Any", 0): [{"id": "POPZ", "room": "ZOMG_Club"}, {"id": "POPL",
                                                                                           "room": "Lead"}]})
    cfg = _watch_cfg(tmp_path)
    h, log = _harvester(game, cfg)
    s = h.run()
    assert s["exit"] == H.EXIT_OK and s["stopped"] is None and game.quit_how == "term"
    seen = log.kinds("live_seen")
    assert [r["match_id"] for r in seen] == ["PROLIV"]  # Lead: not a pro room; CardBattle_Ceramic: not pro mode
    assert seen[0]["room"] == "ZOMG_Club" and seen[0]["players"] == ["a", "b"] and seen[0]["map"] == "offside"
    polls = log.kinds("live_poll")
    assert polls[0]["skipped"] == {"room": 1, "mode": 1}
    assert any(p["answered"] == [] for p in polls)  # the empty answer: no list counted as answered
    ended = log.kinds("live_ended")
    assert [r["match_id"] for r in ended] == ["PROLIV"] and ended[0]["pushed_out"] is False
    lists = [(r, t) for r, t in game.requests if r.startswith("list")]
    t_end = next(t for r, t in lists if r == "list Live/Any 0" and t >= 420)  # the first poll without PRO
    fetches = [(r, t) for r, t in game.requests if r.startswith("fetch")]
    assert [r for r, _ in fetches] == ["fetch POPZ", "fetch PROLIV"]
    assert dict(fetches)["fetch PROLIV"] >= t_end + cfg.settle_s
    lf = log.kinds("live_fetch")
    assert [(r["match_id"], r["attempt"], r["result"]) for r in lf] == [("PROLIV", 1, "ok")]
    # one request per pace_s, lists included; Popular listed once (every_s = the watch), Live every poll
    assert _requests_paced(game, cfg.pace_s)
    assert [r for r, _ in lists].count("list Popular/Any 0") == 1
    n_live = [r for r, _ in lists].count("list Live/Any 0")
    assert 6 <= n_live <= 8 and s["live_polls"] == n_live
    assert (s["live_seen"], s["live_fetched"], s["live_pending"], s["live_dropped"]) == (1, 1, 0, 0)
    pend = json.loads(cfg.pending_path().read_text())
    assert pend["version"] == H.PENDING_VERSION and pend["pending"] == {}
    assert log.kinds("watch_end")[0]["why"] == "watch time"


def test_watch_retries_with_growing_delays_then_drops(tmp_path):
    late = dict(PRO, id="LATE", created=1003)

    def live(t):
        return [PRO, late] if t < 100 else [NEXT]

    def answer(mid, n):  # PRO never has a file; LATE has one from its second attempt on
        return "nk_error" if mid == "PROLIV" else ("empty" if n == 1 else "ok")

    game = FakeGame(tmp_path, {("Live", "Any", 0): live}, fetch_answer=answer)
    cfg = _watch_cfg(tmp_path, lists=[(1, 1)], watch_s=2400.0)  # only the Live list
    h, log = _harvester(game, cfg)
    s = h.run()
    pro = [t for r, t in game.requests if r == "fetch PROLIV"]
    assert len(pro) == 4  # 1 + 3 retries
    gaps = [b - a for a, b in zip(pro, pro[1:])]
    for g, want in zip(gaps, cfg.live_retry_s):
        assert want <= g <= want + 2 * cfg.pace_s + 5
    rows = [(r["match_id"], r["attempt"], r["result"]) for r in log.kinds("live_fetch")]
    assert ("PROLIV", 4, "nk_error") in rows and ("LATE", 1, "empty") in rows and ("LATE", 2, "ok") in rows
    dropped = log.kinds("live_dropped")
    assert [r["match_id"] for r in dropped] == ["PROLIV"] and "4 attempts" in dropped[0]["why"]
    assert (s["live_fetched"], s["live_dropped"], s["live_pending"]) == (1, 1, 0)
    assert s["fetched"] == 6 and _requests_paced(game, cfg.pace_s)


def test_watch_pending_set_persists_across_two_harvesters(tmp_path):
    game = FakeGame(tmp_path, {("Live", "Any", 0): [PRO, LOW]})
    cfg = _watch_cfg(tmp_path, lists=[(1, 1)], watch_s=300.0)
    h, log = _harvester(game, cfg)
    s = h.run()
    assert s["live_pending"] == 1 and s["fetched"] == 0  # still running when the watch ended
    p = json.loads(cfg.pending_path().read_text())["pending"]
    assert list(p) == ["PROLIV"] and p["PROLIV"]["ended_at"] is None and p["PROLIV"]["room"] == "ZOMG_Club"
    assert p["PROLIV"]["created_ms"] == 1000 and p["PROLIV"]["lists"] == ["Live/Any"]
    # the restart (a new game, later): the match is over; the second watch fetches it without seeing it again
    game2 = FakeGame(tmp_path, {("Live", "Any", 0): [NEXT]}, t0=5000.0)
    h2, log2 = _harvester(game2, cfg)
    s2 = h2.run()
    assert log2.kinds("live_resume")[0]["pending"] == 1 and s2["live_seen"] == 0
    assert [r["match_id"] for r in log2.kinds("live_ended")] == ["PROLIV"]
    assert [r for r, _ in game2.requests if r.startswith("fetch")] == ["fetch PROLIV"]
    assert (s2["live_fetched"], s2["live_pending"]) == (1, 0)
    assert json.loads(cfg.pending_path().read_text())["pending"] == {}
    # a file that does not parse is kept aside and the watch starts empty
    cfg.pending_path().write_text("{not json")
    h3, log3 = _harvester(FakeGame(tmp_path, {}, t0=9000.0), _watch_cfg(tmp_path, lists=[(1, 1)], watch_s=60.0))
    h3.run()
    assert log3.kinds("live_pending_bad") and (tmp_path / "replays" / "pending_live.json.bad").read_text() == \
        "{not json"


def test_watch_stop_file_ends_the_watch(tmp_path):
    game = FakeGame(tmp_path, {("Live", "Any", 0): [PRO]}, stop_at=400.0)
    cfg = _watch_cfg(tmp_path, lists=[(1, 1)], watch_s=3600.0)
    h, log = _harvester(game, cfg)
    s = h.run()
    assert s["exit"] == H.EXIT_OK and s["stopped"] and "stop file" in s["stopped"] and game.quit_how == "term"
    assert all(t < 401.0 for _, t in game.requests) and game.t < 420.0
    assert s["live_pending"] == 1 and "PROLIV" in json.loads(cfg.pending_path().read_text())["pending"]
    assert log.kinds("quit") and log.rows[-1]["kind"] == "summary"


def test_watch_max_fetches_and_dry(tmp_path):
    entries = {("Live", "Any", 0): [PRO], ("Live", "Prestige", 0): [NEXT],
               ("Popular", "Any", 0): [{"id": "P1"}, {"id": "P2"}, {"id": "P3"}]}
    game = FakeGame(tmp_path, entries)
    cfg = _watch_cfg(tmp_path, lists=[(3, 1), (1, 2)], rooms="", max_fetches=2)
    h, log = _harvester(game, cfg)
    s = h.run()
    assert log.kinds("watch_end")[0]["why"] == "max fetches" and s["fetched"] == 2
    assert [r for r, _ in game.requests] == ["list Live/Any 0", "list Live/Prestige 0", "list Popular/Any 0",
                                             "fetch P1", "fetch P2"]
    # no --rooms: every live entry is pending, from both live lists
    assert {r["match_id"] for r in log.kinds("live_seen")} == {"PROLIV", "NEXTLIV"}
    (tmp_path / "dry").mkdir()
    game2 = FakeGame(tmp_path / "dry", {("Live", "Any", 0): lambda t: [PRO] if t < 100 else [LOW]})
    h2, log2 = _harvester(game2, _watch_cfg(tmp_path / "dry", lists=[(1, 1)], dry=True, watch_s=600.0))
    s2 = h2.run()
    assert not [r for r, _ in game2.requests if r.startswith("fetch")] and s2["live_seen"] == 1
    assert log2.kinds("live_ended") and s2["live_pending"] == 1  # ended and due, never fetched in a dry watch
    # each poll reads its own answer, not an earlier identical "Live/Any page 0: 1 entries" line
    assert [r["ids"] for r in log2.kinds("list")][:2] == [["PROLIV"], ["LOWLIV"]]


def test_mode_filter_and_the_pinned_non_pro_modes():
    from bloonsim.trace import dataset_tables as DT

    assert H.NON_PRO_MODES == DT.NON_PRO_MODES
    assert H.mode_ok({"mode": "Arena", "room": "Ceramic"}) and H.mode_ok({"mode": "Assault", "room": "Assault"})
    assert not H.mode_ok({"mode": "CardBattle", "room": "CardBattle_Ceramic"})
    assert not H.mode_ok({"mode": "", "room": "CardBattle_Ceramic_Club"}) and not H.mode_ok({"mode": "Defense"})
    cfg = H.HarvestConfig(traces="/tmp/x", lists=[(3, 1), (1, 2), (2, 1), (1, 1)])
    assert cfg.live_lists() == [(1, 1), (1, 2)] and cfg.other_lists() == [(3, 1), (2, 1)]
    assert H.Harvester.fetch_result({"done": True, "bytes": 5, "nk_error": False, "saved": None,
                                     "skipped": "/x/A.btdbreplay already holds these bytes"}) == "ok"
    assert H.Harvester.fetch_result({"done": False, "timeout": True}) == "timeout"
    assert H.Harvester.fetch_result({"done": True, "bytes": 9, "nk_error": True, "saved": "/x"}) == "nk_error"


def test_cli_watch_flags(tmp_path, capsys):
    from bloonsim.btv.__main__ import main

    game = FakeGame(tmp_path, {("Live", "Any", 0): [PRO]})
    made = {}

    def factory(cfg, log):
        made["cfg"] = cfg
        return H.Harvester(cfg, launch=game.launch, attach=game.attach, log=log, sleep=game.sleep, clock=game.clock,
                           now_ns=game.now_ns, wall=game.clock)

    rc = main(["harvest", "--watch-live", "--dry", "--watch-s", "300", "--lists", "popular,live/prestige",
               "--rooms", "pro", "--live-poll-s", "10", "--every-s", "1200", "--settle-s", "60", "--live-min-s",
               "600", "--live-retry-s", "300,600", "--traces", str(tmp_path), "--log", str(tmp_path / "w.jsonl"),
               "--quiet"], harvester=factory)
    assert rc == 0
    cfg = made["cfg"]
    assert cfg.watch_live and cfg.watch_s == 300.0 and cfg.live_poll_s == 30.0  # floor
    assert (cfg.every_s, cfg.settle_s, cfg.live_min_s, cfg.live_retry_s) == (1200.0, 60.0, 600.0, (300.0, 600.0))
    assert cfg.live_lists() == [(1, 1), (1, 2)] and cfg.other_lists() == [(3, 1)]
    out = json.loads(capsys.readouterr().out)
    assert {"live_seen", "live_fetched", "live_pending", "live_polls"} <= set(out) and out["live_seen"] == 1
    assert main(["harvest", "--watch-live", "--live-retry-s", "2m", "--traces", str(tmp_path), "--quiet",
                 "--log", str(tmp_path / "x.jsonl")], harvester=factory) == 2
    d = H.HarvestConfig(traces=tmp_path)
    assert (d.watch_s, d.live_poll_s, d.every_s, d.settle_s, d.live_retry_s) == (3600.0, 120.0, 900.0, 90.0,
                                                                                 (120.0, 300.0, 900.0))
