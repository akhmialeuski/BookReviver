"""Tests for the order of the image stages of a book on its endpoints, on the SQLite file of the test."""

from typing import TYPE_CHECKING

import pytest
from delayed_assert import assert_expectations, expect
from fastapi import status

from bookreviver.api.freshness import ETAG_HEADER, IF_NONE_MATCH_HEADER
from bookreviver.api.schemas.stage_order import StageOrderSchema
from bookreviver.domain.processors import OrderRuleKind
from bookreviver.domain.stages import Stage, StageOrder

if TYPE_CHECKING:
    import httpx

    from bookreviver.domain.ids import BookId
    from tests.harness.builders.books import Book

pytestmark = pytest.mark.anyio

BOOKS_PATH: str = '/api/v1/books'
IMAGE_FIELD: str = 'image'
ITEMS: str = 'items'
DETAIL_FIELD: str = 'detail'
BACKGROUND_FIRST: list[Stage] = [Stage.BACKGROUND, Stage.LAYOUT, Stage.CLEANUP]
CLEANUP_FIRST: list[Stage] = [Stage.CLEANUP, Stage.LAYOUT, Stage.BACKGROUND]
PAPER_KEY: str = 'background.paper'
# The reason of the rule the mixed output of the text recipe of Cleanup cannot work without
MIXED_NEEDS_LAYOUT: str = 'Mixed output with the picture zones of Layout keeps in tones the pictures Layout found.'


def order_path(book_id: BookId) -> str:
    """Return the path of the order of the stages of a book.

    :param book_id: The book.
    :type book_id: BookId
    :returns: The path.
    :rtype: str
    """
    return f'{BOOKS_PATH}/{book_id}/stage-order'


