"""Tests for the pages of a book: their origin, their leaves, their kind and their content."""

from uuid import uuid4

import pytest
from attrs import evolve
from delayed_assert import assert_expectations, expect

from bookreviver.domain.ids import ScanId
from bookreviver.domain.pages import BlankFill, ContentSource, ContentType, PageKind, PageOrigin, RecipeKind
from tests.harness.builders.domain import (
    make_page,
    make_scan,
    make_source,
)


class TestPage:
    """Tests for Page invariants."""

    @pytest.mark.parametrize('origin', [PageOrigin.BLANK, PageOrigin.PLACEHOLDER])
    def test_page_not_cut_from_a_scan_names_no_scan(self, origin: PageOrigin) -> None:
        """Reject a blank leaf or a placeholder that names a scan, which only a page cut from one may.

        :param origin: Origin of a page that has no scan.
        :type origin: PageOrigin
        """
        page = make_page()
        with pytest.raises(ValueError, match='has no scan'):
            evolve(page, origin=origin, scan_id=ScanId(uuid4()))

    @pytest.mark.parametrize('fill', [BlankFill.WHITE, BlankFill.PAPER])
    def test_a_leaf_stands_in_place_of_the_scan_of_a_blank_page_cut_from_a_scan(self, fill: BlankFill) -> None:
        """Verify a blank page cut from a scan may show either leaf, and then is a leaf for the stages.

        :param fill: The leaf the page shows.
        :type fill: BlankFill
        """
        scan = make_scan(source=make_source(), number=0)
        page = make_page(scan=scan, kind=PageKind.BLANK)

        assert evolve(page, blank_fill=fill).is_leaf

    def test_a_page_that_keeps_its_scan_is_no_leaf_and_a_generated_page_is_one(self) -> None:
        """Verify the scan is no leaf, and a page generated as a white leaf is one without choosing anything."""
        scan = make_scan(source=make_source(), number=0)
        scanned = make_page(scan=scan, kind=PageKind.BLANK)

        assert not scanned.is_leaf
        assert evolve(make_page(), origin=PageOrigin.BLANK).is_leaf

    @pytest.mark.parametrize(
        ('kind', 'origin'),
        [
            (PageKind.TEXT, PageOrigin.SCAN),
            (PageKind.BLANK, PageOrigin.PLACEHOLDER),
            (PageKind.BLANK, PageOrigin.BLANK),
        ],
        ids=['text-page', 'placeholder', 'generated-leaf'],
    )
    def test_a_leaf_is_refused_where_there_is_no_blank_scan_to_replace(
        self, kind: PageKind, origin: PageOrigin
    ) -> None:
        """Reject a leaf on a page that is not blank, and on a page that is cut from no scan.

        :param kind: Kind of the page.
        :type kind: PageKind
        :param origin: Where the image of the page comes from.
        :type origin: PageOrigin
        """
        scan = make_scan(source=make_source(), number=0) if origin is PageOrigin.SCAN else None
        page = evolve(make_page(scan=scan, kind=kind), origin=origin)

        with pytest.raises(ValueError, match='blank page cut from a scan'):
            evolve(page, blank_fill=BlankFill.WHITE)

    def test_page_whose_source_was_deleted_keeps_its_origin(self) -> None:
        """Verify a page cut from a scan stays one when its scan is gone, since it keeps its own copy of the image."""
        page = evolve(make_page(), origin=PageOrigin.SCAN)
        assert (page.origin, page.scan_id) == (PageOrigin.SCAN, None)

    def test_an_empty_manual_label_is_refused(self) -> None:
        """Verify a manual label is never empty, since None is what leaves the number to the sections."""
        page = make_page()
        with pytest.raises(ValueError, match='manual_label'):
            evolve(page, manual_label='')


