"""Battles TV: the headless harvester (``harvest``, ``python -m bloonsim.btv harvest``: the dylib calls the client's
own list / replay requests; ``docs/live/BTV_HEADLESS_2026-10-29.md``), the game launcher (``process``), the
in-process input ring (``inproc``), the screen segment reader (``memscreen``), the art detector (``screenstate``,
``clickmap``, ``templates_index``) and the T100 name rules (``picker``) the live bot and the dataset build use.
The menu-walking auto-recorder (navigator, session loop, dry runs; design
``docs/live/BATTLES_TV_AUTORECORD_2026-10-25.md``) is archived under ``archive/btv_recorder/`` (bbeff39a). Nothing
here runs without the coordinator's explicit go."""
