"""Refresh the model around exact corrections across full and preview layouts."""

from pathlib import Path
from unittest.mock import patch

import pytest
from attrs import evolve
from PIL import Image

from bookreviver.domain.geometry import LayoutRegion, Rect, Regions
from bookreviver.domain.layout import BlockKind
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.kit.heron import Block
from bookreviver.plugins.layout.blocks import Layout
from bookreviver.ports.processing import FULL_SCALE
from tests.harness.images.runner import run_on

DETECT = 'bookreviver.plugins.layout.blocks.detect'
SCAN_SIZE = (320, 400)
OLD = Rect(left=16, top=20, width=160, height=40)
CORRECTION = Rect(left=20.25, top=100.5, width=120, height=60)
LOWER = Rect(left=16, top=240, width=180, height=60)
PAGE_NUMBER = LayoutRegion(kind='page_number', rect=CORRECTION, source=OLD)
SCORE = 0.9
PREVIEW = 0.5
EDGE = Rect(left=16, top=60, width=160, height=20)


@pytest.mark.parametrize('scale', [FULL_SCALE, PREVIEW])
def test_partial_correction_is_stable_across_detection_runs(tmp_path: Path, scale: float) -> None:
    """Replace a moved picture and refresh the remaining text, image and order.

    :param tmp_path: Temporary scan and masks.
    :type tmp_path: Path
    :param scale: Preview or actual page.
    :type scale: float
    """
    image = tmp_path / 'scan.png'
    Image.new('RGB', [round(side * scale) for side in SCAN_SIZE], 'white').save(image)

    edit = Regions(blocks=(PAGE_NUMBER,), refresh_blocks=True)
    restored = Regions.from_data(edit.to_data())
    assert restored.scaled(scale).scaled(1 / scale) == edit

    stale = Block(BlockKind.PICTURE, OLD.scaled(scale), SCORE)
    adjacent = Block(BlockKind.TEXT, EDGE.scaled(scale), SCORE)
    shifted = Block(BlockKind.PICTURE, CORRECTION.scaled(scale), SCORE)
    fresh = Block(BlockKind.PICTURE, LOWER.scaled(scale), SCORE)

    with patch(DETECT, side_effect=[[stale, adjacent, shifted], [fresh, stale, adjacent]]) as model:
        before = run_on(Layout(), image, tmp_path, {'overlap': 0}, edit=restored, scale=scale)
        after = run_on(Layout(), image, tmp_path, edit=restored, scale=scale)

    assert model.call_count == 2

    text = {'kind': adjacent.kind, 'rect': EDGE.to_data(), 'score': SCORE}
    picture = {'kind': fresh.kind, 'rect': LOWER.to_data(), 'score': SCORE}
    assert before.data[VersionData.BLOCKS] == [text, PAGE_NUMBER.to_data()]
    assert before.data[VersionData.ZONES] == []
    assert after.data[VersionData.BLOCKS] == [text, PAGE_NUMBER.to_data(), picture]
    assert after.data[VersionData.ZONES] == [fresh.zone().scaled(1 / scale).to_data()]


def test_pins_sharing_a_preview_pixel_keep_their_original_frames(tmp_path: Path) -> None:
    """Manual regions cannot suppress one another or lose fractional edges.

    :param tmp_path: Working folder.
    :type tmp_path: Path
    """
    image = tmp_path / 'preview.png'
    Image.new('RGB', SCAN_SIZE, 'white').save(image)
    second = evolve(PAGE_NUMBER, rect=evolve(CORRECTION, left=20.5), source=None)
    pins = Regions(blocks=(PAGE_NUMBER, second), refresh_blocks=True)
    with patch(DETECT, return_value=[]):
        output = run_on(Layout(), image, tmp_path, edit=Regions.from_data(pins.to_data()), scale=PREVIEW)
    assert output.data[VersionData.BLOCKS] == [PAGE_NUMBER.to_data(), second.to_data()]