class TestPageContent:
    """Tests for what a page shows, which comes from the user, from the detection, or from the kind of the page."""

    @pytest.mark.parametrize(
        ('kind', 'expected'),
        [
            (PageKind.TEXT, ContentType.TEXT),
            (PageKind.COVER, ContentType.TEXT),
            (PageKind.PLATE, ContentType.COLOR_PICTURE),
            (PageKind.FRONTISPIECE, ContentType.COLOR_PICTURE),
        ],
        ids=['text', 'cover', 'plate', 'frontispiece'],
    )
    def test_a_page_not_detected_is_what_its_kind_says(self, kind: PageKind, expected: ContentType) -> None:
        """Verify plates and frontispieces are pictures in colour, since nobody found their colour, and others text.

        :param kind: Role of the page.
        :type kind: PageKind
        :param expected: What the page shows.
        :type expected: ContentType
        """
        page = make_page(kind=kind)
        expect(page.content is expected)
        expect(page.content_source is ContentSource.KIND)
        assert_expectations()

    @pytest.mark.parametrize(
        ('kind', 'detected', 'expected'),
        [
            (PageKind.TEXT, ContentType.COLOR_PICTURE, ContentType.COLOR_PICTURE),
            (PageKind.TEXT, ContentType.BW_PICTURE, ContentType.BW_PICTURE),
            (PageKind.TEXT, ContentType.TEXT, ContentType.TEXT),
            (PageKind.PLATE, ContentType.TEXT, ContentType.COLOR_PICTURE),
            (PageKind.PLATE, ContentType.BW_PICTURE, ContentType.BW_PICTURE),
        ],
        ids=['picture-on-a-text-page', 'bw-picture', 'text', 'plate-found-as-text', 'bw-plate'],
    )
    def test_what_the_detection_found_decides_unless_the_kind_makes_the_page_a_picture(
        self, kind: PageKind, detected: ContentType, expected: ContentType
    ) -> None:
        """Verify a picture the detection found is one on any kind, and a plate it found no picture on stays one.

        :param kind: Role of the page.
        :type kind: PageKind
        :param detected: What the detection found.
        :type detected: ContentType
        :param expected: What the page shows.
        :type expected: ContentType
        """
        page = evolve(make_page(kind=kind), content_type=detected)
        assert page.content is expected

    @pytest.mark.parametrize('kind', [PageKind.TEXT, PageKind.PLATE])
    @pytest.mark.parametrize('chosen', list(ContentType))
    def test_what_the_user_set_decides_over_the_kind_and_the_detection(
        self, kind: PageKind, chosen: ContentType
    ) -> None:
        """Verify a page the user set shows what they chose on any kind, and says it was set by hand.

        :param kind: Role of the page.
        :type kind: PageKind
        :param chosen: What the user chose.
        :type chosen: ContentType
        """
        page = evolve(
            make_page(kind=kind),
            content_type=chosen,
            content_by_hand=True,
        )
        expect(page.content is chosen)
        expect(page.content_source is ContentSource.HAND)
        assert_expectations()

    @pytest.mark.parametrize(
        ('kind', 'content_type', 'by_hand', 'expected'),
        [
            (PageKind.TEXT, None, False, RecipeKind.TEXT),
            (PageKind.COVER, ContentType.TEXT, False, RecipeKind.TEXT),
            (PageKind.PLATE, None, False, RecipeKind.COLOR_PICTURE),
            (PageKind.TEXT, ContentType.BW_PICTURE, False, RecipeKind.BW_PICTURE),
            (PageKind.TEXT, ContentType.COLOR_PICTURE, True, RecipeKind.COLOR_PICTURE),
            (PageKind.PLATE, ContentType.TEXT, True, RecipeKind.TEXT),
            (PageKind.BLANK, None, False, RecipeKind.BLANK),
            (PageKind.BLANK, ContentType.BW_PICTURE, True, RecipeKind.BLANK),
        ],
        ids=['text', 'cover', 'plate', 'found-bw', 'set-colour', 'plate-set-text', 'blank', 'blank-beats-content'],
    )
    def test_the_kind_of_a_page_is_blank_for_a_blank_page_and_otherwise_what_it_shows(
        self, kind: PageKind, content_type: ContentType | None, expected: RecipeKind, *, by_hand: bool
    ) -> None:
        """Verify the recipe kind of a page that is blank, a picture in either colour, or text.

        :param kind: Role of the page.
        :type kind: PageKind
        :param content_type: The content type the page has, or None.
        :type content_type: ContentType | None
        :param by_hand: Whether the user set the content type.
        :type by_hand: bool
        :param expected: The kind of the page.
        :type expected: RecipeKind
        """
        page = evolve(
            make_page(kind=kind),
            content_type=content_type,
            content_by_hand=by_hand,
        )
        assert page.recipe_kind is expected

    def test_every_kind_of_recipe_has_a_label(self) -> None:
        """Verify no kind is left without the name the interface shows, which is also the name of its recipe."""
        assert all(kind.label for kind in RecipeKind)

    def test_a_detected_page_says_it_was_found(self) -> None:
        """Verify the source of a detected type on a page that is no plate is the detection."""
        page = evolve(make_page(), content_type=ContentType.BW_PICTURE)
        assert page.content_source is ContentSource.DETECTED

    def test_a_content_type_set_by_hand_has_to_be_given(self) -> None:
        """Reject a page that is said to have its type set by hand and has none."""
        with pytest.raises(ValueError, match='set by hand has to be given'):
            evolve(make_page(), content_by_hand=True)
