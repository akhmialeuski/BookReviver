"""The light of a page and the pictures on it, which ``cleanup.binarize`` keeps in tones while it makes the text black.

The paper of a scan is lit unevenly and has yellowed, so a tone of paper in one corner is darker than the ink of the
other. ``level_light`` estimates the tone of the paper at every point and divides it out, so the paper comes out white
and the ink and the pictures keep their tone relative to it. The estimate is made from the paper alone: the text is
removed from a shrunk copy by a closing, a smooth quadratic surface is fitted to the cells, and the cells that lie well
under it, such as a plate that fills part of the page, are left out of the next round of the fit. What the surface does
not explain, such as the shadow of a binding, is smoothed from the paper cells round it, so a picture is never mistaken
for the shadow it would be.

``PictureZones`` finds the pictures. Text is made of strokes that are ink or paper with a thin edge between, and a
picture is made of continuous tones, so a place where a large share of the pixels is neither ink nor paper and the
tones vary is a picture. The zones are rectangles or ordered contours, editable with the ``regions`` editor: a
zone the user drew is added to those the search found, or cut out of them.
"""

from math import floor
from typing import TYPE_CHECKING

import cv2
import numpy as np

from bookreviver.domain.geometry import Point, Regions, Zone, ZoneMode
from bookreviver.plugins.kit.cv_image import COLOR_PLANES, WHITE, OtsuSplit, odd_size
from bookreviver.plugins.kit.illumination import close_paper
from bookreviver.plugins.kit.picture_contours import BACKGROUND_LABEL, PICTURE_CONNECTIVITY, ZONE_VALUE, trace_pictures

if TYPE_CHECKING:
    from numpy.typing import NDArray

    from bookreviver.plugins.kit.cv_image import Samples

type Planes = NDArray[np.float32]

# One scanner level is the smallest nonzero denominator for reflected light.
MIN_LIGHT: float = 1.0
# The longer side in pixels the page is shrunk to for the estimate of the light of the paper
LIGHT_LONG_SIDE_PX: int = 800
# Size of the closing that removes the text from the estimate, as a share of the longer side of the shrunk page
LIGHT_CLOSING_SHARE: float = 0.03
# Cells of the estimate across the longer side, and the width of their smoothing in cells
LIGHT_CELLS: int = 32
LIGHT_SMOOTHING_CELLS: float = 2.5
# A cell darker than this share of the surface fitted to the paper is not paper, and how many times the fit is made
# again without the cells it left out
PAPER_SHARE: float = 0.9
SURFACE_ROUNDS: int = 4
# The tones that are neither ink nor paper, of a page whose light is level: those that lie round the threshold of Otsu,
# from this share of it below to this share of the way from it to white above
MIDDLE_BELOW_SHARE: float = 0.6
MIDDLE_ABOVE_SHARE: float = 0.4
# The longer side in pixels the page is shrunk to for the search of the pictures
PICTURE_LONG_SIDE_PX: int = 2_000
# The size of the neighbourhood that is weighed, as a share of the longer side
PICTURE_WINDOW_SHARE: float = 0.02
# The share of the neighbourhood that has tones between ink and paper and the spread of its tones, from which a
# neighbourhood is a picture
PICTURE_TONE_SHARE: float = 0.4
PICTURE_MIN_SPREAD: float = 8.0
# The size of the closing that joins the neighbourhoods of one picture, as a multiple of the neighbourhood
PICTURE_JOIN_FACTOR: int = 2
# The least area of a picture as a share of the page, which leaves out the ornaments and the stains
PICTURE_MIN_AREA_SHARE: float = 0.02


def _planes_of(weight: Planes, grid: Planes | Samples) -> Planes:
    """Give a plane of weights the shape of the grid it weighs, with a copy for each colour plane.

    :param weight: One weight for each cell.
    :type weight: Planes
    :param grid: The cells, with or without colour planes.
    :type grid: Planes | Samples
    :returns: The weights, shaped to multiply or divide the grid.
    :rtype: Planes
    """
    return weight[..., np.newaxis] if grid.ndim == COLOR_PLANES else weight


