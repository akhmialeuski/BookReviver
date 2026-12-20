"""Verify layout order and downstream picture ownership independently."""

from pathlib import Path

import numpy as np
from PIL import Image

from bookreviver.domain.geometry import LayoutRegion, Rect, Regions, Zone, ZoneMode
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.cleanup.binarize import Binarize
from bookreviver.plugins.kit.cv_image import WHITE
from bookreviver.plugins.kit.heron import Block
from bookreviver.plugins.kit.pictures import PictureZones
from bookreviver.plugins.layout.blocks import Layout
from tests.harness.images.runner import run_on

HEIGHT, WIDTH = 525, 390
SEED = 249
TONE_RANGE = (40, 190)
PAPER_TONE = 245
LINE_TONE = 92
WINDOW = np.s_[86:444, 71:318]
PLATE = LayoutRegion(kind='picture', rect=Rect(left=0, top=0, width=WIDTH, height=HEIGHT))
ORNAMENT = LayoutRegion(kind='ornament', rect=Rect(left=104, top=381, width=158, height=46))
ORNAMENT_AREA = np.s_[381:427, 104:262]
TEXT_CORE = np.s_[114:239, 105:275]
MIXED = {'method': 'otsu', 'mode': 'mixed', 'original_pictures': True, 'smooth': False}


def test_reading_order_and_picture_union(tmp_path: Path) -> None:
    """Retain a solid ornament inside an open frame even when read first.

    :param tmp_path: Processing directory.
    :type tmp_path: Path
    """
    scan = np.random.default_rng(SEED).integers(*TONE_RANGE, (HEIGHT, WIDTH), dtype=np.uint8)
    scan[WINDOW] = PAPER_TONE
    scan[ORNAMENT_AREA] = LINE_TONE
    source = tmp_path / 'art.png'
    Image.fromarray(scan).save(source)
    masks = []
    for order in ((PLATE, ORNAMENT), (ORNAMENT, PLATE)):
        edit = Regions(zones=(), blocks=order)
        layout = run_on(Layout(), source, tmp_path, {'trace_pictures': True}, edit=edit)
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
    revised = run_on(Layout(), source, tmp_path, {'trace_pictures': True}, edit=corrected)
    regions = Regions.from_data(revised.data[VersionData.PICTURE_REGIONS])
    assert not PictureZones.paint(scan.shape, regions)[ORNAMENT_AREA].any()
