"""The book the pagination tests of every level number, and the sections they state."""

from typing import TYPE_CHECKING, Any

from bookreviver.domain.page_label_rules import LabelStyle
from bookreviver.domain.pages import PageKind
from bookreviver.domain.pagination import PaginationSectionDraft

if TYPE_CHECKING:
    from bookreviver.domain.pages import Page

# A label typed by hand, which no section writes
HAND_WRITTEN: str = '12a'
FIRST_NUMBER: int = 10
PLATES: frozenset[PageKind] = frozenset({PageKind.PLATE, PageKind.FRONTISPIECE})
# Kind and inclusion of the seven pages of the book the numbering tests start from
LAYOUT: list[tuple[PageKind, bool]] = [
    (PageKind.COVER, True),
    (PageKind.TITLE, True),
    (PageKind.TEXT, True),
    (PageKind.PLATE, True),
    (PageKind.TEXT, True),
    (PageKind.TEXT, False),
    (PageKind.TEXT, True),
]


def make_section_draft(page: Page, **fields: Any) -> PaginationSectionDraft:
    """State a section that starts at a page, in Arabic numerals unless given another rule.

    :param page: Page the section starts at.
    :type page: Page
    :param fields: Fields of the draft other than the first page.
    :type fields: Any
    :returns: The draft.
    :rtype: PaginationSectionDraft
    """
    merged: dict[str, Any] = {'style': LabelStyle.ARABIC, **fields}
    return PaginationSectionDraft(first_page_id=page.id, **merged)
