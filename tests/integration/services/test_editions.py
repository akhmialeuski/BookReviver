"""Tests for the editions of a book: the set pages bound into one file, the edition kept, and the state it is in."""

import json
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, cast, override

import anyio
import pytest
from attrs import evolve
from delayed_assert import assert_expectations, expect
from PIL import Image

from bookreviver.domain.editions import EditionFormat
from bookreviver.domain.errors import ConflictError, NotFoundError
from bookreviver.domain.geometry import Rect
from bookreviver.domain.ids import StorageKey
from bookreviver.domain.jobs import JobState, StageRun
from bookreviver.domain.keys import BookKeys
from bookreviver.domain.pages import RecipeKind
from bookreviver.domain.processors import ProcessorScope, ProcessorSpec, VersionOutput
from bookreviver.domain.stages import Stage
from bookreviver.domain.typesetting import LineAlign, PageSetting, SetLine
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.split.split_none import SplitNone
from bookreviver.ports.imaging import PageLabelWriter
from bookreviver.ports.processing import StepResult
from bookreviver.services.editions import Editions
from bookreviver.services.recipes import DefaultRecipes, RecipeTemplate
from tests.harness.builders.domain import make_record, open_for
from tests.harness.builders.processing import DEFAULTS, ProcessingKit
from tests.harness.builders.spreads import run_stage
from tests.harness.fakes.binding import (
    IDENTIFIER_KEY,
    PAGES_KEY,
    PRINTED_KEY,
    TITLE_KEY,
    FakeBookBinder,
    FakePageLabelWriter,
)
from tests.harness.fakes.processors import CleanupProcessor, FakeProcessor
from tests.harness.images.documents import gray_jpeg

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from bookreviver.adapters.persistence.sqlalchemy.database import SqlDatabase
    from bookreviver.core.book import Book
    from bookreviver.domain.accounts import Actor
    from bookreviver.domain.books import BookDetails, BookRecord
    from bookreviver.domain.ids import BookId, EditionId, JobId
    from bookreviver.domain.page_label_rules import BookLabeling
    from bookreviver.domain.pages import Page
    from bookreviver.ports.imaging import BoundPage
    from bookreviver.ports.persistence import BookRepositories
    from bookreviver.ports.processing import StepInput
    from tests.harness.builders.domain import BookOpener

pytestmark = pytest.mark.anyio

SETTER_KEY: str = 'typesetting.fake'
SETTING_FILE: str = 'setting.json'
DOCUMENT_FILE: str = 'page.pdf'
# The lines of the two pages of the book, which the fake setter knows each page by from the width of its image
FIRST_LINE: str = 'first page'
SECOND_LINE: str = 'second page'
FIRST_WIDTH_PX: int = 40
SECOND_WIDTH_PX: int = 48
IMAGE_HEIGHT_PX: int = 32
LINES: dict[int, str] = {FIRST_WIDTH_PX: FIRST_LINE, SECOND_WIDTH_PX: SECOND_LINE}
FIRST_IMAGE: bytes = gray_jpeg((FIRST_WIDTH_PX, IMAGE_HEIGHT_PX))
SECOND_IMAGE: bytes = gray_jpeg((SECOND_WIDTH_PX, IMAGE_HEIGHT_PX))
NEW_TITLE: str = 'A title given after binding'
BROKEN: str = 'The numbering could not be written.'
# The recipes of the usual fakes, and one step of setting in Typesetting
SET_DEFAULTS: DefaultRecipes = DefaultRecipes(
    {
        **{stage: DEFAULTS.for_stage(stage) for stage in (Stage.PAGE_SPLIT, Stage.GEOMETRY, Stage.CLEANUP)},
        Stage.TYPESETTING: dict.fromkeys(RecipeKind, RecipeTemplate(processor_keys=(SETTER_KEY,))),
    }
)


