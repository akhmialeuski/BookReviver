"""Contract of the SourceStore port, run against every storage backend the application registers."""

import hashlib
from typing import TYPE_CHECKING, NamedTuple
from uuid import uuid4

import anyio
import pytest
from delayed_assert import assert_expectations, expect

from bookreviver.domain.errors import ConflictError, NotFoundError, UploadProblem, UploadRejectedError
from bookreviver.domain.ids import BookId, JobId, SourceId
from bookreviver.domain.sources import SourceFile
from tests.harness.adapters.storage import LARGE_CONTENT, upload
from tests.harness.builders.domain import directory_of

if TYPE_CHECKING:
    from collections.abc import Sequence

    from fastapi import UploadFile

    from tests.harness.adapters.storage import DirectoryOpener

pytestmark = pytest.mark.anyio

CASE_ARG: str = 'case'
NAMES_ARG: str = 'names'
BOOK_ID: BookId = BookId(uuid4())
OTHER_BOOK_ID: BookId = BookId(uuid4())
JOB_ID: JobId = JobId(uuid4())
OTHER_JOB_ID: JobId = JobId(uuid4())
SOURCE_ID: SourceId = SourceId(uuid4())
OTHER_SOURCE_ID: SourceId = SourceId(uuid4())
OLD_NAME: str = 'old.pdf'
NEW_NAME: str = 'new.pdf'
OLD_CONTENT: bytes = b'old book'
NEW_CONTENT: bytes = b'new book'
PAGE_NAME: str = 'page.png'
FIRST_VOLUME_PAGE: str = 'vol1/001.tif'
SECOND_VOLUME_PAGE: str = 'vol2/001.tif'
# The first page of the first volume spelled otherwise than stage reports it, with a backslash or through a folder
OTHER_SPELLINGS: tuple[str, ...] = ('vol1\\001.tif', 'vol1/../vol1/001.tif', 'vol1//001.tif')
SPELLING_ARG: str = 'spelling'
UNLIMITED_BYTES: int = 1024**3


class RejectedUploadCase(NamedTuple):
    """An upload the store must refuse, and the problem it must report.

    :ivar files: Name and content of every uploaded file, a name of None meaning none was sent.
    :ivar max_bytes: Size limit the upload is staged with.
    :ivar problem: Upload problem the refusal must carry.
    """

    files: Sequence[tuple[str | None, bytes]]
    max_bytes: int
    problem: UploadProblem


async def _stage(
    stores: DirectoryOpener, job_id: JobId, *files: UploadFile, book_id: BookId = BOOK_ID
) -> Sequence[SourceFile]:
    """Stage the files of an import job without a practical size limit.

    :param stores: Opens the source store of the book.
    :type stores: DirectoryOpener
    :param job_id: Import job owning the upload.
    :type job_id: JobId
    :param files: Uploaded files.
    :type files: UploadFile
    :param book_id: Book receiving the upload.
    :type book_id: BookId
    :returns: The staged files as the store reports them.
    :rtype: Sequence[SourceFile]
    """
    return await stores(directory_of(book_id)).sources.stage(job_id, files, max_bytes=UNLIMITED_BYTES)


async def _import_files(
    stores: DirectoryOpener, source_id: SourceId, *files: UploadFile, book_id: BookId = BOOK_ID
) -> None:
    """Stage the files under a new import job and promote all of them to one source.

    :param stores: Opens the source store of the book.
    :type stores: DirectoryOpener
    :param source_id: Source the files become.
    :type source_id: SourceId
    :param files: Uploaded files.
    :type files: UploadFile
    :param book_id: Book receiving the source.
    :type book_id: BookId
    """
    job_id = JobId(uuid4())
    staged = await _stage(stores, job_id, *files, book_id=book_id)
    await stores(directory_of(book_id)).sources.promote(job_id, source_id, names=[file.name for file in staged])


async def _staged(stores: DirectoryOpener, job_id: JobId, *, book_id: BookId = BOOK_ID) -> dict[str, bytes]:
    """Return the files an import job has staged and not promoted, by relative name.

    :param stores: Opens the source store of the book.
    :type stores: DirectoryOpener
    :param job_id: Import job whose upload is read.
    :type job_id: JobId
    :param book_id: Book owning the upload.
    :type book_id: BookId
    :returns: Content of every staged file, by relative name.
    :rtype: dict[str, bytes]
    :raises NotFoundError: If the job has no staged upload.
    """
    async with stores(directory_of(book_id)).sources.staged_files(job_id) as paths:
        return {name: path.read_bytes() for name, path in paths.items()}


