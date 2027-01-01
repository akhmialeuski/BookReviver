"""Tests for what only the local storage adapters promise: the directory layout of the uploads, sources and assets."""

import io
import shutil
import zipfile
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock
from uuid import uuid4

import anyio
import pytest
from delayed_assert import assert_expectations, expect

from bookreviver.adapters.storage import LocalAssetStore, LocalBookDirectory, local
from bookreviver.domain.errors import ConflictError, NotFoundError
from bookreviver.domain.ids import BookId, JobId, PageId, SourceId
from bookreviver.domain.images import Rendition
from bookreviver.domain.keys import BookKeys
from tests.harness.adapters.storage import WriterFailedError, abandon_write, upload
from tests.harness.builders.domain import directory_of, make_page_version

if TYPE_CHECKING:
    from pathlib import Path

    from bookreviver.domain.ids import StorageKey
    from bookreviver.ports.storage import SourceStore

pytestmark = pytest.mark.anyio

BOOK_ID: BookId = BookId(uuid4())
OTHER_BOOK_ID: BookId = BookId(uuid4())
# The directory of the book under the storage root, as the local stores lay it out
BOOK_DIRECTORY: str = f'books/{BOOK_ID}'
JOB_ID: JobId = JobId(uuid4())
SOURCE_ID: SourceId = SourceId(uuid4())
PAGE_NAME: str = 'page.png'
PAGE_CONTENT: bytes = b'page'
# A folder beside the books, and the folder of an upload that links to it
OUTSIDE_FOLDER: str = 'outside'
LINKED_FOLDER: str = 'linked'
SOURCE_TAKEN: str = 'Another source was published under this identifier first.'
MAX_BYTES: int = 1024
ARCHIVED_FILES: tuple[str, ...] = (BookKeys.DATABASE, 'sources/first/page.png')
DISK_FULL: str = 'No space left on device'
FILE_KEY: StorageKey = BookKeys.version_rendition(make_page_version(page_id=PageId(uuid4())), Rendition.FULL_JPEG)


def _sources(root: Path, book_id: BookId = BOOK_ID) -> SourceStore:
    """Open the source store of a book under a storage root, as the local directory of the book hands it out.

    :param root: The storage root.
    :type root: Path
    :param book_id: The book.
    :type book_id: BookId
    :returns: The source store of the directory of the book.
    :rtype: SourceStore
    """
    return LocalBookDirectory(directory_of(book_id), root=root).sources


