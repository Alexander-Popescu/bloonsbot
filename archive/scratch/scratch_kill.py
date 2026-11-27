"""Scratch (not committed): the lost match's trace replayed with NetLivePlayer (corrR_5), t21300 to t25500."""
import contextlib
import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "tools"):
    sys.path.insert(0, str(p))


def main() -> int:
    from bloonsim.live.loop import run_trace

    tr = ROOT / "game_data/live_sessions/arena_20261127_net4/traces/validation/btdb_20261127_034332_moon_landing_Arena_m1.btrace"
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        out = run_trace(str(tr), workers=0, fast=True, skip_ticks=21300, max_ticks=4200,
                        net=str(ROOT / "game_data/net/corrR_5.npz"))
    lines = buf.getvalue().splitlines()
    keep = [ln for ln in lines if "GUARANTEED" in ln or "kill started" in ln or "called off" in ln]
    print("\n".join(keep[:40]))
    rep = out.get("player_report") or {}
    print("notes:", [n for n in rep.get("notes") or [] if "kill" in n])
    print("errors:", out.get("first_errors"), "| net:", rep.get("net"), "| kill jobs:", rep.get("kill_jobs"),
          "| kills:", rep.get("kills"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
