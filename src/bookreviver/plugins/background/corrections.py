"""Page-local paper sampling and ordered brush masks for Background."""

from math import floor, isfinite
from typing import TYPE_CHECKING, Final

import cv2
import numpy as np
from attrs import frozen

from bookreviver.domain.errors import ConflictError
from bookreviver.domain.geometry import PaperAction, Regions
from bookreviver.plugins.kit.picture_contours import ZONE_VALUE, trace_pictures
from bookreviver.plugins.kit.pictures import PictureZones
from bookreviver.ports.processing import FULL_SCALE

if TYPE_CHECKING:
    from bookreviver.domain.geometry import PaperMark, Point
    from bookreviver.plugins.kit.cv_image import Samples
    from bookreviver.ports.processing import StepInput

# A single label map implements last-stroke precedence, including crossings.
PROTECT: Final = ZONE_VALUE
CLEAR: Final = PROTECT + 1
DIAMETER: Final = 2
MIN_RADIUS: Final = 1


def _cell(point: Point, width: int, height: int, scale: float) -> tuple[int, int]:
    """Locate the raster cell containing an editor point, including the far edge.

    :param point: Position scaled to the current raster.
    :type point: Point
    :param width: Raster width.
    :type width: int
    :param height: Raster height.
    :type height: int
    :param scale: Preview ratio. Only previews have fractional raster edges.
    :type scale: float
    :returns: Column and row of the selected cell.
    :rtype: tuple[int, int]
    :raises ConflictError: If the stored point no longer belongs to this page.
    """
    # Preview dimensions are rounded to whole pixels by the renderer.
    x, y = point.x, point.y
    if scale < FULL_SCALE:
        # A partial pixel at the right or bottom can fall beyond the
        # rounded preview. Only its integral part must fit on that grid.
        x, y = floor(x), floor(y)
    if not (0 <= x <= width and 0 <= y <= height):
        message = 'The paper correction falls outside this page. Review its position.'
        raise ConflictError(message)
    return min(width - 1, floor(point.x)), min(height - 1, floor(point.y))


def _paint(shape: tuple[int, ...], marks: tuple[PaperMark, ...]) -> Samples:
    """Rasterise open paths with round caps using OpenCV line drawing, which clips them to the page.

    :param shape: Input page dimensions.
    :type shape: tuple[int, ...]
    :param marks: Strokes in editing order, scaled to this raster.
    :type marks: tuple[PaperMark, ...]
    :returns: Last action at every pixel.
    :rtype: Samples
    :raises ConflictError: If a brush radius exceeds the page dimensions or a point is not a number.
    """
    height, width = shape[:2]
    labels = np.zeros((height, width), dtype=np.uint8)

    for mark in marks:
        if not isfinite(mark.radius) or mark.radius > max(width, height):
            message = 'The paper brush is larger than the page. Review its radius.'
            raise ConflictError(message)
        if not all(isfinite(p.x) and isfinite(p.y) for p in mark.points):
            message = 'The paper brush has a point that is not a number. Draw the stroke again.'
            raise ConflictError(message)

        radius = max(MIN_RADIUS, round(mark.radius))
        label = PROTECT if mark.mode is PaperAction.PROTECT else CLEAR
        points = np.floor([(p.x, p.y) for p in mark.points]).astype(np.int32)

        if len(points) == 1:
            cv2.circle(labels, (int(points[0][0]), int(points[0][1])), radius, label, cv2.FILLED)
        else:
            cv2.polylines(labels, [points], isClosed=False, color=label, thickness=DIAMETER * radius)

    return labels


@frozen(kw_only=True)
class Corrections:
    """Resolve picture zones and brush strokes once for the current raster.

    :ivar regions: Full-size artwork contours to pass to Cleanup.
    :ivar excluded: Pixels excluded from the illumination and paper estimates.
    :ivar cleared: Locations to replace with the selected tone even within artwork.
    :ivar colour: Optional sampled RGB colour for this page.
    """

    regions: Regions
    excluded: Samples
    cleared: Samples | None
    colour: str | None

    @classmethod
    def of(cls, image: Samples, found: Regions, step: StepInput) -> Corrections:
        """Sample the original raster before applying corrections.

        :param image: BGR source.
        :type image: Samples
        :param found: Artwork inherited from Layout.
        :type found: Regions
        :param step: Current edit and preview scale.
        :type step: StepInput
        :returns: Effective masks and page-local colour.
        :rtype: Corrections
        """
        edit = step.edit.geometry if step.edit and isinstance(step.edit.geometry, Regions) else Regions()
        regions = Regions(zones=found.zones + edit.zones)
        protected = PictureZones.paint(image.shape, regions.scaled(step.scale))
        height, width = image.shape[:2]
        local = edit.scaled(step.scale)
        colour = None
        if local.paper_point:
            x, y = _cell(local.paper_point, width, height, step.scale)
            colour = '#' + image[y, x, ::-1].tobytes().hex()

        if not local.paper_marks:
            return cls(regions=regions, excluded=protected, cleared=None, colour=colour)

        actions = _paint(image.shape, local.paper_marks)
        cleared = np.asarray(actions == CLEAR, dtype=np.uint8)
        protected[actions == PROTECT] = ZONE_VALUE
        protected[actions == CLEAR] = 0
        # Trace the final union, including holes. Cleanup consumes these same
        # contours at its own resolution, without repeating brush inference.
        zones = trace_pictures(protected, (width, height))
        regions = Regions(zones=tuple(zone.scaled(1 / step.scale) for zone in zones))
        return cls(regions=regions, excluded=protected | cleared, cleared=cleared, colour=colour)
