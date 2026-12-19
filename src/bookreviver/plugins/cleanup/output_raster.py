"""One isotropic DPI conversion for the measured scan, its placement and picture coordinates."""

from typing import TYPE_CHECKING, Final

import cv2
import numpy as np

from bookreviver.domain.geometry import Point, Transform, TransformKind, Zone
from bookreviver.plugins.kit.cv_image import WHITE, scan_area

if TYPE_CHECKING:
    from bookreviver.plugins.kit.cv_image import Samples
    from bookreviver.ports.processing import StepInput

# The factor of a page made at the size of its scan
NO_ENLARGEMENT: Final[float] = 1.0


def _place(start: int, extent: int, limit: int, factor: float) -> slice:
    """Place an already resized axis without losing its final pixel to a rounding tie.

    :param start: Input origin.
    :type start: int
    :param extent: Actual output sample count.
    :type extent: int
    :param limit: Size of the destination sheet.
    :type limit: int
    :param factor: DPI ratio.
    :type factor: float
    :returns: Half-open interval on the sheet.
    :rtype: slice
    """
    first = min(round(start * factor), limit - extent)
    return slice(first, first + extent)


class OutputRaster:
    """Enlarge a scan independently of generated margins and account for the rounded origin.

    :ivar factor: The enlargement asked for.
    :ivar ratio: Scale from the coordinates of the source to the pixels of the page, the preview scale included.
    :ivar dx: Columns by which the enlarged scan lies off the place its rounded origin gives it.
    :ivar dy: Rows by which the enlarged scan lies off the place its rounded origin gives it.
    :ivar area: The rows and the columns of the page the scan covers.
    :ivar page: The enlarged sheet, with its margins left white.
    """

    def __init__(self, scan: Samples, step_input: StepInput, factor: float) -> None:
        """Convert once, keeping a single coordinate map for the text and illustrations.

        :param scan: Sheet with optional unprinted margins.
        :type scan: Samples
        :param step_input: Scan placement and preview scale.
        :type step_input: StepInput
        :param factor: Requested enlargement.
        :type factor: float
        """
        self.factor = factor
        self.ratio = step_input.scale * factor
        self.dx = self.dy = 0.0
        self.area = scan_area(step_input.input_data, scan.shape, step_input.scale)
        self.page = scan

        if factor <= NO_ENLARGEMENT:
            return

        # Cubic interpolation on the whole sheet mixes the artificial paper
        # into edge strokes. Resample only the source, with its own pixel origin.
        rows, columns = self.area
        resized = cv2.resize(scan[self.area], None, fx=factor, fy=factor, interpolation=cv2.INTER_CUBIC)
        height, width = (round(length * factor) for length in scan.shape[:2])
        if resized.shape[:2] == (height, width):
            self.page = np.asarray(resized, dtype=np.uint8)
            self.area = slice(None), slice(None)
            return

        y = _place(rows.start, resized.shape[0], height, factor)
        x = _place(columns.start, resized.shape[1], width, factor)
        self.dx, self.dy = x.start - columns.start * factor, y.start - rows.start * factor
        self.area = y, x
        self.page = np.full((height, width, *scan.shape[2:]), WHITE, dtype=np.uint8)
        self.page[self.area] = resized

    def transform(self) -> Transform:
        """Record the actual mapping including any fractional displacement.

        :returns: Source to output transform.
        :rtype: Transform
        """
        if self.factor <= NO_ENLARGEMENT:
            return Transform()
        return Transform(
            kind=TransformKind.PLACE if self.dx or self.dy else TransformKind.SCALE,
            matrix=(self.factor, 0.0, self.dx, 0.0, self.factor, self.dy, 0.0, 0.0, 1.0),
        )

    def forward(self, zone: Zone) -> Zone:
        """Map a full input polygon to the output raster.

        :param zone: Source polygon.
        :type zone: Zone
        :returns: Placed output polygon.
        :rtype: Zone
        """
        return Zone(
            mode=zone.mode,
            points=tuple(Point(x=p.x * self.ratio + self.dx, y=p.y * self.ratio + self.dy) for p in zone.points),
        )

    def inverse(self, zone: Zone) -> Zone:
        """Bring an output polygon back to editor coordinates.

        :param zone: Placed polygon.
        :type zone: Zone
        :returns: Full input polygon.
        :rtype: Zone
        """
        return Zone(
            mode=zone.mode,
            points=tuple(Point(x=(p.x - self.dx) / self.ratio, y=(p.y - self.dy) / self.ratio) for p in zone.points),
        )
