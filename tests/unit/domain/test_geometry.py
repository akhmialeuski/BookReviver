"""Tests for the edit shapes and the transform of coordinates."""

import math
from typing import Any

import pytest
from attrs import evolve
from delayed_assert import assert_expectations, expect

from bookreviver.domain.errors import UnsupportedTransformError
from bookreviver.domain.geometry import (
    PINS_MISSING,
    BrushStrokes,
    EditorKind,
    LayoutRegion,
    Line,
    Mesh,
    PaperAction,
    PaperMark,
    Point,
    Quad,
    Rect,
    Regions,
    Rotation,
    SplitChoice,
    Stroke,
    Transform,
    TransformKind,
    Zone,
    ZoneMode,
    geometry_from_data,
)
from bookreviver.domain.ids import StorageKey
from bookreviver.domain.layout import BlockKind
from bookreviver.domain.page_steps import PageEdit

# The left half of a spread 2200 px wide and 1561 px high
QUAD: Quad = Quad(
    top_left=Point(x=0, y=0),
    top_right=Point(x=1100, y=0),
    bottom_right=Point(x=1100, y=1561),
    bottom_left=Point(x=0, y=1561),
)
IDENTITY_MATRIX: tuple[float, ...] = (1, 0, 0, 0, 1, 0, 0, 0, 1)
# A zone that adds a picture and one that removes it, drawn as triangles
ZONE_ADD: Zone = Zone(mode=ZoneMode.ADD, points=(Point(x=0, y=0), Point(x=100, y=0), Point(x=100, y=100)))
# A stroke of the brush of the eraser: a radius and a short path
STROKE: Stroke = Stroke(radius=12.5, points=(Point(x=1, y=2), Point(x=30, y=40)))
ZONE_REMOVE: Zone = Zone(mode=ZoneMode.REMOVE, points=(Point(x=10, y=10), Point(x=20, y=10), Point(x=20, y=20)))
# A block the person moved from where the step found it, which keeps the frame it was found at
PIN: LayoutRegion = LayoutRegion(
    kind=BlockKind.TEXT,
    rect=Rect(left=16, top=20, width=160, height=60),
    source=Rect(left=16, top=20, width=160, height=40),
)
# Doubling the size, as a page is made at twice its resolution
DOUBLING: tuple[float, ...] = (2, 0, 0, 0, 2, 0, 0, 0, 1)
# A paper stroke that cleans a stain, as the paper tools of Background draw it on the full page
PAPER: Regions = Regions(
    paper_marks=(PaperMark(mode=PaperAction.CLEAN, points=(Point(x=40, y=60), Point(x=80, y=60)), radius=8),)
)
# The right half of the spread starts 1100 px from the left edge
RIGHT_HALF: tuple[float, ...] = (1, 0, -1100, 0, 1, 0, 0, 0, 1)
# A rotation by 30 degrees counter-clockwise about the origin of a canvas, then a shift of the canvas
ANGLE: float = 30.0
# The top curve and the bottom curve of a page, each of three nodes
CURVES: Mesh = Mesh(
    rows=(
        (Point(x=0, y=100), Point(x=500, y=120), Point(x=1000, y=160)),
        (Point(x=0, y=900), Point(x=500, y=930), Point(x=1000, y=980)),
    )
)


def rotation_matrix(degrees: float, *, shift_x: float = 0.0, shift_y: float = 0.0) -> tuple[float, ...]:
    """Build the matrix of a counter-clockwise rotation in image coordinates, whose y axis points down.

    :param degrees: Angle of the rotation.
    :type degrees: float
    :param shift_x: Shift of the canvas to the right after the rotation.
    :type shift_x: float
    :param shift_y: Shift of the canvas down after the rotation.
    :type shift_y: float
    :returns: Nine numbers of the matrix in rows.
    :rtype: tuple[float, ...]
    """
    cos, sin = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    return (cos, sin, shift_x, -sin, cos, shift_y, 0, 0, 1)


