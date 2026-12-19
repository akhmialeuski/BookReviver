"""Printed marginalia must survive the default Layout to Background to Cleanup path."""

from pathlib import Path

import numpy as np
import pytest
from attrs import evolve
from PIL import Image

from bookreviver.domain.geometry import LayoutRegion, Rect, Regions
from bookreviver.domain.step_settings import BinarizationMethod, OutputMode
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.background.paper import Paper
from bookreviver.plugins.cleanup.binarize import Binarize
from bookreviver.plugins.kit.cv_image import BLACK, WHITE
from bookreviver.plugins.layout.blocks import Layout
from bookreviver.ports.processing import FULL_SCALE
from tests.harness.images.runner import run_on

WIDTH, HEIGHT = 390, 524
PAPER = '#EBD9BA'
EDGE_STROKE = '#715035'
EDGE_WIDTH = 6
FRAME = Rect(left=46, top=86, width=300, height=360)
HEADER = LayoutRegion(kind='page_header', rect=Rect(left=52, top=24, width=210, height=38))
FOOTER = LayoutRegion(kind='page_footer', rect=Rect(left=166, top=462, width=60, height=42))
MARKS = (Rect(left=54, top=34, width=150, height=6), Rect(left=176, top=472, width=30, height=6))
DUST = Rect(left=10, top=30, width=6, height=6)
PREVIEW_SCALE = 0.5
BINARY = {'method': BinarizationMethod.SAUVOLA, 'mode': OutputMode.MIXED, 'smooth': True}


@pytest.mark.parametrize('scale', [FULL_SCALE, PREVIEW_SCALE])
@pytest.mark.parametrize('keep', [True, False])
@pytest.mark.parametrize('kind', ['page_footer', 'page_number'])
def test_printed_margins(tmp_path: Path, scale: float, kind: str, *, keep: bool) -> None:
    """Keep printed rules without admitting a same-size speck to the paper estimate.

    :param tmp_path: Files of the three processors.
    :type tmp_path: Path
    :param scale: Preview or full output.
    :type scale: float
    :param kind: Footer or a hand-labelled page number.
    :type kind: str
    :param keep: Retain explicitly classified print outside the content frame.
    :type keep: bool
    """
    source = tmp_path / 'margins.png'
    scan = Image.new('RGB', (round(WIDTH * scale), round(HEIGHT * scale)), PAPER)
    for mark in (*MARKS, DUST):
        scan.paste('black', mark.scaled(scale).pixel_bounds(*scan.size))
    scan.save(source)
    facts = {VersionData.CONTENT_FRAME.value: FRAME.to_data()}
    edit = Regions(blocks=(HEADER, evolve(FOOTER, kind=kind)))
    layout = run_on(Layout(), source, tmp_path, facts=facts, edit=edit, scale=scale)
    params = {'clear_margins': True, 'keep_margin_text': keep}
    paper = run_on(Paper(), source, tmp_path, params, facts=layout.data, scale=scale)
    assert paper.image is not None
    assert paper.data[VersionData.CONTENT_FRAME] == FRAME.to_data()
    assert paper.data[VersionData.PAPER_SAMPLE] == PAPER.lower()
    result = run_on(Binarize(), paper.image, tmp_path, BINARY, facts=paper.data, scale=scale)
    assert result.image is not None
    with Image.open(result.image) as output:
        gray = output.convert('L')
        np.testing.assert_array_equal(gray.crop(DUST.scaled(scale).pixel_bounds(*scan.size)), WHITE)
        for mark in MARKS:
            patch = gray.crop(mark.scaled(scale).pixel_bounds(*scan.size))
            assert patch.getpixel((patch.width // 2, patch.height // 2)) == (BLACK if keep else WHITE)


@pytest.mark.parametrize('surface', ['book', 'page', 'texture', 'white', 'sample'])
@pytest.mark.parametrize('scale', [FULL_SCALE, PREVIEW_SCALE])
def test_cleared_gutter_cannot_tint_print(tmp_path: Path, surface: str, scale: float) -> None:
    """Vary discarded pixels at the text boundary and around a printed header.

    :param tmp_path: Temporary scan and processor output.
    :type tmp_path: Path
    :param surface: Paper rendering mode.
    :type surface: str
    :param scale: Preview or full resolution.
    :type scale: float
    """
    source = tmp_path / 'gutter.png'
    size = round(WIDTH * scale), round(HEIGHT * scale)
    frame = FRAME.scaled(scale).pixel_bounds(*size)
    header = HEADER.rect.scaled(scale).pixel_bounds(*size)
    facts = {VersionData.CONTENT_FRAME.value: FRAME.to_data(), VersionData.BLOCKS.value: [HEADER.to_data()]}
    params = {'clear_margins': True, 'surface': surface}
    reference = Image.new('RGB', size, PAPER)
    for left, top, _, bottom in (frame, header):
        stroke_width = round(EDGE_WIDTH * scale)
        reference.paste(EDGE_STROKE, (left, top, left + stroke_width, bottom))
    results = []
    for gutter in (PAPER, 'black', 'white'):
        scan = Image.new('RGB', size, gutter)
        for box in (frame, header):
            scan.paste(reference.crop(box), box)
        scan.save(source)
        output = run_on(Paper(), source, tmp_path, params, facts=facts, scale=scale)
        assert output.image is not None
        with Image.open(output.image) as page:
            if surface in {'book', 'page', 'texture'}:
                np.testing.assert_array_equal(page, reference)
            results.append(np.asarray(page))
    for result in results[1:]:
        np.testing.assert_array_equal(result, results[0])
