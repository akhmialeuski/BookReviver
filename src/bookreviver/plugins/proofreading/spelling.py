"""Keep the spelling of the page in what a model suggests: a word a model only modernised is put back.

A language model learnt mostly modern Russian, and given a line of the old spelling it tends to correct it into the
modern one: ``дѣло`` into ``дело``, ``міръ`` into ``мир``, ``добраго`` into ``доброго``, ``безполезный`` into
``бесполезный``. Such a change is no correction of the reading, since the page prints the old form. The guard folds
both the word read and the word suggested into the modern spelling. When they fold into the same word and the
suggestion holds fewer marks of the old spelling, the model only modernised the word, and the word read stays.

A suggestion that adds a mark of the old spelling is kept, since the reading often misses one, such as a ``ѣ`` read as
``е``, and a person checks every suggestion before it becomes the text. The letter ``і`` is a mark too, so a Belarusian
word whose ``і`` a model turns into ``и`` is put back the same way.
"""

import re
from difflib import SequenceMatcher

from attrs import frozen

from bookreviver.domain.text import WORD_SEPARATOR

# The letters of the old spelling and the letter of the modern one each became in 1918
OLD_LETTERS: dict[str, str] = {
    '\N{CYRILLIC SMALL LETTER YAT}': '\N{CYRILLIC SMALL LETTER IE}',
    '\N{CYRILLIC SMALL LETTER BYELORUSSIAN-UKRAINIAN I}': '\N{CYRILLIC SMALL LETTER I}',
    '\N{CYRILLIC SMALL LETTER FITA}': '\N{CYRILLIC SMALL LETTER EF}',
    '\N{CYRILLIC SMALL LETTER IZHITSA}': '\N{CYRILLIC SMALL LETTER I}',
}
# The same letters by their code points, as str.translate reads them
MODERN_LETTERS: dict[int, str] = {ord(old): new for old, new in OLD_LETTERS.items()}
HARD_SIGN: str = '\N{CYRILLIC SMALL LETTER HARD SIGN}'
# The endings of adjectives and pronouns the reform changed, with what each became
OLD_ENDINGS: tuple[tuple[str, str], ...] = (
    (
        '\N{CYRILLIC SMALL LETTER A}\N{CYRILLIC SMALL LETTER GHE}\N{CYRILLIC SMALL LETTER O}',
        '\N{CYRILLIC SMALL LETTER O}\N{CYRILLIC SMALL LETTER GHE}\N{CYRILLIC SMALL LETTER O}',
    ),
    (
        '\N{CYRILLIC SMALL LETTER YA}\N{CYRILLIC SMALL LETTER GHE}\N{CYRILLIC SMALL LETTER O}',
        '\N{CYRILLIC SMALL LETTER IE}\N{CYRILLIC SMALL LETTER GHE}\N{CYRILLIC SMALL LETTER O}',
    ),
    (
        '\N{CYRILLIC SMALL LETTER YERU}\N{CYRILLIC SMALL LETTER YA}',
        '\N{CYRILLIC SMALL LETTER YERU}\N{CYRILLIC SMALL LETTER IE}',
    ),
    (
        '\N{CYRILLIC SMALL LETTER BYELORUSSIAN-UKRAINIAN I}\N{CYRILLIC SMALL LETTER YA}',
        '\N{CYRILLIC SMALL LETTER I}\N{CYRILLIC SMALL LETTER IE}',
    ),
)
# The prefixes that the old spelling ends with ze before a voiceless consonant, where the modern one writes es
Z_PREFIXES: tuple[str, ...] = ('без', 'воз', 'из', 'низ', 'раз', 'роз', 'чрез')
VOICELESS: str = 'кпстфхцчшщ'
# The letter the modern spelling writes at the end of such a prefix
VOICELESS_ES: str = '\N{CYRILLIC SMALL LETTER ES}'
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


def old_marks(word: str) -> int:
    """Count the marks of the old spelling in a word: its old letters, a final hard sign, an old ending and prefix.

    :param word: The letters of the word, in lower case.
    :type word: str
    :returns: The number of marks.
    :rtype: int
    """
    marks = sum(word.count(letter) for letter in OLD_LETTERS)
    marks += word.endswith(HARD_SIGN) and len(word) > 1
    marks += any(word.endswith(old) for old, _ in OLD_ENDINGS)
    marks += any(word.startswith(prefix) and word[len(prefix) : len(prefix) + 1] in VOICELESS for prefix in Z_PREFIXES)
    return int(marks)


def modern_forms(word: str) -> frozenset[str]:
    """Write a word in the modern spelling, as the reform of 1918 changed it, in each way it can be read.

    An old ending of an adjective is also the ending of a noun, such as ``-ія`` of ``добрыя`` and of ``Россія``: the
    reform made the first ``-ие`` and the second ``-ия``. The word is written both with the ending changed and with only
    its letters changed, and either form stands for the word.

    :param word: The letters of the word, in lower case.
    :type word: str
    :returns: The forms of the word in the modern spelling.
    :rtype: frozenset[str]
    """
    stems = {word}
    stems.update(word[: -len(old)] + new for old, new in OLD_ENDINGS if word.endswith(old))
    return frozenset(_modern_letters(stem) for stem in stems)


def _modern_letters(word: str) -> str:
    """Write the prefix, the final hard sign and the old letters of a word as the modern spelling writes them.

    :param word: The letters of the word, in lower case.
    :type word: str
    :returns: The word with those changed.
    :rtype: str
    """
    for prefix in Z_PREFIXES:
        if word.startswith(prefix) and word[len(prefix) : len(prefix) + 1] in VOICELESS:
            word = prefix[:-1] + VOICELESS_ES + word[len(prefix) :]
            break
    if word.endswith(HARD_SIGN) and len(word) > 1:
        word = word[:-1]
    return word.translate(MODERN_LETTERS)


def modernises(read: str, suggested: str) -> bool:
    """Tell whether a suggested word only writes the word read in the modern spelling.

    :param read: The word as read, with its punctuation.
    :type read: str
    :param suggested: The word the model suggests in its place.
    :type suggested: str
    :returns: Whether the two share a form in the modern spelling and the suggestion holds fewer marks of the old one.
    :rtype: bool
    """
    old, new = letters_of(read), letters_of(suggested)
    return old != new and bool(modern_forms(old) & modern_forms(new)) and old_marks(new) < old_marks(old)


def guarded(read: str, suggested: str) -> GuardedLine:
    """Put back each word of a line that a suggestion only modernised.

    The words of the two lines are aligned, and a run replaced by a run of as many words is compared word for word. A
    run that joins or splits words is left as the model wrote it, since that is no matter of spelling.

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
            if modernises(old_word, new_word):
                kept.append(old_word)
                modernised += 1
            else:
                kept.append(new_word)
    return GuardedLine(text=WORD_SEPARATOR.join(kept), modernised=modernised)
