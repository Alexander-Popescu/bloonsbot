"""The signs of a silently flagged account (``docs/live/ACCOUNT_SAFETY_2026-11-01.md`` §4.6, §5 item 8).

A flag is silent: the client says nothing, matchmaking pairs the account with other flagged players only. The signs
(Blooncyclopedia quoting Ninja Kiwi's "Account Flagged for Hacking" article, players' reports; ACCOUNT_SAFETY §3):

* :data:`NO_DATA`: the Weekly Competition leaderboard shows "No data found";
* :data:`VERSION_SPACE`: the version string (settings screen) holds a space;
* :data:`SLOW_MATCHMAKING`: the matchmaking wait is above a threshold (seconds; a parameter, the default
  :data:`WAIT_THRESHOLD_S` is a guess the owner sets: players in the flagged pool report hours).

Input: the text of the screens as the existing readers give it, no new perception: ``bloonsim/screen/readers/text.py``
(``TextReader.read(...).text`` of the leaderboard area, of the version field) or a string the memory route provides
(the ``/btdb_screen`` segment, ``bloonsim/btv/memscreen.py``, names the screen; the version string itself would come
from memory once a hook reads it). Keys of ``texts``: ``"leaderboard"`` (any text read on the Weekly Competition
leaderboard screen) and ``"version"`` (the bare version value as shown, e.g. ``"6.24"``, not stripped: the space is
the sign). A key that is absent or empty is not checked and is listed in :attr:`FlagReport.unchecked`, so an empty
capture never reads as clean by accident (``ok`` only says that no sign was seen).

CLI (a saved capture: ``{"texts": {...}, "wait_s": s}`` or the same keys flat)::

    python -m bloonsim.live.flagsign --from-json capture.json [--wait-threshold 600]

prints the report as JSON; exit 0 = no sign, 1 = a sign, 2 = unreadable input.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

NO_DATA = "leaderboard_no_data"
VERSION_SPACE = "version_space"
SLOW_MATCHMAKING = "slow_matchmaking"
SIGNS = (NO_DATA, VERSION_SPACE, SLOW_MATCHMAKING)
#: seconds of matchmaking wait above which the wait counts as a sign (a guess: the owner sets it)
WAIT_THRESHOLD_S = 600.0
#: "No data found", tolerant of the reader dropping or doubling spaces and of case
_NO_DATA_RX = re.compile(r"no\s*data\s*found", re.IGNORECASE)


@dataclass(frozen=True)
class FlagReport:
    """``signs``: the signs seen (names of :data:`SIGNS`); ``ok``: no sign seen; ``unchecked``: inputs that were
    not given; ``details``: what each sign rests on."""

    signs: list[str]
    ok: bool
    unchecked: list[str] = field(default_factory=list)
    details: dict[str, str] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        return {"ok": self.ok, "signs": list(self.signs), "unchecked": list(self.unchecked),
                "details": dict(self.details)}


def check(texts: Mapping[str, str], wait_s: float | None, *,
          wait_threshold_s: float = WAIT_THRESHOLD_S) -> FlagReport:
    """The flag signs in ``texts`` (``"leaderboard"``, ``"version"``) and the matchmaking wait ``wait_s``."""
    signs: list[str] = []
    unchecked: list[str] = []
    details: dict[str, str] = {}
    lb = texts.get("leaderboard")
    if not lb:
        unchecked.append("leaderboard")
    elif _NO_DATA_RX.search(str(lb)):
        signs.append(NO_DATA)
        details[NO_DATA] = f"leaderboard text {str(lb)[:80]!r}"
    ver = texts.get("version")
    if ver is None or not str(ver).strip():
        unchecked.append("version")
    elif re.search(r"\s", str(ver)):
        signs.append(VERSION_SPACE)
        details[VERSION_SPACE] = f"version string {str(ver)!r}"
    if wait_s is None:
        unchecked.append("wait_s")
    elif float(wait_s) > float(wait_threshold_s):
        signs.append(SLOW_MATCHMAKING)
        details[SLOW_MATCHMAKING] = f"matchmaking wait {float(wait_s):g} s > {float(wait_threshold_s):g} s"
    return FlagReport(signs, not signs, unchecked, details)


def from_capture(d: Mapping[str, Any]) -> tuple[dict[str, str], float | None]:
    """``(texts, wait_s)`` of a saved capture: ``{"texts": {...}, "wait_s": s}``, or the text keys flat."""
    raw = d.get("texts") if isinstance(d.get("texts"), Mapping) else {k: v for k, v in d.items() if k != "wait_s"}
    texts = {str(k): str(v) for k, v in raw.items() if isinstance(v, str)}
    w = d.get("wait_s")
    return texts, None if w is None else float(w)


def _main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m bloonsim.live.flagsign",
                                 description="Flag signs (ACCOUNT_SAFETY §5 item 8) of a saved screen-text capture.")
    ap.add_argument("--from-json", type=Path, required=True, help="capture: {\"texts\": {\"leaderboard\", "
                                                                  "\"version\"}, \"wait_s\": s}")
    ap.add_argument("--wait-threshold", type=float, default=WAIT_THRESHOLD_S,
                    help="matchmaking wait in seconds above which it is a sign (default %(default)g)")
    a = ap.parse_args(argv)
    try:
        d = json.loads(a.from_json.read_text(encoding="utf-8"))
        if not isinstance(d, Mapping):
            raise ValueError("a capture is a JSON object")
        texts, wait_s = from_capture(d)
    except (OSError, ValueError, TypeError) as e:
        print(f"{a.from_json}: {e}", file=sys.stderr)
        return 2
    rep = check(texts, wait_s, wait_threshold_s=a.wait_threshold)
    print(json.dumps(rep.to_json()))
    return 0 if rep.ok else 1


if __name__ == "__main__":
    raise SystemExit(_main())
