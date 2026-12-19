"""Separate measured paper from generated margins through the page processing stages."""

from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import pytest
from PIL import Image

from bookreviver.domain.geometry import Rect, Regions, Zone, ZoneMode
from bookreviver.domain.layout import BlockKind
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.background.paper import Paper
from bookreviver.plugins.cleanup.binarize import Binarize
from bookreviver.plugins.cleanup.despeckle import Despeckle
from bookreviver.plugins.cleanup.output_raster import PictureGrid
from bookreviver.plugins.geometry.normalize import Normalize
from bookreviver.plugins.kit.heron import Block
from bookreviver.plugins.layout.blocks import Layout
from tests.harness.images.runner import run_on

if TYPE_CHECKING:
    from bookreviver.core.plugins import Processor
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


@pytest.mark.parametrize(('dpi', 'left'), [(450, 51), (450, 201), (600, 51)])
def test_dpi_conversion_preserves_the_source_grid(tmp_path: Path, dpi: int, left: int) -> None:
    """Compare both the scan and the mask through rounded placement at the right edge.

    :param tmp_path: Processing directory.
    :type tmp_path: Path
    :param dpi: Output resolution.
    :type dpi: int
    :param left: Origin giving a half-pixel tie or an exact position.
    :type left: int
    """
    scan = Image.new('RGB', (101, 151), '#c8b894')
    scan.paste('#563422', (0, 0, 101, 5))
    scan.paste('#553322', (95, 5, 101, 151))
    source = tmp_path / 'scale.png'
    scan.save(source)

    params: MetadataMap = {'mode': 'mixed', 'method': 'sauvola', 'output_dpi': dpi, 'original_pictures': True}
    facts: MetadataMap = {
        VersionData.DPI: 300,
        VersionData.WIDTH_PX: 101,
        VersionData.HEIGHT_PX: 151,
        VersionData.BLOCKS: [],
        VersionData.PICTURE_REGIONS: Regions().to_data(),
    }

    picture = Block(BlockKind.PICTURE, Rect(left=10, top=10, width=80, height=60), 1)
    reference = run_on(Binarize(), source, tmp_path, params, facts=facts, edit=Regions(zones=(picture.zone(),)))
    assert reference.image is not None

    sheet = Image.new('RGB', (302, 250), 'white')
    sheet.paste(scan, (left, 99))
    sheet.save(source)
    ratio = dpi / 300
    with Image.open(reference.image) as layer:
        expected = Image.new('RGB', (round(302 * ratio), round(250 * ratio)), 'white')
        x = min(round(left * ratio), expected.width - layer.width)
        y = min(round(99 * ratio), expected.height - layer.height)
        expected.paste(layer, (x, y))

    moved = Block(BlockKind.PICTURE, Rect(left=left + 10, top=109, width=80, height=60), 1)
    placed = run_on(
        Binarize(),
        source,
        tmp_path,
        params,
        facts={
            **facts,
            VersionData.WIDTH_PX: 302,
            VersionData.HEIGHT_PX: 250,
            VersionData.SCAN_FRAME: Rect(left=left, top=99, width=101, height=151).to_data(),
            VersionData.PICTURE_REGIONS: Regions(zones=(moved.zone(),)).to_data(),
        },
    )

    assert placed.image is not None
    with Image.open(placed.image) as output:
        np.testing.assert_array_equal(output.convert('RGB'), expected)
    assert placed.transform.matrix == (ratio, 0, x - left * ratio, 0, ratio, y - 99 * ratio, 0, 0, 1)
    assert placed.data[VersionData.ZONES] == [moved.zone().to_data()]
    assert placed.data[VersionData.SCAN_FRAME] == Rect(left=x, top=y, width=layer.width, height=layer.height).to_data()


