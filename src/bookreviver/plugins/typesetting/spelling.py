"""The spelling a page is set in: as printed, or the modern Russian spelling the reform of 1918 brought in.

``prereform2modern`` changes a word by the rules of the reform and by its dictionaries: ``ѣ``, ``ѳ`` and ``і`` become
``е``, ``ф`` and ``и``, the hard sign that ends a word goes, and endings and prefixes such as ``-аго``, ``-ыя`` and
``без-`` take their modern form, which needs the word and not its letters alone. It leaves the capital ``І`` and the
letter ``ѵ`` as they were, which the reform replaced wherever they stood, so ``RETIRED_LETTERS`` replaces them after it.

Each word is changed with the punctuation that touches it, and a word broken over two lines is changed whole, so a line
keeps its words and its frame. The library writes a word it changes from its dictionaries in small letters, so the word
gets back the capitals it was printed with.
"""

import itertools
from typing import TYPE_CHECKING

from attrs import evolve
from prereform2modern import Processor

from bookreviver.domain.labels import LabeledStrEnum

if TYPE_CHECKING:
    from collections.abc import Sequence

    from bookreviver.domain.text import ReadLine

# The sign that breaks a word at the end of a line
HYPHEN: str = '-'
HARD_SIGN: str = '\N{CYRILLIC SMALL LETTER HARD SIGN}'
# The vowels a hard sign divides a word before; before any other letter it ends the first word of a compound
DIVIDED_VOWELS: frozenset[str] = frozenset(
    '\N{CYRILLIC SMALL LETTER IE}\N{CYRILLIC SMALL LETTER IO}\N{CYRILLIC SMALL LETTER YU}'
    '\N{CYRILLIC SMALL LETTER YA}\N{CYRILLIC SMALL LETTER YAT}\N{CYRILLIC SMALL LETTER I}'
    '\N{CYRILLIC SMALL LETTER BYELORUSSIAN-UKRAINIAN I}'
)
# The fewest letters of a word the library spells: it drops a lone hard sign and writes a lone old i in Latin
LEAST_SPELT_LETTERS: int = 2
# The letters the reform took out of the alphabet, by the letter that took the place of each
RETIRED_LETTERS: dict[int, int] = str.maketrans('ІіѢѣѲѳѴѵ', 'ИиЕеФфИи')


class Spelling(LabeledStrEnum):
    """The spelling the text of a page is set in."""

    AS_PRINTED = 'as-printed', 'As printed'
    MODERN = 'modern', 'Modern Russian'


DEFAULT_SPELLING: Spelling = Spelling.AS_PRINTED


def spelled(lines: Sequence[ReadLine], spelling: Spelling) -> list[ReadLine]:
    """Spell the words of some lines in a spelling.

    :param lines: The lines as read.
    :type lines: Sequence[ReadLine]
    :param spelling: The spelling to set them in.
    :type spelling: Spelling
    :returns: The lines, each word in the spelling.
    :rtype: list[ReadLine]
    """
    if spelling is Spelling.AS_PRINTED:
        return list(lines)
    return ModernSpeller().lines(lines)


class ModernSpeller:
    """Spells the words of the lines of a page in the modern Russian spelling, a word broken over two lines as one.

    :ivar known: The modern spelling of every word spelt so far, by the word as printed.
    """

    def __init__(self) -> None:
        """Start with no word spelt."""
        self.known: dict[str, str] = {}

    def lines(self, lines: Sequence[ReadLine]) -> list[ReadLine]:
        """Spell the words of the lines.

        A line that ends in a word broken with a hyphen goes on in the first word of the next line, and the rules of the
        reform turn on the whole word, as ``без-`` and ``смертіе`` spell ``бес-`` and ``смертие``. The whole word is
        spelt and broken again where the modern spelling of its second part begins, or in the same share of its letters
        when the second part is spelt otherwise within the word. A hard sign that ends the first part divides a word
        only before the vowels it divides, so before any other letter the line ends the first word of a compound, as in
        ``какъ-то``, and each part is spelt on its own.

        :param lines: The lines as read.
        :type lines: Sequence[ReadLine]
        :returns: The lines, each word in the modern spelling.
        :rtype: list[ReadLine]
        """
        texts = [[self.word(word.text) for word in line.words] for line in lines]

        for index, (line, following) in enumerate(itertools.pairwise(lines)):
            if not line.words or not following.words:
                continue
            head, tail = line.words[-1].text, following.words[0].text
            if not head.endswith(HYPHEN) or len(head) == len(HYPHEN):
                continue

            stem = head.removesuffix(HYPHEN)
            if stem.lower().endswith(HARD_SIGN) and tail[:1].lower() not in DIVIDED_VOWELS:
                continue

            whole, second = self.word(stem + tail), self.word(tail)
            cut = (
                len(whole) - len(second) if whole.endswith(second) else round(len(whole) * len(stem) / len(stem + tail))
            )

            texts[index][-1], texts[index + 1][0] = whole[:cut] + HYPHEN, whole[cut:]

        return [
            evolve(line, words=[evolve(word, text=text) for word, text in zip(line.words, spelt, strict=True)])
            for line, spelt in zip(lines, texts, strict=True)
        ]

    def word(self, text: str) -> str:
        """Spell a word in the modern spelling, keeping the capitals it was printed with.

        The library writes a word it takes from its dictionaries in small letters, so a word that opens a sentence, or
        is printed in capitals, gets them back.

        :param text: The word as printed, with the punctuation that touches it.
        :type text: str
        :returns: The word in the modern spelling.
        :rtype: str
        """
        if text in self.known:
            return self.known[text]

        letters = [letter for letter in text if letter.isalpha()]
        if len(letters) < LEAST_SPELT_LETTERS:
            return text.translate(RETIRED_LETTERS)

        modern = Processor.process_text(text, show=False, delimiters=False, check_brackets=False)[0]
        modern = modern.translate(RETIRED_LETTERS)

        if len(letters) > 1 and all(letter.isupper() for letter in letters):
            modern = modern.upper()
        elif letters and letters[0].isupper():
            first = next((index for index, letter in enumerate(modern) if letter.isalpha()), None)
            if first is not None:
                modern = modern[:first] + modern[first].upper() + modern[first + 1 :]

        self.known[text] = modern
        return modern