def _paper_surface(grid: Planes, tone: Planes, support: Planes) -> Planes:
    """Fit a smooth surface to the paper, leaving out the cells that are darker than paper is.

    The light of a scan falls off smoothly, so a quadratic surface follows it. A picture or a plate that fills a part of
    the page lies below that surface, and is dropped from the fit in the next round, so it does not drag the surface
    down to its own tone.

    :param grid: The cells of the shrunk page, with or without colour planes.
    :type grid: Planes
    :param support: Fraction of each cell covered by observed paper.
    :type support: Planes
    :param tone: The brightness of each cell.
    :type tone: Planes
    :returns: The surface, of the shape of the grid.
    :rtype: Planes
    """
    rows, columns = tone.shape
    down, across = np.mgrid[0:rows, 0:columns]
    y = down.ravel() / max(rows - 1, 1)
    x = across.ravel() / max(columns - 1, 1)
    design = np.stack([np.ones_like(x), x, y, x * x, x * y, y * y], axis=1)
    values = grid.reshape(rows * columns, -1)
    # Weighted least squares gives boundary cells only their paper area.
    # Scale both sides by sqrt(area) so the squared residual counts it once.
    weights = np.sqrt(support.reshape(-1, 1))
    observed = support.ravel() > 0
    keep = observed
    fitted = values
    for _ in range(SURFACE_ROUNDS):
        coefficients, _, rank, _ = np.linalg.lstsq(
            design[keep] * weights[keep], values[keep] * weights[keep], rcond=None
        )
        if rank < design.shape[1] and not observed.all():
            # A narrow exposed strip cannot identify a quadratic across
            # the page. The constant least-squares fit is still identifiable.
            fitted = np.average(values[keep], axis=0, weights=support.ravel()[keep])
            fitted = np.maximum(np.broadcast_to(fitted, values.shape), MIN_LIGHT)
            break
        fitted = np.maximum(design @ coefficients, MIN_LIGHT)
        keep = observed & (tone.ravel() / fitted.mean(axis=1) >= PAPER_SHARE)
        if keep.sum() < design.shape[1]:
            break
    return np.asarray(fitted.reshape(grid.shape), dtype=np.float32)


def level_light(image: Samples, *, background: Planes | Samples | None = None) -> Samples:
    """Divide the tone of the paper out of a page, so the paper is white wherever the page is lit.

    :param image: Gray or colour samples.
    :type image: Samples
    :param background: Existing fitted paper field to reuse for colour output.
    :type background: Planes | Samples | None
    :returns: The samples of the same shape, in which the estimate of the paper is white.
    :rtype: Samples
    """
    if background is None:
        background = fitted_light(image)
    leveled = image.astype(np.float32) * WHITE / np.maximum(background, MIN_LIGHT)
    return np.asarray(np.clip(leveled, 0, WHITE), dtype=np.uint8)


def _analysis_size(width: int, height: int, limit: int) -> tuple[int, int]:
    """Preserve at least one sample on each axis when reducing a scan.

    :param width: Source width.
    :type width: int
    :param height: Source height.
    :type height: int
    :param limit: Longest analysis edge.
    :type limit: int
    :returns: Explicit OpenCV destination size.
    :rtype: tuple[int, int]
    """
    scale = min(1.0, limit / max(height, width))
    return max(1, round(width * scale)), max(1, round(height * scale))


def _paper_average(image: Samples | Planes, support: Planes, size: tuple[int, int]) -> tuple[Planes, Planes]:
    """Reduce paper flux and visible area separately before dividing.

    :param image: Visible samples plus protected artwork.
    :type image: Samples | Planes
    :param support: Fraction of paper per input sample.
    :type support: Planes
    :param size: Target grid width and height.
    :type size: tuple[int, int]
    :returns: Area mean on paper and its support.
    :rtype: tuple[Planes, Planes]
    """
    # Normalised area resampling prevents mixed cells along the picture
    # boundary from transferring any pigment into the optical density fit.
    flux = image * _planes_of(support, image)
    total = np.asarray(cv2.resize(flux, size, interpolation=cv2.INTER_AREA), dtype=np.float32)
    area = np.asarray(cv2.resize(support, size, interpolation=cv2.INTER_AREA), dtype=np.float32)
    divisor = _planes_of(area, total)
    np.divide(total, divisor, out=total, where=divisor > 0)
    return total, area


