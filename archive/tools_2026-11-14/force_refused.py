"""Follow-up item 13: the DefenceLab's wait-row-refused fallback forced once, offline (no game): the live loop's
replay mode (``bloonsim.live.loop.run_trace``, the smoke's live step) on the newest recorded session, with the first
wait line row of a root read as refused (its fork records dropped). The fallback must queue the root's options on
the natural rounds alone (``line wait refused`` in the generation's notes) and their rows must land.

    python tools/force_refused.py [--ticks N]
"""

from __future__ import annotations

import argparse
import contextlib
import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main(argv: list[str] | None = None) -> int:
    from bloonsim.decision_core.options import WAIT_KEY
    from bloonsim.lab import defence as D
    from bloonsim.live.loop import run_trace

    sys.path.insert(0, str(ROOT / "tools"))
    from smoke import _newest_session_trace  # noqa: E402 - the smoke's own session pick

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--ticks", type=int, default=1500)
    ap.add_argument("--workers", type=int, default=0, help="the labs' pool (0: in process, the patch applies)")
    a = ap.parse_args(argv)
    seen: dict = {"forced": None, "gen": None, "rows_after": 0, "notes": []}
    orig = D.DefenceLab._line_row

    def patched(self, g, key, end, recs, scen=("nat",)):
        if key == WAIT_KEY and seen["forced"] is None and g.line_scen is not None:
            seen["forced"], seen["gen"] = int(g.tick), g
            recs = [None] * (len(recs) if isinstance(recs, (list, tuple)) else 1)
        out = orig(self, g, key, end, recs, scen)
        if seen["gen"] is g and key != WAIT_KEY and out is not None and not out.get("refused"):
            seen["rows_after"] += 1
        return out

    D.DefenceLab._line_row = patched
    try:
        _session, trace = _newest_session_trace()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            # the trace's real clock: the labs (a background thread) get the time a match gives them
            run_trace(str(trace), workers=int(a.workers), fast=False, max_ticks=int(a.ticks), core="tables")
    finally:
        D.DefenceLab._line_row = orig
    g = seen["gen"]
    notes = [n for n in (g.notes if g is not None else []) if "wait refused" in n]
    print(f"forced a refused wait row at root t{seen['forced']}: fallback note {notes[:1] or 'MISSING'}; option rows "
          f"landed on that root after it {seen['rows_after']} (of {0 if g is None else len(g.openings) - 1} options)")
    return 0 if (g is not None and notes and seen["rows_after"] > 0) else 1


if __name__ == "__main__":
    sys.exit(main())
