"""Keep the spelling of the page in what a model suggests: a word a model only modernised is put back.

A language model learnt mostly modern Russian, and given a line of the old spelling it tends to correct it into the
modern one: ``дѣло`` into ``дело``, ``міръ`` into ``мир``, ``добраго`` into ``доброго``, ``ея`` into ``её``. Such a
change is no correction of the reading, since the page prints the old form. The guard writes the word read and the
word suggested in the modern spelling, as the kit does for Typesetting. When both become the same word and the
suggestion stands nearer to it than the word read, the model only modernised the word, and the word read stays.

A suggestion that adds a mark of the old spelling is kept, since the reading often misses one, such as a ``ѣ`` read as
``е``, and a person checks every suggestion before it becomes the text. The letter ``і`` is a mark too, so a Belarusian
word whose ``і`` a model turns into ``и`` is put back the same way.
"""

import re
from difflib import SequenceMatcher

from attrs import frozen

from bookreviver.domain.text import WORD_SEPARATOR
from bookreviver.plugins.kit.spelling import ModernSpeller

# What surrounds the letters of a word: the punctuation that touches it at either end
EDGES: re.Pattern[str] = re.compile(r'^\W+|\W+$')
# The opcode of difflib for a run of words replaced by another
REPLACE: str = 'replace'


@frozen(kw_only=True)
class GuardedLine:
    """A suggestion for a line once the words the model only modernised were put back.

    :ivar text: The suggestion, the same as the line read when nothing of it is left.
    :ivar modernised: Number of words put back.
    """

    text: str
    modernised: int


def letters_of(word: str) -> str:
    """Give the letters of a word without the punctuation that touches it, in lower case.

    :param word: The word as printed.
    :type word: str
    :returns: Its letters.
    :rtype: str
    """
    return EDGES.sub('', word).lower()


class SpellingGuard:
    """Puts back the words of the lines of a page that a model only wrote in the modern spelling.

    :ivar speller: Writes a word in the modern spelling, and keeps each word it wrote for the next line.
    """

    def __init__(self) -> None:
        """Start with no word written in the modern spelling."""
        self.speller = ModernSpeller()

    def modernises(self, read: str, suggested: str) -> bool:
        """Tell whether a suggested word only writes the word read in the modern spelling.

        :param read: The word as read, with its punctuation.
        :type read: str
        :param suggested: The word the model suggests in its place.
        :type suggested: str
        :returns: Whether both are one word in the modern spelling and the suggestion stands nearer to it.
        :rtype: bool
        """
        old, new = letters_of(read), letters_of(suggested)
        if old == new:
            return False
        modern = self._modern(old)
        if modern != self._modern(new):
            return False
        return _likeness(new, modern) > _likeness(old, modern)

    def guarded(self, read: str, suggested: str) -> GuardedLine:
        """Put back each word of a line that a suggestion only modernised.

        The words of the two lines are aligned, and a run replaced by a run of as many words is compared word for word.
        A run that joins or splits words is left as the model wrote it, since that is no matter of spelling.

        :param read: The line as read.
        :type read: str
        :param suggested: The line the model suggests.
        :type suggested: str
        :returns: The suggestion with the modernised words put back, and their number.
        :rtype: GuardedLine
        """
        old, new = read.split(), suggested.split()
        kept: list[str] = []
        modernised = 0
        for opcode, old_from, old_to, new_from, new_to in SequenceMatcher(a=old, b=new, autojunk=False).get_opcodes():
            if opcode != REPLACE or old_to - old_from != new_to - new_from:
                kept.extend(new[new_from:new_to])
                continue
            for old_word, new_word in zip(old[old_from:old_to], new[new_from:new_to], strict=True):
                if self.modernises(old_word, new_word):
                    kept.append(old_word)
                    modernised += 1
                else:
                    kept.append(new_word)
        return GuardedLine(text=WORD_SEPARATOR.join(kept), modernised=modernised)

    def _modern(self, letters: str) -> str:
        """Write the letters of a word in the modern spelling, in lower case.

        :param letters: The letters of the word, in lower case.
        :type letters: str
        :returns: The word in the modern spelling.
        :rtype: str
        """
        return self.speller.word(letters).lower()


def _likeness(word: str, modern: str) -> float:
    """Measure how near a word stands to its modern spelling.

    :param word: The letters of the word.
    :type word: str
    :param modern: The word in the modern spelling.
    :type modern: str
    :returns: The share of the letters the two have in common, from 0 to 1.
    :rtype: float
    """
    return SequenceMatcher(a=word, b=modern, autojunk=False).ratio()
