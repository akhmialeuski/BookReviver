"""Independent line evidence from equal-width or detected columns for geometric verification."""

from typing import TYPE_CHECKING, Self

import cv2
import numpy as np
from attrs import frozen
from PIL import Image

from bookreviver.domain.layout import BlockKind
from bookreviver.domain.stages import ReviewReason
from bookreviver.plugins.geometry.dewarp_methods import MIN_CURVES, matched_lines
from bookreviver.plugins.geometry.text_lines import BAND_WIDTH_PX, MIN_BANDS, LineSample, TextLineSearch
from bookreviver.plugins.kit.cv_image import COLOR_PLANES
from bookreviver.plugins.kit.heron import detect, projection_bands
from bookreviver.plugins.kit.illumination import flatten_light

if TYPE_CHECKING:
    from bookreviver.plugins.geometry.mesh_warp import FlatteningField, Maps
    from bookreviver.plugins.kit.cv_image import Samples
    from bookreviver.plugins.kit.heron import Block
    from bookreviver.ports.processing import ProcessorSettings


def row_error(rows: list[LineSample]) -> float:
    """Measure the typical departure from horizontal on matched rows.

    :param rows: Nonempty sequence of baselines.
    :type rows: list[LineSample]
    :returns: Median RMS deviation in raster pixels.
    :rtype: float
    """
    # The least-squares horizontal line is the row mean, so its RMS
    # residual is the population standard deviation. Each row votes once.
    return float(np.median([np.std(line.y) for line in rows]))


def _shared_errors(source: list[LineSample], matched: list[LineSample], field: FlatteningField) -> tuple[float, float]:
    """Compare horizontal residuals at identical scan abscissae.

    :param source: Original rows in reading order.
    :type source: list[LineSample]
    :param matched: Corresponding detected rows on the corrected raster.
    :type matched: list[LineSample]
    :param field: Inverse mapping from the corrected raster to the scan.
    :type field: FlatteningField
    :returns: Original and corrected median row RMS on common support, in scan pixels.
    :rtype: tuple[float, float]
    """
    before, after = [], []
    for line, candidate in zip(source, matched, strict=True):
        # The ordered match guarantees strictly increasing projected x and
        # majority coverage. Interpolate only inside that interval: extending
        # a short straight row through a missing gutter would invent evidence.
        projected, _ = field.source_points(candidate.x, candidate.y)
        shared = (line.x >= projected[0]) & (line.x <= projected[-1])
        y = np.interp(line.x[shared], projected, candidate.y)
        before.append(np.std(line.y[shared]))
        after.append(np.std(y))
    return float(np.median(before)), float(np.median(after)) * field.scan_scale


@frozen
class ColumnLines:
    """Rows in page coordinates, grouped to prevent matches across a column boundary.

    :ivar columns: The rows found in each column, left to right.
    """

    columns: list[list[LineSample]]

    @classmethod
    def measure(cls, image: Samples, count: int, span: float, *, separate_diagonals: bool = False) -> Self:
        """Detect rows without joining adjacent columns at a common baseline.

        :param image: Original or corrected raster.
        :type image: Samples
        :param count: Requested number of equal-width columns.
        :type count: int
        :param span: Width of the illumination window in raster pixels, zero to leave the light intact.
        :type span: float
        :param separate_diagonals: Require edge contact in the closed mask.
        :type separate_diagonals: bool
        :returns: Independently measured rows with full-page coordinates.
        :rtype: Self
        """
        if image.shape[1] // count < MIN_BANDS * BAND_WIDTH_PX:
            return cls([])

        if span:
            # Flatten multiplicative shading for line detection alone. The model
            # and the final interpolation must still see the unmodified scan.
            gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == COLOR_PLANES else image
            image = flatten_light(np.asarray(gray, dtype=np.uint8), span)

        if count == 1:
            return cls([TextLineSearch(image).find(separate_diagonals=separate_diagonals)])
        columns = []
        left = 0
        for part in np.array_split(image, count, axis=1):
            rows = TextLineSearch(part).find(separate_diagonals=separate_diagonals)
            columns.append([LineSample(x=row.x + left, y=row.y) for row in rows])
            left += part.shape[1]

        return cls(columns)

    @property
    def rows(self) -> list[LineSample]:
        """Collect all rows if every requested column gives a measurable spacing.

        :returns: Rows in column order or no rows for insufficient evidence.
        :rtype: list[LineSample]
        """
        if any(len(column) < MIN_CURVES for column in self.columns):
            return []
        return [row for column in self.columns for row in column]

    def match(self, result: Self, field: FlatteningField) -> list[LineSample]:
        """Require an ordered correspondence within each original column.

        :param result: Measurements on a candidate raster.
        :type result: Self
        :param field: Source mapping used to render the candidate.
        :type field: FlatteningField
        :returns: Matched lines or an empty list if a column lost evidence.
        :rtype: list[LineSample]
        """
        if len(self.columns) != len(result.columns):
            return []
        verified = []
        for before, after in zip(self.columns, result.columns, strict=True):
            rows = matched_lines(before, after, field)
            if not rows:
                return []
            verified.extend(rows)
        return verified

    def score(self, result: Self, field: FlatteningField, *, require_improvement: bool = True) -> float | ReviewReason:
        """Score a proposed correction only on corresponding source baselines.

        :param result: Rows on the candidate page.
        :type result: Self
        :param field: Mapping from candidate samples back to the original page.
        :type field: FlatteningField
        :param require_improvement: Reject a tie or regression unless the caller ranks several scores.
        :type require_improvement: bool
        :returns: Comparable RMS or the reason to retain the original.
        :rtype: float | ReviewReason
        """
        if not self.rows:
            return ReviewReason.FEW_LINES

        matched = self.match(result, field)
        if not matched:
            return ReviewReason.LOW_CONFIDENCE

        if len(self.columns) > 1:
            # A long column can dominate the page median. Require a Pareto
            # improvement so it cannot conceal a regression on the other side.
            start = 0
            for column in self.columns:
                stop = start + len(column)
                if row_error(matched[start:stop]) * field.scan_scale > row_error(column):
                    return ReviewReason.NOT_APPLIED
                start = stop

        # Normalise away the uniform reduction for fitting all source edges.
        # A smaller font alone must not win the geometric comparison.
        score = row_error(matched) * field.scan_scale
        if score >= row_error(self.rows):
            return ReviewReason.NOT_APPLIED if require_improvement else score

        # A global gain counts only when it survives comparison of the same
        # parts of each baseline, both in automatic ranking and direct checks.
        before, after = _shared_errors(self.rows, matched, field)
        return score if after < before else ReviewReason.NOT_APPLIED


