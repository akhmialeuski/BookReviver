"""Tests for the recipes of a stage, one for each kind of page, which the processing service keeps."""

from typing import TYPE_CHECKING

import anyio
import pytest
from attrs import evolve
from delayed_assert import assert_expectations, expect

from bookreviver.adapters.ordering.fractional import FractionalOrderKeys
from bookreviver.adapters.persistence.sqlalchemy.book_database import SqlAlchemyBookDatabase
from bookreviver.adapters.persistence.sqlalchemy.repositories import SqlAlchemyRecipeRepository
from bookreviver.domain.errors import InvalidParametersError, NotFoundError
from bookreviver.domain.ids import PageId
from bookreviver.domain.jobs import JobKind, JobState, StageRun
from bookreviver.domain.pages import PageKind, RecipeKind
from bookreviver.domain.recipes import RecipeDraft, RecipeKey, Step
from bookreviver.domain.slices import SliceRequest
from bookreviver.domain.stages import PageStageKey, Stage, StageState, StaleReason
from bookreviver.domain.step_settings import BinarizationMethod, HorizontalAlign, OutputMode, PaperFill, VerticalAlign
from bookreviver.domain.text_scale import TypeParam
from bookreviver.ports.persistence import BookDatabase
from tests.harness.adapters.database import keeps_nothing
from tests.harness.builders.domain import make_page_stage, open_for
from tests.harness.builders.processing import open_book
from tests.harness.builders.spreads import run_stage
from tests.harness.fakes.processors import FAILING_PARAMETER, STRENGTH_PARAMETER, FakeProcessor

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from bookreviver.adapters.persistence.sqlalchemy.books import BookRegistry
    from bookreviver.core.book import Book
    from bookreviver.domain.accounts import Actor
    from bookreviver.domain.books import BookRecord
    from bookreviver.domain.ids import BookDirectoryName, BookId
    from bookreviver.domain.pages import Page
    from bookreviver.domain.recipes import Recipe
    from bookreviver.domain.stages import PageStage
    from bookreviver.ports.persistence import BookRepositories
    from tests.harness.adapters.database import LocatedBookDatabases
    from tests.harness.builders.domain import BookOpener
    from tests.harness.builders.processing import ProcessingKit

pytestmark = pytest.mark.anyio

FAKE_KEY: str = FakeProcessor.spec.key
DESKEW_KEY: str = 'geometry.deskew'
DEWARP_KEY: str = 'geometry.dewarp'
NORMALIZE_KEY: str = 'geometry.normalize'
TEXT_SIZE_KEY: str = 'geometry.text_size'
# Tasks that ask for the recipes of one stage at the same time
TASKS: int = 2
GEOMETRY_STEPS: tuple[str, ...] = (
    'geometry.perspective',
    DESKEW_KEY,
    DEWARP_KEY,
    'geometry.crop',
    'geometry.text_size',
    NORMALIZE_KEY,
)
# The Cleanup steps of the recipe of pictures in the order they run, which the recipe of text pages has the despeckling and
# the thickness between
CLEANUP_STEPS: tuple[str, ...] = ('cleanup.binarize', 'cleanup.despeckle', 'cleanup.eraser')
TEXT_CLEANUP_STEPS: tuple[str, ...] = (
    'cleanup.binarize',
    'cleanup.despeckle',
    'cleanup.thickness',
    'cleanup.eraser',
)
TEXT_STRENGTH: int = 2
EVERYTHING: SliceRequest = SliceRequest(limit=100)
BUSY_REASON: str = 'book is busy'
METHOD_PARAMETER: str = 'method'
MODE_PARAMETER: str = 'mode'
REMOVED_PARAMETER: str = 'removed'
# The methods of the default recipes
PROJECTION: str = 'projection'
TEXT_LINES: str = 'text-lines'
HOUGH: str = 'hough'
PAGE_EDGES: str = 'page-edges'


