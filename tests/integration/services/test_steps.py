"""Tests for the runner of processors: running a step and storing its output as the files of a version."""

from typing import TYPE_CHECKING
from unittest.mock import ANY, Mock, call, patch

import pytest
from attrs import evolve
from delayed_assert import assert_expectations, expect

from bookreviver.api.schemas.iiif import IIIF_INFO_FILE
from bookreviver.core.book import Book
from bookreviver.core.plugins import ProcessorCatalog
from bookreviver.domain.errors import ConflictError, NotFoundError
from bookreviver.domain.geometry import TransformKind
from bookreviver.domain.images import ColorMode, ImagePolicy, Rendition, Renditions
from bookreviver.domain.keys import BookKeys
from bookreviver.domain.stages import ReviewReason, Stage
from bookreviver.domain.versions import VersionScale, VersionState
from bookreviver.plugins.split.split_none import SplitNone
from bookreviver.ports.persistence import BookDatabase
from bookreviver.ports.processing import StepOutput
from bookreviver.ports.storage import BookDirectory
from bookreviver.services.steps import StepRun, StepRunner
from tests.harness.adapters.imaging import vips_renditions, vips_tiler
from tests.harness.adapters.storage import book_directory
from tests.harness.builders.domain import (
    EPOCH,
    PAGE_HEIGHT_PX,
    PAGE_WIDTH_PX,
    directory_of,
    make_page,
    make_scan,
    make_source,
    new_book_id,
)
from tests.harness.builders.page_services import make_base_versions
from tests.harness.fakes.in_process_executor import InProcessStepExecutor
from tests.harness.fakes.processors import FakeProcessor
from tests.harness.images.documents import JPEG_FORMAT, gray_jpeg, image_format

if TYPE_CHECKING:
    from pathlib import Path

    from bookreviver.domain.sources import Scan
    from bookreviver.domain.versions import PageVersion
    from tests.harness.adapters.recording_events import RecordingEventBus
    from tests.harness.adapters.storage import SharedBookDirectories

pytestmark = pytest.mark.anyio

# The full image of the scan, a gray JPEG of the size the scan of the rig says it has
IMAGE: bytes = gray_jpeg((PAGE_WIDTH_PX, PAGE_HEIGHT_PX))
MASK_BYTES: bytes = b'mask'
MESH_BYTES: bytes = b'{"grid":[]}'


def _ready_scan() -> Scan:
    """Build a scan of a book whose images are cut.

    :returns: The scan, a gray JPEG.
    :rtype: Scan
    """
    source = make_source()
    scan = make_scan(source=source, number=0)
    return evolve(scan, renditions=Renditions(ready=True))


