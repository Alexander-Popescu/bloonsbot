"""Field detection in worker processes (true parallelism for the two sides; the readers are GIL-bound).  [IO]

Each worker builds its own GameData, side models and bloon model once (``_init``), then answers
``detect(side, unit_crop, canon_crop, exclude, avoid, allow_regrow)`` calls with plain detection lists.
"""

from __future__ import annotations

from typing import Any, Sequence

_STATE: dict[str, Any] = {}


def _init(map_name: str, occluders: Sequence[tuple[float, float, float, float]], detector: str = "pursuit") -> None:
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.data.locate import find_game_data_root
    from bloonsim.screen.art import default_art
    from bloonsim.screen.readers.field import FieldReader, SideModel, default_bloon_model

    gd = load_game_data(find_game_data_root())
    art = default_art()
    bm = default_bloon_model()
    _STATE["readers"] = {s: FieldReader(SideModel.build(gd, art, map_name, s, occluder_rects=occluders), bm,
                                        method=detector)
                         for s in ("left", "right")}
    if detector == "pursuit":  # build the template bank and per-side caches now, not on the first frame
        import numpy as np

        for r in _STATE["readers"].values():
            r.detect_bloons(np.zeros((320, 240, 3), np.uint8), np.zeros((640, 480, 3), np.uint8))


def detect(side: str, unit: Any, canon: Any, exclude: Any, avoid: Any, allow_regrow: bool) -> list:
    fr = _STATE["readers"][side]
    return fr.detect_bloons(unit, canon, exclude=exclude, allow_regrow=allow_regrow, avoid=avoid)


def detect_timed(side: str, unit: Any, canon: Any, exclude: Any, avoid: Any, allow_regrow: bool
                 ) -> tuple[list, float]:
    """``detect`` plus the CPU milliseconds it took in this worker (load-independent cost, unlike wall time)."""
    import time

    c0 = time.thread_time()
    out = detect(side, unit, canon, exclude, avoid, allow_regrow)
    return out, (time.thread_time() - c0) * 1000


def warm(_x: int = 0) -> bool:
    return "readers" in _STATE


def make_pool(map_name: str, occluders: Sequence[tuple[float, float, float, float]], workers: int = 2,
              detector: str = "pursuit") -> Any:
    import multiprocessing as mp
    from concurrent.futures import ProcessPoolExecutor

    pool = ProcessPoolExecutor(max_workers=workers, mp_context=mp.get_context("spawn"), initializer=_init,
                               initargs=(map_name, tuple(tuple(r) for r in occluders), detector))
    # start both workers now (model building takes a moment), not on the first frame
    list(pool.map(warm, range(workers)))
    return pool