class TestTransform:
    """Tests for the arguments a Transform takes by its kind, and for the mapping of points."""

    @pytest.mark.parametrize(
        'arguments',
        [
            {},
            {'kind': TransformKind.CROP, 'quad': QUAD, 'matrix': RIGHT_HALF},
            {'kind': TransformKind.PERSPECTIVE, 'quad': QUAD, 'matrix': IDENTITY_MATRIX},
            {'kind': TransformKind.ROTATE, 'angle': 0.8, 'matrix': rotation_matrix(0.8)},
            {'kind': TransformKind.SCALE, 'matrix': DOUBLING},
            {'kind': TransformKind.MESH, 'mesh_key': StorageKey('assets/pages/1/mesh.json')},
        ],
        ids=['identity', 'crop', 'perspective', 'rotate', 'scale', 'mesh'],
    )
    def test_kind_with_its_arguments_is_accepted(self, arguments: dict[str, Any]) -> None:
        """Verify every kind is built from exactly its own arguments, the identity from none.

        :param arguments: Keyword arguments of the transform.
        :type arguments: dict[str, Any]
        """
        assert Transform(**arguments).kind == arguments.get('kind', TransformKind.IDENTITY)

    @pytest.mark.parametrize(
        'arguments',
        [
            {'kind': TransformKind.CROP},
            {'kind': TransformKind.CROP, 'quad': QUAD},
            {'kind': TransformKind.ROTATE, 'quad': QUAD, 'matrix': IDENTITY_MATRIX},
            {'kind': TransformKind.IDENTITY, 'angle': 1.0},
            {'kind': TransformKind.CROP, 'quad': QUAD, 'matrix': IDENTITY_MATRIX, 'angle': 1.0},
        ],
        ids=['missing-arguments', 'missing-matrix', 'argument-of-another-kind', 'identity-with-argument', 'extra'],
    )
    def test_kind_without_exactly_its_arguments_is_rejected(self, arguments: dict[str, Any]) -> None:
        """Reject a transform missing its arguments or carrying one of another kind, which no step could apply.

        :param arguments: Keyword arguments of the transform.
        :type arguments: dict[str, Any]
        """
        with pytest.raises(ValueError, match='transform takes'):
            Transform(**arguments)

    @pytest.mark.parametrize('matrix', [(1, 0, 0, 0, 1), (0, 0, 0, 0, 0, 0, 0, 0, 1)], ids=['short', 'singular'])
    def test_matrix_without_nine_numbers_or_an_inverse_is_rejected(self, matrix: tuple[float, ...]) -> None:
        """Reject a matrix that cannot map points both ways.

        :param matrix: Numbers of the matrix under test.
        :type matrix: tuple[float, ...]
        """
        with pytest.raises(ValueError, match='nine numbers and an inverse'):
            Transform(kind=TransformKind.CROP, quad=QUAD, matrix=matrix)

    def test_crop_maps_a_point_of_the_output_back_into_the_input(self) -> None:
        """Verify the right half of a spread, which starts at x 1100, maps its own x 0 back to x 1100."""
        crop = Transform(kind=TransformKind.CROP, quad=QUAD, matrix=RIGHT_HALF)
        assert crop.to_input(Point(x=10, y=20)) == Point(x=1110, y=20)

    def test_scale_maps_a_point_of_the_input_to_twice_the_distance(self) -> None:
        """Verify a page made at twice its resolution puts a point at twice its distance from the corner."""
        scale = Transform(kind=TransformKind.SCALE, matrix=DOUBLING)
        assert scale.to_output(Point(x=10, y=20)) == Point(x=20, y=40)

    def test_rotation_maps_a_point_there_and_back_to_the_same_point(self) -> None:
        """Verify to_input undoes to_output, so the chain of transforms leads a point back to its scan."""
        rotate = Transform(
            kind=TransformKind.ROTATE, angle=ANGLE, matrix=rotation_matrix(ANGLE, shift_x=300, shift_y=40)
        )
        back = rotate.to_input(rotate.to_output(Point(x=123.5, y=987.25)))
        assert (round(back.x, 6), round(back.y, 6)) == (123.5, 987.25)

    def test_identity_leaves_a_point_where_it_is(self) -> None:
        """Verify the identity transform needs no matrix."""
        assert Transform().to_input(Point(x=3, y=4)) == Point(x=3, y=4)

    def test_mesh_refuses_to_map_a_point(self) -> None:
        """Reject mapping through a mesh, which no matrix describes."""
        mesh = Transform(kind=TransformKind.MESH, mesh_key=StorageKey('assets/pages/1/mesh.json'))
        with pytest.raises(UnsupportedTransformError, match='mesh'):
            mesh.to_input(Point(x=0, y=0))


