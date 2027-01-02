"""Geometry in the pixel coordinates of an image: the shapes of manual edits and the transform of a processing step.

Every coordinate is in pixels of the image the shape or the transform is defined on, whose origin is its top left
corner. The edit shapes are what a user draws, a frame, a quadrilateral, a split line or a rotation, and each knows how
to turn itself into plain JSON data and back, so the persistence adapter and the hash of a manual edit read one format.
The corrections a person types into the lines of the text of a page are an edit of the same kind, though they hold no
coordinates, so they stand here beside the shapes and are stored and hashed the same way.

A ``Transform`` maps a point of the input image of a step to the output image and back. The matrix is a 3 by 3 matrix of
homogeneous coordinates written by the plugin that knows its algorithm, and the domain only applies it, with the
standard library, so the chain of transforms from a scan to any page version maps coordinates back to the scan without
OpenCV. A mesh is not a matrix, so a dewarping transform names its stored mesh and refuses to map a point until the
step that writes meshes brings the port that reads them.
"""

import math
from typing import TYPE_CHECKING, Any, ClassVar, Self, override

from attrs import evolve, field, frozen, validators

from bookreviver.domain.errors import UnsupportedTransformError
from bookreviver.domain.labels import LabeledStrEnum
from bookreviver.domain.layout import BlockKind

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from bookreviver.domain.ids import StorageKey


class ZoneMode(LabeledStrEnum):
    """What a zone of the ``regions`` editor does to the picture zones a step found."""

    ADD = 'add', 'Picture'
    REMOVE = 'remove', 'Not a picture'


class PaperAction(LabeledStrEnum):
    """What a brush stroke on the paper does to the pixels under it."""

    PROTECT = 'protect', 'Protect ink'
    CLEAN = 'clean', 'Clean stain'


class EditorKind(LabeledStrEnum):
    """The editor a processor offers for the manual edit of its input."""

    NONE = 'none', 'No editor'
    RECT = 'rect', 'Frame'
    QUAD = 'quad', 'Quadrilateral'
    LINE = 'line', 'Line'
    ROTATION = 'rotation', 'Rotation'
    SPLIT = 'split', 'Page split'
    MESH = 'mesh', 'Mesh'
    BRUSH_MASK = 'brush-mask', 'Brush mask'
    REGIONS = 'regions', 'Regions'
    CONTENT_BOX = 'content-box', 'Content box'
    PROOF = 'proof', 'Proofreading'


class TransformKind(LabeledStrEnum):
    """Kind of the coordinate transform a processing step applies from its input to its output."""

    IDENTITY = 'identity', 'Unchanged coordinates'
    CROP = 'crop', 'Crop to a quadrilateral'
    ROTATE = 'rotate', 'Rotation by an angle'
    PERSPECTIVE = 'perspective', 'Perspective correction of a quadrilateral'
    SCALE = 'scale', 'Scaling by a factor'
    MESH = 'mesh', 'Dewarping along a stored mesh'
    PLACE = 'place', 'Scaling and placing a block of text on a page'


# The numbers of a 3 by 3 matrix
MATRIX_SIZE: int = 9
# A determinant this close to zero has no inverse worth using
SINGULAR_LIMIT: float = 1e-12
# The fewest rows a mesh has, the top curve and the bottom curve, and the fewest nodes of a row
MESH_MIN_NODES: int = 2
# The key of the rows of a mesh in its JSON data
MESH_ROWS_KEY: str = 'rows'
# Why regions that ask the step to find the other blocks again are refused without a block to keep
PINS_MISSING: str = 'refresh_blocks needs at least one pinned block'


@frozen(kw_only=True)
class Point:
    """A point in the pixel coordinates of an image, whose origin is its top left corner.

    :ivar x: Distance from the left edge in pixels.
    :ivar y: Distance from the top edge in pixels.
    """

    x: float
    y: float

    def to_data(self) -> dict[str, float]:
        """Return the point as JSON data.

        :returns: The two coordinates by name.
        :rtype: dict[str, float]
        """
        return {'x': self.x, 'y': self.y}

    def scaled(self, factor: float) -> Self:
        """Return the point in the pixels of an image resized by a factor.

        :param factor: Size of the new image over the size of the old one.
        :type factor: float
        :returns: The point with both coordinates multiplied by the factor.
        :rtype: Self
        """
        return type(self)(x=self.x * factor, y=self.y * factor)


@frozen(kw_only=True)
class Size:
    """The size of an image in pixels.

    :ivar width: Width in pixels.
    :ivar height: Height in pixels.
    """

    width: float = field(validator=validators.gt(0))
    height: float = field(validator=validators.gt(0))