async def _source_files(stores: DirectoryOpener, source_id: SourceId, *, book_id: BookId = BOOK_ID) -> dict[str, bytes]:
    """Return the files of a source by name.

    :param stores: Opens the source store of the book.
    :type stores: DirectoryOpener
    :param source_id: Source whose files are read.
    :type source_id: SourceId
    :param book_id: Book owning the source.
    :type book_id: BookId
    :returns: Content of every file of the source, by file name.
    :rtype: dict[str, bytes]
    :raises NotFoundError: If the source has no files.
    """
    async with stores(directory_of(book_id)).sources.source_files(source_id) as paths:
        return {path.name: path.read_bytes() for path in paths}


class TestStage:
    """Contract of SourceStore.stage()."""

    async def test_streams_files_under_their_relative_paths(self, fx_stores: DirectoryOpener) -> None:
        """Verify every file is kept whole under its relative path and reported with its size and digest.

        A backslash separates folders as a slash does, since a Windows client may send either.

        :param fx_stores: Opens the stores of a book of the storage backend under test.
        :type fx_stores: DirectoryOpener
        """
        files = [upload('scans/page1.png', content=OLD_CONTENT), upload('scans\\page2.png', content=LARGE_CONTENT)]

        # A limit equal to the upload size admits it
        staged = await fx_stores(directory_of(BOOK_ID)).sources.stage(
            JOB_ID, files, max_bytes=len(OLD_CONTENT) + len(LARGE_CONTENT)
        )

        expect(
            list(staged)
            == [
                SourceFile(
                    name='scans/page1.png', size_bytes=len(OLD_CONTENT), sha256=hashlib.sha256(OLD_CONTENT).hexdigest()
                ),
                SourceFile(
                    name='scans/page2.png',
                    size_bytes=len(LARGE_CONTENT),
                    sha256=hashlib.sha256(LARGE_CONTENT).hexdigest(),
                ),
            ]
        )
        expect(await _staged(fx_stores, JOB_ID) == {'scans/page1.png': OLD_CONTENT, 'scans/page2.png': LARGE_CONTENT})
        assert_expectations()

    async def test_files_of_different_folders_with_one_name_are_two_files(self, fx_stores: DirectoryOpener) -> None:
        """Verify ``vol1/001.tif`` and ``vol2/001.tif`` are staged apart, and the report keeps their upload order.

        :param fx_stores: Opens the stores of a book of the storage backend under test.
        :type fx_stores: DirectoryOpener
        """
        staged = await _stage(
            fx_stores,
            JOB_ID,
            upload(SECOND_VOLUME_PAGE, content=NEW_CONTENT),
            upload(FIRST_VOLUME_PAGE, content=OLD_CONTENT),
        )

        expect([file.name for file in staged] == [SECOND_VOLUME_PAGE, FIRST_VOLUME_PAGE])
        expect(await _staged(fx_stores, JOB_ID) == {FIRST_VOLUME_PAGE: OLD_CONTENT, SECOND_VOLUME_PAGE: NEW_CONTENT})
        assert_expectations()

    async def test_replaces_interrupted_upload_of_the_same_job(self, fx_stores: DirectoryOpener) -> None:
        """Verify staging again for a job drops whatever the job's earlier upload left.

        :param fx_stores: Opens the stores of a book of the storage backend under test.
        :type fx_stores: DirectoryOpener
        """
        await _stage(fx_stores, JOB_ID, upload(OLD_NAME, content=OLD_CONTENT))

        await _stage(fx_stores, JOB_ID, upload(NEW_NAME, content=NEW_CONTENT))

        assert await _staged(fx_stores, JOB_ID) == {NEW_NAME: NEW_CONTENT}

    async def test_keeps_the_upload_of_another_job(self, fx_stores: DirectoryOpener) -> None:
        """Verify each import job receives its upload apart from the others.

        :param fx_stores: Opens the stores of a book of the storage backend under test.
        :type fx_stores: DirectoryOpener
        """
        await _stage(fx_stores, JOB_ID, upload(OLD_NAME, content=OLD_CONTENT))

        await _stage(fx_stores, OTHER_JOB_ID, upload(NEW_NAME, content=NEW_CONTENT))

        expect(await _staged(fx_stores, JOB_ID) == {OLD_NAME: OLD_CONTENT})
        expect(await _staged(fx_stores, OTHER_JOB_ID) == {NEW_NAME: NEW_CONTENT})
        assert_expectations()

    async def test_accepts_upload_to_book_with_sources(self, fx_stores: DirectoryOpener) -> None:
        """Verify a book with a source takes another upload, and the source stays as it was.

        :param fx_stores: Opens the stores of a book of the storage backend under test.
        :type fx_stores: DirectoryOpener
        """
        await _import_files(fx_stores, SOURCE_ID, upload(OLD_NAME, content=OLD_CONTENT))

        await _stage(fx_stores, JOB_ID, upload(OLD_NAME, content=NEW_CONTENT))

        expect(await _staged(fx_stores, JOB_ID) == {OLD_NAME: NEW_CONTENT})
        expect(await _source_files(fx_stores, SOURCE_ID) == {OLD_NAME: OLD_CONTENT})
        assert_expectations()

    @pytest.mark.parametrize(
        CASE_ARG,
        [
            RejectedUploadCase(
                files=[(PAGE_NAME, OLD_CONTENT), (NEW_NAME, LARGE_CONTENT)],
                max_bytes=len(OLD_CONTENT) + len(LARGE_CONTENT) - 1,
                problem=UploadProblem.TOO_LARGE,
            ),
            RejectedUploadCase(
                files=[(None, OLD_CONTENT)], max_bytes=UNLIMITED_BYTES, problem=UploadProblem.EMPTY_NAME
            ),
            RejectedUploadCase(files=[('', OLD_CONTENT)], max_bytes=UNLIMITED_BYTES, problem=UploadProblem.EMPTY_NAME),
            RejectedUploadCase(
                files=[('scans/..', OLD_CONTENT)], max_bytes=UNLIMITED_BYTES, problem=UploadProblem.EMPTY_NAME
            ),
            RejectedUploadCase(
                files=[('scans/../page.png', OLD_CONTENT)], max_bytes=UNLIMITED_BYTES, problem=UploadProblem.UNSAFE_PATH
            ),
            RejectedUploadCase(
                files=[('/etc/page.png', OLD_CONTENT)], max_bytes=UNLIMITED_BYTES, problem=UploadProblem.UNSAFE_PATH
            ),
            RejectedUploadCase(
                files=[('C:\\scans\\page.png', OLD_CONTENT)],
                max_bytes=UNLIMITED_BYTES,
                problem=UploadProblem.UNSAFE_PATH,
            ),
            RejectedUploadCase(
                files=[('scans//page.png', OLD_CONTENT)], max_bytes=UNLIMITED_BYTES, problem=UploadProblem.UNSAFE_PATH
            ),
            RejectedUploadCase(
                files=[('left/page.png', OLD_CONTENT), ('left\\page.png', NEW_CONTENT)],
                max_bytes=UNLIMITED_BYTES,
                problem=UploadProblem.DUPLICATE_NAME,
            ),
            # A case-insensitive file system would store both under one name
            RejectedUploadCase(
                files=[('Vol1/Page.JPG', OLD_CONTENT), ('vol1/page.jpg', NEW_CONTENT)],
                max_bytes=UNLIMITED_BYTES,
                problem=UploadProblem.DUPLICATE_NAME,
            ),
            # A path cannot be a file and a folder, whichever comes first
            RejectedUploadCase(
                files=[('vol1', OLD_CONTENT), ('vol1/page.png', NEW_CONTENT)],
                max_bytes=UNLIMITED_BYTES,
                problem=UploadProblem.DUPLICATE_NAME,
            ),
            RejectedUploadCase(
                files=[('vol1/page.png', OLD_CONTENT), ('VOL1', NEW_CONTENT)],
                max_bytes=UNLIMITED_BYTES,
                problem=UploadProblem.DUPLICATE_NAME,
            ),
        ],
        ids=[
            'too-large',
            'no-name',
            'empty-name',
            'parent-directory-as-name',
            'parent-directory-in-path',
            'absolute-path',
            'drive-letter',
            'empty-segment',
            'same-path',
            'same-path-other-case',
            'file-then-folder',
            'folder-then-file',
        ],
    )
    async def test_rejected_upload_leaves_nothing_staged(
        self, fx_stores: DirectoryOpener, case: RejectedUploadCase
    ) -> None:
        """Verify a refused upload reports its problem and keeps nothing it wrote.

        :param fx_stores: Opens the stores of a book of the storage backend under test.
        :type fx_stores: DirectoryOpener
        :param case: An upload the store must refuse, and the problem it must report.
        :type case: RejectedUploadCase
        """
        files = [upload(name, content=content) for name, content in case.files]

        with pytest.raises(UploadRejectedError) as error:
            await fx_stores(directory_of(BOOK_ID)).sources.stage(JOB_ID, files, max_bytes=case.max_bytes)

        assert error.value.problem == case.problem
        with pytest.raises(NotFoundError):
            await _staged(fx_stores, JOB_ID)


