"""Tests for the freshness of a stage worked out from its inputs, with no mark written by the change of an input."""

from typing import TYPE_CHECKING, Any, cast, override
from unittest.mock import patch
from uuid import uuid4

import pytest
from attrs import evolve
from delayed_assert import assert_expectations, expect

from bookreviver.domain.errors import InvalidParametersError
from bookreviver.domain.ids import StepId
from bookreviver.domain.jobs import StageRun
from bookreviver.domain.margins import NormalizeParam
from bookreviver.domain.recipes import RecipeDraft
from bookreviver.domain.stages import PageStageKey, Stage, StageState
from bookreviver.domain.step_values import ValueScope
from bookreviver.domain.versions import VersionState
from bookreviver.plugins.geometry.normalize_book import NormalizeBook
from bookreviver.services.stage_freshness import StageFreshness
from tests.harness.builders.page_batches import PageValues
from tests.harness.builders.processing import open_book
from tests.harness.builders.spreads import head_of, run_stage
from tests.harness.fakes.processing import FakeCatalogue
from tests.harness.fakes.processors import STRENGTH_PARAMETER, FakeProcessor
from tests.integration.services.test_margins_book import seed_book
from tests.integration.services.test_page_settings import on, ran_book, step_of, strength_field
from tests.integration.services.test_processing_versions import ran_geometry, ran_two_steps

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from bookreviver.core.plugins import ProcessorCatalog
    from bookreviver.domain.ids import BookId
    from bookreviver.domain.metadata import MetadataMap
    from bookreviver.domain.pages import Page
    from bookreviver.domain.recipes import Recipe
    from bookreviver.ports.persistence import BookRepositories
    from tests.harness.builders.domain import BookOpener
    from tests.harness.builders.processing import ProcessingKit

pytestmark = pytest.mark.anyio

# A margin of the normalize step other than the one it starts with, in millimetres
WIDER_MARGIN: float = 30.0
# A strength of the fake step other than the one the recipe gives it
STRONGER: int = 4
# The pages of the small book and of the large book whose reads are counted
SMALL_BOOK: int = 3
LARGE_BOOK: int = 30
# A size of the page the recipe gives in full, which is not the one the book works out for the sheets
GIVEN_SIZE_PX: tuple[int, int] = (1_000, 1_400)


async def stale_pages(
    kit: ProcessingKit,
    book_id: BookId,
    pages: Sequence[Page],
    *,
    processors: ProcessorCatalog | None = None,
    through: Callable[[BookRepositories], BookRepositories] | None = None,
) -> list[bool]:
    """Work out, from the inputs alone, whether the geometry of each page is out of date.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :param book_id: Identifier of the book.
    :type book_id: BookId
    :param pages: The pages, each with a record of the geometry.
    :type pages: Sequence[Page]
    :param processors: The processors the judging knows, or None for those of the kit.
    :type processors: ProcessorCatalog | None
    :param through: What the judging reads the repositories through, or None for the repositories themselves.
    :type through: Callable[[BookRepositories], BookRepositories] | None
    :returns: Whether each page is out of date, in the order of the pages.
    :rtype: list[bool]
    """
    freshness = StageFreshness(processors=kit.processors if processors is None else processors)

    def work(repos: BookRepositories) -> list[bool]:
        """Judge the records of the pages.

        :param repos: Repositories of the transaction.
        :type repos: BookRepositories
        :returns: Whether each page is out of date.
        :rtype: list[bool]
        """
        keys = [PageStageKey(page.id, Stage.GEOMETRY) for page in pages]
        records = [repos.page_stages.get(key) for key in keys]
        stale = freshness.stale(repos if through is None else through(repos), records)
        return [key in stale for key in keys]

    return await (await open_book(kit, book_id)).read(work)


class RefusingProcessor(FakeProcessor):
    """The fake processor of the geometry as a later release writes it, which refuses every parameter stored."""

    @override
    def validate_params(self, raw: MetadataMap) -> MetadataMap:
        """Refuse the parameters.

        :param raw: Parameters to check.
        :type raw: MetadataMap
        :returns: Nothing, since it always refuses.
        :rtype: MetadataMap
        :raises InvalidParametersError: Always.
        """
        err_msg = 'The parameters are no longer known.'
        raise InvalidParametersError(err_msg)


class SizedByItself(NormalizeBook):
    """A half that reads the book whose parameters leave nothing to it, as a page size given in full does."""

    @override
    def leaves_to_book(self, params: MetadataMap) -> bool:
        """Tell that no field is left to the book.

        :param params: Parameters of the step.
        :type params: MetadataMap
        :returns: False.
        :rtype: bool
        """
        return False


