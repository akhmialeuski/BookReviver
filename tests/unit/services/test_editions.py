"""Tests for the files an edition binds each page from, a blank leaf taking the paper of a page beside it."""

from pathlib import Path
from uuid import uuid4

from attrs import evolve

from bookreviver.domain.ids import PageId
from bookreviver.domain.images import Rendition, Renditions
from bookreviver.ports.imaging import BoundPage
from bookreviver.services.editions import SetPages
from tests.harness.builders.domain import make_page_version

# The directories the versions of the set pages are opened at
FIRST: Path = Path('/book/first')
SECOND: Path = Path('/book/second')


class TestSetPages:
    """Tests for SetPages.bound."""

    def test_a_leaf_takes_the_setting_of_the_set_page_before_it_or_after_it(self) -> None:
        """Bind a leaf that opens the book on the paper of the page after it, and a later one on the page before it."""
        versions = tuple(
            evolve(make_page_version(page_id=PageId(uuid4())), renditions=Renditions(full=Rendition.FULL_PNG))
            for _ in range(4)
        )
        pages = SetPages(versions=versions, leaves=frozenset({0, 2}))

        bound = pages.bound({versions[1].id: FIRST, versions[3].id: SECOND})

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
