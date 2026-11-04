"""bloonsim.btv.process + tools/trace/launch_traced.launch (design docs/live/BATTLES_TV_AUTORECORD_2026-10-25.md 1a).

Nothing here starts the game: an autouse fixture points ``$BTDB_APP_BIN`` at a missing file, and the tests that
spawn use a stub (``/bin/sh`` exec-ing a tiny Python script) that dumps its environment, emulates the recorder's
``recorder.log`` lines, and reacts to SIGTERM as asked. ``/bin/sh`` is SIP-protected, so a ``DYLD_INSERT_LIBRARIES``
(a dummy file here) never reaches a loader; the env the launcher passes is captured at ``_spawn`` instead.
"""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from bloonsim.btv import process as P
from tests.conftest import trace_path

ROOT = Path(__file__).resolve().parents[2]
LAUNCH = ROOT / "tools" / "trace" / "launch_traced.py"
RECORDER_CPP = ROOT / "tools" / "trace" / "recorder.cpp"

STUB_PY = r'''
import json, os, signal, sys, time
mode = os.environ.get("STUB_MODE", "term")
d = os.environ.get("BTDB_TRACE_DIR")
emulate = bool(d) and not os.environ.get("BTDB_TRACE_DISABLE") and mode != "silent"
def logf(msg):
    with open(os.path.join(d, "recorder.log"), "a") as f:
        f.write(time.strftime("[%Y-%m-%d %H:%M:%S] ") + msg + "\n")
out = os.environ.get("STUB_OUT")
if out:
    with open(out + ".tmp", "w") as f:
        json.dump({"env": dict(os.environ), "cwd": os.getcwd(), "pid": os.getpid()}, f)
    os.replace(out + ".tmp", out)
if emulate:
    logf("recorder loaded into pid %d image %s" % (os.getpid(), sys.argv[0]))
    logf("hooks armed: slide=0x2a53000 every=1 zlevel=1 allow_online=0 dir=%s" % d)
    logf("ring btdb_test armed (64 x 1024 KiB)")
def on_term(sig, frame):
    if emulate:
        logf("recorder unloaded (net ticks off the game thread: 0)")
    sys.exit(0)
signal.signal(signal.SIGTERM, signal.SIG_IGN if mode == "ignore" else on_term)
ready = os.environ.get("STUB_READY")
if ready:
    open(ready, "w").close()
if mode == "exit":
    sys.exit(3)
while True:
    time.sleep(0.05)
'''


@pytest.fixture(autouse=True)
def _never_the_game(monkeypatch, tmp_path):
    """Every test starts with a missing game binary and dylib: an accidental launch raises, it never starts BTDB."""
    monkeypatch.setenv("BTDB_APP_BIN", str(tmp_path / "no-such-game"))
    monkeypatch.setenv("BTDB_RECORDER_DYLIB", str(tmp_path / "no-such-dylib"))
    for k in ("STUB_OUT", "STUB_MODE", "STUB_READY", "BTDB_TRACE_DISABLE", "BTDB_TRACE_ALLOW_ONLINE",
              "DYLD_INSERT_LIBRARIES", "BTDB_TRACE_FEATURES"):
        monkeypatch.delenv(k, raising=False)


@pytest.fixture
def lt():
    return P.launcher()


@pytest.fixture
def stub(tmp_path, monkeypatch):
    """A fake game binary (and a dummy dylib file) installed through the env overrides; yields the stub dir."""
    d = tmp_path / "game"
    d.mkdir()
    (d / "stub.py").write_text(STUB_PY, encoding="utf-8")
    binary = d / "BTDB-Steam"
    binary.write_text(f'#!/bin/sh\nexec "{sys.executable}" -I "{d / "stub.py"}" "$@"\n', encoding="utf-8")
    os.chmod(binary, 0o755)
    dylib = d / "btdb_recorder.dylib"
    dylib.write_bytes(b"not a dylib")
    monkeypatch.setenv("BTDB_APP_BIN", str(binary))
    monkeypatch.setenv("BTDB_RECORDER_DYLIB", str(dylib))
    return d


@pytest.fixture
def spawned(lt, monkeypatch):
    """Capture every (argv, cwd, env) the launcher spawns; the real process is still started (the stub) and killed
    at teardown."""
    calls = []
    real = lt._spawn

    def spy(argv, cwd, env):
        p = real(argv, cwd, env)
        calls.append({"argv": list(argv), "cwd": cwd, "env": dict(env), "popen": p})
        return p

    monkeypatch.setattr(lt, "_spawn", spy)
    yield calls
    for c in calls:
        if c["popen"].poll() is None:
            c["popen"].kill()
            c["popen"].wait(timeout=5)


def wait_file(path: Path, timeout: float = 10.0) -> None:
    t0 = time.monotonic()
    while not path.exists():
        if time.monotonic() - t0 > timeout:
            raise AssertionError(f"stub never wrote {path}")
        time.sleep(0.02)


def today_env(base: dict, trace_dir: str, every: int, ring: str, recorder: bool, dylib: str,
              features: str | None = None) -> dict:
    """The environment ``launch_traced.main`` built before ``launch()`` was extracted (main at 9a3f7dc, :90-104),
    transcribed: the reference ``launch()`` must reproduce. btv-inproc: ``BTDB_TRACE_FEATURES`` is never inherited
    and is set only by an explicit ``features`` (then an inherited ``BTDB_TRACE_DISABLE`` goes too)."""
    env = dict(base)
    env["SteamAppId"] = "444640"
    env["SteamGameId"] = "444640"
    env.pop("BTDB_TRACE_FEATURES", None)
    if recorder:
        env["DYLD_INSERT_LIBRARIES"] = dylib
        env["BTDB_TRACE_DIR"] = trace_dir
        env["BTDB_TRACE_EVERY"] = str(max(1, every))
        env["BTDB_TRACE_RING"] = ring
        env.pop("BTDB_TRACE_ALLOW_ONLINE", None)
        if features is not None:
            env["BTDB_TRACE_FEATURES"] = features
            env.pop("BTDB_TRACE_DISABLE", None)
    return env