class SelfSizedProcessor(FakeProcessor):
    """The fake processor of the geometry with a half that reads the book and is left nothing by its parameters."""

    book_step = SizedByItself(FakeProcessor.spec.key)


class NoRecipes:
    """The recipes of a book that has none for the stage asked."""

    def list_for_stage(self, stage: Stage) -> list[Recipe]:
        """List no recipe.

        :param stage: The stage.
        :type stage: Stage
        :returns: An empty list.
        :rtype: list[Recipe]
        """
        del stage
        return []


class WithoutRecipes:
    """The repositories of a transaction, whose recipes list none."""

    def __init__(self, repos: BookRepositories) -> None:
        """Hide the recipes of the repositories.

        :param repos: Repositories of the transaction.
        :type repos: BookRepositories
        """
        self._repos = repos
        self.recipes = NoRecipes()

    def __getattr__(self, name: str) -> Any:
        """Give any other repository as it is.

        :param name: Name of the repository.
        :type name: str
        :returns: The repository.
        :rtype: Any
        """
        return getattr(self._repos, name)


def without_recipes(repos: BookRepositories) -> BookRepositories:
    """Read the repositories of a transaction with no recipe for any stage.

    :param repos: Repositories of the transaction.
    :type repos: BookRepositories
    :returns: The repositories, whose recipes list none.
    :rtype: BookRepositories
    """
    return cast('BookRepositories', WithoutRecipes(repos))


class CountingRepositories:
    """The repositories of a transaction, counting every call of a method of any of them, which is a query each."""

    def __init__(self, repos: BookRepositories) -> None:
        """Count the calls made through the repositories.

        :param repos: Repositories of the transaction.
        :type repos: BookRepositories
        """
        self._repos = repos
        self.calls = 0

    def __getattr__(self, name: str) -> Any:
        """Give a repository whose methods count their calls.

        :param name: Name of the repository.
        :type name: str
        :returns: The counting repository.
        :rtype: Any
        """
        return CountingRepository(self, getattr(self._repos, name))


class CountingRepository:
    """One repository whose method calls are counted by the repositories it belongs to."""

    def __init__(self, counter: CountingRepositories, repository: object) -> None:
        """Count the calls of a repository.

        :param counter: The repositories that count.
        :type counter: CountingRepositories
        :param repository: The repository.
        :type repository: object
        """
        self._counter = counter
        self._repository = repository

    def __getattr__(self, name: str) -> Any:
        """Give a method of the repository that counts its call.

        :param name: Name of the method.
        :type name: str
        :returns: The method.
        :rtype: Any
        """
        method = getattr(self._repository, name)

        def counted(*args: object, **kwargs: object) -> object:
            """Count the call, then make it.

            :param args: Positional arguments.
            :type args: object
            :param kwargs: Keyword arguments.
            :type kwargs: object
            :returns: What the method returns.
            :rtype: object
            """
            self._counter.calls += 1
            return method(*args, **kwargs)

        return counted


async def reads_for(kit: ProcessingKit, count: int, fx_open_book: BookOpener) -> int:
    """Run the geometry on a book of some pages with a value for the odd ones, and count the reads of its freshness.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :param count: Number of pages of the book.
    :type count: int
    :param fx_open_book: Opens the books of the test with their databases.
    :type fx_open_book: BookOpener
    :returns: The calls of repository methods that judging every page makes.
    :rtype: int
    """
    actor, book_id, pages, step_id = await ran_book(kit, count=count)
    await kit.page_settings().change(
        fx_open_book(actor, book_id), strength_field(step_id, on(ValueScope.ODD)), STRONGER
    )
    freshness = StageFreshness(processors=kit.processors)

    def work(repos: BookRepositories) -> int:
        """Judge every page through repositories that count.

        :param repos: Repositories of the transaction.
        :type repos: BookRepositories
        :returns: The calls made.
        :rtype: int
        """
        records = list(repos.page_stages.list_for_stage(Stage.GEOMETRY))
        counting = CountingRepositories(repos)
        freshness.stale(cast('BookRepositories', counting), records)
        return counting.calls

    assert len(pages) == count
    return await (await open_book(kit, book_id)).read(work)