@frozen(kw_only=True)
class Rect:
    """An axis-aligned rectangle, the frame of a crop.

    :ivar left: Distance of the left edge from the left edge of the image.
    :ivar top: Distance of the top edge from the top edge of the image.
    :ivar width: Width in pixels.
    :ivar height: Height in pixels.
    """

    editor: ClassVar[EditorKind] = EditorKind.RECT

    left: float
    top: float
    width: float = field(validator=validators.gt(0))
    height: float = field(validator=validators.gt(0))

    def pixel_bounds(self, width: int, height: int) -> tuple[int, int, int, int]:
        """Cover all intersecting pixels, clipped to the image. Disjoint intervals collapse to zero.

        :param width: Image width.
        :type width: int
        :param height: Image height.
        :type height: int
        :returns: Half-open left, top, right and bottom bounds.
        :rtype: tuple[int, int, int, int]
        """
        # Pixel i spans [i, i+1). Rounding the origin and extent separately
        # can drop pixels at either edge or erase a narrow preview region.
        return (
            min(max(math.floor(self.left), 0), width),
            min(max(math.floor(self.top), 0), height),
            min(max(math.ceil(self.left + self.width), 0), width),
            min(max(math.ceil(self.top + self.height), 0), height),
        )

    def intersects(self, other: Rect) -> bool:
        """Tell whether the rectangle shares some area with another, which touching along an edge does not.

        :param other: The other rectangle.
        :type other: Rect
        :returns: Whether they share area.
        :rtype: bool
        """
        return (
            self.left < other.left + other.width
            and other.left < self.left + self.width
            and self.top < other.top + other.height
            and other.top < self.top + self.height
        )

    def holds(self, other: Rect) -> bool:
        """Tell whether another rectangle lies wholly inside this one.

        :param other: The rectangle that may lie inside.
        :type other: Rect
        :returns: Whether every edge of the other rectangle lies within this one, an edge on an edge counting as inside.
        :rtype: bool
        """
        return (
            self.left <= other.left
            and self.top <= other.top
            and other.left + other.width <= self.left + self.width
            and other.top + other.height <= self.top + self.height
        )

    def shared_area(self, other: Rect) -> float:
        """Measure the area the rectangle has in common with another, each half-open.

        :param other: The other rectangle, in the same pixels.
        :type other: Rect
        :returns: The shared area in square pixels, zero for rectangles that do not meet.
        :rtype: float
        """
        right = min(self.left + self.width, other.left + other.width)
        bottom = min(self.top + self.height, other.top + other.height)
        return max(0.0, right - max(self.left, other.left)) * max(0.0, bottom - max(self.top, other.top))

    @property
    def area(self) -> float:
        """The area of the rectangle in square pixels."""
        return self.width * self.height

    @classmethod
    def enclosing(cls, rects: Sequence[Rect]) -> Self:
        """Give the frame of some rectangles.

        :param rects: The rectangles, at least one.
        :type rects: Sequence[Rect]
        :returns: The smallest rectangle holding them all.
        :rtype: Self
        """
        left, top = min(rect.left for rect in rects), min(rect.top for rect in rects)
        right, bottom = max(rect.left + rect.width for rect in rects), max(rect.top + rect.height for rect in rects)
        return cls(left=left, top=top, width=right - left, height=bottom - top)

    def union_share(self, other: Rect) -> float:
        """Give the area two rectangles have in common over the area of their union.

        :param other: The other rectangle.
        :type other: Rect
        :returns: The intersection over the union, from zero for rectangles that do not meet to one for equal ones.
        :rtype: float
        """
        common = self.shared_area(other)
        return common / (self.area + other.area - common)

    def scaled(self, factor: float) -> Self:
        """Return the rectangle in the pixels of an image resized by a factor.

        :param factor: Size of the new image over the size of the old one.
        :type factor: float
        :returns: The rectangle with every number multiplied by the factor.
        :rtype: Self
        """
        return type(self)(
            left=self.left * factor, top=self.top * factor, width=self.width * factor, height=self.height * factor
        )

    def to_data(self) -> dict[str, float]:
        """Return the rectangle as JSON data.

        :returns: The four numbers by name.
        :rtype: dict[str, float]
        """
        return {'left': self.left, 'top': self.top, 'width': self.width, 'height': self.height}

    @classmethod
    def from_data(cls, data: Mapping[str, Any]) -> Self:
        """Build a rectangle from the JSON data ``to_data`` wrote.

        :param data: The four numbers by name.
        :type data: Mapping[str, Any]
        :returns: The rectangle.
        :rtype: Self
        """
        return cls(left=data['left'], top=data['top'], width=data['width'], height=data['height'])


@frozen(kw_only=True)
class ContentBox(Rect):
    """The box of the content of a page, which the user drew over the picture a step reads instead of the box it found.

    It is a rectangle in the pixels of the full image the step reads, like the frame of a crop, and has an editor of its
    own, since the step that reads it places the box on a page of the book and a frame the user gave for another
    purpose, such as the place of a block on the page, is not a box of the content.

    :ivar left: Distance of the left edge from the left edge of the image.
    :ivar top: Distance of the top edge from the top edge of the image.
    :ivar width: Width in pixels.
    :ivar height: Height in pixels.
    """

    editor: ClassVar[EditorKind] = EditorKind.CONTENT_BOX


