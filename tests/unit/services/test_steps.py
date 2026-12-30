"""Tests for how the runner of processors stores an output, over autospec mocks of the imaging and storage ports."""

from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import ANY, call, create_autospec, patch
from uuid import uuid4

import anyio
import pytest
from attrs import evolve
from delayed_assert import assert_expectations, expect

from bookreviver.core.book import Book
from bookreviver.domain.ids import PageId
from bookreviver.domain.images import ColorMode, ImagePolicy, Rendition, RenditionInfo, Renditions
from bookreviver.domain.keys import BookKeys
from bookreviver.domain.versions import VersionScale, VersionState
from bookreviver.ports.imaging import RenditionWriter, Tiler
from bookreviver.ports.processing import StepExecutor, StepOutput
from bookreviver.ports.storage import AssetStore
from bookreviver.services.steps import StepRunner
from tests.harness.builders.domain import make_page_version

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from unittest.mock import AsyncMock, Mock

    from bookreviver.domain.keys import StorageKey

pytestmark = pytest.mark.anyio

# The image the processor made, which no test reads since the ports are mocks
OUTPUT_IMAGE: Path = Path('workdir/output.png')
WIDTH_PX: int = 640
HEIGHT_PX: int = 480


@asynccontextmanager
async def _local(key: StorageKey) -> AsyncIterator[Path]:
    """Give the path of a key as the asset store would, without a file behind it.

    :param key: Storage key asked for.
    :type key: StorageKey
    :returns: Iterator yielding the key as a relative path.
    :rtype: AsyncIterator[Path]
    """
    yield Path(key)


class Rig:
    """A runner over autospec mocks of the executor, the writer of renditions, the tiler and the asset store.

    :ivar writer: Mock of the writer of renditions, which answers with a JPEG of a fixed size.
    :ivar tiler: Mock of the tiler.
    :ivar assets: Mock of the asset store, which hands out the key of a file as its path.
    :ivar book: Mock of the book, whose asset store is ``assets``.
    :ivar runner: The runner under test.
    """

    def __init__(self) -> None:
        """Build the mocks and the runner over them."""
        self.writer: Mock = create_autospec(RenditionWriter, spec_set=True, instance=True)
        self.writer.write.return_value = RenditionInfo(width_px=WIDTH_PX, height_px=HEIGHT_PX, full=Rendition.FULL_JPEG)
        self.tiler: Mock = create_autospec(Tiler, spec_set=True, instance=True)

        self.assets: Mock = create_autospec(AssetStore, spec_set=True, instance=True)
        self.assets.writable.side_effect = _local
        self.assets.readable.side_effect = _local

        self.book: Mock = create_autospec(Book, instance=True)
        self.book.assets = self.assets

        self.runner = StepRunner(
            executor=create_autospec(StepExecutor, spec_set=True, instance=True),
            renditions=self.writer,
            tiler=self.tiler,
        )


class TestStoreOfAFullRun:
    """Tests for StepRunner.store() of a version of the full scale."""

    async def test_the_image_is_written_in_the_format_of_the_policy_and_cut_into_a_pyramid(self) -> None:
        """Verify the writer gets the image and the format the policy gives its colour, and the tiler cuts what it wrote.

        The ports are autospec mocks, so a call with other arguments than a port declares fails here.
        """
        rig = Rig()
        version = evolve(make_page_version(page_id=PageId(uuid4())), scale=VersionScale.FULL)
        output = StepOutput(image=OUTPUT_IMAGE, color_mode=ColorMode.GRAY)

        ready = await rig.runner.store(rig.book, version, output, policy=ImagePolicy.COMPACT, tiles=True)

        directory = BookKeys.version_directory(version)
        rig.assets.delete_prefix.assert_any_await(directory)
        rig.writer.write.assert_awaited_once_with(
            OUTPUT_IMAGE, Path(directory), full=Rendition.FULL_JPEG, color_mode=ColorMode.GRAY
        )

        expect(
            rig.tiler.tile.await_args_list
            == [
                call(
                    Path(BookKeys.version_rendition(ready, Rendition.FULL_JPEG)),
                    Path(BookKeys.version_rendition(ready, Rendition.TILES)),
                )
            ]
        )

        expect((ready.state, ready.tiles_ready) == (VersionState.READY, True))
        expect(ready.renditions == Renditions(ready=True, full=Rendition.FULL_JPEG))
        assert_expectations()

    async def test_a_version_that_is_not_current_gets_no_pyramid(self) -> None:
        """Verify a store asked for no tiles writes the files of the image and leaves the tiler alone."""
        rig = Rig()
        version = evolve(make_page_version(page_id=PageId(uuid4())), scale=VersionScale.FULL)
        output = StepOutput(image=OUTPUT_IMAGE, color_mode=ColorMode.BILEVEL)

        ready = await rig.runner.store(rig.book, version, output, policy=ImagePolicy.COMPACT, tiles=False)

        expect(
            rig.writer.write.await_args
            == call(OUTPUT_IMAGE, ANY, full=Rendition.FULL_PNG, color_mode=ColorMode.BILEVEL)
        )
        expect(not rig.tiler.tile.called)
        expect(not ready.tiles_ready)
        assert_expectations()


class TestStoreOfAPreview:
    """Tests for StepRunner.store() of a version of the preview scale."""

    @patch.object(anyio.Path, 'mkdir', autospec=True)
    async def test_the_tiler_shrinks_the_image_into_the_preview_file_alone(self, mkdir: AsyncMock) -> None:
        """Verify a preview is one call of ``preview`` on the tiler, with no other file written and no pyramid cut.

        :param mkdir: Mock of the creation of the directory, which the runner makes itself for a preview.
        :type mkdir: AsyncMock
        """
        rig = Rig()
        version = evolve(make_page_version(page_id=PageId(uuid4())), scale=VersionScale.PREVIEW)
        output = StepOutput(image=OUTPUT_IMAGE, color_mode=ColorMode.GRAY)

        ready = await rig.runner.store(rig.book, version, output, policy=ImagePolicy.COMPACT, tiles=True)

        directory = Path(BookKeys.version_directory(version))
        expect(mkdir.await_args_list == [call(anyio.Path(directory))])
        expect(rig.tiler.mock_calls == [call.preview(OUTPUT_IMAGE, directory / Rendition.PREVIEW)])
        expect(not rig.writer.write.called)
        expect((ready.renditions, ready.tiles_ready) == (Renditions(ready=True), False))
        assert_expectations()