def no_dyld(env: dict) -> dict:
    return {k: v for k, v in env.items() if not k.startswith("DYLD_") and k != "STUB_OUT"}


# ---------------------------------------------------------------------------------------------------------------
# launch(): the same environment as main, as today


def test_launch_env_matches_main_and_today(lt, stub, spawned, tmp_path, monkeypatch):
    tdir = str(tmp_path / "traces")
    monkeypatch.setenv("STUB_OUT", str(tmp_path / "main.json"))
    assert lt.main(["--dir", tdir, "--every", "2", "--ring", "/btdbt_x"]) == 0
    wait_file(tmp_path / "main.json")
    monkeypatch.setenv("STUB_OUT", str(tmp_path / "launch.json"))
    gp = lt.launch(tdir, 2, "/btdbt_x", True)
    wait_file(tmp_path / "launch.json")
    assert isinstance(gp, P.GameProcess) and gp.pid == spawned[1]["popen"].pid and gp.alive()

    main_call, launch_call = spawned
    binary = os.environ["BTDB_APP_BIN"]
    for c in spawned:
        assert c["argv"] == [binary] and c["cwd"] == os.path.dirname(binary)
    # the env passed: main == launch == the pre-extraction main's env (STUB_OUT differs on purpose)
    base = dict(os.environ)
    base.pop("STUB_OUT")
    ref = today_env(base, tdir, 2, "btdbt_x", True, os.environ["BTDB_RECORDER_DYLIB"])
    for c in spawned:
        env = dict(c["env"])
        env.pop("STUB_OUT")
        assert env == ref
    assert main_call["env"]["DYLD_INSERT_LIBRARIES"] == os.environ["BTDB_RECORDER_DYLIB"]
    # what the process actually received (DYLD_* is stripped by the SIP-protected /bin/sh; everything else arrives)
    seen_main = json.loads((tmp_path / "main.json").read_text())
    seen_launch = json.loads((tmp_path / "launch.json").read_text())
    assert no_dyld(seen_main["env"]) == no_dyld(seen_launch["env"])
    for k in ("SteamAppId", "SteamGameId", "BTDB_TRACE_DIR", "BTDB_TRACE_EVERY", "BTDB_TRACE_RING"):
        assert seen_launch["env"][k] == ref[k], k
    assert "BTDB_TRACE_DISABLE" not in seen_launch["env"]
    assert os.path.realpath(seen_launch["cwd"]) == os.path.realpath(os.path.dirname(binary))
    assert os.path.isdir(tdir)  # created by the launch, as main did
    gp.quit(grace_s=5)


def test_allow_private_match_only_when_asked(lt, stub, spawned, tmp_path, monkeypatch, capsys):
    tdir = str(tmp_path / "traces")
    monkeypatch.setenv("BTDB_TRACE_ALLOW_ONLINE", "private")  # inherited: never passed on
    gp = lt.launch(tdir, 1, "btdb_live", True)
    assert "BTDB_TRACE_ALLOW_ONLINE" not in spawned[-1]["env"]
    gp.quit(grace_s=5)
    assert lt.main(["--dir", tdir, "--allow-private-match"]) == 0
    assert spawned[-1]["env"]["BTDB_TRACE_ALLOW_ONLINE"] == "private"
    assert "WARNING: live online recording enabled" in capsys.readouterr().out
    # the auto-recorder's wrapper never passes it unless asked
    gp = P.launch(tdir, 1, "btdb_live", True)
    assert "BTDB_TRACE_ALLOW_ONLINE" not in spawned[-1]["env"] and gp.launch_kwargs["allow_private_match"] is False
    gp.quit(grace_s=5)


# ---------------------------------------------------------------------------------------------------------------
# --no-recorder / recorder=False: the dry-run posture


def test_no_recorder_posture(lt, stub, spawned, tmp_path, monkeypatch):
    tdir = tmp_path / "traces"
    monkeypatch.setenv("DYLD_INSERT_LIBRARIES", "/somewhere/inherited.dylib")  # an inherited one is removed
    monkeypatch.setenv("STUB_OUT", str(tmp_path / "dry.json"))
    gp = P.launch(str(tdir), 1, "btdb_live", recorder=False)
    wait_file(tmp_path / "dry.json")
    env = spawned[-1]["env"]
    assert "DYLD_INSERT_LIBRARIES" not in env and env["BTDB_TRACE_DISABLE"] == "1"
    assert not any(k in env for k in ("BTDB_TRACE_DIR", "BTDB_TRACE_EVERY", "BTDB_TRACE_RING"))
    assert env["SteamAppId"] == env["SteamGameId"] == "444640"
    seen = json.loads((tmp_path / "dry.json").read_text())["env"]
    assert "DYLD_INSERT_LIBRARIES" not in seen and seen["BTDB_TRACE_DISABLE"] == "1"
    assert gp.log is None and gp.recorder is False
    assert not gp.wait_recorder_ready(timeout_s=0.1).ok
    assert not tdir.exists()  # nothing created, nothing recorded
    gp.quit(grace_s=5)
    # the CLI flag builds the same env as recorder=False
    monkeypatch.setenv("STUB_OUT", str(tmp_path / "dry2.json"))
    assert lt.main(["--dir", str(tdir), "--no-recorder"]) == 0
    a, b = (dict(c["env"]) for c in spawned[-2:])
    a.pop("STUB_OUT"), b.pop("STUB_OUT")
    assert a == b


