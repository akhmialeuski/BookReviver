"""Tests for what every built-in plugin owes its contract, read through the entry points as the application reads them.

A plugin has one structure: a spec, a model of its parameters whose JSON Schema the spec carries, the half that
computes, and for a step that reads the whole book the half that reads it. The interface draws the settings of a step
from the spec alone, so what the spec says must be what the plugin does.
"""

from typing import TYPE_CHECKING

from bookreviver.core.plugins import ModelChooser
from bookreviver.domain.geometry import EditorKind
from bookreviver.domain.processors import ProcessorRole

if TYPE_CHECKING:
    from bookreviver.app.plugins import EntryPointCatalog
    from bookreviver.domain.metadata import MetadataMap

# The keys of the JSON Schema of the parameters that list the settings of a step, its methods and their models
PROPERTIES: str = 'properties'
METHODS: str = 'oneOf'
REFERENCE: str = '$ref'
MODELS: str = '$defs'
DEFAULT: str = 'default'
# The keys of the schema of a setting that mark the fixed name of a method and the note the form shows under the choice
CONST: str = 'const'
DESCRIPTION: str = 'description'


def _forms(schema: MetadataMap) -> list[MetadataMap]:
    """Give the settings the form of a step draws for each of its methods: those of the schema and those of the method.

    :param schema: The JSON Schema of the parameters of the step.
    :type schema: MetadataMap
    :returns: The schema of every setting by its name, for each method of the step or for the step of no method.
    :rtype: list[MetadataMap]
    """
    models = schema.get(MODELS, {})
    methods = [models[method[REFERENCE].rsplit('/', 1)[-1]] for method in schema.get(METHODS, ())]
    shared: MetadataMap = schema.get(PROPERTIES, {})
    return [{**shared, **method.get(PROPERTIES, {})} for method in methods] or [shared]


def _settings(schema: MetadataMap) -> set[str]:
    """Give the settings the form of a step draws whatever its method.

    :param schema: The JSON Schema of the parameters of the step.
    :type schema: MetadataMap
    :returns: The name of every setting the form draws for each method of the step, or for the step of no method.
    :rtype: set[str]
    """
    forms = [set(form) for form in _forms(schema)]
    return set[str]().union(*forms).intersection(*forms)


class TestPluginContract:
    """Tests for the structure every installed plugin shares."""

    def test_a_plugin_declares_fields_of_the_book_exactly_when_it_reads_the_book(
        self, fx_processors: EntryPointCatalog
    ) -> None:
        """Verify the spec names settings left to the book for a plugin with a half that reads it, and for no other."""
        mismatched = [
            spec.key
            for spec in fx_processors.specs()
            if bool(spec.book_fields) != (fx_processors.get(spec.key).book_step is not None)
        ]
        assert mismatched == []

    def test_the_fields_of_the_book_are_settings_of_the_step(self, fx_processors: EntryPointCatalog) -> None:
        """Verify every setting a spec leaves to the book is one the form of the step draws, for every method it has."""
        unknown = {
            spec.key: sorted(set(spec.book_fields) - _settings(spec.parameters))
            for spec in fx_processors.specs()
            if set(spec.book_fields) - _settings(spec.parameters)
        }
        assert unknown == {}

    def test_a_plugin_names_the_parameter_of_its_model_exactly_when_it_lets_the_user_choose_one(
        self, fx_processors: EntryPointCatalog
    ) -> None:
        """Verify a spec names a setting of the step as its model for a plugin that lists and installs models, no other."""
        mismatched = [
            spec.key
            for spec in fx_processors.specs()
            if bool(spec.model_parameter) != isinstance(fx_processors.get(spec.key), ModelChooser)
            or (spec.model_parameter and spec.model_parameter not in _settings(spec.parameters))
        ]
        assert mismatched == []

    def test_the_form_knows_the_default_of_every_field_of_the_book(self, fx_processors: EntryPointCatalog) -> None:
        """Verify the schema of every method gives the default of each setting left to the book.

        The form takes the settings of a new step from the schema, and offers to reset a step whose settings differ.
        """
        unknown = {
            spec.key: sorted(
                {name for form in _forms(spec.parameters) for name in spec.book_fields if DEFAULT not in form[name]}
            )
            for spec in fx_processors.specs()
            if spec.book_fields
        }
        assert {key: names for key, names in unknown.items() if names} == {}

    def test_a_field_of_the_book_is_left_to_the_book_while_it_is_zero(self, fx_processors: EntryPointCatalog) -> None:
        """Verify the half that reads the book takes the defaults of the step as leaving its fields to the book."""
        reading = [spec for spec in fx_processors.specs() if spec.book_fields]
        for spec in reading:
            processor = fx_processors.get(spec.key)
            defaults = processor.validate_params({})
            assert processor.book_step is not None
            assert processor.book_step.leaves_to_book(defaults)
            assert all(not defaults[name] for name in spec.book_fields)

    def test_the_key_of_a_plugin_starts_with_the_group_it_lies_in(self, fx_processors: EntryPointCatalog) -> None:
        """Verify a plugin lies in the package of the group its key names, so the layout and the keys agree."""
        misplaced = [
            spec.key
            for spec in fx_processors.specs()
            if type(fx_processors.get(spec.key)).__module__.split('.')[-2] != spec.key.split('.', maxsplit=1)[0]
        ]
        assert misplaced == []

    def test_every_base_role_is_filled_by_one_plugin(self, fx_processors: EntryPointCatalog) -> None:
        """Verify each role the application asks for by name has exactly one plugin, so the answer is never a choice."""
        roles = [spec.role for spec in fx_processors.specs() if spec.role is not ProcessorRole.STEP]
        assert sorted(roles) == sorted(set(roles))
        assert fx_processors.missing_base_roles() == []

    def test_a_plugin_that_finds_blocks_in_reading_order_is_edited_with_regions(
        self, fx_processors: EntryPointCatalog
    ) -> None:
        """Verify the blocks in reading order are drawn by the regions editor, the one editor that draws them."""
        ordered = [spec for spec in fx_processors.specs() if spec.reading_order]
        assert ordered
        assert all(spec.editor is EditorKind.REGIONS for spec in ordered)

    def test_a_plugin_with_paper_tools_is_edited_with_regions(self, fx_processors: EntryPointCatalog) -> None:
        """Verify the paper tools belong to the regions editor, the one editor that draws them.

        :param fx_processors: The plugins installed through the entry points.
        :type fx_processors: EntryPointCatalog
        """
        tooled = [spec for spec in fx_processors.specs() if spec.paper_tools]
        assert tooled
        assert all(spec.editor is EditorKind.REGIONS for spec in tooled)

    def test_every_method_of_a_step_has_a_note_of_its_own(self, fx_processors: EntryPointCatalog) -> None:
        """Verify each method of a step describes itself and no two alike, since the form shows that under the choice.

        :param fx_processors: The plugins installed through the entry points.
        :type fx_processors: EntryPointCatalog
        """
        notes = {
            spec.key: [
                field.get(DESCRIPTION, '')
                for form in _forms(spec.parameters)
                for field in form.values()
                if CONST in field
            ]
            for spec in fx_processors.specs()
            if METHODS in spec.parameters
        }

        assert notes
        assert {key: said for key, said in notes.items() if not all(said) or len(set(said)) < len(said)} == {}