def fitted_light(image: Samples, *, protected: Samples | None = None) -> Planes:
    """Fit the paper surface without quantising the corrected image.

    :param protected: Optional artwork excluded from every reduction and fit.
    :type protected: Samples | None
    :param image: Grayscale or colour input.
    :type image: Samples
    :returns: Estimated illumination in scanner units.
    :rtype: Planes
    """
    height, width = image.shape[:2]
    size = _analysis_size(width, height, LIGHT_LONG_SIDE_PX)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (odd_size(LIGHT_CLOSING_SHARE * max(size)),) * 2)
    cells = max(1, round(LIGHT_CELLS * min(height, width) / max(height, width)))
    grid_size = (LIGHT_CELLS, cells) if width >= height else (cells, LIGHT_CELLS)
    if protected is None or not protected.any():
        small = cv2.resize(image, size, interpolation=cv2.INTER_AREA)
        closed = cv2.morphologyEx(small, cv2.MORPH_CLOSE, kernel)
        grid = np.asarray(cv2.resize(closed, grid_size, interpolation=cv2.INTER_AREA), dtype=np.float32)
        support = np.ones(grid.shape[:2], dtype=np.float32)
    else:
        if protected.all():
            # No substrate to measure. White is the identity for division.
            return np.full(image.shape, WHITE, dtype=np.float32)
        samples, area = _paper_average(image, np.asarray(protected == 0, dtype=np.float32), size)
        paper = np.asarray(close_paper(samples, kernel, area == 0), dtype=np.float32)
        grid, support = _paper_average(paper, area, grid_size)
    estimate = _light_estimate(grid, support)
    return np.asarray(cv2.resize(estimate, (width, height), interpolation=cv2.INTER_LINEAR), dtype=np.float32)


def _light_estimate(grid: Planes, support: Planes) -> Planes:
    """Estimate the tone of the paper in each cell: the fitted surface, and the shadow it does not explain.

    :param grid: The cells of the shrunk page with the text closed away, with or without colour planes.
    :type grid: Planes
    :param support: Visible paper area in each cell.
    :type support: Planes
    :returns: The tone of the paper in each cell, of the shape of the grid.
    :rtype: Planes
    """
    tone = np.asarray(grid.mean(axis=2) if grid.ndim == COLOR_PLANES else grid, dtype=np.float32)
    surface = _paper_surface(grid, tone, support)
    # What the surface does not explain is the shadow of a fold or a binding, which the paper round a cell gives it
    surface_tone = surface.mean(axis=2) if grid.ndim == COLOR_PLANES else surface
    weight = support * (tone / surface_tone >= PAPER_SHARE)
    smoothed = np.asarray(cv2.GaussianBlur(weight, (0, 0), LIGHT_SMOOTHING_CELLS), dtype=np.float32)
    numerator = np.asarray(
        cv2.GaussianBlur(grid / surface * _planes_of(weight, grid), (0, 0), LIGHT_SMOOTHING_CELLS), dtype=np.float32
    )
    if support.min() == 1:
        # Preserve the existing unmasked light field for other processors.
        return np.asarray(
            surface * numerator / np.maximum(_planes_of(smoothed, grid), np.finfo(np.float32).eps), dtype=np.float32
        )
    # No local evidence for an additional shadow means unit gain. A
    # zero gain would bleach every stroke in an unsupported neighbourhood.
    divisor = _planes_of(smoothed, grid)
    gain = np.divide(numerator, divisor, out=np.ones_like(numerator), where=divisor > 0)
    return np.asarray(surface * gain, dtype=np.float32)


