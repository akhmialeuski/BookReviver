"""Test the neural ink and recognized mark options independently of default recipes."""

from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from bookreviver.app.settings import ProcessingSettings
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.cleanup.binarize import Binarize
from bookreviver.plugins.cleanup.despeckle import DespeckleParams, SpeckFinder, is_mark
from bookreviver.plugins.cleanup.sbb import MODEL_NAME
from bookreviver.ports.processing import ProcessorSettings
from tests.harness.images.runner import run_on
from tests.harness.images.scans import SCANS_DIR

MODELS = ProcessingSettings().models_dir.resolve()


@pytest.mark.parametrize('symbol', ['i', 'j', 'ё', 'й', 'ї', '…', ',', ';', ':', '!', '?'])
def test_dotted_letters_and_punctuation_have_protected_marks(symbol: str) -> None:
    """Include decomposed accents and Unicode punctuation."""
    assert is_mark(symbol)


def test_whole_component_survives_even_if_ocr_box_intersects_one_pixel() -> None:
    """Keep a connected comma but remove an equal-sized isolated stain."""
    ink = np.zeros((1000, 300), dtype=np.bool_)
    ink[60:85, 40:46] = True
    ink[80:82, 60] = True
    ink[80:82, 120] = True
    protected = np.zeros_like(ink)
    protected[80, 60] = True
    removed, count = SpeckFinder(ink, DespeckleParams(strength=3, protect_diacritics=False)).find(lambda: protected)
    expected = np.zeros_like(ink)
    expected[80:82, 120] = True
    assert count == 1
    np.testing.assert_array_equal(removed, expected)


@pytest.mark.skipif(not (MODELS / MODEL_NAME).exists(), reason='SBB weights are not installed')
def test_neural_output_covers_partial_tiles(tmp_path: Path) -> None:
    """Run the pinned graph over a scan with incomplete right and bottom tiles."""
    processor = Binarize()
    processor.configure(ProcessorSettings(models_dir=MODELS))
    source = SCANS_DIR / 'book_clean_page.jpg'
    result = run_on(processor, source, tmp_path, {'method': 'neural', 'smooth': False})
    assert result.image is not None
    with Image.open(result.image) as actual, Image.open(source) as original:
        assert actual.size == original.size
        assert set(np.unique(np.asarray(actual.convert('L')))) == {0, 255}
    assert result.data[VersionData.METHOD] == 'neural'


@pytest.mark.skipif(not (MODELS / 'sbb.onnx').exists(), reason='SBB model not installed')
def test_batching_preserves_partial_tiles(tmp_path: Path) -> None:
    """Compare dynamic batches, including an incomplete final batch, on the pinned CPU graph.

    :param tmp_path: Output directory.
    :type tmp_path: Path
    """
    processor = Binarize()
    processor.configure(ProcessorSettings(models_dir=MODELS))
    source = tmp_path / 'strip.png'
    with Image.open(SCANS_DIR / 'book_scan_on_binding.jpg') as page:
        page.crop((120, 0, 410, page.height)).save(source)
    masks = []
    for batch in (1, 2):
        output = run_on(processor, source, tmp_path, {'method': 'neural', 'smooth': False, 'patch_batch': batch})
        assert output.image is not None
        with Image.open(output.image) as binary:
            masks.append(np.asarray(binary.convert('L')))
    np.testing.assert_array_equal(masks[0], masks[1])
