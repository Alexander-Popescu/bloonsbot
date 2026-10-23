"""A think's fork base is a plain match, whatever the importer models (branch ``live-powerready``).

The importer keeps what our client sees: an offline Training match or an online guest is a client config
(``MatchConfig.local_slot`` set: our field authoritative, the other a mirror), Battles TV a spectator, Sandbox a
sandbox. The thinks' forks simulate both fields authoritatively from the belief state on the strict native engine,
which refuses all three configs (``NativeRequired: ... client match (local_slot)``). Before this branch only
``spectator`` / ``sandbox`` were cleared, and only by the replay commands: on the Training trace the fork pool's
warm-up failed (``warm_up_error``) and every think that forked would have raised; the ``live`` command cleared
nothing. ``bloonsim.live.loop.fork_base`` is now the one place a fork base is derived (dispatch and warm-up), for
every caller of ``LiveLoop``.

* the rule: :func:`fork_overrides` on the recorded configs; the importer stays a client;
* ``replay`` on a short window of the Training trace (``validation/btdb_20261017_163257_park_Training_m1``): no
  ``warm_up_error``, every pool worker warmed (a strict Rollout of the fork base stepped), a think with forks (the
  trace's one kill think, t1644, with the cash kill gate: the default cheapest-plan gate skips it at 590 cash, and its
  threat think needs no fork against <= 950 cash), no error; a strict Rollout of the raw importer fork still raises;
* the ``live`` command on the same trace through a paced file reader (dry run);
* ``replay`` on the session P guest trace (``validation/btdb_20261021_163615_wattle_resorts_Assault_m1``, client
  slot 0): threat and kill thinks fork natively.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from tests.conftest import needs_trace, trace_path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

TRAINING = trace_path("validation/btdb_20261017_163257_park_Training_m1.btrace")
GUEST = trace_path("validation/btdb_20261021_163615_wattle_resorts_Assault_m1.btrace")
#: the Training trace's one kill think runs at t1644 with the cash gate (round 2, our cash 590)
KILL_NOW = "default,kill_gate=cash,kill_min_cash=0"
#: snapshot tick to skip to (engine tick ~1590: the trace's offset is ~550) and the window: the kill think launched
#: at t1644 is logged with the act that applies it, ``latency_ticks`` (84) later, so the window covers t1728
TRAINING_SKIP, TRAINING_TICKS = 2140, 200

pytestmark = pytest.mark.needs_game_data


def _thinks(lat_path: Path) -> list[list]:
    out = []
    for line in lat_path.read_text().splitlines():
        out.extend(json.loads(line).get("thinks") or [])
    return out


@needs_trace(TRAINING)
def test_fork_base_clears_the_client_fields_and_the_importer_stays_a_client():
    from bloonsim.fast import NativeRequired
    from bloonsim.fast.rollout import Rollout
    from bloonsim.live.loop import CLIENT_ONLY_FIELDS, fork_base, fork_overrides, replay_feed

    feed, _, slot = replay_feed(str(TRAINING), fast=True, skip_ticks=TRAINING_SKIP)
    imp = feed.importer
    assert slot == 0 and imp.ms.config.local_slot == 0 and not imp.ms.config.spectator
    assert fork_overrides(imp.ms.config) == {"local_slot": None}
    base = fork_base(imp)
    assert all(getattr(base.config, k) == v for k, v in CLIENT_ONLY_FIELDS.items())
    assert imp.ms.config.local_slot == 0, "the importer (the guest's view) keeps its client config"
    assert fork_base(imp, {"max_round": 99}).config.max_round == 99, "extra fields after the rule"
    r = Rollout(base, imp.gd, require_native=True)
    r.step(60)
    assert r.native and r.python_ticks == 0
    with pytest.raises(NativeRequired, match="local_slot"):
        Rollout(imp.fork(), imp.gd, require_native=True).step(1)
    import dataclasses

    plain = dataclasses.replace(imp.ms.config, local_slot=None)
    assert fork_overrides(plain) == {}
    assert fork_overrides(dataclasses.replace(plain, spectator=True)) == {"spectator": False}


@needs_trace(TRAINING)
def test_training_replay_thinks_fork_natively(tmp_path):
    from bloonsim.live.run import main

    lat, summ = tmp_path / "lat.jsonl", tmp_path / "sum.json"
    rc = main(["replay", str(TRAINING), "--calib", "synthetic", "--fast", "--workers", "2", "--preset", KILL_NOW,
               "--skip-ticks", str(TRAINING_SKIP), "--max-ticks", str(TRAINING_TICKS), "--latency-log", str(lat),
               "--summary", str(summ)], out=lambda s: None)
    assert rc == 0
    loop = json.loads(summ.read_text())["loop"]
    assert loop["warm_up_error"] is None, loop["warm_up_error"]
    assert loop["warm_pool_workers_ms"] and len(loop["warm_pool_workers_ms"]) == 2, "every worker warmed natively"
    assert loop["errors"] == 0
    thinks = _thinks(lat)
    kills = [t for t in thinks if t[0] == "kill"]
    assert kills and kills[0][1] > 0 and kills[0][2] > 0, thinks  # forks, ticks
    assert loop["pool"]["jobs"] > 0 and loop["pool"]["ticks"] > 0


@needs_trace(TRAINING)
def test_live_command_on_a_training_feed_thinks_fork_natively(tmp_path):
    from test_run import PacedReader

    from bloonsim.live.importer import Importer, LiveContext
    from bloonsim.live.run import main
    from bloonsim.trace import dataset as DS

    def opener(trace, **kw):
        tc = DS.open_context(str(TRAINING))
        ctx = LiveContext.from_trace_context(tc)
        assert ctx.config.local_slot == 0
        return PacedReader(TRAINING, period_s=1 / 600), Importer(ctx), 0

    lat, summ = tmp_path / "lat.jsonl", tmp_path / "sum.json"
    rc = main(["live", "--calib", "synthetic", "--trace-dir", str(tmp_path), "--workers", "2", "--preset", KILL_NOW,
               "--idle-s", "1", "--latency-log", str(lat), "--summary", str(summ), "--quiet"],
              opener=opener, out=lambda s: None)
    assert rc == 0
    s = json.loads(summ.read_text())
    assert not s["armed"]
    loop = s["loop"]
    assert loop["warm_up_error"] is None, loop["warm_up_error"]
    assert loop["errors"] == 0
    kills = [t for t in _thinks(lat) if t[0] == "kill"]
    assert kills and kills[0][1] > 0, _thinks(lat)


@needs_trace(GUEST)
def test_guest_trace_replay_thinks_fork_natively(tmp_path):
    from bloonsim.live.run import main

    lat, summ = tmp_path / "lat.jsonl", tmp_path / "sum.json"
    rc = main(["replay", str(GUEST), "--calib", "synthetic", "--fast", "--workers", "2", "--skip-ticks", "6000",
               "--max-ticks", "300", "--latency-log", str(lat), "--summary", str(summ)], out=lambda s: None)
    assert rc == 0
    loop = json.loads(summ.read_text())["loop"]
    assert loop["warm_up_error"] is None and loop["errors"] == 0, loop
    thinks = _thinks(lat)
    assert {"threat", "kill"} <= {t[0] for t in thinks if t[1] > 0}, thinks
