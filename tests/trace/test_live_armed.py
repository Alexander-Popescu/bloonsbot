"""Branch live-armed (docs/live/G3_PLAN_2026-10-21.md section 3.10): the recorder's matchmaking build.

Offline only: nothing here starts the game. The recorder side is pinned on its source (every matchmaking line sits
inside ``#if BTDB_MATCHMAKING_MODE``) and, when ``xcrun`` exists, on the preprocessor output of both builds. The
launcher is exercised with fake paths in ``tmp_path`` and a fake ``_spawn`` that never executes anything."""

from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from bloonsim.btv import process as P

ROOT = Path(__file__).resolve().parents[2]
TRACE = ROOT / "tools" / "trace"
RECORDER = TRACE / "recorder.cpp"
BUILD_PY = TRACE / "build.py"

#: identifiers / strings that exist only for the matchmaking build
MM_ONLY = ("g_allow_matchmaking", "g_live_matchmaking", "g_online_file", "BTDB_TRACE_ONLINE_FILE\")",
           "live online matchmaking (opt-in)", "bool mm =")


def _src() -> str:
    return RECORDER.read_text(encoding="utf-8")


def _fn(src: str, start: str, end: str) -> str:
    i = src.index(start)
    return src[i:src.index(end, i)]


def _mm_lines(src: str) -> list[bool]:
    """Per source line: True when it sits in the true branch of an ``#if BTDB_MATCHMAKING_MODE`` (at any depth)."""
    stack: list[bool] = []  # one entry per open #if: True = the matchmaking branch
    out = []
    for line in src.splitlines():
        s = line.strip()
        if re.match(r"#\s*if\s+BTDB_MATCHMAKING_MODE\s*$", s):
            stack.append(True)
            out.append(False)
            continue
        if re.match(r"#\s*if(n?def)?\b", s):
            stack.append(False)
        elif re.match(r"#\s*(else|elif)\b", s):
            if stack:
                stack[-1] = False
        elif re.match(r"#\s*endif\b", s):
            if stack:
                stack.pop()
            out.append(False)
            continue
        out.append(any(stack))
    return out


def test_matchmaking_code_is_inside_the_compile_flag():
    src = _src()
    lines = src.splitlines()
    mm = _mm_lines(src)
    assert "#ifndef BTDB_MATCHMAKING_MODE\n#define BTDB_MATCHMAKING_MODE 0\n#endif" in src
    for token in MM_ONLY:
        hits = [i for i, ln in enumerate(lines) if token in ln and not ln.lstrip().startswith("//")]
        assert hits, token
        assert all(mm[i] for i in hits), (token, [lines[i] for i in hits if not mm[i]])
    # input_refusing: the relaxation is the matchmaking block; everything else is today's rule
    ir = _fn(src, "bool input_refusing() {", "uint32_t input_deliver(")
    off = src.index(ir)
    relax = src.index("if (!g_dormant && g_live_matchmaking) return false;", off)
    assert mm[src.count("\n", 0, relax)]
    assert "#endif\n    return g_dormant || g_live_online;\n}" in ir
    # begin_match: the dormant rule first (no matchmaking without g_allow_online), then the matchmaking branch,
    # then g_live_online, then recording
    bm = _fn(src, "void begin_match(", "void hk_gs_process(")
    order = [bm.index(s) for s in ("bool live_online = !spectating && online && !skip;",
                                   "if (live_online && !g_allow_online) {", "go_dormant(",
                                   "bool mm = live_online && g_allow_matchmaking && (local == 0 || local == 1);",
                                   "g_live_matchmaking = mm;", "g_live_online = live_online;",
                                   "if (!g_feat_trace) return;")]
    assert order == sorted(order)
    boff = src.index(bm)
    for s in ("bool mm = live_online", "to_file = g_online_file;", "g_live_matchmaking = mm;",
              'if (mm) what = "live online matchmaking (opt-in)";'):
        assert mm[src.count("\n", 0, src.index(s, boff))], s
    # ring only: no trace path, no file unless BTDB_TRACE_ONLINE_FILE=1
    assert "std::string path = to_file ? trace_path(g_match.games[0], spectating) : std::string();" in bm
    assert "if (to_file && !out_open(path, js)) {" in bm
    # the default build ignores the value and says why, at load and in the DORMANT reason
    init = _fn(src, "void recorder_init()", "__attribute__((destructor))")
    els = init.index("#else", init.index("#if BTDB_MATCHMAKING_MODE"))
    assert init.index('g_allow_online = ao && strcmp(ao, "private") == 0;') > els
    assert init.index('g_matchmaking_ignored = ao && strcmp(ao, "matchmaking") == 0;') > els
    assert "BTDB_TRACE_ALLOW_ONLINE=matchmaking ignored: this dylib was built without -DBTDB_MATCHMAKING_MODE=1" in init
    assert "BTDB_TRACE_ALLOW_ONLINE=matchmaking is ignored: this dylib was built without " in bm
    # the end of a match clears it; the harvest, the replay writer and the hidden-window pump still refuse
    em = _fn(src, "void end_match(", "std::string trace_path(")
    assert "g_live_matchmaking = false;" in em and mm[src.count("\n", 0, src.index("g_live_matchmaking = false;"))]
    assert "bool harvest_refusing() { return g_dormant || g_live_online; }" in src
    assert "if (g_live_online) {  // a live private match" in _fn(src, "void on_replay(", "void write_replay(")