@frozen(kw_only=True)
class Quad:
    """A quadrilateral, such as a half of a spread or a skewed page.

    :ivar top_left: Corner at the top left of the area.
    :ivar top_right: Corner at the top right of the area.
    :ivar bottom_right: Corner at the bottom right of the area.
    :ivar bottom_left: Corner at the bottom left of the area.
    """

    editor: ClassVar[EditorKind] = EditorKind.QUAD
    CORNERS: ClassVar[tuple[str, ...]] = ('top_left', 'top_right', 'bottom_right', 'bottom_left')

    top_left: Point
    top_right: Point
    bottom_right: Point
    bottom_left: Point

    @classmethod
    def from_points(cls, points: Sequence[Point]) -> Self:
        """Build a quadrilateral from four points in the order of ``CORNERS``.

        :param points: Top left, top right, bottom right and bottom left corner.
        :type points: Sequence[Point]
        :returns: The quadrilateral.
        :rtype: Self
        """
        return cls(**dict(zip(cls.CORNERS, points, strict=True)))

    def points(self) -> tuple[Point, ...]:
        """Return the corners in the order of ``CORNERS``.

        :returns: Top left, top right, bottom right and bottom left corner.
        :rtype: tuple[Point, ...]
        """
        return (self.top_left, self.top_right, self.bottom_right, self.bottom_left)

    def to_data(self) -> dict[str, dict[str, float]]:
        """Return the quadrilateral as JSON data.

        :returns: Every corner by name, as the data of a point.
        :rtype: dict[str, dict[str, float]]
        """
        return {corner: getattr(self, corner).to_data() for corner in self.CORNERS}

    @classmethod
    def from_data(cls, data: Mapping[str, Mapping[str, float]]) -> Self:
        """Build a quadrilateral from the JSON data ``to_data`` wrote.

        :param data: Every corner by name, as the data of a point.
        :type data: Mapping[str, Mapping[str, float]]
        :returns: The quadrilateral.
        :rtype: Self
        """
        return cls(**{corner: Point(**data[corner]) for corner in cls.CORNERS})


def _check_rows(_instance: object, _attribute: object, rows: tuple[tuple[Point, ...], ...]) -> None:
    """Check that the rows of a mesh make a grid: at least two rows of the same number of at least two nodes.

    :param _instance: The mesh being built.
    :type _instance: object
    :param _attribute: The attribute being checked.
    :type _attribute: object
    :param rows: The rows of the mesh.
    :type rows: tuple[tuple[Point, ...], ...]
    :raises ValueError: If the rows do not make a grid.
    """
    if len(rows) < MESH_MIN_NODES or any(len(row) != len(rows[0]) or len(row) < MESH_MIN_NODES for row in rows):
        err_msg = f'A mesh has at least {MESH_MIN_NODES} rows of the same number of at least {MESH_MIN_NODES} nodes.'
        raise ValueError(err_msg)


@frozen(kw_only=True)
class Mesh:
    """The curves a page is dewarped along: a grid of nodes, each row of which lies on a line to be made straight.

    A row is a curve through its nodes from left to right, such as the first line of text of a page that is bent at the
    gutter. The step that reads the mesh makes every row a horizontal line at the height the row has at the middle of
    the page, and moves what lies between the rows along. Two rows, the top curve and the bottom curve, are the simple
    form of the editor, and more rows are the full grid.

    :ivar rows: The rows from the top of the page, each the nodes from the left, in the pixels of the image the step
                reads.
    """

    editor: ClassVar[EditorKind] = EditorKind.MESH

    rows: tuple[tuple[Point, ...], ...] = field(validator=_check_rows)

    def scaled(self, factor: float) -> Self:
        """Return the mesh in the pixels of an image resized by a factor.

        :param factor: Size of the new image over the size of the old one.
        :type factor: float
        :returns: The mesh with every coordinate multiplied by the factor.
        :rtype: Self
        """
        return type(self)(rows=tuple(tuple(p.scaled(factor) for p in row) for row in self.rows))

    def to_data(self) -> dict[str, list[list[dict[str, float]]]]:
        """Return the mesh as JSON data.

        :returns: The rows, each a list of the data of its nodes.
        :rtype: dict[str, list[list[dict[str, float]]]]
        """
        return {MESH_ROWS_KEY: [[node.to_data() for node in row] for row in self.rows]}

    @classmethod
    def from_data(cls, data: Mapping[str, Sequence[Sequence[Mapping[str, float]]]]) -> Self:
        """Build a mesh from the JSON data ``to_data`` wrote.

        :param data: The rows, each a list of the data of its nodes.
        :type data: Mapping[str, Sequence[Sequence[Mapping[str, float]]]]
        :returns: The mesh.
        :rtype: Self
        """
        return cls(rows=tuple(tuple(Point(**node) for node in row) for row in data[MESH_ROWS_KEY]))


