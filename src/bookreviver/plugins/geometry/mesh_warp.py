"""Straightening a bent page along a field of displacements, and the file that records the field.

A dewarping method finds how the page is bent, and this module turns that into the picture of a flat page. The field is
a backward map: for the pixels of a few rows of the flat page it holds the place in the bent page that the pixel is
taken from, and the pixels of the rows between are found by interpolating the displacement linearly from row to row. A
row that lies beyond the first or the last has the displacement of that one, so the page is moved as a whole there.

A field is made from the curves of a ``Mesh``, each a line that becomes straight at the height it has at the middle of
the page, or from the grid of a neural network, whose rows are evenly spaced. The curves are cubic polynomials, which is
how a page bends at its gutter, fitted to the nodes of a row. The image is remapped in strips of rows, so a page of
hundreds of megapixels needs the maps of one strip in memory and not of the whole page.

The grid of the mesh file is the field sampled at 45 rows and 31 columns of the flat page, the size of the grid the
UVDoc network gives, and holds for each node the place of the bent page it is taken from, in pixels. It is what the
transform ``mesh(key)`` of the version names, and the application does not read it back yet.
"""

import json
from typing import TYPE_CHECKING

import cv2
import numpy as np
from attrs import frozen

from bookreviver.domain.errors import ConflictError
from bookreviver.domain.images import ColorMode
from bookreviver.plugins.kit.cv_image import WHITE, to_bilevel

if TYPE_CHECKING:
    from pathlib import Path

    from numpy.typing import NDArray

    from bookreviver.domain.geometry import Mesh, Point
    from bookreviver.domain.stages import ReviewReason
    from bookreviver.plugins.kit.cv_image import Floats, Samples

# The places OpenCV takes the pixels of a remapped image from, one for each pixel
type Maps = NDArray[np.float32]

# The degree of the curve a row of a mesh is fitted by, which is how a page bends at its gutter
CURVE_DEGREE: int = 3
# The fewest rows a field has, between which the displacement is interpolated
MIN_ROWS: int = 2
# How many rows of the flat page are remapped at a time
STRIP_ROWS: int = 256
# The rows and columns of the grid of the mesh file
GRID_ROWS: int = 45
GRID_COLUMNS: int = 31
# Two rows of the flat page closer than this are one row, since the displacement between them has no length to follow
MIN_ROW_GAP_PX: float = 1.0
# The width over which the bend of a page is stated, in pixels
BEND_WIDTH_PX: float = 1_000.0
ROWS_ON_ONE_LINE: str = 'The curves of the mesh lie on one line, so there is nothing to straighten between them.'
UNWRITABLE_MESH: str = 'The mesh {path} cannot be written.'


@frozen(kw_only=True)
class Flattening:
    """What a dewarping method found of a page.

    :ivar field: The field that straightens the page.
    :ivar mesh: Five rows at most of five nodes each on the curves the field was made of, which the editor of the mesh
                starts from, or None for a field that is not made of curves.
    :ivar lines: How many lines or edges the curves follow.
    :ivar corner_widths: Independent left and right widths for each paper edge.
    :ivar gutter_widths: Fitted widths at the upper and lower ends of the gutter in percent of paper width.
    :ivar residual: How far the points the curves were fitted to are from them, in pixels per thousand of the width of
                    the page, or None for a method that has no such points.
    :ivar confidence: How sure the method is of the field, from 0 to 1, or None for a method that cannot tell.
    :ivar review: Why the page should be looked at though the field was found, or None.
    """

    field: FlatteningField
    mesh: Mesh | None = None
    lines: int = 0
    residual: float | None = None
    corner_widths: tuple[tuple[float, float], ...] | None = None
    gutter_widths: tuple[float, float] | None = None
    confidence: float | None = None
    review: ReviewReason | None = None


@frozen(kw_only=True)
class Unfound:
    """What a dewarping method reports when it cannot tell how a page is bent.

    :ivar lines: How many lines or edges it found, which were too few.
    :ivar reason: Why the page is left as it is and marked for review.
    :ivar mesh: The curves it did find, for the editor of the mesh to start from, or None when there are fewer than two.
    """

    lines: int
    reason: ReviewReason
    mesh: Mesh | None = None


