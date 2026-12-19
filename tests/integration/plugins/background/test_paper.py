"""Tests for the background.paper processor, on a gray page of a dark square drawn on paper lit unevenly."""

from typing import TYPE_CHECKING

import numpy as np
import pytest
from delayed_assert import assert_expectations, expect
from PIL import Image

from bookreviver.domain.errors import ConflictError
from bookreviver.domain.geometry import Point, Rect, Regions, Zone, ZoneMode
from bookreviver.domain.images import ColorMode
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.background.paper import Paper
from bookreviver.plugins.cleanup.binarize import Binarize
from bookreviver.ports.processing import StepInput
from tests.harness.images.runner import run_on
from tests.harness.images.samples import save

if TYPE_CHECKING:
    from pathlib import Path

    from bookreviver.domain.metadata import MetadataMap

PAGE_SIZE_PX: tuple[int, int] = (200, 160)
# The paper is lit from the left, so its tone falls from the first column to the last
LIT_PAPER: int = 230
SHADED_PAPER: int = 170
INK: int = 20
PICTURE: tuple[slice, slice] = (slice(40, 80), slice(40, 80))
FRAME: Rect = Rect(left=20, top=20, width=160, height=120)
SAMPLE_COLOUR: str = '#e0d0c0'
SAMPLE_BGR: tuple[int, int, int] = (0xC0, 0xD0, 0xE0)
BLOCKS: list[dict[str, object]] = [
    {'kind': 'text', 'score': 1.0, 'rect': Rect(left=40, top=40, width=100, height=60).to_data()}
]
# The one colour of a book whose paper the step brings a page to
BOOK_COLOUR: str = '#f0e0c8'
# The paper inside the frame of a page whose margins are white
MARGINED_PAPER: str = '#d0b090'


@pytest.fixture
def fx_page(tmp_path: Path) -> Path:
    """Draw a gray page whose paper darkens to the right, with a dark square in it.

    :param tmp_path: Temporary directory of the test.
    :type tmp_path: Path
    :returns: The path of the page.
    :rtype: Path
    """
    width, height = PAGE_SIZE_PX
    falloff = np.linspace(LIT_PAPER, SHADED_PAPER, width)
    page = np.repeat(falloff[None, :], height, axis=0).astype(np.uint8)
    page[PICTURE] = INK
    return save(Image.fromarray(page), tmp_path / 'page.png')


def test_a_step_without_an_image_is_refused(tmp_path: Path) -> None:
    """Verify the step names its key when it is given no image.

    :param tmp_path: Temporary directory of the test.
    :type tmp_path: Path
    """
    processor = Paper()
    with pytest.raises(ConflictError, match=processor.spec.key):
        processor.run(StepInput(image=None, params=processor.validate_params({}), workdir=tmp_path))


def test_a_gray_page_gets_the_sample_paper_with_its_margins_cleared(fx_page: Path, tmp_path: Path) -> None:
    """Verify a gray page comes out in colour, its margins in the chosen paper and its frame and blocks carried on.

    :param fx_page: The page.
    :type fx_page: Path
    :param tmp_path: Temporary directory of the test.
    :type tmp_path: Path
    """
    output = run_on(
        Paper(),
        fx_page,
        tmp_path,
        {'surface': 'sample', 'colour': SAMPLE_COLOUR, 'clear_margins': True},
        facts={VersionData.CONTENT_FRAME: FRAME.to_data(), VersionData.BLOCKS: BLOCKS},
    )

    assert output.image is not None
    with Image.open(output.image) as image:
        samples = np.asarray(image.convert('RGB'))[:, :, ::-1]

    expect(output.color_mode is ColorMode.COLOR)
    expect(bool(np.all(samples[: FRAME.top] == SAMPLE_BGR)))
    expect(bool(np.all(samples[:, round(FRAME.left + FRAME.width) :] == SAMPLE_BGR)))
    expect(output.data[VersionData.CONTENT_FRAME] == FRAME.to_data())
    expect(output.data[VersionData.BLOCKS] == BLOCKS)
    assert_expectations()


