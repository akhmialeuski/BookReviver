"""Tests for the SBB network, which binarize runs with the method neural."""

from typing import TYPE_CHECKING

import numpy as np
import pytest
from PIL import Image

from bookreviver.domain.versions import VersionData
from bookreviver.plugins.cleanup.binarize import Binarize
from bookreviver.ports.processing import ProcessorSettings
from tests.harness.images.runner import run_on
from tests.harness.images.scans import SCANS_DIR
from tests.harness.models import MODELS_DIR, SBB_MISSING, SBB_MODEL

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.skipif(not SBB_MODEL.is_file(), reason=SBB_MISSING)
def test_neural_output_covers_partial_tiles(tmp_path: Path) -> None:
    """Run the pinned graph over a scan with incomplete right and bottom tiles.

    :param tmp_path: Temporary directory of the test.
    :type tmp_path: Path
    """
    processor = Binarize()
    processor.configure(ProcessorSettings(models_dir=MODELS_DIR))
    source = SCANS_DIR / 'book_clean_page.jpg'

    result = run_on(processor, source, tmp_path, {'method': 'neural', 'smooth': False})

    assert result.image is not None
    with Image.open(result.image) as actual, Image.open(source) as original:
        assert actual.size == original.size
        assert set(np.unique(np.asarray(actual.convert('L')))) == {0, 255}
    assert result.data[VersionData.METHOD] == 'neural'
