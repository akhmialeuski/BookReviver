"""One isotropic DPI conversion for the measured scan, its placement and picture coordinates."""

from typing import TYPE_CHECKING, Final

import cv2
import numpy as np
from attrs import frozen

from bookreviver.domain.geometry import LayoutRegion, Point, Rect, Regions, Transform, TransformKind, Zone
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.kit.cv_image import BLACK, COLOR_PLANES, WHITE, content_frame_of, frame_slices, scan_area
from bookreviver.plugins.kit.pictures import PictureZones

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Any

    from numpy.typing import NDArray

    from bookreviver.plugins.kit.cv_image import Samples
    from bookreviver.ports.processing import StepInput

# The factor of a page made at the size of its scan
NO_ENLARGEMENT: Final[float] = 1.0
PIXEL_CENTRE: Final[float] = 0.5
SCAN_INTERPOLATION: Final[int] = cv2.INTER_CUBIC
# What Binarize records about its raster that every later step of the cleanup carries unchanged. The blocks of Layout
# go on with the page, so a stage the book puts after Cleanup reads what Layout found, and Recognition reads the page
# in their order. The output tells each later step what the page was made into
RASTER_DATA: Final[tuple[VersionData, ...]] = (
    VersionData.MODE,
    VersionData.PICTURE_REGIONS,
    VersionData.PICTURE_GRID,
    VersionData.SCAN_FRAME,
    VersionData.BLOCKS,
)
# The frames of a block of Layout, which are in the pixels of the page and so grow with it
BLOCK_FRAMES: Final[tuple[str, ...]] = (LayoutRegion.RECT_KEY, LayoutRegion.SOURCE_KEY)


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
    :ivar source: The part of the scan the page covers, before it is enlarged.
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
        self.source = scan[self.area]
        self.page = scan

        if factor <= NO_ENLARGEMENT:
            return

        # Cubic interpolation on the whole sheet mixes the artificial paper
        # into edge strokes. Resample only the source, with its own pixel origin.
        rows, columns = self.area
        resized = cv2.resize(scan[self.area], None, fx=factor, fy=factor, interpolation=SCAN_INTERPOLATION)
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

    def isolated_page(self, artwork: Samples) -> Samples:
        """Remove artwork contributions from enlarged paper samples.

        :param artwork: Final picture mask inside the scan, at output resolution.
        :type artwork: Samples
        :returns: Text sampling layer with the same sheet placement.
        :rtype: Samples
        """
        if self.factor <= NO_ENLARGEMENT or not artwork.any():
            return self.page

        # Invert the pixel-centre map at source centres. Enlargement gives
        # every source cell at least one output sample, including edge cells.
        height, width = self.source.shape[:2]
        y = ((np.arange(height) + PIXEL_CENTRE) * self.factor).astype(np.intp)
        x = ((np.arange(width) + PIXEL_CENTRE) * self.factor).astype(np.intp)
        excluded = artwork[np.ix_(y.clip(max=artwork.shape[0] - 1), x.clip(max=artwork.shape[1] - 1))]
        support = np.asarray(excluded == 0, dtype=np.float32)

        # Normalised convolution resizes both the observed signal and its
        # support with the same kernel. A constant sheet stays constant even
        # beside a black frame. Process one plane at a time to bound memory.
        weight = cv2.resize(support, None, fx=self.factor, fy=self.factor, interpolation=SCAN_INTERPOLATION)

        result = self.page.copy()
        planes = self.source.ndim == COLOR_PLANES
        source = self.source if planes else self.source[..., None]
        target = result[self.area] if planes else result[self.area][..., None]
        valid = weight > 0

        for channel in range(source.shape[-1]):
            flux = cv2.resize(
                source[..., channel] * support, None, fx=self.factor, fy=self.factor, interpolation=SCAN_INTERPOLATION
            )
            np.divide(flux, weight, out=flux, where=valid)
            flux[~valid] = WHITE
            target[..., channel] = np.clip(np.rint(flux), BLACK, WHITE)

        return result

    def text_pixels(self, step_input: StepInput, picture: NDArray[np.bool_] | None) -> Samples | None:
        """Intersect the working frame with the complement of the final picture mask.

        :param step_input: Frame metadata in input coordinates.
        :type step_input: StepInput
        :param picture: Protected pixels after all additions and exclusions.
        :type picture: NDArray[np.bool_] | None
        :returns: Histogram selection or None if unrestricted.
        :rtype: Samples | None
        """
        frame = content_frame_of(step_input.input_data, step_input.scale)
        if frame is None:
            return np.asarray(~picture, dtype=np.uint8) if picture is not None else None
        rows, cols = frame_slices(frame.scaled(self.ratio), self.page.shape)
        selected = np.zeros(self.page.shape[:2], dtype=np.uint8)
        selected[rows, cols] = True if picture is None else ~picture[rows, cols]
        return selected

    def placement_data(self, step_input: StepInput) -> dict[str, object]:
        """Keep the reserved frame, scan extent and physical scale in output coordinates.

        :param step_input: Source metadata and preview scale.
        :type step_input: StepInput
        :returns: Placement metadata for later ink steps.
        :rtype: dict[str, object]
        """
        facts = step_input.input_data
        data: dict[str, object] = {}
        if frame := content_frame_of(facts):
            data[VersionData.CONTENT_FRAME] = frame.scaled(self.factor).to_data()
        if VersionData.SCAN_FRAME in facts:
            data[VersionData.SCAN_FRAME] = self.scan_frame(step_input.scale).to_data()
        if self.factor > NO_ENLARGEMENT:
            data[VersionData.DPI] = float(facts[VersionData.DPI]) * self.factor
        if isinstance(blocks := facts.get(VersionData.BLOCKS), list):
            data[VersionData.BLOCKS] = [self._block(block) for block in blocks]

        return data

    def _block(self, block: Mapping[str, Any]) -> dict[str, object]:
        """Put a block of Layout in the pixels of the page made here.

        :param block: The block as Layout records it.
        :type block: Mapping[str, Any]
        :returns: The block with its frames scaled by the enlargement.
        :rtype: dict[str, object]
        """
        scaled = {key: Rect.from_data(block[key]).scaled(self.factor).to_data() for key in BLOCK_FRAMES if key in block}
        return {**block, **scaled}

    def scan_frame(self, scale: float) -> Rect:
        """Report the actual placed sample extent in full output coordinates.

        :param scale: Preview resolution relative to full output.
        :type scale: float
        :returns: Measured scan without synthetic padding.
        :rtype: Rect
        """
        # Use the actual resized dimensions and placement. Independent
        # rounding of left and right would lose the final pixel on ties.
        rows, columns = self.area
        height, width = self.page.shape[:2]
        left, right, _ = columns.indices(width)
        top, bottom, _ = rows.indices(height)
        return Rect(left=left, top=top, width=right - left, height=bottom - top).scaled(1 / scale)

    def sheet(self, layer: Samples) -> Samples:
        """Put a corrected scan back on the common white sheet.

        :param layer: Single or multiple corrected channels.
        :type layer: Samples
        :returns: The layer with the original sheet dimensions.
        :rtype: Samples
        """
        if layer.shape[:2] == self.page.shape[:2]:
            return layer
        result = np.full((*self.page.shape[:2], *layer.shape[2:]), WHITE, dtype=np.uint8)
        result[self.area] = layer
        return result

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

    def grid(self, native: int) -> PictureGrid:
        """Describe the sampling grid for edits made before enlargement.

        :param native: Number of initial detections made directly on the output.
        :type native: int
        :returns: Mapping for reapplying the protection mask during cleanup.
        :rtype: PictureGrid
        """
        return PictureGrid(self.ratio, self.dx, self.dy, native)