def test_a_drawn_picture_zone_keeps_the_pixels_of_the_scan(fx_page: Path, tmp_path: Path) -> None:
    """Verify a picture zone of the edit is kept as it was scanned and recorded among the regions of the page.

    :param fx_page: The page.
    :type fx_page: Path
    :param tmp_path: Temporary directory of the test.
    :type tmp_path: Path
    """
    rows, columns = PICTURE
    corners = ((columns.start, rows.start), (columns.stop, rows.start), (columns.stop, rows.stop))
    zone = Zone(mode=ZoneMode.ADD, points=(*(Point(x=x, y=y) for x, y in corners), Point(x=columns.start, y=rows.stop)))
    output = run_on(Paper(), fx_page, tmp_path, {'surface': 'white'}, edit=Regions(zones=(zone,)))

    assert output.image is not None
    with Image.open(output.image) as image:
        samples = np.asarray(image.convert('L'))

    expect(int(samples[rows.start + 1, columns.start + 1]) == INK)
    expect(Regions.from_data(output.data[VersionData.PICTURE_REGIONS]).zones == (zone,))
    assert_expectations()


def test_common_paper_excludes_artwork_and_retains_ink(tmp_path: Path) -> None:
    """A dark stroke survives both shading removal and a book-wide change of paper.

    :param tmp_path: Temporary directory of the test.
    :type tmp_path: Path
    """
    image = np.full((80, 100, 3), (240, 220, 200), dtype=np.uint8)
    image[:, :50] //= 2
    image[10:40, 20:23] = 0
    image[15:55, 60:90] = [200, 20, 130]

    source = save(Image.fromarray(image), tmp_path / 'scan.png')

    picture = Zone(
        mode=ZoneMode.ADD, points=(Point(x=60, y=15), Point(x=89, y=15), Point(x=89, y=54), Point(x=60, y=54))
    )
    facts: MetadataMap = {VersionData.PICTURE_REGIONS: Regions(zones=(picture,)).to_data()}

    expected = np.full_like(image, (240, 224, 200))
    expected[10:40, 20:23] = 0
    expected[15:55, 60:90] = image[15:55, 60:90]

    output = run_on(Paper(), source, tmp_path, {'surface': 'book', 'book_colour': BOOK_COLOUR, 'span': 7}, facts=facts)

    assert output.image is not None
    with Image.open(output.image) as page:
        np.testing.assert_array_equal(np.asarray(page), expected)


def test_wide_white_margins_do_not_vote_for_paper_colour(tmp_path: Path) -> None:
    """Measure paper inside the text frame even when white padding covers most of the page.

    :param tmp_path: Temporary directory of the test.
    :type tmp_path: Path
    """
    image = Image.new('RGB', (160, 220), 'white')
    image.paste(MARGINED_PAPER, (50, 50, 110, 170))
    source = save(image, tmp_path / 'wide.png')

    output = run_on(
        Paper(),
        source,
        tmp_path,
        {'surface': 'book'},
        facts={VersionData.CONTENT_FRAME: Rect(left=50, top=50, width=60, height=120).to_data()},
    )

    assert output.data[VersionData.PAPER_SAMPLE] == MARGINED_PAPER


@pytest.mark.parametrize('reverse', [False, True])
@pytest.mark.parametrize('colour', [True, False])
def test_monotone_gutter_shadow_reaches_the_sheet_edge(tmp_path: Path, *, reverse: bool, colour: bool) -> None:
    """A monotone illumination ramp is exactly invariant under closing at either edge.

    :param tmp_path: Temporary directory of the test.
    :type tmp_path: Path
    :param reverse: Whether the shadow is on the right instead of the left.
    :type reverse: bool
    :param colour: Whether the page is in colour.
    :type colour: bool
    """
    gray = np.broadcast_to(np.arange(64, 240, dtype=np.uint8), (192, 176)).copy()
    gray[20:150, 45:48] = 0
    gray[40:160, 120:123] = 0
    if reverse:
        gray = np.fliplr(gray)

    samples = np.stack((gray, gray, gray // 2), axis=2) if colour else gray
    source = save(Image.fromarray(samples), tmp_path / 'gutter.png')
    expected = np.where(gray == 0, 0, 255).astype(np.uint8)

    paper = run_on(Paper(), source, tmp_path, {'surface': 'white', 'span': 31})

    assert paper.image is not None
    with Image.open(paper.image) as restored:
        np.testing.assert_array_equal(np.asarray(restored), np.repeat(expected[:, :, None], 3, axis=2))

    cleaned = run_on(Binarize(), source, tmp_path, {'method': 'otsu', 'illumination_span': 31, 'smooth': False})

    assert cleaned.image is not None
    with Image.open(cleaned.image) as bw:
        np.testing.assert_array_equal(np.asarray(bw.convert('L')), expected)