class Rig:
    """A runner of processors over a local asset store, with the libvips writer and tiler the application builds.

    :ivar book_id: Identifier of the book of the scan.
    :ivar book: The book of the scan, whose asset store the runner stores files in.
    :ivar assets: The asset store of the book.
    :ivar runner: The runner under test.
    :ivar tiler: The libvips tiler.
    :ivar writer: The libvips writer of renditions.
    :ivar fake: The fake processor the catalogue offers beside ``split.none``.
    :ivar scan: A scan whose ``full`` image is not stored yet.
    :ivar version: The pending base version of a page shown from the scan.
    """

    def __init__(self, files: SharedBookDirectories) -> None:
        """Build the runner over the stores of a new book of the test.

        :param files: Opens the source store and the asset store of a book of the test.
        :type files: SharedBookDirectories
        """
        self.book_id = new_book_id()
        BookDirectory.register(files.open)
        BookDatabase.register(lambda _dir_name: Mock(spec=BookDatabase))
        self.book = Book(directory_of(self.book_id))
        self.assets = self.book.assets

        self.tiler = vips_tiler()
        self.writer = vips_renditions()
        self.fake = FakeProcessor()
        self.runner = StepRunner(
            executor=InProcessStepExecutor(ProcessorCatalog([SplitNone(), self.fake])),
            renditions=self.writer,
            tiler=self.tiler,
        )

        self.scan = _ready_scan()
        page = make_page(scan=self.scan)
        self.version = make_base_versions().split_none(
            page=page, scan=self.scan, state=VersionState.PENDING, moment=EPOCH
        )

    async def store_scan(self) -> None:
        """Store the ``full`` image of the scan."""
        async with self.assets.writable(BookKeys.scan_rendition(self.scan, Rendition.FULL_JPEG)) as path:
            path.write_bytes(IMAGE)

    def split_none(self) -> StepRun:
        """Build the run of ``split.none`` on the scan.

        :returns: The run.
        :rtype: StepRun
        """
        return StepRun(
            processor_key='split.none',
            params={},
            input_data=self.scan.facts.as_data(),
            image=BookKeys.scan_rendition(self.scan, Rendition.FULL_JPEG),
        )

    async def make(self, version: PageVersion | None = None, *, tiles: bool = True) -> PageVersion:
        """Run ``split.none`` and store its output as the files of a version.

        :param version: The version to make, or None for the rig's pending one.
        :type version: PageVersion | None
        :param tiles: Whether to cut the pyramid too.
        :type tiles: bool
        :returns: The version as ready.
        :rtype: PageVersion
        """
        async with self.runner.execute(self.book, self.split_none()) as result:
            return await self.runner.store(
                self.book,
                version or self.version,
                result.outputs[0],
                policy=ImagePolicy.COMPACT,
                tiles=tiles,
            )


@pytest.fixture
def fx_step_rig(fx_directories: SharedBookDirectories, fx_book_parts: RecordingEventBus) -> Rig:
    """Build the rig over the test's stores of the books.

    :param fx_directories: Opens the source store and the asset store of a book of the test.
    :type fx_directories: SharedBookDirectories
    :param fx_book_parts: The bus and the job board registered as the parts of the books, which the book of the rig opens.
    :type fx_book_parts: RecordingEventBus
    :returns: The rig.
    :rtype: Rig
    """
    del fx_book_parts
    return Rig(fx_directories)


