# Wave 4: macOS Live Play Runbook

This runbook takes the validated `main` bot (`71.0` full 277-game score, `89W / 0L`, `12/64` visible-wealth push deaths, `0` errors) into live Battle Arena matches on macOS and brings the session results back to Qualia.

## 1. Sync `main` onto Your Mac

If you pushed from Qualia after granting write scope, pull normally:

```bash
cd "/Users/alex/Documents/Programming Projects/bloonsBot"
git fetch origin
git checkout main
git pull --ff-only origin main
```

If Qualia's GitHub token was read-only (HTTP 403), download `bloonsbot-wave4.bundle` from the workspace root and fast-forward locally:

```bash
cd "/Users/alex/Documents/Programming Projects/bloonsBot"
git fetch /path/to/bloonsbot-wave4.bundle main:refs/remotes/qualia/main
git checkout main
git merge --ff-only qualia/main
git push origin main
```

## 2. Rebuild macOS arm64 C++ Extensions & Run Smoke Check

Always rebuild `_ccore` and `_cfull` on macOS after pulling (Linux `.so` binaries are ignored and incompatible with arm64):

```bash
source .venv/bin/activate
python tools/build_core.py
PYTHONHASHSEED=0 python tools/smoke.py
```

Confirm all 4 checks print `ok` (`import`, `maps`, `game`, `live replay`) and `smoke: passed`.

## 3. Optional Pre-Flight Practice Check (Dry Run / Armed)

Verify window capture, memory feed, and actuation before entering a ranked arena room:

```bash
# Read-only practice dry run with overlay
python -m bloonsim.live.run practice --overlay

# Armed practice match (single game, Battle School)
python -m bloonsim.live.run practice --armed --overlay
```

## 4. Play Live Battle Arena Matches (Escalation Ladder)

Each command plays **one** match, writes a new session folder under `game_data/live_sessions/arena_<UTC>/`, and automatically runs the repaired `tools/match_reading.py` to generate `reading.md`.

> **Important:** Yellow Stadium is the default fixed-point room. Any higher room (`White`, `Lead`, `Rainbow`, `Ceramic`, `MOAB`, `BFB`, `ZOMG`) **requires `--ui`**.
>
> You will be prompted to type `I accept the ban risk` on stdin (or pass `--accept-ban-risk "I accept the ban risk"`).

```bash
# Tier 1: Yellow Stadium (default fixed-point path)
python -m bloonsim.live.run arena --overlay

# Tier 2: Rainbow Ruins (requires --ui)
python -m bloonsim.live.run arena --ui --arena-room Rainbow --overlay

# Tier 3: Ceramic Crucible
python -m bloonsim.live.run arena --ui --arena-room Ceramic --overlay

# Tier 4: MOAB Pit
python -m bloonsim.live.run arena --ui --arena-room MOAB --overlay

# Tier 5: BFB Colosseum
python -m bloonsim.live.run arena --ui --arena-room BFB --overlay

# Tier 6: ZOMG Superdome
python -m bloonsim.live.run arena --ui --arena-room ZOMG --overlay
```

**Graduation rule:** Aim for 3–5 consecutive clean wins (zero actuation/perception faults) before moving up a room. Stop immediately if a match shows a recurring perception or actuation fault.

## 5. Post-Match Reading & Ledger Update

After each match (replace `<SESSION_DIR>` with the newest `game_data/live_sessions/arena_*` folder):

```bash
# Re-run or inspect the match reading (repaired plan/1 join + camo/regrow rush pricing)
python tools/match_reading.py --session game_data/live_sessions/<SESSION_DIR> --md game_data/live_sessions/<SESSION_DIR>/reading.md
cat game_data/live_sessions/<SESSION_DIR>/reading.md

# Update docs/RESULTS.md from all live session readings
python tools/league.py ledger
```

Optional simulator-fidelity check on a specific loss trace:

```bash
python tools/exact_own_field.py game_data/live_sessions/<SESSION_DIR>/traces/<trace>.btrace
```

## 6. Send Results Back to Qualia

Commit `docs/RESULTS.md` if updated, push to GitHub, and zip the new session folders to upload into this Qualia workspace (`game_data/live_sessions/` is git-ignored):

```bash
# 1. Push updated ledger to GitHub
git add docs/RESULTS.md
git commit -m "Record Wave 4 live arena results"
git push origin main

# 2. Bundle new live sessions for upload into Qualia
tar -czf wave4_live_sessions.tar.gz -C game_data/live_sessions <SESSION_DIR_1> <SESSION_DIR_2>
```

Upload `wave4_live_sessions.tar.gz` to Qualia chat (or extract into `game_data/live_sessions/`) and we will extract the new human seats, run post-mortems, and tune Wave 5 against real ZOMG-tier opponents.