async def recipes_of(kit: ProcessingKit, actor: Actor, book_id: BookId, stage: Stage) -> dict[RecipeKind, Recipe]:
    """Read the recipes of a stage, by the kind of page.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :param actor: Account owning the book.
    :type actor: Actor
    :param book_id: Identifier of the book whose recipes are read.
    :type book_id: BookId
    :param stage: The stage.
    :type stage: Stage
    :returns: The recipe of each kind.
    :rtype: dict[RecipeKind, Recipe]
    """
    listed = await kit.service().recipes(open_for(actor, book_id), stage, EVERYTHING)
    return {recipe.kind: recipe for recipe in listed.items}


async def save_stage_records(book_id: BookId, *records: PageStage, databases: LocatedBookDatabases) -> None:
    """Store records of the Geometry stage, as earlier runs of the pages would have.

    :param book_id: Identifier of the book owning the pages of the records.
    :type book_id: BookId
    :param records: The records to store.
    :type records: PageStage
    :param databases: Opens the databases of the books of the test.
    :type databases: LocatedBookDatabases
    """

    def save(repos: BookRepositories, _book_record: BookRecord) -> None:
        """Save the records.

        :param repos: Repositories of the transaction.
        :type repos: BookRepositories
        :param _book_record: Record of the book, which the work does not need.
        :type _book_record: BookRecord
        """
        for record in records:
            repos.page_stages.save(record)

    await databases.open(book_id).change(save)


async def geometry_state(book_id: BookId, page: Page, *, databases: LocatedBookDatabases) -> StageState:
    """Read the state of the record of the Geometry stage of a page as committed.

    :param book_id: Identifier of the book.
    :type book_id: BookId
    :param page: The page.
    :type page: Page
    :param databases: Opens the databases of the books of the test.
    :type databases: LocatedBookDatabases
    :returns: The state of the record.
    :rtype: StageState
    """
    record = await databases.open(book_id).read(
        lambda repos: repos.page_stages.get(PageStageKey(page.id, Stage.GEOMETRY))
    )
    return record.state


