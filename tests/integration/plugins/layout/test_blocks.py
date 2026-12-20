"""Tests for the layout.blocks processor, which finds the blocks of a page with Docling Heron."""

from typing import TYPE_CHECKING

import numpy as np
import pytest
from PIL import Image

from bookreviver.domain.errors import ConflictError
from bookreviver.domain.geometry import LayoutRegion, Rect, Regions, Zone, ZoneMode
from bookreviver.domain.layout import BlockKind
from bookreviver.domain.step_settings import BinarizationMethod, OutputMode
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.cleanup.binarize import Binarize
from bookreviver.plugins.kit.cv_image import WHITE
from bookreviver.plugins.kit.heron import Block
from bookreviver.plugins.kit.pictures import PictureZones
from bookreviver.plugins.layout.blocks import Layout
from bookreviver.ports.processing import ProcessorSettings, StepInput
from tests.harness.images.runner import run_on
from tests.harness.images.scans import SCANS_DIR
from tests.harness.models import HERON_MISSING, HERON_MODEL, MODELS_DIR

if TYPE_CHECKING:
    from pathlib import Path

CLEAN_PAGE: Path = SCANS_DIR / 'book_clean_page.jpg'
# A plate with an open window of paper, and an ornament inside the window drawn as a solid line
ART_HEIGHT, ART_WIDTH = 525, 390
ART_SEED = 249
TONE_RANGE = (40, 190)
PAPER_TONE = 245
LINE_TONE = 92
WINDOW = np.s_[86:444, 71:318]
PLATE = LayoutRegion(kind=BlockKind.PICTURE, rect=Rect(left=0, top=0, width=ART_WIDTH, height=ART_HEIGHT))
ORNAMENT = LayoutRegion(kind=BlockKind.ORNAMENT, rect=Rect(left=104, top=381, width=158, height=46))
ORNAMENT_AREA = np.s_[381:427, 104:262]
TEXT_CORE = np.s_[114:239, 105:275]
TRACE_PICTURES: str = 'trace_pictures'
# The parameters of Binarize that keep the tones of the pictures and make the rest black and white
METHOD: str = 'method'
MODE: str = 'mode'
ORIGINAL_PICTURES: str = 'original_pictures'
SMOOTH: str = 'smooth'
MIXED = {METHOD: BinarizationMethod.OTSU, MODE: OutputMode.MIXED, ORIGINAL_PICTURES: True, SMOOTH: False}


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

    def test_reading_order_and_picture_union(self, tmp_path: Path) -> None:
        """Retain a solid ornament inside an open frame even when read first.

        :param tmp_path: Processing directory.
        :type tmp_path: Path
        """
        scan = np.random.default_rng(ART_SEED).integers(*TONE_RANGE, (ART_HEIGHT, ART_WIDTH), dtype=np.uint8)
        scan[WINDOW] = PAPER_TONE
        scan[ORNAMENT_AREA] = LINE_TONE
        source = tmp_path / 'art.png'
        Image.fromarray(scan).save(source)

        masks = []
        for order in ((PLATE, ORNAMENT), (ORNAMENT, PLATE)):
            edit = Regions(zones=(), blocks=order)
            layout = run_on(Layout(), source, tmp_path, {TRACE_PICTURES: True}, edit=edit)
            assert layout.data[VersionData.BLOCKS] == [block.to_data() for block in order]

            regions = Regions.from_data(layout.data[VersionData.PICTURE_REGIONS])
            mask = PictureZones.paint(scan.shape, regions)
            assert mask[ORNAMENT_AREA].all()
            assert not mask[TEXT_CORE].any()
            masks.append(mask)

            result = run_on(Binarize(), source, tmp_path, MIXED, facts=layout.data)
            assert result.image is not None
            with Image.open(result.image) as image:
                pixels = np.asarray(image)
                np.testing.assert_array_equal(pixels[ORNAMENT_AREA], LINE_TONE)
                np.testing.assert_array_equal(pixels[TEXT_CORE], WHITE)

        np.testing.assert_array_equal(masks[0], masks[1])

        bounds = Block(ORNAMENT.kind, ORNAMENT.rect, None).zone()
        exclude = Zone(points=bounds.points, mode=ZoneMode.REMOVE)
        corrected = Regions(zones=(exclude,), blocks=(ORNAMENT, PLATE))
        revised = run_on(Layout(), source, tmp_path, {TRACE_PICTURES: True}, edit=corrected)
        regions = Regions.from_data(revised.data[VersionData.PICTURE_REGIONS])
        assert not PictureZones.paint(scan.shape, regions)[ORNAMENT_AREA].any()
