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

Verify window capture, memory feed, and UI-tree actuation before entering a ranked arena room (`--ui` uses the live UI tree directly, so no `--calib` file is needed):

```bash
# Read-only practice dry run with overlay
PYTHONHASHSEED=0 python -m bloonsim.live.run practice --ui --overlay

# Armed practice match (single game, Battle School)
PYTHONHASHSEED=0 python -m bloonsim.live.run practice --ui --armed --overlay
```

## 4. Play Live Battle Arena Matches (Escalation Ladder)

> **One-time prerequisite (only if the bot refuses with `not 'matchmaking'`):**
> ```bash
> python tools/trace/build.py --matchmaking-mode
> ```

Each command below plays **one** armed live Battle Arena match using the live UI tree (`--ui`, no `--calib` required), saves a new folder under `game_data/live_sessions/arena_<UTC>/`, and automatically generates `reading.md` when the match ends.

> **Important:** `--accept-ban-risk "I accept the ban risk"` is included in every command below because `arena` otherwise prompts a **second time** on stdin right after the match loads, pausing the bot while the match clock is already running.

```bash
# Tier 1: Yellow Stadium
PYTHONHASHSEED=0 python -m bloonsim.live.run arena --ui --armed --online --accept-ban-risk "I accept the ban risk" --arena-room Yellow --overlay

# Tier 2: Rainbow Ruins
PYTHONHASHSEED=0 python -m bloonsim.live.run arena --ui --armed --online --accept-ban-risk "I accept the ban risk" --arena-room Rainbow --overlay

# Tier 3: Ceramic Crucible
PYTHONHASHSEED=0 python -m bloonsim.live.run arena --ui --armed --online --accept-ban-risk "I accept the ban risk" --arena-room Ceramic --overlay

# Tier 4: MOAB Pit
PYTHONHASHSEED=0 python -m bloonsim.live.run arena --ui --armed --online --accept-ban-risk "I accept the ban risk" --arena-room MOAB --overlay

# Tier 5: BFB Colosseum
PYTHONHASHSEED=0 python -m bloonsim.live.run arena --ui --armed --online --accept-ban-risk "I accept the ban risk" --arena-room BFB --overlay

# Tier 6: ZOMG Superdome
PYTHONHASHSEED=0 python -m bloonsim.live.run arena --ui --armed --online --accept-ban-risk "I accept the ban risk" --arena-room ZOMG --overlay
```

**Graduation rule:** Aim for 3–5 consecutive clean wins (zero actuation/perception faults) before moving up a room. Stop immediately if a match shows a recurring perception or actuation fault.

## 5. Post-Match Reading & Ledger Update (Copy-Paste Ready)

Run these right after each match — they automatically pick up your newest `arena_*` session folder with no placeholders to edit:

```bash
# Pick the newest live session folder
SESSION=$(ls -td game_data/live_sessions/arena_* | head -1)
echo "Latest session: $SESSION"

# Regenerate and print the match reading (plan/1 join + camo/regrow rush pricing)
PYTHONHASHSEED=0 python tools/match_reading.py --session "$SESSION" --md "$SESSION/reading.md"
cat "$SESSION/reading.md"

# Update docs/RESULTS.md from all live session readings
PYTHONHASHSEED=0 python tools/league.py ledger
```

Optional simulator-fidelity check on the newest match's trace (useful after any loss):

```bash
TRACE=$(ls -t "$SESSION"/traces/*.btrace | head -1)
PYTHONHASHSEED=0 python tools/exact_own_field.py "$TRACE"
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
