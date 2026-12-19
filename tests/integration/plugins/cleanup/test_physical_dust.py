"""Physical limits for eight-connected components on full pages and previews."""

import re
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from bookreviver.domain.errors import ConflictError
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.cleanup.despeckle import Despeckle
from bookreviver.plugins.kit.models import NOT_CONFIGURED
from tests.harness.images.runner import run_on


@pytest.mark.parametrize(('dpi', 'scale', 'factor'), [(254, 1.0, 1), (508, 1.0, 2), (508, 0.5, 1)])
def test_exact_physical_area(tmp_path: Path, dpi: int, scale: float, factor: int) -> None:
    """Remove a 0.2 mm square of dust, keeping a matching dot and a larger particle.

    :param tmp_path: Output directory.
    :type tmp_path: Path
    :param dpi: Pixels per inch of the input version.
    :type dpi: int
    :param scale: Preview factor.
    :type scale: float
    :param factor: Enlargement of the test raster.
    :type factor: int
    """
    page = Image.new('L', (200, 400), 'white')
    for x in range(20, 150, 20):
        page.paste(0, (x, 100, x + 3, 120))
        page.paste(0, (x, 94, x + 2, 96))
    page.paste(0, (180, 180, 183, 182))
    scan = page.copy()
    # More dust than text by both count and ink area.
    dust = range(10, 150, 10)
    for x in dust:
        for y in dust:
            scan.paste(0, (x, 200 + y, x + 2, 202 + y))
    size = (page.width * factor, page.height * factor)
    source = tmp_path / 'scan.png'
    scan.resize(size, Image.Resampling.NEAREST).save(source)
    output = run_on(
        Despeckle(), source, tmp_path, {'max_area_mm2': 0.04, 'strength': 1}, facts={VersionData.DPI: dpi}, scale=scale
    )
    assert output.image is not None
    assert output.data[VersionData.SPECKS] == len(dust) ** 2
    with Image.open(output.image) as cleaned:
        np.testing.assert_array_equal(cleaned.convert('L'), page.resize(size, Image.Resampling.NEAREST))


@pytest.mark.parametrize('dpi', [0, None, -1])
def test_physical_area_requires_resolution(tmp_path: Path, dpi: int | None) -> None:
    """Reject missing calibration even for an empty page.

    :param tmp_path: Processing directory.
    :type tmp_path: Path
    :param dpi: Invalid or absent calibration.
    :type dpi: int | None
    """
    source = tmp_path / 'blank.png'
    Image.new('L', (100, 100), 'white').save(source)
    with pytest.raises(ConflictError, match='DPI'):
        run_on(Despeckle(), source, tmp_path, {'max_area_mm2': 0.01}, facts={VersionData.DPI: dpi})


def test_ocr_runs_only_for_remaining_candidates(tmp_path: Path) -> None:
    """Avoid loading a model once proximity has already saved the only dot.

    :param tmp_path: Processing directory.
    :type tmp_path: Path
    """
    page = Image.new('L', (200, 400), 'white')
    page.paste(0, (20, 100, 23, 120))
    page.paste(0, (20, 94, 22, 96))

    source = tmp_path / 'dot.png'
    page.save(source)

    params = {'max_area_mm2': 0.04, 'protect_symbols': True}
    output = run_on(Despeckle(), source, tmp_path, params, facts={VersionData.DPI: 254})

    assert output.data[VersionData.SPECKS] == 0
    assert output.image is not None
    with Image.open(output.image) as result:
        np.testing.assert_array_equal(result.convert('L'), page)

    # Recognition is still mandatory if a second isolated mark might be punctuation.
    page.paste(0, (160, 30, 162, 32))
    page.save(source)
    with pytest.raises(ConflictError, match=re.escape(NOT_CONFIGURED)):
        run_on(Despeckle(), source, tmp_path, params, facts={VersionData.DPI: 254})