@pytest.mark.parametrize('scale', [1.0, 0.5])
@pytest.mark.parametrize('stage', ['background', 'cleanup'])
def test_edge_strokes_survive_tight_crops(tmp_path: Path, scale: float, stage: str) -> None:
    """Keep the four edges of a printed frame on a page placed within white padding.

    :param tmp_path: Work directory.
    :type tmp_path: Path
    :param scale: Full or preview scale.
    :type scale: float
    :param stage: Processor that applies the illumination field.
    :type stage: str
    """
    paper = (240, 200, 160)
    scan = Image.new('RGB', (120, 160), tuple(value // 2 for value in paper))
    scan.paste(paper, (4, 4, 116, 156))
    sheet = Image.new('RGB', (200, 240), 'white')
    sheet.paste(scan, (40, 40))
    size = (round(sheet.width * scale), round(sheet.height * scale))
    source = tmp_path / 'tight.png'
    sheet.resize(size, Image.Resampling.NEAREST).save(source)
    facts: MetadataMap = {VersionData.SCAN_FRAME: Rect(left=40, top=40, width=120, height=160).to_data()}
    if stage == 'background':
        processor: Processor = Paper()
        params: MetadataMap = {'surface': 'white', 'span': 21, 'edge_ink': True}
    else:
        processor = Binarize()
        params = {'mode': 'color', 'illumination_span': 21, 'edge_ink': True}
    output = run_on(processor, source, tmp_path, params, facts=facts, scale=scale)
    expected = Image.new('RGB', sheet.size, 'white')
    expected.paste((128, 128, 128), (40, 40, 160, 200))
    expected.paste('white', (44, 44, 156, 196))
    assert output.image is not None
    with Image.open(output.image) as page:
        np.testing.assert_array_equal(page.convert('RGB'), expected.resize(size, Image.Resampling.NEAREST))


def test_enlarged_illustration_preserves_inclusive_bounds_and_holes(tmp_path: Path) -> None:
    """Check every output pixel, then remove dust inside the hole and just outside the frame.

    :param tmp_path: Work directory.
    :type tmp_path: Path
    """
    source = tmp_path / 'diagram.png'
    Image.new('RGB', (200, 160), '#dbad92').save(source)
    border = Block(BlockKind.PICTURE, Rect(left=20, top=20, width=160, height=120), 1).zone()
    hole = Block(BlockKind.PICTURE, Rect(left=60, top=50, width=80, height=60), 1).zone()

    params: MetadataMap = {'mode': 'mixed', 'method': 'otsu', 'original_pictures': True, 'output_dpi': 600}
    facts: MetadataMap = {
        VersionData.DPI: 300,
        VersionData.WIDTH_PX: 200,
        VersionData.HEIGHT_PX: 160,
        VersionData.BLOCKS: [],
        VersionData.PICTURE_REGIONS: Regions(zones=(border,)).to_data(),
    }

    edit = Regions(zones=(Zone(mode=ZoneMode.REMOVE, points=hole.points),))
    out = run_on(Binarize(), source, tmp_path, params, facts=facts, edit=edit)
    assert out.image is not None

    expected = np.zeros((320, 400), dtype=np.bool_)
    expected[40:280, 40:360] = True
    expected[100:220, 120:280] = False
    with Image.open(out.image) as image:
        pixels = np.array(image)
    np.testing.assert_array_equal(pixels[..., 0] != pixels[..., 1], expected)

    dots = [(279, 359), (219, 279), (281, 361)]
    for dot in dots:
        pixels[dot] = 0
    Image.fromarray(pixels).save(source)

    result = run_on(Despeckle(), source, tmp_path, {'max_area_mm2': 0.01, 'protect_diacritics': False}, facts=out.data)
    assert result.mask is not None
    assert result.data[VersionData.PICTURE_GRID] == out.data[VersionData.PICTURE_GRID]
    with Image.open(result.mask) as mask:
        assert [mask.getpixel((x, y)) != 0 for y, x in dots] == [False, True, True]


def test_enlarged_exclusion_over_native_picture() -> None:
    """Retain the native mask outside the correction and restore a nested inclusion."""
    native = Block(BlockKind.PICTURE, Rect(left=1, top=3, width=18, height=15), 1).zone()
    hole = Block(BlockKind.PICTURE, Rect(left=2, top=3, width=5, height=4), 1).zone()
    patch = Block(BlockKind.PICTURE, Rect(left=3, top=4, width=1, height=1), 1).zone()
    zones = (native, Zone(mode=ZoneMode.REMOVE, points=hole.scaled(2).points), patch.scaled(2))

    output = PictureGrid(2, 0, 0, 1).paint((20, 20), Regions(zones=zones))
    expected = np.zeros_like(output)
    expected[3:18, 1:19] = 1
    expected[6:14, 4:14] = 0
    expected[8:10, 6:8] = 1

    np.testing.assert_array_equal(output, expected)


@pytest.mark.parametrize('height', [400, 4200])
def test_padding_preserves_dots_without_protecting_dust(tmp_path: Path, height: int) -> None:
    """Keep dot protection and the editor mask aligned on short and padded sheets.

    :param tmp_path: Working directory.
    :type tmp_path: Path
    :param height: Total sheet height including generated white space.
    :type height: int
    """
    top = (height - 400) // 2
    frame = Rect(left=0, top=top, width=260, height=400)
    expected = np.full((height, 260), 255, dtype=np.uint8)
    dust = np.zeros_like(expected)
    for x in range(30, 250, 50):
        for y in range(top + 40, top + 390, 50):
            expected[y : y + 20, x : x + 4] = 0
            expected[y - 6, x + 1 : x + 3] = 0
            dust[y + 8, x + 21 : x + 23] = 255
    path = tmp_path / 'sheet.png'
    Image.fromarray(expected - dust).save(path)
    source = run_on(
        Binarize(), path, tmp_path, {'method': 'otsu', 'smooth': False}, facts={VersionData.SCAN_FRAME: frame.to_data()}
    )
    assert source.image is not None
    clean = run_on(Despeckle(), source.image, tmp_path, {}, facts=source.data)
    assert clean.data[VersionData.SPECKS] == 35
    assert clean.data[VersionData.SCAN_FRAME] == frame.to_data()
    assert clean.image is not None
    assert clean.mask is not None
    with Image.open(clean.image) as result, Image.open(clean.mask) as mask:
        np.testing.assert_array_equal(result.convert('L'), expected)
        np.testing.assert_array_equal(mask.convert('L'), dust)