class TestGeometryFromData:
    """Tests for the data of an edit shape."""

    @pytest.mark.parametrize(
        'shape',
        [
            Rect(left=1, top=2, width=30, height=40),
            QUAD,
            Line(start=Point(x=1100, y=0), end=Point(x=1104.5, y=1561)),
            Rotation(degrees=-0.7),
            SplitChoice(pages=SplitChoice.ONE_PAGE),
            SplitChoice(pages=SplitChoice.TWO_PAGES),
            SplitChoice(pages=SplitChoice.TWO_PAGES, line=Line(start=Point(x=1100, y=0), end=Point(x=1090, y=1561))),
            CURVES,
            Regions(),
            Regions(zones=(ZONE_ADD, ZONE_REMOVE)),
            Regions(blocks=(PIN,), refresh_blocks=True),
            PAPER,
            BrushStrokes(),
            BrushStrokes(strokes=(STROKE, Stroke(radius=2, points=(Point(x=5, y=5),)))),
        ],
        ids=[
            'rect',
            'quad',
            'line',
            'rotation',
            'one-page',
            'two-pages',
            'two-pages-with-line',
            'mesh',
            'no-zones',
            'zones',
            'pinned-blocks',
            'paper-strokes',
            'no-strokes',
            'strokes',
        ],
    )
    def test_shape_survives_a_round_trip_through_its_data(
        self, shape: Rect | Quad | Line | Rotation | SplitChoice | Mesh | Regions | BrushStrokes
    ) -> None:
        """Verify the data of a shape rebuilds an equal shape, which is what the database stores.

        :param shape: Shape under test.
        :type shape: Rect | Quad | Line | Rotation | SplitChoice | Mesh | Regions | BrushStrokes
        """
        assert geometry_from_data(shape.editor, shape.to_data()) == shape

    @pytest.mark.parametrize(
        'data',
        [{'zones': [], 'refresh_blocks': True}, {'zones': [], 'blocks': [], 'refresh_blocks': True}],
        ids=['flag-without-blocks', 'flag-with-no-pin'],
    )
    def test_regions_that_refresh_blocks_without_a_pin_are_rejected(self, data: dict[str, Any]) -> None:
        """Reject the flag that keeps the corrected blocks when there is none to keep, which no editor sends.

        :param data: The data of the regions under test.
        :type data: dict[str, Any]
        """
        with pytest.raises(ValueError, match=PINS_MISSING):
            geometry_from_data(EditorKind.REGIONS, data)


