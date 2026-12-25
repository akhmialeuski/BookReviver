"""What a step of Proofreading asks a model about: which lines of a page, and the local models that can answer.

A model of a cloud provider is one of ``CloudModel``, the same as in Recognition. A local model has to follow an
instruction and answer in a given shape, which the OCR models of Recognition were not trained for, so Proofreading
offers general vision models of Ollama instead, by the tag Ollama pulls each by.
"""

from bookreviver.domain.labels import LabeledStrEnum


class ProofScope(LabeledStrEnum):
    """Which lines of a page a step of Proofreading asks a model about."""

    DOUBTED = 'doubted', 'Lines with a doubtful or likely wrong word'
    ALL = 'all', 'Every line of the page'


class LocalProofModel(LabeledStrEnum):
    """A vision model that an Ollama server on the machine runs and that answers an instruction, by its Ollama tag."""

    QWEN3_VL_8B = 'qwen3-vl:8b', 'Qwen3-VL 8B'
    QWEN3_VL_4B = 'qwen3-vl:4b', 'Qwen3-VL 4B'
