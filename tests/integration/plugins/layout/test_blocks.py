"""Tests for the layout.blocks processor, which finds the blocks of a page with Docling Heron."""

from typing import TYPE_CHECKING
from unittest.mock import patch

import numpy as np
import pytest
from attrs import evolve
from PIL import Image, ImageDraw, ImageFont

from bookreviver.domain.errors import ConflictError
from bookreviver.domain.geometry import LayoutRegion, Rect, Regions, Zone, ZoneMode
from bookreviver.domain.layout import BlockKind
from bookreviver.domain.sides import PageSide
from bookreviver.domain.step_settings import BinarizationMethod, LayoutParam, OutputMode
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.cleanup.binarize import Binarize
from bookreviver.plugins.kit.cv_image import WHITE
from bookreviver.plugins.kit.heron import Block
from bookreviver.plugins.kit.pictures import PictureZones
from bookreviver.plugins.layout.blocks import Layout
from bookreviver.plugins.layout.page_numbers import NumberPlace
from bookreviver.ports.processing import FULL_SCALE, ProcessorSettings, StepInput
from tests.harness.images.runner import run_on
from tests.harness.images.scans import SCANS_DIR
from tests.harness.models import ENGLISH_MISSING, ENGLISH_MODEL, HERON_MISSING, HERON_MODEL, MODELS_DIR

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
# Patched in place of the model, so the runs with pinned blocks need no downloaded graph
DETECT: str = 'bookreviver.plugins.layout.layout_params.detect'
# A blank scan for the runs with pinned blocks, and the confidence of every block the patched model finds
PIN_SCAN_SIZE: tuple[int, int] = (320, 400)
SCORE: float = 0.9
PREVIEW: float = 0.5
# Where the model first found a block, and the frame the person moved it to as a page number
FOUND: Rect = Rect(left=16, top=20, width=160, height=40)
CORRECTION: Rect = Rect(left=20.25, top=100.5, width=120, height=60)
PAGE_NUMBER: LayoutRegion = LayoutRegion(kind=BlockKind.PAGE_NUMBER, rect=CORRECTION, source=FOUND)
# A picture the model finds lower on the page on a rerun
LOWER: Rect = Rect(left=16, top=240, width=180, height=60)
# A line right below the found frame, touching it without sharing a pixel
EDGE: Rect = Rect(left=16, top=60, width=160, height=20)
# The found frame enlarged over that line, which the person joins to it, at IoU 3200 / 9600 with the line
JOINED: LayoutRegion = LayoutRegion(kind=BlockKind.TEXT, rect=Rect(left=16, top=20, width=160, height=60), source=FOUND)
# A page whose number stands inside the frame of an ornament: a rule above the number, a stroke on each side of it and a
# band under it, which the model finds as one ornament, and the person pins the ornament shrunk to the band
NUMBERED_SIZE: tuple[int, int] = (640, 900)
NUMBER: str = '62'
NUMBER_AT: tuple[int, int] = (308, 780)
NUMBER_FONT: int = 22
PAPER, INK = 245, 20
ORNAMENT_STROKES: tuple[tuple[int, int, int, int], ...] = (
    (50, 778, 600, 780),
    (60, 793, 100, 795),
    (540, 793, 580, 795),
    (50, 812, 600, 834),
)
ORNAMENT_FOUND: Rect = Rect(left=50, top=776, width=550, height=58)
ORNAMENT_PIN: LayoutRegion = LayoutRegion(
    kind=BlockKind.ORNAMENT, rect=Rect(left=50, top=810, width=550, height=24), source=ORNAMENT_FOUND
)


