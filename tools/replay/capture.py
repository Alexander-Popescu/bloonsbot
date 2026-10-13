"""Capture Battles TV replays the BTD Battles client downloads, into replayDumps/ (local only).

Passive and read-only. Nothing here talks to Ninja Kiwi servers, modifies the game, or uploads anything.

Modes (least invasive first):

  scan      one pass over the client's cache dirs; copies every cached replay file into replayDumps/.
            The client saves downloads through NKFileClient (``RequestReplayData`` @0x100315814 ->
            ``NKFileClient::Download``; save path ``NKFileClientImpl::ConstructSavePath`` @0x1008322b2 =
            <download dir>/<md5("url:"+...)>/<file name>, i.e. Steam/userdata/<id>/444640/local/Data/Cache/
            com.ninjakiwi.link/<md5>/<match id>), then reads the file back (``RequestReplayDataResponse``
            @0x1003162ea). Files are recognised by content (container + message tags), not by name.
  watch     the same, polled every --interval s while you browse Battles TV (catches short-lived files).
  hook      fallback when the cache keeps nothing: attaches lldb to the running client with ONE breakpoint at
            ``CSpectateClient::DigestReplay`` (0x1000ef82a) and reads the replay bytes from memory on every
            replay you open (``tools/replay/_lldb_hook.py``). Ctrl-C detaches.
  selftest  static checks only (no process): the installed binary is the analysed 6.24 build, and lldb resolves
            DigestReplay at 0x1000ef82a with the expected prologue.
  list      parsed summary of the dumps already captured.

Usage:
  python3 -I tools/venv_run.py <repo> tools/replay/capture.py scan|watch|hook|selftest|list [--out DIR] ...
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[2]))  # repo (worktree) root for `import bloonsim`

from bloonsim.replay.parser import looks_like_replay, parse_replay, sidecar_path  # noqa: E402

APP_BINARY = Path.home() / "Library/Application Support/Steam/steamapps/common/Bloons TD Battles/BTDB-Steam.app" \
    / "Contents/MacOS/BTDB-Steam"
STEAM_APP_ID = "444640"
MAX_FILE = 64 << 20
STATE_FILE = ".capture_state.json"


def main_checkout_root() -> Path:
    """The main checkout (has a .git directory); worktrees under wt/ have a .git file."""
    for p in HERE.parents:
        if (p / ".git").is_dir():
            return p
    return HERE.parents[2]


DEFAULT_OUT = main_checkout_root() / "replayDumps"
ANALYSED_BINARY = main_checkout_root() / "game_data/bin/BTDB-Steam"


def default_cache_roots() -> list[Path]:
    home = Path.home()
    roots = [Path(p) for p in glob.glob(str(home / f"Library/Application Support/Steam/userdata/*/{STEAM_APP_ID}"
                                                  / "local/Data/Cache"))]
    roots += [Path(p) for p in glob.glob(str(home / "Library/Caches/com.ninjakiwi*"))]
    roots += [Path(p) for p in glob.glob(str(home / "Library/Application Support/NinjaKiwi"))]
    return [r for r in roots if r.is_dir()]


def log(msg: str) -> None:
    print(f"[capture {time.strftime('%H:%M:%S')}] {msg}", flush=True)


# ---- cache scan (read-only on the source side) ----

def _load_state(out: Path) -> dict:
    try:
        return json.loads((out / STATE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_state(out: Path, state: dict) -> None:
    tmp = out / (STATE_FILE + ".tmp")
    tmp.write_text(json.dumps(state, indent=0), encoding="utf-8")
    os.replace(tmp, out / STATE_FILE)


def _existing_hashes(out: Path) -> set[str]:
    hs = set()
    for p in out.glob("*.btdbreplay.meta.json"):
        try:
            hs.add(json.loads(p.read_text(encoding="utf-8")).get("sha256"))
        except (OSError, ValueError):
            pass
    return hs


def save_dump(data: bytes, out: Path, meta: dict, name_hint: str | None) -> Path | None:
    """Write ``<name>.btdbreplay`` + ``.meta.json`` into ``out`` (skips identical content)."""
    sha = hashlib.sha256(data).hexdigest()
    if sha in _existing_hashes(out):
        return None
    try:
        rep = parse_replay(data, with_actions=False)
        meta.setdefault("map", rep.metadata.map)
        meta["messages"] = rep.metadata.message_count
    except Exception as e:  # keep the bytes anyway; the parser may lag a format change
        meta["parse_error"] = str(e)
    safe = "".join(c for c in (name_hint or "") if c.isalnum() or c in "-_") or sha[:16]
    path = out / f"{safe}.btdbreplay"
    if path.exists():
        path = out / f"{safe}_{sha[:8]}.btdbreplay"
    meta.update({"format": "btdb-replay-dump", "version": 1, "sha256": sha, "size": len(data),
                 "captured_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "game_version": "6.24"})
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)
    sidecar_path(path).write_text(json.dumps(meta, indent=1), encoding="utf-8")
    return path


def scan_once(roots: list[Path], out: Path, state: dict) -> list[Path]:
    """Read every not-yet-seen file under ``roots``; copy the ones that are replays. Never writes to ``roots``."""
    saved: list[Path] = []
    seen = state.setdefault("seen", {})
    for root in roots:
        for dirpath, _dirs, files in os.walk(root):
            for fn in files:
                p = Path(dirpath) / fn
                try:
                    st = p.stat()
                except OSError:
                    continue
                key = str(p)
                sig = f"{st.st_size}:{st.st_mtime_ns}"
                if seen.get(key) == sig or st.st_size < 16 or st.st_size > MAX_FILE:
                    continue
                try:
                    data = p.read_bytes()
                except OSError:
                    continue  # vanished or locked; retried next pass (signature not recorded)
                seen[key] = sig
                if not looks_like_replay(data):
                    continue
                meta = {"source": "nk_cache", "cache_path": key, "match_id": fn,
                        "cache_mtime": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(st.st_mtime))}
                path = save_dump(data, out, meta, fn)
                if path is not None:
                    saved.append(path)
                    log(f"saved {path.name} from {key}")
    return saved


def cmd_scan(a: argparse.Namespace, watch: bool) -> int:
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    roots = [Path(r) for r in a.cache_root] if a.cache_root else default_cache_roots()
    if not roots:
        log("no client cache directory found (has BTD Battles run on this account?)")
        return 1
    log("scanning (read-only): " + "; ".join(str(r) for r in roots))
    state = _load_state(out)
    total: list[Path] = []
    t_end = None if a.duration is None else time.time() + a.duration
    try:
        while True:
            total += scan_once(roots, out, state)
            _save_state(out, state)
            if not watch or (t_end is not None and time.time() >= t_end):
                break
            time.sleep(a.interval)
    except KeyboardInterrupt:
        log("stopped")
    _save_state(out, state)
    log(f"{len(total)} new replay(s) in {out}")
    return 0


# ---- lldb hook ----

def _find_pid() -> int | None:
    r = subprocess.run(["pgrep", "-x", "BTDB-Steam"], capture_output=True, text=True)
    pids = [int(x) for x in r.stdout.split()]
    return pids[0] if len(pids) == 1 else None


def _lldb_python() -> tuple[list[str], dict[str, str]]:
    lldb_path = subprocess.run(["lldb", "-P"], capture_output=True, text=True).stdout.strip()
    env = dict(os.environ)
    env["PYTHONPATH"] = lldb_path
    env.pop("PYTHONHOME", None)
    return ["xcrun", "python3"], env


def file_sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def cmd_selftest(a: argparse.Namespace) -> int:
    res: dict = {}
    if APP_BINARY.is_file() and ANALYSED_BINARY.is_file():
        res["installed_matches_analysed"] = file_sha256(APP_BINARY) == file_sha256(ANALYSED_BINARY)
    else:
        res["installed_matches_analysed"] = None
        res["missing"] = [str(p) for p in (APP_BINARY, ANALYSED_BINARY) if not p.is_file()]
    py, env = _lldb_python()
    target = ANALYSED_BINARY if ANALYSED_BINARY.is_file() else APP_BINARY
    r = subprocess.run(py + [str(HERE.parent / "_lldb_hook.py"), "--selftest", str(target)], capture_output=True,
                       text=True, env=env)
    res["lldb_selftest_rc"] = r.returncode
    res["lldb_selftest"] = (r.stdout.strip() or r.stderr.strip())[-2000:]
    res["cache_roots"] = [str(p) for p in default_cache_roots()]
    print(json.dumps(res, indent=1))
    return 0 if r.returncode == 0 and res["installed_matches_analysed"] is not False else 1


def cmd_hook(a: argparse.Namespace) -> int:
    if APP_BINARY.is_file() and ANALYSED_BINARY.is_file() and file_sha256(APP_BINARY) != file_sha256(ANALYSED_BINARY):
        log("installed game binary differs from the analysed 6.24 copy; offsets may be wrong. Not hooking.")
        return 3
    pid = a.pid or _find_pid()
    if pid is None:
        log("BTDB-Steam is not running (or several instances); start the game first or pass --pid")
        return 2
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    py, env = _lldb_python()
    cmd = py + [str(HERE.parent / "_lldb_hook.py"), "--pid", str(pid), "--out", str(out)]
    if a.duration:
        cmd += ["--duration", str(a.duration)]
    log(f"starting lldb worker for pid {pid}")
    try:
        return subprocess.call(cmd, env=env)
    except KeyboardInterrupt:
        return 0


def cmd_list(a: argparse.Namespace) -> int:
    out = Path(a.out)
    for p in sorted(out.glob("*.btdbreplay")):
        try:
            from bloonsim.replay import load_replay

            rep = load_replay(p)
            m = rep.metadata
            print(f"{p.name}: map={m.map} msgs={m.message_count} dur={m.duration:.0f}s rounds={m.rounds_reached} "
                  f"winner={m.winner} ({m.end_reason}) actions={len(rep.actions)} "
                  f"loadouts={[pl.towers for pl in m.players]}")
        except Exception as e:
            print(f"{p.name}: PARSE ERROR {e}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=["scan", "watch", "hook", "selftest", "list"])
    ap.add_argument("--out", default=str(DEFAULT_OUT), help="dump directory (default: <main checkout>/replayDumps)")
    ap.add_argument("--cache-root", action="append", help="cache dir to scan (repeatable; default: auto)")
    ap.add_argument("--interval", type=float, default=0.5, help="watch: poll interval in s")
    ap.add_argument("--duration", type=float, help="watch/hook: stop after this many seconds")
    ap.add_argument("--pid", type=int, help="hook: BTDB-Steam pid (default: pgrep)")
    a = ap.parse_args(argv)
    if a.mode == "scan":
        return cmd_scan(a, watch=False)
    if a.mode == "watch":
        return cmd_scan(a, watch=True)
    if a.mode == "hook":
        return cmd_hook(a)
    if a.mode == "selftest":
        return cmd_selftest(a)
    return cmd_list(a)


if __name__ == "__main__":
    sys.exit(main())
