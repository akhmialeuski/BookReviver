"""Check artwork exclusions throughout the illumination filters and the colour estimate."""

from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from bookreviver.domain.geometry import Rect, Regions
from bookreviver.domain.layout import BlockKind
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.background.paper import Paper, PaperParams, restore
from bookreviver.plugins.kit.heron import Block
from tests.harness.images.runner import run_on


@pytest.mark.parametrize('surface', ['book', 'page', 'texture', 'white', 'sample'])
@pytest.mark.parametrize('edge', [True, False])
def test_artwork_cannot_change_surrounding_paper(tmp_path: Path, surface: str, *, edge: bool) -> None:
    """Compare the entire exposed paper as the artwork changes from black to white.

    :param tmp_path: Directory for files.
    :type tmp_path: Path
    :param surface: Target paper mode.
    :type surface: str
    :param edge: Use finite-domain closing at the scan boundary.
    :type edge: bool
    """
    source = tmp_path / 'page.png'
    zone = Block(BlockKind.PICTURE, Rect(left=0, top=0, width=90, height=160), None).zone()
    facts = {VersionData.PICTURE_REGIONS.value: Regions(zones=(zone,)).to_data()}

    results = []
    for colour in ('black', 'white', '#fa1270'):
        scan = Image.new('RGB', (200, 160), '#f7dda4')
        scan.paste(colour, (0, 0, 90, 160))
        scan.paste('#59462a', (90, 60, 95, 120))
        scan.save(source)

        params = {'surface': surface, 'span': 31, 'edge_ink': edge}
        output = run_on(Paper(), source, tmp_path, params, facts=facts)
        assert output.image is not None
        with Image.open(output.image) as page:
            np.testing.assert_array_equal(np.asarray(page)[:, :90], np.asarray(scan)[:, :90])
            results.append(np.asarray(page)[:, 90:])
            if surface in {'book', 'page', 'texture'}:
                assert output.data[VersionData.PAPER_SAMPLE] == '#f7dda4'
                np.testing.assert_array_equal(page, scan)

    for candidate in results[1:]:
        np.testing.assert_array_equal(candidate, results[0])


def test_cleared_margins_keep_fractional_frame(tmp_path: Path) -> None:
    """Keep a stroke on both edges of a fractional manual frame.

    :param tmp_path: Directory for files.
    :type tmp_path: Path
    """
    source = tmp_path / 'fractional.png'
    scan = Image.new('RGB', (100, 100), 'white')
    scan.paste('black', (9, 40, 12, 60))
    scan.paste('black', (88, 40, 91, 60))
    scan.save(source)
    frame = Rect(left=10.75, top=20, width=78.5, height=60)
    output = run_on(
        Paper(), source, tmp_path, {'clear_margins': True}, facts={VersionData.CONTENT_FRAME: frame.to_data()}
    )
    assert output.image is not None
    expected = Image.new('RGB', scan.size, 'white')
    expected.paste('black', (10, 40, 12, 60))
    expected.paste('black', (88, 40, 90, 60))
    with Image.open(output.image) as result:
        np.testing.assert_array_equal(result, expected)


@pytest.mark.parametrize('count', [1, 2, 127, 128, 255, 256])
def test_histogram_median_matches_sorted_samples(count: int) -> None:
    """Include even populations, repeated tones, extremes and a strided view.

    :param count: Number of unmasked samples.
    :type count: int
    """
    values = np.arange(256, dtype=np.uint8).reshape(16, 16)
    image = np.stack([values, 255 - values, values % 3], axis=-1)[:, ::-1]
    mask = np.asarray(values >= count, dtype=np.uint8)
    expected = np.median(image[mask == 0], axis=0).astype(np.uint8)
    _, tone, _ = restore(image, mask, PaperParams(span=1), 1.0)
    np.testing.assert_array_equal(tone, expected)