def test_no_recorder_needs_no_dylib(lt, stub, spawned, tmp_path, monkeypatch):
    monkeypatch.setenv("BTDB_RECORDER_DYLIB", str(tmp_path / "missing.dylib"))
    gp = lt.launch(str(tmp_path / "t"), 1, "btdb_live", False)
    assert gp.alive()
    gp.quit(grace_s=5)


def test_btv_feature_postures(lt, stub, spawned, tmp_path, monkeypatch, capsys):
    """btv-inproc (design 1g): the auto-recorder's two postures load the dylib with ``BTDB_TRACE_FEATURES``; the
    default posture's env is unchanged (an inherited BTDB_TRACE_FEATURES is dropped); ``recorder=False`` stays the
    no-dylib posture and refuses features."""
    tdir = str(tmp_path / "traces")
    dylib = os.environ["BTDB_RECORDER_DYLIB"]
    monkeypatch.setenv("BTDB_TRACE_FEATURES", "trace,input")  # inherited: never passed on
    monkeypatch.setenv("BTDB_TRACE_DISABLE", "1")             # inherited: removed by a features posture only
    for feats in (P.DRY_FEATURES, P.ARMED_FEATURES):
        gp = P.launch(tdir, 1, "btdb_live", True, features=feats)
        env = spawned[-1]["env"]
        base = dict(os.environ)
        assert env == today_env(base, tdir, 1, "btdb_live", True, dylib, feats)
        assert env["BTDB_TRACE_FEATURES"] == feats and "BTDB_TRACE_DISABLE" not in env
        assert env["DYLD_INSERT_LIBRARIES"] == dylib and gp.features == feats and gp.log is not None
        assert gp.launch_kwargs["features"] == feats
        gp.quit(grace_s=5)
    assert (P.DRY_FEATURES, P.ARMED_FEATURES) == ("screen,input", "trace,ring,screen,input")
    monkeypatch.delenv("BTDB_TRACE_DISABLE")
    gp = P.launch(tdir, 1, "btdb_live", True)  # the default posture: no BTDB_TRACE_FEATURES at all
    assert "BTDB_TRACE_FEATURES" not in spawned[-1]["env"] and gp.features is None
    assert spawned[-1]["env"] == today_env(dict(os.environ), tdir, 1, "btdb_live", True, dylib)
    gp.quit(grace_s=5)
    n = len(spawned)
    with pytest.raises(ValueError, match="recorder"):
        P.launch(tdir, 1, "btdb_live", False, features="screen")
    with pytest.raises(ValueError, match="unknown feature"):
        P.launch(tdir, 1, "btdb_live", True, features="screen,keyboard")
    assert lt.features_env(" screen , input,screen ") == "screen,input"
    with pytest.raises(ValueError, match="no feature"):
        lt.features_env(" , ")
    assert lt.main(["--dir", tdir, "--features", "mouse"]) == 2 and "unknown feature" in capsys.readouterr().out
    assert lt.main(["--dir", tdir, "--features", "screen", "--no-recorder"]) == 2
    assert len(spawned) == n  # nothing started
    assert lt.main(["--dir", tdir, "--features", "screen,input"]) == 0
    assert spawned[-1]["env"]["BTDB_TRACE_FEATURES"] == "screen,input"
    # every Battles TV posture needs the built dylib
    monkeypatch.setenv("BTDB_RECORDER_DYLIB", str(tmp_path / "missing.dylib"))
    assert P.preconditions(False, ps_text=PS) == []
    assert P.preconditions(False, ps_text=PS, features=P.DRY_FEATURES)[0].startswith("recorder not built")


def test_relative_trace_dir_is_made_absolute(lt, stub, tmp_path, monkeypatch):
    """Dry run 1 (2026-10-27): ``--traces game_data/traces`` went to the game as a relative ``BTDB_TRACE_DIR``; the
    game's cwd is the app bundle's MacOS directory, so recorder.log landed there while the session tailed the repo's
    copy. The launcher, the GameProcess, its RecorderLog and the session config all carry the absolute path now.
    Nothing is spawned (``_spawn`` is a fake)."""
    from bloonsim.btv import session as S

    work = tmp_path / "repo"
    work.mkdir()
    monkeypatch.chdir(work)
    calls = []

    class FakePopen:
        pid = 4242

        def poll(self):
            return None

    def fake_spawn(argv, cwd, env):
        calls.append({"argv": list(argv), "cwd": cwd, "env": dict(env)})
        return FakePopen()

    monkeypatch.setattr(lt, "_spawn", fake_spawn)
    want = str(work / "game_data" / "traces")
    gp = P.launch("game_data/traces", 1, "btdb_live", True, features=P.DRY_FEATURES)
    env = calls[-1]["env"]
    assert os.path.isabs(env["BTDB_TRACE_DIR"]) and env["BTDB_TRACE_DIR"] == want
    assert calls[-1]["cwd"] != str(work)  # the game's cwd is the binary's directory, not ours
    assert gp.dir == want and gp.launch_kwargs["dir"] == want
    assert gp.log.path == os.path.join(want, "recorder.log") and os.path.isabs(gp.log.path)
    assert os.path.isdir(want)
    assert lt.build_env("rel/dir", 1, "btdb_live", True, base={})["BTDB_TRACE_DIR"] == str(work / "rel" / "dir")
    cfg = S.SessionConfig(traces=Path("game_data/traces"), stop_file=Path("STOP2"))
    assert cfg.traces == Path(want) and cfg.stop_path() == work / "STOP2"
    assert S.SessionConfig(traces=Path("game_data/traces")).stop_path() == Path(want) / S.STOP_NAME