class TestLocalSourceStore:
    """Tests for LocalSourceStore."""

    async def test_stages_into_the_jobs_incoming_directory(self, tmp_path: Path) -> None:
        """Verify an upload lands in ``books/<id>/incoming/<job_id>/`` under the root, as the architecture lays out.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        await _sources(tmp_path).stage(JOB_ID, [upload(PAGE_NAME, content=PAGE_CONTENT)], max_bytes=MAX_BYTES)

        assert (tmp_path / 'books' / str(BOOK_ID) / 'incoming' / str(JOB_ID) / PAGE_NAME).read_bytes() == (PAGE_CONTENT)

    async def test_promotes_into_the_sources_own_directory(self, tmp_path: Path) -> None:
        """Verify a source lands in ``books/<id>/sources/<source_id>/``, with nothing else left in ``sources/``.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        await _sources(tmp_path).stage(JOB_ID, [upload(PAGE_NAME, content=PAGE_CONTENT)], max_bytes=MAX_BYTES)

        await _sources(tmp_path).promote(JOB_ID, SOURCE_ID, names=[PAGE_NAME])

        sources_dir = tmp_path / 'books' / str(BOOK_ID) / 'sources'
        assert [path.name for path in sources_dir.iterdir()] == [str(SOURCE_ID)]
        assert (sources_dir / str(SOURCE_ID) / PAGE_NAME).read_bytes() == PAGE_CONTENT

    async def test_a_name_through_a_linked_folder_outside_the_upload_is_not_promoted(self, tmp_path: Path) -> None:
        """Verify a folder of the upload that links outside it gives no file to promote, and the file stays where it is.

        :param tmp_path: Storage root of the test, which also holds the folder outside the upload.
        :type tmp_path: Path
        """
        await _sources(tmp_path).stage(JOB_ID, [upload(PAGE_NAME, content=PAGE_CONTENT)], max_bytes=MAX_BYTES)
        outside = tmp_path / OUTSIDE_FOLDER
        outside.mkdir()
        (outside / PAGE_NAME).write_bytes(PAGE_CONTENT)
        (tmp_path / BOOK_DIRECTORY / BookKeys.incoming(JOB_ID) / LINKED_FOLDER).symlink_to(outside)

        with pytest.raises(NotFoundError):
            await _sources(tmp_path).promote(JOB_ID, SOURCE_ID, names=[f'{LINKED_FOLDER}/{PAGE_NAME}'])

        assert (outside / PAGE_NAME).read_bytes() == PAGE_CONTENT

    async def test_refused_promotion_leaves_no_hidden_directory(self, tmp_path: Path) -> None:
        """Verify a promotion onto an existing source removes the directory it gathered the files in.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        await _sources(tmp_path).stage(JOB_ID, [upload(PAGE_NAME, content=PAGE_CONTENT)], max_bytes=MAX_BYTES)
        sources_dir = tmp_path / BOOK_DIRECTORY / BookKeys.SOURCES_AREA
        (sources_dir / str(SOURCE_ID)).mkdir(parents=True)
        (sources_dir / str(SOURCE_ID) / PAGE_NAME).write_bytes(PAGE_CONTENT)

        with pytest.raises(ConflictError):
            await _sources(tmp_path).promote(JOB_ID, SOURCE_ID, names=[PAGE_NAME])

        assert [path.name for path in sources_dir.iterdir()] == [str(SOURCE_ID)]

    async def test_promotion_refused_at_publication_moves_the_files_back(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify a source that appears between the check and the publication leaves the upload staged as it was.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        :param monkeypatch: Replaces the publication with one that finds the source taken.
        :type monkeypatch: pytest.MonkeyPatch
        """
        monkeypatch.setattr(local, '_publish', AsyncMock(side_effect=ConflictError(SOURCE_TAKEN)))
        await _sources(tmp_path).stage(JOB_ID, [upload(PAGE_NAME, content=PAGE_CONTENT)], max_bytes=MAX_BYTES)

        with pytest.raises(ConflictError):
            await _sources(tmp_path).promote(JOB_ID, SOURCE_ID, names=[PAGE_NAME])

        expect((tmp_path / BOOK_DIRECTORY / BookKeys.incoming(JOB_ID) / PAGE_NAME).read_bytes() == PAGE_CONTENT)
        expect(list((tmp_path / BOOK_DIRECTORY / BookKeys.SOURCES_AREA).iterdir()) == [])
        assert_expectations()

    async def test_discarding_all_staged_removes_every_upload_and_keeps_the_sources(self, tmp_path: Path) -> None:
        """Verify the book keeps no ``incoming/`` directory and keeps its sources, and another book keeps its upload.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        sources_dir = tmp_path / BOOK_DIRECTORY / BookKeys.SOURCES_AREA
        other_incoming = tmp_path / 'books' / str(OTHER_BOOK_ID) / BookKeys.INCOMING_AREA
        await _sources(tmp_path).stage(JOB_ID, [upload(PAGE_NAME, content=PAGE_CONTENT)], max_bytes=MAX_BYTES)
        await _sources(tmp_path).promote(JOB_ID, SOURCE_ID, names=[PAGE_NAME])
        await _sources(tmp_path).stage(JOB_ID, [upload(PAGE_NAME, content=PAGE_CONTENT)], max_bytes=MAX_BYTES)
        await _sources(tmp_path, OTHER_BOOK_ID).stage(
            JOB_ID, [upload(PAGE_NAME, content=PAGE_CONTENT)], max_bytes=MAX_BYTES
        )

        await _sources(tmp_path).discard_all_staged()

        expect(not (tmp_path / BOOK_DIRECTORY / BookKeys.INCOMING_AREA).exists())
        expect([path.name for path in sources_dir.iterdir()] == [str(SOURCE_ID)])
        expect(other_incoming.is_dir())
        assert_expectations()


class TestLocalAssetStore:
    """Tests for LocalAssetStore."""

    async def test_stores_key_as_path_under_root(self, tmp_path: Path) -> None:
        """Verify a key maps to the same relative path under the root.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        store = LocalAssetStore(root=tmp_path, name=directory_of(BOOK_ID))

        async with store.writable(FILE_KEY) as path:
            path.write_bytes(PAGE_CONTENT)

        assert (tmp_path / BOOK_DIRECTORY / FILE_KEY).read_bytes() == PAGE_CONTENT

    async def test_failed_write_leaves_no_partial_file(self, tmp_path: Path) -> None:
        """Verify an abandoned write removes the hidden file it was writing.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        """
        store = LocalAssetStore(root=tmp_path, name=directory_of(BOOK_ID))

        with pytest.raises(WriterFailedError):
            await abandon_write(store, key=FILE_KEY, content=PAGE_CONTENT)

        assert [path async for path in anyio.Path(tmp_path / BOOK_DIRECTORY / FILE_KEY).parent.iterdir()] == []


class TestLocalBookDirectory:
    """Tests for what LocalBookDirectory does when the disk fails while it unpacks an archive."""

    async def test_a_write_that_fails_while_unpacking_removes_the_new_directory(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify a failure of the disk in the middle of an archive leaves no directory of the new book behind.

        The database is written first, so the failure of the second file finds a directory that already holds one, and
        the same book takes the archive once the disk writes again.

        :param tmp_path: Temporary directory of the test.
        :type tmp_path: Path
        :param monkeypatch: Fixture failing the copy of the second file of the archive.
        :type monkeypatch: pytest.MonkeyPatch
        """
        content = io.BytesIO()
        with zipfile.ZipFile(content, 'w') as archive:
            for name in ARCHIVED_FILES:
                archive.writestr(name, PAGE_CONTENT)
        copy = shutil.copyfileobj
        copied: list[io.BufferedIOBase] = []

        def fail_on_the_second_file(source: io.BufferedIOBase, target: io.BufferedIOBase, length: int) -> None:
            """Copy the first file of the archive, and fail as a full disk does on the next.

            :param source: The file of the archive.
            :type source: io.BufferedIOBase
            :param target: The file of the book.
            :type target: io.BufferedIOBase
            :param length: Size of a chunk of the copy.
            :type length: int
            :raises OSError: On every file after the first.
            """
            if copied:
                raise OSError(DISK_FULL)
            copied.append(target)
            copy(source, target, length)

        monkeypatch.setattr(local.shutil, 'copyfileobj', fail_on_the_second_file)
        directory = LocalBookDirectory(directory_of(BOOK_ID), root=tmp_path)

        with pytest.raises(OSError, match=DISK_FULL):
            await directory.unpack(content)

        expect(len(copied) == 1)
        expect(not (tmp_path / BOOK_DIRECTORY).exists())
        monkeypatch.setattr(local.shutil, 'copyfileobj', copy)
        await directory.unpack(content)
        expect((tmp_path / BOOK_DIRECTORY / BookKeys.DATABASE).read_bytes() == PAGE_CONTENT)
        assert_expectations()
