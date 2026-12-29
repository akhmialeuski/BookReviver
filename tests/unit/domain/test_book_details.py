"""Tests for the description of a book and the people it names."""

import attrs
import pytest

from bookreviver.domain.books import (
    BookDetails,
    BookIdentifier,
    Contributor,
    ContributorRole,
    IdentifierScheme,
    MetadataSuggestion,
    Orthography,
    RightsStatus,
    Script,
)
from tests.harness.builders.domain import FULL_DETAILS

TITLE: str = 'Сборникъ народныхъ пѣсенъ'
AUTHOR: Contributor = Contributor(name='И. И. Ивановъ', role=ContributorRole.AUTHOR)
EDITOR: Contributor = Contributor(name='П. П. Петровъ', role=ContributorRole.EDITOR)
ENGRAVER: Contributor = Contributor(name='Ф. Ф. Фёдоровъ', role=ContributorRole.ENGRAVER)
# The description fields that hold text, and those that hold a list, which are all empty in a new description
TEXT_FIELDS: list[str] = [
    *('subtitle', 'original_title', 'publisher', 'printer', 'publication_place', 'publication_year', 'edition'),
    *('censorship', 'series', 'series_number', 'volume', 'printed_pagination', 'illustrations', 'binding'),
    *('copy_holder', 'copy_notes', 'notes'),
]
LIST_FIELDS: list[str] = ['parallel_titles', 'contributors', 'languages', 'identifiers', 'subjects']


class TestBookDetails:
    """Tests for BookDetails."""

    def test_only_the_title_is_required_and_everything_else_is_empty(self) -> None:
        """Verify a description of a title alone has empty text, empty lists, no height and unknown enums."""
        details = BookDetails(title=TITLE)

        empty = {
            **dict.fromkeys(TEXT_FIELDS, ''),
            **dict.fromkeys(LIST_FIELDS, ()),
            'height_cm': None,
            'orthography': Orthography.UNKNOWN,
            'script': Script.UNKNOWN,
            'rights': RightsStatus.UNKNOWN,
        }
        assert {name: getattr(details, name) for name in attrs.fields_dict(BookDetails) if name != 'title'} == empty

    @pytest.mark.parametrize('height', [0, -1])
    def test_height_that_is_not_positive_is_rejected(self, height: int) -> None:
        """Verify a book cannot be zero or negative centimetres high.

        :param height: Height in centimetres that is not positive.
        :type height: int
        """
        with pytest.raises(ValueError, match='height_cm'):
            BookDetails(title=TITLE, height_cm=height)

    def test_unknown_height_is_allowed(self) -> None:
        """Verify None stands for a height nobody measured."""
        assert BookDetails(title=TITLE, height_cm=None).height_cm is None

    def test_empty_title_is_rejected(self) -> None:
        """Verify a book cannot exist without a title."""
        with pytest.raises(ValueError, match='title'):
            BookDetails(title='')


class TestContributor:
    """Tests for Contributor."""

    def test_empty_name_is_rejected(self) -> None:
        """Verify a contributor without a name cannot exist."""
        with pytest.raises(ValueError, match='name'):
            Contributor(name='', role=ContributorRole.AUTHOR)

    def test_name_is_kept_as_printed(self) -> None:
        """Verify the pre-reform spelling and the initials are kept, since a catalogue is searched by them."""
        assert AUTHOR.name == 'И. И. Ивановъ'


class TestPrimaryAuthor:
    """Tests for BookDetails.primary_author."""

    @pytest.mark.parametrize(
        ('contributors', 'expected'),
        [
            ((), ''),
            ((AUTHOR,), AUTHOR.name),
            ((EDITOR, AUTHOR), AUTHOR.name),
            ((EDITOR, ENGRAVER), EDITOR.name),
            ((ENGRAVER, EDITOR, AUTHOR, Contributor(name='Second', role=ContributorRole.AUTHOR)), AUTHOR.name),
        ],
        ids=['none', 'only-author', 'author-after-editor', 'no-author-first-contributor', 'first-of-two-authors'],
    )
    def test_is_the_first_author_else_the_first_contributor(
        self, contributors: tuple[Contributor, ...], expected: str
    ) -> None:
        """Verify the first author is named, else the first contributor of any role, else an empty string.

        :param contributors: Contributors of the description, in title page order.
        :type contributors: tuple[Contributor, ...]
        :param expected: Name the book list must show.
        :type expected: str
        """
        assert BookDetails(title=TITLE, contributors=contributors).primary_author == expected


