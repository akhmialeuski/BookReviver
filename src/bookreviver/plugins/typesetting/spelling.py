"""The spelling a page is set in: as printed, or the modern Russian spelling the reform of 1918 brought in.

``prereform2modern`` changes a word by the rules of the reform and by its dictionaries: ``ѣ``, ``ѳ`` and ``і`` become
``е``, ``ф`` and ``и``, the hard sign that ends a word goes, and endings and prefixes such as ``-аго``, ``-ыя`` and
``без-`` take their modern form, which needs the word and not its letters alone. It leaves the capital ``І`` and the
letter ``ѵ`` as they were, which the reform replaced wherever they stood, so ``RETIRED_LETTERS`` replaces them after it.

Each word is changed on its own, with the punctuation that touches it, so a line keeps its words and its frame, and the
setter sets the line in the spelling it is given.
"""

from typing import TYPE_CHECKING

from attrs import evolve
from prereform2modern import Processor

from bookreviver.domain.labels import LabeledStrEnum

if TYPE_CHECKING:
    from collections.abc import Sequence

    from bookreviver.domain.text import ReadLine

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
    words = {word.text for line in lines for word in line.words}
    modern = {
        text: Processor.process_text(text, show=False, delimiters=False, check_brackets=False)[0].translate(
            RETIRED_LETTERS
        )
        for text in words
    }
    return [evolve(line, words=[evolve(word, text=modern[word.text]) for word in line.words]) for line in lines]