def _coordinates(row: tuple[Point, ...], label: str) -> tuple[Floats, Floats]:
    """Validate the abscissae shared by polynomial and piecewise linear fits.

    :param label: Editor name for validation errors.
    :type label: str
    :param row: Control points of one curve.
    :type row: tuple[Point, ...]
    :returns: Finite coordinates in increasing column order.
    :rtype: tuple[Floats, Floats]
    :raises ConflictError: If the nodes cannot define a single-valued curve.
    """
    xs = np.array([node.x for node in row], dtype=np.float64)
    ys = np.array([node.y for node in row], dtype=np.float64)
    if not np.all(np.isfinite(xs)) or not np.all(np.isfinite(ys)) or not np.all(np.diff(xs) > 0):
        err_msg = f'{label} nodes must be finite and increase from left to right.'
        raise ConflictError(err_msg)
    return xs, ys


def _sample_axis(values: Floats, nodes: Floats, query: Floats) -> Floats:
    """Interpolate displacement along the first axis and extend end displacements constantly.

    :param values: Control vectors, one row per node.
    :type values: Floats
    :param nodes: Original axis coordinates.
    :type nodes: Floats
    :param query: New node coordinates.
    :type query: Floats
    :returns: Displacements at requested nodes.
    :rtype: Floats
    """
    lower = np.clip(np.searchsorted(nodes, query) - 1, 0, len(nodes) - 2)
    share = np.clip((query - nodes[lower]) / (nodes[lower + 1] - nodes[lower]), 0, 1)
    return values[lower] + share[:, None, None] * (values[lower + 1] - values[lower])


def full_scan_grid(grid: Floats, width: int, height: int) -> tuple[Floats, float]:
    """Extend a predicted UVDoc crop to enclose the scan without changing its aspect ratio.

    :param grid: Predicted backward grid in source pixels.
    :type grid: Floats
    :param width: Scan width.
    :type width: int
    :param height: Scan height.
    :type height: int
    :returns: Expanded backward map and number of original output pixels per new pixel.
    :rtype: tuple[Floats, float]
    """
    # Translate the outside rows until each edge lies beyond the source
    # rectangle. Bilinear interpolation cannot exceed its endpoint extrema.
    extent = np.array([width - 1, height - 1], dtype=np.float64)
    before = np.maximum([grid[:, 0, 0].max(), grid[0, :, 1].max()], 0.0)
    after = np.maximum(extent - [grid[:, -1, 0].min(), grid[-1, :, 1].min()], 0.0)

    padding = before + after
    if not padding.any():
        return grid, 1.0

    # A single scale keeps letter proportions. Centre the surplus on the
    # other axis. Resample only the small displacement grid, never the scan.
    scale = 1.0 + float(np.max(padding / extent))
    origin = -before - ((scale - 1) * extent - padding) / 2

    rows, cols = grid.shape[:2]
    x = np.linspace(0, width - 1, cols)
    y = np.linspace(0, height - 1, rows)
    target_x, target_y = origin[0] + scale * x, origin[1] + scale * y

    offsets = grid - np.stack(np.meshgrid(x, y), axis=-1)
    across = _sample_axis(offsets.swapaxes(0, 1), x, target_x).swapaxes(0, 1)
    result = np.stack(np.meshgrid(target_x, target_y), axis=-1) + _sample_axis(across, y, target_y)

    # Project the outer nodes onto the closed coverage constraints so
    # rounding at a tight edge cannot put it inside the scan.
    result[:, 0, 0] = np.minimum(result[:, 0, 0], 0)
    result[0, :, 1] = np.minimum(result[0, :, 1], 0)
    result[:, -1, 0] = np.maximum(result[:, -1, 0], width - 1)
    result[-1, :, 1] = np.maximum(result[-1, :, 1], height - 1)

    return result, scale