@pytest.mark.skipif(shutil.which("xcrun") is None, reason="needs xcrun clang++")
@pytest.mark.parametrize("mode", [0, 1])
def test_preprocessed_builds(mode):
    """The two builds' preprocessor output: the default build holds no matchmaking code at all."""
    r = subprocess.run(["xcrun", "clang++", "-arch", "x86_64", "-std=c++17", "-E", "-P",
                        f"-DBTDB_MATCHMAKING_MODE={mode}", "-I", str(TRACE), str(RECORDER)],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-2000:]
    out = r.stdout[r.stdout.index("void begin_match("):]
    for token in ("g_live_matchmaking", "g_allow_matchmaking", "live online matchmaking (opt-in)"):
        assert (token in r.stdout) == bool(mode), token
    assert "BTDB_TRACE_ALLOW_ONLINE=matchmaking ignored" in r.stdout if not mode else \
        "BTDB_TRACE_ALLOW_ONLINE=matchmaking honoured" in r.stdout
    assert "if (live_online && !g_allow_online) {" in out


def test_build_py_mode_file():
    src = BUILD_PY.read_text(encoding="utf-8")
    assert '"--matchmaking-mode"' in src and 'MODE_FILE = os.path.join(OUT_DIR, "btdb_recorder.mode")' in src
    assert 'f"-DBTDB_MATCHMAKING_MODE={1 if a.matchmaking_mode else 0}"' in src
    # removed before the compile, written only after the checks pass
    assert src.index("os.remove(MODE_FILE)") < src.index("r = run(cmd)") < src.index('f.write(mode + "\\n")')
    assert src.index("if ok:") < src.index('f.write(mode + "\\n")')


# ---------------------------------------------------------------------------------------------------------------
# launch_traced.py --allow-matchmaking (fake paths; _spawn is a fake that executes nothing)


@pytest.fixture
def lt(monkeypatch, tmp_path):
    mod = P.launcher()
    game = tmp_path / "game"
    game.mkdir()
    (game / "BTDB-Steam").write_text("never executed")
    build = tmp_path / "build"
    build.mkdir()
    (build / "btdb_recorder.dylib").write_bytes(b"not a dylib")
    monkeypatch.setenv("BTDB_APP_BIN", str(game / "BTDB-Steam"))
    monkeypatch.setenv("BTDB_RECORDER_DYLIB", str(build / "btdb_recorder.dylib"))
    for k in ("BTDB_TRACE_ALLOW_ONLINE", "BTDB_TRACE_ONLINE_FILE", "BTDB_TRACE_FEATURES", "BTDB_HIDE"):
        monkeypatch.delenv(k, raising=False)
    calls = []

    class FakePopen:
        pid = 4242

        def poll(self):
            return None

    def fake_spawn(argv, cwd, env):
        calls.append(dict(env))
        return FakePopen()

    monkeypatch.setattr(mod, "_spawn", fake_spawn)
    monkeypatch.setattr(mod, "_test_calls", calls, raising=False)
    monkeypatch.setattr(mod, "_test_mode", build / "btdb_recorder.mode", raising=False)
    return mod


def _stdin(monkeypatch, text):
    monkeypatch.setattr("sys.stdin", io.StringIO(text))


def test_allow_matchmaking_refused_without_the_mode(lt, tmp_path, monkeypatch, capsys):
    tdir = str(tmp_path / "traces")
    _stdin(monkeypatch, lt.MATCHMAKING_CONFIRM + "\n")
    assert lt.dylib_mode() == ""  # no mode file
    assert lt.main(["--dir", tdir, "--allow-matchmaking"]) == 2
    out = capsys.readouterr().out
    assert "--allow-matchmaking refused" in out and "build.py --matchmaking-mode" in out
    assert "MATCHMAKING MODE" not in out  # refused before the caveats / the prompt
    lt._test_mode.write_text("default\n")
    assert lt.main(["--dir", tdir, "--allow-matchmaking"]) == 2
    assert "says 'default'" in capsys.readouterr().out
    with pytest.raises(P.LaunchError, match="--allow-matchmaking refused"):
        lt.launch(tdir, 1, "btdb_live", True, allow_matchmaking=True)
    assert lt._test_calls == [] and not os.path.exists(tdir)