class TestFreshness:
    """Tests for the freshness of the geometry of pages, which no change of an input marks."""

    async def test_the_version_a_run_made_is_the_one_the_inputs_give(self, fx_kit: ProcessingKit) -> None:
        """Verify the identifier worked out from the inputs is the one the run made, so the page reads fresh.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        _, book_id, page, version = await ran_geometry(fx_kit)
        expect(await stale_pages(fx_kit, book_id, [page]) == [False])
        expect((await head_of(fx_kit, book_id, page, Stage.GEOMETRY)).id == version.id)
        assert_expectations()

    async def test_a_setting_of_the_page_makes_it_stale_and_taking_it_back_fresh_again(
        self, fx_kit: ProcessingKit
    ) -> None:
        """Verify a page whose own setting changed reads stale, and fresh again once the setting is taken back.

        The stored mark stays stale after the setting is taken back, while the inputs give the version again.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        actor, book_id, page, _ = await ran_geometry(fx_kit)
        key = await fx_kit.edit_key(book_id, page, Stage.GEOMETRY, (await step_of(fx_kit, book_id)).processor_key)
        values = PageValues(fx_kit, actor, book_id)
        await values.set(key, STRENGTH_PARAMETER, STRONGER)
        changed = await stale_pages(fx_kit, book_id, [page])
        await values.take_back(key, STRENGTH_PARAMETER)
        expect(changed == [True])
        expect(await stale_pages(fx_kit, book_id, [page]) == [False])
        assert_expectations()

    async def test_a_value_of_the_odd_pages_makes_only_the_odd_page_stale(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a value for the odd pages makes the first page stale and leaves the second as it was.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id, pages, step_id = await ran_book(fx_kit, count=2)
        await fx_kit.page_settings().change(
            fx_open_book(actor, book_id), strength_field(step_id, on(ValueScope.ODD)), STRONGER
        )
        assert await stale_pages(fx_kit, book_id, pages) == [True, False]

    async def test_a_saved_recipe_makes_the_page_stale_and_the_steps_saved_back_fresh_again(
        self, fx_kit: ProcessingKit
    ) -> None:
        """Verify other parameters of the recipe make the page stale, and the parameters it ran with make it fresh.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        actor, book_id, page, _ = await ran_geometry(fx_kit)
        step = await step_of(fx_kit, book_id)
        stronger = evolve(step, params={**step.params, STRENGTH_PARAMETER: STRONGER})
        await fx_kit.edit_recipe(actor, book_id, Stage.GEOMETRY, RecipeDraft(steps=[stronger]))
        changed = await stale_pages(fx_kit, book_id, [page])
        await fx_kit.edit_recipe(actor, book_id, Stage.GEOMETRY, RecipeDraft(steps=[step]))
        expect(changed == [True])
        expect(await stale_pages(fx_kit, book_id, [page]) == [False])
        assert_expectations()

    async def test_a_run_after_a_change_makes_the_page_fresh(self, fx_kit: ProcessingKit) -> None:
        """Verify the run that follows a change of the recipe makes the version the inputs give.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        actor, book_id, page, _ = await ran_geometry(fx_kit)
        step = await step_of(fx_kit, book_id)
        stronger = evolve(step, params={**step.params, STRENGTH_PARAMETER: STRONGER})
        await fx_kit.edit_recipe(actor, book_id, Stage.GEOMETRY, RecipeDraft(steps=[stronger]))
        await run_stage(fx_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))
        assert await stale_pages(fx_kit, book_id, [page]) == [False]

    async def test_a_failed_record_stays_failed_whatever_its_inputs(self, fx_kit: ProcessingKit) -> None:
        """Verify a failed record is never judged, so it is shown failed whether or not its inputs changed.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        actor, book_id, page, _ = await ran_geometry(fx_kit)
        freshness = StageFreshness(processors=fx_kit.processors)

        step = await step_of(fx_kit, book_id)
        stronger = evolve(step, params={**step.params, STRENGTH_PARAMETER: STRONGER})
        await fx_kit.edit_recipe(actor, book_id, Stage.GEOMETRY, RecipeDraft(steps=[stronger]))

        def work(repos: BookRepositories) -> bool:
            """Judge the record of the page as failed, after its recipe changed.

            :param repos: Repositories of the transaction.
            :type repos: BookRepositories
            :returns: Whether it was found stale.
            :rtype: bool
            """
            failed = evolve(repos.page_stages.get(PageStageKey(page.id, Stage.GEOMETRY)), state=StageState.FAILED)
            return failed.key in freshness.stale(repos, [failed])

        assert await (await open_book(fx_kit, book_id)).read(work) is False

    async def test_the_reads_of_many_pages_do_not_grow_with_the_number_of_pages(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify judging every page of a book of 30 pages reads as often as judging a book of 3.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        assert await reads_for(fx_kit, SMALL_BOOK, fx_open_book) == await reads_for(fx_kit, LARGE_BOOK, fx_open_book)


class TestFreshnessThatCannotBeWorkedOut:
    """Tests for the records whose expected version the recipe, the processors or the steps do not give."""

    async def test_a_processor_that_is_gone_leaves_the_page_as_it_is(self, fx_kit: ProcessingKit) -> None:
        """Verify a page whose step has no processor installed is not judged stale, as no run could remake it.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        _, book_id, page, _ = await ran_geometry(fx_kit)
        assert await stale_pages(fx_kit, book_id, [page], processors=FakeCatalogue([])) == [False]

    async def test_parameters_the_processor_refuses_make_the_page_stale(self, fx_kit: ProcessingKit) -> None:
        """Verify a page whose stored parameters the processor now refuses is stale, as a run would make no version.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        _, book_id, page, _ = await ran_geometry(fx_kit)
        refusing = FakeCatalogue([RefusingProcessor()])
        assert await stale_pages(fx_kit, book_id, [page], processors=refusing) == [True]

    async def test_a_record_through_a_step_that_is_off_is_stale(self, fx_kit: ProcessingKit) -> None:
        """Verify a record that stopped at a step that is off, with none on before it, is stale.

        A run up to that step would go over no step, so it would make no version of the page.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        _, book_id, page, step_ids, _ = await ran_two_steps(fx_kit, first_on=False)
        freshness = StageFreshness(processors=fx_kit.processors)

        def work(repos: BookRepositories) -> bool:
            """Judge the record of the page as if it had stopped at the first step, which is off.

            :param repos: Repositories of the transaction.
            :type repos: BookRepositories
            :returns: Whether it was found stale.
            :rtype: bool
            """
            stored = repos.page_stages.get(PageStageKey(page.id, Stage.GEOMETRY))
            through_off = evolve(stored, through_step_id=step_ids[0])
            return through_off.key in freshness.stale(repos, [through_off])

        assert await (await open_book(fx_kit, book_id)).read(work) is True

    async def test_a_page_with_no_recipe_of_its_kind_is_left_as_it_is(self, fx_kit: ProcessingKit) -> None:
        """Verify a page whose kind has no recipe in the stage is not judged stale.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        _, book_id, page, _ = await ran_geometry(fx_kit)
        assert await stale_pages(fx_kit, book_id, [page], through=without_recipes) == [False]

    async def test_a_step_that_reads_the_book_and_is_left_nothing_takes_its_own_parameters(
        self, fx_kit: ProcessingKit
    ) -> None:
        """Verify a step that reads the book but whose parameters leave it nothing is judged by its own parameters.

        The step is the first of two, so the version it made is found a version back from the current one.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        _, book_id, page, _, made = await ran_two_steps(fx_kit)
        sized = FakeCatalogue([SelfSizedProcessor()])
        expect(len(made) == len(('first', 'second')))
        expect(await stale_pages(fx_kit, book_id, [page], processors=sized) == [False])
        assert_expectations()