class TestStore:
    """Tests for StepRunner.execute() and StepRunner.store()."""

    async def test_version_holds_its_own_copy_of_the_image_and_its_other_files(
        self, fx_step_rig: Rig, fx_storage_root: Path
    ) -> None:
        """Verify the version has the image of the scan, a preview, a thumbnail and a pyramid cut from the copy.

        :param fx_step_rig: The runner and what it works on.
        :type fx_step_rig: Rig
        :param fx_storage_root: Storage root of the test.
        :type fx_storage_root: Path
        """
        await fx_step_rig.store_scan()
        tiler = fx_step_rig.tiler
        with patch.object(tiler, 'tile', autospec=True, side_effect=tiler.tile) as tile:
            ready = await fx_step_rig.make()

        directory = book_directory(fx_storage_root, fx_step_rig.book_id) / BookKeys.version_directory(ready)

        expect((directory / Rendition.FULL_JPEG).read_bytes() == IMAGE)
        expect(image_format(directory / Rendition.PREVIEW) == JPEG_FORMAT)
        expect((directory / Rendition.TILES / IIIF_INFO_FILE).is_file())
        expect(tile.await_args_list == [call(directory / Rendition.FULL_JPEG, ANY)])

        expect((ready.state, ready.tiles_ready) == (VersionState.READY, True))
        expect(ready.renditions == Renditions(ready=True, full=Rendition.FULL_JPEG))
        assert_expectations()

    async def test_data_and_transform_come_from_the_output(self, fx_step_rig: Rig) -> None:
        """Verify the version records the size of the scan in its data, as the plugin wrote it.

        :param fx_step_rig: The runner and what it works on.
        :type fx_step_rig: Rig
        """
        await fx_step_rig.store_scan()
        ready = await fx_step_rig.make()
        facts = fx_step_rig.scan.facts
        assert dict(ready.data) == {'width_px': facts.width_px, 'height_px': facts.height_px}

    @pytest.mark.parametrize('review', [None, ReviewReason.LOW_CONFIDENCE, ReviewReason.NOT_APPLIED])
    async def test_review_mark_comes_from_the_output_as_it_is(
        self, fx_step_rig: Rig, review: ReviewReason | None
    ) -> None:
        """Verify the version carries the mark its processor gave, or none, and the service reads nothing of ``data``.

        :param fx_step_rig: The runner and what it works on.
        :type fx_step_rig: Rig
        :param review: Mark the output of the step carries.
        :type review: ReviewReason | None
        """
        await fx_step_rig.store_scan()
        async with fx_step_rig.runner.execute(fx_step_rig.book, fx_step_rig.split_none()) as result:
            marked = evolve(result.outputs[0], review=review)
            ready = await fx_step_rig.runner.store(
                fx_step_rig.book, fx_step_rig.version, marked, policy=ImagePolicy.COMPACT, tiles=False
            )
        assert ready.review is review

    async def test_replaces_what_an_earlier_attempt_left_in_the_directory(
        self, fx_step_rig: Rig, fx_storage_root: Path
    ) -> None:
        """Verify a second run removes the first one's files first, since a stored file is never replaced.

        :param fx_step_rig: The runner and what it works on.
        :type fx_step_rig: Rig
        :param fx_storage_root: Storage root of the test.
        :type fx_storage_root: Path
        """
        await fx_step_rig.store_scan()
        await fx_step_rig.make()
        ready = await fx_step_rig.make()
        assert (
            book_directory(fx_storage_root, fx_step_rig.book_id)
            / BookKeys.version_directory(ready)
            / Rendition.FULL_JPEG
        ).read_bytes() == IMAGE

    async def test_pyramid_is_left_out_when_not_asked_for(self, fx_step_rig: Rig, fx_storage_root: Path) -> None:
        """Verify a version that is not current gets no pyramid, and cutting it later marks it.

        :param fx_step_rig: The runner and what it works on.
        :type fx_step_rig: Rig
        :param fx_storage_root: Storage root of the test.
        :type fx_storage_root: Path
        """
        await fx_step_rig.store_scan()
        ready = await fx_step_rig.make(tiles=False)
        directory = book_directory(fx_storage_root, fx_step_rig.book_id) / BookKeys.version_directory(ready)
        cut = await fx_step_rig.runner.cut_tiles(fx_step_rig.book, ready)

        expect((ready.tiles_ready, cut.tiles_ready) == (False, True))
        expect((directory / Rendition.TILES / IIIF_INFO_FILE).is_file())
        assert_expectations()

    async def test_preview_run_stores_the_preview_file_alone(self, fx_step_rig: Rig, fx_storage_root: Path) -> None:
        """Verify a version of the preview scale holds ``preview.jpg`` and nothing else.

        :param fx_step_rig: The runner and what it works on.
        :type fx_step_rig: Rig
        :param fx_storage_root: Storage root of the test.
        :type fx_storage_root: Path
        """
        await fx_step_rig.store_scan()
        version = evolve(
            fx_step_rig.version, scale=VersionScale.PREVIEW, id=type(fx_step_rig.version.id)('0123456789abcdef')
        )
        ready = await fx_step_rig.make(version)
        directory = book_directory(fx_storage_root, fx_step_rig.book_id) / BookKeys.version_directory(ready)
        expect(sorted(entry.name for entry in directory.iterdir()) == [Rendition.PREVIEW])
        expect(
            (ready.state, ready.tiles_ready, ready.renditions) == (VersionState.READY, False, Renditions(ready=True))
        )
        assert_expectations()

    async def test_step_that_fails_publishes_nothing(self, fx_step_rig: Rig, fx_storage_root: Path) -> None:
        """Verify an error inside the store leaves no directory, so the version can be made again.

        :param fx_step_rig: The runner and what it works on.
        :type fx_step_rig: Rig
        :param fx_storage_root: Storage root of the test.
        :type fx_storage_root: Path
        """
        await fx_step_rig.store_scan()
        output = StepOutput(image=None, color_mode=ColorMode.GRAY)

        class StoreFailedError(Exception):
            """Raised in the middle of the store."""

        with pytest.raises(StoreFailedError):
            async with fx_step_rig.assets.writable(BookKeys.version_directory(fx_step_rig.version)):
                raise StoreFailedError
        await fx_step_rig.runner.store(
            fx_step_rig.book, fx_step_rig.version, output, policy=ImagePolicy.COMPACT, tiles=False
        )
        directory = book_directory(fx_storage_root, fx_step_rig.book_id) / BookKeys.version_directory(
            fx_step_rig.version
        )
        assert directory.is_dir()

    async def test_mesh_of_a_step_is_stored_and_named_by_the_transform_of_the_version(
        self, fx_step_rig: Rig, fx_storage_root: Path, tmp_path: Path
    ) -> None:
        """Verify a mesh file is stored beside the image, and the transform names it by the key it is stored under.

        The step cannot know where its mesh goes, so it leaves the transform to the runner.

        :param fx_step_rig: The runner and what it works on.
        :type fx_step_rig: Rig
        :param fx_storage_root: Storage root of the test.
        :type fx_storage_root: Path
        :param tmp_path: Temporary directory of the test, where the step wrote its mesh.
        :type tmp_path: Path
        """
        await fx_step_rig.store_scan()
        mesh = tmp_path / 'mesh.json'
        mesh.write_bytes(MESH_BYTES)
        async with fx_step_rig.runner.execute(fx_step_rig.book, fx_step_rig.split_none()) as result:
            ready = await fx_step_rig.runner.store(
                fx_step_rig.book,
                fx_step_rig.version,
                evolve(result.outputs[0], mesh=mesh),
                policy=ImagePolicy.COMPACT,
                tiles=False,
            )
        directory = book_directory(fx_storage_root, fx_step_rig.book_id) / BookKeys.version_directory(ready)
        expect((directory / Rendition.MESH).read_bytes() == MESH_BYTES)
        expect(ready.transform.kind is TransformKind.MESH)
        expect(ready.transform.mesh_key == BookKeys.version_rendition(ready, Rendition.MESH))
        assert_expectations()

    async def test_a_version_without_a_mesh_keeps_the_transform_of_its_step(
        self, fx_step_rig: Rig, fx_storage_root: Path
    ) -> None:
        """Verify a step that writes no mesh gets no mesh file and keeps its own transform.

        :param fx_step_rig: The runner and what it works on.
        :type fx_step_rig: Rig
        :param fx_storage_root: Storage root of the test.
        :type fx_storage_root: Path
        """
        await fx_step_rig.store_scan()
        ready = await fx_step_rig.make()
        expect(
            not (
                book_directory(fx_storage_root, fx_step_rig.book_id)
                / BookKeys.version_directory(ready)
                / Rendition.MESH
            ).exists()
        )
        expect(ready.transform.kind is TransformKind.IDENTITY)
        assert_expectations()

    async def test_unknown_processor_is_not_found(self, fx_step_rig: Rig) -> None:
        """Reject a run of a processor the catalogue does not have.

        :param fx_step_rig: The runner and what it works on.
        :type fx_step_rig: Rig
        """
        with pytest.raises(NotFoundError):
            async with fx_step_rig.runner.execute(
                fx_step_rig.book, StepRun(processor_key='geometry.missing', params={}, input_data={})
            ):
                pass

    async def test_pyramid_of_a_version_without_an_image_is_a_conflict(self, fx_step_rig: Rig) -> None:
        """Reject cutting the pyramid of a version that has no ready image.

        :param fx_step_rig: The runner and what it works on.
        :type fx_step_rig: Rig
        """
        with pytest.raises(ConflictError, match='no image'):
            await fx_step_rig.runner.cut_tiles(
                fx_step_rig.book, evolve(fx_step_rig.version, renditions=None, stage=Stage.PAGE_SPLIT)
            )
