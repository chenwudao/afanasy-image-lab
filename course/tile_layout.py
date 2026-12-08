"""Tile geometry shared by image submission and the workload study."""


def tile_count(width, height, side):
    if min(width, height) < 1 or not 1 <= side <= 1024:
        raise ValueError("positive dimensions and a tile side in 1..1024 are required")
    return ((width + side - 1) // side) * ((height + side - 1) // side)


def adaptive_side(width, height, side):
    while tile_count(width, height, side) > 128 and side < 1024:
        side = min(side * 2, 1024)
    return side
