"""Tests for the pages an edition binds and the files it binds each from, and for when an edition shows the book."""

from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
from attrs import evolve

from bookreviver.domain.books import BookDetails
from bookreviver.domain.editions import Edition, EditionFormat
from bookreviver.domain.ids import EditionId, PageId
from bookreviver.domain.images import Rendition, Renditions
from bookreviver.domain.page_label_rules import BookLabeling, LabelStyle, PageLabelRule
from bookreviver.domain.pages import PageOrigin
from bookreviver.domain.stages import Stage, StageState
from bookreviver.domain.versions import VersionData, VersionState
from bookreviver.ports.imaging import BoundPage
from bookreviver.services.editions import Binding, SetPages
from tests.harness.builders.domain import make_page, make_page_stage, make_page_version

if TYPE_CHECKING:
    from bookreviver.domain.pages import Page
    from bookreviver.domain.versions import PageVersion

# The directories the versions of the set pages are opened at
FIRST: Path = Path('/book/first')
SECOND: Path = Path('/book/second')
DETAILS: BookDetails = BookDetails(title='Book')
# A book numbered in Arabic from its first page, and the same book after the user numbered its front matter in Roman
ARABIC: BookLabeling = BookLabeling(rules=(PageLabelRule(first_index=0, style=LabelStyle.ARABIC),))
ROMAN: BookLabeling = BookLabeling(rules=(PageLabelRule(first_index=0, style=LabelStyle.ROMAN_LOWER),))
BOUND_AT: datetime = datetime(2026, 1, 1, tzinfo=UTC)
FILE_BYTES: int = 1


def _set(origin: PageOrigin = PageOrigin.SCAN) -> tuple[Page, PageVersion]:
    """Build a page and the ready version of Typesetting that set its lines.

    :param origin: Where the image of the page comes from.
    :type origin: PageOrigin
    :returns: The page and the version.
    :rtype: tuple[Page, PageVersion]
    """
    page = evolve(make_page(), origin=origin)
    head = evolve(
        make_page_version(page_id=page.id),
        stage=Stage.TYPESETTING,
        state=VersionState.READY,
        data={VersionData.SET_LINES: 1},
    )
    return page, head


class TestSetPages:
    """Tests for SetPages.bound and the version it takes of each page."""

    @pytest.mark.parametrize(
        ('origin', 'state'),
        [
            pytest.param(PageOrigin.SCAN, StageState.STALE, id='stale'),
            pytest.param(PageOrigin.SCAN, StageState.FAILED, id='failed'),
            pytest.param(PageOrigin.BLANK, StageState.FRESH, id='leaf the program drew'),
        ],
    )
    def test_a_page_whose_setting_does_not_show_it_is_bound_empty(self, origin: PageOrigin, state: StageState) -> None:
        """Bind empty a page whose setting is out of date or failed, and a leaf, rather than text that is not its own.

        :param origin: Where the image of the page comes from.
        :type origin: PageOrigin
        :param state: Where the page stands in the Typesetting stage.
        :type state: StageState
        """
        page, head = _set(origin)
        record = make_page_stage(page_id=page.id, stage=Stage.TYPESETTING, head_version_id=head.id, state=state)

        assert SetPages._version(page, record, head) is None

    def test_a_page_set_as_it_is_is_bound_from_its_setting(self) -> None:
        """Bind a page whose setting is up to date from the current version of Typesetting."""
        page, head = _set()
        record = make_page_stage(page_id=page.id, stage=Stage.TYPESETTING, head_version_id=head.id)

        assert SetPages._version(page, record, head) is head

    def test_an_empty_page_takes_the_setting_of_the_set_page_before_it_or_after_it(self) -> None:
        """Bind an empty page that opens the book on the paper of the page after it, a later one on the page before it."""
        first, second = (
            evolve(make_page_version(page_id=PageId(uuid4())), renditions=Renditions(full=Rendition.FULL_PNG))
            for _ in range(2)
        )
        pages = SetPages(versions=(None, first, None, second))

        bound = pages.bound({first.id: FIRST, second.id: SECOND})

        assert bound == [
            BoundPage(setting=FIRST / Rendition.SETTING),
            BoundPage(
                setting=FIRST / Rendition.SETTING,
                image=FIRST / Rendition.FULL_PNG,
                document=FIRST / Rendition.DOCUMENT,
            ),
            BoundPage(setting=FIRST / Rendition.SETTING),
            BoundPage(
                setting=SECOND / Rendition.SETTING,
                image=SECOND / Rendition.FULL_PNG,
                document=SECOND / Rendition.DOCUMENT,
            ),
        ]


class TestBinding:
    """Tests for Binding.holds."""

    def test_an_edition_bound_before_the_pages_were_numbered_again_does_not_show_the_book(self) -> None:
        """Tell an edition with the old page numbers from one that shows the book, its pages and title unchanged."""
        _, head = _set()
        binding = Binding(pages=SetPages(versions=(head,)), details=DETAILS, labeling=ARABIC)
        edition = Edition(
            id=EditionId(uuid4()),
            format=EditionFormat.PDF,
            built_at=BOUND_AT,
            size_bytes=FILE_BYTES,
            versions=binding.pages.ids,
            digest=binding.digest,
        )

        assert binding.holds(edition)
        assert not evolve(binding, labeling=ROMAN).holds(edition)
