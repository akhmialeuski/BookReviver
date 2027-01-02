"""Tests for the recipe profiles of a book: saving, listing, renaming, deleting and applying to a recipe of the book."""

from typing import TYPE_CHECKING

import pytest
from attrs import evolve
from delayed_assert import assert_expectations, expect

from bookreviver.adapters.persistence.sqlalchemy.catalogue import PROVIDER_KEYS_TABLE
from bookreviver.domain.errors import InvalidParametersError
from bookreviver.domain.jobs import StageRun
from bookreviver.domain.pages import RecipeKind
from bookreviver.domain.recipes import OrderMode, ProfileDraft, ProfileFileVersion, RecipeDraft, Step
from bookreviver.domain.slices import SliceRequest
from bookreviver.domain.stages import PageStageKey, Stage, StageState
from bookreviver.domain.text_scale import TypeMethod, TypeParam
from bookreviver.plugins.geometry.crop import Crop
from bookreviver.plugins.geometry.normalize import NORMALIZE_KEY
from bookreviver.plugins.geometry.text_size import TEXT_SIZE_KEY
from tests.harness.adapters.statements import StatementLog
from tests.harness.builders.domain import make_page_stage, make_recipe_profile, make_record
from tests.harness.builders.seeding import store_book
from tests.harness.builders.spreads import run_stage
from tests.harness.fakes.processors import MEASURING_KEY, STRENGTH_PARAMETER, FakeProcessor

if TYPE_CHECKING:
    from collections.abc import Sequence

    from bookreviver.core.book import Book
    from bookreviver.domain.recipes import RecipeProfile
    from tests.harness.builders.domain import BookOpener
    from tests.harness.builders.processing import ProcessingKit

pytestmark = pytest.mark.anyio

FAKE_KEY: str = FakeProcessor.spec.key
MISSING_KEY: str = 'geometry.gone'
STRENGTH: str = 'strength'
PROFILE_NAME: str = 'Photographed book'
OTHER_NAME: str = 'Clean flatbed scan'
BUILT_IN_STRENGTH: int = 1
LETTER_HEIGHT_PX: float = 24.0
# Two steps of one processor that tell their place by their strength, the first of them switched off
REORDERED: tuple[Step, ...] = (
    Step(processor_key=FAKE_KEY, params={STRENGTH: 3}, enabled=False),
    Step(processor_key=FAKE_KEY, params={STRENGTH: 2}),
)


def as_made_from(steps: Sequence[Step]) -> tuple[Step, ...]:
    """Give the steps of a recipe as the steps of the profile they were made from, each under the identifier of its origin.

    :param steps: Steps a profile made in a recipe.
    :type steps: Sequence[Step]
    :returns: The steps, each named by the step of the profile it names as its origin.
    :rtype: tuple[Step, ...]
    """
    return tuple(
        evolve(step, step_id=step.step_id if step.origin_step_id is None else step.origin_step_id, origin_step_id=None)
        for step in steps
    )


async def store_profile(book: Book, profile: RecipeProfile) -> RecipeProfile:
    """Commit a profile the way the database of a book holds it, whatever its steps name.

    :param book: The open book.
    :type book: Book
    :param profile: Profile to store.
    :type profile: RecipeProfile
    :returns: The profile as stored.
    :rtype: RecipeProfile
    """
    return await book.change(lambda repos, _book_record: repos.recipe_profiles.add(profile))


async def saved(kit: ProcessingKit, book: Book, name: str = PROFILE_NAME) -> RecipeProfile:
    """Save the reordered steps as a profile of the geometry stage.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :param book: The open book.
    :type book: Book
    :param name: Name of the profile.
    :type name: str
    :returns: The profile as stored.
    :rtype: RecipeProfile
    """
    return await kit.profiles().save(book, Stage.GEOMETRY, ProfileDraft(name=name, steps=REORDERED))


