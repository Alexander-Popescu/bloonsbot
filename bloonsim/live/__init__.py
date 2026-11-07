"""Memory-based live feed: the client's state read from memory -> the engine's ``MatchState`` -> ``Observation``.  [IO]

The live bot reads the running client's memory (the read-only recorder dylib, ``tools/trace/recorder.cpp``) and
imports each snapshot into an engine ``MatchState`` (:mod:`bloonsim.live.importer`); the Observation is the engine's
own ``build_observation`` on that state (:mod:`bloonsim.live.memobs`), under ``VisibilityConfig.memory()``, and the
finders fork from the same state. No decision package (``search``, ``fork``, ``opponent``, ...) reads memory (rule B4a).

* :mod:`bloonsim.live.memstate`: what memory gives (the snapshot, its fields, sources, cadences, latencies) and the
  recorder gaps with the hooks that would close them;
* :mod:`bloonsim.live.importer`: ``state_from_frame`` / :class:`~bloonsim.live.importer.Importer` (incremental, with
  the history a frame does not hold: synthesised ``SEND_STARTED`` and other events, upgrade order, tick numbering);
* :mod:`bloonsim.live.memobs`: ``build_observation_from_snapshot``;
* :mod:`bloonsim.live.feed`: ``MemoryFeed`` (growing recorder file) and ``ReplayFeed`` (a recorded trace in real
  time), with the screen loop's interface (``step()``, ``FreshnessLog``, ``slot_kwargs()``);
* :mod:`bloonsim.live.gate`: the equality gate against the spectator replay of recorded traces, and the
  fork-from-live digest check;
* :mod:`bloonsim.live.loop`: the real-time decision loop (``LiveLoop``: feed -> Observation -> the decision player
  under wall-clock deadlines -> actuator; rush pre-emption; latency log), on the live feed or a replay in real time
  or as fast as possible.

Design and numbers: docs/io/LIVE_MEMORY.md.
"""