class FakeSetter(FakeProcessor):
    """A step of Typesetting that sets the line the width of the image it read names as the one line of the page."""

    spec = ProcessorSpec(
        key=SETTER_KEY,
        version='1',
        title='Fake setting',
        stage=Stage.TYPESETTING,
        scope=ProcessorScope.PAGE,
        outputs=frozenset({VersionOutput.IMAGE}),
    )

    @override
    def run(self, step_input: StepInput) -> StepResult:
        """Write the setting of one line and a document of the page.

        :param step_input: What the step reads.
        :type step_input: StepInput
        :returns: One output holding the input image, the setting and the document.
        :rtype: StepResult
        """
        assert step_input.image is not None

        with Image.open(step_input.image) as image:
            width_px = image.width

        line = SetLine(
            text=LINES[width_px],
            box=Rect(left=10, top=10, width=100, height=20),
            size=10.0,
            align=LineAlign.LEFT,
            block=0,
        )

        setting = PageSetting(
            width_px=200,
            height_px=300,
            dpi=300.0,
            family='Old Standard TT',
            font_file='OldStandard-Regular.ttf',
            body_size=10.0,
            lines=(line,),
        )

        setting_file = step_input.workdir / SETTING_FILE
        setting_file.write_text(json.dumps(setting.to_data()), encoding='utf-8')
        document = step_input.workdir / DOCUMENT_FILE
        document.write_bytes(b'%PDF-1.7')

        outputs = self._result(step_input).outputs
        return StepResult(
            outputs=[
                evolve(
                    output,
                    data={**output.data, VersionData.SET_LINES: len(setting.lines)},
                    setting=setting_file,
                    document=document,
                )
                for output in outputs
            ]
        )


class BrokenLabelWriter(PageLabelWriter):
    """A writer of the numbering that fails once the binder has written the file."""

    @override
    async def write(self, target: Path, labeling: BookLabeling) -> None:
        """Fail.

        :param target: The file the binder wrote.
        :type target: Path
        :param labeling: The numbering of the book.
        :type labeling: BookLabeling
        :raises OSError: Always.
        """
        raise OSError(BROKEN)


class CancellingBinder(FakeBookBinder):
    """A binder whose job is cancelled while it writes the file, as a user stops a long binding.

    :ivar book: The book whose job is cancelled.
    :ivar job_id: The job to cancel, which the test names once it has put it.
    """

    def __init__(self, book: Book) -> None:
        """Keep the book whose job is cancelled.

        :param book: The book.
        :type book: Book
        """
        self.book = book
        self.job_id: JobId | None = None

    @override
    async def bind(self, pages: Sequence[BoundPage], details: BookDetails, identifier: str, target: Path) -> None:
        """Write the book, then cancel its job.

        :param pages: The pages of the book in book order.
        :type pages: Sequence[BoundPage]
        :param details: The description of the book.
        :type details: BookDetails
        :param identifier: A name every edition of the book carries.
        :type identifier: str
        :param target: Path of the file to write.
        :type target: Path
        """
        await super().bind(pages, details, identifier, target)
        assert self.job_id is not None
        await self.book.jobs.cancel(self.job_id)


@pytest.fixture
def fx_set_kit(fx_database: SqlDatabase, fx_open_book: BookOpener) -> ProcessingKit:
    """Build the processing kit with the fake setter beside the usual fakes.

    :param fx_database: Database of the test.
    :type fx_database: SqlDatabase
    :param fx_open_book: Opens the books of the test with their databases.
    :type fx_open_book: BookOpener
    :returns: The kit.
    :rtype: ProcessingKit
    """
    processors = [SplitNone(), FakeProcessor(), CleanupProcessor(), FakeSetter()]
    return ProcessingKit(fx_database, fx_open_book, processors=processors, defaults=SET_DEFAULTS)


async def seeded(kit: ProcessingKit) -> tuple[Actor, BookId, list[Page]]:
    """Seed a book of two pages whose images are prepared.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :returns: The owner, the book and its pages in book order.
    :rtype: tuple[Actor, BookId, list[Page]]
    """
    actor, book_id = await kit.seed_book()
    pages = []
    for order_key, image in (('a0', FIRST_IMAGE), ('a1', SECOND_IMAGE)):
        page, _ = await kit.seed_scan_page(book_id, order_key=order_key, image=image)
        await kit.seed_base_version(book_id, page, image=image)
        pages.append(page)
    return actor, book_id, pages


