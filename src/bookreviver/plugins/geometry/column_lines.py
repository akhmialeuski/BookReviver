"""Independent line evidence from equal-width columns for geometric verification."""

from typing import TYPE_CHECKING, Self

import cv2
import numpy as np
from attrs import frozen

from bookreviver.domain.stages import ReviewReason
from bookreviver.plugins.geometry.dewarp_methods import MIN_CURVES, matched_lines
from bookreviver.plugins.geometry.text_lines import BAND_WIDTH_PX, MIN_BANDS, LineSample, TextLineSearch
from bookreviver.plugins.kit.cv_image import COLOR_PLANES
from bookreviver.plugins.kit.illumination import flatten_light

if TYPE_CHECKING:
    from bookreviver.plugins.geometry.mesh_warp import FlatteningField
    from bookreviver.plugins.kit.cv_image import Samples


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


@frozen
class ColumnLines:
    """Rows in page coordinates, grouped to prevent matches across a column boundary."""

    columns: list[list[LineSample]]

    @classmethod
    def measure(cls, image: Samples, count: int, span: float, *, separate_diagonals: bool = False) -> Self:
        """Detect rows without joining adjacent columns at a common baseline.

        :param image: Original or corrected raster.
        :type image: Samples
        :param separate_diagonals: Require edge contact in the closed mask.
        :type separate_diagonals: bool
        :param count: Requested number of equal-width columns.
        :type count: int
        :param span: Width of the illumination window in raster pixels, zero to leave the light intact.
        :type span: float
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

        :param require_improvement: Reject a tie or regression unless the caller ranks several scores.
        :type require_improvement: bool
        :param result: Rows on the candidate page.
        :type result: Self
        :param field: Mapping from candidate samples back to the original page.
        :type field: FlatteningField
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
                if row_error(matched[start:stop]) > row_error(column):
                    return ReviewReason.HIGH_RESIDUAL
                start = stop
        score = row_error(matched)
        return score if not require_improvement or score < row_error(self.rows) else ReviewReason.HIGH_RESIDUAL
