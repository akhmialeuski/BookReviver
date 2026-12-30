"""The text a step of Recognition read on a page: its lines in reading order, each with its words and how sure of them.

A line keeps its frame in the pixels of the full image of the page, so the interface lights the line up on the page the
step read. A word keeps how sure the step is of it, from 0 to 1, and the doubt that the step drew from that with the
limits of its parameters, so the interface marks a word without knowing how the step measured it.

Proofreading keeps the same text. A step that asks a model puts the text the model suggests on a line beside what was
read, and the step that takes the corrections of a person writes the text they gave and marks the line as checked. A
suggestion is never taken by itself: only a person turns it into the text of the line.
"""

from itertools import groupby
from typing import TYPE_CHECKING, Any, ClassVar, Self

from attrs import evolve, field, frozen, validators

from bookreviver.domain.geometry import Rect
from bookreviver.domain.labels import LabeledStrEnum

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

    from bookreviver.domain.geometry import LineCorrection, TextCorrections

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
    :ivar suggestion: The text a model of Proofreading suggests for the line in place of what was read, or None when
                      it suggests nothing.
    :ivar checked: Whether a person corrected or confirmed the text of the line in Proofreading.
    """

    BLOCK_KEY: ClassVar[str] = 'block'
    BOX_KEY: ClassVar[str] = 'box'
    WORDS_KEY: ClassVar[str] = 'words'
    SUGGESTION_KEY: ClassVar[str] = 'suggestion'
    CHECKED_KEY: ClassVar[str] = 'checked'

    block: int = field(validator=validators.ge(0))
    box: Rect
    words: tuple[ReadWord, ...] = field(converter=_words_tuple)
    suggestion: str | None = None
    checked: bool = False

    @property
    def text(self) -> str:
        """The words of the line, one space apart."""
        return WORD_SEPARATOR.join(word.text for word in self.words)

    @property
    def waits(self) -> bool:
        """Whether the line waits for a person: not checked, and doubted by the reading or given a suggestion."""
        doubted = any(word.doubt is not WordDoubt.SURE for word in self.words)
        return not self.checked and (doubted or self.suggestion is not None)

    def corrected(self, text: str) -> ReadLine | None:
        """Give the line the text a person gave it, which they are sure of.

        :param text: The text, whose words are split at white space.
        :type text: str
        :returns: The checked line with the words of the text, its suggestion kept so the person sees what it was, or
                  None for a text with no word, which leaves the line out of the page.
        :rtype: ReadLine | None
        """
        words = [ReadWord(text=word, confidence=FULL_CONFIDENCE, doubt=WordDoubt.SURE) for word in text.split()]
        return evolve(self, words=words, checked=True) if words else None

    def to_data(self) -> dict[str, object]:
        """Return the line as JSON data.

        :returns: The block, the frame and the words by name, with the suggestion and the check of Proofreading when
                  the line has them.
        :rtype: dict[str, object]
        """
        data: dict[str, object] = {
            self.BLOCK_KEY: self.block,
            self.BOX_KEY: self.box.to_data(),
            self.WORDS_KEY: [word.to_data() for word in self.words],
        }
        if self.suggestion is not None:
            data[self.SUGGESTION_KEY] = self.suggestion
        if self.checked:
            data[self.CHECKED_KEY] = True
        return data

    @classmethod
    def from_data(cls, data: Mapping[str, Any]) -> Self:
        """Build a line from the JSON data ``to_data`` wrote.

        :param data: The block, the frame and the words by name, and the suggestion and the check when the line has
                     them.
        :type data: Mapping[str, Any]
        :returns: The line.
        :rtype: Self
        """
        return cls(
            block=data[cls.BLOCK_KEY],
            box=Rect.from_data(data[cls.BOX_KEY]),
            words=[ReadWord.from_data(word) for word in data[cls.WORDS_KEY]],
            suggestion=data.get(cls.SUGGESTION_KEY),
            checked=data.get(cls.CHECKED_KEY, False),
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

    @property
    def waiting(self) -> int:
        """The number of lines that wait for a person to check them."""
        return sum(line.waits for line in self.lines)

    @property
    def checked(self) -> int:
        """The number of lines a person corrected or confirmed."""
        return sum(line.checked for line in self.lines)

    def corrected(self, corrections: TextCorrections) -> CorrectedText:
        """Give the lines the texts a person gave them.

        A correction holds for a line that reads as the text it corrected, the nearest of such lines to the number it
        names, and each line takes one correction at most. A correction no line reads so any more holds for a free line
        that already reads as the text it gave, since a new reading agrees with the person there. A correction that
        neither places is stale and is left out, since the reading it corrected is gone.

        :param corrections: The corrections of the person.
        :type corrections: TextCorrections
        :returns: The text with the corrections that hold, and the number of those that are stale.
        :rtype: CorrectedText
        """
        given: dict[int, LineCorrection] = {}
        lost = self._placed(corrections.corrections, given, lambda each: each.read)
        lost = self._placed(lost, given, lambda each: WORD_SEPARATOR.join(each.text.split()))

        lines: list[ReadLine] = []
        for index, line in enumerate(self.lines):
            if (taken := given.get(index)) is None:
                lines.append(line)
            elif (made := line.corrected(taken.text)) is not None:
                lines.append(made)

        return CorrectedText(text=PageText(lines=lines), stale=len(lost))

    def _placed(
        self,
        corrections: Iterable[LineCorrection],
        given: dict[int, LineCorrection],
        key: Callable[[LineCorrection], str],
    ) -> list[LineCorrection]:
        """Place corrections on the free lines that read as the text the key gives of each.

        The corrections of one text take its lines in the order of the numbers they name, each leaving enough lines
        after it for the ones after it, so a line more or less before them never swaps two of them.

        :param corrections: The corrections to place.
        :type corrections: Iterable[LineCorrection]
        :param given: The corrections already placed by the index of their line, which the ones placed here join.
        :type given: dict[int, LineCorrection]
        :param key: Gives the text a line must read as to take a correction.
        :type key: Callable[[LineCorrection], str]
        :returns: The corrections no free line reads as.
        :rtype: list[LineCorrection]
        """
        lost: list[LineCorrection] = []
        ordered = sorted(corrections, key=lambda each: (key(each), each.line))

        for read, members in groupby(ordered, key=key):
            group = list(members)
            places = [index for index, line in enumerate(self.lines) if index not in given and line.text == read]
            lost += group[len(places) :]
            group = group[: len(places)]

            for left, correction in zip(reversed(range(len(group))), group, strict=True):
                free = places[: len(places) - left]
                place = min(free, key=lambda index: abs(index - correction.line))
                given[place] = correction
                places = places[places.index(place) + 1 :]

        return lost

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


@frozen(kw_only=True)
class CorrectedText:
    """The text of a page once the corrections of a person were put into it.

    :ivar text: The text, its corrected lines checked.
    :ivar stale: Number of corrections that no line read as any more, which were left out.
    """

    text: PageText
    stale: int = field(validator=validators.ge(0))
