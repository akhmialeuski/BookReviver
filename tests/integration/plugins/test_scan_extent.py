"""Separate measured paper from generated margins through the page processing stages."""

from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import pytest
from PIL import Image

from bookreviver.domain.geometry import Rect, Regions
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.background.paper import Paper
from bookreviver.plugins.cleanup.binarize import Binarize
from bookreviver.plugins.geometry.normalize import Normalize
from bookreviver.plugins.layout.blocks import Layout
from tests.harness.images.runner import run_on

if TYPE_CHECKING:
    from bookreviver.domain.metadata import MetadataMap


@pytest.mark.parametrize('scale', [1.0, 0.5])
def test_short_page_tone(tmp_path: Path, scale: float) -> None:
    """Measure the original rather than the much larger text frame.

    :param tmp_path: Work directory.
    :type tmp_path: Path
    :param scale: Full size or preview.
    :type scale: float
    """
    source = tmp_path / 'short.png'
    colour = '#d0b090'
    width, height = 180, 120
    image = Image.new('RGB', (round(width * scale), round(height * scale)), colour)
    image.save(source)
    params = {
        'page_width': 390,
        'page_height': 525,
        'margin_top': 0,
        'margin_bottom': 0,
        'margin_outer': 0,
        'margin_inner': 0,
        'align_vertical': 'center',
    }
    facts: MetadataMap = {VersionData.CONTENT_FRAME: Rect(left=0, top=0, width=width, height=height).to_data()}
    placed = run_on(Normalize(), source, tmp_path, params, facts=facts, scale=scale)
    assert placed.image is not None
    extent = Rect.from_data(placed.data[VersionData.SCAN_FRAME]).scaled(scale)
    with Image.open(placed.image) as page:
        expected = Image.new('RGB', page.size, 'white')
        expected.paste(image, (round(extent.left), round(extent.top)))
        np.testing.assert_array_equal(page, expected)
    layout = run_on(Layout(), placed.image, tmp_path, edit=Regions(blocks=(), zones=()), facts=placed.data, scale=scale)
    assert layout.image is not None
    output = run_on(Paper(), layout.image, tmp_path, {'surface': 'book'}, facts=layout.data, scale=scale)
    assert output.data[VersionData.PAPER_SAMPLE] == colour
    assert output.data[VersionData.CONTENT_FRAME] == placed.data[VersionData.CONTENT_FRAME]
    assert output.data[VersionData.SCAN_FRAME] == placed.data[VersionData.SCAN_FRAME]
    assert output.image is not None
    with Image.open(output.image) as corrected:
        np.testing.assert_array_equal(corrected, Image.new('RGB', corrected.size, colour))


@pytest.mark.parametrize('surface', ['book', 'white', 'texture'])
def test_padding_cannot_change_edge_illumination(tmp_path: Path, surface: str) -> None:
    """Placing a scan must leave the restored part identical to processing it alone.

    :param tmp_path: Work directory.
    :type tmp_path: Path
    :param surface: Illumination method.
    :type surface: str
    """
    source = tmp_path / 'input.png'
    scan = Image.new('RGB', (100, 120), '#d0b090')
    scan.paste('#685848', (0, 0, 9, 120))
    scan.paste('black', (5, 60, 60, 62))
    scan.save(source)
    params = {'surface': surface, 'span': 31}
    reference = run_on(Paper(), source, tmp_path, params)
    assert reference.image is not None
    with Image.open(reference.image) as image:
        restored = image.copy()
    sheet = Image.new('RGB', (200, 240), 'white')
    sheet.paste(scan, (50, 60))
    sheet.save(source)
    facts: MetadataMap = {
        VersionData.SCAN_FRAME: Rect(left=50, top=60, width=100, height=120).to_data(),
        VersionData.CONTENT_FRAME: Rect(left=20, top=20, width=160, height=200).to_data(),
    }
    output = run_on(Paper(), source, tmp_path, params, facts=facts)
    assert output.image is not None
    with Image.open(output.image) as page:
        np.testing.assert_array_equal(page.crop((50, 60, 150, 180)), restored)
        np.testing.assert_array_equal(page.crop((0, 0, 200, 20)), sheet.crop((0, 0, 200, 20)))


@pytest.mark.parametrize('span', [0, 31])
@pytest.mark.parametrize('mode', ['gray', 'color', 'bw', 'mixed'])
@pytest.mark.parametrize('method', ['sauvola', 'otsu'])
def test_binarization_without_background(tmp_path: Path, span: int, mode: str, method: str) -> None:
    """Flat field and threshold boundaries belong to the scan even without a Background pass.

    :param tmp_path: Output folder.
    :type tmp_path: Path
    :param span: Closing window or zero for the fitted surface.
    :type span: int
    :param mode: Output layers.
    :type mode: str
    :param method: Local or histogram threshold.
    :type method: str
    """
    scan = Image.new('RGB', (140, 230), '#d0b090')
    scan.paste('#685848', (0, 0, 10, 230))
    scan.paste('#352010', (5, 60, 90, 62))
    source = tmp_path / 'raw.png'
    scan.save(source)
    params: MetadataMap = {'illumination_span': span, 'mode': mode, 'method': method, 'stain_strength': 1.0}
    facts: MetadataMap = {VersionData.BLOCKS: [], VersionData.PICTURE_REGIONS: Regions().to_data()}
    reference = run_on(Binarize(), source, tmp_path, params, facts=facts)
    assert reference.image is not None
    with Image.open(reference.image) as page:
        expected = Image.new('RGB', (300, 400), 'white')
        expected.paste(page.convert('RGB'), (65, 80))
    sheet = Image.new('RGB', expected.size, 'white')
    sheet.paste(scan, (65, 80))
    sheet.save(source)
    facts = {**facts, VersionData.SCAN_FRAME: Rect(left=65, top=80, width=140, height=230).to_data()}
    result = run_on(Binarize(), source, tmp_path, params, facts=facts)
    assert result.image is not None
    with Image.open(result.image) as page:
        np.testing.assert_array_equal(page.convert('RGB'), expected)