class PictureZones:
    """Finds the pictures of a page by their tones, and applies the zones the user drew to them."""

    def __init__(self, gray: Samples) -> None:
        """Shrink the page for the search.

        :param gray: Single-plane samples of the page whose light is level.
        :type gray: Samples
        """
        height, width = gray.shape
        size = _analysis_size(width, height, PICTURE_LONG_SIDE_PX)
        self._small = np.asarray(cv2.resize(gray, size, interpolation=cv2.INTER_AREA), dtype=np.uint8)
        self._size = (width, height)

    def _cells(self, window: int) -> Samples:
        """Mark the neighbourhoods that are made of continuous tones.

        :param window: Side of the neighbourhood in pixels of the shrunk page.
        :type window: int
        :returns: A plane that is 1 where the neighbourhood is a picture and 0 elsewhere.
        :rtype: Samples
        """
        small = self._small
        floats = small.astype(np.float32)
        threshold = OtsuSplit.of(small).threshold
        low = MIDDLE_BELOW_SHARE * threshold
        high = threshold + MIDDLE_ABOVE_SHARE * (WHITE - threshold)
        tone_share = cv2.blur(((small > low) & (small < high)).astype(np.float32), (window, window))
        mean = cv2.blur(floats, (window, window))
        spread = np.sqrt(np.maximum(cv2.blur(floats * floats, (window, window)) - mean * mean, 0.0))
        return np.asarray((tone_share >= PICTURE_TONE_SHARE) & (spread >= PICTURE_MIN_SPREAD), dtype=np.uint8)

    def find(self, *, contours: bool = False) -> list[Zone]:
        """Search the pictures.

        :param contours: Trace artwork, enclosed paper and nested illustrations.
        :type contours: bool
        :returns: Ordered picture zones in the pixels of the page.
        :rtype: list[Zone]
        """
        window = odd_size(PICTURE_WINDOW_SHARE * max(self._small.shape))
        joined = cv2.morphologyEx(
            self._cells(window),
            cv2.MORPH_CLOSE,
            cv2.getStructuringElement(cv2.MORPH_RECT, (odd_size(PICTURE_JOIN_FACTOR * window),) * 2),
        )

        count, labels, stats, _ = cv2.connectedComponentsWithStats(joined, connectivity=PICTURE_CONNECTIVITY)
        least = PICTURE_MIN_AREA_SHARE * self._small.shape[0] * self._small.shape[1]

        if contours:
            keep = stats[:, cv2.CC_STAT_AREA] >= least
            keep[BACKGROUND_LABEL] = False
            return trace_pictures(np.asarray(keep[np.asarray(labels, dtype=np.int32)], dtype=np.uint8), self._size)

        zones: list[Zone] = []
        for label in range(1, count):
            if stats[label, cv2.CC_STAT_AREA] < least:
                continue

            left, top = int(stats[label, cv2.CC_STAT_LEFT]), int(stats[label, cv2.CC_STAT_TOP])
            right = left + int(stats[label, cv2.CC_STAT_WIDTH])
            bottom = top + int(stats[label, cv2.CC_STAT_HEIGHT])
            zones.append(self._box(left, top, right, bottom))

        return zones

    def _box(self, left: int, top: int, right: int, bottom: int) -> Zone:
        """Convert the half-open detector box to inclusive fillPoly endpoints.

        :param left: First column.
        :type left: int
        :param top: First row.
        :type top: int
        :param right: Exclusive column end.
        :type right: int
        :param bottom: Exclusive row end.
        :type bottom: int
        :returns: All source pixel centres inside the scaled box.
        :rtype: Zone
        """
        width, height = self._size
        rows, cols = self._small.shape
        # ceil(edge * source / reduced - 1/2) in integer arithmetic keeps
        # exact half-pixel ties on the same side on both axes.
        x0 = (2 * left * width + cols - 1) // (2 * cols)
        x1 = (2 * right * width + cols - 1) // (2 * cols) - 1
        y0 = (2 * top * height + rows - 1) // (2 * rows)
        y1 = (2 * bottom * height + rows - 1) // (2 * rows) - 1
        corners = ((x0, y0), (x1, y0), (x1, y1), (x0, y1))
        return Zone(mode=ZoneMode.ADD, points=tuple(Point(x=x, y=y) for x, y in corners))

    def mask(self, found: list[Zone], edit: Regions | None) -> Samples:
        """Paint the pictures of a page, the ones found and then the zones the user drew.

        :param found: The zones the search found.
        :type found: list[Zone]
        :param edit: What the user drew, in the pixels of the page, or None.
        :type edit: Regions | None
        :returns: A plane of the size of the page that is 1 in a picture and 0 elsewhere.
        :rtype: Samples
        """
        width, height = self._size
        regions = Regions(zones=tuple(found) + (() if edit is None else edit.zones))
        return self.paint((height, width), regions)

    @staticmethod
    def paint(shape: tuple[int, ...], regions: Regions, *, initial: int = 0) -> Samples:
        """Rasterise the ordered additions and exclusions identically at every cleanup step.

        :param shape: Page height and width, optionally followed by the channel count.
        :type shape: tuple[int, ...]
        :param initial: Label outside the selection, distinct from explicit exclusions for overlay masks.
        :type initial: int
        :param regions: Picture polygons in the coordinates of the current raster.
        :type regions: Regions
        :returns: A binary plane with one inside the protected pictures.
        :rtype: Samples
        """
        mask = np.full(shape[:2], initial, dtype=np.uint8)
        for zone in regions.zones:
            # Nearest cell with half-open boundaries. Ties to even move an edge
            # by one pixel when its polygon is translated by an odd integer.
            polygon = np.array([[floor(point.x + 0.5), floor(point.y + 0.5)] for point in zone.points], dtype=np.int32)
            value = ZONE_VALUE if zone.mode is ZoneMode.ADD else 0
            cv2.fillPoly(mask, [polygon], value)
        return mask