@frozen(kw_only=True)
class Line:
    """A straight line through two points, such as the cut that splits a spread into two pages.

    :ivar start: First point of the line, near the top of the image for a cut.
    :ivar end: Second point of the line, near the bottom of the image for a cut.
    """

    editor: ClassVar[EditorKind] = EditorKind.LINE

    start: Point
    end: Point

    def to_data(self) -> dict[str, dict[str, float]]:
        """Return the line as JSON data.

        :returns: Both points by name.
        :rtype: dict[str, dict[str, float]]
        """
        return {'start': self.start.to_data(), 'end': self.end.to_data()}

    @classmethod
    def from_data(cls, data: Mapping[str, Mapping[str, float]]) -> Self:
        """Build a line from the JSON data ``to_data`` wrote.

        :param data: Both points by name.
        :type data: Mapping[str, Mapping[str, float]]
        :returns: The line.
        :rtype: Self
        """
        return cls(start=Point(**data['start']), end=Point(**data['end']))


@frozen(kw_only=True)
class Rotation:
    """A rotation by an angle the user gave instead of the one a plugin finds.

    :ivar degrees: Angle in degrees, counter-clockwise.
    """

    editor: ClassVar[EditorKind] = EditorKind.ROTATION

    degrees: float

    def to_data(self) -> dict[str, float]:
        """Return the rotation as JSON data.

        :returns: The angle by name.
        :rtype: dict[str, float]
        """
        return {'degrees': self.degrees}

    @classmethod
    def from_data(cls, data: Mapping[str, float]) -> Self:
        """Build a rotation from the JSON data ``to_data`` wrote.

        :param data: The angle by name.
        :type data: Mapping[str, float]
        :returns: The rotation.
        :rtype: Self
        """
        return cls(degrees=data['degrees'])


@frozen(kw_only=True)
class SplitChoice:
    """The decision of the user on how a scan is split: into one page or two, and where the cut runs.

    :ivar pages: 1 to keep the scan whole, 2 to cut it into the left page and the right page.
    :ivar line: The cut the user drew, for a scan of two pages, or None to cut where the gutter is found.
    """

    ONE_PAGE: ClassVar[int] = 1
    TWO_PAGES: ClassVar[int] = 2
    PAGES_KEY: ClassVar[str] = 'pages'
    LINE_KEY: ClassVar[str] = 'line'

    editor: ClassVar[EditorKind] = EditorKind.SPLIT

    pages: int = field(validator=validators.in_((ONE_PAGE, TWO_PAGES)))
    line: Line | None = None

    def __attrs_post_init__(self) -> None:
        """Check that a cut is given only for a scan of two pages.

        :raises ValueError: If a scan kept whole has a cut line.
        """
        if self.pages == self.ONE_PAGE and self.line is not None:
            err_msg = 'A scan kept as one page has no cut line.'
            raise ValueError(err_msg)

    def to_data(self) -> dict[str, Any]:
        """Return the choice as JSON data.

        :returns: The number of pages and the line by name, the line being None when none was drawn.
        :rtype: dict[str, Any]
        """
        return {self.PAGES_KEY: self.pages, self.LINE_KEY: None if self.line is None else self.line.to_data()}

    @classmethod
    def from_data(cls, data: Mapping[str, Any]) -> Self:
        """Build a choice from the JSON data ``to_data`` wrote.

        :param data: The number of pages and, if drawn, the line.
        :type data: Mapping[str, Any]
        :returns: The choice.
        :rtype: Self
        """
        line = data.get(cls.LINE_KEY)
        return cls(pages=data[cls.PAGES_KEY], line=None if line is None else Line.from_data(line))


@frozen(kw_only=True)
class Zone:
    """A polygon the user drew on a page, such as a picture the search of the pictures missed or took for text.

    A rectangle is a zone of four points.

    :ivar mode: Whether the zone adds a picture or removes one.
    :ivar points: The corners of the polygon in order, at least three.
    """

    MIN_POINTS: ClassVar[int] = 3
    MODE_KEY: ClassVar[str] = 'mode'
    POINTS_KEY: ClassVar[str] = 'points'

    mode: ZoneMode
    points: tuple[Point, ...]

    def __attrs_post_init__(self) -> None:
        """Check that the zone has an area to speak of.

        :raises ValueError: If the zone has fewer than three points.
        """
        if len(self.points) < self.MIN_POINTS:
            err_msg = f'A zone has at least {self.MIN_POINTS} points, not {len(self.points)}.'
            raise ValueError(err_msg)

    def scaled(self, factor: float) -> Self:
        """Return the zone in the pixels of an image resized by a factor.

        :param factor: Size of the new image over the size of the old one.
        :type factor: float
        :returns: The zone with every coordinate multiplied by the factor.
        :rtype: Self
        """
        return type(self)(mode=self.mode, points=tuple(p.scaled(factor) for p in self.points))

    def to_data(self) -> dict[str, Any]:
        """Return the zone as JSON data.

        :returns: The mode and the points.
        :rtype: dict[str, Any]
        """
        return {self.MODE_KEY: self.mode.value, self.POINTS_KEY: [point.to_data() for point in self.points]}

    @classmethod
    def from_data(cls, data: Mapping[str, Any]) -> Self:
        """Build a zone from the JSON data ``to_data`` wrote.

        :param data: The mode and the points.
        :type data: Mapping[str, Any]
        :returns: The zone.
        :rtype: Self
        """
        return cls(mode=ZoneMode(data[cls.MODE_KEY]), points=tuple(Point(**point) for point in data[cls.POINTS_KEY]))


