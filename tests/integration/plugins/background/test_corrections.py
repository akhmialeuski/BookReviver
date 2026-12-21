"""Paper correction from a measured scan through mixed-mode binarization."""

from math import nan
from pathlib import Path

import numpy as np
import pytest
from attrs import evolve
from PIL import Image

from bookreviver.domain.errors import ConflictError
from bookreviver.domain.geometry import PaperAction, PaperMark, Point, Rect, Regions
from bookreviver.domain.step_settings import BinarizationMethod, OutputMode
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.background.paper import Paper
from bookreviver.plugins.cleanup.binarize import Binarize
from bookreviver.plugins.kit.cv_image import BLACK, WHITE
from bookreviver.plugins.kit.pictures import PictureZones
from bookreviver.ports.processing import FULL_SCALE
from tests.harness.images.runner import run_on

WIDTH, HEIGHT = 400, 560
PREVIEW = 0.5
PAPER = (241, 229, 198)
STAMP = (172, 34, 70)
FRAME = Rect(left=60, top=70, width=280, height=400)
GUTTER = Rect(left=0, top=0, width=FRAME.left, height=HEIGHT)
STROKE = Rect(left=90, top=130, width=120, height=6)
SEAL = Rect(left=18, top=230, width=28, height=18)
DIRT = Rect(left=220, top=300, width=60, height=10)
PICK = Point(x=100, y=90)
SEAL_MIDDLE = Point(x=32, y=238)
DIRT_MIDDLE = Point(x=250, y=304)
RADIUS = 24
KEEP = PaperMark(mode=PaperAction.PROTECT, points=(SEAL_MIDDLE,), radius=RADIUS)
CLEAN = PaperMark(mode=PaperAction.CLEAN, points=(Point(x=220, y=304), Point(x=280, y=304)), radius=RADIUS)
EDIT = Regions(paper_point=PICK, paper_marks=(KEEP, CLEAN))
EDGE_WIDTH = 380
INK = Rect(left=340, top=296, width=EDGE_WIDTH - 340, height=16)
PAST_EDGE = PaperMark(mode=PaperAction.CLEAN, points=(Point(x=300, y=304), Point(x=395, y=304)), radius=RADIUS)
BINARY = {'method': BinarizationMethod.SAUVOLA, 'mode': OutputMode.MIXED, 'smooth': False, 'original_pictures': True}


@pytest.mark.parametrize('scale', [FULL_SCALE, PREVIEW])
def test_paper_and_ink(tmp_path: Path, scale: float) -> None:
    """A dark gutter, red stamp, line of ink and dark stain occupy known pixels.

    :param tmp_path: Working directory.
    :type tmp_path: Path
    :param scale: Full run or preview.
    :type scale: float
    """
    scan = Image.new('RGB', (round(WIDTH * scale), round(HEIGHT * scale)), PAPER)
    for rect, colour in ((GUTTER, 'black'), (SEAL, STAMP), (STROKE, 'black'), (DIRT, 'black')):
        scan.paste(colour, rect.scaled(scale).pixel_bounds(*scan.size))
    source = tmp_path / 'source.png'
    scan.save(source)
    edit = Regions.from_data(EDIT.to_data())
    assert edit.scaled(scale).scaled(1 / scale) == EDIT
    facts = {VersionData.CONTENT_FRAME.value: FRAME.to_data()}
    paper = run_on(Paper(), source, tmp_path, {'clear_margins': True}, facts=facts, scale=scale, edit=edit)
    assert paper.image is not None
    assert VersionData.PAPER_SAMPLE not in paper.data
    with Image.open(paper.image) as page:
        assert page.getpixel((0, 0)) == PAPER
        assert page.getpixel((round(DIRT_MIDDLE.x * scale), round(DIRT_MIDDLE.y * scale))) == PAPER
        assert page.getpixel((round(SEAL_MIDDLE.x * scale), round(SEAL_MIDDLE.y * scale))) == STAMP

    binary = run_on(Binarize(), paper.image, tmp_path, BINARY, facts=paper.data, scale=scale)
    assert binary.image is not None
    with Image.open(binary.image) as result:
        assert result.getpixel((round(SEAL_MIDDLE.x * scale), round(SEAL_MIDDLE.y * scale))) == STAMP
        gray = result.convert('L')
        np.testing.assert_array_equal(gray.crop(DIRT.scaled(scale).pixel_bounds(*scan.size)), WHITE)
        np.testing.assert_array_equal(gray.crop(STROKE.scaled(scale).pixel_bounds(*scan.size)), BLACK)
        outside = np.asarray(gray.crop(GUTTER.scaled(scale).pixel_bounds(*scan.size)))
        guard = Regions.from_data(paper.data[VersionData.PICTURE_REGIONS])
        mask = PictureZones.paint(np.asarray(gray).shape, guard.scaled(scale))
        np.testing.assert_array_equal(outside[mask[:, : outside.shape[1]] == 0], WHITE)