class TestRecipes:
    """Tests for ProcessingService.recipes."""

    async def test_default_recipes_are_created_the_first_time_a_stage_is_asked_for(self, fx_kit: ProcessingKit) -> None:
        """Verify the recipe of every kind of a stage is the template, with the default parameters filled in.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        actor, book_id = await fx_kit.seed_book()
        recipes = await recipes_of(fx_kit, actor, book_id, Stage.GEOMETRY)
        expect(list(recipes) == list(RecipeKind))
        expect(
            all(
                [(step.processor_key, dict(step.params)) for step in recipe.steps]
                == [(FAKE_KEY, {STRENGTH_PARAMETER: 1, FAILING_PARAMETER: False})]
                for recipe in recipes.values()
            )
        )
        assert_expectations()

    async def test_default_geometry_recipe_finds_the_sheet_levels_flattens_cuts_the_frame_and_normalizes(
        self, fx_cv_kit: ProcessingKit
    ) -> None:
        """Verify a new book is straightened in six steps, the sheet first and the page of the book last.

        The recipe of text pages turns the page by the projection of its ink and flattens it by the curves of its lines
        of text.

        :param fx_cv_kit: The processing kit with the real OpenCV plugins.
        :type fx_cv_kit: ProcessingKit
        """
        actor, book_id = await fx_cv_kit.seed_book()
        recipe = (await recipes_of(fx_cv_kit, actor, book_id, Stage.GEOMETRY))[RecipeKind.TEXT]
        methods = {step.processor_key: step.params.get(METHOD_PARAMETER) for step in recipe.steps}
        expect([step.processor_key for step in recipe.steps] == list(GEOMETRY_STEPS))
        expect(all(step.enabled for step in recipe.steps))
        expect(methods[DESKEW_KEY] == PROJECTION)
        expect(methods[DEWARP_KEY] == TEXT_LINES)
        assert_expectations()

    async def test_default_geometry_recipes_follow_lines_of_text_or_the_edges_of_the_sheet(
        self, fx_cv_kit: ProcessingKit
    ) -> None:
        """Verify the pictures are straightened by Hough lines and the edges of the sheet, and text and blanks by text.

        :param fx_cv_kit: The processing kit with the real OpenCV plugins.
        :type fx_cv_kit: ProcessingKit
        """
        actor, book_id = await fx_cv_kit.seed_book()
        recipes = await recipes_of(fx_cv_kit, actor, book_id, Stage.GEOMETRY)
        methods = {
            kind: (
                {step.processor_key: step.params.get(METHOD_PARAMETER) for step in recipe.steps}[DESKEW_KEY],
                {step.processor_key: step.params.get(METHOD_PARAMETER) for step in recipe.steps}[DEWARP_KEY],
            )
            for kind, recipe in recipes.items()
        }
        assert methods == {
            RecipeKind.TEXT: (PROJECTION, TEXT_LINES),
            RecipeKind.COLOR_PICTURE: (HOUGH, PAGE_EDGES),
            RecipeKind.BW_PICTURE: (HOUGH, PAGE_EDGES),
            RecipeKind.BLANK: (PROJECTION, TEXT_LINES),
        }

    async def test_new_books_use_scan_paper_and_keep_plate_scale(self, fx_cv_kit: ProcessingKit) -> None:
        """New recipes preserve the paper at placement and only align body text to the gutter.

        :param fx_cv_kit: The processing kit with real plugins.
        :type fx_cv_kit: ProcessingKit
        """
        actor, book_id = await fx_cv_kit.seed_book()
        recipes = await recipes_of(fx_cv_kit, actor, book_id, Stage.GEOMETRY)
        for kind, recipe in recipes.items():
            placement = next(step.params for step in recipe.steps if step.processor_key == NORMALIZE_KEY)
            measure = next(step.params for step in recipe.steps if step.processor_key == TEXT_SIZE_KEY)
            assert placement['fill'] == PaperFill.PAPER
            assert bool(measure.get(TypeParam.KEEP_TYPE)) == (kind in {RecipeKind.COLOR_PICTURE, RecipeKind.BW_PICTURE})
            if kind is RecipeKind.TEXT:
                assert placement['align_horizontal'] == HorizontalAlign.INNER
                assert placement['align_vertical'] == VerticalAlign.SCAN

    async def test_default_cleanup_recipes_keep_pictures_in_tones_and_make_text_black_and_white(
        self, fx_cv_kit: ProcessingKit
    ) -> None:
        """Verify the recipes of text and blank pages binarize, despeckle and thin the strokes, and the pictures do not.

        The steps of the recipe of text pages run in the order binarize, despeckle, thickness, eraser. The pictures are
        gray and not despeckled.

        :param fx_cv_kit: The processing kit with the real OpenCV plugins.
        :type fx_cv_kit: ProcessingKit
        """
        actor, book_id = await fx_cv_kit.seed_book()
        recipes = await recipes_of(fx_cv_kit, actor, book_id, Stage.CLEANUP)
        text, picture = recipes[RecipeKind.TEXT], recipes[RecipeKind.BW_PICTURE]

        expect([step.processor_key for step in text.steps] == list(TEXT_CLEANUP_STEPS))
        expect(
            [(step.params.get(MODE_PARAMETER), step.params.get(METHOD_PARAMETER)) for step in text.steps[:1]]
            == [(OutputMode.MIXED, BinarizationMethod.SAUVOLA)]
        )
        expect(text.steps[1].params[STRENGTH_PARAMETER] == TEXT_STRENGTH)

        expect([step.processor_key for step in picture.steps] == [CLEANUP_STEPS[0], CLEANUP_STEPS[2]])
        expect(picture.steps[0].params[MODE_PARAMETER] == 'gray')
        expect([step.processor_key for step in recipes[RecipeKind.BLANK].steps] == list(TEXT_CLEANUP_STEPS))
        assert_expectations()

    async def test_a_plate_and_a_frontispiece_are_cleaned_by_the_recipe_of_pictures_and_a_text_page_by_text(
        self, fx_cv_kit: ProcessingKit
    ) -> None:
        """Verify the recipe of each page of a book is the one of its kind.

        :param fx_cv_kit: The processing kit with the real OpenCV plugins.
        :type fx_cv_kit: ProcessingKit
        """
        _actor, book_id = await fx_cv_kit.seed_book()
        pages = []
        for index, kind in enumerate((PageKind.TEXT, PageKind.PLATE, PageKind.FRONTISPIECE)):
            page, _ = await fx_cv_kit.seed_scan_page(book_id, order_key=f'a{index}', kind=kind)
            pages.append(page)
        stored_pages = await fx_cv_kit.databases.open(book_id).read(
            lambda repos: repos.pages.list_by_ids([page.id for page in pages])
        )
        picked = await fx_cv_kit.recipes.for_pages(await open_book(fx_cv_kit, book_id), Stage.CLEANUP, stored_pages)
        assert [picked[page.id].kind for page in pages] == [
            RecipeKind.TEXT,
            RecipeKind.COLOR_PICTURE,
            RecipeKind.COLOR_PICTURE,
        ]

    async def test_asking_again_returns_the_recipes_that_were_created(self, fx_kit: ProcessingKit) -> None:
        """Verify the default recipes are made once, so a second request finds the same recipes.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        actor, book_id = await fx_kit.seed_book()
        first = await recipes_of(fx_kit, actor, book_id, Stage.GEOMETRY)
        again = await recipes_of(fx_kit, actor, book_id, Stage.GEOMETRY)
        assert first == again

    @pytest.mark.parametrize(
        ('stored', 'listed'),
        [
            pytest.param(
                {STRENGTH_PARAMETER: 1},
                {STRENGTH_PARAMETER: 1, FAILING_PARAMETER: False},
                id='a-parameter-the-processor-gained',
            ),
            pytest.param(
                {STRENGTH_PARAMETER: 1, REMOVED_PARAMETER: 5},
                {STRENGTH_PARAMETER: 1, REMOVED_PARAMETER: 5},
                id='a-parameter-it-refuses',
            ),
        ],
    )
    async def test_steps_are_listed_in_the_form_their_processor_writes_today(
        self, fx_kit: ProcessingKit, stored: dict[str, object], listed: dict[str, object]
    ) -> None:
        """Verify a recipe stored before its processor gained a parameter lists the default, so a form opens unchanged.

        A step whose stored parameters the processor refuses is listed as stored, since the list has no right to drop
        what a run will report.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param stored: Parameters of the step as they were stored.
        :type stored: dict[str, object]
        :param listed: Parameters the list is expected to give.
        :type listed: dict[str, object]
        """
        actor, book_id = await fx_kit.seed_book()
        text = (await recipes_of(fx_kit, actor, book_id, Stage.GEOMETRY))[RecipeKind.TEXT]
        await fx_kit.databases.open(book_id).change(
            lambda repos, _book_record: repos.recipes.update(
                evolve(text, steps=(evolve(text.steps[0], params=stored),))
            ),
        )
        again = (await recipes_of(fx_kit, actor, book_id, Stage.GEOMETRY))[RecipeKind.TEXT]
        assert [dict(step.params) for step in again.steps] == [listed]

    async def test_stage_without_a_recipe_by_default_is_not_found(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Reject a stage no template exists for, such as the import.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id = await fx_kit.seed_book()
        with pytest.raises(NotFoundError):
            await fx_kit.service().recipes(fx_open_book(actor, book_id), Stage.IMPORT, EVERYTHING)


class TestSaveRecipe:
    """Tests for ProcessingService.save_recipe."""

    async def test_steps_are_stored_with_their_defaults_filled_in(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify the parameters a recipe stores are the checked ones, so equal recipes are equal.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id = await fx_kit.seed_book()
        text = (await recipes_of(fx_kit, actor, book_id, Stage.GEOMETRY))[RecipeKind.TEXT]
        draft = RecipeDraft(steps=[Step(processor_key=FAKE_KEY, params={STRENGTH_PARAMETER: 5})])
        saved = await fx_kit.service().save_recipe(
            fx_open_book(actor, book_id), RecipeKey(Stage.GEOMETRY, text.id), draft
        )
        expect((saved.id, saved.kind) == (text.id, RecipeKind.TEXT))
        expect(dict(saved.steps[0].params) == {STRENGTH_PARAMETER: 5, FAILING_PARAMETER: False})
        assert_expectations()

    @pytest.mark.parametrize(
        ('steps', 'match'),
        [
            ([], 'at least one step'),
            ([Step(processor_key=FAKE_KEY, enabled=False)], 'switched on'),
            ([Step(processor_key='geometry.missing')], 'no processor'),
            ([Step(processor_key='cleanup.fake')], 'not to the Geometry stage'),
            ([Step(processor_key=FAKE_KEY, params={'unknown': 1})], 'Unknown parameters'),
        ],
        ids=['no-steps', 'all-steps-off', 'unknown-processor', 'wrong-stage', 'bad-parameters'],
    )
    async def test_steps_that_do_not_fit_their_processors_are_rejected(
        self, fx_kit: ProcessingKit, steps: list[Step], match: str, fx_open_book: BookOpener
    ) -> None:
        """Reject a recipe with no step, none switched on, an unknown or foreign processor, or bad parameters.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param steps: Steps of the recipe under test.
        :type steps: list[Step]
        :param match: Text the error says.
        :type match: str
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id = await fx_kit.seed_book()
        text = (await recipes_of(fx_kit, actor, book_id, Stage.GEOMETRY))[RecipeKind.TEXT]
        with pytest.raises(InvalidParametersError, match=match):
            await fx_kit.service().save_recipe(
                fx_open_book(actor, book_id), RecipeKey(Stage.GEOMETRY, text.id), RecipeDraft(steps=steps)
            )

    async def test_pages_the_recipe_processed_are_marked_stale_and_nothing_is_run(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify editing a recipe marks its pages stale and queues no job.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id = await fx_kit.seed_book()
        page, _ = await fx_kit.seed_scan_page(book_id)
        await fx_kit.seed_base_version(book_id, page)
        recipe = (await recipes_of(fx_kit, actor, book_id, Stage.GEOMETRY))[RecipeKind.TEXT]
        await save_stage_records(
            book_id, make_page_stage(page_id=page.id, recipe_id=recipe.id), databases=fx_open_book.databases
        )

        draft = RecipeDraft(steps=[Step(processor_key=FAKE_KEY, params={STRENGTH_PARAMETER: 2})])
        await fx_kit.service().save_recipe(fx_open_book(actor, book_id), RecipeKey(Stage.GEOMETRY, recipe.id), draft)

        record = await fx_open_book.databases.open(book_id).read(
            lambda repos: repos.page_stages.get(PageStageKey(page.id, Stage.GEOMETRY))
        )

        expect((record.state, record.stale_reason) == (StageState.STALE, StaleReason.RECIPE))
        expect(fx_kit.board.put_jobs == [])
        assert_expectations()

    async def test_only_the_pages_of_the_edited_recipe_are_marked_stale(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a page processed by the recipe of another kind stays up to date.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id = await fx_kit.seed_book()
        first, _ = await fx_kit.seed_scan_page(book_id, order_key='a0')
        second, _ = await fx_kit.seed_scan_page(book_id, order_key='a1', kind=PageKind.PLATE)
        for page in (first, second):
            await fx_kit.seed_base_version(book_id, page)
        recipes = await recipes_of(fx_kit, actor, book_id, Stage.GEOMETRY)
        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))
        draft = RecipeDraft(steps=[Step(processor_key=FAKE_KEY, params={STRENGTH_PARAMETER: 9})])
        await fx_kit.service().save_recipe(
            fx_open_book(actor, book_id), RecipeKey(Stage.GEOMETRY, recipes[RecipeKind.TEXT].id), draft
        )
        states = [await geometry_state(book_id, page, databases=fx_open_book.databases) for page in (first, second)]
        assert states == [StageState.STALE, StageState.FRESH]

    async def test_a_step_added_switched_off_keeps_its_parameters_and_leaves_the_pages_up_to_date(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a step that is switched off stays in the recipe with its checked parameters, and no page reads it.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id = await fx_kit.seed_book()
        page, _ = await fx_kit.seed_scan_page(book_id)
        await fx_kit.seed_base_version(book_id, page)
        recipe = (await recipes_of(fx_kit, actor, book_id, Stage.GEOMETRY))[RecipeKind.TEXT]
        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))
        steps = [
            Step(step_id=recipe.steps[0].step_id, processor_key=FAKE_KEY),
            Step(processor_key=FAKE_KEY, params={STRENGTH_PARAMETER: 9}, enabled=False),
        ]
        await fx_kit.service().save_recipe(
            fx_open_book(actor, book_id), RecipeKey(Stage.GEOMETRY, recipe.id), RecipeDraft(steps=steps)
        )
        stored = (await recipes_of(fx_kit, actor, book_id, Stage.GEOMETRY))[RecipeKind.TEXT]
        expect([(step.enabled, step.params[STRENGTH_PARAMETER]) for step in stored.steps] == [(True, 1), (False, 9)])
        expect(await geometry_state(book_id, page, databases=fx_open_book.databases) is StageState.FRESH)
        assert_expectations()

    async def test_switching_a_step_off_makes_the_pages_that_ran_it_stale(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a page that ran a step is stale once the step is switched off, and up to date when it is on again.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id = await fx_kit.seed_book()
        page, _ = await fx_kit.seed_scan_page(book_id)
        await fx_kit.seed_base_version(book_id, page)
        recipe = (await recipes_of(fx_kit, actor, book_id, Stage.GEOMETRY))[RecipeKind.TEXT]
        key = RecipeKey(Stage.GEOMETRY, recipe.id)
        kept = Step(step_id=recipe.steps[0].step_id, processor_key=FAKE_KEY)
        switched = Step(processor_key=FAKE_KEY, params={STRENGTH_PARAMETER: 9})
        await fx_kit.service().save_recipe(fx_open_book(actor, book_id), key, RecipeDraft(steps=[kept, switched]))
        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))
        states: list[StageState] = []
        for enabled in (False, True):
            draft = RecipeDraft(steps=[kept, evolve(switched, enabled=enabled)])
            await fx_kit.service().save_recipe(fx_open_book(actor, book_id), key, draft)
            states.append(await geometry_state(book_id, page, databases=fx_open_book.databases))
        assert states == [StageState.STALE, StageState.FRESH]

    async def test_recipe_of_another_stage_is_not_found_and_stays_as_it_was(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Reject a save of a recipe through the address of another stage, and rewrite nothing.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id = await fx_kit.seed_book()
        recipe = (await recipes_of(fx_kit, actor, book_id, Stage.GEOMETRY))[RecipeKind.TEXT]
        hijacked = RecipeDraft(steps=[Step(processor_key=FAKE_KEY, params={STRENGTH_PARAMETER: 9})])
        with pytest.raises(NotFoundError):
            await fx_kit.service().save_recipe(
                fx_open_book(actor, book_id), RecipeKey(Stage.CLEANUP, recipe.id), hijacked
            )
        assert (
            await fx_open_book.databases.open(book_id).read(lambda repos: repos.recipes.get(recipe.id))
        ).steps == recipe.steps


class TestStartRun:
    """Tests for ProcessingService.start_run."""

    async def test_job_is_put_on_the_board_with_its_parameters(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a run is a job of kind run-stage that the board holds, queued, with the parameters of the run.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id = await fx_kit.seed_book()
        page, _ = await fx_kit.seed_scan_page(book_id)
        run = StageRun(stage=Stage.GEOMETRY, page_ids=(page.id,))

        job = await fx_kit.service().start_run(fx_open_book(actor, book_id), Stage.GEOMETRY, run, asker=actor)
        held = fx_kit.board.get(job.id)

        expect((held.kind, held.state) == (JobKind.RUN_STAGE, JobState.QUEUED))
        expect(held.asked(StageRun) == run)
        expect(fx_kit.board.put_jobs == [job])
        assert_expectations()

    async def test_run_waits_while_a_collection_is_active(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Queue a run asked for during a collection behind it, so the board starts it when the collection has ended.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id = await fx_kit.seed_book()
        collection = await fx_kit.service().start_collection(fx_open_book(actor, book_id))
        run = await fx_kit.service().start_run(
            fx_open_book(actor, book_id), Stage.GEOMETRY, StageRun(stage=Stage.GEOMETRY), asker=actor
        )
        expect(run.state is JobState.QUEUED)
        expect(fx_kit.board.put_jobs == [collection, run])
        assert_expectations()

    async def test_collection_that_a_run_queues_is_left_out_while_another_job_processes_the_book(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify the collection of a finished run is not queued behind a job that is active, which is no error.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id = await fx_kit.seed_book()
        await fx_kit.service().start_run(
            fx_open_book(actor, book_id), Stage.GEOMETRY, StageRun(stage=Stage.GEOMETRY), asker=actor
        )

        starter = fx_kit.starter
        collection = starter.queue_collection(await open_book(fx_kit, book_id))

        expect(collection.state is JobState.QUEUED)
        expect([job.kind for job in fx_kit.board.put_jobs] == [JobKind.RUN_STAGE, JobKind.COLLECT_VERSIONS])
        assert_expectations()

    async def test_page_of_another_book_is_not_found(self, fx_kit: ProcessingKit, fx_open_book: BookOpener) -> None:
        """Reject a run that names a page the book does not have.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id = await fx_kit.seed_book()
        run = StageRun(stage=Stage.GEOMETRY, page_ids=(PageId(book_id),))
        with pytest.raises(NotFoundError):
            await fx_kit.service().start_run(fx_open_book(actor, book_id), Stage.GEOMETRY, run, asker=actor)


class ReadGate:
    """Holds the first read of the recipes of each book database until every one of them has made it.

    A request that finds no recipes stores the defaults in a ``Book.change`` of its own, so two requests that both read
    none meet in that change. The gate makes them both read before either of them stores, which is the order that
    matters.

    :ivar reads: How many book databases have made their first read.
    """

    def __init__(self, parties: int) -> None:
        """Wait for as many book databases as there are parties.

        :param parties: Number of book databases that read.
        :type parties: int
        """
        self.reads = 0
        self._parties = parties
        self._all_read = anyio.Event()

    def opener(
        self, books: BookRegistry, monkeypatch: pytest.MonkeyPatch
    ) -> Callable[[BookDirectoryName], BookDatabase]:
        """Make the opener of the book databases whose first read is held, which a book is opened over.

        The recipe book reads in a transaction that only reads before it opens a change, and a book database makes no
        other read while it asks for the recipes of a stage, so the first read of the book database is the one held.

        :param books: Registry of the books of the test, which opens the databases.
        :type books: BookRegistry
        :param monkeypatch: Fixture that restores the book databases when the test ends.
        :type monkeypatch: pytest.MonkeyPatch
        :returns: Function from the directory name of a book to its database, to register with ``BookDatabase``.
        :rtype: Callable[[BookDirectoryName], BookDatabase]
        """

        def open_held(dir_name: BookDirectoryName) -> BookDatabase:
            """Open the database of a book, holding its first read.

            :param dir_name: Name of the directory of the book.
            :type dir_name: BookDirectoryName
            :returns: The database of the book.
            :rtype: BookDatabase
            """
            database = SqlAlchemyBookDatabase(
                dir_name, books=books, order_keys=FractionalOrderKeys(), upkeep=keeps_nothing
            )
            self._hold_first_read(database, monkeypatch)
            return database

        return open_held

    def _hold_first_read(self, database: BookDatabase, monkeypatch: pytest.MonkeyPatch) -> None:
        """Hold the first read that a book database makes until every party has read.

        :param database: Book database of one of the tasks.
        :type database: BookDatabase
        :param monkeypatch: Fixture that restores the book database when the test ends.
        :type monkeypatch: pytest.MonkeyPatch
        """
        read = database.read
        waited = False

        async def gated[T](work: Callable[[BookRepositories], T]) -> T:
            """Read as the book database does, and wait on the first call until every book database has read.

            :param work: Function over the repositories of the transaction.
            :type work: Callable[[BookRepositories], T]
            :returns: What the work returns.
            :rtype: T
            """
            nonlocal waited
            found = await read(work)
            if not waited:
                waited = True
                self.reads += 1
                if self.reads == self._parties:
                    self._all_read.set()
                await self._all_read.wait()
            return found

        monkeypatch.setattr(database, 'read', gated)


class TestDefaultRecipesInChanges:
    """Tests for the creation of the default recipes by tasks that ask for the stage at the same time."""

    async def test_two_tasks_that_both_found_no_recipes_store_one_set(
        self, fx_kit: ProcessingKit, fx_books: BookRegistry, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify the task that enters the change second reads again, finds the recipes, and adds none.

        Both tasks have read an empty stage before either enters its change, which the gate proves, so the second one
        reaches the change with nothing in hand but a stale read. It must come out with the recipes of the first.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_books: Registry of the books of the test, which opens their databases.
        :type fx_books: BookRegistry
        :param monkeypatch: Fixture that restores the catalogue databases and the repository.
        :type monkeypatch: pytest.MonkeyPatch
        """
        _, book_id = await fx_kit.seed_book()
        gate = ReadGate(parties=TASKS)
        BookDatabase.register(gate.opener(fx_books, monkeypatch))
        books = [await open_book(fx_kit, book_id) for _ in range(TASKS)]
        BookDatabase.register(
            lambda dir_name: SqlAlchemyBookDatabase(
                dir_name, books=fx_books, order_keys=FractionalOrderKeys(), upkeep=keeps_nothing
            )
        )
        stored_sets: list[int] = []
        add_many = SqlAlchemyRecipeRepository.add_many

        def counting(recipes: SqlAlchemyRecipeRepository, entities: Sequence[Recipe]) -> Sequence[Recipe]:
            """Count the recipes each call of ``add_many`` stores, then store them.

            :param recipes: The repository the call was made on.
            :type recipes: SqlAlchemyRecipeRepository
            :param entities: The recipes to store.
            :type entities: Sequence[Recipe]
            :returns: The recipes as stored.
            :rtype: Sequence[Recipe]
            """
            stored_sets.append(len(entities))
            return add_many(recipes, entities)

        monkeypatch.setattr(SqlAlchemyRecipeRepository, 'add_many', counting)
        answers: list[list[Recipe]] = []

        async def ask(book: Book) -> None:
            """Ask for the recipes of the geometry stage through the book of one task.

            :param book: The open book of the task.
            :type book: Book
            """
            answers.append(await fx_kit.recipes.recipes(book, Stage.GEOMETRY))

        async with anyio.create_task_group() as tasks:
            for book in books:
                tasks.start_soon(ask, book)
        stored = await fx_kit.databases.open(book_id).read(lambda repos: repos.recipes.list_for_stage(Stage.GEOMETRY))
        expect(gate.reads == TASKS)
        expect(stored_sets == [len(RecipeKind)])
        expect(len(stored) == len(RecipeKind))
        expect(len(answers) == TASKS)
        expect(all([recipe.id for recipe in answer] == [recipe.id for recipe in stored] for answer in answers))
        assert_expectations()
