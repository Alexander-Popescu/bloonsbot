"""What the headless Battles TV harvester (``bloonsim.btv.harvest`` / ``__main__``) keeps of the recorder's session
module: the default directories, the exit codes, the pro-room rule and the session log.

The menu-walking recorder's session loop (launch -> T100 board -> pick -> watch -> accept, the dry runs, the click
script, the navigator / picker adapters) is archived in ``archive/btv_recorder/bloonsim/btv/session_recorder.py``
(last run in bbeff39a); the log, stop switch and guarded backend live in :mod:`bloonsim.live.session`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from bloonsim.live.session import SessionLog  # noqa: F401  (the harvester's log; re-exported)

DEFAULT_TRACES = Path("game_data/traces")
DEFAULT_CALIB_DIR = Path("screen_calibration/btv")
#: the dataset holds pro games only (user, 2026-10-29): a match whose recorded arena room (recorder v8 ``room``
#: line: name + icon) holds none of these words is not ingested. The arena order from the top (user, 2026-10-29):
#: the boss arenas, ZOMG Superdome, BFB Colosseum, then MOAB Pit ("not that crazy": out), Ceramic Crucible is
#: several arenas down (out). Tournaments count. Room ids seen in the 2026-10-29 harvests: ZOMG, ZOMG_Club, BFB,
#: Boss_Dreadbloon, Current_Tournament, MOAB_Club, Ceramic, Ceramic_Club, Lead_Club, Rainbow, White, Yellow.
#: A match with no room line (older recorder) is left out of the pro tables and counted as ``room unknown``.
PRO_ROOM_WORDS = "boss,zomg,bfb,bloonarius,dreadbloon,lych,phayze,vortex,blastapopoulos,tournament"


def pro_room(run: Mapping[str, Any], words: str = PRO_ROOM_WORDS) -> tuple[bool | None, str]:
    """(pro, room text) of a recorded iteration: None when no room was recorded (unknown: ingested, flagged),
    else whether the room's name or icon holds one of ``words`` (case-insensitive)."""
    rooms = [e for e in run.get("recorder", []) if e.get("kind") == "room"]
    if not rooms and run.get("replay"):  # the replay posture: the room comes with the captured file's metadata
        rooms = [{"name": run["replay"].get("room") or "", "icon": run["replay"].get("icon") or ""}]
    if not rooms:
        return None, ""
    text = " ".join(f"{e.get('name', '')} {e.get('icon', '')}" for e in rooms).strip()
    low = text.lower()
    if not low:
        return None, ""
    ok = any(w.strip() and w.strip().lower() in low for w in words.split(","))
    return ok, text


EXIT_OK, EXIT_FAILED, EXIT_USAGE, EXIT_REFUSED, EXIT_HUMAN, EXIT_SAFETY = 0, 1, 2, 3, 4, 5
