"""Estimate a book height from the selected page without changing its crop."""

from typing import TYPE_CHECKING

from bookreviver.domain.geometry import Rect
from bookreviver.domain.layout import BlockKind
from bookreviver.plugins.kit.heron import Block, projection_bands

if TYPE_CHECKING:
    from collections.abc import Sequence

# Docling Heron classes that may form a separate band outside the running text.
PERIPHERAL_KINDS: frozenset[BlockKind] = frozenset({BlockKind.PAGE_HEADER, BlockKind.PAGE_FOOTER, BlockKind.FOOTNOTE})


def _inside(region: Block, frame: Rect) -> Block | None:
    """Intersect in scan coordinates before looking for gaps across columns.

    :param region: Detected layout block.
    :type region: Block
    :param frame: Selected region in the same raster.
    :type frame: Rect
    :returns: Positive-area intersection with its original label.
    :rtype: Block | None
    """
    box = region.rect
    left = max(box.left, frame.left)
    top = max(box.top, frame.top)
    right = min(box.left + box.width, frame.left + frame.width)
    bottom = min(box.top + box.height, frame.top + frame.height)
    if right <= left or bottom <= top:
        return None
    rect = Rect(left=left, top=top, width=right - left, height=bottom - top)
    return Block(region.kind, rect, region.score)


def body_height(regions: Sequence[Block], frame: Rect) -> float | None:
    """Exclude only detached leading and trailing bands from the extent estimate.

    :param regions: Heron output for the raster.
    :type regions: Sequence[Block]
    :param frame: Selection in raster pixels.
    :type frame: Rect
    :returns: Height in raster pixels, or None to use the complete selection.
    :rtype: float | None
    """
    blocks = [block for region in regions if (block := _inside(region, frame)) is not None]
    if not any(block.kind in BlockKind.body() for block in blocks):
        return None

    # Project onto the vertical axis as in XY-cut. A mixed band stays intact:
    # a note in one column may share rows with body text in another column.
    bands = projection_bands(blocks, columns=False)
    retained = [band for band in bands if any(block.kind not in PERIPHERAL_KINDS for block in band)]

    first, last = retained[0], retained[-1]
    top = frame.top if first is bands[0] else min(block.rect.top for block in first)
    bottom = (
        frame.top + frame.height if last is bands[-1] else max(block.rect.top + block.rect.height for block in last)
    )

    return bottom - top if first is not bands[0] or last is not bands[-1] else None