def test_launch_errors_start_nothing(lt, spawned, tmp_path, capsys, stub, monkeypatch):
    monkeypatch.setenv("BTDB_RECORDER_DYLIB", str(tmp_path / "missing.dylib"))
    with pytest.raises(P.LaunchError, match="recorder not built"):
        lt.launch(str(tmp_path / "t"), 1, "btdb_live", True)
    assert lt.main(["--dir", str(tmp_path / "t")]) == 2
    assert "recorder not built: run tools/trace/build.py" in capsys.readouterr().out
    monkeypatch.setenv("BTDB_APP_BIN", str(tmp_path / "no-game"))
    with pytest.raises(P.LaunchError, match="game binary not found"):
        P.launch(str(tmp_path / "t"), recorder=False)
    assert lt.main(["--dir", str(tmp_path / "t"), "--no-recorder"]) == 2
    assert "game binary not found" in capsys.readouterr().out
    with pytest.raises(ValueError):
        lt.launch(str(tmp_path / "t"), 1, "a/b", False)
    assert spawned == []


def test_launch_traced_runs_as_plain_script():
    """``python3 tools/trace/launch_traced.py`` (no venv, no repo on sys.path) still imports bloonsim.btv.process;
    an invalid ring is refused before anything is launched."""
    r = subprocess.run([sys.executable, "-I", str(LAUNCH), "--ring", "a/b"], capture_output=True, text=True,
                       timeout=30, cwd=str(ROOT.parent))
    assert r.returncode == 2, r.stderr
    assert "--ring 'a/b'" in r.stdout


def test_process_module_is_stdlib_only():
    src = (ROOT / "bloonsim" / "btv" / "process.py").read_text(encoding="utf-8")
    mods = set(re.findall(r"^\s*(?:from|import) ([\w.]+)", src, re.M))
    allowed = {"__future__", "datetime", "importlib.util", "os", "re", "signal", "subprocess", "time", "dataclasses",
               "typing"}
    assert mods <= allowed, mods - allowed
    assert "lldb" not in src  # the auto-recorder's launch never involves a debugger


# ---------------------------------------------------------------------------------------------------------------
# GameProcess: ready, quit (SIGTERM -> SIGKILL), crash, relaunch


def test_ready_then_quit_by_sigterm(stub, tmp_path, monkeypatch):
    tdir = tmp_path / "traces"
    tdir.mkdir()
    old = "[2026-10-16 23:41:55] recorder loaded into pid 1 image x\n[2026-10-16 23:41:55] hooks armed: slide=0x1 " \
          "every=1 zlevel=1 allow_online=0 dir=x\n[2026-10-16 23:42:42] recorder unloaded\n"
    (tdir / "recorder.log").write_text(old, encoding="utf-8")  # an earlier session: not this launch's
    monkeypatch.setenv("STUB_READY", str(tmp_path / "ready"))
    gp = P.launch(str(tdir), 1, "btdb_test", True)
    r = gp.wait_recorder_ready(timeout_s=15, poll_s=0.05)
    assert r.ok and r.loaded["pid"] == gp.pid and r.armed.kind == "armed", r.reason
    assert [e.kind for e in gp.log.events][:2] == ["loaded", "armed"]  # the old lines were skipped
    wait_file(tmp_path / "ready")
    assert gp.status() == "running" and not gp.crashed()
    assert gp.quit(grace_s=10) == "term"
    assert gp.status() == "quit" and not gp.alive() and gp.returncode == 0
    assert gp.quit() == "term"  # idempotent
    assert gp.log.wait_for({"unloaded"}, timeout_s=5, poll_s=0.05) is not None


def test_quit_escalates_to_sigkill(stub, tmp_path, monkeypatch):
    monkeypatch.setenv("STUB_MODE", "ignore")
    monkeypatch.setenv("STUB_READY", str(tmp_path / "ready"))
    gp = P.launch(str(tmp_path / "traces"), 1, "btdb_test", True)
    wait_file(tmp_path / "ready")  # SIGTERM is ignored from here on
    t0 = time.monotonic()
    assert gp.quit(grace_s=0.5) == "kill"
    assert time.monotonic() - t0 >= 0.45
    assert gp.returncode == -signal.SIGKILL and gp.status() == "quit"


def test_crash_and_relaunch(stub, tmp_path, monkeypatch):
    monkeypatch.setenv("STUB_MODE", "exit")
    gp = P.launch(str(tmp_path / "traces"), 1, "btdb_test", True)
    gp.wait(timeout=10)
    assert not gp.alive() and gp.status() == "crashed" and gp.crashed() and gp.returncode == 3
    assert gp.quit() == "already_exited" and gp.status() == "crashed"  # an exit nobody asked for stays a crash
    monkeypatch.setenv("STUB_MODE", "term")
    gp2 = gp.relaunch()
    assert gp2.pid != gp.pid and gp2.launch_kwargs == gp.launch_kwargs and gp2.alive()
    assert gp2.wait_recorder_ready(timeout_s=15, poll_s=0.05).ok
    gp2.quit(grace_s=5)


def test_recorder_missing_reported(stub, tmp_path, monkeypatch):
    monkeypatch.setenv("STUB_MODE", "silent")  # as when Steam relaunches the game without the dylib
    gp = P.launch(str(tmp_path / "traces"), 1, "btdb_test", True)
    r = gp.wait_recorder_ready(timeout_s=0.6, poll_s=0.05)
    assert not r.ok and r.reason == P.RECORDER_MISSING == "recorder missing (Steam relaunch?)"
    gp.quit(grace_s=5)


