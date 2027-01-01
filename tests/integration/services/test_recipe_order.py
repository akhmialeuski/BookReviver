"""Tests for the order of the steps of a recipe as its saves keep it: a recipe and a profile of a stored book."""

from typing import TYPE_CHECKING

import pytest

from bookreviver.domain.errors import InvalidParametersError
from bookreviver.domain.pages import RecipeKind
from bookreviver.domain.recipes import OrderMode, ProfileDraft, RecipeDraft
from bookreviver.domain.stages import Stage
from tests.harness.builders.domain import steps_of
from tests.harness.fakes.processors import (
    FIRST_KEY,
    SECOND_KEY,
    THIRD_KEY,
    THIRD_REASON,
)

if TYPE_CHECKING:
    from tests.harness.builders.domain import BookOpener
    from tests.harness.builders.processing import ProcessingKit

DRAFT_NAME: str = 'Ordered'


def draft_of(*keys: str, order: OrderMode = OrderMode.USUAL) -> RecipeDraft:
    """Build a draft of steps of the processors in the given order.

    :param keys: Keys of the processors.
    :type keys: str
    :param order: The order to keep.
    :type order: OrderMode
    :returns: The draft.
    :rtype: RecipeDraft
    """
    return RecipeDraft(steps=steps_of(*keys), order=order)


def profile_draft_of(*keys: str, order: OrderMode = OrderMode.USUAL) -> ProfileDraft:
    """Build a draft of a profile of steps of the processors in the given order.

    :param keys: Keys of the processors.
    :type keys: str
    :param order: The order to keep.
    :type order: OrderMode
    :returns: The draft.
    :rtype: ProfileDraft
    """
    return ProfileDraft(name=DRAFT_NAME, steps=steps_of(*keys), order=order)


@pytest.mark.anyio
class TestSavePaths:
    """Tests that every way of storing steps keeps the order, since the check is part of the service."""

    async def test_the_active_recipe_is_refused_a_required_place_and_saved_in_the_free_order(
        self, fx_ordered_kit: ProcessingKit
    ) -> None:
        """Verify ProcessingService.save_recipe refuses in the usual order and stores the steps in the free one.

        :param fx_ordered_kit: The kit over the processors that declare a place.
        :type fx_ordered_kit: ProcessingKit
        """
        actor, book_id = await fx_ordered_kit.seed_book()
        with pytest.raises(InvalidParametersError, match=THIRD_REASON):
            await fx_ordered_kit.edit_recipe(actor, book_id, Stage.GEOMETRY, draft_of(THIRD_KEY, SECOND_KEY))
        saved = await fx_ordered_kit.edit_recipe(
            actor, book_id, Stage.GEOMETRY, draft_of(THIRD_KEY, SECOND_KEY, order=OrderMode.FREE)
        )
        assert [step.processor_key for step in saved.steps] == [THIRD_KEY, SECOND_KEY]

    async def test_the_recipe_of_another_kind_is_refused_and_saved_by_the_same_rule(
        self, fx_ordered_kit: ProcessingKit
    ) -> None:
        """Verify ProcessingService.save_recipe keeps the order for the recipe of every kind.

        :param fx_ordered_kit: The kit over the processors that declare a place.
        :type fx_ordered_kit: ProcessingKit
        """
        actor, book_id = await fx_ordered_kit.seed_book()
        wrong = draft_of(THIRD_KEY, SECOND_KEY)
        with pytest.raises(InvalidParametersError, match=THIRD_REASON):
            await fx_ordered_kit.edit_recipe(actor, book_id, Stage.GEOMETRY, wrong, RecipeKind.BLANK)
        saved = await fx_ordered_kit.edit_recipe(
            actor, book_id, Stage.GEOMETRY, draft_of(FIRST_KEY, SECOND_KEY), RecipeKind.BLANK
        )
        assert [step.processor_key for step in saved.steps] == [FIRST_KEY, SECOND_KEY]

    async def test_a_profile_is_refused_a_required_place_unless_the_order_is_free(
        self, fx_ordered_kit: ProcessingKit, fx_open_book: BookOpener
    ) -> None:
        """Verify RecipeProfiles.save keeps the order, and applying a profile saved in the free order is allowed.

        :param fx_ordered_kit: The kit over the processors that declare a place.
        :type fx_ordered_kit: ProcessingKit
        :param fx_open_book: Opens the books of the test with their databases.
        :type fx_open_book: BookOpener
        """
        actor, book_id = await fx_ordered_kit.seed_book()
        book = fx_open_book(actor, book_id)
        profiles = fx_ordered_kit.profiles()
        with pytest.raises(InvalidParametersError, match=THIRD_REASON):
            await profiles.save(book, Stage.GEOMETRY, profile_draft_of(THIRD_KEY, SECOND_KEY))
        profile = await profiles.save(
            book, Stage.GEOMETRY, profile_draft_of(THIRD_KEY, SECOND_KEY, order=OrderMode.FREE)
        )
        applied = await profiles.apply(book, profile.id, kind=RecipeKind.TEXT)
        assert [step.processor_key for step in applied.recipe.steps] == [THIRD_KEY, SECOND_KEY]
