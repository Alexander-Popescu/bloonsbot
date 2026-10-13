# Ground-truth runbook

Steps the user runs by hand. The agents never launch the game.

## Replay capture (Battles TV)

Goal: keep a local copy of the Battles TV replays the game **already downloads** while you browse it, then turn them
into a dataset. Format and addresses: `REPLAY_FORMAT.md`.

What this does and does not do:

* It only reads. It reads files the client cached or, as a fallback, the replay bytes in the game's memory at the
  moment the game itself parses them.
* No requests to Ninja Kiwi servers, no scraping, no upload. Everything stays in `replayDumps/` (gitignored).
* The game app is never modified.

All commands are run from the main checkout. `<repo>` = `/Users/alex/Documents/Programming Projects/bloonsBot`.

### 0. Once: static self-test (game closed is fine)

```
python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/replay/capture.py selftest
```

Expect `installed_matches_analysed: true` and an lldb selftest line saying the DigestReplay prologue is OK. If the
game updated (sha differs), stop: the hook offsets are for 6.24 only. The cache scan is still safe to run.

### 1. Preferred: cache watch (no debugger)

1. Start BTD Battles normally from Steam.
2. In a terminal: `python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/replay/capture.py watch`
3. Open Battles TV and open several replays. Let each one load until the match starts playing.
4. Ctrl-C the watcher, then list what was saved:
   `python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/replay/capture.py list`

If `list` shows replays, you are done with capture; go to step 3. If it saved 0 replays, the client does not keep
replay files on disk (today's scan of the cache found none), so use step 2.

### 2. Fallback: read-only lldb hook

1. Start BTD Battles and wait for the main menu.
2. Run `python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/replay/capture.py hook`.
   macOS may ask to allow Developer Tools / enter your password the first time; this is the system debugger
   authorisation. The game binary is unsigned (no hardened runtime), so attaching is allowed after that.
3. Open replays in Battles TV as usual. Each time the game parses one, the hook writes
   `replayDumps/<matchID>.btdbreplay` and `.meta.json` (map, players, createdAt from the game's own replay object),
   then lets the game continue.
4. Ctrl-C when finished: the hook removes its breakpoint and detaches. The game keeps running.

The hook is one breakpoint at `CSpectateClient::DigestReplay` (0x1000ef82a + slide). It only reads registers and
memory; it never writes to the process. It refuses to attach if the installed binary is not the analysed 6.24 build.
It also refuses if the function prologue at that address does not match.

### 3. Build the dataset

```
python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/replay/build_dataset.py
```

Writes `replayDumps/dataset/{matches,openings,eco,rushes}.json` plus `summary.json`. The output is parquet instead of
JSON if pyarrow is installed.

### Risk notes

* **Debugger attach (step 2 only):** the game freezes for a moment on attach and on each replay load (well under a
  second). Only use it while watching replays, not during a ranked match you care about. If the game crashes, it was
  most likely the attach. Restart the game; nothing on disk was changed.
* **Terms of service:** attaching a debugger to the client is a grey area even when it is read-only. The cache watch
  is the low-risk path. The hook sends nothing anywhere, but use it sparingly and only for replays.
* **Version lock:** hook offsets are for Steam/macOS 6.24. After a game update, run `selftest` again before using
  `hook`.
* **Local only:** `replayDumps/` holds other players' names and matches. It is gitignored. Do not commit, share or
  upload it.
* **First real dump:** run `capture.py list` and check that it parses (map, both loadouts, a winner). The format is
  from static analysis. If parsing fails, keep the dump (it is saved even when parsing fails) and report the error.
