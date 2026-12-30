"""Keep the spelling of the page in what a model suggests: a word a model only modernised is put back.

A language model learnt mostly modern Russian, and given a line of the old spelling it tends to correct it into the
modern one: ``дѣло`` into ``дело``, ``міръ`` into ``мир``, ``добраго`` into ``доброго``, ``ея`` into ``её``. Such a
change is no correction of the reading, since the page prints the old form. The guard writes the word read and the
word suggested in the modern spelling, as the kit does for Typesetting. When both become the same word and the
suggestion stands nearer to it than the word read, the model only modernised the word, and the word read stays. Both
are compared with ye in the place of yo, since the library writes ``ея`` as ``её`` and modern print mostly as ``ее``.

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
# The opcodes of difflib for a run of words the same in both lines and for one replaced by another
EQUAL: str = 'equal'
REPLACE: str = 'replace'
# The old endings of a plural adjective and of a noun alike, which the library writes as the ending of the noun, and the
# letter the reform ends the adjective with, since the letters alone do not tell one from the other
PLURAL_ENDINGS: tuple[str, ...] = (
    '\N{CYRILLIC SMALL LETTER BYELORUSSIAN-UKRAINIAN I}\N{CYRILLIC SMALL LETTER YA}',
    '\N{CYRILLIC SMALL LETTER YERU}\N{CYRILLIC SMALL LETTER YA}',
)
PLURAL_LETTER: str = '\N{CYRILLIC SMALL LETTER IE}'
# The letter yo, which the library writes where modern print mostly leaves the dots off, and the letter without them
DOTTED_LETTER: str = '\N{CYRILLIC SMALL LETTER IO}'
DOTLESS_LETTER: str = '\N{CYRILLIC SMALL LETTER IE}'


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

        modern, other = self._modern(old), self._modern(new)
        plural = old.endswith(PLURAL_ENDINGS) and f'{modern[:-1]}{PLURAL_LETTER}' == other
        if modern != other and not plural:
            return False

        return _likeness(_dotless(new), other) > _likeness(_dotless(old), other)

    def guarded(self, read: str, suggested: str) -> GuardedLine:
        """Put back each word of a line that a suggestion only modernised.

        The words of the two lines are aligned by their modern spelling, so a modernised word meets the word read
        wherever the model added, joined or split another one. Words that meet, and a run replaced by a run of as many
        words, are compared word for word. A run that joins or splits words is left as the model wrote it, since that is
        no matter of spelling. A word put back keeps the punctuation and the first capital of the suggestion, which the
        model may have corrected with it.

        :param read: The line as read.
        :type read: str
        :param suggested: The line the model suggests.
        :type suggested: str
        :returns: The suggestion with the modernised words put back, and their number.
        :rtype: GuardedLine
        """
        old, new = read.split(), suggested.split()
        keys = [[self._modern(letters_of(word)) or word for word in words] for words in (old, new)]
        kept: list[str] = []
        modernised = 0

        matcher = SequenceMatcher(a=keys[0], b=keys[1], autojunk=False)
        for opcode, old_from, old_to, new_from, new_to in matcher.get_opcodes():
            if opcode not in {EQUAL, REPLACE} or old_to - old_from != new_to - new_from:
                kept.extend(new[new_from:new_to])
                continue

            for old_word, new_word in zip(old[old_from:old_to], new[new_from:new_to], strict=True):
                if self.modernises(old_word, new_word):
                    kept.append(_put_back(old_word, new_word))
                    modernised += 1
                else:
                    kept.append(new_word)

        return GuardedLine(text=WORD_SEPARATOR.join(kept), modernised=modernised)

    def _modern(self, letters: str) -> str:
        """Write the letters of a word in the modern spelling, in lower case and with the dots of yo left off.

        :param letters: The letters of the word, in lower case.
        :type letters: str
        :returns: The word in the modern spelling.
        :rtype: str
        """
        return _dotless(self.speller.word(letters).lower())


def _dotless(word: str) -> str:
    """Write a word with ye in the place of yo, as modern print mostly does.

    :param word: The letters of the word, in lower case.
    :type word: str
    :returns: The word without the dots of yo.
    :rtype: str
    """
    return word.replace(DOTTED_LETTER, DOTLESS_LETTER)


def _put_back(read: str, suggested: str) -> str:
    """Put the letters of the word read in the place of the letters of a suggested word.

    :param read: The word as read.
    :type read: str
    :param suggested: The word the model suggests, whose punctuation and first capital are kept.
    :type suggested: str
    :returns: The suggested word with the letters of the word read.
    :rtype: str
    """
    letters, core = EDGES.sub('', read), EDGES.sub('', suggested)
    start = suggested.index(core)
    first = letters[:1].upper() if core[:1].isupper() else letters[:1].lower()

    return f'{suggested[:start]}{first}{letters[1:]}{suggested[start + len(core) :]}'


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
