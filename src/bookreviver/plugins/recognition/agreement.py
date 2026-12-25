"""How far the text of a vision model agrees with the reading of Tesseract, block by block.

A vision model reads a block of a page as plain text, and Tesseract has read the same block line by line with the frame
of each line. The two texts are aligned character by character with ``difflib.SequenceMatcher``, which serves twice. It
carries each line break of Tesseract over to the text of the model, which cuts the text of the model into the lines
whose frames the page lights up. And it tells for each word of the model which of its characters Tesseract read the
same, whose share is how sure a step may be of the word: two readers that agree are rarely both wrong, and a word on
which they part is the one a person should look at, which is how a vote of several readers judges its words. A model
that spells a word in the modern way where the page prints it in the old one is caught by this too, since Tesseract read
the letters printed.
"""

import re
from difflib import SequenceMatcher
from typing import TYPE_CHECKING

from attrs import frozen

from bookreviver.domain.text import FULL_CONFIDENCE, LINE_SEPARATOR, NO_CONFIDENCE, WORD_SEPARATOR

if TYPE_CHECKING:
    from collections.abc import Sequence

# The tag of SequenceMatcher for a run of characters both texts hold
EQUAL: str = 'equal'
# A word of a line: a run of characters that are not white space
WORD: re.Pattern[str] = re.compile(r'\S+')
# A run of white space inside a line, which the text of a model may hold more of than one space
SPACES: re.Pattern[str] = re.compile(r'[^\S\n]+')


@frozen(kw_only=True)
class AgreedWord:
    """A word of the text of a model with how much of it Tesseract read the same.

    :ivar text: The word.
    :ivar confidence: Share of its characters Tesseract read the same, from 0 to 1.
    """

    text: str
    confidence: float


def normalised(text: str) -> str:
    """Give the text of a model with one space between words and no empty line.

    :param text: The text as the model wrote it.
    :type text: str
    :returns: The lines of the text that hold a word, each stripped, with runs of spaces made one.
    :rtype: str
    """
    lines = (SPACES.sub(WORD_SEPARATOR, line).strip() for line in text.splitlines())
    return LINE_SEPARATOR.join(line for line in lines if line)


class Agreement:
    """The alignment of the text of a model with the lines Tesseract read in the same block.

    :ivar reference: The lines of Tesseract, in reading order.
    :ivar text: The text of the model, normalised.
    """

    def __init__(self, reference: Sequence[str], text: str) -> None:
        """Align the text of a model with the lines of Tesseract.

        :param reference: The lines Tesseract read in the block, in reading order.
        :type reference: Sequence[str]
        :param text: The text the model read in the block.
        :type text: str
        """
        self.reference = tuple(reference)
        self.text = normalised(text)
        joined = LINE_SEPARATOR.join(self.reference)
        self._opcodes = SequenceMatcher(None, joined, self.text, autojunk=False).get_opcodes()
        self._agreed = bytearray(len(self.text))
        for tag, _i1, _i2, j1, j2 in self._opcodes:
            if tag == EQUAL:
                self._agreed[j1:j2] = b'\x01' * (j2 - j1)

    def lines(self) -> list[list[AgreedWord]]:
        """Cut the text of the model into the lines of Tesseract and judge each word.

        :returns: The words of the model on each line of Tesseract, in the same order, a line the model left out empty.
        :rtype: list[list[AgreedWord]]
        """
        cuts = [0]
        offset = 0
        for line in self.reference[:-1]:
            offset += len(line)
            cuts.append(max(self._snapped(self._carried(offset)), cuts[-1]))
            offset += len(LINE_SEPARATOR)
        cuts.append(len(self.text))
        return list(map(self._words, cuts, cuts[1:], strict=False))

    def _carried(self, position: int) -> int:
        """Carry a place in the text of Tesseract over to the text of the model.

        :param position: Index in the joined lines of Tesseract.
        :type position: int
        :returns: The index of the same place in the text of the model, in proportion inside a run the two differ on.
        :rtype: int
        """
        for tag, i1, i2, j1, j2 in self._opcodes:
            if i1 <= position < i2:
                if tag == EQUAL:
                    return j1 + position - i1
                return j1 + round((position - i1) * (j2 - j1) / (i2 - i1))
        return len(self.text)

    def _snapped(self, position: int) -> int:
        """Move a cut to the nearest break between words, a line break of the model winning a tie.

        :param position: Index in the text of the model.
        :type position: int
        :returns: The index of the nearest white space, or the index itself in a text without any.
        :rtype: int
        """
        breaks = [index for index, character in enumerate(self.text) if character.isspace()]
        if not breaks:
            return position
        return min(breaks, key=lambda index: (abs(index - position), self.text[index] != LINE_SEPARATOR))

    def _words(self, start: int, end: int) -> list[AgreedWord]:
        """Judge the words of one stretch of the text of the model.

        :param start: First index of the stretch.
        :type start: int
        :param end: Index past its end.
        :type end: int
        :returns: Its words with the share of their characters Tesseract read the same.
        :rtype: list[AgreedWord]
        """
        words: list[AgreedWord] = []
        for match in WORD.finditer(self.text, start, end):
            share = sum(self._agreed[match.start() : match.end()]) / len(match.group())
            words.append(AgreedWord(text=match.group(), confidence=min(max(share, NO_CONFIDENCE), FULL_CONFIDENCE)))
        return words