def test_ready_fails_fast_on_exit_and_inactive(tmp_path):
    class FakePopen:
        def __init__(self, pid, rc=None):
            self.pid, self.rc = pid, rc

        def poll(self):
            return self.rc

    log = tmp_path / "recorder.log"
    log.write_text("[2026-10-25 10:00:00] recorder loaded into pid 42 image /x/BTDB-Steam\n"
                   "[2026-10-25 10:00:00] main image UUID differs from the verified 6.24 build: recorder inactive "
                   "(re-run gen_layout.py)\n", encoding="utf-8")
    gp = P.GameProcess(FakePopen(42), dir=str(tmp_path), log=P.RecorderLog(log))
    r = gp.wait_recorder_ready(timeout_s=5, sleep=lambda s: None)
    assert not r.ok and r.reason.startswith("recorder inactive: main image UUID differs")
    # another pid's lines never count; the game exiting ends the wait at once
    log.write_text("[2026-10-25 10:00:00] recorder loaded into pid 7 image /x/BTDB-Steam\n"
                   "[2026-10-25 10:00:00] hooks armed: slide=0x1 every=1 zlevel=1 allow_online=0 dir=d\n",
                   encoding="utf-8")
    gp = P.GameProcess(FakePopen(42, rc=0), dir=str(tmp_path), log=P.RecorderLog(log))
    r = gp.wait_recorder_ready(timeout_s=5, sleep=lambda s: None)
    assert not r.ok and "game exited during startup (code 0)" in r.reason and P.RECORDER_MISSING in r.reason


# ---------------------------------------------------------------------------------------------------------------
# RecorderLog: every line kind


def test_real_recorder_log_sample():
    path = trace_path("recorder.log")
    if not path.exists():
        pytest.skip(f"real recorder.log sample not present: {path}")
    events = P.parse_log(path.read_bytes().decode("utf-8", "replace"))  # raw player names: not always valid UTF-8
    assert events and all(e.kind != "other" for e in events), [e.line for e in events if e.kind == "other"]
    # the sample is the hand-driven sessions of 2026-10-16..21; the auto-recorder's dry runs append to the same
    # file from 2026-10-27 on and end by quitting the game (no "unloaded" line), so they stay out of the counts
    events = [e for e in events if e.time < "2026-10-22"]
    kinds = {e.kind for e in events}
    assert {"loaded", "armed", "match_detected", "cannot_open", "recording", "setup", "unloaded"} <= kinds
    first = events[0]
    assert first.kind == "loaded" and first["pid"] == 95275 and first["image"].endswith("/MacOS/BTDB-Steam")
    assert first.time == "2026-10-16 23:41:55" and first.when.hour == 23
    armed = events[1]
    assert armed.kind == "armed" and armed["slide"] == 0x2A53000 and armed["every"] == 1 and armed["zlevel"] == 1
    assert armed["allow_online"] is False and armed["dir"].endswith("/game_data/traces")
    spect = [e for e in events if e.kind == "match_detected" and e["spectating"]]
    assert len(spect) == 3 and all(e["local_slot"] == -1 and e["online_flag"] for e in spect)
    btv = [e for e in events if e.kind == "recording" and "/battles_tv/" in e["path"]]
    assert [os.path.basename(e["path"]).split("_")[3] for e in btv] == ["mine", "swamp", "park"]
    assert all(e["index"] == 1 for e in btv)
    setups = [e for e in events if e.kind == "setup" and e["map"] == "swamp"]
    assert [(e["slot"], e["side"], e["mode"], e["mode_name"], e["rules"], e["towers"], e["powers"])
            for e in setups] == [(0, 0, 2, "Arena", 6, 3, 3), (1, 1, 2, "Arena", 6, 3, 3)]
    assert next(e for e in events if e.kind == "cannot_open")["path"] == "/btdb_20261016_234233_p95275_m1.btrace"
    assert all(e["net_off_thread"] is None for e in events if e.kind == "unloaded")
    # one session (pid 95360) never logged its unload: a session is "loaded ... [unloaded]", not a strict pair
    assert sum(e.kind == "loaded" for e in events) == sum(e.kind == "unloaded" for e in events) + 1


SYNTHETIC = """\
[2026-10-25 12:00:00] recorder loaded into pid 5001 image /A/BTDB-Steam.app/Contents/MacOS/BTDB-Steam
[2026-10-25 12:00:00] hooks armed: slide=0 every=2 zlevel=1 allow_online=1 dir=/tmp/tr aces
[2026-10-25 12:00:00] ring btdb_live armed (64 x 1024 KiB)
[2026-10-25 12:00:30] match 1 detected: local_slot=-1 spectating=1 online_flag=1 skip_connection=0 ghost=0
[2026-10-25 12:00:30] ring: header of match 1 is 70000 bytes (> 65536): this match is recorded to the file only
[2026-10-25 12:00:30] recording match 1 to /tmp/tr aces/battles_tv/btdb_20261025_120030_park_Arena_m1.btrace
[2026-10-25 12:00:30] setup slot 1: map=park side=1 mode=0 rules=5 towers=4 powers=3
[2026-10-25 12:09:00] match 1 ended (game objects changed): ticks slot0=30001 slot1=30002 net_ticks=1500 \
ring_commits=60003 ring_overflows=12
[2026-10-25 12:10:00] match 2 detected: local_slot=0 spectating=0 online_flag=1 skip_connection=0 ghost=0
[2026-10-25 12:10:00] DORMANT: live online match detected (not spectating, CGameScreen+0x6c4 set, no skip-connection \
flag). The recorder never runs in online matches; set BTDB_TRACE_ALLOW_ONLINE=private only for a private match \
against your own second account. All hooked vtable entries restored; nothing is recorded until the game restarts.
[2026-10-25 12:20:00] recorder unloaded (net ticks off the game thread: 4)
[2026-10-25 12:30:00] ring off (BTDB_TRACE_RING=off): file channel only
[2026-10-25 12:30:01] something the recorder never wrote
"""


