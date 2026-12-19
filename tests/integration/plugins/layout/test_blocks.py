"""Tests for the layout.blocks processor, which finds the blocks of a page with Docling Heron."""

from typing import TYPE_CHECKING

import pytest
from PIL import Image

from bookreviver.domain.errors import ConflictError
from bookreviver.domain.geometry import LayoutRegion, Rect, Regions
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


class TestLayout:
    """Tests for Layout.run."""

    @pytest.mark.skipif(not HERON_MODEL.is_file(), reason=HERON_MISSING)
    def test_real_page_contains_a_footnote(self, tmp_path: Path) -> None:
        """Detect the footnote below the body on the reference page.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        processor = Layout()
        processor.configure(ProcessorSettings(models_dir=MODELS_DIR))

        output = run_on(processor, CLEAN_PAGE, tmp_path)

        assert Block.from_data(output.data[VersionData.BLOCKS][-1]).kind is BlockKind.FOOTNOTE

    @pytest.mark.skipif(not HERON_MODEL.is_file(), reason=HERON_MISSING)
    def test_earlier_and_drawn_pictures_stay_protected(self, tmp_path: Path) -> None:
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

    def test_page_without_image_is_refused(self, tmp_path: Path) -> None:
        """Refuse to segment a version that has no picture before any model is loaded.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        processor = Layout()

        with pytest.raises(ConflictError, match=processor.spec.key):
            processor.run(StepInput(image=None, params=processor.validate_params({}), workdir=tmp_path))

    def test_manual_reading_order_survives_a_preview_and_protects_only_artwork(self, tmp_path: Path) -> None:
        """Verify explicit order, typed frames and mask coordinates without a downloaded graph.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        source = tmp_path / 'preview.png'
        Image.new('RGB', (100, 100), 'white').save(source)
        manual = Regions(
            blocks=(
                LayoutRegion(kind=BlockKind.TEXT, rect=Rect(left=80, top=50, width=70, height=90)),
                LayoutRegion(kind=BlockKind.PICTURE, rect=Rect(left=10, top=20, width=30, height=40)),
            )
        )

        result = run_on(Layout(), source, tmp_path, edit=manual, scale=0.5)

        assert result.data[VersionData.BLOCKS] == manual.to_data()[Regions.BLOCKS_KEY]
        assert manual.scaled(0.5).scaled(2).to_data() == manual.to_data()
        [zone] = Regions.from_data(result.data[VersionData.PICTURE_REGIONS]).zones
        assert zone.points[0].to_data() == {'x': 10, 'y': 20}

    def test_explicitly_empty_layout_is_distinct_from_automatic_detection(self, tmp_path: Path) -> None:
        """Removing the last block must not trigger another model run.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        source = tmp_path / 'empty.png'
        Image.new('L', (100, 100), 'white').save(source)

        result = run_on(Layout(), source, tmp_path, edit=Regions(blocks=()))

        assert result.data[VersionData.BLOCKS] == []
        assert Regions().to_data() == {'zones': []}
