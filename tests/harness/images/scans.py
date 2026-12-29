"""Real scans of old books, committed for the tests that check a plugin on a page no generator draws."""

from pathlib import Path

from bookreviver.domain.geometry import Rect

SCANS_DIR: Path = Path(__file__).parents[1] / 'data'
# The head of a page scanned at 200 dpi, the frame of the glyphs of its number between two dashes, and the number
PAGE_HEAD: Path = SCANS_DIR / 'galileo_page_head.png'
HEAD_NUMBER: Rect = Rect(left=584, top=67, width=32, height=27)
PRINTED_NUMBER: str = '29'
