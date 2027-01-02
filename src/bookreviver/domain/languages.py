"""The codes of the languages of old books: ISO 639-3, which the description of a book keeps, and ISO 639-1.

Tags of language, such as those of XMP, of a PDF and of an EPUB, follow BCP 47, which writes a language by the shortest
code ISO 639 has for it: the two letters of ISO 639-1 where the language has them, else the three of ISO 639-3.
"""

from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Mapping

# ISO 639-3 codes of the languages of old books by their ISO 639-1 codes
ISO_639_3_BY_ISO_639_1: Final[Mapping[str, str]] = {
    'ar': 'ara',
    'be': 'bel',
    'bg': 'bul',
    'bs': 'bos',
    'cs': 'ces',
    'cu': 'chu',
    'da': 'dan',
    'de': 'deu',
    'el': 'ell',
    'en': 'eng',
    'es': 'spa',
    'et': 'est',
    'fa': 'fas',
    'fi': 'fin',
    'fr': 'fra',
    'he': 'heb',
    'hr': 'hrv',
    'hu': 'hun',
    'hy': 'hye',
    'is': 'isl',
    'it': 'ita',
    'ka': 'kat',
    'la': 'lat',
    'lt': 'lit',
    'lv': 'lav',
    'mk': 'mkd',
    'nl': 'nld',
    'no': 'nor',
    'pl': 'pol',
    'pt': 'por',
    'ro': 'ron',
    'ru': 'rus',
    'sk': 'slk',
    'sl': 'slv',
    'sr': 'srp',
    'sv': 'swe',
    'tr': 'tur',
    'tt': 'tat',
    'uk': 'ukr',
    'yi': 'yid',
}
ISO_639_1_BY_ISO_639_3: Final[Mapping[str, str]] = {three: one for one, three in ISO_639_3_BY_ISO_639_1.items()}


def language_tag(code: str) -> str:
    """Write a language of the description of a book as a tag of language.

    :param code: The ISO 639-3 code of the language.
    :type code: str
    :returns: Its ISO 639-1 code where it has one, else the code as it is.
    :rtype: str
    """
    return ISO_639_1_BY_ISO_639_3.get(code, code)
