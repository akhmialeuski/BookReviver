"""The book the pagination tests of every level number: the kinds of its pages and the labels typed on them."""

from bookreviver.domain.pages import PageKind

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