# The third label leaves a native detection untouched. Zero explicitly removes it.
_UNTOUCHED = WHITE


@frozen
class PictureGrid:
    """Map source pixel cells and ordered corrections onto the output sheet.

    :ivar ratio: Scale from the coordinates of the editor to the pixels of the output sheet.
    :ivar dx: Columns by which the enlarged scan lies off the place its rounded origin gives it.
    :ivar dy: Rows by which the enlarged scan lies off the place its rounded origin gives it.
    :ivar native: How many of the first zones were detected on the output itself, so they are painted without mapping
                  back.
    """

    ratio: float
    dx: float
    dy: float
    native: int

    def scaled(self, factor: float) -> PictureGrid:
        """Carry an existing selection into a preview of the output.

        :param factor: Preview ratio relative to full output dimensions.
        :type factor: float
        :returns: Projection into preview pixels.
        :rtype: PictureGrid
        """
        return PictureGrid(self.ratio * factor, self.dx * factor, self.dy * factor, self.native)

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

    def paint(self, shape: tuple[int, ...], regions: Regions) -> Samples:
        """Resample ordered source labels at output pixel centres without interpolating classes.

        :param shape: Output shape.
        :type shape: tuple[int, ...]
        :param regions: Polygons in output coordinates, with native detections first.
        :type regions: Regions
        :returns: Protection mask for the final raster.
        :rtype: Samples
        """
        if self.ratio <= NO_ENLARGEMENT or self.native == len(regions.zones):
            return PictureZones.paint(shape, regions)

        # A polygon vertex denotes a pixel centre. Scaling vertices alone
        # drops the final row and column. Rasterise on the selection grid,
        # then take the nearest source label using half-open pixel cells.
        height, width = shape[:2]
        rows, cols = round(height / self.ratio), round(width / self.ratio)
        source = Regions(zones=tuple(self.inverse(zone) for zone in regions.zones[self.native :]))
        labels = PictureZones.paint((rows, cols), source, initial=_UNTOUCHED if self.native else 0)

        y = np.floor((np.arange(height) + 0.5 - self.dy) / self.ratio).astype(np.intp)
        x = np.floor((np.arange(width) + 0.5 - self.dx) / self.ratio).astype(np.intp)
        enlarged = labels[np.ix_(y.clip(0, rows - 1), x.clip(0, cols - 1))]

        if self.native:
            native = PictureZones.paint(shape, Regions(zones=regions.zones[: self.native]))
            np.copyto(enlarged, native, where=enlarged == _UNTOUCHED)

        return np.asarray(enlarged, dtype=np.uint8)
