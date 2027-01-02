"""Tests for the catalogue of processors found through entry points."""

import logging
import re
import subprocess
import sys
from importlib.metadata import EntryPoint
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from delayed_assert import assert_expectations, expect

from bookreviver.app.plugins import PROCESSOR_GROUP, EntryPointCatalog
from bookreviver.domain.errors import NotFoundError
from bookreviver.domain.processors import WorkerPool
from bookreviver.domain.step_measures import StepMeasure
from bookreviver.plugins.kit.base import ModelProcessor
from bookreviver.ports.processing import ProcessorSettings

if TYPE_CHECKING:
    from collections.abc import Collection

FAKE_MODULE: str = 'tests.harness.fakes.processors'
# Builds the catalogue of every pool in a new interpreter and prints the clients of the cloud providers it imported
CLIENTS_OF_THE_CATALOGUE: str = (
    'import sys\n'
    'from bookreviver.app.plugins import EntryPointCatalog\n'
    'from bookreviver.domain.processors import WorkerPool\n'
    'EntryPointCatalog(pools=set(WorkerPool)).specs()\n'
    "print(','.join(name for name in ('anthropic', 'openai', 'google.genai') if name in sys.modules))\n"
)


def entry_point(name: str, target: str) -> EntryPoint:
    """Build the entry point of a processor in the group of the processors.

    :param name: Name the processor is registered under.
    :type name: str
    :param target: Reference to the class, as ``module:attr``.
    :type target: str
    :returns: The entry point, not yet loaded.
    :rtype: EntryPoint
    """
    return EntryPoint(name=name, value=target, group=PROCESSOR_GROUP)