def test_synthetic_log_with_dormant():
    ev = P.parse_log(SYNTHETIC)
    assert [e.kind for e in ev] == ["loaded", "armed", "ring_armed", "match_detected", "ring_file_only", "recording",
                                    "setup", "ended", "match_detected", "dormant", "unloaded", "ring_off", "other"]
    assert ev[0]["pid"] == 5001
    assert ev[1].data == {"slide": 0, "every": 2, "zlevel": 1, "allow_online": True, "dir": "/tmp/tr aces"}
    assert ev[2].data == {"name": "btdb_live", "slots": 64, "kb": 1024}
    assert ev[3].data == {"index": 1, "local_slot": -1, "spectating": True, "online_flag": True,
                          "skip_connection": False, "ghost": False}
    assert ev[4].data == {"index": 1, "header_bytes": 70000, "limit": 65536}
    assert ev[5].data == {"index": 1, "path": "/tmp/tr aces/battles_tv/btdb_20261025_120030_park_Arena_m1.btrace"}
    assert ev[6].data == {"slot": 1, "map": "park", "side": 1, "mode": 0, "mode_name": "Assault", "rules": 5,
                          "towers": 4, "powers": 3}
    assert ev[7].data == {"index": 1, "why": "game objects changed", "ticks": (30001, 30002), "net_ticks": 1500,
                          "ring_commits": 60003, "ring_overflows": 12}
    assert ev[8]["local_slot"] == 0 and ev[8]["spectating"] is False
    assert ev[9]["reason"].startswith("live online match detected (not spectating") and \
        ev[9]["reason"].endswith("against your own second account")
    assert ev[10]["net_off_thread"] == 4
    assert ev[11]["reason"].startswith("ring off")
    assert ev[12]["text"] == "something the recorder never wrote"
    assert P.parse_line("") is None and P.parse_line("   \n") is None
    assert P.parse_line("no stamp: recorder unloaded").kind == "other"
    assert P.parse_line("recorder unloaded").kind == "unloaded" and P.parse_line("recorder unloaded").time == ""


def _c_formats(src: str) -> list[str]:
    out = []
    for m in re.finditer(r'\blogf\(\s*((?:"(?:[^"\\]|\\.)*"\s*)+)', src):
        out.append("".join(re.findall(r'"((?:[^"\\]|\\.)*)"', m.group(1))))
    return out


def _render(fmt: str) -> str:
    vals = {"d": "1", "u": "3", "zu": "5", "llu": "7", "lx": "1a", "#lx": "0x1a2b", "#llx": "0x3c4d", "s": "text",
            "ld": "4", ".1f": "1.5", "#x": "0x5e", "x": "2f", "lld": "8", "lu": "6", "zd": "9"}
    return re.sub(r"%[-+]?\d*(\.\d+f|#?(?:ll|l|z)?[dusx])",
                  lambda m: "1.5" if m.group(1).endswith("f") else vals[m.group(1)], fmt)


def test_every_recorder_format_string_is_typed():
    """Each ``logf`` format of tools/trace/recorder.cpp, rendered with sample values, parses to a known kind: a new
    or changed log line fails here, not in an unattended session."""
    fmts = _c_formats(RECORDER_CPP.read_text(encoding="utf-8"))
    assert len(fmts) >= 24, fmts
    kinds = {}
    for f in fmts:
        e = P.parse_line("[2026-10-25 12:00:00] " + _render(f))
        assert e is not None and e.kind != "other", f
        kinds[f] = e.kind
    must = {"loaded", "armed", "ring_armed", "match_detected", "recording", "setup", "ended", "dormant", "unloaded",
            "inactive", "ring_off", "cannot_open", "ring_file_only", "warning"}
    assert must <= set(kinds.values()), must - set(kinds.values())
    assert kinds["recorder loaded into pid %d image %s"] == "loaded"
    assert sum(k == "inactive" for k in kinds.values()) == 4
    # the screen hook of btv-memscreen and the players record
    assert kinds["screen %s armed (DrawView hook, %u bytes)"] == "screen_armed"
    assert kinds["players slot %d: '%s' vs '%s'"] == "players"
    assert sum(k == "screen_off" for k in kinds.values()) == 7
    e = P.parse_line("[2026-10-25 12:00:00] players slot 1: 'Pro One' vs 'x_y'")
    assert e.kind == "players" and e["slot"] == 1 and e["names"] == ("Pro One", "x_y")
    # v8: the arena room of the players record (printf %#llx prints 0 for a zero crc)
    assert kinds["room slot %d: '%s' crc %#llx icon '%s'"] == "room"
    e = P.parse_line("[2026-10-25 12:00:00] room slot 0: 'ZOMG Superdome' crc 0xdeadbeef icon 'zomg'")
    assert e.kind == "room" and (e["slot"], e["name"], e["crc"], e["icon"]) == (0, "ZOMG Superdome", 0xDEADBEEF, "zomg")
    e = P.parse_line("[2026-10-25 12:00:00] room slot 1: '' crc 0 icon ''")
    assert e.kind == "room" and (e["name"], e["crc"], e["icon"]) == ("", 0, "")
    # btv-inproc: the feature set and the in-process input (design 1g); counts pinned deliberately
    assert kinds["features %s (BTDB_TRACE_FEATURES %s)"] == "features"
    assert kinds["features: unknown name(s) '%s' ignored"] == "warning"
    assert kinds["input %s armed (%u-slot command ring, %u bytes, drain every 10 ms on the main run loop)"] == \
        "input_on"
    assert kinds["input drain running: main_thread=%d"] == "input_drain"
    assert kinds["input %llu %s: window point (%.1f, %.1f) base (%.1f, %.1f) key %u"] == "input_cmd"
    assert kinds["input window %ld: frame (%.1f, %.1f, %.1f, %.1f) content (%.1f, %.1f, %.1f, %.1f) view %s"] == \
        "input_window"
    assert kinds["input off: %s, every further command is refused"] == "input_off"
    assert sum(k == "input_off" for k in kinds.values()) == 7
    assert sum(k == "input_err" for k in kinds.values()) == 2  # (distinct formats: "refused", "handler raised")
    assert sum(k == "input_on" for k in kinds.values()) == 1
    ev = P.parse_log("[2026-10-26 12:00:00] features screen,input (BTDB_TRACE_FEATURES set)\n"
                     "[2026-10-26 12:00:00] input btdb_input armed (60-slot command ring, 4096 bytes, drain every 10 "
                     "ms on the main run loop)\n"
                     "[2026-10-26 12:00:01] input drain running: main_thread=1\n"
                     "[2026-10-26 12:00:09] input window 812: frame (639.0, 32.0, 1089.0, 770.0) content (639.0, "
                     "32.0, 1089.0, 742.0) view NSGLView\n"
                     "[2026-10-26 12:00:09] input 3 click: window point (544.5, 400.0) base (544.5, 370.0) key 0\n"
                     "[2026-10-26 12:00:10] input 4 refused: stale\n"
                     "[2026-10-26 12:00:11] input 5: the key handler raised\n"
                     "[2026-10-26 12:00:12] input off: the recorder is dormant, every further command is refused\n")
    assert [e.kind for e in ev] == ["features", "input_on", "input_drain", "input_window", "input_cmd", "input_err",
                                    "input_err", "input_off"]
    assert ev[0].data == {"names": ("screen", "input"), "set": True}
    assert ev[1].data == {"name": "btdb_input", "slots": 60, "bytes": 4096} and ev[2]["main_thread"] is True
    assert ev[3]["frame"] == (639.0, 32.0, 1089.0, 770.0) and ev[3]["content"][3] == 742.0
    assert ev[4].data == {"seq": 3, "cmd": "click", "window": (544.5, 400.0), "base": (544.5, 370.0), "keycode": 0}
    assert (ev[5]["seq"], ev[5]["reason"]) == (4, "stale") and ev[6]["reason"] == "the key handler raised"
    # replay-dump: the replay file lines (pinned formats)
    assert kinds["replay %s bytes=%zu map=%s players='%s' vs '%s' room='%s' icon='%s'"] == "replay"
    assert kinds["replay saved %s sha256=%s"] == "replay_saved"
    assert kinds["replay saved %s sha256=%s (no meta file: errno %d)"] == "replay_saved"
    assert kinds["replay hook armed (DownloadedReplay callback): files to %s/replays"] == "replay_armed"
    assert sum(k == "replay" for k in kinds.values()) == 1
    assert sum(k == "replay_skip" for k in kinds.values()) == 6
    assert sum(k == "replay_off" for k in kinds.values()) == 2
    # ui-tree: the UI-tree segment's lines
    ui = {f: k for f, k in kinds.items() if f.startswith(("ui ", "ui:"))}
    assert ui and all(k.startswith("ui_") for k in ui.values()), ui
    assert {"ui_armed", "ui_off", "ui_geometry", "ui_overlay", "ui_selfcheck", "ui_walk", "ui_warning"} <= \
        set(ui.values()), set(ui.values())
    assert sum(k == "ui_armed" for k in ui.values()) == 1 and sum(k == "ui_geometry" for k in ui.values()) == 4
    assert sum(k == "ui_overlay" for k in ui.values()) == 2