class TestMesh:
    """Tests for the mesh of curves a dewarping follows."""

    def test_the_mesh_is_drawn_by_the_mesh_editor(self) -> None:
        """Verify the mesh names the editor that the processor ``geometry.dewarp`` offers."""
        assert CURVES.editor is EditorKind.MESH

    def test_the_data_of_a_mesh_are_its_rows_of_nodes(self) -> None:
        """Verify the JSON of a mesh is a list of rows, each a list of the nodes by name."""
        assert CURVES.to_data() == {
            'rows': [
                [{'x': 0.0, 'y': 100.0}, {'x': 500.0, 'y': 120.0}, {'x': 1000.0, 'y': 160.0}],
                [{'x': 0.0, 'y': 900.0}, {'x': 500.0, 'y': 930.0}, {'x': 1000.0, 'y': 980.0}],
            ]
        }

    def test_a_mesh_in_the_pixels_of_a_smaller_image_is_scaled(self) -> None:
        """Verify scaling a mesh multiplies every coordinate, as it does for a preview at half the size."""
        half = CURVES.scaled(0.5)
        assert (half.rows[0][1], half.rows[1][2]) == (Point(x=250.0, y=60.0), Point(x=500.0, y=490.0))

    @pytest.mark.parametrize(
        'rows',
        [
            (),
            ((Point(x=0, y=0), Point(x=1, y=0)),),
            ((Point(x=0, y=0), Point(x=1, y=0)), (Point(x=0, y=1),)),
            ((Point(x=0, y=0),), (Point(x=0, y=1),)),
        ],
        ids=['no-rows', 'one-row', 'rows-of-different-lengths', 'rows-of-one-node'],
    )
    def test_rows_that_do_not_make_a_grid_are_rejected(self, rows: tuple[tuple[Point, ...], ...]) -> None:
        """Reject a mesh with fewer than two rows, rows of different lengths, and rows of fewer than two nodes.

        :param rows: The rows under test.
        :type rows: tuple[tuple[Point, ...], ...]
        """
        with pytest.raises(ValueError, match='at least 2 rows'):
            Mesh(rows=rows)

    def test_the_hash_of_the_edit_follows_the_nodes(self) -> None:
        """Verify a moved node is another edit, so the page versions that read it differ."""
        moved = Mesh(rows=(CURVES.rows[0], (*CURVES.rows[1][:-1], Point(x=1000.0, y=990.0))))
        assert PageEdit.hash_of(CURVES, None) != PageEdit.hash_of(moved, None)


class TestBrushStrokes:
    """Tests for the strokes of the brush editor."""

    def test_the_strokes_are_drawn_by_the_brush_editor(self) -> None:
        """Verify the editor the shape belongs to, which the edit of the page is checked against."""
        assert BrushStrokes.editor is EditorKind.BRUSH_MASK

    @pytest.mark.parametrize('arguments', [{'radius': 0, 'points': (Point(x=1, y=1),)}, {'radius': 3, 'points': ()}])
    def test_a_stroke_without_a_radius_or_a_point_is_rejected(self, arguments: dict[str, Any]) -> None:
        """Reject a stroke that paints nothing.

        :param arguments: Keyword arguments of the stroke.
        :type arguments: dict[str, Any]
        """
        with pytest.raises(ValueError, match=r'radius|points'):
            Stroke(**arguments)

    def test_the_hash_of_the_edit_follows_the_strokes_and_the_mask(self) -> None:
        """Verify a changed stroke or a changed mask gives a changed hash, so the page versions that read it differ."""
        none, one = BrushStrokes(), BrushStrokes(strokes=(STROKE,))
        expect(PageEdit.hash_of(none, 'a') != PageEdit.hash_of(one, 'a'))
        expect(PageEdit.hash_of(one, 'a') != PageEdit.hash_of(one, 'b'))
        assert_expectations()