class TestEntryPointCatalog:
    """Tests for EntryPointCatalog."""

    def test_the_catalogue_imports_no_client_of_a_cloud_provider(self) -> None:
        """Verify a process that builds the catalogue loads no client of a cloud provider until a step reads with one."""
        found = subprocess.run(
            [sys.executable, '-c', CLIENTS_OF_THE_CATALOGUE], capture_output=True, text=True, check=True
        )

        assert found.stdout.strip() == ''

    def test_built_in_processors_are_found_through_their_entry_points(self) -> None:
        """Verify the catalogue lists the processors the project's own metadata registers, by key."""
        keys = [spec.key for spec in EntryPointCatalog(pools=set(WorkerPool)).specs()]
        assert {'split.none', 'pages.blank'} <= set(keys)

    def test_opencv_processors_are_found_through_their_entry_points(self) -> None:
        """Verify the processors that need OpenCV are in the catalogue, since OpenCV is a dependency of the project."""
        keys = [spec.key for spec in EntryPointCatalog(pools=set(WorkerPool)).specs()]
        assert {
            'split.spread',
            'split.auto',
            'geometry.deskew',
            'cleanup.binarize',
            'cleanup.despeckle',
            'cleanup.eraser',
            'cleanup.thickness',
        } <= set(keys)

    def test_the_steps_that_find_a_number_on_each_page_say_what_to_compare_with_the_book(self) -> None:
        """Verify the deskew names the angle and the content selection the size of its frame, and nothing else does."""
        measures = {spec.key: spec.measure for spec in EntryPointCatalog(pools=set(WorkerPool)).specs() if spec.measure}
        assert measures == {'geometry.deskew': StepMeasure.ANGLE, 'geometry.crop': StepMeasure.FRAME_SIZE}

    def test_every_parameter_of_a_built_in_processor_has_a_title_and_a_description_of_its_own(self) -> None:
        """Verify the form of a processor has a label and a hint for each field, not the name of the field.

        Pydantic fills a title in from the name of the field, such as ``Overlap Px``, so the JSON Schema alone cannot
        tell a title written for the form from one made of the name. The check reads the model, where a title that
        nobody wrote is None. A processor with several methods has a model for each, and each is checked.
        """
        catalog = EntryPointCatalog(pools=set(WorkerPool))
        unlabelled = [
            f'{spec.key}: {name}'
            for spec in catalog.specs()
            if isinstance(processor := catalog.get(spec.key), ModelProcessor)
            for model in processor.parameter_models()
            for name, field in model.model_fields.items()
            if not field.title or not field.description
        ]
        assert unlabelled == []

    def test_every_method_of_a_built_in_processor_has_a_title_of_its_own(self) -> None:
        """Verify the choice of a method in the form is labelled with the name of the method, not of the class.

        The title of a model is its class name unless it is set, and the form lists the methods of a processor by the
        titles of their models, so a title that is the name of the class would reach the reader.
        """
        catalog = EntryPointCatalog(pools=set(WorkerPool))
        untitled = [
            f'{spec.key}: {model.__name__}'
            for spec in catalog.specs()
            if isinstance(processor := catalog.get(spec.key), ModelProcessor)
            and len(models := processor.parameter_models()) > 1
            for model in models
            if model.model_config.get('title') is None
        ]
        assert untitled == []

    def test_specs_are_listed_by_key(self) -> None:
        """Verify the specs come ordered by key, whatever order the entry points were found in."""
        registered = [
            entry_point('recognition.fake', f'{FAKE_MODULE}:GpuProcessor'),
            entry_point('geometry.fake', f'{FAKE_MODULE}:FakeProcessor'),
        ]
        catalog = EntryPointCatalog(pools=set(WorkerPool), registered=registered)
        assert [spec.key for spec in catalog.specs()] == ['geometry.fake', 'recognition.fake']

    def test_processor_is_found_by_its_key(self) -> None:
        """Verify get returns the processor of the key, and an unknown key is a NotFoundError."""
        catalog = EntryPointCatalog(
            pools=set(WorkerPool), registered=[entry_point('geometry.fake', f'{FAKE_MODULE}:FakeProcessor')]
        )
        expect(catalog.get('geometry.fake').spec.key == 'geometry.fake')
        with pytest.raises(NotFoundError):
            catalog.get('geometry.missing')
        assert_expectations()

    @pytest.mark.parametrize(
        ('pools', 'expected'),
        [
            ({WorkerPool.CPU}, ['geometry.fake']),
            ({WorkerPool.GPU}, ['recognition.fake']),
            ({WorkerPool.LLM}, []),
        ],
        ids=['cpu', 'gpu', 'llm'],
    )
    def test_processors_of_pools_this_process_does_not_serve_are_left_out(
        self, pools: Collection[WorkerPool], expected: list[str]
    ) -> None:
        """Verify a worker of one pool offers the processors of its pool alone.

        :param pools: Pools the catalogue serves.
        :type pools: Collection[WorkerPool]
        :param expected: Keys the catalogue must list.
        :type expected: list[str]
        """
        registered = [
            entry_point('geometry.fake', f'{FAKE_MODULE}:FakeProcessor'),
            entry_point('recognition.fake', f'{FAKE_MODULE}:GpuProcessor'),
        ]
        catalog = EntryPointCatalog(pools=pools, registered=registered)
        assert [spec.key for spec in catalog.specs()] == expected

    def test_processor_of_another_package_whose_dependency_is_missing_is_left_out_with_a_warning(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Verify a plugin of another package that cannot be imported does not stop the application, and the log says so.

        :param caplog: Capture of the log records of the test.
        :type caplog: pytest.LogCaptureFixture
        """
        registered = [
            entry_point('geometry.needs-cv', 'tests.helpers.not_installed:Processor'),
            entry_point('geometry.fake', f'{FAKE_MODULE}:FakeProcessor'),
        ]
        with caplog.at_level(logging.WARNING):
            catalog = EntryPointCatalog(pools=set(WorkerPool), registered=registered)
        expect([spec.key for spec in catalog.specs()] == ['geometry.fake'])
        expect('geometry.needs-cv' in caplog.text)
        assert_expectations()

    def test_built_in_processor_that_cannot_be_imported_stops_the_catalogue(self) -> None:
        """Verify a built-in plugin that cannot be imported is an error, since the project's dependencies bring all it needs."""
        registered = [entry_point('geometry.broken', 'bookreviver.plugins.geometry.not_installed:Processor')]
        with pytest.raises(ImportError):
            EntryPointCatalog(pools=set(WorkerPool), registered=registered)

    def test_entry_point_of_something_that_is_no_processor_is_rejected(self) -> None:
        """Reject an entry point whose class is not a processor, since the catalogue could not run it as a step."""
        with pytest.raises(TypeError, match='which is no processor'):
            EntryPointCatalog(pools=set(WorkerPool), registered=[entry_point('geometry.dict', 'builtins:dict')])

    def test_every_loaded_processor_is_given_the_settings_of_the_application(self) -> None:
        """Verify the catalogue hands each processor it loads what the application says about the machine."""
        settings = ProcessorSettings(models_dir=Path('models'))
        catalog = EntryPointCatalog(
            pools=set(WorkerPool),
            registered=[entry_point('geometry.fake', f'{FAKE_MODULE}:FakeProcessor')],
            settings=settings,
        )
        assert catalog.get('geometry.fake').settings is settings

    def test_processor_registered_under_another_name_is_rejected(self) -> None:
        """Reject a registration whose name is not the key of its processor, since a recipe addresses it by the name."""
        with pytest.raises(ValueError, match='registers the processor'):
            EntryPointCatalog(
                pools=set(WorkerPool), registered=[entry_point('geometry.other', f'{FAKE_MODULE}:FakeProcessor')]
            )

    def test_two_processors_registered_under_one_key_are_rejected(self) -> None:
        """Reject a key two packages register, since a recipe could not tell their processors apart."""
        registered = [entry_point('geometry.fake', f'{FAKE_MODULE}:FakeProcessor')] * 2
        with pytest.raises(ValueError, match=re.escape('Two processors have the key geometry.fake')):
            EntryPointCatalog(pools=set(WorkerPool), registered=registered)