class TestPromote:
    """Contract of SourceStore.promote()."""

    async def test_each_source_takes_only_its_own_files(self, fx_stores: DirectoryOpener) -> None:
        """Verify an upload of two files becomes two sources, and nothing stays staged.

        :param fx_stores: Opens the stores of a book of the storage backend under test.
        :type fx_stores: DirectoryOpener
        """
        await _stage(fx_stores, JOB_ID, upload(OLD_NAME, content=OLD_CONTENT), upload(NEW_NAME, content=NEW_CONTENT))

        await fx_stores(directory_of(BOOK_ID)).sources.promote(JOB_ID, SOURCE_ID, names=[OLD_NAME])
        await fx_stores(directory_of(BOOK_ID)).sources.promote(JOB_ID, OTHER_SOURCE_ID, names=[NEW_NAME])

        expect(await _source_files(fx_stores, SOURCE_ID) == {OLD_NAME: OLD_CONTENT})
        expect(await _source_files(fx_stores, OTHER_SOURCE_ID) == {NEW_NAME: NEW_CONTENT})
        expect(await _staged(fx_stores, JOB_ID) == {})
        assert_expectations()

    async def test_source_takes_several_files(self, fx_stores: DirectoryOpener) -> None:
        """Verify one source can hold several files, as an indirect DjVu document does.

        :param fx_stores: Opens the stores of a book of the storage backend under test.
        :type fx_stores: DirectoryOpener
        """
        await _stage(fx_stores, JOB_ID, upload(OLD_NAME, content=OLD_CONTENT), upload(NEW_NAME, content=NEW_CONTENT))

        await fx_stores(directory_of(BOOK_ID)).sources.promote(JOB_ID, SOURCE_ID, names=[OLD_NAME, NEW_NAME])

        assert await _source_files(fx_stores, SOURCE_ID) == {OLD_NAME: OLD_CONTENT, NEW_NAME: NEW_CONTENT}

    async def test_source_keeps_a_file_under_its_base_name_and_the_others_stay_staged(
        self, fx_stores: DirectoryOpener
    ) -> None:
        """Verify a file of a folder is stored under its base name, and the same name of another folder stays staged.

        :param fx_stores: Opens the stores of a book of the storage backend under test.
        :type fx_stores: DirectoryOpener
        """
        await _stage(
            fx_stores,
            JOB_ID,
            upload(FIRST_VOLUME_PAGE, content=OLD_CONTENT),
            upload(SECOND_VOLUME_PAGE, content=NEW_CONTENT),
        )

        await fx_stores(directory_of(BOOK_ID)).sources.promote(JOB_ID, SOURCE_ID, names=[FIRST_VOLUME_PAGE])
        await fx_stores(directory_of(BOOK_ID)).sources.promote(JOB_ID, OTHER_SOURCE_ID, names=[SECOND_VOLUME_PAGE])

        expect(await _source_files(fx_stores, SOURCE_ID) == {'001.tif': OLD_CONTENT})
        expect(await _source_files(fx_stores, OTHER_SOURCE_ID) == {'001.tif': NEW_CONTENT})
        expect(await _staged(fx_stores, JOB_ID) == {})
        assert_expectations()

    async def test_two_files_ending_in_one_name_raise_conflict_and_move_nothing(
        self, fx_stores: DirectoryOpener
    ) -> None:
        """Reject a source whose files would share a name in its directory, keeping every file staged.

        :param fx_stores: Opens the stores of a book of the storage backend under test.
        :type fx_stores: DirectoryOpener
        """
        await _stage(
            fx_stores,
            JOB_ID,
            upload(FIRST_VOLUME_PAGE, content=OLD_CONTENT),
            upload(SECOND_VOLUME_PAGE, content=NEW_CONTENT),
        )

        with pytest.raises(ConflictError):
            await fx_stores(directory_of(BOOK_ID)).sources.promote(
                JOB_ID, SOURCE_ID, names=[FIRST_VOLUME_PAGE, SECOND_VOLUME_PAGE]
            )

        expect(await _staged(fx_stores, JOB_ID) == {FIRST_VOLUME_PAGE: OLD_CONTENT, SECOND_VOLUME_PAGE: NEW_CONTENT})
        with pytest.raises(NotFoundError):
            await _source_files(fx_stores, SOURCE_ID)
        assert_expectations()

    @pytest.mark.parametrize(NAMES_ARG, [(PAGE_NAME,), (OLD_NAME, PAGE_NAME), ('../escape.pdf',)])
    async def test_name_not_staged_raises_not_found_and_moves_nothing(
        self, fx_stores: DirectoryOpener, names: Sequence[str]
    ) -> None:
        """Reject a promotion naming a file the job has not staged, keeping every staged file where it was.

        :param fx_stores: Opens the stores of a book of the storage backend under test.
        :type fx_stores: DirectoryOpener
        :param names: Names of the files to promote, at least one of them not staged.
        :type names: Sequence[str]
        """
        await _stage(fx_stores, JOB_ID, upload(OLD_NAME, content=OLD_CONTENT))

        with pytest.raises(NotFoundError):
            await fx_stores(directory_of(BOOK_ID)).sources.promote(JOB_ID, SOURCE_ID, names=names)

        assert await _staged(fx_stores, JOB_ID) == {OLD_NAME: OLD_CONTENT}
        with pytest.raises(NotFoundError):
            await _source_files(fx_stores, SOURCE_ID)

    @pytest.mark.parametrize(SPELLING_ARG, OTHER_SPELLINGS)
    async def test_a_staged_file_named_otherwise_than_stage_reports_it_is_not_found(
        self, fx_stores: DirectoryOpener, spelling: str
    ) -> None:
        """Reject a name that leads to a staged file but is not the name the upload reported for it.

        :param fx_stores: Opens the stores of a book of the storage backend under test.
        :type fx_stores: DirectoryOpener
        :param spelling: Another spelling of the name of the staged file.
        :type spelling: str
        """
        await _stage(fx_stores, JOB_ID, upload(FIRST_VOLUME_PAGE, content=OLD_CONTENT))

        with pytest.raises(NotFoundError):
            await fx_stores(directory_of(BOOK_ID)).sources.promote(JOB_ID, SOURCE_ID, names=[spelling])

        assert await _staged(fx_stores, JOB_ID) == {FIRST_VOLUME_PAGE: OLD_CONTENT}

    async def test_job_without_upload_raises_not_found(self, fx_stores: DirectoryOpener) -> None:
        """Reject a promotion from a job that has staged nothing.

        :param fx_stores: Opens the stores of a book of the storage backend under test.
        :type fx_stores: DirectoryOpener
        """
        with pytest.raises(NotFoundError):
            await fx_stores(directory_of(BOOK_ID)).sources.promote(JOB_ID, SOURCE_ID, names=[OLD_NAME])

    async def test_existing_source_is_never_replaced(self, fx_stores: DirectoryOpener) -> None:
        """Verify a source keeps its files, and the refused files stay staged for another attempt.

        :param fx_stores: Opens the stores of a book of the storage backend under test.
        :type fx_stores: DirectoryOpener
        """
        await _import_files(fx_stores, SOURCE_ID, upload(OLD_NAME, content=OLD_CONTENT))
        await _stage(fx_stores, JOB_ID, upload(NEW_NAME, content=NEW_CONTENT))

        with pytest.raises(ConflictError):
            await fx_stores(directory_of(BOOK_ID)).sources.promote(JOB_ID, SOURCE_ID, names=[NEW_NAME])

        expect(await _source_files(fx_stores, SOURCE_ID) == {OLD_NAME: OLD_CONTENT})
        expect(await _staged(fx_stores, JOB_ID) == {NEW_NAME: NEW_CONTENT})
        assert_expectations()

    async def test_refused_promotion_leaves_a_file_in_its_folder(self, fx_stores: DirectoryOpener) -> None:
        """Verify the files of a refused promotion stay staged under the relative paths they had.

        :param fx_stores: Opens the stores of a book of the storage backend under test.
        :type fx_stores: DirectoryOpener
        """
        await _import_files(fx_stores, SOURCE_ID, upload(OLD_NAME, content=OLD_CONTENT))
        await _stage(fx_stores, JOB_ID, upload(FIRST_VOLUME_PAGE, content=NEW_CONTENT))

        with pytest.raises(ConflictError):
            await fx_stores(directory_of(BOOK_ID)).sources.promote(JOB_ID, SOURCE_ID, names=[FIRST_VOLUME_PAGE])

        assert await _staged(fx_stores, JOB_ID) == {FIRST_VOLUME_PAGE: NEW_CONTENT}

    async def test_no_names_raises_value_error(self, fx_stores: DirectoryOpener) -> None:
        """Reject a source without files, which a caller can only ask for by mistake.

        :param fx_stores: Opens the stores of a book of the storage backend under test.
        :type fx_stores: DirectoryOpener
        """
        await _stage(fx_stores, JOB_ID, upload(OLD_NAME, content=OLD_CONTENT))

        with pytest.raises(ValueError, match='needs at least one file'):
            await fx_stores(directory_of(BOOK_ID)).sources.promote(JOB_ID, SOURCE_ID, names=[])


