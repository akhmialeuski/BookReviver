"""The spelling a page is set in: as printed, or the modern Russian spelling the reform of 1918 brought in."""

from typing import TYPE_CHECKING

from bookreviver.domain.labels import LabeledStrEnum
from bookreviver.plugins.kit.spelling import ModernSpeller

if TYPE_CHECKING:
    from collections.abc import Sequence

    from bookreviver.domain.text import ReadLine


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
