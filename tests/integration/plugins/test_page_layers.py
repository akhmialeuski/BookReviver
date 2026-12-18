"""Page segmentation, shading correction and colour protection."""

from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import pytest
from PIL import Image

from bookreviver.app.settings import ProcessingSettings
from bookreviver.domain.errors import ConflictError
from bookreviver.domain.geometry import Rect, Regions
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.background.paper import Paper
from bookreviver.plugins.background.paper_book import book_colour
from bookreviver.plugins.cleanup.binarize import Binarize
from bookreviver.plugins.kit.heron import MODEL_NAME, Block, reading_order
from bookreviver.plugins.layout.blocks import Layout
from bookreviver.ports.processing import ProcessorSettings, StepInput
from tests.harness.images.runner import run_on
from tests.harness.images.scans import SCANS_DIR

if TYPE_CHECKING:
    from bookreviver.ports.processing import StepOutput

MODELS = ProcessingSettings().models_dir.resolve()


def test_spanning_heading_precedes_whole_columns() -> None:
    """Read all of the first column before moving right."""
    heading = Block('title', Rect(left=0, top=0, width=100, height=10), 1)
    left = Block('text', Rect(left=0, top=15, width=40, height=20), 1)
    foot = Block('footnote', Rect(left=0, top=50, width=40, height=10), 1)
    right = Block('text', Rect(left=55, top=13, width=40, height=25), 1)
    assert reading_order([right, foot, heading, left]) == [heading, left, foot, right]


@pytest.mark.parametrize('columns', [2, 3])
def test_spanning_footnote_preserves_the_columns_above_it(columns: int) -> None:
    """Read each column before the next across two sections interrupted by a plate.

    :param columns: Number of aligned columns.
    :type columns: int
    """
    width = 100
    heading = Block('title', Rect(left=0, top=0, width=columns * width, height=10), 1)
    plate = Block('picture', Rect(left=0, top=60, width=columns * width, height=10), 1)
    foot = Block('footnote', Rect(left=0, top=120, width=columns * width, height=10), 1)
    above, below = (
        [
            Block('text', Rect(left=c * width, top=y + offset, width=width - 10, height=10), 1)
            for c in range(columns)
            for y in (20, 40)
        ]
        for offset in (0, 60)
    )
    expected = [heading, *above, plate, *below, foot]
    assert reading_order(expected[::-1]) == expected


def test_common_paper_excludes_artwork_and_retains_ink(tmp_path: Path) -> None:
    """A dark stroke survives both shading removal and a book-wide change of paper."""
    image = np.full((80, 100, 3), (240, 220, 200), dtype=np.uint8)
    image[:, :50] //= 2
    image[10:40, 20:23] = 0
    image[15:55, 60:90] = [200, 20, 130]
    source = tmp_path / 'scan.png'
    Image.fromarray(image).save(source)
    picture = Block('picture', Rect(left=60, top=15, width=30, height=40), 1)
    facts = {VersionData.PICTURE_REGIONS.value: Regions(zones=(picture.zone(),)).to_data()}
    reference = book_colour(['#ecdcc0', '#f0e0c8', '#ffffff'])
    output = run_on(Paper(), source, tmp_path, {'surface': 'book', 'book_colour': reference, 'span': 7}, facts=facts)
    assert output.image is not None
    with Image.open(output.image) as page:
        expected = np.full_like(image, (240, 224, 200))
        expected[10:40, 20:23] = 0
        expected[15:55, 60:90] = image[15:55, 60:90]
        np.testing.assert_array_equal(np.asarray(page), expected)


@pytest.mark.skipif(not (MODELS / MODEL_NAME).exists(), reason='Heron weights are not installed')
def test_real_page_contains_a_footnote(tmp_path: Path) -> None:
    """Detect the footnote below the body on the reference page."""
    processor = Layout()
    processor.configure(ProcessorSettings(models_dir=MODELS))
    output = run_on(processor, SCANS_DIR / 'book_clean_page.jpg', tmp_path)
    assert output.data[VersionData.BLOCKS][-1]['kind'] == 'footnote'