class TestStagedFiles:
    """Contract of SourceStore.staged_files()."""

    async def test_a_file_promoted_while_the_context_is_open_leaves_the_others_readable(
        self, fx_stores: DirectoryOpener
    ) -> None:
        """Verify an import may hold one listing open for every source, promoting each source while the others wait.

        :param fx_stores: Opens the stores of a book of the storage backend under test.
        :type fx_stores: DirectoryOpener
        """
        await _stage(fx_stores, JOB_ID, upload(OLD_NAME, content=OLD_CONTENT), upload(NEW_NAME, content=NEW_CONTENT))
        sources = fx_stores(directory_of(BOOK_ID)).sources

        async with sources.staged_files(JOB_ID) as paths:
            await sources.promote(JOB_ID, SOURCE_ID, names=[OLD_NAME])
            left = await anyio.Path(paths[NEW_NAME]).read_bytes()

        expect(left == NEW_CONTENT)
        expect(await _staged(fx_stores, JOB_ID) == {NEW_NAME: NEW_CONTENT})
        assert_expectations()


class TestDiscard:
    """Contract of SourceStore.discard()."""

    async def test_removes_the_upload_of_that_job_only(self, fx_stores: DirectoryOpener) -> None:
        """Verify a failed import drops its own upload and leaves another job's upload alone.

        :param fx_stores: Opens the stores of a book of the storage backend under test.
        :type fx_stores: DirectoryOpener
        """
        await _stage(fx_stores, JOB_ID, upload(OLD_NAME, content=OLD_CONTENT))
        await _stage(fx_stores, OTHER_JOB_ID, upload(NEW_NAME, content=NEW_CONTENT))

        await fx_stores(directory_of(BOOK_ID)).sources.discard(JOB_ID)

        assert await _staged(fx_stores, OTHER_JOB_ID) == {NEW_NAME: NEW_CONTENT}
        with pytest.raises(NotFoundError):
            await _staged(fx_stores, JOB_ID)

    async def test_nothing_staged_is_not_an_error(self, fx_stores: DirectoryOpener) -> None:
        """Verify discarding twice succeeds, so a failed import can always clean up.

        :param fx_stores: Opens the stores of a book of the storage backend under test.
        :type fx_stores: DirectoryOpener
        """
        await _stage(fx_stores, JOB_ID, upload(NEW_NAME, content=NEW_CONTENT))
        await fx_stores(directory_of(BOOK_ID)).sources.discard(JOB_ID)

        await fx_stores(directory_of(BOOK_ID)).sources.discard(JOB_ID)

        with pytest.raises(NotFoundError):
            await _staged(fx_stores, JOB_ID)


