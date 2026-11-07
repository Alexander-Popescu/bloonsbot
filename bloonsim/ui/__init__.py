"""UI pieces the live bot and the screen layer use: the UI catalog, the cursor / status overlays, the analysis table,
the field renderer and the asset store.  [WS6]

pygame is imported lazily inside functions, so importing ``bloonsim.ui`` never opens a window and headless use
never needs pygame. The pygame desktop app (``python -m bloonsim.ui``: play, watch a bot, replay viewer) is archived
in ``archive/pygame_app/``.
"""
