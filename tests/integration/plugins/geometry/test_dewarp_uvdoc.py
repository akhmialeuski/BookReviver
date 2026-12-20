"""Tests for geometry.dewarp with the UVDoc network, which are skipped where the model has not been downloaded.

The model is a download of the processor and is not kept in the repository, so these tests look for it in the models
directory the settings name and skip with the reason when it is not there. A test never downloads it, since a test must
not need the network. The model is downloaded the first time a page is dewarped by the method in an application that has
the network, after which these tests run.
"""

import json
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import pytest
from delayed_assert import assert_expectations, expect
from PIL import Image

from bookreviver.domain.stages import ReviewReason
from bookreviver.domain.step_settings import DewarpMethod
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.geometry.dewarp import KEPT_SOURCE, Dewarp
from bookreviver.plugins.geometry.mesh_warp import FlatteningField
from bookreviver.ports.processing import ProcessorSettings
from tests.harness.images.runner import run_on
from tests.harness.images.samples import save, text_page
from tests.harness.images.scans import SCANS_DIR
from tests.harness.images.synthetic import bend_columns
from tests.harness.models import HERON_MISSING, HERON_MODEL, MODELS_DIR, UVDOC_GRAPH, UVDOC_MISSING

if TYPE_CHECKING:
    from bookreviver.core.plugins import Processor
    from bookreviver.domain.images import ColorMode
    from bookreviver.plugins.kit.cv_image import Samples

CLEAN_PAGE: Path = SCANS_DIR / 'book_clean_page.jpg'
# The depth of the bend the page is given, in pixels for each thousand of its width
BEND_PX: float = 30.0
GRID_SHAPE: tuple[int, int, int] = (45, 31, 2)
PAGE_NAME: str = 'page.png'
ENCODING: str = 'utf-8'
METHOD: str = 'method'
MIN_BEND: str = 'min_bend'
VERIFY_TEXT: str = 'verify_text'
NO_LEAST_BEND: int = 0
# The parameters of the method, whose least bend is zero so that a page is remapped whatever the network found
UVDOC_PARAMS: dict[str, object] = {METHOD: DewarpMethod.UVDOC, MIN_BEND: NO_LEAST_BEND}
# The size of the flat page of text drawn for a test, in pixels
FLAT_PAGE_PX: tuple[int, int] = (1000, 1200)
COMPARE_METHODS: str = 'compare_methods'
AUTO_GUTTER: str = 'auto_gutter'
SEPARATE_DIAGONALS: str = 'separate_diagonals'
VERIFICATION_COLUMNS: str = 'verification_columns'
# No count of columns given, so the step takes the columns of the layout
BY_THE_LAYOUT: int = 0
GRID: str = 'grid'
# A page photographed on its binding, and the rows of text the step verifies on it
BINDING_SCAN: Path = SCANS_DIR / 'book_scan_on_binding.jpg'
BINDING_LINES: int = 31
# A spread of the 1880s with one column on each page
HISTORICAL_SPREAD: Path = SCANS_DIR / 'spread_1880s.jpg'
SPREAD_COLUMNS: int = 2

pytestmark = pytest.mark.skipif(not UVDOC_GRAPH.is_file(), reason=UVDOC_MISSING)


@pytest.fixture
def fx_uvdoc() -> Processor:
    """Build the dewarping processor with the models directory of the settings.

    :returns: The processor ``geometry.dewarp``.
    :rtype: Processor
    """
    processor = Dewarp()
    processor.configure(ProcessorSettings(models_dir=MODELS_DIR))
    return processor


