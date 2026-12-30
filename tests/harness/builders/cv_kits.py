"""Building the processing kit of a test over the real OpenCV plugins of every image stage.

The plugins live in a module of their own, so a test that builds the kit over test processors imports none of them.
"""

from typing import TYPE_CHECKING

from bookreviver.plugins.background.paper import Paper
from bookreviver.plugins.cleanup.binarize import Binarize
from bookreviver.plugins.cleanup.despeckle import Despeckle
from bookreviver.plugins.cleanup.eraser import Eraser
from bookreviver.plugins.cleanup.thickness import Thickness
from bookreviver.plugins.geometry.crop import Crop
from bookreviver.plugins.geometry.deskew import Deskew
from bookreviver.plugins.geometry.dewarp import Dewarp
from bookreviver.plugins.geometry.normalize import Normalize
from bookreviver.plugins.geometry.perspective import Perspective
from bookreviver.plugins.geometry.text_size import TextSize
from bookreviver.plugins.layout.blocks import Layout
from bookreviver.plugins.split.split_auto import SplitAuto
from bookreviver.plugins.split.split_none import SplitNone
from bookreviver.plugins.split.split_spread import SplitSpread
from tests.harness.builders.processing import CV_DEFAULTS, ProcessingKit

if TYPE_CHECKING:
    from bookreviver.adapters.persistence.sqlalchemy.database import SqlDatabase
    from bookreviver.ports.tracing import Tracer
    from tests.harness.builders.domain import BookOpener


def make_cv_kit(database: SqlDatabase, opener: BookOpener, *, tracer: Tracer | None = None) -> ProcessingKit:
    """Build the processing kit with the real OpenCV plugins and the recipes the application starts with.

    :param database: Database of the test.
    :type database: SqlDatabase
    :param opener: Opens the books of the test with their databases.
    :type opener: BookOpener
    :param tracer: Tracer of the runs of the kit, or None for the null tracer.
    :type tracer: Tracer | None
    :returns: The kit whose catalogue has ``split.none``, ``split.spread``, ``split.auto``, the six geometry
              processors, Layout, four cleanup processors and the Background paper step.
    :rtype: ProcessingKit
    """
    return ProcessingKit(
        database,
        opener,
        processors=[
            SplitNone(),
            SplitSpread(),
            SplitAuto(),
            Perspective(),
            Deskew(),
            Dewarp(),
            Crop(),
            TextSize(),
            Normalize(),
            Layout(),
            Binarize(),
            Despeckle(),
            Thickness(),
            Eraser(),
            Paper(),
        ],
        defaults=CV_DEFAULTS,
        tracer=tracer,
    )
