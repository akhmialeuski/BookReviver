"""Tests for the layout.blocks processor, which finds the blocks of a page with Docling Heron."""

from typing import TYPE_CHECKING

import pytest

from bookreviver.domain.errors import ConflictError
from bookreviver.domain.geometry import Rect, Regions
from bookreviver.domain.layout import BlockKind
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.kit.heron import Block
from bookreviver.plugins.layout.blocks import Layout
from bookreviver.ports.processing import ProcessorSettings, StepInput
from tests.harness.images.runner import run_on
from tests.harness.images.scans import SCANS_DIR
from tests.harness.models import HERON_MISSING, HERON_MODEL, MODELS_DIR

if TYPE_CHECKING:
    from pathlib import Path

CLEAN_PAGE: Path = SCANS_DIR / 'book_clean_page.jpg'


@pytest.mark.skipif(not HERON_MODEL.is_file(), reason=HERON_MISSING)
def test_real_page_contains_a_footnote(tmp_path: Path) -> None:
    """Detect the footnote below the body on the reference page.

    :param tmp_path: Temporary directory of the test.
    :type tmp_path: Path
    """
    processor = Layout()
    processor.configure(ProcessorSettings(models_dir=MODELS_DIR))

    output = run_on(processor, CLEAN_PAGE, tmp_path)

    assert output.data[VersionData.BLOCKS][-1]['kind'] == BlockKind.FOOTNOTE


@pytest.mark.skipif(not HERON_MODEL.is_file(), reason=HERON_MISSING)
def test_earlier_and_drawn_pictures_stay_protected(tmp_path: Path) -> None:
    """Keep the pictures of an earlier step and those drawn by hand beside the ones the model finds.

    :param tmp_path: Temporary directory of the test.
    :type tmp_path: Path
    """
    processor = Layout()
    processor.configure(ProcessorSettings(models_dir=MODELS_DIR))
    earlier = Block(BlockKind.PICTURE, Rect(left=10, top=10, width=40, height=30), 1).zone()
    drawn = Block(BlockKind.PICTURE, Rect(left=60, top=80, width=50, height=20), 1).zone()

    output = run_on(
        processor,
        CLEAN_PAGE,
        tmp_path,
        facts={VersionData.PICTURE_REGIONS: Regions(zones=(earlier,)).to_data()},
        edit=Regions(zones=(drawn,)),
    )

    zones = Regions.from_data(output.data[VersionData.PICTURE_REGIONS]).zones
    assert earlier in zones
    assert drawn in zones


def test_page_without_image_is_refused(tmp_path: Path) -> None:
    """Refuse to segment a version that has no picture before any model is loaded.

    :param tmp_path: Temporary directory of the test.
    :type tmp_path: Path
    """
    processor = Layout()

    with pytest.raises(ConflictError, match=processor.spec.key):
        processor.run(StepInput(image=None, params=processor.validate_params({}), workdir=tmp_path))