class TestRegions:
    """Tests for the picture zones of the regions editor."""

    def test_the_regions_are_drawn_by_the_regions_editor(self) -> None:
        """Verify the editor the shape belongs to, which the edit of the page is checked against."""
        assert Regions.editor is EditorKind.REGIONS

    def test_a_zone_of_fewer_than_three_points_is_rejected(self) -> None:
        """Reject a zone that has no area, which no polygon fills."""
        with pytest.raises(ValueError, match='at least 3 points'):
            Zone(mode=ZoneMode.ADD, points=(Point(x=0, y=0), Point(x=1, y=1)))

    def test_scaling_the_regions_scales_every_point_of_every_zone(self) -> None:
        """Verify an edit drawn on the full page is brought down to the pixels of a preview."""
        half = Regions(zones=(ZONE_ADD,)).scaled(0.5)
        assert [point.x for point in half.zones[0].points] == [0.0, 50.0, 50.0]

    @pytest.mark.parametrize(
        ('refresh_blocks', 'source'),
        [(True, PIN.source), (False, None)],
        ids=['pinned-keeps-the-found-frame', 'fixed-order-drops-it'],
    )
    def test_the_found_frame_is_stored_only_for_a_pinned_block(
        self, source: Rect | None, *, refresh_blocks: bool
    ) -> None:
        """Verify only a page whose other blocks the step finds again keeps where each corrected block was found.

        :param source: The found frame expected after a round trip through the data.
        :type source: Rect | None
        :param refresh_blocks: Whether the step finds the other blocks again.
        :type refresh_blocks: bool
        """
        regions = Regions(blocks=(PIN,), refresh_blocks=refresh_blocks)

        stored = Regions.from_data(regions.to_data())

        assert stored.blocks == (evolve(PIN, source=source),)

    def test_scaling_the_regions_scales_both_frames_of_a_pin_and_keeps_the_flag(self) -> None:
        """Verify a pinned block brought down to a preview keeps its corrected and its found frame."""
        half = Regions(blocks=(PIN,), refresh_blocks=True).scaled(0.5)

        assert half == Regions(
            blocks=(
                LayoutRegion(
                    kind=BlockKind.TEXT,
                    rect=Rect(left=8, top=10, width=80, height=30),
                    source=Rect(left=8, top=10, width=80, height=20),
                ),
            ),
            refresh_blocks=True,
        )

    def test_scaling_the_regions_scales_every_paper_stroke_with_its_radius(self) -> None:
        """Verify a paper stroke drawn on the full page is brought down to the pixels of a preview, radius included."""
        half = PAPER.scaled(0.5)

        assert half == Regions(
            paper_marks=(PaperMark(mode=PaperAction.CLEAN, points=(Point(x=20, y=30), Point(x=40, y=30)), radius=4),)
        )

    def test_a_paper_stroke_with_an_unknown_action_is_rejected(self) -> None:
        """Reject a brush action no editor sends, which the edit form turns into a refusal."""
        data = {'zones': [], 'paper_marks': [{'radius': 1, 'points': [{'x': 0, 'y': 0}], 'mode': 'unknown'}]}

        with pytest.raises(ValueError, match="'unknown'"):
            geometry_from_data(EditorKind.REGIONS, data)

    @pytest.mark.parametrize(('regions', 'marks'), [(PAPER, True), (Regions(zones=(ZONE_ADD,)), False)])
    def test_only_paper_strokes_mark_the_picture_of_the_page(self, regions: Regions, *, marks: bool) -> None:
        """Verify the regions that hold paper strokes say so, which keeps a carry-over from taking them.

        :param regions: The regions under test.
        :type regions: Regions
        :param marks: Whether they belong to the picture of one page.
        :type marks: bool
        """
        assert regions.marks_the_picture is marks

    def test_a_flag_that_is_not_a_bool_is_rejected(self) -> None:
        """Reject a truthy value in place of the flag, which the stored data would not match."""
        flag: Any = 'yes'

        with pytest.raises(TypeError, match='refresh_blocks'):
            Regions(blocks=(PIN,), refresh_blocks=flag)

    def test_the_hash_of_the_edit_follows_the_zones(self) -> None:
        """Verify a changed zone gives a changed hash, so the page versions that read it differ."""
        one, two = (PageEdit.hash_of(Regions(zones=zones), None) for zones in ((ZONE_ADD,), (ZONE_REMOVE,)))
        assert one != two


class TestSplitChoice:
    """Tests for the choice of one page or two."""

    def test_the_choice_is_drawn_by_the_split_editor(self) -> None:
        """Verify the choice names the editor that the processor ``split.auto`` offers."""
        assert SplitChoice(pages=SplitChoice.ONE_PAGE).editor is EditorKind.SPLIT

    @pytest.mark.parametrize('pages', [0, 3, -1])
    def test_a_number_of_pages_other_than_one_or_two_is_rejected(self, pages: int) -> None:
        """Reject a scan that is split into no page or into more than two.

        :param pages: The number of pages under test.
        :type pages: int
        """
        with pytest.raises(ValueError, match='must be in'):
            SplitChoice(pages=pages)

    def test_a_scan_kept_whole_has_no_cut_line(self) -> None:
        """Reject a cut line given for a scan that stays one page."""
        with pytest.raises(ValueError, match='no cut line'):
            SplitChoice(pages=SplitChoice.ONE_PAGE, line=Line(start=Point(x=1, y=0), end=Point(x=1, y=9)))

    def test_the_hash_of_the_edit_follows_the_choice(self) -> None:
        """Verify one page and two pages are different edits, so the page versions that read them differ."""
        one, two = (PageEdit.hash_of(SplitChoice(pages=pages), None) for pages in (1, 2))
        assert one != two

    @pytest.mark.parametrize('kind', [EditorKind.NONE])
    def test_editor_that_draws_no_shape_is_rejected(self, kind: EditorKind) -> None:
        """Reject an editor that stores a mask or no edit, or whose shape comes with a later step.

        :param kind: Editor without a shape.
        :type kind: EditorKind
        """
        with pytest.raises(ValueError, match='draws no geometry'):
            geometry_from_data(kind, {})