class TestDewarpUvDoc:
    """Tests for Dewarp with the method uvdoc."""

    def test_a_bent_page_of_a_book_is_remapped_by_the_network(self, fx_uvdoc: Processor, tmp_path: Path) -> None:
        """Verify the network gives a grid, the page keeps its size, and the mesh file holds the 45 by 31 grid.

        The least bend is zero so that the page is remapped whatever the network found, since how straight a network
        makes a page is a matter of the network and not of this step.

        :param fx_uvdoc: The processor under test.
        :type fx_uvdoc: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        with Image.open(CLEAN_PAGE) as page:
            bent, _ = bend_columns(np.asarray(page.convert('L'), dtype=np.uint8), BEND_PX)
        path = save(Image.fromarray(bent), tmp_path / PAGE_NAME)

        output = run_on(fx_uvdoc, path, tmp_path, UVDOC_PARAMS)

        assert output.image is not None
        assert output.mesh is not None
        with Image.open(output.image) as result:
            expect(result.size == (bent.shape[1], bent.shape[0]))

        grid = np.array(json.loads(output.mesh.read_text(encoding=ENCODING))[GRID])
        expect(grid.shape == GRID_SHAPE)
        expect(output.data[VersionData.SKIPPED] is False)
        expect(output.data[VersionData.BEND] >= 0)

        # The network follows no lines, so it has nothing to count and no residual to tell
        expect(VersionData.RESIDUAL not in output.data)
        expect(VersionData.MESH not in output.data)
        assert_expectations()

    def test_a_second_page_is_dewarped_by_the_network_that_is_loaded_already(
        self, fx_uvdoc: Processor, tmp_path: Path
    ) -> None:
        """Verify a second page gives the same grid for the same picture, with no download and no second load.

        :param fx_uvdoc: The processor under test.
        :type fx_uvdoc: Processor
        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        with Image.open(CLEAN_PAGE) as page:
            path = save(page.convert('L'), tmp_path / PAGE_NAME)
        first = run_on(fx_uvdoc, path, tmp_path, UVDOC_PARAMS)
        second = run_on(fx_uvdoc, path, tmp_path, UVDOC_PARAMS)
        assert first.mesh is not None
        assert second.mesh is not None
        assert first.mesh.read_text(encoding=ENCODING) == second.mesh.read_text(encoding=ENCODING)

    @pytest.mark.parametrize('scan', [CLEAN_PAGE, SCANS_DIR / 'book_scan_on_binding.jpg'])
    def test_verified_text_keeps_scans_the_network_would_bend(
        self, fx_uvdoc: Processor, tmp_path: Path, scan: Path
    ) -> None:
        """Verify a prediction that disturbs the printed rows is discarded before writing the mesh.

        :param fx_uvdoc: Processor with the pinned model.
        :type fx_uvdoc: Processor
        :param tmp_path: Directory for the output.
        :type tmp_path: Path
        :param scan: Page with nearly level lines.
        :type scan: Path
        """
        output = run_on(fx_uvdoc, scan, tmp_path, {**UVDOC_PARAMS, VERIFY_TEXT: True})
        expect(output.image == scan)
        expect(output.review is not None)
        expect(output.data[VersionData.SKIPPED] is True)
        expect(output.mesh is None)
        assert_expectations()

    def test_a_flat_page_the_methods_cannot_straighten_is_left_as_it_was(
        self, fx_uvdoc: Processor, tmp_path: Path
    ) -> None:
        """Verify the comparison keeps a flat page with the reason that the step left it, never that it is still bent.

        :param fx_uvdoc: Processor with the pinned model.
        :type fx_uvdoc: Processor
        :param tmp_path: Directory for the output.
        :type tmp_path: Path
        """
        path = save(text_page(*FLAT_PAGE_PX), tmp_path / PAGE_NAME)

        output = run_on(fx_uvdoc, path, tmp_path, {METHOD: DewarpMethod.UVDOC, COMPARE_METHODS: True})

        expect(output.review is ReviewReason.NOT_APPLIED)
        expect(output.data[VersionData.SKIPPED] is True)
        expect(output.mesh is None)
        assert_expectations()

    def test_auto_uses_the_lowest_verified_row_error(
        self, fx_uvdoc: Processor, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify that each field is rendered only once, including the winning candidate.

        :param fx_uvdoc: Configured geometry processor.
        :type fx_uvdoc: Processor
        :param tmp_path: Working directory.
        :type tmp_path: Path
        :param monkeypatch: Record calls to the actual interpolation implementation.
        :type monkeypatch: pytest.MonkeyPatch
        """
        rendered: list[FlatteningField] = []
        remap = FlatteningField.remap

        def record(field: FlatteningField, image: Samples, color_mode: ColorMode) -> Samples:
            """Note the field that renders the page, then render it as the step does.

            :param field: The field the page is rendered with.
            :type field: FlatteningField
            :param image: The page.
            :type image: Samples
            :param color_mode: The colours of the page.
            :type color_mode: ColorMode
            :returns: The rendered page.
            :rtype: Samples
            """
            rendered.append(field)
            return remap(field, image, color_mode)

        monkeypatch.setattr(FlatteningField, 'remap', record)
        output = run_on(fx_uvdoc, CLEAN_PAGE, tmp_path, {**UVDOC_PARAMS, COMPARE_METHODS: True})
        scores = output.data[VersionData.DEWARP_RMS]
        assert output.data[VersionData.DEWARP_CHOICE] == min(scores, key=scores.__getitem__) == DewarpMethod.TEXT_LINES
        assert rendered
        assert len(rendered) == len({id(field) for field in rendered})

    def test_verified_binding_rows(self, fx_uvdoc: Processor, tmp_path: Path) -> None:
        """Require a verified improvement on the scan with a diagonal contact after rendering.

        :param fx_uvdoc: Configured model comparison.
        :type fx_uvdoc: Processor
        :param tmp_path: Output folder.
        :type tmp_path: Path
        """
        params = {**UVDOC_PARAMS, COMPARE_METHODS: True, AUTO_GUTTER: True, SEPARATE_DIAGONALS: True}

        output = run_on(fx_uvdoc, BINDING_SCAN, tmp_path, params)

        assert output.mesh is not None
        assert output.data[VersionData.LINES] == BINDING_LINES
        scores = output.data[VersionData.DEWARP_RMS]
        assert scores[output.data[VersionData.DEWARP_CHOICE]] < scores[KEPT_SOURCE]

    @pytest.mark.skipif(not HERON_MODEL.is_file(), reason=HERON_MISSING)
    def test_heron_columns_on_historical_spread(self, fx_uvdoc: Processor, tmp_path: Path) -> None:
        """Protect both sides of a real spread during automatic selection.

        :param fx_uvdoc: Configured geometry processor.
        :type fx_uvdoc: Processor
        :param tmp_path: Page output directory.
        :type tmp_path: Path
        """
        params = {
            **UVDOC_PARAMS,
            VERIFICATION_COLUMNS: BY_THE_LAYOUT,
            COMPARE_METHODS: True,
            SEPARATE_DIAGONALS: True,
            AUTO_GUTTER: True,
        }

        output = run_on(fx_uvdoc, HISTORICAL_SPREAD, tmp_path, params)

        counts = output.data[VersionData.DEWARP_COLUMN_LINES]
        assert len(counts) == SPREAD_COLUMNS
        assert min(counts) > 0

        scores = output.data[VersionData.DEWARP_RMS]
        assert DewarpMethod.TEXT_LINES not in scores
        assert output.data[VersionData.DEWARP_CHOICE] == DewarpMethod.UVDOC
        assert scores[DewarpMethod.UVDOC] < scores[KEPT_SOURCE]

        assert output.mesh is not None
        grid = np.array(json.loads(output.mesh.read_text(encoding=ENCODING))[GRID])
        with Image.open(HISTORICAL_SPREAD) as source:
            assert grid[:, 0, 0].max() <= 0
            assert grid[:, -1, 0].min() >= source.width - 1
            assert grid[0, :, 1].max() <= 0
            assert grid[-1, :, 1].min() >= source.height - 1