@frozen(kw_only=True)
class LayoutRegion:
    """One manually classified frame in the reading order of a page.

    :ivar kind: What the person says the frame holds.
    :ivar rect: The frame, in the pixels of the image.
    :ivar source: The frame the step found before the person corrected it, which lets a rerun replace that detection
                  with the correction, or None for a block the person drew.
    """

    KIND_KEY: ClassVar[str] = 'kind'
    RECT_KEY: ClassVar[str] = 'rect'
    SOURCE_KEY: ClassVar[str] = 'source'

    kind: BlockKind = field(converter=BlockKind)
    rect: Rect
    source: Rect | None = None

    def to_data(self) -> dict[str, object]:
        """Write this block without assigning a machine confidence to a hand edit.

        :returns: The block kind and frame, and the frame the step found when there is one.
        :rtype: dict[str, object]
        """
        data: dict[str, object] = {self.KIND_KEY: self.kind.value, self.RECT_KEY: self.rect.to_data()}

        if self.source is not None:
            data[self.SOURCE_KEY] = self.source.to_data()

        return data

    @classmethod
    def from_data(cls, data: Mapping[str, Any]) -> Self:
        """Build a block from the JSON data ``to_data`` wrote.

        :param data: The kind and the frame.
        :type data: Mapping[str, Any]
        :returns: The block.
        :rtype: Self
        """
        source = data.get(cls.SOURCE_KEY)

        return cls(
            kind=data[cls.KIND_KEY],
            rect=Rect.from_data(data[cls.RECT_KEY]),
            source=None if source is None else Rect.from_data(source),
        )


@frozen(kw_only=True)
class Regions:
    """The picture zones the user added to the ones a step found, or removed from them, in the order they drew them.

    :ivar zones: The zones, each applied after the one before it.
    :ivar blocks: With ``refresh_blocks``, only the blocks the user pinned and corrected, which the step orders with
                  the blocks it finds again. Otherwise the blocks of the page in reading order as the user left them,
                  an empty tuple for a page they left with none, or None for a page whose blocks the step finds.
    :ivar refresh_blocks: Whether the step finds the other blocks of the page again on a rerun and keeps only the
                          ones the person corrected, which needs at least one of them.
    :ivar paper_marks: The protect and clean strokes of the paper tools in the order they were drawn, a later stroke
                       winning where it crosses an earlier one.
    """

    ZONES_KEY: ClassVar[str] = 'zones'
    BLOCKS_KEY: ClassVar[str] = 'blocks'
    REFRESH_BLOCKS_KEY: ClassVar[str] = 'refresh_blocks'
    MARKS_KEY: ClassVar[str] = 'paper_marks'

    editor: ClassVar[EditorKind] = EditorKind.REGIONS

    zones: tuple[Zone, ...] = ()
    blocks: tuple[LayoutRegion, ...] | None = None
    refresh_blocks: bool = field(default=False, validator=validators.instance_of(bool))
    paper_marks: tuple[PaperMark, ...] = ()

    def __attrs_post_init__(self) -> None:
        """Check that a page whose other blocks the step finds again keeps at least one corrected block.

        :raises ValueError: If ``refresh_blocks`` is set without a block.
        """
        if self.refresh_blocks and not self.blocks:
            raise ValueError(PINS_MISSING)

    @property
    def marks_the_picture(self) -> bool:
        """Whether the regions hold paper strokes, which belong to the picture of one page."""
        return bool(self.paper_marks)

    def scaled(self, factor: float) -> Self:
        """Return the zones in the pixels of an image resized by a factor.

        :param factor: Size of the new image over the size of the old one.
        :type factor: float
        :returns: The regions with every zone scaled.
        :rtype: Self
        """
        blocks = (
            None
            if self.blocks is None
            else tuple(
                LayoutRegion(
                    kind=b.kind, rect=b.rect.scaled(factor), source=b.source.scaled(factor) if b.source else None
                )
                for b in self.blocks
            )
        )
        return type(self)(
            zones=tuple(zone.scaled(factor) for zone in self.zones),
            blocks=blocks,
            refresh_blocks=self.refresh_blocks,
            paper_marks=tuple(mark.scaled(factor) for mark in self.paper_marks),
        )

    def to_data(self) -> dict[str, Any]:
        """Return the regions as JSON data.

        :returns: The zones as a list.
        :rtype: dict[str, Any]
        """
        data: dict[str, Any] = {self.ZONES_KEY: [zone.to_data() for zone in self.zones]}

        if self.paper_marks:
            data[self.MARKS_KEY] = [mark.to_data() for mark in self.paper_marks]

        # Preserve the serialized representation and edit hashes of picture-only corrections.
        if self.blocks is not None:
            # Only a page whose other blocks the step finds again keeps where each corrected block was found.
            blocks = self.blocks if self.refresh_blocks else tuple(evolve(b, source=None) for b in self.blocks)
            data[self.BLOCKS_KEY] = [block.to_data() for block in blocks]

            if self.refresh_blocks:
                data[self.REFRESH_BLOCKS_KEY] = True

        return data

    @classmethod
    def from_data(cls, data: Mapping[str, Any]) -> Self:
        """Build the regions from the JSON data ``to_data`` wrote.

        :param data: The zones as a list.
        :type data: Mapping[str, Any]
        :returns: The regions.
        :rtype: Self
        """
        blocks = None
        if cls.BLOCKS_KEY in data:
            blocks = tuple(LayoutRegion.from_data(block) for block in data[cls.BLOCKS_KEY])

        return cls(
            zones=tuple(Zone.from_data(zone) for zone in data[cls.ZONES_KEY]),
            blocks=blocks,
            refresh_blocks=data.get(cls.REFRESH_BLOCKS_KEY, False),
            paper_marks=tuple(PaperMark.from_data(mark) for mark in data.get(cls.MARKS_KEY, ())),
        )