class TestStageOrder:
    """Tests for GET and PUT /books/{id}/stage-order."""

    async def test_a_book_answers_the_default_order_with_every_stage(
        self, fx_client: httpx.AsyncClient, fx_book: Book
    ) -> None:
        """Verify a new book keeps Layout, Background and Cleanup after Geometry, and lists every stage in that order.

        :param fx_client: HTTP client of the application.
        :type fx_client: httpx.AsyncClient
        :param fx_book: A book of the signed-in account.
        :type fx_book: Book
        """
        response = await fx_client.get(order_path(fx_book.book_id))
        order = StageOrderSchema.model_validate_json(response.content)

        expect(response.status_code == status.HTTP_200_OK)
        expect(order.image == list(Stage.movable()))
        expect(order.stages == list(StageOrder().stages))
        expect(order.issues == [])
        assert_expectations()

    async def test_an_order_put_is_kept_and_the_stages_of_the_book_follow_it(
        self, fx_client: httpx.AsyncClient, fx_book: Book
    ) -> None:
        """Verify the order put is answered, read back, and followed by the list of the stages of the book.

        :param fx_client: HTTP client of the application.
        :type fx_client: httpx.AsyncClient
        :param fx_book: A book of the signed-in account.
        :type fx_book: Book
        """
        put = await fx_client.put(order_path(fx_book.book_id), json={IMAGE_FIELD: BACKGROUND_FIRST})
        read = StageOrderSchema.model_validate_json((await fx_client.get(order_path(fx_book.book_id))).content)
        stages = await fx_client.get(f'{BOOKS_PATH}/{fx_book.book_id}/stages')
        listed = [item['stage'] for item in stages.json()[ITEMS]]

        expect(put.status_code == status.HTTP_200_OK)
        expect(read.image == BACKGROUND_FIRST)
        expect(listed == list(StageOrder(tuple(BACKGROUND_FIRST)).stages))
        assert_expectations()

    async def test_an_order_a_step_usually_avoids_is_answered_with_the_step_and_its_reason(
        self, fx_client: httpx.AsyncClient, fx_book: Book
    ) -> None:
        """Verify Background before Layout is kept and names the paper step, which usually keeps the blocks of Layout.

        :param fx_client: HTTP client of the application.
        :type fx_client: httpx.AsyncClient
        :param fx_book: A book of the signed-in account.
        :type fx_book: Book
        """
        response = await fx_client.put(order_path(fx_book.book_id), json={IMAGE_FIELD: BACKGROUND_FIRST})
        issues = StageOrderSchema.model_validate_json(response.content).issues

        expect(response.status_code == status.HTTP_200_OK)
        expect(
            [(issue.stage, issue.processor_key, issue.kind, issue.other_stage) for issue in issues]
            == [(Stage.BACKGROUND, PAPER_KEY, OrderRuleKind.USUAL, Stage.LAYOUT)]
        )
        expect(all(issue.reason for issue in issues))
        assert_expectations()

    async def test_an_order_the_text_recipe_of_cleanup_cannot_work_in_is_a_problem_with_its_reason(
        self, fx_client: httpx.AsyncClient, fx_book: Book
    ) -> None:
        """Verify Cleanup before Layout is refused while the mixed output takes the pictures of Layout.

        :param fx_client: HTTP client of the application.
        :type fx_client: httpx.AsyncClient
        :param fx_book: A book of the signed-in account.
        :type fx_book: Book
        """
        response = await fx_client.put(order_path(fx_book.book_id), json={IMAGE_FIELD: CLEANUP_FIRST})
        kept = StageOrderSchema.model_validate_json((await fx_client.get(order_path(fx_book.book_id))).content)

        expect(response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT)
        expect(MIXED_NEEDS_LAYOUT in response.json()[DETAIL_FIELD])
        expect(kept.image == list(Stage.movable()))
        assert_expectations()

    @pytest.mark.parametrize(
        'image',
        [
            pytest.param([Stage.LAYOUT, Stage.CLEANUP], id='a-stage-left-out'),
            pytest.param([Stage.LAYOUT, Stage.LAYOUT, Stage.CLEANUP], id='a-stage-twice'),
            pytest.param([Stage.GEOMETRY, Stage.LAYOUT, Stage.BACKGROUND, Stage.CLEANUP], id='geometry-moved'),
        ],
    )
    async def test_an_order_that_is_not_the_movable_stages_each_once_is_refused(
        self, fx_client: httpx.AsyncClient, fx_book: Book, image: list[Stage]
    ) -> None:
        """Verify the body names Layout, Background and Cleanup each once, and the book keeps its order.

        :param fx_client: HTTP client of the application.
        :type fx_client: httpx.AsyncClient
        :param fx_book: A book of the signed-in account.
        :type fx_book: Book
        :param image: The stages of the refused order.
        :type image: list[Stage]
        """
        response = await fx_client.put(order_path(fx_book.book_id), json={IMAGE_FIELD: image})
        kept = StageOrderSchema.model_validate_json((await fx_client.get(order_path(fx_book.book_id))).content)
        expect(response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT)
        expect(kept.image == list(Stage.movable()))
        assert_expectations()

    async def test_the_book_of_another_account_is_not_found(
        self, fx_client: httpx.AsyncClient, fx_strangers_book: Book
    ) -> None:
        """Verify the order of a book of another account is neither read nor written, as for a missing book.

        :param fx_client: HTTP client of the application.
        :type fx_client: httpx.AsyncClient
        :param fx_strangers_book: A book of another account.
        :type fx_strangers_book: Book
        """
        read = await fx_client.get(order_path(fx_strangers_book.book_id))
        written = await fx_client.put(order_path(fx_strangers_book.book_id), json={IMAGE_FIELD: BACKGROUND_FIRST})
        expect(read.status_code == written.status_code == status.HTTP_404_NOT_FOUND)
        assert_expectations()

    async def test_a_body_for_the_book_of_another_account_is_not_found_before_it_is_read(
        self, fx_client: httpx.AsyncClient, fx_strangers_book: Book
    ) -> None:
        """Verify a body that is not an order is answered 404 for a book of another account, as by every route of a book.

        :param fx_client: HTTP client of the application.
        :type fx_client: httpx.AsyncClient
        :param fx_strangers_book: A book of another account.
        :type fx_strangers_book: Book
        """
        written = await fx_client.put(order_path(fx_strangers_book.book_id), json={})
        assert written.status_code == status.HTTP_404_NOT_FOUND


class TestConditionalReadOfTheOrder:
    """Tests for the tag of a read of the order, which holds until the order changes."""

    async def test_a_read_of_the_order_is_answered_304_until_the_order_changes(
        self, fx_client: httpx.AsyncClient, fx_book: Book
    ) -> None:
        """Verify a read sent again with its tag is answered 304, and once the order changes is read in full again.

        :param fx_client: HTTP client of the application.
        :type fx_client: httpx.AsyncClient
        :param fx_book: A book of the signed-in account.
        :type fx_book: Book
        """
        path = order_path(fx_book.book_id)
        # The first read stores the recipes the stages start with, as opening a stage would, so it is tagged with the
        # book before them and only the second read holds the tag of the book as it stays
        await fx_client.get(path)
        tag = (await fx_client.get(path)).headers[ETAG_HEADER]
        held = await fx_client.get(path, headers={IF_NONE_MATCH_HEADER: tag})

        await fx_client.put(path, json={IMAGE_FIELD: BACKGROUND_FIRST})
        changed = await fx_client.get(path, headers={IF_NONE_MATCH_HEADER: tag})

        expect(held.status_code == status.HTTP_304_NOT_MODIFIED)
        expect(changed.status_code == status.HTTP_200_OK)
        expect(changed.headers[ETAG_HEADER] != tag)
        expect(StageOrderSchema.model_validate_json(changed.content).image == BACKGROUND_FIRST)
        assert_expectations()
