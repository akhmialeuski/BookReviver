"""What a step of Recognition reads a page with: the language of its trained data and the model it asks.

The values of the models are the names their libraries take, so a step hands its parameter on as it is: the name of a
model of a cloud provider as pydantic-ai names it, and the tag of a local model as Ollama names it.
"""

from bookreviver.domain.labels import LabeledStrEnum
from bookreviver.domain.processors import ModelProvider

# What separates the provider from the model in the name pydantic-ai gives a model
PROVIDER_SEPARATOR: str = ':'


class TextLanguage(LabeledStrEnum):
    """The language and the spelling of the pages, which choose the trained data of Tesseract a step reads with.

    The value is what a recipe keeps: a code of one language, or the codes of several joined by a plus, the one
    Tesseract tries first leading. The steps of Recognition map each code to its file of trained data, whose name, the
    code Tesseract is given, may differ.
    """

    PRE_REFORM_RUSSIAN = 'orus', 'Russian in the spelling before 1918'
    PRE_REFORM_RUSSIAN_AND_BELARUSIAN = 'orus+bel', 'Russian before 1918 together with Belarusian'
    RUSSIAN = 'rus', 'Russian in the modern spelling'
    BELARUSIAN = 'bel', 'Belarusian'
    UKRAINIAN = 'ukr', 'Ukrainian'


class CloudModel(LabeledStrEnum):
    """A vision model of a cloud provider that reads a block of a page, by the name pydantic-ai gives it."""

    GEMINI_FLASH = 'google:gemini-3.8-flash', 'Google Gemini 3.8 Flash'
    GEMINI_PRO = 'google:gemini-3.1-pro-preview', 'Google Gemini 3.1 Pro'
    CLAUDE_OPUS = 'anthropic:claude-opus-5-6', 'Anthropic Claude Opus 5.6'
    CLAUDE_SONNET = 'anthropic:claude-sonnet-5-6', 'Anthropic Claude Sonnet 5.6'
    GPT = 'openai:gpt-6.3-astra', 'OpenAI GPT-6.3 Astra'

    @property
    def provider(self) -> ModelProvider:
        """The provider that runs the model, whose key the step needs."""
        return ModelProvider(self.value.partition(PROVIDER_SEPARATOR)[0])

    @property
    def model_name(self) -> str:
        """The name of the model at its provider."""
        return str(self).partition(PROVIDER_SEPARATOR)[2]


class LocalModel(LabeledStrEnum):
    """A vision model that an Ollama server on the machine runs, by the tag Ollama pulls it by."""

    DEEPSEEK_OCR = 'deepseek-ocr:3b', 'DeepSeek-OCR 3B'
    GLM_OCR = 'glm-ocr:latest', 'GLM-OCR 0.9B'