@frozen(kw_only=True)
class Stroke:
    """One stroke of the brush of the eraser: a path of points and the radius it paints round them.

    :ivar radius: Radius of the brush in pixels.
    :ivar points: The path, at least one point, which a single click makes.
    """

    RADIUS_KEY: ClassVar[str] = 'radius'
    POINTS_KEY: ClassVar[str] = 'points'

    radius: float = field(validator=validators.gt(0))
    points: tuple[Point, ...] = field(validator=validators.min_len(1))

    def to_data(self) -> dict[str, Any]:
        """Return the stroke as JSON data.

        :returns: The radius and the points.
        :rtype: dict[str, Any]
        """
        return {self.RADIUS_KEY: self.radius, self.POINTS_KEY: [point.to_data() for point in self.points]}

    @classmethod
    def from_data(cls, data: Mapping[str, Any]) -> Self:
        """Build a stroke from the JSON data ``to_data`` wrote.

        :param data: The radius and the points.
        :type data: Mapping[str, Any]
        :returns: The stroke.
        :rtype: Self
        """
        return cls(radius=data[cls.RADIUS_KEY], points=tuple(Point(**point) for point in data[cls.POINTS_KEY]))

    def scaled(self, factor: float) -> Self:
        """Return the stroke in the pixels of an image resized by a factor.

        :param factor: Size of the new image over the size of the old one.
        :type factor: float
        :returns: The stroke with its path and radius multiplied by the factor.
        :rtype: Self
        """
        return evolve(self, points=tuple(p.scaled(factor) for p in self.points), radius=self.radius * factor)


@frozen(kw_only=True)
class PaperMark(Stroke):
    """A protect or clean stroke of the paper tools, in the pixels of the step input.

    :ivar mode: What the stroke does to the pixels under it.
    """

    MODE_KEY: ClassVar[str] = 'mode'

    mode: PaperAction

    @override
    def to_data(self) -> dict[str, Any]:
        """Serialize the brush together with its action.

        :returns: Edit fields in page pixels.
        :rtype: dict[str, Any]
        """
        return {**super().to_data(), self.MODE_KEY: self.mode.value}

    @classmethod
    @override
    def from_data(cls, data: Mapping[str, Any]) -> Self:
        """Read a labelled stroke.

        :param data: Stored mark.
        :type data: Mapping[str, Any]
        :returns: Restored action and geometry.
        :rtype: Self
        """
        stroke = Stroke.from_data(data)
        return cls(mode=PaperAction(data[cls.MODE_KEY]), points=stroke.points, radius=stroke.radius)


@frozen(kw_only=True)
class BrushStrokes:
    """What the user brushed over a page, kept beside the mask that was painted from it.

    The mask is what the eraser reads. The strokes are what the editor draws again when the page is opened, so the
    brush can go on from where it was left and the last stroke can be taken back.

    :ivar strokes: The strokes in the order they were made.
    """

    STROKES_KEY: ClassVar[str] = 'strokes'

    editor: ClassVar[EditorKind] = EditorKind.BRUSH_MASK

    strokes: tuple[Stroke, ...] = ()

    def to_data(self) -> dict[str, Any]:
        """Return the strokes as JSON data.

        :returns: The strokes as a list.
        :rtype: dict[str, Any]
        """
        return {self.STROKES_KEY: [stroke.to_data() for stroke in self.strokes]}

    @classmethod
    def from_data(cls, data: Mapping[str, Any]) -> Self:
        """Build the strokes from the JSON data ``to_data`` wrote.

        :param data: The strokes as a list.
        :type data: Mapping[str, Any]
        :returns: The strokes.
        :rtype: Self
        """
        return cls(strokes=tuple(Stroke.from_data(stroke) for stroke in data[cls.STROKES_KEY]))


