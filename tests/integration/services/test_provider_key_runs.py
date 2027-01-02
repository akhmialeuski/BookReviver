"""Tests for the keys of the cloud providers that a run and a preview hand to their steps: those of the account that asked."""

from typing import TYPE_CHECKING

import pytest
from delayed_assert import assert_expectations, expect

from bookreviver.domain.jobs import StageRun, StepPreview
from bookreviver.domain.processors import ModelProvider
from bookreviver.domain.provider_keys import ProviderKeys
from bookreviver.domain.recipes import Step
from bookreviver.domain.stages import Stage
from bookreviver.services.provider_keys import ProviderKeysService
from tests.harness.builders.domain import open_for
from tests.harness.fakes.processors import FakeProcessor

if TYPE_CHECKING:
    from bookreviver.domain.accounts import Actor
    from bookreviver.domain.ids import BookId
    from bookreviver.domain.pages import Page
    from tests.harness.builders.processing import ProcessingKit

pytestmark = pytest.mark.anyio

KEY: str = 'sk-ant-a-key-of-a-test'
OTHER_KEY: str = 'sk-a-key-of-another-account'


async def keyed_page(kit: ProcessingKit) -> tuple[Actor, BookId, Page]:
    """Seed a book of one page whose owner saved the key of Anthropic.

    :param kit: What the processing services of the test share.
    :type kit: ProcessingKit
    :returns: The owner, the book and its page.
    :rtype: tuple[Actor, BookId, Page]
    """
    actor, book_id = await kit.seed_book()
    page, _ = await kit.seed_scan_page(book_id)
    await kit.seed_base_version(book_id, page)
    await ProviderKeysService(catalogue=kit.catalogue()).save(actor, ModelProvider.ANTHROPIC, KEY)
    return actor, book_id, page


class TestKeysOfTheAsker:
    """Tests for the keys ProcessingJobs reads for the owner of a job and the steps of the job are given."""

    async def test_a_run_hands_the_keys_of_the_account_that_asked_to_its_steps(self, fx_kit: ProcessingKit) -> None:
        """Verify every step of a run is given the keys the asking account saved.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        actor, book_id, _ = await keyed_page(fx_kit)

        await fx_kit.service().start_run(
            open_for(actor, book_id), Stage.GEOMETRY, StageRun(stage=Stage.GEOMETRY), asker=actor
        )
        await fx_kit.work_queue()

        expect(fx_kit.fake.runs == 1)
        expect([keys.by_provider for keys in fx_kit.fake.keys] == [{ModelProvider.ANTHROPIC: KEY}])
        assert_expectations()

    async def test_a_preview_hands_the_keys_of_the_account_that_asked_to_its_steps(self, fx_kit: ProcessingKit) -> None:
        """Verify a preview gives its step the keys of the account that asked for it.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        actor, book_id, page = await keyed_page(fx_kit)
        preview = StepPreview(
            page_id=page.id, stage=Stage.GEOMETRY, steps=(Step(processor_key=FakeProcessor.spec.key),), step_index=0
        )

        await fx_kit.service().start_preview(open_for(actor, book_id), preview, asker=actor)
        await fx_kit.work_queue()

        expect(fx_kit.fake.previews == 1)
        expect([keys.by_provider for keys in fx_kit.fake.keys] == [{ModelProvider.ANTHROPIC: KEY}])
        assert_expectations()

    async def test_the_keys_of_another_account_never_reach_the_steps(self, fx_kit: ProcessingKit) -> None:
        """Verify a run asked by an account with no key gives its steps none, whatever other accounts saved.

        :param fx_kit: What the processing services of the test share.
        :type fx_kit: ProcessingKit
        """
        actor, book_id = await fx_kit.seed_book()
        page, _ = await fx_kit.seed_scan_page(book_id)
        await fx_kit.seed_base_version(book_id, page)
        other, _ = await fx_kit.seed_book()
        await ProviderKeysService(catalogue=fx_kit.catalogue()).save(other, ModelProvider.ANTHROPIC, OTHER_KEY)

        await fx_kit.service().start_run(
            open_for(actor, book_id), Stage.GEOMETRY, StageRun(stage=Stage.GEOMETRY), asker=actor
        )
        await fx_kit.work_queue()

        assert fx_kit.fake.keys == [ProviderKeys()]
