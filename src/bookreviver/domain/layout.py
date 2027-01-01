"""The kinds of the blocks of a page, which a model of the layout finds or a person draws, and how it finds them."""

from bookreviver.domain.labels import LabeledStrEnum


class BlockKind(LabeledStrEnum):
    """What a block of a page holds.

    The kinds up to the key and value region are the classes of the Docling Heron model, in the order it numbers them.
    The classical method also finds rules. The page number and the ornament a person gives when they draw the blocks
    of a page by hand, and the page number is also what the step names a number it reads in the place the book prints
    its numbers in.
    """

    CAPTION = 'caption', 'Caption'
    FOOTNOTE = 'footnote', 'Footnote'
    FORMULA = 'formula', 'Formula'
    LIST_ITEM = 'list_item', 'List item'
    PAGE_FOOTER = 'page_footer', 'Page footer'
    PAGE_HEADER = 'page_header', 'Page header'
    PICTURE = 'picture', 'Picture'
    SECTION_HEADER = 'section_header', 'Section heading'
    TABLE = 'table', 'Table'
    TEXT = 'text', 'Paragraph'
    TITLE = 'title', 'Title'
    DOCUMENT_INDEX = 'document_index', 'Table of contents'
    CODE = 'code', 'Code'
    CHECKBOX_SELECTED = 'checkbox_selected', 'Ticked box'
    CHECKBOX_UNSELECTED = 'checkbox_unselected', 'Empty box'
    FORM = 'form', 'Form'
    KEY_VALUE_REGION = 'key_value_region', 'Key and value'
    PAGE_NUMBER = 'page_number', 'Page number'
    RULE = 'rule', 'Rule'
    ORNAMENT = 'ornament', 'Ornament'

    @classmethod
    def body(cls) -> frozenset[BlockKind]:
        """Name the kinds of the running text of a page, which its type is measured on.

        :returns: The paragraphs and the items of lists.
        :rtype: frozenset[BlockKind]
        """
        return frozenset({cls.TEXT, cls.LIST_ITEM})

    @classmethod
    def peripheral(cls) -> frozenset[BlockKind]:
        """Name the kinds that may stand in a band of their own outside the running text.

        :returns: The page headers, the page footers and the footnotes.
        :rtype: frozenset[BlockKind]
        """
        return frozenset({cls.PAGE_HEADER, cls.PAGE_FOOTER, cls.FOOTNOTE})

    @classmethod
    def artwork(cls) -> frozenset[BlockKind]:
        """Name the kinds whose pixels are drawn rather than printed as type, which no cleanup may change.

        :returns: The pictures and the ornaments.
        :rtype: frozenset[BlockKind]
        """
        return frozenset({cls.PICTURE, cls.ORNAMENT})

    @classmethod
    def printed(cls) -> frozenset[BlockKind]:
        """Name the kinds printed as type or rules, whose ink no cleanup may lose.

        :returns: Every kind but the artwork, a page number a person labels by hand among them.
        :rtype: frozenset[BlockKind]
        """
        return frozenset(cls) - cls.artwork()


class LayoutMethod(LabeledStrEnum):
    """How ``layout.blocks`` finds the blocks of a page."""

    # Docling Heron, a neural detector of the classes of DocLayNet, which needs its model
    HERON = 'heron', 'Docling Heron neural model'
    # The page layout analysis of Tesseract, which finds columns, pictures and rules without a neural model
    CLASSICAL = 'classical', 'Tesseract page layout analysis, without a neural model'