@frozen(kw_only=True)
class LineCorrection:
    """The text a person gave one line of the text of a page in Proofreading.

    A rerun of Recognition may read the page into other lines, so a correction names the text it corrected and holds
    only while a line of the page still reads so. The number of the line chooses between lines that read the same.

    :ivar line: Number of the line in the text of the page, from 0, when the person corrected it.
    :ivar read: The text of the line as the person found it.
    :ivar text: The text the person gave the line, the same as ``read`` for a line they confirmed, or an empty string
                for a line that holds no text of the page, such as a stain read as letters.
    """

    LINE_KEY: ClassVar[str] = 'line'
    READ_KEY: ClassVar[str] = 'read'
    TEXT_KEY: ClassVar[str] = 'text'

    line: int = field(validator=[validators.instance_of(int), validators.ge(0)])
    read: str = field(validator=validators.and_(validators.instance_of(str), validators.min_len(1)))
    text: str = field(validator=validators.instance_of(str))

    def to_data(self) -> dict[str, Any]:
        """Return the correction as JSON data.

        :returns: The number of the line, the text read and the text given.
        :rtype: dict[str, Any]
        """
        return {self.LINE_KEY: self.line, self.READ_KEY: self.read, self.TEXT_KEY: self.text}

    @classmethod
    def from_data(cls, data: Mapping[str, Any]) -> Self:
        """Build a correction from the JSON data ``to_data`` wrote.

        :param data: The number of the line, the text read and the text given.
        :type data: Mapping[str, Any]
        :returns: The correction.
        :rtype: Self
        """
        return cls(line=data[cls.LINE_KEY], read=data[cls.READ_KEY], text=data[cls.TEXT_KEY])


@frozen(kw_only=True)
class TextCorrections:
    """The lines of the text of a page a person corrected or confirmed in Proofreading.

    A correction finds its line by the text the line was read as and then by the nearest place, and corrections of
    lines that read the same take them in the order of their lines, so after the page was read again with a line more
    or less each still finds its own line.

    :ivar corrections: The corrections, in the order the person made them.
    """

    CORRECTIONS_KEY: ClassVar[str] = 'corrections'

    editor: ClassVar[EditorKind] = EditorKind.PROOF

    corrections: tuple[LineCorrection, ...] = ()

    def to_data(self) -> dict[str, Any]:
        """Return the corrections as JSON data.

        :returns: The corrections as a list.
        :rtype: dict[str, Any]
        """
        return {self.CORRECTIONS_KEY: [correction.to_data() for correction in self.corrections]}

    @classmethod
    def from_data(cls, data: Mapping[str, Any]) -> Self:
        """Build the corrections from the JSON data ``to_data`` wrote.

        :param data: The corrections as a list.
        :type data: Mapping[str, Any]
        :returns: The corrections.
        :rtype: Self
        """
        return cls(corrections=tuple(LineCorrection.from_data(item) for item in data[cls.CORRECTIONS_KEY]))


type EditGeometry = Rect | Quad | Line | Rotation | SplitChoice | Mesh | Regions | BrushStrokes | TextCorrections

# The shape each editor draws, which a stored edit is rebuilt by
EDIT_SHAPES: Mapping[
    EditorKind, type[Rect | Quad | Line | Rotation | SplitChoice | Mesh | Regions | BrushStrokes | TextCorrections]
] = {
    EditorKind.RECT: Rect,
    EditorKind.QUAD: Quad,
    EditorKind.LINE: Line,
    EditorKind.ROTATION: Rotation,
    EditorKind.SPLIT: SplitChoice,
    EditorKind.MESH: Mesh,
    EditorKind.REGIONS: Regions,
    EditorKind.BRUSH_MASK: BrushStrokes,
    EditorKind.CONTENT_BOX: ContentBox,
    EditorKind.PROOF: TextCorrections,
}


def geometry_from_data(kind: EditorKind, data: Mapping[str, Any]) -> EditGeometry:
    """Rebuild the shape of an edit from the JSON data its ``to_data`` wrote.

    :param kind: Editor that drew the shape.
    :type kind: EditorKind
    :param data: The data of the shape.
    :type data: Mapping[str, Any]
    :returns: The shape.
    :rtype: EditGeometry
    :raises ValueError: If the editor draws no shape, such as the mesh editor, whose shape comes with a later step.
    """
    if (shape := EDIT_SHAPES.get(kind)) is None:
        err_msg = f'The {kind.label.lower()} editor draws no geometry.'
        raise ValueError(err_msg)
    return shape.from_data(data)