class TestDiscardAllStaged:
    """Contract of SourceStore.discard_all_staged()."""

    async def test_removes_every_staged_upload_of_the_book_and_keeps_its_sources(
        self, fx_stores: DirectoryOpener
    ) -> None:
        """Verify the uploads of several jobs of the book are gone, its source stays, and another book keeps its upload.

        :param fx_stores: Opens the stores of a book of the storage backend under test.
        :type fx_stores: DirectoryOpener
        """
        await _import_files(fx_stores, SOURCE_ID, upload(OLD_NAME, content=OLD_CONTENT))
        await _stage(fx_stores, JOB_ID, upload(NEW_NAME, content=NEW_CONTENT))
        await _stage(fx_stores, OTHER_JOB_ID, upload(NEW_NAME, content=NEW_CONTENT))
        await _stage(fx_stores, OTHER_JOB_ID, upload(NEW_NAME, content=NEW_CONTENT), book_id=OTHER_BOOK_ID)

        await fx_stores(directory_of(BOOK_ID)).sources.discard_all_staged()

        for job_id in (JOB_ID, OTHER_JOB_ID):
            with pytest.raises(NotFoundError):
                await _staged(fx_stores, job_id)
        expect(await _source_files(fx_stores, SOURCE_ID) == {OLD_NAME: OLD_CONTENT})
        expect(await _staged(fx_stores, OTHER_JOB_ID, book_id=OTHER_BOOK_ID) == {NEW_NAME: NEW_CONTENT})
        assert_expectations()

    async def test_nothing_staged_is_not_an_error(self, fx_stores: DirectoryOpener) -> None:
        """Verify discarding on a store that never received an upload succeeds, as the first start of the application.

        :param fx_stores: Opens the stores of a book of the storage backend under test.
        :type fx_stores: DirectoryOpener
        """
        sources = fx_stores(directory_of(BOOK_ID)).sources
        await sources.discard_all_staged()

        await _stage(fx_stores, JOB_ID, upload(NEW_NAME, content=NEW_CONTENT))
        await sources.discard_all_staged()
        await sources.discard_all_staged()

        with pytest.raises(NotFoundError):
            await _staged(fx_stores, JOB_ID)