@frozen
class BodyColumns:
    """One source segmentation shared by every candidate, including models that shift text sideways.

    :ivar labels: The column of each pixel of the scan, counted from one, and zero outside the paragraphs of the body.
    :ivar count: How many columns the body has.
    """

    labels: Maps
    count: int

    @classmethod
    def detect(cls, image: Samples, settings: ProcessorSettings | None) -> Self:
        """Run Heron once on the unmodified scan.

        :param image: Grayscale or OpenCV colour scan.
        :type image: Samples
        :param settings: Location of the Heron model.
        :type settings: ProcessorSettings | None
        :returns: Body columns in left-to-right order.
        :rtype: Self
        """
        page = Image.fromarray(cv2.cvtColor(image, cv2.COLOR_BGR2RGB) if image.ndim == COLOR_PLANES else image)
        return cls.from_blocks(detect(page, settings), page.size)

    @classmethod
    def from_blocks(cls, blocks: list[Block], size: tuple[int, int]) -> Self:
        """Group overlapping horizontal projections of paragraphs and lists using XY-cut.

        :param blocks: Typed layout detections.
        :type blocks: list[Block]
        :param size: Source width and height.
        :type size: tuple[int, int]
        :returns: Label grid with zero outside body paragraphs.
        :rtype: Self
        """
        width, height = size
        body = [b for b in blocks if b.kind in BlockKind.body()]
        columns = projection_bands(body, columns=True)

        labels = np.zeros((height, width), dtype=np.float32)
        for index, column in enumerate(columns, start=1):
            for block in column:
                left, top, right, bottom = block.rect.pixel_bounds(width, height)
                labels[top:bottom, left:right] = index

        # Match Text size's body-minus-exclusions policy. Subtract after
        # painting all columns so the detector order cannot restore a note.
        for block in blocks:
            if block.kind not in BlockKind.body():
                left, top, right, bottom = block.rect.pixel_bounds(width, height)
                labels[top:bottom, left:right] = 0

        return cls(labels, len(columns))

    def measure(
        self, image: Samples, span: float, *, separate_diagonals: bool, field: FlatteningField | None = None
    ) -> ColumnLines:
        """Measure only original body pixels, keeping column identity even after a warp.

        :param image: Source or candidate raster.
        :type image: Samples
        :param span: Illumination window in raster pixels.
        :type span: float
        :param separate_diagonals: Select four-connectivity.
        :type separate_diagonals: bool
        :param field: Candidate backward map, absent for the source.
        :type field: FlatteningField | None
        :returns: One group per source column, including any lost groups.
        :rtype: ColumnLines
        """
        labels = self.labels if field is None else field.remap_labels(self.labels)
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == COLOR_PLANES else image
        raster = np.asarray(gray, dtype=np.uint8)

        if span:
            raster = flatten_light(raster, span)

        columns: list[list[LineSample]] = []
        for index in range(1, self.count + 1):
            mask = np.asarray(labels == index, dtype=np.uint8)
            left, _, width, _ = cv2.boundingRect(mask)
            if width < MIN_BANDS * BAND_WIDTH_PX:
                return ColumnLines([])

            # Keep full page height so a one-paragraph column uses the same
            # vertical scale as a tall column, even for sparse final pages.
            area = slice(left, left + width)
            search = TextLineSearch(raster[:, area], mask=mask[:, area])
            rows = search.find(separate_diagonals=separate_diagonals)
            columns.append([LineSample(x=row.x + left, y=row.y) for row in rows])

        return ColumnLines(columns)
