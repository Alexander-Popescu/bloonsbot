"""Per-map placement AI: placement grids and path-coverage scores (:mod:`.spots`), a greedy non-overlapping
layout planner for a build order (:mod:`.layout`) and an opening book of exact spots for the meta tower set on all
66 maps (:mod:`.book`).

Coordinates are side-local mask px (240x320), as everywhere in the simulator. There is no line of sight in this
game version (research/maps/placement.md §6), so coverage is purely by range.
"""