class FlatteningField:
    """The displacements that make a bent page flat, kept for a few rows of the flat page."""

    def __init__(self, targets: Floats, offsets: Floats, *, scan_scale: float = 1.0) -> None:
        """Keep the rows and what each is displaced by.

        :param scan_scale: Output grid expansion for keeping the full scan.
        :type scan_scale: float
        :param targets: Heights of the rows in the flat page, increasing, at least two.
        :type targets: Floats
        :param offsets: For each row and each column of the page, how far the place the pixel is taken from lies from
                        the pixel, as the horizontal and then the vertical distance, in an array of the rows, the
                        columns and two.
        :type offsets: Floats
        """
        self.scan_scale = scan_scale
        self._targets = targets
        self._offsets = offsets
        self._vertical_only = not offsets[:, :, 0].any()

    @classmethod
    def from_mesh(cls, mesh: Mesh, width: int, *, local: bool = False) -> FlatteningField:
        """Make the field that straightens the curves of a mesh.

        :param mesh: The curves, in the pixels of the page.
        :type mesh: Mesh
        :param width: Width of the page in pixels.
        :type width: int
        :param local: Whether each interval between two nodes of a curve is followed on its own, as a mesh drawn at the
                      gutter by hand needs.
        :type local: bool
        :returns: The field.
        :rtype: FlatteningField
        :raises ConflictError: If too few curves remain or the fitted rows touch or cross.
        """
        if local:
            return cls._local_mesh(mesh=mesh, width=width)

        columns = np.arange(width, dtype=np.float64)
        middle = (width - 1) / 2

        heights: list[float] = []
        curves: list[Floats] = []

        for row in mesh.rows:
            xs, ys = _coordinates(row, 'Mesh')
            coefficients = np.polyfit(xs / width, ys, min(CURVE_DEGREE, len(xs) - 1))
            # Beyond its first and last node a curve is not followed, so it goes on at the height of the end
            curves.append(
                np.asarray(np.polyval(coefficients, np.clip(columns, xs.min(), xs.max()) / width), dtype=np.float64)
            )
            heights.append(float(np.polyval(coefficients, np.clip(middle, xs.min(), xs.max()) / width)))

        order = np.argsort(heights)
        targets = [heights[order[0]]]
        kept = [order[0]]

        for index in order[1:]:
            if heights[index] - targets[-1] >= MIN_ROW_GAP_PX:
                targets.append(heights[index])
                kept.append(index)

        if len(kept) < MIN_ROWS:
            raise ConflictError(ROWS_ON_ONE_LINE)

        offsets = np.zeros((len(kept), width, 2))
        for place, index in enumerate(kept):
            # The remap interpolates linearly between sampled columns. The
            # gap is therefore positive throughout each cell iff it is positive
            # at both ends. Cubic overshoot can reverse even well-ordered nodes.
            if place and not np.all(curves[index] > curves[kept[place - 1]]):
                err_msg = 'Fitted mesh curves must stay in order across the page.'
                raise ConflictError(err_msg)
            offsets[place, :, 1] = curves[index] - targets[place]

        return cls(np.array(targets), offsets)

    @classmethod
    def _local_mesh(cls, mesh: Mesh, width: int) -> FlatteningField:
        """Interpolate each segment, keeping the rest of a manually edited edge fixed.

        :param mesh: Edited curves in scan pixels.
        :type mesh: Mesh
        :param width: Width of the scan.
        :type width: int
        :returns: A field preserving the order of the curves.
        :rtype: FlatteningField
        :raises ConflictError: If nodes reverse direction or curves touch or cross.
        """
        columns = np.arange(width, dtype=np.float64)

        profiles = []
        targets = []

        for row in mesh.rows:
            xs, ys = _coordinates(row, 'Gutter')
            profiles.append(np.interp(columns, xs, ys))
            targets.append(float(np.interp((width - 1) / 2, xs, ys)))

        if np.any(np.diff(profiles, axis=0) < MIN_ROW_GAP_PX) or np.any(np.diff(targets) < MIN_ROW_GAP_PX):
            err_msg = 'Gutter curves must stay in order across the page.'
            raise ConflictError(err_msg)

        offsets = np.zeros((len(targets), width, 2))
        offsets[:, :, 1] = np.asarray(profiles) - np.array(targets)[:, None]

        return cls(targets=np.array(targets), offsets=offsets)

    @classmethod
    def from_grid(cls, grid: Floats, width: int, height: int, *, scan_scale: float = 1.0) -> FlatteningField:
        """Make the field of a grid of the places the pixels of the flat page are taken from.

        :param scan_scale: Scale returned by full_scan_grid.
        :type scan_scale: float
        :param grid: For each node of an even grid over the flat page, from its top left to its bottom right corner, the
                     place of the bent page the node is taken from, as x and y in pixels, in an array of the rows, the
                     columns and two.
        :type grid: Floats
        :param width: Width of the page in pixels.
        :type width: int
        :param height: Height of the page in pixels.
        :type height: int
        :returns: The field.
        :rtype: FlatteningField
        """
        rows, nodes = grid.shape[:2]
        columns = np.arange(width, dtype=np.float64)
        node_columns = np.linspace(0, width - 1, nodes)
        targets = np.linspace(0, height - 1, rows)

        offsets = np.empty((rows, width, 2))
        for row in range(rows):
            offsets[row, :, 0] = np.interp(columns, node_columns, grid[row, :, 0]) - columns
            offsets[row, :, 1] = np.interp(columns, node_columns, grid[row, :, 1]) - targets[row]

        return cls(targets, offsets, scan_scale=scan_scale)

    def bend(self) -> float:
        """Measure curvature and convergence after removing the common page tilt.

        :returns: Median peak departure in pixels per thousand pixels of page width.
        :rtype: float
        """
        vertical = self._offsets[:, :, 1]
        width = int(vertical.shape[1])
        # Least squares with one intercept per row and a shared slope. All rows
        # have the same abscissae, so the mean profile gives the pooled slope.
        # Separate slopes would erase the convergence of straight page edges.
        x = np.arange(width, dtype=np.float64) - (width - 1) / 2
        slope = (vertical.mean(axis=0) @ x) / (x @ x) if width > 1 else 0.0
        residual = vertical - vertical.mean(axis=1, keepdims=True) - slope * x
        return float(np.median(np.abs(residual).max(axis=1))) / width * BEND_WIDTH_PX

    def remap(self, image: Samples, color_mode: ColorMode) -> Samples:
        """Take the pixels of the flat page from the bent one.

        :param image: The samples of the bent page.
        :type image: Samples
        :param color_mode: Colour mode of the page, a bilevel page being made bilevel again after the remapping.
        :type color_mode: ColorMode
        :returns: The samples of the flat page, of the size of the bent one.
        :rtype: Samples
        """
        height = image.shape[0]
        flat = np.empty_like(image)

        for top in range(0, height, STRIP_ROWS):
            rows = np.arange(top, min(top + STRIP_ROWS, height), dtype=np.float64)
            map_x, map_y = self._maps(rows)

            flat[top : top + len(rows)] = cv2.remap(
                image,
                map_x,
                map_y,
                interpolation=cv2.INTER_CUBIC,
                borderMode=cv2.BORDER_CONSTANT if self.scan_scale > 1 else cv2.BORDER_REPLICATE,
                borderValue=(WHITE, WHITE, WHITE),
            )

        return to_bilevel(flat) if color_mode is ColorMode.BILEVEL else flat

    def remap_labels(self, labels: Maps) -> Maps:
        """Carry source column identities through the same backward map as the image.

        :param labels: Column numbers, with zero outside body text.
        :type labels: Maps
        :returns: Nearest labels on the corrected raster, zero outside the scan.
        :rtype: Maps
        """
        result = np.empty_like(labels)
        for top in range(0, len(labels), STRIP_ROWS):
            rows = np.arange(top, min(top + STRIP_ROWS, len(labels)), dtype=np.float64)
            # Interpolating categories would invent column numbers between labels.
            result[top : top + len(rows)] = cv2.remap(labels, *self._maps(rows), interpolation=cv2.INTER_NEAREST)
        return result

    def grid(self, height: int) -> Floats:
        """Sample the field on the grid of the mesh file.

        :param height: Height of the page in pixels.
        :type height: int
        :returns: For each node of an even grid over the flat page the place of the bent page it is taken from, as x and
                  y in pixels, in an array of the rows, the columns and two.
        :rtype: Floats
        """
        width = self._offsets.shape[1]
        map_x, map_y = self._maps(np.linspace(0, height - 1, GRID_ROWS))
        nodes = np.round(np.linspace(0, width - 1, GRID_COLUMNS)).astype(np.intp)
        return np.stack([map_x[:, nodes], map_y[:, nodes]], axis=-1).astype(np.float64)

    def write(self, height: int, path: Path) -> None:
        """Write the mesh file of the field.

        :param height: Height of the page in pixels.
        :type height: int
        :param path: Local path of the file to make.
        :type path: Path
        :raises ConflictError: If the file cannot be written.
        """
        document = {
            'width': self._offsets.shape[1],
            'height': height,
            'grid': np.round(self.grid(height), 2).tolist(),
        }
        try:
            path.write_text(json.dumps(document, separators=(',', ':')), encoding='utf-8')
        except OSError as error:
            raise ConflictError(UNWRITABLE_MESH.format(path=path.name)) from error

    def source_points(self, x: Floats, y: Floats) -> tuple[Floats, Floats]:
        """Map paired fractional coordinates back to the scan without allocating a page-sized map.

        :param x: Horizontal positions on a measured output row.
        :type x: Floats
        :param y: Vertical positions on that row.
        :type y: Floats
        :returns: Corresponding input coordinates.
        :rtype: tuple[Floats, Floats]
        """
        # Use the same piecewise bilinear displacement as the raster remap. At a
        # fractional column interpolate both adjacent offsets before interpolating rows.
        left = np.floor(x).astype(np.intp)
        right = np.minimum(left + 1, self._offsets.shape[1] - 1)
        across = (x - left)[:, None]
        first, share = self._row_weights(y)

        upper = self._offsets[first, left] * (1 - across) + self._offsets[first, right] * across
        lower = self._offsets[first + 1, left] * (1 - across) + self._offsets[first + 1, right] * across
        offsets = upper * (1 - share[:, None]) + lower * share[:, None]

        return x + offsets[:, 0], y + offsets[:, 1]

    def _row_weights(self, rows: Floats) -> tuple[NDArray[np.intp], Floats]:
        """Locate enclosing control rows and clamp displacements beyond the mesh.

        :param rows: Output heights.
        :type rows: Floats
        :returns: Upper row indices and weights of the lower rows.
        :rtype: tuple[NDArray[np.intp], Floats]
        """
        first = np.clip(np.searchsorted(self._targets, rows) - 1, 0, len(self._targets) - 2)
        share = np.clip((rows - self._targets[first]) / (self._targets[first + 1] - self._targets[first]), 0, 1)
        return first, share

    def _maps(self, rows: Floats) -> tuple[Maps, Maps]:
        """Work out where each pixel of some rows of the flat page is taken from.

        :param rows: Heights of the rows of the flat page, which may lie between pixels.
        :type rows: Floats
        :returns: The horizontal and the vertical places in the bent page, one for each pixel, as OpenCV remaps by.
        :rtype: tuple[Maps, Maps]
        """
        first, share = self._row_weights(rows)
        if self._vertical_only:
            vertical = self._offsets[:, :, 1]
            shift = vertical[first] * (1 - share[:, None]) + vertical[first + 1] * share[:, None]
            x = np.broadcast_to(np.arange(vertical.shape[1], dtype=np.float32), shift.shape)
            return x, np.asarray(rows[:, None] + shift, dtype=np.float32)

        offsets = self._offsets[first] * (1 - share)[:, None, None] + self._offsets[first + 1] * share[:, None, None]
        columns = np.arange(self._offsets.shape[1], dtype=np.float64)

        map_x = np.asarray(columns[None, :] + offsets[:, :, 0], dtype=np.float32)
        map_y = np.asarray(rows[:, None] + offsets[:, :, 1], dtype=np.float32)

        return map_x, map_y