class TestFreshnessOfAStepThatReadsTheBook:
    """Tests for the freshness of pages whose recipe has a step that leaves fields to the book."""

    async def test_the_fields_the_book_gave_are_taken_from_the_versions_and_a_margin_makes_every_page_stale(
        self, fx_cv_kit: ProcessingKit
    ) -> None:
        """Verify a run of the whole book reads fresh, and a margin of the recipe, which no page has, makes all stale.

        The page size is left to the book, which the run worked out from all the pages, so the inputs of one page do
        not give it: it is taken from the version the step made on the way to the current one.

        :param fx_cv_kit: What the processing services of the test share, with the processors of OpenCV.
        :type fx_cv_kit: ProcessingKit
        """
        actor, book_id, pages = await seed_book(fx_cv_kit)
        await run_stage(fx_cv_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))
        ran = await stale_pages(fx_cv_kit, book_id, pages)
        recipe = await fx_cv_kit.recipe_of(actor, book_id, Stage.GEOMETRY)
        [normalize] = recipe.steps
        wider = evolve(normalize, params={**normalize.params, NormalizeParam.MARGIN_TOP: WIDER_MARGIN})
        await fx_cv_kit.edit_recipe(actor, book_id, Stage.GEOMETRY, RecipeDraft(steps=[wider]))
        expect(ran == [False] * len(pages))
        expect(await stale_pages(fx_cv_kit, book_id, pages) == [True] * len(pages))
        assert_expectations()

    async def test_a_size_given_in_full_and_then_left_to_the_book_makes_every_page_stale(
        self, fx_cv_kit: ProcessingKit
    ) -> None:
        """Verify a page made with a size the recipe gave is out of date once the recipe leaves the size to the book.

        The version holds the size the recipe gave, which is not what the book would work out, so it must not be taken
        for what the book gave.

        :param fx_cv_kit: What the processing services of the test share, with the processors of OpenCV.
        :type fx_cv_kit: ProcessingKit
        """
        actor, book_id, pages = await seed_book(fx_cv_kit)
        recipe = await fx_cv_kit.recipe_of(actor, book_id, Stage.GEOMETRY)
        [by_the_book] = recipe.steps
        given = {NormalizeParam.PAGE_WIDTH.value: GIVEN_SIZE_PX[0], NormalizeParam.PAGE_HEIGHT.value: GIVEN_SIZE_PX[1]}
        in_full = evolve(by_the_book, params={**by_the_book.params, **given})
        await fx_cv_kit.edit_recipe(actor, book_id, Stage.GEOMETRY, RecipeDraft(steps=[in_full]))
        await run_stage(fx_cv_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))
        ran = await stale_pages(fx_cv_kit, book_id, pages)
        await fx_cv_kit.edit_recipe(actor, book_id, Stage.GEOMETRY, RecipeDraft(steps=[by_the_book]))
        expect(ran == [False] * len(pages))
        expect(await stale_pages(fx_cv_kit, book_id, pages) == [True] * len(pages))
        assert_expectations()

    async def test_a_size_the_book_gave_and_the_recipe_then_gives_in_full_stays_fresh(
        self, fx_cv_kit: ProcessingKit
    ) -> None:
        """Verify a page sized by the book is up to date when the recipe gives the very size the book gave.

        :param fx_cv_kit: What the processing services of the test share, with the processors of OpenCV.
        :type fx_cv_kit: ProcessingKit
        """
        actor, book_id, pages = await seed_book(fx_cv_kit)
        await run_stage(fx_cv_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))
        made = await head_of(fx_cv_kit, book_id, pages[0], Stage.GEOMETRY)
        recipe = await fx_cv_kit.recipe_of(actor, book_id, Stage.GEOMETRY)
        [by_the_book] = recipe.steps
        sizes = (NormalizeParam.PAGE_WIDTH.value, NormalizeParam.PAGE_HEIGHT.value)
        same = {name: made.params[name] for name in sizes}
        in_full = evolve(by_the_book, params={**by_the_book.params, **same})
        await fx_cv_kit.edit_recipe(actor, book_id, Stage.GEOMETRY, RecipeDraft(steps=[in_full]))
        assert await stale_pages(fx_cv_kit, book_id, pages) == [False] * len(pages)

    async def test_a_version_found_made_says_what_the_book_gave_the_run_that_found_it(
        self, fx_cv_kit: ProcessingKit
    ) -> None:
        """Verify a version the recipe sized in full, found by a run that takes the same size from the book, is fresh.

        The two runs make one version, since the parameters are the same, and the version says what the last run was
        given by the book, so the record of that run is judged by it.

        :param fx_cv_kit: What the processing services of the test share, with the processors of OpenCV.
        :type fx_cv_kit: ProcessingKit
        """
        actor, book_id, pages = await seed_book(fx_cv_kit)
        await run_stage(fx_cv_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))
        by_book = await head_of(fx_cv_kit, book_id, pages[0], Stage.GEOMETRY)
        recipe = await fx_cv_kit.recipe_of(actor, book_id, Stage.GEOMETRY)
        [by_the_book] = recipe.steps
        sizes = (NormalizeParam.PAGE_WIDTH.value, NormalizeParam.PAGE_HEIGHT.value)
        same = {name: by_book.params[name] for name in sizes}
        in_full = evolve(by_the_book, params={**by_the_book.params, **same})
        await fx_cv_kit.edit_recipe(actor, book_id, Stage.GEOMETRY, RecipeDraft(steps=[in_full]))
        await run_stage(fx_cv_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))
        given_in_full = await head_of(fx_cv_kit, book_id, pages[0], Stage.GEOMETRY)
        await fx_cv_kit.edit_recipe(actor, book_id, Stage.GEOMETRY, RecipeDraft(steps=[by_the_book]))
        left_again = await stale_pages(fx_cv_kit, book_id, pages)
        await run_stage(fx_cv_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))
        found = await head_of(fx_cv_kit, book_id, pages[0], Stage.GEOMETRY)
        expect(set(sizes) <= set(by_book.book or {}))
        expect(given_in_full.id == by_book.id)
        expect(given_in_full.book is not None and not set(sizes) & set(given_in_full.book))
        expect(left_again == [True] * len(pages))
        expect((found.id, found.book) == (by_book.id, by_book.book))
        expect(await stale_pages(fx_cv_kit, book_id, pages) == [False] * len(pages))
        assert_expectations()

    async def test_a_version_made_before_it_kept_what_the_book_gave_is_judged_by_its_parameters(
        self, fx_cv_kit: ProcessingKit
    ) -> None:
        """Verify a version that says nothing of the book gives the fields its step leaves to the book now.

        :param fx_cv_kit: What the processing services of the test share, with the processors of OpenCV.
        :type fx_cv_kit: ProcessingKit
        """
        actor, book_id, pages = await seed_book(fx_cv_kit)
        await run_stage(fx_cv_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))

        def forget(repos: BookRepositories, _book: object) -> None:
            """Take what the book gave out of the current versions, as a version of an earlier release has it.

            :param repos: Repositories of the transaction.
            :type repos: BookRepositories
            """
            for record in repos.page_stages.list_for_stage(Stage.GEOMETRY):
                assert record.head_version_id is not None
                repos.page_versions.update(evolve(repos.page_versions.get(record.head_version_id), book=None))

        await (await open_book(fx_cv_kit, book_id)).change(forget)
        assert await stale_pages(fx_cv_kit, book_id, pages) == [False] * len(pages)

    async def test_two_steps_that_read_the_book_are_both_given_what_the_run_gave_them(
        self, fx_cv_kit: ProcessingKit
    ) -> None:
        """Verify a recipe with the step that reads the book twice reads fresh after its run.

        A run lays what the book gives over every step that reads it, so the freshness gives it to both as well.

        :param fx_cv_kit: What the processing services of the test share, with the processors of OpenCV.
        :type fx_cv_kit: ProcessingKit
        """
        actor, book_id, pages = await seed_book(fx_cv_kit)
        recipe = await fx_cv_kit.recipe_of(actor, book_id, Stage.GEOMETRY)
        [normalize] = recipe.steps
        again = evolve(normalize, step_id=StepId(uuid4()))
        await fx_cv_kit.edit_recipe(actor, book_id, Stage.GEOMETRY, RecipeDraft(steps=[normalize, again]))
        await run_stage(fx_cv_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))
        heads = [await head_of(fx_cv_kit, book_id, page, Stage.GEOMETRY) for page in pages]
        expect(all(head.state is VersionState.READY for head in heads))
        expect(await stale_pages(fx_cv_kit, book_id, pages) == [False] * len(pages))
        assert_expectations()

    async def test_the_place_of_no_page_is_counted_for_a_step_that_reads_the_side_of_the_page(
        self, fx_cv_kit: ProcessingKit
    ) -> None:
        """Verify judging the pages of a book with no values of its parts reads the order once and counts no place.

        :param fx_cv_kit: What the processing services of the test share, with the processors of OpenCV.
        :type fx_cv_kit: ProcessingKit
        """
        actor, book_id, pages = await seed_book(fx_cv_kit)
        await run_stage(fx_cv_kit, actor, book_id, StageRun(stage=Stage.GEOMETRY))
        freshness = StageFreshness(processors=fx_cv_kit.processors)

        def work(repos: BookRepositories) -> tuple[int, int]:
            """Judge every page while the reads of the order and of the places are counted.

            :param repos: Repositories of the transaction.
            :type repos: BookRepositories
            :returns: The reads of the order of the book, and the counts of the place of a page.
            :rtype: tuple[int, int]
            """
            records = list(repos.page_stages.list_for_stage(Stage.GEOMETRY))
            with (
                patch.object(repos.pages, 'order', wraps=repos.pages.order) as order,
                patch.object(repos.pages, 'count_before', wraps=repos.pages.count_before) as count_before,
            ):
                freshness.stale(repos, records)
            return order.call_count, count_before.call_count

        assert len(pages) > 1
        assert await (await open_book(fx_cv_kit, book_id)).read(work) == (1, 0)