class TestRectPixelBounds:
    """Tests for Rect.pixel_bounds."""

    def test_pixel_bounds_cover_intersecting_cells_only(self) -> None:
        """Include subpixel slivers and clip at both edges without inventing pixels."""
        assert Rect(left=1.75, top=-2, width=0.5, height=3).pixel_bounds(3, 2) == (1, 0, 3, 1)
        assert Rect(left=-5, top=2, width=4, height=1).pixel_bounds(3, 2) == (0, 2, 0, 2)
        assert Rect(left=3, top=0, width=1, height=4).pixel_bounds(3, 2) == (3, 0, 3, 2)


class TestRectSharedArea:
    """Tests for Rect.shared_area and Rect.area."""

    @pytest.mark.parametrize(
        ('other', 'shared'),
        [
            (Rect(left=0, top=0, width=10, height=10), 100.0),
            (Rect(left=5, top=5, width=10, height=10), 25.0),
            (Rect(left=10, top=0, width=10, height=10), 0.0),
            (Rect(left=30, top=30, width=5, height=5), 0.0),
        ],
    )
    def test_the_shared_area_is_the_area_both_rectangles_cover(self, other: Rect, shared: float) -> None:
        """Verify rectangles that overlap share the area of the overlap, and ones that touch or part share none.

        :param other: The other rectangle.
        :type other: Rect
        :param shared: The area they share.
        :type shared: float
        """
        square = Rect(left=0, top=0, width=10, height=10)
        assert (square.shared_area(other), other.shared_area(square), square.area) == (shared, shared, 100.0)


class TestRectEnclosing:
    """Tests for Rect.enclosing."""

    def test_the_enclosing_rectangle_holds_every_rectangle(self) -> None:
        """Verify the frame of two rectangles that do not meet runs from the first edge to the last."""
        first = Rect(left=10, top=20, width=5, height=5)
        second = Rect(left=30, top=5, width=10, height=8)

        assert Rect.enclosing([first, second]) == Rect(left=10, top=5, width=30, height=20)


class TestRectRelations:
    """Tests for Rect.holds and Rect.union_share."""

    def test_a_rectangle_holds_one_inside_it_with_edges_on_its_edges(self) -> None:
        """Hold a rectangle that touches the edges from inside, and not one that crosses an edge."""
        outer = Rect(left=10, top=20, width=100, height=50)

        expect(outer.holds(Rect(left=10, top=20, width=100, height=50)))
        expect(outer.holds(Rect(left=30, top=30, width=80, height=40)))

        expect(not outer.holds(Rect(left=30, top=30, width=81, height=40)))
        expect(not outer.holds(Rect(left=9, top=30, width=20, height=20)))
        expect(not outer.holds(Rect(left=30, top=19, width=20, height=20)))
        expect(not outer.holds(Rect(left=30, top=30, width=20, height=41)))
        assert_expectations()

    def test_the_union_share_is_the_intersection_over_the_union(self) -> None:
        """Give one for equal rectangles, zero for apart ones and the ratio of the areas in between."""
        rect = Rect(left=0, top=0, width=10, height=10)

        expect(rect.union_share(rect) == 1)
        expect(rect.union_share(Rect(left=20, top=0, width=10, height=10)) == 0)
        expect(rect.union_share(Rect(left=5, top=0, width=10, height=10)) == pytest.approx(50 / 150))
        assert_expectations()