@pytest.mark.parametrize('protect_last', [False, True])
def test_last_stroke_wins(tmp_path: Path, *, protect_last: bool) -> None:
    """Overlapping brushes must agree with the downstream artwork mask.

    :param tmp_path: Output directory.
    :type tmp_path: Path
    :param protect_last: Whether the central dot restores original colour.
    :type protect_last: bool
    """
    scan = Image.new('RGB', (WIDTH, HEIGHT), PAPER)
    scan.paste(STAMP, SEAL.pixel_bounds(*scan.size))
    source = tmp_path / 'scan.png'
    scan.save(source)
    remove = evolve(KEEP, mode=PaperAction.CLEAN, radius=KEEP.radius / 2)
    marks = (remove, KEEP) if protect_last else (KEEP, remove)
    output = run_on(Paper(), source, tmp_path, edit=Regions(paper_marks=marks))
    assert output.image is not None
    at = (int(SEAL_MIDDLE.x), int(SEAL_MIDDLE.y))
    with Image.open(output.image) as page:
        assert page.getpixel(at) == (STAMP if protect_last else PAPER)
    zones = Regions.from_data(output.data[VersionData.PICTURE_REGIONS])
    assert bool(PictureZones.paint((HEIGHT, WIDTH), zones)[at[1], at[0]]) is protect_last


def test_sample_outside_changed_page(tmp_path: Path) -> None:
    """A stale colour point must never sample the opposite edge through negative indexing.

    :param tmp_path: Output directory.
    :type tmp_path: Path
    """
    source = tmp_path / 'page.png'
    Image.new('RGB', (WIDTH, HEIGHT), PAPER).save(source)
    with pytest.raises(ConflictError, match='outside'):
        run_on(Paper(), source, tmp_path, edit=Regions(paper_point=Point(x=-1, y=PICK.y)))


def test_stroke_past_the_edge(tmp_path: Path) -> None:
    """A stroke drawn on a wider input is clipped to a narrower page, the way a picture zone is.

    :param tmp_path: Output directory.
    :type tmp_path: Path
    """
    scan = Image.new('RGB', (EDGE_WIDTH, HEIGHT), PAPER)
    scan.paste('black', INK.pixel_bounds(*scan.size))
    source = tmp_path / 'narrow.png'
    scan.save(source)

    output = run_on(Paper(), source, tmp_path, edit=Regions(paper_point=PICK, paper_marks=(PAST_EDGE,)))
    assert output.image is not None

    with Image.open(output.image) as page:
        assert set(page.crop(INK.pixel_bounds(*page.size)).get_flattened_data()) == {PAPER}


def test_stroke_point_not_a_number(tmp_path: Path) -> None:
    """Refuse a stroke whose point OpenCV cannot place on the page.

    :param tmp_path: Output directory.
    :type tmp_path: Path
    """
    source = tmp_path / 'page.png'
    Image.new('RGB', (WIDTH, HEIGHT), PAPER).save(source)
    edit = Regions(paper_marks=(evolve(CLEAN, points=(Point(x=nan, y=SEAL_MIDDLE.y),)),))

    with pytest.raises(ConflictError, match='not a number'):
        run_on(Paper(), source, tmp_path, edit=edit)


def test_last_cell_of_rounded_preview(tmp_path: Path) -> None:
    """An odd-sized original can end half a pixel past a rounded preview.

    :param tmp_path: Output directory.
    :type tmp_path: Path
    """
    width, height = round(WIDTH * PREVIEW), round(HEIGHT * PREVIEW)
    source = tmp_path / 'edge.png'
    scan = Image.new('RGB', (width, height), PAPER)
    scan.putpixel((width - 1, height - 1), STAMP)
    scan.save(source)
    corner = Point(x=WIDTH + 1, y=HEIGHT + 1)
    edit = Regions(paper_point=corner, paper_marks=(CLEAN,))
    output = run_on(Paper(), source, tmp_path, edit=edit, scale=PREVIEW)
    assert output.image is not None
    with Image.open(output.image) as page:
        assert page.getpixel((round(DIRT_MIDDLE.x * PREVIEW), round(DIRT_MIDDLE.y * PREVIEW))) == STAMP


def test_oversized_brush(tmp_path: Path) -> None:
    """Reject stale strokes before passing their thickness to OpenCV.

    :param tmp_path: Output directory.
    :type tmp_path: Path
    """
    source = tmp_path / 'small.png'
    Image.new('RGB', (WIDTH, HEIGHT), PAPER).save(source)
    edit = Regions(paper_marks=(evolve(CLEAN, radius=max(WIDTH, HEIGHT) + 1),))
    with pytest.raises(ConflictError, match='larger'):
        run_on(Paper(), source, tmp_path, edit=edit)
