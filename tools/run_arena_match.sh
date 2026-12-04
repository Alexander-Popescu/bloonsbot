#!/usr/bin/env bash
set -euo pipefail

ROOM="${1:-Yellow}"
REPO="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO"

if [[ -f ".venv/bin/activate" ]]; then
  # shellcheck disable=SC1091
  source .venv/bin/activate
fi

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
SNAME="arena_${STAMP}_${ROOM}"
SESSION="game_data/live_sessions/${SNAME}"
RUNNER="${ARENA_RUNNER_CMD:-python -m bloonsim.live.run}"

echo "=== Starting 1 armed arena match in room: $ROOM ==="
echo "=== Session dir: $SESSION ==="
set +e
# shellcheck disable=SC2086
PYTHONHASHSEED=0 $RUNNER arena \
  --ui --armed --online \
  --accept-ban-risk "I accept the ban risk" \
  --arena-room "$ROOM" \
  --session-dir "$SESSION" \
  --overlay
RUN_RC=$?
set -e

if [[ ! -d "$SESSION" ]]; then
  echo "ERROR: Launch failed (rc=$RUN_RC) and created no session directory ($SESSION). Nothing archived." >&2
  exit "${RUN_RC:-1}"
fi

echo ""
echo "=== Match process exited (rc=$RUN_RC) -> $SESSION ==="

if [[ ! -f "$SESSION/summary.json" ]]; then
  ARCHIVE="${SNAME}_PARTIAL.tar.gz"
  tar -czf "$ARCHIVE" -C game_data/live_sessions "$SNAME"
  echo "WARNING: Incomplete/aborted run (no summary.json). Partial files preserved in $REPO/$ARCHIVE." >&2
  exit "${RUN_RC:-1}"
fi

echo "=== Generating match reading ($SESSION/reading.md) ==="
PYTHONHASHSEED=0 python tools/match_reading.py \
  --session "$SESSION" \
  --md "$SESSION/reading.md" >/dev/null

if [[ "${SKIP_LEDGER:-0}" != "1" ]]; then
  echo "=== Updating docs/RESULTS.md ==="
  PYTHONHASHSEED=0 python tools/league.py ledger || true

  if ! git diff --quiet docs/RESULTS.md; then
    git add docs/RESULTS.md
    git commit -m "Record live arena session $SNAME ($ROOM)"
    git push origin main || echo "Note: git push skipped/failed; push manually when ready."
  fi
fi

ARCHIVE="${SNAME}.tar.gz"
tar -czf "$ARCHIVE" -C game_data/live_sessions "$SNAME"
echo ""
echo "=== Ready for Qualia analysis ==="
echo "  Session:  $SESSION"
echo "  Reading:  $SESSION/reading.md"
echo "  Archive:  $REPO/$ARCHIVE  (upload this to Qualia)"
