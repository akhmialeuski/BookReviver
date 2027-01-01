"""Tests for the places a book prints its page numbers in, which the Layout step learns from the numbers it read."""

from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
from attrs import evolve

from bookreviver.domain.geometry import Rect
from bookreviver.domain.ids import PageId
from bookreviver.domain.sides import PageSide
from bookreviver.domain.stages import Stage
from bookreviver.domain.step_measures import MIN_READINGS
from bookreviver.domain.step_settings import LayoutParam
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.layout.layout_book import PLACE_DIGITS, BookNumbers, LayoutBook
from bookreviver.plugins.layout.page_numbers import NumberPlace, PageNumbers
from tests.harness.builders.domain import make_page_version

if TYPE_CHECKING:
    from bookreviver.domain.versions import PageVersion

SIZE: tuple[int, int] = (600, 900)
# Right pages print their number at the outer corner of the foot, a pixel off on some pages, and left pages at the
# other corner
RIGHT_FOOT: Rect = Rect(left=540, top=840, width=20, height=15)
SHIFTED: Rect = Rect(left=541, top=841, width=20, height=15)
LEFT_FOOT: Rect = Rect(left=40, top=840, width=20, height=15)
# A chapter number at the head of a page, which is no page number
HEAD: Rect = Rect(left=100, top=40, width=20, height=15)


def _read(*reads: tuple[Rect, str]) -> PageVersion:
    """Build the Layout version of a page that read some numbers.

    :param reads: Each frame read and the number read in it.
    :type reads: tuple[Rect, str]
    :returns: The version.
    :rtype: PageVersion
    """
    data: dict[str, object] = {
        VersionData.SOURCE_WIDTH_PX: SIZE[0],
        VersionData.SOURCE_HEIGHT_PX: SIZE[1],
        VersionData.NUMBER_READS: [
            {PageNumbers.RECT_KEY: rect.to_data(), PageNumbers.READ_KEY: text} for rect, text in reads
        ],
    }
    return evolve(make_page_version(page_id=PageId(uuid4())), stage=Stage.LAYOUT, data=data)


def _found(numbers: BookNumbers, versions: list[PageVersion]) -> list[NumberPlace]:
    """Find the places of the book and read them back as places.

    :param numbers: The numbers and the sides of the pages.
    :type numbers: BookNumbers
    :param versions: The versions of the pages.
    :type versions: list[PageVersion]
    :returns: The places.
    :rtype: list[NumberPlace]
    """
    return [NumberPlace.model_validate(place) for place in numbers.places(versions)]


def _numbers(versions: list[PageVersion], labels: list[str]) -> BookNumbers:
    """Give the pages of the versions their labels and their sides, the first page lying on the right.

    :param versions: The version of each page, in book order.
    :type versions: list[PageVersion]
    :param labels: The number each page prints, empty for none.
    :type labels: list[str]
    :returns: The numbers and the sides of the pages.
    :rtype: BookNumbers
    """
    return BookNumbers(
        labels={v.page_id: label for v, label in zip(versions, labels, strict=True) if label},
        sides={v.page_id: PageSide.of_position(position) for position, v in enumerate(versions, 1)},
    )


def _place(side: PageSide, rect: Rect) -> NumberPlace:
    """Give a place rounded as the book rounds it.

    :param side: The side of its pages.
    :type side: PageSide
    :param rect: Its frame on a page of the size of the tests.
    :type rect: Rect
    :returns: The place.
    :rtype: NumberPlace
    """
    place = NumberPlace.of(side, rect, SIZE)
    return NumberPlace(
        side=side,
        left=round(place.left, PLACE_DIGITS),
        top=round(place.top, PLACE_DIGITS),
        width=round(place.width, PLACE_DIGITS),
        height=round(place.height, PLACE_DIGITS),
    )


