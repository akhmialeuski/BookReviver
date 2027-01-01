"""A page bent like the lines of an open book, as two curves that bow into the gutter, for the tests of the mesh warp.

The curves are parabolas whose shift is known at every place, so a test compares the field that straightens them with
the truth, whether it runs in memory or writes the mesh file.
"""

import numpy as np

from bookreviver.domain.geometry import Mesh, Point

WIDTH_PX: int = 600
HEIGHT_PX: int = 400
# The nodes of a curve across the page
NODES: int = 5
# How far the middle of a curve is below its ends, in pixels, and how far from the truth a field may be
BOW_PX: float = 12.0
TOLERANCE_PX: float = 0.05
# The rows of the page the two curves lie on in the flat page
TOP_PX: float = 100.0
BOTTOM_PX: float = 300.0
GRID_ROWS: int = 45
GRID_COLUMNS: int = 31


def shift_at(x: float) -> float:
    """Give how far a bowed curve is below its ends at a place of the page.

    :param x: Distance from the left edge in pixels.
    :type x: float
    :returns: The shift in pixels, a parabola that is nothing at the edges and the bow at the middle.
    :rtype: float
    """
    return BOW_PX * (1 - (2 * x / (WIDTH_PX - 1) - 1) ** 2)


def bowed(top: float, bottom: float) -> Mesh:
    """Make two curves that bow downwards in the middle, as the lines of a page bend into the gutter.

    :param top: The height of the top curve at its ends.
    :type top: float
    :param bottom: The height of the bottom curve at its ends.
    :type bottom: float
    :returns: The mesh of the two curves.
    :rtype: Mesh
    """
    xs = np.linspace(0, WIDTH_PX - 1, NODES)
    return Mesh(rows=tuple(tuple(Point(x=float(x), y=float(row + shift_at(x))) for x in xs) for row in (top, bottom)))
