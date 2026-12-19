"""Exercise the book scheduler's choice of shared physical units and final placement."""

from pathlib import Path

import pytest
from PIL import Image

from bookreviver.domain.geometry import Rect
from bookreviver.domain.margins import MarginScale, NormalizeParam
from bookreviver.domain.sides import PageSide
from bookreviver.domain.step_settings import HorizontalAlign, VerticalAlign
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.geometry.normalize import Normalize
from bookreviver.plugins.geometry.normalize_book import BlockMeasure, BookSize, wants_the_book
from tests.harness.images.runner import run_on
from tests.harness.images.scans import SCANS_DIR

SCAN = SCANS_DIR / 'book_clean_page.jpg'
BODY = Rect(left=61, top=81, width=518, height=728)
BASE_DPI = 300
BASE_PITCH = 20
DUPLICATE = 2
SCALES = (1, DUPLICATE)
BOOK_DPI = sum(SCALES) * BASE_DPI / len(SCALES)
TARGET_PITCH = BASE_PITCH * BOOK_DPI / BASE_DPI
SHEET = (1300, 1700)
UNCALIBRATED_WIDTH = 900


def test_fixed_sheet_and_pitch_still_normalise_dpi(tmp_path: Path) -> None:
    """Use one physical frame and one text scale for both copies once the measure gives the book its resolution.

    The sheet and the pitch settle the book, so a run asks it nothing, and the resolution comes from the measure.

    :param tmp_path: Raster and output directory.
    :type tmp_path: Path
    """
    params: dict[str, object] = {
        NormalizeParam.PAGE_WIDTH: SHEET[0],
        NormalizeParam.PAGE_HEIGHT: SHEET[1],
        NormalizeParam.LINE_HEIGHT: TARGET_PITCH,
    }

    measures = [
        BlockMeasure(width=BODY.width * n, height=BODY.height * n, line_height=BASE_PITCH * n, dpi=BASE_DPI * n)
        for n in SCALES
    ]

    assert not wants_the_book(params)
    recipe = {**params, **BookSize(measures).by_the_book(params)}

    frames = []

    for n in SCALES:
        source = tmp_path / 'copy.png'
        with Image.open(SCAN) as page:
            page.resize((page.width * n, page.height * n), Image.Resampling.NEAREST).save(source)

        facts: dict[str, object] = {
            VersionData.DPI: BASE_DPI * n,
            VersionData.CONTENT_FRAME: BODY.scaled(n).to_data(),
            VersionData.LINE_HEIGHT_PX: BASE_PITCH * n,
        }

        placed = run_on(Normalize(), source, tmp_path, recipe, facts=facts)
        assert placed.review is None
        assert placed.data[VersionData.DPI] == BOOK_DPI
        assert placed.data[VersionData.LINE_HEIGHT_PX] == TARGET_PITCH
        frames.append((placed.data[VersionData.CONTENT_FRAME], placed.data[VersionData.SCAN_FRAME]))

    assert frames[0] == frames[1]


def test_uncalibrated_fixed_width_does_not_shrink_the_text(tmp_path: Path) -> None:
    """Use the final width for both horizontal and vertical margins.

    :param tmp_path: Raster output directory.
    :type tmp_path: Path
    """
    measure = BlockMeasure(width=BODY.width, height=BODY.height, line_height=BASE_PITCH)
    params: dict[str, object] = {NormalizeParam.PAGE_WIDTH: UNCALIBRATED_WIDTH}
    recipe = {**params, **BookSize([measure]).by_the_book(params)}
    facts: dict[str, object] = {VersionData.CONTENT_FRAME: BODY.to_data(), VersionData.LINE_HEIGHT_PX: BASE_PITCH}
    output = run_on(Normalize(), SCAN, tmp_path, recipe, facts=facts)
    assert output.review is None
    assert output.data[VersionData.BLOCK_SCALE] == 1
    assert output.data[VersionData.SCAN_FRAME]['height'] == BODY.height


# Odd extents become half-pixels at the common resolution.
ODD_BODY = Rect(left=BODY.left, top=BODY.top, width=BODY.width - 1, height=BODY.height + 1)
EDGE_MM = 12.0


@pytest.mark.parametrize('alignment', [HorizontalAlign.INNER, HorizontalAlign.OUTER, HorizontalAlign.CENTER])
def test_mirrored_fractional_placement(tmp_path: Path, alignment: HorizontalAlign) -> None:
    """Anchor the raster to the same physical margin on either side of a spread.

    :param tmp_path: Processor output folder.
    :type tmp_path: Path
    :param alignment: Horizontal edge or centre of the printable area.
    :type alignment: HorizontalAlign
    """
    params: dict[str, object] = {
        NormalizeParam.BOOK_DPI: BOOK_DPI,
        NormalizeParam.PAGE_WIDTH: SHEET[0],
        NormalizeParam.PAGE_HEIGHT: SHEET[1],
        NormalizeParam.MARGIN_INNER: EDGE_MM,
        NormalizeParam.MARGIN_OUTER: EDGE_MM,
        NormalizeParam.MARGIN_BOTTOM: EDGE_MM,
        NormalizeParam.KEEP_TYPE: True,
        'align_horizontal': alignment,
        'align_vertical': VerticalAlign.BOTTOM,
    }
    facts = {VersionData.DPI.value: BASE_DPI, VersionData.CONTENT_FRAME.value: ODD_BODY.to_data()}
    frames = {}
    edge = round(MarginScale.from_dpi(BOOK_DPI).pixels(EDGE_MM))
    for side in (PageSide.LEFT, PageSide.RIGHT):
        output = run_on(Normalize(), SCAN, tmp_path, params, facts=facts, side=side)
        frames[side] = Rect.from_data(output.data[VersionData.SCAN_FRAME])
    left, right = frames[PageSide.LEFT], frames[PageSide.RIGHT]
    assert left.left + left.width + right.left == SHEET[0]
    assert SHEET[1] - left.top - left.height == edge
    if alignment is HorizontalAlign.INNER:
        assert right.left == edge
    if alignment is HorizontalAlign.OUTER:
        assert left.left == edge