def test_allow_matchmaking_needs_the_typed_line(lt, tmp_path, monkeypatch, capsys):
    tdir = str(tmp_path / "traces")
    lt._test_mode.write_text("matchmaking\n")
    for typed in ("", "yes\n", "i accept the ban risk\n"):
        _stdin(monkeypatch, typed)
        assert lt.main(["--dir", tdir, "--allow-matchmaking"]) == 2
        out = capsys.readouterr().out
        assert "MATCHMAKING MODE" in out and "BANNED" in out and "not confirmed: nothing launched" in out
    assert lt._test_calls == []
    for argv in (["--allow-matchmaking", "--allow-private-match"], ["--allow-matchmaking", "--no-recorder"],
                 ["--online-file"]):
        assert lt.main(["--dir", tdir] + argv) == 2
    assert lt._test_calls == []
    _stdin(monkeypatch, lt.MATCHMAKING_CONFIRM + "\n")
    assert lt.main(["--dir", tdir, "--allow-matchmaking"]) == 0
    env = lt._test_calls[-1]
    assert env["BTDB_TRACE_ALLOW_ONLINE"] == "matchmaking" and "BTDB_TRACE_ONLINE_FILE" not in env
    _stdin(monkeypatch, lt.MATCHMAKING_CONFIRM + "\n")
    assert lt.main(["--dir", tdir, "--allow-matchmaking", "--online-file"]) == 0
    assert lt._test_calls[-1]["BTDB_TRACE_ONLINE_FILE"] == "1"
    gp = lt.launch(tdir, 1, "btdb_live", True, allow_matchmaking=True)
    assert gp.launch_kwargs["allow_matchmaking"] is True and gp.launch_kwargs["online_file"] is False


def test_never_matchmaking_without_the_flag(lt, tmp_path, monkeypatch):
    tdir = str(tmp_path / "traces")
    lt._test_mode.write_text("matchmaking\n")  # even the matchmaking build
    monkeypatch.setenv("BTDB_TRACE_ALLOW_ONLINE", "matchmaking")  # inherited: never passed on
    monkeypatch.setenv("BTDB_TRACE_ONLINE_FILE", "1")
    assert lt.main(["--dir", tdir]) == 0
    assert lt.main(["--dir", tdir, "--allow-private-match"]) == 0
    gp = lt.launch(tdir, 1, "btdb_live", True, features="trace,ring,screen,input")
    a, b, c = lt._test_calls
    assert "BTDB_TRACE_ALLOW_ONLINE" not in a and b["BTDB_TRACE_ALLOW_ONLINE"] == "private"
    assert "BTDB_TRACE_ALLOW_ONLINE" not in c and "allow_matchmaking" not in gp.launch_kwargs
    assert not any("BTDB_TRACE_ONLINE_FILE" in e for e in (a, b, c))
    with pytest.raises(ValueError):
        lt.build_env(tdir, 1, "btdb_live", False, allow_matchmaking=True)
    with pytest.raises(ValueError):
        lt.build_env(tdir, 1, "btdb_live", True, allow_private_match=True, allow_matchmaking=True)
    with pytest.raises(ValueError):
        lt.build_env(tdir, 1, "btdb_live", True, online_file=True)


# ---------------------------------------------------------------------------------------------------------------
# recorder.log: the new lines


def test_matchmaking_log_lines():
    ev = P.parse_log(
        "[2026-11-01 20:00:00] matchmaking build (BTDB_MATCHMAKING_MODE=1): BTDB_TRACE_ALLOW_ONLINE=matchmaking "
        "honoured: the bot's own live online match stays armed, input allowed, ring only\n"
        "[2026-11-01 20:00:05] match 1 detected: local_slot=0 spectating=0 online_flag=1 skip_connection=0 ghost=0\n"
        "[2026-11-01 20:00:05] match 1: live online matchmaking (opt-in): armed, input allowed, ring only (no trace "
        "file)\n"
        "[2026-11-01 20:00:05] match 1 recorded to the ring only (no trace file)\n"
        "[2026-11-01 20:00:06] match 2: live online matchmaking (opt-in): armed, input allowed, ring + trace file "
        "(BTDB_TRACE_ONLINE_FILE=1)\n"
        "[2026-11-01 20:00:07] match 3 recorded to the ring only (no trace file): the ring is not recording, nothing "
        "is recorded\n"
        "[2026-11-01 20:00:08] BTDB_TRACE_ALLOW_ONLINE=matchmaking ignored: this dylib was built without "
        "-DBTDB_MATCHMAKING_MODE=1 (a live online match makes the recorder dormant)\n")
    assert [e.kind for e in ev] == ["matchmaking_build", "match_detected", "matchmaking", "ring_only", "matchmaking",
                                    "ring_only", "warning"]
    assert ev[0]["honoured"] is True
    assert (ev[2]["index"], ev[2]["file"]) == (1, False) and (ev[4]["index"], ev[4]["file"]) == (2, True)
    assert (ev[3]["index"], ev[3]["ring"]) == (1, True) and ev[5]["ring"] is False
    nh = P.parse_line("matchmaking build (BTDB_MATCHMAKING_MODE=1): BTDB_TRACE_ALLOW_ONLINE is not matchmaking: a "
                      "live online match is handled as in the default build")
    assert nh.kind == "matchmaking_build" and nh["honoured"] is False