async def bound(kit: ProcessingKit, actor: Actor, book_id: BookId, edition_format: EditionFormat) -> dict[str, object]:
    """Bind an edition of the book, let the board run the job and read the file the fake binder wrote.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :param actor: Account owning the book.
    :type actor: Actor
    :param book_id: Identifier of the book.
    :type book_id: BookId
    :param edition_format: The format to bind.
    :type edition_format: EditionFormat
    :returns: The book as the fake binder and the fake writer of the numbering wrote it.
    :rtype: dict[str, object]
    """
    book = open_for(actor, book_id)
    await kit.editions.start(book, edition_format)
    await kit.work_queue()
    async with kit.editions.opened(book, edition_format) as file:
        assert file.name == f'{make_record().details.title}.{edition_format}'
        return cast('dict[str, object]', json.loads(await anyio.Path(file.path).read_text(encoding='utf-8')))


def editions_root(edition_id: EditionId) -> StorageKey:
    """Give the key of the directory that holds the directory of every edition of a book.

    :param edition_id: An edition of the book.
    :type edition_id: EditionId
    :returns: The key.
    :rtype: StorageKey
    """
    return StorageKey(str(PurePosixPath(BookKeys.edition_directory(edition_id)).parent))


class TestEditions:
    """Tests for Editions.start, Editions.bind, Editions.editions and Editions.opened."""

    async def test_an_edition_binds_every_set_page_in_book_order(self, fx_set_kit: ProcessingKit) -> None:
        """Bind the setting of each page kept in the book, in book order, with the title and its numbering.

        :param fx_set_kit: What the processing services of the test share.
        :type fx_set_kit: ProcessingKit
        """
        actor, book_id, _ = await seeded(fx_set_kit)
        await run_stage(fx_set_kit, actor, book_id, StageRun(stage=Stage.TYPESETTING))

        written = await bound(fx_set_kit, actor, book_id, EditionFormat.EPUB)

        statuses = await fx_set_kit.editions.editions(open_for(actor, book_id))

        expect(written[PAGES_KEY] == [[FIRST_LINE], [SECOND_LINE]])
        expect(written[TITLE_KEY] == make_record().details.title)
        expect(written[IDENTIFIER_KEY] == f'urn:bookreviver:{open_for(actor, book_id).dir_name}')
        expect(PRINTED_KEY in written)

        expect([status.edition.format for status in statuses] == [EditionFormat.EPUB])
        expect(all(status.current and status.edition.size_bytes > 0 for status in statuses))
        assert_expectations()

    async def test_a_book_with_no_page_set_is_not_bound(self, fx_set_kit: ProcessingKit) -> None:
        """Refuse to bind a book whose Typesetting stage has run on no page kept in it.

        :param fx_set_kit: What the processing services of the test share.
        :type fx_set_kit: ProcessingKit
        """
        actor, book_id, _ = await seeded(fx_set_kit)

        with pytest.raises(ConflictError, match='No page kept in the book is set'):
            await fx_set_kit.editions.start(open_for(actor, book_id), EditionFormat.PDF)

    async def test_a_format_the_server_has_no_binder_of_is_refused(self, fx_set_kit: ProcessingKit) -> None:
        """Refuse to bind a format whose tools the server lacks, before a job is put.

        :param fx_set_kit: What the processing services of the test share.
        :type fx_set_kit: ProcessingKit
        """
        actor, book_id, _ = await seeded(fx_set_kit)
        await run_stage(fx_set_kit, actor, book_id, StageRun(stage=Stage.TYPESETTING))
        editions = Editions(
            binders={EditionFormat.PDF: FakeBookBinder()},
            label_writers={EditionFormat.PDF: FakePageLabelWriter()},
            starter=fx_set_kit.starter,
        )

        with pytest.raises(ConflictError, match=r'cannot bind a \.djvu file'):
            await editions.start(open_for(actor, book_id), EditionFormat.DJVU)

    async def test_part_of_the_book_is_bound_with_the_pages_not_set_left_empty(self, fx_set_kit: ProcessingKit) -> None:
        """Bind a book set on one of its pages, with an empty page for the other, and count the pages set.

        :param fx_set_kit: What the processing services of the test share.
        :type fx_set_kit: ProcessingKit
        """
        actor, book_id, pages = await seeded(fx_set_kit)
        await run_stage(fx_set_kit, actor, book_id, StageRun(stage=Stage.TYPESETTING, page_ids=(pages[1].id,)))

        written = await bound(fx_set_kit, actor, book_id, EditionFormat.PDF)

        [status] = await fx_set_kit.editions.editions(open_for(actor, book_id))
        expect(written[PAGES_KEY] == [[], [SECOND_LINE]])
        expect((len(status.edition.versions), status.edition.set_pages) == (2, 1))
        expect(status.current)
        assert_expectations()

    async def test_a_page_set_after_binding_leaves_the_edition_behind(self, fx_set_kit: ProcessingKit) -> None:
        """Tell an edition of part of the book that no longer shows the book once another page is set.

        :param fx_set_kit: What the processing services of the test share.
        :type fx_set_kit: ProcessingKit
        """
        actor, book_id, pages = await seeded(fx_set_kit)
        await run_stage(fx_set_kit, actor, book_id, StageRun(stage=Stage.TYPESETTING, page_ids=(pages[1].id,)))
        await bound(fx_set_kit, actor, book_id, EditionFormat.PDF)

        await run_stage(fx_set_kit, actor, book_id, StageRun(stage=Stage.TYPESETTING, page_ids=(pages[0].id,)))

        statuses = await fx_set_kit.editions.editions(open_for(actor, book_id))
        assert [status.current for status in statuses] == [False]

    async def test_a_page_left_out_after_binding_leaves_the_edition_behind(self, fx_set_kit: ProcessingKit) -> None:
        """Tell an edition that no longer shows the pages of the book once a page is left out of the book.

        :param fx_set_kit: What the processing services of the test share.
        :type fx_set_kit: ProcessingKit
        """
        actor, book_id, pages = await seeded(fx_set_kit)
        await run_stage(fx_set_kit, actor, book_id, StageRun(stage=Stage.TYPESETTING))
        await bound(fx_set_kit, actor, book_id, EditionFormat.PDF)

        def leave_out(repos: BookRepositories, _book_record: BookRecord) -> None:
            """Leave the second page out of the book.

            :param repos: Repositories of the transaction.
            :type repos: BookRepositories
            :param _book_record: Record of the book, which the work does not need.
            :type _book_record: BookRecord
            """
            repos.pages.update(evolve(repos.pages.get(pages[1].id), included=False))

        await fx_set_kit.databases.open(book_id).change(leave_out)

        statuses = await fx_set_kit.editions.editions(open_for(actor, book_id))
        assert [status.current for status in statuses] == [False]

    async def test_a_new_edition_takes_the_place_of_the_last_of_its_format(self, fx_set_kit: ProcessingKit) -> None:
        """Keep one edition of a format, and remove the file of the one it replaces.

        :param fx_set_kit: What the processing services of the test share.
        :type fx_set_kit: ProcessingKit
        """
        actor, book_id, _ = await seeded(fx_set_kit)
        book = open_for(actor, book_id)
        await run_stage(fx_set_kit, actor, book_id, StageRun(stage=Stage.TYPESETTING))
        await bound(fx_set_kit, actor, book_id, EditionFormat.PDF)
        first = (await fx_set_kit.editions.editions(book))[0].edition

        await bound(fx_set_kit, actor, book_id, EditionFormat.PDF)
        await bound(fx_set_kit, actor, book_id, EditionFormat.EPUB)

        statuses = await fx_set_kit.editions.editions(book)
        expect([status.edition.format for status in statuses] == [EditionFormat.PDF, EditionFormat.EPUB])
        expect(statuses[0].edition.id != first.id)
        expect(await book.assets.size_of(BookKeys.edition_directory(first.id)) == 0)
        assert_expectations()

    async def test_a_format_never_bound_has_no_file(self, fx_set_kit: ProcessingKit) -> None:
        """Answer the file of a format the book was never bound in as missing.

        :param fx_set_kit: What the processing services of the test share.
        :type fx_set_kit: ProcessingKit
        """
        actor, book_id, _ = await seeded(fx_set_kit)

        with pytest.raises(NotFoundError, match='no EPUB'):
            async with fx_set_kit.editions.opened(open_for(actor, book_id), EditionFormat.EPUB):
                pass

    async def test_a_page_added_before_the_job_runs_is_bound_empty(self, fx_set_kit: ProcessingKit) -> None:
        """Bind the book as it is when the job runs, with an empty page for a page added after it was put.

        :param fx_set_kit: What the processing services of the test share.
        :type fx_set_kit: ProcessingKit
        """
        actor, book_id, _ = await seeded(fx_set_kit)
        await run_stage(fx_set_kit, actor, book_id, StageRun(stage=Stage.TYPESETTING))
        book = open_for(actor, book_id)
        job = await fx_set_kit.editions.start(book, EditionFormat.PDF)
        await fx_set_kit.seed_scan_page(book_id, order_key='a2')

        await fx_set_kit.work_queue()

        [status] = await fx_set_kit.editions.editions(book)
        expect(book.jobs.get(job.id).state is JobState.SUCCEEDED)
        expect((len(status.edition.versions), status.edition.set_pages) == (3, 2))
        assert_expectations()

    async def test_a_new_title_leaves_the_edition_behind(self, fx_set_kit: ProcessingKit) -> None:
        """Tell an edition that no longer shows the book once its description changes, which the file names.

        :param fx_set_kit: What the processing services of the test share.
        :type fx_set_kit: ProcessingKit
        """
        actor, book_id, _ = await seeded(fx_set_kit)
        await run_stage(fx_set_kit, actor, book_id, StageRun(stage=Stage.TYPESETTING))
        await bound(fx_set_kit, actor, book_id, EditionFormat.PDF)

        def retitle(repos: BookRepositories, book_record: BookRecord) -> None:
            """Give the book a new title.

            :param repos: Repositories of the transaction.
            :type repos: BookRepositories
            :param book_record: Record of the book.
            :type book_record: BookRecord
            """
            repos.book_record.update(evolve(book_record, details=evolve(book_record.details, title=NEW_TITLE)))

        await fx_set_kit.databases.open(book_id).change(retitle)

        statuses = await fx_set_kit.editions.editions(open_for(actor, book_id))
        assert [status.current for status in statuses] == [False]

    async def test_a_failed_binding_keeps_the_last_edition_and_leaves_no_file(self, fx_set_kit: ProcessingKit) -> None:
        """Keep the edition bound before, and remove the file of the new one, when the binding fails midway.

        :param fx_set_kit: What the processing services of the test share.
        :type fx_set_kit: ProcessingKit
        """
        actor, book_id, _ = await seeded(fx_set_kit)
        book = open_for(actor, book_id)
        await run_stage(fx_set_kit, actor, book_id, StageRun(stage=Stage.TYPESETTING))
        await bound(fx_set_kit, actor, book_id, EditionFormat.PDF)
        kept = await fx_set_kit.editions.editions(book)
        fx_set_kit.editions = Editions(
            binders=dict.fromkeys(EditionFormat, FakeBookBinder()),
            label_writers=dict.fromkeys(EditionFormat, BrokenLabelWriter()),
            starter=fx_set_kit.starter,
        )

        job = await fx_set_kit.editions.start(book, EditionFormat.PDF)
        await fx_set_kit.work_queue()

        expect(book.jobs.get(job.id).state is JobState.FAILED)
        expect(await fx_set_kit.editions.editions(book) == kept)
        expect(await book.assets.size_of(editions_root(kept[0].edition.id)) == kept[0].edition.size_bytes)
        assert_expectations()

    async def test_a_cancelled_binding_keeps_the_last_edition_and_its_file(self, fx_set_kit: ProcessingKit) -> None:
        """Keep the edition bound before, and remove the file of the new one, when the user cancels the binding.

        :param fx_set_kit: What the processing services of the test share.
        :type fx_set_kit: ProcessingKit
        """
        actor, book_id, _ = await seeded(fx_set_kit)
        book = open_for(actor, book_id)
        await run_stage(fx_set_kit, actor, book_id, StageRun(stage=Stage.TYPESETTING))
        await bound(fx_set_kit, actor, book_id, EditionFormat.PDF)
        kept = await fx_set_kit.editions.editions(book)

        binder = CancellingBinder(book)
        fx_set_kit.editions = Editions(
            binders=dict.fromkeys(EditionFormat, binder),
            label_writers=dict.fromkeys(EditionFormat, FakePageLabelWriter()),
            starter=fx_set_kit.starter,
        )

        job = await fx_set_kit.editions.start(book, EditionFormat.PDF)
        binder.job_id = job.id
        await fx_set_kit.work_queue()

        expect(book.jobs.get(job.id).state is JobState.CANCELLED)
        expect(await fx_set_kit.editions.editions(book) == kept)
        expect(await book.assets.size_of(editions_root(kept[0].edition.id)) == kept[0].edition.size_bytes)
        assert_expectations()