@pytest.mark.skipif(not (MODELS / MODEL_NAME).exists(), reason='Heron weights are not installed')
def test_earlier_and_drawn_pictures_stay_protected(tmp_path: Path) -> None:
    """Keep the pictures of an earlier step and those drawn by hand beside the ones the model finds."""
    processor = Layout()
    processor.configure(ProcessorSettings(models_dir=MODELS))
    earlier = Block('picture', Rect(left=10, top=10, width=40, height=30), 1).zone()
    drawn = Block('picture', Rect(left=60, top=80, width=50, height=20), 1).zone()
    output = run_on(
        processor,
        SCANS_DIR / 'book_clean_page.jpg',
        tmp_path,
        facts={VersionData.PICTURE_REGIONS: Regions(zones=(earlier,)).to_data()},
        edit=Regions(zones=(drawn,)),
    )
    zones = Regions.from_data(output.data[VersionData.PICTURE_REGIONS]).zones
    assert earlier in zones
    assert drawn in zones


def test_page_without_image_is_refused(tmp_path: Path) -> None:
    """Refuse to segment a version that has no picture before any model is loaded."""
    processor = Layout()
    with pytest.raises(ConflictError, match=processor.spec.key):
        processor.run(StepInput(image=None, params=processor.validate_params({}), workdir=tmp_path))


def test_wide_white_margins_do_not_vote_for_paper_colour(tmp_path: Path) -> None:
    """Measure paper inside the text frame even when white padding covers most of the page."""
    image = Image.new('RGB', (160, 220), 'white')
    image.paste('#d0b090', (50, 50, 110, 170))
    source = tmp_path / 'wide.png'
    image.save(source)
    output = run_on(
        Paper(),
        source,
        tmp_path,
        {'surface': 'book'},
        facts={VersionData.CONTENT_FRAME: Rect(left=50, top=50, width=60, height=120).to_data()},
    )
    assert output.data[VersionData.PAPER_SAMPLE] == '#d0b090'


def test_manual_reading_order_survives_a_preview_and_protects_only_artwork(tmp_path: Path) -> None:
    """Verify explicit order, typed frames and mask coordinates without a downloaded graph."""
    source = tmp_path / 'preview.png'
    Image.new('RGB', (100, 100), 'white').save(source)
    blocks = [
        {'kind': 'text', 'rect': Rect(left=80, top=50, width=70, height=90).to_data()},
        {'kind': 'picture', 'rect': Rect(left=10, top=20, width=30, height=40).to_data()},
    ]
    manual = Regions.from_data({'zones': [], 'blocks': blocks})
    result = run_on(Layout(), source, tmp_path, edit=manual, scale=0.5)
    assert result.data[VersionData.BLOCKS] == blocks
    assert manual.scaled(0.5).scaled(2).to_data() == manual.to_data()
    [zone] = Regions.from_data(result.data[VersionData.PICTURE_REGIONS]).zones
    assert zone.points[0].to_data() == {'x': 10, 'y': 20}


def test_explicitly_empty_layout_is_distinct_from_automatic_detection(tmp_path: Path) -> None:
    """Removing the last block must not trigger another model run."""
    source = tmp_path / 'empty.png'
    Image.new('L', (100, 100), 'white').save(source)
    result = run_on(Layout(), source, tmp_path, edit=Regions(blocks=()))
    assert result.data[VersionData.BLOCKS] == []
    assert Regions().to_data() == {'zones': []}


