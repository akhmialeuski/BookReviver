"""Ordered brush masks for Background, resolved together with the picture zones of a page."""

from math import isfinite
from typing import TYPE_CHECKING, Final, Self

import cv2
import numpy as np
from attrs import frozen

from bookreviver.domain.errors import ConflictError
from bookreviver.domain.geometry import PaperAction, Regions
from bookreviver.plugins.kit.picture_contours import ZONE_VALUE, trace_pictures
from bookreviver.plugins.kit.pictures import PictureZones

if TYPE_CHECKING:
    from bookreviver.domain.geometry import PaperMark
    from bookreviver.plugins.kit.cv_image import Samples
    from bookreviver.ports.processing import StepInput

# A single label map implements last-stroke precedence, including crossings.
PROTECT: Final = ZONE_VALUE
CLEAR: Final = PROTECT + 1
DIAMETER: Final = 2
MIN_RADIUS: Final = 1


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
    """

    regions: Regions
    excluded: Samples
    cleared: Samples | None

    @classmethod
    def of(cls, image: Samples, found: Regions, step: StepInput) -> Self:
        """Combine the artwork Layout found with the zones and strokes of the page's edit.

        :param image: BGR source.
        :type image: Samples
        :param found: Artwork inherited from Layout.
        :type found: Regions
        :param step: Current edit and preview scale.
        :type step: StepInput
        :returns: Effective masks of the page.
        :rtype: Self
        :raises ConflictError: If a stroke is larger than the page or has a point that is not a number.
        """
        edit = step.edit.geometry if step.edit and isinstance(step.edit.geometry, Regions) else Regions()
        regions = Regions(zones=found.zones + edit.zones)
        protected = PictureZones.paint(image.shape, regions.scaled(step.scale))

        if not edit.paper_marks:
            return cls(regions=regions, excluded=protected, cleared=None)

        actions = _paint(image.shape, edit.scaled(step.scale).paper_marks)
        cleared = np.asarray(actions == CLEAR, dtype=np.uint8)
        protected[actions == PROTECT] = ZONE_VALUE
        protected[actions == CLEAR] = 0

        # Trace the final union, including holes. Cleanup consumes these same
        # contours at its own resolution, without repeating brush inference.
        height, width = image.shape[:2]
        zones = trace_pictures(protected, (width, height))
        regions = Regions(zones=tuple(zone.scaled(1 / step.scale) for zone in zones))

        return cls(regions=regions, excluded=protected | cleared, cleared=cleared)
