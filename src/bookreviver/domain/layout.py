"""The kinds of the blocks a model of the layout finds on a page."""

from bookreviver.domain.labels import LabeledStrEnum


class BlockKind(LabeledStrEnum):
    """What a block of a page holds, in the order of the classes of the Docling Heron model, which numbers them so."""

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

    @classmethod
    def body(cls) -> frozenset[BlockKind]:
        """Name the kinds of the running text of a page, which its type is measured on.

        :returns: The paragraphs and the items of lists.
        :rtype: frozenset[BlockKind]
        """
        return frozenset({cls.TEXT, cls.LIST_ITEM})
