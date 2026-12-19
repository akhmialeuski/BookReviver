"""Tests for the one paper colour of a book, which the paper step takes from the pages it measured."""

from bookreviver.plugins.background.paper_book import book_colour


def test_the_colour_of_the_book_is_the_median_of_each_channel() -> None:
    """Verify each page gives one vote and every channel takes its own median."""
    assert book_colour(['#ecdcc0', '#f0e0c8', '#ffffff']) == '#f0e0c8'
    assert book_colour(['#ff0000', '#00ff00', '#0000ff']) == '#000000'
