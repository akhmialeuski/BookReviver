"""Independent line evidence from equal-width columns for geometric verification."""

from typing import TYPE_CHECKING, Self

import cv2
import numpy as np
from attrs import frozen

from bookreviver.plugins.geometry.dewarp_methods import MIN_CURVES, matched_lines
from bookreviver.plugins.geometry.text_lines import BAND_WIDTH_PX, MIN_BANDS, LineSample, TextLineSearch
from bookreviver.plugins.kit.cv_image import COLOR_PLANES
from bookreviver.plugins.kit.illumination import flatten_light

if TYPE_CHECKING:
    from bookreviver.plugins.geometry.mesh_warp import FlatteningField
    from bookreviver.plugins.kit.cv_image import Samples


@frozen
class ColumnLines:
    """Rows in page coordinates, grouped to prevent matches across a column boundary."""

    columns: list[list[LineSample]]

    @classmethod
    def measure(cls, image: Samples, count: int, span: float) -> Self:
        """Detect rows without joining adjacent columns at a common baseline.

        :param image: Original or corrected raster.
        :type image: Samples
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
            return cls([TextLineSearch(image).find()])
        columns = []
        left = 0
        for part in np.array_split(image, count, axis=1):
            rows = TextLineSearch(part).find()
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
