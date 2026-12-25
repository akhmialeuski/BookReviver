"""The part of the interface of prereform2modern that the project uses, since the library ships no type information."""

class Processor:
    @classmethod
    def process_text(
        cls, text: str, show: bool, delimiters: list[str] | bool, check_brackets: bool
    ) -> tuple[str, list[str], str]: ...
