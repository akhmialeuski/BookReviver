"""Shared pixel coverage of automatic and hand-drawn printed layout blocks."""

from bookreviver.domain.geometry import LayoutRegion, Rect
from bookreviver.domain.layout import BlockKind

type Area = tuple[slice, slice]


def print_areas(
    blocks: object, shape: tuple[int, ...], scale: float, *, dx: float = 0.0, dy: float = 0.0
) -> dict[int, Area]:
    """Map full-resolution layout blocks to the current output sheet.

    :param blocks: Layout in reading order.
    :type blocks: object
    :param shape: Sheet height and width, optionally followed by colour planes.
    :type shape: tuple[int, ...]
    :param scale: Product of preview and print scaling.
    :type scale: float
    :param dx: Horizontal offset after scan placement.
    :type dx: float
    :param dy: Vertical offset after scan placement.
    :type dy: float
    :returns: Pixel bounds of visible printed blocks by original index.
    :rtype: dict[int, Area]
    """
    if not isinstance(blocks, list):
        return {}

    height, width = shape[:2]
    areas: dict[int, Area] = {}
    for index, block in enumerate(blocks):
        if not isinstance(block, dict) or block.get(LayoutRegion.KIND_KEY) not in BlockKind.printed():
            continue

        rect = Rect.from_data(block[LayoutRegion.RECT_KEY]).scaled(scale)
        placed = Rect(left=rect.left + dx, top=rect.top + dy, width=rect.width, height=rect.height)
        left, top, right, bottom = placed.pixel_bounds(width=width, height=height)

        if left < right and top < bottom:
            areas[index] = slice(top, bottom), slice(left, right)

    return areas