def test_ui_lines():
    """ui-tree: the segment / geometry / overlay / self-check lines parse to typed ``ui_*`` events."""
    ev = P.parse_log(
        "[2026-11-04 12:00:00] ui btdb_ui armed (1048576 bytes: 4 slots x 2048 widgets, image 0x100000-0x2000000)\n"
        "[2026-11-04 12:00:00] ui segment off (BTDB_TRACE_UI=off)\n"
        "[2026-11-04 12:00:01] ui geometry: NSGLView ivar encodings inputScale 'f' inputOffset '{CVec2=ff}' "
        "trueHeight 'i' trueWidth 'i' targetRes '{CVec2=ff}'\n"
        "[2026-11-04 12:00:01] ui geometry (ivars): inputScale 1.0000 inputOffset (0.00, 0.00) trueHeight 768\n"
        "[2026-11-04 12:00:01] ui geometry unavailable: no NSGLView\n"
        "[2026-11-04 12:00:02] ui: overlay callback slot 0x10 holds 0x20, expected 0x30: no overlay flag\n"
        "[2026-11-04 12:00:05] ui self-check: top screen CMainMenuScreen: 12 button-like widgets, 10 named\n"
        "[2026-11-04 12:00:05] ui tree: no buttons on CLobbyScreen -- THE UI TREE CANNOT DRIVE THIS SCREEN (3 "
        "widgets on it)\n"
        "[2026-11-04 12:00:10] ui walk: 600 walks, mean 120.0 us\n")
    assert [e.kind for e in ev] == ["ui_armed", "ui_off", "ui_geometry", "ui_geometry", "ui_geometry", "ui_overlay",
                                    "ui_selfcheck", "ui_warning", "ui_walk"]
    assert (ev[0]["name"], ev[0]["bytes"], ev[0]["slots"], ev[0]["widgets"]) == ("btdb_ui", 1048576, 4, 2048)
    assert ev[3]["method"] == "ivars" and ev[3]["ok"] and ev[4]["ok"] is False and ev[4]["note"] == "no NSGLView"
    assert ev[2]["method"] is None and ev[2]["note"].startswith("NSGLView ivar encodings")
    assert ev[7]["text"].startswith("no buttons on CLobbyScreen")


