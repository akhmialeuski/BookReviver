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

import attrs
from attrs import frozen

from bookreviver.domain.text import FULL_CONFIDENCE, LINE_SEPARATOR, NO_CONFIDENCE, WORD_SEPARATOR

if TYPE_CHECKING:
    from collections.abc import Sequence

# The tags of SequenceMatcher for a run of characters both texts hold, and for one only Tesseract read
EQUAL: str = 'equal'
DELETE: str = 'delete'
REPLACE: str = 'replace'
# A word of a line: a run of characters that are not white space
WORD: re.Pattern[str] = re.compile(r'\S+')
# A run of white space inside a line, which the text of a model may hold more of than one space
SPACES: re.Pattern[str] = re.compile(r'[^\S\n]+')


@frozen(kw_only=True)
class AgreedWord:
    """A word of the text of a model with how much of it Tesseract read the same.

    :ivar text: The word.
    :ivar confidence: Share of its characters Tesseract read the same, from 0 to 1, a letter of Tesseract the model
                      left out in the word counting as one it did not.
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


@frozen(kw_only=True)
class _Gap:
    """A run of the text of Tesseract the model left out, and where it may slide to.

    :ivar joined: The lines of Tesseract joined by line breaks.
    :ivar start: First index of the run in ``joined``.
    :ivar end: Index past its end.
    :ivar place: Index in the text of the model the run was left out at.
    :ivar room: The shifts the run may take over the same letters, negative to the left.
    :ivar shift: The shift the run has taken.
    """

    joined: str
    start: int
    end: int
    place: int
    room: range
    shift: int = 0

    def slid(self, shift: int) -> _Gap:
        """Give the run slid by a number of characters, which the room of the run allows when the letters match.

        :param shift: Characters to slide by, negative to the left.
        :type shift: int
        :returns: The run slid, or the run where it is when the letters it would pass over differ.
        :rtype: _Gap
        """
        if not self._keeps_text(shift):
            return self
        start, end = self.start + shift, self.end + shift
        return attrs.evolve(self, start=start, end=end, place=self.place + shift, shift=shift)

    def _keeps_text(self, shift: int) -> bool:
        """Tell whether the text of Tesseract without the run stays the same when the run slides by a shift.

        :param shift: Characters to slide by, negative to the left.
        :type shift: int
        :returns: Whether the letters the run leaves behind match the letters it takes on.
        :rtype: bool
        """
        if shift > 0:
            return self.joined[self.start : self.start + shift] == self.joined[self.end : self.end + shift]
        return self.joined[self.start + shift : self.start] == self.joined[self.end + shift : self.end]

    def at_line_break(self) -> bool:
        """Tell whether the run starts or ends at a line break of Tesseract, as a line the model left out does.

        :returns: Whether a line break lies just before the run or at its first character.
        :rtype: bool
        """
        return LINE_SEPARATOR in {self.joined[self.start - 1 : self.start], self.joined[self.start : self.start + 1]}

    def covers(self, position: int) -> bool:
        """Tell whether a place of the text of Tesseract lies in the run where it was found or where it was placed.

        :param position: Index in the joined lines of Tesseract.
        :type position: int
        :returns: Whether the place lies between the first start and the last end of the two.
        :rtype: bool
        """
        return min(self.start, self.start - self.shift) <= position < max(self.end, self.end - self.shift)

    def carried(self, position: int) -> int:
        """Carry a place the run covers over to the text of the model, through the run where it was placed.

        :param position: Index in the joined lines of Tesseract, which the run covers.
        :type position: int
        :returns: The place before the run for a place before it, and the place of the run or past it for the rest.
        :rtype: int
        """
        if position < self.start:
            return self.place - (self.start - position)
        return self.place + max(position - self.end, 0)

    def cut_letters(self) -> int:
        """Count the letters of the run that belong to a word of Tesseract the model wrote.

        :returns: The letters of the pieces of the run that go on beyond it.
        :rtype: int
        """
        return sum(len(text) for text, cut in _pieces(self.joined, self.start, self.end) if cut)

    def whole_words(self) -> int:
        """Count the words of Tesseract the run holds whole.

        :returns: The words of the run that do not go on beyond it.
        :rtype: int
        """
        return _whole_words(self.joined, self.start, self.end)


def _pieces(text: str, start: int, end: int) -> list[tuple[str, bool]]:
    """Give the words of a run of a text, each with whether it goes on into a word of the text beyond the run.

    :param text: The text.
    :type text: str
    :param start: First index of the run.
    :type start: int
    :param end: Index past its end.
    :type end: int
    :returns: Each word of the run, cut at the ends of the run, with whether it is a part of a longer word.
    :rtype: list[tuple[str, bool]]
    """
    pieces: list[tuple[str, bool]] = []
    for match in WORD.finditer(text, start, end):
        goes_on_before = match.start() == start > 0 and not text[start - 1].isspace()
        goes_on_after = match.end() == end < len(text) and not text[end].isspace()
        pieces.append((match.group(), goes_on_before or goes_on_after))

    return pieces


def _whole_words(text: str, start: int, end: int) -> int:
    """Count the words a run of a text holds whole.

    :param text: The text.
    :type text: str
    :param start: First index of the run.
    :type start: int
    :param end: Index past its end.
    :type end: int
    :returns: The words of the run that do not go on beyond it.
    :rtype: int
    """
    return sum(not cut for _text, cut in _pieces(text, start, end))


class Agreement:
    """The alignment of the text of a model with the lines Tesseract read in the same block.

    :ivar reference: The lines of Tesseract, in reading order.
    :ivar text: The text of the model, normalised.
    :ivar left_out: Number of whole words of Tesseract the model left out, which no word of the model stands for.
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
        # The letters of Tesseract the model left out of a word it wrote, at the place of the text of the model they
        # were left out at
        self._missed = [0] * (len(self.text) + 1)
        # The runs the model left out, where they were placed, which the lines are cut through
        self._gaps: list[_Gap] = []
        self.left_out = 0

        for index, (tag, i1, i2, j1, j2) in enumerate(self._opcodes):
            if tag == EQUAL:
                self._agreed[j1:j2] = b'\x01' * (j2 - j1)
            elif tag == DELETE:
                self._left_out(_Gap(joined=joined, start=i1, end=i2, place=j1, room=self._room(index)))
            elif tag == REPLACE:
                # A misread word still stands for the word of the model, so only the whole words of Tesseract beyond
                # those the model wrote in their place stand for nothing in its text
                self.left_out += max(_whole_words(joined, i1, i2) - _whole_words(self.text, j1, j2), 0)

    def _room(self, index: int) -> range:
        """Give how far a run the model left out may slide inside the runs both texts hold on either side of it.

        :param index: Index of the opcode of the run.
        :type index: int
        :returns: The shifts the run may take, negative to the left.
        :rtype: range
        """
        before = self._opcodes[index - 1] if index > 0 else None
        after = self._opcodes[index + 1] if index + 1 < len(self._opcodes) else None
        left = before[2] - before[1] if before is not None and before[0] == EQUAL else 0
        right = after[2] - after[1] if after is not None and after[0] == EQUAL else 0
        return range(-left, right + 1)

    def _left_out(self, gap: _Gap) -> None:
        """Count a run of the text of Tesseract the model left out against the word it was left out of, or as words.

        Where the run may slide over the same letters, it is placed where it holds the most of whole words, and of those
        at a line break, since ``SequenceMatcher`` places it anywhere among those places and a whole line the model left
        out starts or ends at one. A piece of the run that goes on into a word of
        Tesseract beyond the run is a part of a word the model wrote, such as a final hard sign, and counts against
        that word. A word the run holds whole is a word the model left out, which no word of the model stands for.

        :param gap: The run.
        :type gap: _Gap
        """
        placed = min(
            (gap.slid(shift) for shift in gap.room),
            key=lambda slid: (slid.cut_letters(), not slid.at_line_break(), abs(slid.shift)),
        )
        self._gaps.append(placed)
        self._missed[placed.place] += placed.cut_letters()
        self.left_out += placed.whole_words()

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
        :returns: The index of the same place in the text of the model, through the place a run the model left out was
                  given, and in proportion inside a run the two differ on.
        :rtype: int
        """
        # A run the model left out is cut where it was placed, not where SequenceMatcher put it, so a line it holds
        # whole takes no letter of the next line
        for gap in self._gaps:
            if gap.covers(position):
                return gap.carried(position)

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
        :returns: The index of the nearest white space or end of the text, the end taken for a line the model left out
                  at the start or the end of the block.
        :rtype: int
        """
        breaks = [0, *(index for index, character in enumerate(self.text) if character.isspace()), len(self.text)]
        return min(breaks, key=lambda index: (abs(index - position), self.text[index : index + 1] != LINE_SEPARATOR))

    def _words(self, start: int, end: int) -> list[AgreedWord]:
        """Judge the words of one stretch of the text of the model.

        :param start: First index of the stretch.
        :type start: int
        :param end: Index past its end.
        :type end: int
        :returns: Its words, each with the characters Tesseract read the same over its characters and the letters of
                  Tesseract the model left out in it or at its ends.
        :rtype: list[AgreedWord]
        """
        words: list[AgreedWord] = []
        for match in WORD.finditer(self.text, start, end):
            # A letter left out at either end of the word or inside it counts against it, such as a final hard sign
            missed = sum(self._missed[match.start() : match.end() + 1])
            share = sum(self._agreed[match.start() : match.end()]) / (len(match.group()) + missed)
            words.append(AgreedWord(text=match.group(), confidence=min(max(share, NO_CONFIDENCE), FULL_CONFIDENCE)))
        return words
