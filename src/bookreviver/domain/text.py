"""The text a step of Recognition read on a page: its lines in reading order, each with its words and how sure of them.

A line keeps its frame in the pixels of the full image of the page, so the interface lights the line up on the page the
step read. A word keeps how sure the step is of it, from 0 to 1, and the doubt that the step drew from that with the
limits of its parameters, so the interface marks a word without knowing how the step measured it.
"""

from typing import TYPE_CHECKING, Any, ClassVar, Self

from attrs import field, frozen, validators

from bookreviver.domain.geometry import Rect
from bookreviver.domain.labels import LabeledStrEnum

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

# The bounds of how sure a step is of a word
NO_CONFIDENCE: float = 0.0
FULL_CONFIDENCE: float = 1.0
# What separates the words of a line when the line is written out as text
WORD_SEPARATOR: str = ' '
# What separates the lines of a page when the page is written out as text
LINE_SEPARATOR: str = '\n'


class WordDoubt(LabeledStrEnum):
    """How much a step doubts a word it read, which the interface marks by colour."""

    SURE = 'sure', 'Read with confidence'
    DOUBTFUL = 'doubtful', 'Doubtful'
    LIKELY_WRONG = 'likely-wrong', 'Likely wrong'

    @classmethod
    def of(cls, confidence: float, *, doubtful_below: float, wrong_below: float) -> WordDoubt:
        """Judge a word by how sure the step is of it.

        :param confidence: How sure the step is of the word, from 0 to 1.
        :type confidence: float
        :param doubtful_below: Confidence below which a word is doubtful.
        :type doubtful_below: float
        :param wrong_below: Confidence below which a word is likely wrong, which is at most ``doubtful_below``.
        :type wrong_below: float
        :returns: The doubt of the word.
        :rtype: WordDoubt
        """
        if confidence < wrong_below:
            return cls.LIKELY_WRONG
        if confidence < doubtful_below:
            return cls.DOUBTFUL
        return cls.SURE


@frozen(kw_only=True)
class ReadWord:
    """One word of a line as a step read it.

    :ivar text: The word as printed, with the punctuation that touches it.
    :ivar confidence: How sure the step is of the word, from 0 to 1.
    :ivar doubt: What the step judged of the word from its confidence.
    """

    TEXT_KEY: ClassVar[str] = 'text'
    CONFIDENCE_KEY: ClassVar[str] = 'confidence'
    DOUBT_KEY: ClassVar[str] = 'doubt'

    text: str = field(validator=validators.min_len(1))
    confidence: float = field(validator=[validators.ge(NO_CONFIDENCE), validators.le(FULL_CONFIDENCE)])
    doubt: WordDoubt = field(converter=WordDoubt)

    def to_data(self) -> dict[str, object]:
        """Return the word as JSON data.

        :returns: The text, the confidence and the doubt by name.
        :rtype: dict[str, object]
        """
        return {self.TEXT_KEY: self.text, self.CONFIDENCE_KEY: self.confidence, self.DOUBT_KEY: self.doubt.value}

    @classmethod
    def from_data(cls, data: Mapping[str, Any]) -> Self:
        """Build a word from the JSON data ``to_data`` wrote.

        :param data: The text, the confidence and the doubt by name.
        :type data: Mapping[str, Any]
        :returns: The word.
        :rtype: Self
        """
        return cls(text=data[cls.TEXT_KEY], confidence=data[cls.CONFIDENCE_KEY], doubt=data[cls.DOUBT_KEY])


def _words_tuple(words: list[ReadWord] | tuple[ReadWord, ...]) -> tuple[ReadWord, ...]:
    """Keep the words of a line as a tuple, whatever sequence they were given in.

    attrs reads the signature of a converter when it builds the class, so the annotation names only types that exist
    at runtime.

    :param words: The words.
    :type words: list[ReadWord] | tuple[ReadWord, ...]
    :returns: The words as a tuple.
    :rtype: tuple[ReadWord, ...]
    """
    return tuple(words)


@frozen(kw_only=True)
class ReadLine:
    """One line of a page as a step read it.

    :ivar block: Number of the block of text the line belongs to, from 0 in reading order, so the lines of a paragraph
                 or a column are known to go together.
    :ivar box: Frame of the line in the pixels of the full image of the page.
    :ivar words: The words of the line, left to right.
    """

    BLOCK_KEY: ClassVar[str] = 'block'
    BOX_KEY: ClassVar[str] = 'box'
    WORDS_KEY: ClassVar[str] = 'words'

    block: int = field(validator=validators.ge(0))
    box: Rect
    words: tuple[ReadWord, ...] = field(converter=_words_tuple)

    @property
    def text(self) -> str:
        """The words of the line, one space apart."""
        return WORD_SEPARATOR.join(word.text for word in self.words)

    def to_data(self) -> dict[str, object]:
        """Return the line as JSON data.

        :returns: The block, the frame and the words by name.
        :rtype: dict[str, object]
        """
        return {
            self.BLOCK_KEY: self.block,
            self.BOX_KEY: self.box.to_data(),
            self.WORDS_KEY: [word.to_data() for word in self.words],
        }

    @classmethod
    def from_data(cls, data: Mapping[str, Any]) -> Self:
        """Build a line from the JSON data ``to_data`` wrote.

        :param data: The block, the frame and the words by name.
        :type data: Mapping[str, Any]
        :returns: The line.
        :rtype: Self
        """
        return cls(
            block=data[cls.BLOCK_KEY],
            box=Rect.from_data(data[cls.BOX_KEY]),
            words=[ReadWord.from_data(word) for word in data[cls.WORDS_KEY]],
        )


def _lines_tuple(lines: list[ReadLine] | tuple[ReadLine, ...]) -> tuple[ReadLine, ...]:
    """Keep the lines of a page as a tuple, whatever sequence they were given in.

    :param lines: The lines.
    :type lines: list[ReadLine] | tuple[ReadLine, ...]
    :returns: The lines as a tuple.
    :rtype: tuple[ReadLine, ...]
    """
    return tuple(lines)


@frozen(kw_only=True)
class PageText:
    """The text a step read on a page, which the version keeps in a file of its own.

    :ivar lines: The lines of the page in reading order.
    """

    LINES_KEY: ClassVar[str] = 'lines'

    lines: tuple[ReadLine, ...] = field(factory=tuple, converter=_lines_tuple)

    @property
    def text(self) -> str:
        """The lines of the page, one to a line."""
        return LINE_SEPARATOR.join(line.text for line in self.lines)

    def count(self, doubt: WordDoubt) -> int:
        """Count the words of the page the step judged so.

        :param doubt: The doubt counted.
        :type doubt: WordDoubt
        :returns: How many words of the page have it.
        :rtype: int
        """
        return sum(word.doubt is doubt for line in self.lines for word in line.words)

    def to_data(self) -> dict[str, object]:
        """Return the text as JSON data.

        :returns: The lines by name.
        :rtype: dict[str, object]
        """
        return {self.LINES_KEY: [line.to_data() for line in self.lines]}

    @classmethod
    def from_data(cls, data: Mapping[str, Any]) -> Self:
        """Build the text from the JSON data ``to_data`` wrote.

        :param data: The lines by name.
        :type data: Mapping[str, Any]
        :returns: The text.
        :rtype: Self
        """
        lines: Sequence[Mapping[str, Any]] = data[cls.LINES_KEY]
        return cls(lines=[ReadLine.from_data(line) for line in lines])
