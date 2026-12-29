"""Tests for the catalogue of plugins, which finds the processor of a role the application asks for."""

import re

import pytest
from delayed_assert import assert_expectations, expect

from bookreviver.core.plugins import ProcessorCatalog
from bookreviver.domain.errors import NotFoundError
from bookreviver.domain.processors import ProcessorRole
from bookreviver.plugins.pages.blank import BlankPage
from bookreviver.plugins.split.split_none import SplitNone
from tests.harness.fakes.processors import FakeContentProbe, FakeProcessor


class SecondFake(FakeProcessor):
    """A processor of another class under the key of FakeProcessor, as a second package could register it."""


class TestOfRole:
    """Tests for ProcessorCatalog.of_role."""

    def test_the_processor_that_declares_the_role_is_found(self) -> None:
        """Verify each role names the processor whose spec declares it, whatever its key is."""
        catalogue = ProcessorCatalog([FakeProcessor(), SplitNone(), FakeContentProbe([])])
        expect(catalogue.of_role(ProcessorRole.SCAN_COPY) == SplitNone.spec)
        expect(catalogue.of_role(ProcessorRole.CONTENT_PROBE) == FakeContentProbe.spec)
        expect(catalogue.of_role(ProcessorRole.STEP) == FakeProcessor.spec)
        assert_expectations()

    def test_a_role_no_processor_declares_is_not_found(self) -> None:
        """Verify a catalogue without a processor of the role refuses, as a machine without that plugin does."""
        with pytest.raises(NotFoundError):
            ProcessorCatalog([FakeProcessor()]).of_role(ProcessorRole.BLANK_LEAF)


class TestMissingBaseRoles:
    """Tests for ProcessorCatalog.missing_base_roles."""

    def test_a_catalogue_with_the_base_plugins_misses_nothing(self) -> None:
        """Verify the copy of a scan and the blank leaf are all the application cannot work without."""
        assert ProcessorCatalog([SplitNone(), BlankPage(), FakeProcessor()]).missing_base_roles() == []

    def test_a_base_plugin_that_is_not_installed_is_named(self) -> None:
        """Verify each base role no processor fills is listed, and the probe of the content is not one of them."""
        expect(ProcessorCatalog([SplitNone()]).missing_base_roles() == [ProcessorRole.BLANK_LEAF])
        expect(set(ProcessorCatalog([FakeProcessor()]).missing_base_roles()) == ProcessorRole.base())
        assert_expectations()


class TestCatalogue:
    """Tests for the processors a catalogue holds."""

    def test_a_processor_is_found_by_its_key(self) -> None:
        """Verify the catalogue returns the very processor it was given, and lists the specs by key."""
        fake = FakeProcessor()
        catalogue = ProcessorCatalog([fake, SplitNone()])

        expect(catalogue.get(FakeProcessor.spec.key) is fake)
        expect(catalogue.specs() == sorted([FakeProcessor.spec, SplitNone.spec], key=lambda spec: spec.key))
        assert_expectations()

    def test_a_key_the_catalogue_does_not_hold_is_not_found(self) -> None:
        """Verify a key of no processor of the catalogue is refused, as a plugin that is not installed is."""
        with pytest.raises(NotFoundError):
            ProcessorCatalog([SplitNone()]).get(FakeProcessor.spec.key)

    def test_two_processors_of_one_key_are_refused(self) -> None:
        """Verify the catalogue refuses a second processor under a key it holds, which a recipe could not tell apart."""
        with pytest.raises(ValueError, match=re.escape(FakeProcessor.spec.key)):
            ProcessorCatalog([FakeProcessor(), FakeProcessor()])

    def test_the_refusal_names_the_classes_of_both_processors(self) -> None:
        """Verify the error of a taken key names both classes, so the user finds the two packages that register it."""
        with pytest.raises(ValueError, match=re.escape(f'{FakeProcessor} and {SecondFake}')):
            ProcessorCatalog([FakeProcessor(), SecondFake()])