class TestSourceFiles:
    """Contract of SourceStore.source_files()."""

    async def test_source_never_promoted_raises_not_found(self, fx_stores: DirectoryOpener) -> None:
        """Verify staged files are not the files of any source until they are promoted.

        :param fx_stores: Opens the stores of a book of the storage backend under test.
        :type fx_stores: DirectoryOpener
        """
        await _stage(fx_stores, JOB_ID, upload(NEW_NAME, content=NEW_CONTENT))

        with pytest.raises(NotFoundError):
            await _source_files(fx_stores, SOURCE_ID)


class TestDeleteSource:
    """Contract of SourceStore.delete_source()."""

    async def test_removes_that_source_only(self, fx_stores: DirectoryOpener) -> None:
        """Verify the deleted source's files are gone and another source of the book keeps its own.

        :param fx_stores: Opens the stores of a book of the storage backend under test.
        :type fx_stores: DirectoryOpener
        """
        await _import_files(fx_stores, SOURCE_ID, upload(OLD_NAME, content=OLD_CONTENT))
        await _import_files(fx_stores, OTHER_SOURCE_ID, upload(NEW_NAME, content=NEW_CONTENT))

        await fx_stores(directory_of(BOOK_ID)).sources.delete_source(SOURCE_ID)

        assert await _source_files(fx_stores, OTHER_SOURCE_ID) == {NEW_NAME: NEW_CONTENT}
        with pytest.raises(NotFoundError):
            await _source_files(fx_stores, SOURCE_ID)

    async def test_missing_source_is_not_an_error(self, fx_stores: DirectoryOpener) -> None:
        """Verify deleting a source twice succeeds, so a failed deletion can be repeated.

        :param fx_stores: Opens the stores of a book of the storage backend under test.
        :type fx_stores: DirectoryOpener
        """
        await _import_files(fx_stores, SOURCE_ID, upload(OLD_NAME, content=OLD_CONTENT))
        await fx_stores(directory_of(BOOK_ID)).sources.delete_source(SOURCE_ID)

        await fx_stores(directory_of(BOOK_ID)).sources.delete_source(SOURCE_ID)

        with pytest.raises(NotFoundError):
            await _source_files(fx_stores, SOURCE_ID)