class TestLayout:
    """Tests for Layout.run."""

    @pytest.mark.skipif(not HERON_MODEL.is_file(), reason=HERON_MISSING)
    @pytest.mark.skipif(not ENGLISH_MODEL.is_file(), reason=ENGLISH_MISSING)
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
    @pytest.mark.skipif(not ENGLISH_MODEL.is_file(), reason=ENGLISH_MISSING)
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

    @pytest.mark.parametrize('scale', [FULL_SCALE, PREVIEW], ids=['full-page', 'preview'])
    def test_partial_correction_is_stable_across_detection_runs(self, tmp_path: Path, scale: float) -> None:
        """Replace a moved block and refresh the remaining text, picture and order.

        :param tmp_path: Temporary scan and masks.
        :type tmp_path: Path
        :param scale: Preview or actual page.
        :type scale: float
        """
        image = tmp_path / 'scan.png'
        Image.new('RGB', [round(side * scale) for side in PIN_SCAN_SIZE], 'white').save(image)

        edit = Regions(blocks=(PAGE_NUMBER,), refresh_blocks=True)
        restored = Regions.from_data(edit.to_data())
        assert restored.scaled(scale).scaled(1 / scale) == edit

        stale = Block(BlockKind.PICTURE, FOUND.scaled(scale), SCORE)
        adjacent = Block(BlockKind.TEXT, EDGE.scaled(scale), SCORE)
        shifted = Block(BlockKind.PICTURE, CORRECTION.scaled(scale), SCORE)
        fresh = Block(BlockKind.PICTURE, LOWER.scaled(scale), SCORE)

        with patch(DETECT, side_effect=[[stale, adjacent, shifted], [fresh, stale, adjacent]]) as model:
            before = run_on(Layout(), image, tmp_path, {'overlap': 0}, edit=restored, scale=scale)
            after = run_on(Layout(), image, tmp_path, edit=restored, scale=scale)

        assert model.call_count == 2

        text = {'kind': adjacent.kind, 'rect': EDGE.to_data(), Block.SCORE_KEY: SCORE}
        picture = {'kind': fresh.kind, 'rect': LOWER.to_data(), Block.SCORE_KEY: SCORE}
        assert before.data[VersionData.BLOCKS] == [text, PAGE_NUMBER.to_data()]
        assert before.data[VersionData.ZONES] == []
        assert after.data[VersionData.BLOCKS] == [text, PAGE_NUMBER.to_data(), picture]
        assert after.data[VersionData.ZONES] == [fresh.zone().scaled(1 / scale).to_data()]

    @pytest.mark.skipif(not ENGLISH_MODEL.is_file(), reason=ENGLISH_MISSING)
    def test_a_pinned_block_the_number_was_cut_from_is_not_found_again_in_pieces(self, tmp_path: Path) -> None:
        """Drop the detection a pin stands for before the number of the book is cut out of it.

        :param tmp_path: Working folder.
        :type tmp_path: Path
        """
        font = ImageFont.load_default(size=NUMBER_FONT)
        page = Image.new('L', NUMBERED_SIZE, PAPER)
        draw = ImageDraw.Draw(page)
        draw.text(NUMBER_AT, NUMBER, fill=INK, font=font)

        for stroke in ORNAMENT_STROKES:
            draw.rectangle(stroke, fill=INK)

        image = tmp_path / 'scan.png'
        page.save(image)

        alone = Image.new('L', NUMBERED_SIZE, 0)
        ImageDraw.Draw(alone).text(NUMBER_AT, NUMBER, fill=WHITE, font=font)
        ink = alone.getbbox()
        assert ink is not None

        number = Rect(left=ink[0], top=ink[1], width=ink[2] - ink[0], height=ink[3] - ink[1])
        place = NumberPlace.of(PageSide.RIGHT, number, NUMBERED_SIZE)
        params: dict[str, object] = {LayoutParam.PAGE_NUMBER_PLACES: [place.model_dump(mode='json')]}
        edit = Regions(blocks=(ORNAMENT_PIN,), refresh_blocks=True)

        processor = Layout()
        processor.configure(ProcessorSettings(models_dir=MODELS_DIR))

        with patch(DETECT, return_value=[Block(BlockKind.ORNAMENT, ORNAMENT_FOUND, SCORE)]):
            output = run_on(processor, image, tmp_path, params, edit=edit, side=PageSide.RIGHT)

        kinds = [Block.from_data(record).kind for record in output.data[VersionData.BLOCKS]]
        assert sorted(kinds) == sorted([BlockKind.ORNAMENT, BlockKind.PAGE_NUMBER])
        assert ORNAMENT_PIN.to_data() in output.data[VersionData.BLOCKS]

    def test_pins_sharing_a_preview_pixel_keep_their_original_frames(self, tmp_path: Path) -> None:
        """Manual regions cannot suppress one another or lose fractional edges.

        :param tmp_path: Working folder.
        :type tmp_path: Path
        """
        image = tmp_path / 'preview.png'
        Image.new('RGB', PIN_SCAN_SIZE, 'white').save(image)

        second = evolve(PAGE_NUMBER, rect=evolve(CORRECTION, left=20.5), source=None)
        pins = Regions(blocks=(PAGE_NUMBER, second), refresh_blocks=True)

        with patch(DETECT, return_value=[]):
            output = run_on(Layout(), image, tmp_path, edit=Regions.from_data(pins.to_data()), scale=PREVIEW)

        assert output.data[VersionData.BLOCKS] == [PAGE_NUMBER.to_data(), second.to_data()]

    @pytest.mark.parametrize(
        ('pin', 'detection', 'kept'),
        [
            (JOINED, EDGE, False),
            (JOINED, Rect(left=16, top=66, width=160, height=20), False),
            (JOINED, Rect(left=16, top=74, width=160, height=20), True),
            (PAGE_NUMBER, Rect(left=16, top=28, width=160, height=40), False),
            (PAGE_NUMBER, Rect(left=16, top=36, width=160, height=40), True),
        ],
        ids=[
            'enlarged-pin-absorbs-the-line-it-covers',
            'line-seven-tenths-inside-the-correction-yields',
            'line-three-tenths-inside-the-correction-stays',
            'detection-at-iou-two-thirds-with-the-found-frame-yields',
            'detection-at-iou-three-sevenths-with-the-found-frame-stays',
        ],
    )
    def test_detection_yields_to_a_pin_past_the_overlap_threshold(
        self, tmp_path: Path, pin: LayoutRegion, detection: Rect, *, kept: bool
    ) -> None:
        """Drop a fresh detection that a corrected frame mostly holds, or that is the detection the person corrected.

        :param tmp_path: Working folder.
        :type tmp_path: Path
        :param pin: The block the person corrected.
        :type pin: LayoutRegion
        :param detection: Another frame the model finds on the rerun.
        :type detection: Rect
        :param kept: Whether that frame stays beside the pin at the default threshold of 0.5.
        :type kept: bool
        """
        image = tmp_path / 'scan.png'
        Image.new('RGB', PIN_SCAN_SIZE, 'white').save(image)

        found = [Block(BlockKind.TEXT, FOUND, SCORE), Block(BlockKind.TEXT, detection, SCORE)]
        edit = Regions(blocks=(pin,), refresh_blocks=True)

        with patch(DETECT, return_value=found):
            output = run_on(Layout(), image, tmp_path, edit=edit)

        blocks = output.data[VersionData.BLOCKS]
        automatic = [found[1].to_data(FULL_SCALE)] if kept else []
        assert (
            [b for b in blocks if Block.SCORE_KEY not in b],
            [b for b in blocks if Block.SCORE_KEY in b],
        ) == ([pin.to_data()], automatic)