def test_replay_lines():
    """replay-dump: the dylib's ``replay`` line (one per downloaded Battles TV replay) and its follow-ups."""
    sha = "ab" * 32
    ev = P.parse_log(
        "[2026-10-29 12:00:00] replay hook armed (DownloadedReplay callback): files to /x/game data/traces/replays\n"
        "[2026-10-29 12:01:00] replay 6a1f-00_c bytes=48213 map=Park players='Pro One' vs 'x_y z' "
        "room='ZOMG Superdome' icon='zomg'\n"
        f"[2026-10-29 12:01:00] replay saved /x/game data/traces/replays/6a1f-00_c.btdbreplay sha256={sha}\n"
        "[2026-10-29 12:02:00] replay 0123456789abcdef bytes=0 map= players='' vs '' room='' icon=''\n"
        "[2026-10-29 12:02:00] replay skipped: 0 bytes (empty download)\n"
        f"[2026-10-29 12:03:00] replay saved /r/a_12345678.btdbreplay sha256={sha} (no meta file: errno 28)\n"
        "[2026-10-29 12:04:00] replay hook off: could not write the vtable entry\n")
    assert [e.kind for e in ev] == ["replay_armed", "replay", "replay_saved", "replay", "replay_skip", "replay_saved",
                                    "replay_off"]
    assert ev[0]["dir"] == "/x/game data/traces/replays"
    assert ev[1].data == {"match_id": "6a1f-00_c", "bytes": 48213, "map": "Park", "p0": "Pro One", "p1": "x_y z",
                          "room": "ZOMG Superdome", "icon": "zomg"}
    assert ev[2].data == {"path": "/x/game data/traces/replays/6a1f-00_c.btdbreplay", "sha256": sha, "meta": True}
    assert ev[3].data == {"match_id": "0123456789abcdef", "bytes": 0, "map": "", "p0": "", "p1": "", "room": "",
                          "icon": ""}
    assert ev[4]["reason"] == "0 bytes (empty download)"
    assert ev[5]["meta"] is False and ev[5]["path"] == "/r/a_12345678.btdbreplay" and ev[5]["sha256"] == sha
    assert ev[6]["reason"] == "could not write the vtable entry"


# ---------------------------------------------------------------------------------------------------------------
# RecorderLog tailer


def test_tailer_offsets_partial_lines_and_truncation(tmp_path):
    log = tmp_path / "recorder.log"
    t = P.RecorderLog(log)
    assert t.poll() == []  # missing file: no events
    log.write_text("[2026-10-25 12:00:00] old line: recorder unloaded\n", encoding="utf-8")
    t = P.RecorderLog.at_end(log)
    assert t.poll() == []
    with open(log, "a", encoding="utf-8") as f:
        f.write("[2026-10-25 12:00:01] recorder loaded into pid 9 image /x/BTDB-Steam\n[2026-10-25 12:00:01] hooks ar")
    assert [e.kind for e in t.poll()] == ["loaded"]  # the partial line waits for its newline
    with open(log, "a", encoding="utf-8") as f:
        f.write("med: slide=0x10 every=1 zlevel=1 allow_online=0 dir=/d\n")
    got = t.poll()
    assert [e.kind for e in got] == ["armed"] and got[0]["slide"] == 0x10
    assert t.last("armed") is got[0] and [e.kind for e in t.of_kind("loaded", "armed")] == ["loaded", "armed"]
    log.write_text("[2026-10-25 13:00:00] recorder unloaded\n", encoding="utf-8")  # replaced by a shorter file
    assert [e.kind for e in t.poll()] == ["unloaded"]


def test_wait_for_with_fake_clock(tmp_path):
    log = tmp_path / "recorder.log"
    now = [0.0]
    t = P.RecorderLog(log)

    def sleep(s):
        now[0] += s
        if now[0] >= 1.0 and not log.exists():
            log.write_text("[2026-10-25 12:00:00] match 4 ended (screen gone): ticks slot0=1 slot1=2 net_ticks=0 "
                           "ring_commits=3 ring_overflows=0\n", encoding="utf-8")

    e = t.wait_for({"ended"}, timeout_s=5, poll_s=0.5, sleep=sleep, clock=lambda: now[0])
    assert e is not None and e["index"] == 4 and e["why"] == "screen gone"
    assert t.wait_for({"dormant"}, timeout_s=1, poll_s=0.5, sleep=sleep, clock=lambda: now[0]) is None


# ---------------------------------------------------------------------------------------------------------------
# preconditions (one ps; text injected here)

PS = """\
    1 /sbin/launchd
  612 /Users/alex/Library/Application Support/Steam/Steam.AppBundle/Steam/Contents/MacOS/steam_osx
  640 /Users/alex/Library/Application Support/Steam/Steam.AppBundle/Steam/Contents/MacOS/steamwebhelper
"""
PS_GAME = PS + " 7001 /Users/alex/Library/Application Support/Steam/steamapps/common/Bloons TD Battles/" \
               "BTDB-Steam.app/Contents/MacOS/BTDB-Steam\n"


def test_process_listing():
    assert P.list_processes(PS)[1] == (612, "/Users/alex/Library/Application Support/Steam/Steam.AppBundle/Steam/"
                                            "Contents/MacOS/steam_osx")
    assert P.GameProcess.steam_running(PS) and not P.GameProcess.steam_running("    1 /sbin/launchd\n")
    assert P.GameProcess.game_pids(PS) == [] and P.GameProcess.game_pids(PS_GAME) == [7001]


def test_preconditions(stub, tmp_path, monkeypatch):
    assert P.preconditions(True, ps_text=PS) == []
    stop = tmp_path / "STOP"
    stop.write_text("", encoding="utf-8")
    probs = P.preconditions(True, stop_file=str(stop), ps_text="    1 /sbin/launchd\n" + PS_GAME.split("\n", 3)[3])
    assert probs == ["Steam is not running", "another BTDB-Steam is running (pid 7001)",
                     f"stop file present: {stop}"]
    monkeypatch.setenv("BTDB_RECORDER_DYLIB", str(tmp_path / "missing.dylib"))
    assert P.preconditions(False, ps_text=PS) == []
    assert P.preconditions(True, ps_text=PS)[0].startswith("recorder not built")
    monkeypatch.setenv("BTDB_APP_BIN", str(tmp_path / "nope"))
    assert P.preconditions(False, ps_text=PS) == [f"game binary not found: {tmp_path / 'nope'}"]