class TestSaveProfile:
    """Tests for saving the steps of a recipe as a profile."""

    async def test_the_steps_keep_their_order_parameters_and_switch(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a profile holds the steps as given, with the defaults of each processor filled in.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id = await fx_kit.seed_book()
        book = fx_open_book(actor, book_id)
        profile = await saved(fx_kit, book)
        listed = await fx_kit.profiles().library(book, None, SliceRequest())
        assert [(step.params[STRENGTH], step.enabled) for step in listed.items[0].steps] == [(3, False), (2, True)]
        assert (profile.stage, profile.name) == (Stage.GEOMETRY, PROFILE_NAME)

    async def test_a_step_of_an_unknown_processor_is_refused(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Reject steps that name a processor the application does not have.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id = await fx_kit.seed_book()
        missing = ProfileDraft(name=PROFILE_NAME, steps=[Step(processor_key=MISSING_KEY)])
        with pytest.raises(InvalidParametersError):
            await fx_kit.profiles().save(fx_open_book(actor, book_id), Stage.GEOMETRY, missing)

    async def test_steps_that_are_all_switched_off_are_refused(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Reject a profile that could never run.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id = await fx_kit.seed_book()
        off = ProfileDraft(name=PROFILE_NAME, steps=[Step(processor_key=FAKE_KEY, enabled=False)])
        with pytest.raises(InvalidParametersError):
            await fx_kit.profiles().save(fx_open_book(actor, book_id), Stage.GEOMETRY, off)


class TestImportProfile:
    """Tests for importing the steps a profile file holds."""

    async def test_a_file_of_an_earlier_format_gives_the_type_of_margins_to_text_size(
        self, fx_cv_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a file written while Margins held the type keeps the type the user set, now in Text size.

        :param fx_cv_kit: The processing kit with the OpenCV plugins.
        :type fx_cv_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id = await fx_cv_kit.seed_book()
        book = fx_open_book(actor, book_id)
        steps = [
            Step(processor_key=Crop.spec.key),
            Step(
                processor_key=NORMALIZE_KEY,
                params={TypeParam.LETTER_HEIGHT: LETTER_HEIGHT_PX, TypeParam.KEEP_TYPE: True},
            ),
        ]
        draft = ProfileDraft(name=PROFILE_NAME, steps=steps)

        imported = await fx_cv_kit.profiles().import_profile(book, Stage.GEOMETRY, draft, ProfileFileVersion.V2)

        text, margins = imported.steps[1:]
        expect([step.processor_key for step in imported.steps] == [Crop.spec.key, TEXT_SIZE_KEY, NORMALIZE_KEY])
        expect(text.params[TypeParam.METHOD] == TypeMethod.LINES)
        expect((text.params[TypeParam.LETTER_HEIGHT], text.params[TypeParam.KEEP_TYPE]) == (LETTER_HEIGHT_PX, True))
        expect(TypeParam.LETTER_HEIGHT not in margins.params)
        assert_expectations()


class TestChangeProfile:
    """Tests for listing, renaming and deleting."""

    async def test_rename_changes_only_the_name(self, fx_kit: ProcessingKit, fx_open_book: BookOpener) -> None:
        """Verify a renamed profile keeps its steps.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id = await fx_kit.seed_book()
        book = fx_open_book(actor, book_id)
        profile = await saved(fx_kit, book)
        renamed = await fx_kit.profiles().rename(book, profile.id, OTHER_NAME)
        assert (renamed.name, renamed.steps) == (OTHER_NAME, profile.steps)
        assert await book.read(lambda repos: repos.recipe_profiles.get(profile.id)) == renamed

    async def test_delete_removes_the_profile_and_no_recipe(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a recipe made from a profile outlives it.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id = await fx_kit.seed_book()
        book = fx_open_book(actor, book_id)
        profile = await saved(fx_kit, book)
        applied = await fx_kit.profiles().apply(book, profile.id, kind=RecipeKind.TEXT)
        await fx_kit.profiles().remove(book, profile.id)
        kept = await book.read(lambda repos: repos.recipes.get(applied.recipe.id))
        assert as_made_from(kept.steps) == profile.steps
        assert (await fx_kit.profiles().library(book, None, SliceRequest())).total == 0


class TestApplyProfile:
    """Tests for applying a profile to a recipe of its book."""

    async def test_another_book_can_use_a_snapshot_after_the_source_profile_is_deleted(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Two independent books share settings without sharing any identifiers.

        The catalogue is read once, for the keys of the cloud providers of the account that asked for the run.

        :param fx_kit: Services and stores of the test.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens a book without a dependency on the other book.
        :type fx_open_book: BookOpener
        """
        actor, source_id = await fx_kit.seed_book()
        destination_id = await store_book(
            fx_kit.catalogue(), make_record(), owner=actor.account_id, databases=fx_kit.databases
        )
        page, _ = await fx_kit.seed_scan_page(destination_id)
        await fx_kit.seed_base_version(destination_id, page)

        with (
            StatementLog(engine=fx_kit.database.read_engine) as reads,
            StatementLog(engine=fx_kit.database.engine) as writes,
        ):
            source = fx_open_book(actor, source_id)
            destination = fx_open_book(actor, destination_id)
            profiles = fx_kit.profiles()

            original = await saved(fx_kit, source)
            steps = [Step(processor_key=s.processor_key, enabled=s.enabled, params=s.params) for s in original.steps]
            draft = ProfileDraft(name=original.name, order=original.order, steps=steps)
            copied = await profiles.import_profile(destination, original.stage, draft, ProfileFileVersion.V3)

            await profiles.remove(source, original.id)
            reopened = fx_open_book(actor, destination_id)
            applied = await profiles.apply(reopened, copied.id, kind=RecipeKind.TEXT)

            await run_stage(fx_kit, actor, destination_id, StageRun(stage=Stage.GEOMETRY))
            result = await fx_open_book.databases.open(destination_id).read(
                lambda repos: repos.page_stages.get(PageStageKey(page.id, Stage.GEOMETRY))
            )

        expect(result.state is StageState.FRESH)
        # The one read of the catalogue: its BEGIN, then the keys of the account
        expect([PROVIDER_KEYS_TABLE in statement for statement in reads.statements] == [False, True])
        expect(writes.statements == [])

        expect(original.id != copied.id)
        expect({s.step_id for s in original.steps}.isdisjoint(s.step_id for s in copied.steps))

        expect(applied.recipe.profile_id == copied.id)
        expect(as_made_from(applied.recipe.steps) == copied.steps)
        expect([(s.enabled, s.params) for s in copied.steps] == [(s.enabled, s.params) for s in original.steps])
        assert_expectations()

    async def test_the_profile_is_reproduced_in_the_recipe_of_a_kind(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify the steps arrive in their order, with their parameters and their switch, in the recipe asked for only.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id = await fx_kit.seed_book()
        book = fx_open_book(actor, book_id)
        profile = await saved(fx_kit, book)
        applied = await fx_kit.profiles().apply(book, profile.id, kind=RecipeKind.BW_PICTURE)
        picture = await fx_kit.recipe_of(actor, book_id, Stage.GEOMETRY, RecipeKind.BW_PICTURE)
        text = await fx_kit.recipe_of(actor, book_id, Stage.GEOMETRY)
        expect(as_made_from(applied.recipe.steps) == profile.steps)
        expect(applied.recipe.kind is RecipeKind.BW_PICTURE)
        expect(applied.missing_processors == ())
        expect((picture.id, picture.profile_id) == (applied.recipe.id, profile.id))
        expect(text.steps != profile.steps)
        assert_expectations()

    async def test_two_recipes_made_from_one_profile_have_steps_of_their_own(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a profile applied to two recipes gives each new steps, unique in the book, that name the same origin.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id = await fx_kit.seed_book()
        book = fx_open_book(actor, book_id)
        profile = await saved(fx_kit, book)
        text = (await fx_kit.profiles().apply(book, profile.id, kind=RecipeKind.TEXT)).recipe
        blank = (await fx_kit.profiles().apply(book, profile.id, kind=RecipeKind.BLANK)).recipe
        origins = [step.step_id for step in profile.steps]
        expect([step.origin_step_id for step in text.steps] == origins)
        expect([step.origin_step_id for step in blank.steps] == origins)
        ids = [step.step_id for step in (*text.steps, *blank.steps, *profile.steps)]
        expect(len(set(ids)) == len(ids))
        assert_expectations()

    async def test_a_profile_applied_again_keeps_the_steps_it_made(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify applying a profile to a recipe again finds the steps it made by their origin and keeps them.

        The steps keep their identifiers after the user moved them and changed their parameters, so what the pages
        keep for them stays theirs, and the recipe takes the order and the parameters of the profile again.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id = await fx_kit.seed_book()
        book = fx_open_book(actor, book_id)
        profile = await saved(fx_kit, book)
        first = (await fx_kit.profiles().apply(book, profile.id, kind=RecipeKind.TEXT)).recipe
        changed = [evolve(step, params={**step.params, STRENGTH_PARAMETER: 1}) for step in reversed(first.steps)]
        await fx_kit.edit_recipe(actor, book_id, Stage.GEOMETRY, RecipeDraft(steps=changed))
        again = (await fx_kit.profiles().apply(book, profile.id, kind=RecipeKind.TEXT)).recipe
        expect([step.step_id for step in again.steps] == [step.step_id for step in first.steps])
        expect(as_made_from(again.steps) == profile.steps)
        assert_expectations()

    async def test_a_profile_applied_again_gives_a_retyped_step_a_new_step_of_its_own_type(
        self, fx_measuring_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a step whose type was replaced is not taken for the step of the profile it was made from.

        A save of a recipe never changes the type of a step it keeps, so the profile puts a new step of its own type in
        place of the retyped one, and the recipe reads as the profile again.

        :param fx_measuring_kit: The processing kit whose catalogue holds ``geometry.measuring`` beside the test processors.
        :type fx_measuring_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        kit = fx_measuring_kit
        actor, book_id = await kit.seed_book()
        book = fx_open_book(actor, book_id)
        profile = await saved(kit, book)
        first = (await kit.profiles().apply(book, profile.id, kind=RecipeKind.TEXT)).recipe
        retyped = first.steps[1].step_id
        await kit.service().replace_step_type(book, retyped, MEASURING_KEY, OrderMode.FREE)
        again = (await kit.profiles().apply(book, profile.id, kind=RecipeKind.TEXT)).recipe
        expect(again.steps[0].step_id == first.steps[0].step_id)
        expect(retyped not in {step.step_id for step in again.steps})
        expect(as_made_from(again.steps) == profile.steps)
        assert_expectations()

    async def test_applying_a_profile_marks_the_pages_of_the_recipe_stale(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify a page the recipe processed is stale after the profile took its steps.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id = await fx_kit.seed_book()
        page, _ = await fx_kit.seed_scan_page(book_id)
        await fx_kit.seed_base_version(book_id, page)
        recipe = await fx_kit.recipe_of(actor, book_id, Stage.GEOMETRY)
        seeded = make_page_stage(page_id=page.id, recipe_id=recipe.id)
        await fx_open_book.databases.open(book_id).change(lambda repos, _book_record: repos.page_stages.save(seeded))
        book = fx_open_book(actor, book_id)
        profile = await saved(fx_kit, book)
        await fx_kit.profiles().apply(book, profile.id, kind=RecipeKind.TEXT)
        record = await fx_open_book.databases.open(book_id).read(
            lambda repos: repos.page_stages.get(PageStageKey(page.id, Stage.GEOMETRY))
        )
        assert record.state is StageState.STALE

    async def test_a_step_of_a_missing_processor_is_left_out_and_named(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify the steps that can run are applied and the processor that cannot is reported.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id = await fx_kit.seed_book()
        book = fx_open_book(actor, book_id)
        profile = await store_profile(
            book,
            make_recipe_profile(
                steps=(
                    Step(processor_key=MISSING_KEY),
                    Step(processor_key=FAKE_KEY, params={STRENGTH: 2}),
                    Step(processor_key=MISSING_KEY),
                ),
            ),
        )
        applied = await fx_kit.profiles().apply(book, profile.id, kind=RecipeKind.TEXT)
        assert [step.processor_key for step in applied.recipe.steps] == [FAKE_KEY]
        assert applied.missing_processors == (MISSING_KEY,)

    async def test_a_profile_with_nothing_that_can_run_is_refused(
        self, fx_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Reject a profile all of whose processors are missing, and name them.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id = await fx_kit.seed_book()
        book = fx_open_book(actor, book_id)
        profile = await store_profile(book, make_recipe_profile(steps=(Step(processor_key=MISSING_KEY),)))
        with pytest.raises(InvalidParametersError, match=MISSING_KEY):
            await fx_kit.profiles().apply(book, profile.id, kind=RecipeKind.TEXT)
