"""Long runs (past the harness's 180 s per command): a tools/ script started detached, waited on in steps, stopped.

  bg.py start NAME [--minutes M] -- <script under tools/> <args...>   (M default 14, at most 14)
  bg.py wait NAME [--seconds S]                                        (S default 160, at most 165)
  bg.py stop NAME
  bg.py list

The run is `<this python> -I -u tools/venv_run.py <this worktree> tools/<script> <args>` under a wrapper (`bg.py _run`)
that leads its own process group, ends the group at the limit and appends `BG: exit <code> after <s> s` or
`BG: stopped at the limit` to game_data/bg/NAME.log (stdout and stderr). game_data/bg/NAME.json: pid (the group),
command, start time.
"""
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BG = ROOT / "game_data" / "bg"


def _tail(name: str, n: int = 30) -> list[str]:
    log = BG / f"{name}.log"
    return log.read_text(errors="replace").splitlines()[-n:] if log.exists() else []


def _running(name: str) -> bool:
    meta = BG / f"{name}.json"
    if not meta.exists() or any(x.startswith("BG: ") for x in _tail(name, 1)):
        return False
    try:
        os.killpg(json.loads(meta.read_text())["pid"], 0)
    except ProcessLookupError:
        return False
    return True


def _run(name: str, minutes: float, cmd: list[str]) -> None:
    t0 = time.time()
    with open(BG / f"{name}.log", "ab") as fh:
        p = subprocess.Popen(cmd, cwd=ROOT, stdout=fh, stderr=fh, stdin=subprocess.DEVNULL)
    signal.signal(signal.SIGTERM, signal.SIG_IGN)  # `stop` terminates the group; the wrapper stays to log the exit
    try:
        line = f"BG: exit {p.wait(minutes * 60)} after {time.time() - t0:.0f} s"
    except subprocess.TimeoutExpired:
        os.killpg(0, signal.SIGTERM)
        try:
            p.wait(10)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
        line = "BG: stopped at the limit"
    with open(BG / f"{name}.log", "a") as fh:
        fh.write(f"\n{line}\n")
    os.killpg(0, signal.SIGKILL)  # leftovers of the group, and the wrapper


def main(a: list[str]) -> None:
    cmd, name = a[0] if a else "", a[1] if len(a) > 1 else ""
    if cmd == "_run":
        return _run(name, float(a[2]), a[4:])
    if cmd == "list":
        for meta in sorted(BG.glob("*.json")):
            m = json.loads(meta.read_text())
            print(f"{meta.stem}: {'running' if _running(meta.stem) else 'ended'}, started "
                  f"{time.strftime('%H:%M:%S', time.localtime(m['start']))}, {' '.join(m['command'][5:])}")
        return
    if not name:
        sys.exit(__doc__)
    if cmd == "start":
        minutes, rest = 14.0, a[2:]
        if rest[:1] == ["--minutes"]:
            # a live match (live_run.py) must never be cut mid-game: it may run 60 minutes; anything else 14
            # and a training run (net.py: collect / train / gate / selfplay) 120, so games are not cut every 14 minutes
            cap = 60.0 if "live_run.py" in rest else 120.0 if "net.py" in rest else 14.0
            minutes, rest = min(float(rest[1]), cap), rest[2:]
        if rest[:1] != ["--"] or len(rest) < 2:
            sys.exit(__doc__)
        script = (ROOT / "tools" / rest[1]).resolve()
        if script.suffix != ".py" or not script.is_file() or (ROOT / "tools") not in script.parents:
            sys.exit(f"bg: {rest[1]} is not a script under tools/")
        if _running(name):
            sys.exit(f"bg: {name} is still running")
        BG.mkdir(parents=True, exist_ok=True)
        run = [sys.executable, "-I", "-u", str(ROOT / "tools" / "venv_run.py"), str(ROOT),
               str(script.relative_to(ROOT)), *rest[2:]]
        (BG / f"{name}.log").write_text("")
        with open(BG / f"{name}.log", "ab") as fh:
            p = subprocess.Popen([sys.executable, "-I", str(Path(__file__).resolve()), "_run", name, str(minutes), "--",
                                  *run], cwd=ROOT, stdout=subprocess.DEVNULL, stderr=fh, stdin=subprocess.DEVNULL,
                                 start_new_session=True)
        (BG / f"{name}.json").write_text(json.dumps({"pid": p.pid, "command": run, "start": time.time()}))
        print(f"bg: {name} started, pid {p.pid}, limit {minutes:g} min; log {BG / f'{name}.log'}")
        return
    meta = BG / f"{name}.json"
    if not meta.exists():
        sys.exit(f"bg: no run {name}")
    m = json.loads(meta.read_text())
    if cmd == "wait":
        seconds = min(float(a[3]), 165.0) if a[2:3] == ["--seconds"] else 160.0
        end = time.time() + seconds
        while _running(name) and time.time() < end:
            time.sleep(1)
    elif cmd == "stop":
        if _running(name):
            os.killpg(m["pid"], signal.SIGTERM)
            for _ in range(15):
                if not _running(name):
                    break
                time.sleep(1)
            else:
                os.killpg(m["pid"], signal.SIGKILL)
                with open(BG / f"{name}.log", "a") as fh:
                    fh.write("\nBG: killed by stop\n")
    else:
        sys.exit(__doc__)
    print(f"bg: {name} {'running' if _running(name) else 'ended'}, {time.time() - m['start']:.0f} s since start")
    print("\n".join(_tail(name)))


if __name__ == "__main__":
    main(sys.argv[1:])