class TestAuthors:
    """Tests for BookDetails.authors."""

    @pytest.mark.parametrize(
        ('contributors', 'expected'),
        [
            ((), ()),
            ((EDITOR, ENGRAVER), ()),
            ((EDITOR, AUTHOR, ENGRAVER), (AUTHOR.name,)),
            ((AUTHOR, EDITOR, Contributor(name='Second', role=ContributorRole.AUTHOR)), (AUTHOR.name, 'Second')),
        ],
        ids=['none', 'no-author', 'author-among-others', 'two-authors-in-order'],
    )
    def test_are_the_authors_in_title_page_order(
        self, contributors: tuple[Contributor, ...], expected: tuple[str, ...]
    ) -> None:
        """Verify only the authors are named, in the order of the title page, which every binder writes.

        :param contributors: Contributors of the description, in title page order.
        :type contributors: tuple[Contributor, ...]
        :param expected: Names of the authors.
        :type expected: tuple[str, ...]
        """
        assert BookDetails(title=TITLE, contributors=contributors).authors == expected


class TestLanguageTag:
    """Tests for BookDetails.language_tag."""

    @pytest.mark.parametrize(
        ('languages', 'expected'),
        [((), ''), (('rus',), 'ru'), (('bel', 'rus'), 'be')],
        ids=['none', 'one', 'first-of-two'],
    )
    def test_is_the_tag_of_the_first_language(self, languages: tuple[str, ...], expected: str) -> None:
        """Verify the tag of the first language is given, or an empty string when the description names none.

        :param languages: ISO 639-3 codes of the languages of the text.
        :type languages: tuple[str, ...]
        :param expected: The tag every binder writes.
        :type expected: str
        """
        assert BookDetails(title=TITLE, languages=languages).language_tag == expected


class TestFillFrom:
    """Tests for BookDetails.fill_from()."""

    def test_fills_every_empty_field_the_suggestion_has_a_value_for(self) -> None:
        """Verify text fields and lists that are empty take the values a source suggests."""
        suggestion = MetadataSuggestion(
            title='Other title',
            contributors=(AUTHOR,),
            publisher='Synodal press',
            publication_year='1902',
            languages=('rus',),
            identifiers=(BookIdentifier.parse(IdentifierScheme.ISBN, '0-306-40615-2'),),
            subjects=('Folklore',),
        )

        filled = BookDetails(title=TITLE).fill_from(suggestion)

        assert filled == BookDetails(
            title=TITLE,
            contributors=suggestion.contributors,
            publisher='Synodal press',
            publication_year='1902',
            languages=('rus',),
            identifiers=suggestion.identifiers,
            subjects=('Folklore',),
        )

    def test_never_replaces_a_field_that_holds_a_value(self) -> None:
        """Verify what the owner entered stays, for a text field and for a list, and only empty fields are filled."""
        details = BookDetails(title=TITLE, publisher='Owner press', contributors=(EDITOR,))
        suggestion = MetadataSuggestion(
            contributors=(AUTHOR,), publisher='Synodal press', publication_year='1902', languages=('rus',)
        )

        filled = details.fill_from(suggestion)

        assert (filled.publisher, filled.contributors, filled.publication_year, filled.languages) == (
            'Owner press',
            (EDITOR,),
            '1902',
            ('rus',),
        )

    def test_never_touches_the_title(self) -> None:
        """Verify a title the file suggests does not replace the one the book was created with."""
        assert BookDetails(title=TITLE).fill_from(MetadataSuggestion(title='From the file')).title == TITLE

    def test_an_empty_suggestion_changes_nothing(self) -> None:
        """Verify a suggestion that found nothing returns an equal description."""
        assert FULL_DETAILS.fill_from(MetadataSuggestion()) == FULL_DETAILS

    def test_leaves_the_fields_a_file_cannot_suggest_alone(self) -> None:
        """Verify fields such as the printer and the notes are never part of what a suggestion fills."""
        suggestion = MetadataSuggestion(publisher='Synodal press')

        filled = BookDetails(title=TITLE, notes='Kept').fill_from(suggestion)

        assert (filled.notes, filled.printer, filled.censorship) == ('Kept', '', '')


class TestContributorRole:
    """Tests for the members of ContributorRole."""

    def test_codes_and_terms_are_those_of_the_marc_list_of_relators(self) -> None:
        """Verify each member has the code and the term the MARC Code List for Relators gives, written out here."""
        assert {role.value: role.label for role in ContributorRole} == {
            'aut': 'author',
            'edt': 'editor',
            'com': 'compiler',
            'trl': 'translator',
            'ill': 'illustrator',
            'egr': 'engraver',
            'ltg': 'lithographer',
            'pht': 'photographer',
            'wpr': 'writer of preface',
            'win': 'writer of introduction',
            'ann': 'annotator',
            'cmm': 'commentator',
            'dte': 'dedicatee',
            'ctb': 'contributor',
            'oth': 'other',
        }


class TestScriptAndRightsStatus:
    """Tests for the values and labels of Script and RightsStatus."""

    def test_values_and_labels(self) -> None:
        """Verify the stored values and the labels of the writing systems and the rights statuses."""
        assert ({s.value: s.label for s in Script}, {r.value: r.label for r in RightsStatus}) == (
            {'unknown': 'Unknown', 'cyrillic': 'Cyrillic', 'latin': 'Latin', 'mixed': 'Mixed'},
            {'unknown': 'Unknown', 'public-domain': 'Public domain', 'in-copyright': 'In copyright'},
        )
