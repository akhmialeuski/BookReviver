"""Page segmentation, shading correction and colour protection."""

from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from bookreviver.app.settings import ProcessingSettings
from bookreviver.domain.errors import ConflictError
from bookreviver.domain.geometry import Rect, Regions
from bookreviver.domain.layout import BlockKind
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.background.paper import Paper
from bookreviver.plugins.background.paper_book import book_colour
from bookreviver.plugins.kit.heron import MODEL_NAME, Block, reading_order
from bookreviver.plugins.layout.blocks import Layout
from bookreviver.ports.processing import ProcessorSettings, StepInput
from tests.harness.images.runner import run_on
from tests.harness.images.scans import SCANS_DIR

MODELS = ProcessingSettings().models_dir.resolve()


def test_spanning_heading_precedes_whole_columns() -> None:
    """Read all of the first column before moving right."""
    heading = Block(BlockKind.TITLE, Rect(left=0, top=0, width=100, height=10), 1)
    left = Block(BlockKind.TEXT, Rect(left=0, top=15, width=40, height=20), 1)
    foot = Block(BlockKind.FOOTNOTE, Rect(left=0, top=50, width=40, height=10), 1)
    right = Block(BlockKind.TEXT, Rect(left=55, top=13, width=40, height=25), 1)
    assert reading_order([right, foot, heading, left]) == [heading, left, foot, right]


def test_common_paper_excludes_artwork_and_retains_ink(tmp_path: Path) -> None:
    """A dark stroke survives both shading removal and a book-wide change of paper."""
    image = np.full((80, 100, 3), (240, 220, 200), dtype=np.uint8)
    image[:, :50] //= 2
    image[10:40, 20:23] = 0
    image[15:55, 60:90] = [200, 20, 130]
    source = tmp_path / 'scan.png'
    Image.fromarray(image).save(source)
    picture = Block(BlockKind.PICTURE, Rect(left=60, top=15, width=30, height=40), 1)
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
    earlier = Block(BlockKind.PICTURE, Rect(left=10, top=10, width=40, height=30), 1).zone()
    drawn = Block(BlockKind.PICTURE, Rect(left=60, top=80, width=50, height=20), 1).zone()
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
