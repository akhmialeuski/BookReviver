"""Where the tests find the models of the processors, which ``bookreviver-models`` downloads.

The models are not kept in the repository, so a test of a model is skipped where its file is missing.
"""

from typing import TYPE_CHECKING

from bookreviver.app.settings import ProcessingSettings
from bookreviver.domain.step_settings import OcrLanguage
from bookreviver.plugins.cleanup import sbb
from bookreviver.plugins.geometry import uvdoc
from bookreviver.plugins.kit import heron, tess
from bookreviver.plugins.kit.numbers import NUMBER_LANGUAGE
from bookreviver.plugins.recognition.trained import PRE_REFORM, TRAINED

if TYPE_CHECKING:
    from pathlib import Path

MODELS_DIR: Path = ProcessingSettings().models_dir.resolve()
HERON_MODEL: Path = MODELS_DIR / heron.MODEL_NAME
SBB_MODEL: Path = MODELS_DIR / sbb.MODEL_NAME
UVDOC_GRAPH: Path = MODELS_DIR / uvdoc.GRAPH_NAME
RUSSIAN_MODEL: Path = MODELS_DIR / tess.TESSDATA / f'{OcrLanguage.RUS}{tess.TRAINED_DATA_SUFFIX}'
HERON_MISSING: str = 'The Docling Heron model is not downloaded.'
SBB_MISSING: str = 'The SBB model is not downloaded.'
UVDOC_MISSING: str = 'The UVDoc model is not downloaded.'
RUSSIAN_MISSING: str = 'The Russian model of Tesseract is not downloaded.'
NUMBER_MODEL: Path = MODELS_DIR / tess.TESSDATA / f'{NUMBER_LANGUAGE}{tess.TRAINED_DATA_SUFFIX}'
NUMBER_MISSING: str = 'The English model of Tesseract the page numbers are read with is not downloaded.'
PRE_REFORM_MODEL: Path = TRAINED[PRE_REFORM].target(MODELS_DIR)
PRE_REFORM_MISSING: str = 'The model of the Russian spelling before 1918 is not downloaded.'
