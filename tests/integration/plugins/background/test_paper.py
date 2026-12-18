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
from bookreviver.ports.processing import StepInput
from tests.harness.images.runner import run_on
from tests.harness.images.samples import save

if TYPE_CHECKING:
    from pathlib import Path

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