@frozen(kw_only=True)
class Transform:
    """The transform of coordinates a processing step applies from its input image to its output image.

    The chain of transforms from a scan to any page version maps coordinates of the version back to the scan. A crop and
    a perspective correction name the quadrilateral of the input they take, a rotation its angle, and a dewarping the
    key of its stored mesh, and the placing of a block of text on a page only the matrix of its scaling and shift. Every
    kind but the identity and the mesh also carries the ``matrix`` that maps a point of the input to the output, nine
    numbers of a 3 by 3 matrix in rows, which the plugin of the step computes.

    :ivar kind: Kind of the transform.
    :ivar quad: Area of the input that becomes the output, for a crop or a perspective correction.
    :ivar angle: Angle of a rotation in degrees, counter-clockwise.
    :ivar mesh_key: Storage key of the mesh a dewarping follows.
    :ivar matrix: Matrix of homogeneous coordinates from the input to the output, row by row.
    """

    ARGUMENTS: ClassVar[Mapping[TransformKind, frozenset[str]]] = {
        TransformKind.IDENTITY: frozenset(),
        TransformKind.CROP: frozenset({'quad', 'matrix'}),
        TransformKind.ROTATE: frozenset({'angle', 'matrix'}),
        TransformKind.PERSPECTIVE: frozenset({'quad', 'matrix'}),
        TransformKind.SCALE: frozenset({'matrix'}),
        TransformKind.MESH: frozenset({'mesh_key'}),
        TransformKind.PLACE: frozenset({'matrix'}),
    }

    kind: TransformKind = TransformKind.IDENTITY
    quad: Quad | None = None
    angle: float | None = None
    mesh_key: StorageKey | None = None
    matrix: tuple[float, ...] | None = None

    def __attrs_post_init__(self) -> None:
        """Check that exactly the arguments of the kind are given, and that a matrix has an inverse.

        :raises ValueError: If an argument of the kind is missing or an argument of another kind is given, or the matrix
                            does not have nine numbers or has no inverse.
        """
        every_argument = frozenset[str]().union(*self.ARGUMENTS.values())
        given = {name for name in every_argument if getattr(self, name) is not None}
        if given != (expected := self.ARGUMENTS[self.kind]):
            err_msg = f'A {self.kind} transform takes {sorted(expected) or "no arguments"}, not {sorted(given)}.'
            raise ValueError(err_msg)
        if self.matrix is not None and (
            len(self.matrix) != MATRIX_SIZE or abs(self._determinant(self.matrix)) < SINGULAR_LIMIT
        ):
            err_msg = f'A transform matrix has nine numbers and an inverse, not {self.matrix}.'
            raise ValueError(err_msg)

    def to_output(self, point: Point) -> Point:
        """Return where a point of the input image lies in the output image.

        :param point: Point of the input image.
        :type point: Point
        :returns: The point of the output image.
        :rtype: Point
        :raises UnsupportedTransformError: If the transform is a mesh, which no matrix describes.
        """
        return self._apply(self._matrix(), point)

    def to_input(self, point: Point) -> Point:
        """Return where a point of the output image lies in the input image.

        :param point: Point of the output image.
        :type point: Point
        :returns: The point of the input image.
        :rtype: Point
        :raises UnsupportedTransformError: If the transform is a mesh, which no matrix describes.
        """
        return self._apply(self._inverse(), point)

    def _matrix(self) -> tuple[float, ...]:
        """Return the matrix of the transform, the identity matrix for the identity.

        :returns: Nine numbers of a 3 by 3 matrix in rows.
        :rtype: tuple[float, ...]
        :raises UnsupportedTransformError: If the transform is a mesh.
        """
        if self.kind is TransformKind.MESH:
            err_msg = f'Points cannot be mapped through the mesh {self.mesh_key} yet.'
            raise UnsupportedTransformError(err_msg)
        return (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0) if self.matrix is None else self.matrix

    @staticmethod
    def _determinant(matrix: tuple[float, ...]) -> float:
        """Return the determinant of a matrix.

        :param matrix: Nine numbers of a 3 by 3 matrix in rows.
        :type matrix: tuple[float, ...]
        :returns: The determinant, which is zero for a matrix with no inverse.
        :rtype: float
        """
        a, b, c, d, e, f, g, h, i = matrix
        return a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g)

    def _inverse(self) -> tuple[float, ...]:
        """Return the inverse of the matrix, by its adjugate.

        :returns: Nine numbers of the inverse in rows.
        :rtype: tuple[float, ...]
        :raises UnsupportedTransformError: If the transform is a mesh.
        """
        matrix = self._matrix()
        a, b, c, d, e, f, g, h, i = matrix
        det = self._determinant(matrix)
        return (
            (e * i - f * h) / det,
            (c * h - b * i) / det,
            (b * f - c * e) / det,
            (f * g - d * i) / det,
            (a * i - c * g) / det,
            (c * d - a * f) / det,
            (d * h - e * g) / det,
            (b * g - a * h) / det,
            (a * e - b * d) / det,
        )

    @staticmethod
    def _apply(matrix: tuple[float, ...], point: Point) -> Point:
        """Apply a matrix of homogeneous coordinates to a point.

        :param matrix: Nine numbers of a 3 by 3 matrix in rows.
        :type matrix: tuple[float, ...]
        :param point: Point to move.
        :type point: Point
        :returns: The moved point, divided by its homogeneous coordinate.
        :rtype: Point
        """
        a, b, c, d, e, f, g, h, i = matrix
        scale = g * point.x + h * point.y + i
        return Point(x=(a * point.x + b * point.y + c) / scale, y=(d * point.x + e * point.y + f) / scale)