@pytest.mark.parametrize('reverse', [False, True])
@pytest.mark.parametrize('colour', [True, False])
def test_monotone_gutter_shadow_reaches_the_sheet_edge(tmp_path: Path, *, reverse: bool, colour: bool) -> None:
    """A monotone illumination ramp is exactly invariant under closing at either edge."""
    gray = np.broadcast_to(np.arange(64, 240, dtype=np.uint8), (192, 176)).copy()
    gray[20:150, 45:48] = 0
    gray[40:160, 120:123] = 0
    if reverse:
        gray = np.fliplr(gray)
    source = tmp_path / 'gutter.png'
    samples = np.stack((gray, gray, gray // 2), axis=2) if colour else gray
    Image.fromarray(samples).save(source)
    expected = np.where(gray == 0, 0, 255).astype(np.uint8)
    paper = run_on(Paper(), source, tmp_path, {'surface': 'white', 'span': 31})
    assert paper.image is not None
    with Image.open(paper.image) as restored:
        np.testing.assert_array_equal(np.asarray(restored), np.repeat(expected[:, :, None], 3, axis=2))
    cleaned = run_on(Binarize(), source, tmp_path, {'method': 'otsu', 'illumination_span': 31, 'smooth': False})
    assert cleaned.image is not None
    with Image.open(cleaned.image) as bw:
        np.testing.assert_array_equal(np.asarray(bw.convert('L')), expected)


def _paper_with_exclusion(source: Path, scale: float) -> StepOutput:
    """Apply an exclusion after selecting a picture in Layout.

    :param source: Input raster inside the work directory.
    :type source: Path
    :param scale: Preview or full resolution.
    :type scale: float
    :returns: Paper output with ordered regions.
    :rtype: StepOutput
    """
    block = Block('picture', Rect(left=20, top=20, width=140, height=140), 1)
    manual = Regions.from_data({'blocks': [{'kind': block.kind, 'rect': block.rect.to_data()}], 'zones': []})
    layout = run_on(Layout(), source, source.parent, edit=manual, scale=scale)
    hole = Block('text', Rect(left=40, top=40, width=80, height=80), 1).zone().to_data()
    hole['mode'] = 'remove'
    excluded = Regions.from_data({'zones': [hole]})
    return run_on(Paper(), source, source.parent, edit=excluded, facts=layout.data, scale=scale)


@pytest.mark.parametrize('scale', [1.0, 0.5])
def test_mixed_mode_inherits_ordered_layout_and_paper_edits(tmp_path: Path, scale: float) -> None:
    """Keep the restored selection at both preview and enlarged output resolution.

    :param tmp_path: Page work directory.
    :type tmp_path: Path
    :param scale: Preview or full resolution.
    :type scale: float
    """
    source = tmp_path / 'mixed.png'
    colour = (126, 65, 38)
    size = 200
    Image.new('RGB', (round(size * scale), round(size * scale)), colour).save(source)
    paper = _paper_with_exclusion(source, scale)
    assert paper.image is not None
    patch = Regions(zones=(Block('picture', Rect(left=60, top=60, width=20, height=20), 1).zone(),))
    facts = {**paper.data, VersionData.DPI: 300, VersionData.WIDTH_PX: size, VersionData.HEIGHT_PX: size}
    params = {'mode': 'mixed', 'method': 'otsu', 'original_pictures': True, 'output_dpi': 600, 'heron_pictures': True}
    # An unconfigured detector would fail if the explicitly selected regions were discarded.
    out = run_on(Binarize(), paper.image, tmp_path, params, edit=patch, facts=facts, scale=scale)
    inherited = Regions.from_data(paper.data[VersionData.PICTURE_REGIONS])
    full = Regions(zones=inherited.zones + patch.zones)
    factor = 2 if scale == 1 else 1
    assert out.data[VersionData.PICTURE_REGIONS] == full.scaled(factor).to_data()
    assert out.data[VersionData.ZONES] == inherited.to_data()['zones']
    assert out.image is not None
    with Image.open(out.image) as page:
        position = round(30 * factor * scale)
        assert page.getpixel((position, position)) == colour
        hole_pixel = round(100 * factor * scale)
        assert page.getpixel((hole_pixel, hole_pixel)) in {(0, 0, 0), (255, 255, 255)}


def test_mixed_mode_respects_an_empty_layout(tmp_path: Path) -> None:
    """Leave a deliberately empty layout empty without invoking a second model."""
    source = tmp_path / 'empty.png'
    Image.new('RGB', (100, 100), 'lightblue').save(source)
    layout = run_on(Layout(), source, tmp_path, edit=Regions(blocks=()))
    out = run_on(Binarize(), source, tmp_path, {'mode': 'mixed', 'heron_pictures': True}, facts=layout.data)
    assert out.data[VersionData.ZONES] == []


@pytest.mark.parametrize('scale', [0.5, 1.0])
@pytest.mark.parametrize('restricted', [False, True])
def test_otsu_excludes_pictures_and_margins_from_its_histogram(
    tmp_path: Path, scale: float, *, restricted: bool
) -> None:
    """Preserve faded type next to a darker plate and outside the measurement frame.

    :param tmp_path: Test working folder.
    :type tmp_path: Path
    :param scale: Preview or full resolution.
    :type scale: float
    :param restricted: Whether to measure just the text area.
    :type restricted: bool
    """
    source = tmp_path / 'faint.png'
    scan = Image.new('L', (200, 200), 240)
    scan.paste(30, (0, 0, 100, 200))
    scan.paste(30, (100, 0, 200, 50))
    scan.paste(180, (110, 80, 190, 90))
    scan.paste(180, (110, 170, 190, 180))
    scan.resize((round(200 * scale), round(200 * scale)), Image.Resampling.NEAREST).save(source)
    plate = Block('picture', Rect(left=0, top=0, width=100, height=200), 1)
    facts: dict[str, object] = {
        VersionData.CONTENT_FRAME: Rect(left=0, top=50, width=200, height=100).to_data(),
        VersionData.BLOCKS: [],
        VersionData.PICTURE_REGIONS: Regions(zones=(plate.zone(),)).to_data(),
    }
    params = {
        'mode': 'mixed',
        'method': 'otsu',
        'text_threshold': restricted,
        'smooth': False,
        'original_pictures': True,
    }
    result = run_on(Binarize(), source, tmp_path, params, facts=facts, scale=scale)
    assert result.data[VersionData.THRESHOLD] == (180 if restricted else 30)
    assert result.image is not None
    with Image.open(result.image) as image:
        assert image.getpixel((0, 0)) == 30
        for y in (84, 174):
            assert image.getpixel((round(130 * scale), round(y * scale))) == (0 if restricted else 255)


@pytest.mark.parametrize('method', ['sauvola', 'wolf', 'nick', 'bradley'])
@pytest.mark.parametrize('span', [0, 31])
def test_local_picture_isolation(tmp_path: Path, method: str, span: int) -> None:
    """Keep the same faded letters beside a dark or light artwork panel after smoothing.

    :param tmp_path: Image folder.
    :type tmp_path: Path
    :param method: Local threshold algorithm.
    :type method: str
    :param span: Optional illumination correction window.
    :type span: int
    """
    source = tmp_path / 'plate.png'
    plate = Block('picture', Rect(left=0, top=0, width=90, height=320), None)
    facts = {VersionData.BLOCKS.value: [], VersionData.PICTURE_REGIONS.value: Regions(zones=(plate.zone(),)).to_data()}
    params = {
        'method': method,
        'isolate_pictures': True,
        'mode': 'mixed',
        'window': 41,
        'original_pictures': True,
        'illumination_span': span,
    }
    texts = []
    for value in (10, 255):
        scan = Image.new('L', (290, 320), 230)
        scan.paste(value, (0, 0, 90, 320))
        scan.paste(130, (90, 40, 95, 280))
        scan.paste(130, (90, 26, 95, 31))
        scan.save(source)
        output = run_on(Binarize(), source, tmp_path, params, facts=facts)
        assert output.image is not None
        with Image.open(output.image) as page:
            pixels = np.asarray(page.convert('L'))
            np.testing.assert_array_equal(pixels[:, :90], value)
            texts.append(pixels[:, 90:])
    np.testing.assert_array_equal(texts[0], texts[1])
    assert texts[0][28, 2] == 0
    assert texts[0][160, 2] == 0
