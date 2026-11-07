"""pygame-ce desktop front end: the user plays against the bot or a scripted AI.  [WS6]

pygame is imported lazily inside functions, so importing ``bloonsim.ui`` never opens a window and headless use
never needs pygame. Run with ``python -m bloonsim.ui``.

[archived at bbeff39a] The package docstring of the app; ``catalog``, ``overlay``, ``table``, ``render`` and
``assets`` stay in ``bloonsim/ui/`` (the live bot and ``screen.layout`` import them).
"""