class TestBookNumbers:
    """Tests for BookNumbers.places."""

    def test_each_side_has_the_median_place_of_the_numbers_its_pages_print(self) -> None:
        """Take the median frame of the printed numbers of each side, and leave a chapter number out."""
        versions = [_read((RIGHT_FOOT if n % 2 else LEFT_FOOT, str(n)), (HEAD, '3')) for n in range(11, 17)]
        versions[2] = _read((SHIFTED, '13'), (HEAD, '3'))

        places = _found(_numbers(versions, [str(n) for n in range(11, 17)]), versions)

        assert places == [_place(PageSide.LEFT, LEFT_FOOT), _place(PageSide.RIGHT, RIGHT_FOOT)]

    @pytest.mark.parametrize(
        ('read', 'label'),
        [
            pytest.param('XI', 'xi', id='capitals'),
            pytest.param('X1V', 'xiv', id='i-read-as-one'),
            pytest.param('Ill', 'iii', id='i-read-as-l'),
        ],
    )
    def test_a_roman_number_matches_its_label_whatever_its_case(self, read: str, label: str) -> None:
        """Take a Roman number Tesseract read in capitals, or with its i as an l or a 1, as the label of the section.

        :param read: The number as Tesseract read it.
        :type read: str
        :param label: The number the section gives the page.
        :type label: str
        """
        versions = [_read((RIGHT_FOOT, read)) for _ in range(2 * MIN_READINGS)]

        places = _found(_numbers(versions, [label] * len(versions)), versions)

        assert places == [_place(PageSide.LEFT, RIGHT_FOOT), _place(PageSide.RIGHT, RIGHT_FOOT)]

    def test_too_few_pages_give_no_place(self) -> None:
        """Give no place while fewer pages of a side than the book needs print their number where it was read."""
        versions = [_read((RIGHT_FOOT, str(n))) for n in range(2 * MIN_READINGS - 2)]

        assert _numbers(versions, [str(n) for n in range(len(versions))]).places(versions) == []

    @pytest.mark.parametrize('lacking', ['label', 'size'])
    def test_a_page_without_a_printed_number_or_a_size_gives_no_evidence(self, lacking: str) -> None:
        """Leave out a page that prints no number, or whose version does not say the size of its image.

        Each side has just enough pages, so leaving one right page out takes the place of the right side alone.

        :param lacking: What the first page, a right one, lacks.
        :type lacking: str
        """
        versions = [_read((RIGHT_FOOT, str(n))) for n in range(1, 2 * MIN_READINGS + 1)]
        labels = [str(n) for n in range(1, len(versions) + 1)]
        both = [_place(PageSide.LEFT, RIGHT_FOOT), _place(PageSide.RIGHT, RIGHT_FOOT)]
        assert _found(_numbers(versions, labels), versions) == both

        if lacking == 'label':
            labels[0] = ''
        else:
            versions[0] = evolve(
                versions[0], data={VersionData.NUMBER_READS: versions[0].data[VersionData.NUMBER_READS]}
            )

        assert _found(_numbers(versions, labels), versions) == [_place(PageSide.LEFT, RIGHT_FOOT)]


@pytest.mark.parametrize(
    ('params', 'left'),
    [
        pytest.param({LayoutParam.BOOK_PAGE_NUMBERS: True, LayoutParam.PAGE_NUMBER_PLACES: []}, True, id='left'),
        pytest.param(
            {
                LayoutParam.BOOK_PAGE_NUMBERS: True,
                LayoutParam.PAGE_NUMBER_PLACES: [_place(PageSide.LEFT, LEFT_FOOT).model_dump()],
            },
            False,
            id='given',
        ),
        pytest.param({LayoutParam.BOOK_PAGE_NUMBERS: False, LayoutParam.PAGE_NUMBER_PLACES: []}, False, id='off'),
        pytest.param({}, True, id='stored-before-the-field'),
    ],
)
def test_the_places_are_left_to_the_book_while_none_is_given(*, params: dict[str, object], left: bool) -> None:
    """Leave the places to the book only while the step names numbers by the book and was given no place.

    :param params: Parameters of the step.
    :type params: dict[str, object]
    :param left: Whether the places are left to the book.
    :type left: bool
    """
    assert LayoutBook('layout.blocks').leaves_to_book(params) is left
