"""Tests for the steps of Recognition on a page of the reference book, read with the trained data of Tesseract.

The cloud and the local reader are run with a model that answers in the process: a ``FunctionModel`` of pydantic-ai
in the place of the provider, and a client of Ollama that answers from memory, so nothing leaves the machine.
"""

import json
import re
from http import HTTPStatus
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast, override

import httpx
import pytest
from delayed_assert import assert_expectations, expect
from ollama import Client as OllamaClient
from ollama import ResponseError
from PIL import Image
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import ModelResponse, TextPart
from pydantic_ai.models.function import FunctionModel

from bookreviver.domain.errors import ConflictError, InvalidParametersError, NotFoundError
from bookreviver.domain.geometry import Point, Regions, Zone, ZoneMode
from bookreviver.domain.processors import ModelProvider, ModelState
from bookreviver.domain.recognition import CloudModel, LocalModel, TextLanguage
from bookreviver.domain.stages import ReviewReason
from bookreviver.domain.text import FULL_CONFIDENCE, NO_CONFIDENCE, PageText, WordDoubt
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.recognition.cloud import PROVIDER_RETRIES, CloudReading
from bookreviver.plugins.recognition.local import LocalReading
from bookreviver.plugins.recognition.tesseract import TesseractReading
from bookreviver.plugins.recognition.trained import files_of
from bookreviver.ports.processing import LOCAL_MODELS_URL, ProcessorSettings
from tests.harness.images.runner import run_on
from tests.harness.images.scans import SCANS_DIR
from tests.harness.models import MODELS_DIR, PRE_REFORM_MISSING, PRE_REFORM_MODEL

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path

    from ollama import Client
    from pydantic_ai.messages import ModelMessage
    from pydantic_ai.models import Model
    from pydantic_ai.models.function import AgentInfo
    from pydantic_ai.settings import ModelSettings

    from bookreviver.plugins.recognition.reading import TextReader

pytestmark = pytest.mark.skipif(not PRE_REFORM_MODEL.is_file(), reason=PRE_REFORM_MISSING)

CLEAN_PAGE: Path = SCANS_DIR / 'book_clean_page.jpg'
# A page photographed on the binding, whose curved lines Tesseract reads with much less confidence
SCAN_ON_BINDING: Path = SCANS_DIR / 'book_scan_on_binding.jpg'
# The size of the reference page, whose type is small enough that Tesseract reads it enlarged
PAGE_WIDTH: int = 634
PAGE_HEIGHT: int = 1000
# Words of the reference page in the spelling before 1918, which the trained data of that spelling reads
PRE_REFORM_WORDS: tuple[str, ...] = ('крупчатникъ', 'дѣлу')
# What the answering models write for every block, and the tokens the local one counts
ANSWER: str = 'Поздно явился, голубчикъ'
PROMPT_TOKENS: int = 120
ANSWER_TOKENS: int = 30
KEY: str = 'a key of a test'
# How many times larger a copy of the reference page is drawn, which puts its x-height above what Tesseract reads well,
# and the resolution of the reference scan
LARGE_TYPE: int = 3
SCAN_DPI: int = 150
WHITE: int = 255
# A name no language and no model has
UNKNOWN_NAME: str = 'no-such-model'
# The layers of a pull as Ollama streams them, by digest with the bytes done and in all, and the progress they make:
# the bytes in all grow as the second layer starts, and the bytes done never fall
PULLED_PARTS: tuple[tuple[str, int, int], ...] = (
    ('sha256:model', 1, 2),
    ('sha256:model', 2, 2),
    ('sha256:prompt', 1, 1),
)
PULL_PROGRESS: list[tuple[int, int]] = [(1, 2), (2, 2), (3, 3)]
# What a server that fails says
OUT_OF_MEMORY: str = 'model requires more system memory than is available'
TIMED_OUT: str = 'timed out'
QUOTA_SPENT: str = 'the quota of the key is spent'


def settings(**keys: str) -> ProcessorSettings:
    """Build the settings of a reader over the models directory of the tests.

    :param keys: The key of each provider by its value.
    :type keys: str
    :returns: The settings.
    :rtype: ProcessorSettings
    """
    return ProcessorSettings(
        models_dir=MODELS_DIR, provider_keys={ModelProvider(name): key for name, key in keys.items()}
    )


def configured[T: TextReader](reader: T, **keys: str) -> T:
    """Give a reader the settings of the tests.

    :param reader: The reader.
    :type reader: T
    :param keys: The key of each provider by its value.
    :type keys: str
    :returns: The reader, configured.
    :rtype: T
    """
    reader.configure(settings(**keys))
    return reader


def text_of(output_text: Path | None) -> PageText:
    """Read the text a step wrote.

    :param output_text: The file of the text of the output.
    :type output_text: Path | None
    :returns: The text.
    :rtype: PageText
    """
    assert output_text is not None
    return PageText.from_data(json.loads(output_text.read_text(encoding='utf-8')))


def answer(_messages: list[ModelMessage], _info: AgentInfo) -> ModelResponse:
    """Answer every block with the same line, as a provider would answer the request.

    :param _messages: The request.
    :type _messages: list[ModelMessage]
    :param _info: What pydantic-ai tells of the agent.
    :type _info: AgentInfo
    :returns: The answer.
    :rtype: ModelResponse
    """
    return ModelResponse(parts=[TextPart(content=ANSWER)])


class AnsweringCloud(CloudReading):
    """The cloud reader with a model that answers in the process in the place of the provider."""

    @override
    def _model(self, choice: CloudModel) -> Model:
        """Give the answering model whatever the parameters choose.

        :param choice: The model the parameters choose.
        :type choice: CloudModel
        :returns: The answering model.
        :rtype: Model
        """
        return FunctionModel(answer)


def refuse(_messages: list[ModelMessage], _info: AgentInfo) -> ModelResponse:
    """Refuse every block, as a provider whose quota is spent does.

    :param _messages: The request.
    :type _messages: list[ModelMessage]
    :param _info: What pydantic-ai tells of the agent.
    :type _info: AgentInfo
    :returns: Never.
    :rtype: ModelResponse
    :raises ModelHTTPError: Always.
    """
    raise ModelHTTPError(status_code=HTTPStatus.TOO_MANY_REQUESTS, model_name=CloudModel.GEMINI_FLASH, body=QUOTA_SPENT)


class RefusingCloud(CloudReading):
    """The cloud reader with a model that refuses every request in the place of the provider."""

    @override
    def _model(self, choice: CloudModel) -> Model:
        """Give the refusing model whatever the parameters choose.

        :param choice: The model the parameters choose.
        :type choice: CloudModel
        :returns: The refusing model.
        :rtype: Model
        """
        return FunctionModel(refuse)


class SettingsCloud(CloudReading):
    """The cloud reader with a model that answers in the process and keeps the settings each request was sent with.

    :ivar settings_seen: The settings of the model of every request.
    """

    def __init__(self) -> None:
        """Start with no request seen."""
        super().__init__()
        self.settings_seen: list[ModelSettings | None] = []

    @override
    def _model(self, choice: CloudModel) -> Model:
        """Give a model that keeps the settings of a request and answers it.

        :param choice: The model the parameters choose.
        :type choice: CloudModel
        :returns: The model.
        :rtype: Model
        """
        return FunctionModel(self._answer)

    def _answer(self, messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        """Keep the settings of the request and answer it.

        :param messages: The request.
        :type messages: list[ModelMessage]
        :param info: What pydantic-ai tells of the agent, with the settings of the model.
        :type info: AgentInfo
        :returns: The answer.
        :rtype: ModelResponse
        """
        self.settings_seen.append(info.model_settings)
        return answer(messages, info)


class MemoryOllama:
    """A client of Ollama that has pulled some models and answers every chat with the same line.

    :ivar pulled: The tags of the models it has.
    :ivar asked: The tags of the models it was asked to chat with.
    """

    def __init__(self, pulled: set[str], *, failing: Exception | None = None) -> None:
        """Keep the models it has.

        :param pulled: The tags of the models it has.
        :type pulled: set[str]
        :param failing: The error every request raises, or None for a server that works.
        :type failing: Exception | None
        """
        self.pulled = pulled
        self.asked: list[str] = []
        self._failing = failing

    def chat(
        self, *, model: str, messages: Sequence[Mapping[str, object]], options: Mapping[str, float]
    ) -> SimpleNamespace:
        """Answer a chat with a model it has.

        :param model: Tag of the model.
        :type model: str
        :param messages: The messages, one with the image of a block.
        :type messages: Sequence[Mapping[str, object]]
        :param options: Options of the run.
        :type options: Mapping[str, float]
        :returns: The answer and the tokens.
        :rtype: SimpleNamespace
        :raises ResponseError: If it has not got the model.
        :raises Exception: The error the server was made to fail with.
        """
        del messages, options
        self._check()
        if model not in self.pulled:
            raise ResponseError(model, HTTPStatus.NOT_FOUND)
        self.asked.append(model)
        return SimpleNamespace(
            message=SimpleNamespace(content=ANSWER), prompt_eval_count=PROMPT_TOKENS, eval_count=ANSWER_TOKENS
        )

    def list(self) -> SimpleNamespace:
        """List the models it has.

        :returns: The models.
        :rtype: SimpleNamespace
        :raises Exception: The error the server was made to fail with.
        """
        self._check()
        return SimpleNamespace(models=[SimpleNamespace(model=tag) for tag in sorted(self.pulled)])

    def pull(self, model: str, *, stream: bool) -> Iterator[SimpleNamespace]:
        """Pull a model of two layers, the first in two parts, as Ollama tells each layer by its digest.

        :param model: Tag of the model.
        :type model: str
        :param stream: Whether the progress is streamed, which it always is here.
        :type stream: bool
        :returns: The progress of each part, then the model is had.
        :rtype: Iterator[SimpleNamespace]
        :raises Exception: The error the server was made to fail with.
        """
        assert stream
        self._check()
        yield SimpleNamespace(digest=None, completed=None, total=None)
        for digest, completed, total in PULLED_PARTS:
            yield SimpleNamespace(digest=digest, completed=completed, total=total)
        self.pulled.add(model)

    def _check(self) -> None:
        """Refuse when the server was made to fail.

        :raises Exception: The error the server was made to fail with.
        """
        if self._failing is not None:
            raise self._failing


class MemoryLocal(LocalReading):
    """The local reader over a client of Ollama that answers from memory.

    :ivar server: The client.
    """

    def __init__(self, server: MemoryOllama) -> None:
        """Keep the client.

        :param server: The client.
        :type server: MemoryOllama
        """
        super().__init__()
        self.server = server

    @override
    def _client(self, seconds: float) -> Client:
        """Give the client that answers from memory.

        :param seconds: How long the server may take, which a client in memory never waits for.
        :type seconds: float
        :returns: The client.
        :rtype: Client
        """
        return cast('Client', self.server)


class TransportLocal(LocalReading):
    """The local reader over the real client of Ollama, whose every request fails in the transport with one error.

    :ivar failure: The error of the transport every request raises.
    """

    def __init__(self, failure: type[httpx.TransportError]) -> None:
        """Keep the error.

        :param failure: The error of the transport every request raises.
        :type failure: type[httpx.TransportError]
        """
        super().__init__()
        self.failure = failure

    @override
    def _client(self, seconds: float) -> Client:
        """Give the client of Ollama over a transport that fails every request.

        :param seconds: How long the server may take, which a failing transport never waits for.
        :type seconds: float
        :returns: The client.
        :rtype: Client
        """
        return OllamaClient(host=LOCAL_MODELS_URL, transport=httpx.MockTransport(self._fail))

    def _fail(self, request: httpx.Request) -> httpx.Response:
        """Fail a request as the transport does when the server is away or drops the connection.

        :param request: The request.
        :type request: httpx.Request
        :returns: Never.
        :rtype: httpx.Response
        :raises httpx.TransportError: Always.
        """
        raise self.failure(TIMED_OUT, request=request)


class TestTesseractReading:
    """Tests for TesseractReading.run."""

    def test_the_page_is_read_in_the_old_spelling_with_frames_on_the_page(self, tmp_path: Path) -> None:
        """Verify the lines keep the letters of the old spelling and frames inside the page, in reading order.

        :param tmp_path: Temporary directory of the test, the work directory of the step.
        :type tmp_path: Path
        """
        output = run_on(configured(TesseractReading()), CLEAN_PAGE, tmp_path)

        text = text_of(output.text)
        words = text.text.split()
        tops = [line.box.top for line in text.lines if line.block == text.lines[1].block]

        expect(output.image == CLEAN_PAGE)
        expect(all(word in words or f'{word}.' in words or f'{word},' in words for word in PRE_REFORM_WORDS))
        expect(all(line.box.left >= 0 and line.box.left + line.box.width <= PAGE_WIDTH for line in text.lines))
        expect(all(line.box.top >= 0 and line.box.top + line.box.height <= PAGE_HEIGHT for line in text.lines))
        expect(tops == sorted(tops))

        expect(output.data[VersionData.READ_LINES] == len(text.lines))
        expect(output.data[VersionData.LIKELY_WRONG_WORDS] == text.count(WordDoubt.LIKELY_WRONG))
        expect(output.data[VersionData.SOURCE_WIDTH_PX] == PAGE_WIDTH)
        assert_expectations()

    @pytest.mark.parametrize(
        ('scan', 'review'),
        [
            pytest.param(CLEAN_PAGE, None, id='clean'),
            pytest.param(SCAN_ON_BINDING, ReviewReason.LOW_CONFIDENCE, id='on-the-binding'),
        ],
    )
    def test_only_a_page_read_worse_than_usual_is_sent_to_review(
        self, scan: Path, review: ReviewReason | None, tmp_path: Path
    ) -> None:
        """Verify the share of likely wrong words that marks a page stands above what Tesseract gives a clean page.

        :param scan: The page read.
        :type scan: Path
        :param review: The review the page is expected to get.
        :type review: ReviewReason | None
        :param tmp_path: Temporary directory of the test, the work directory of the step.
        :type tmp_path: Path
        """
        output = run_on(configured(TesseractReading()), scan, tmp_path)

        assert output.review == review

    def test_a_language_is_ready_once_all_its_files_are_there(self, tmp_path: Path) -> None:
        """Verify every language is a model of the step, ready once its files lie in the models directory, else missing.

        The directory is the test's own, so the test does not hang on which files a run downloaded to the shared one.

        :param tmp_path: Temporary directory of the test, the models directory of the step.
        :type tmp_path: Path
        """
        for file in files_of(TextLanguage.PRE_REFORM_RUSSIAN):
            target = file.target(tmp_path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.touch()
        reader = TesseractReading()
        reader.configure(ProcessorSettings(models_dir=tmp_path))

        states = {model.name: model.state for model in reader.models()}

        expect(list(states) == [language.value for language in TextLanguage])
        expect(states.pop(TextLanguage.PRE_REFORM_RUSSIAN) is ModelState.READY)
        expect(set(states.values()) == {ModelState.MISSING})
        assert_expectations()

    def test_a_page_of_large_type_is_read_as_it_is_with_the_resolution_of_its_scan(self, tmp_path: Path) -> None:
        """Verify a page whose letters are large enough is read without enlarging, its frames in its own pixels.

        :param tmp_path: Temporary directory of the test, the work directory of the step.
        :type tmp_path: Path
        """
        large = tmp_path / 'large.png'
        with Image.open(CLEAN_PAGE) as page:
            page.resize((PAGE_WIDTH * LARGE_TYPE, PAGE_HEIGHT * LARGE_TYPE), Image.Resampling.LANCZOS).save(large)

        output = run_on(configured(TesseractReading()), large, tmp_path, facts={VersionData.DPI: SCAN_DPI * LARGE_TYPE})

        text = text_of(output.text)
        expect(bool(text.lines))
        expect(all(line.box.left + line.box.width <= PAGE_WIDTH * LARGE_TYPE for line in text.lines))
        expect(any(line.box.left + line.box.width > PAGE_WIDTH for line in text.lines))
        assert_expectations()

    def test_a_blank_page_has_no_lines_and_is_not_sent_to_review(self, tmp_path: Path) -> None:
        """Verify a page that holds no print gives an empty text.

        :param tmp_path: Temporary directory of the test, the work directory of the step.
        :type tmp_path: Path
        """
        blank = tmp_path / 'blank.png'
        Image.new('L', (PAGE_WIDTH, PAGE_HEIGHT), color=WHITE).save(blank)

        output = run_on(configured(TesseractReading()), blank, tmp_path)

        expect(text_of(output.text).lines == ())
        expect(output.data[VersionData.READ_LINES] == 0)
        expect(output.review is None)
        assert_expectations()

    def test_the_picture_zones_of_the_page_go_on_with_its_text(self, tmp_path: Path) -> None:
        """Verify the zones Layout recorded on the image read are kept, so Typesetting keeps the pictures whole.

        :param tmp_path: Temporary directory of the test, the work directory of the step.
        :type tmp_path: Path
        """
        blank = tmp_path / 'blank.png'
        Image.new('L', (PAGE_WIDTH, PAGE_HEIGHT), color=WHITE).save(blank)
        corners = ((10, 10), (60, 10), (60, 60), (10, 60))
        zones = Regions(zones=(Zone(mode=ZoneMode.ADD, points=tuple(Point(x=x, y=y) for x, y in corners)),)).to_data()

        output = run_on(configured(TesseractReading()), blank, tmp_path, facts={VersionData.PICTURE_REGIONS: zones})

        assert output.data[VersionData.PICTURE_REGIONS] == zones

    def test_the_language_is_the_model_and_is_checked_when_installed(self) -> None:
        """Verify the language of a step names its model, whose files on disk are checked one by one."""
        reader = configured(TesseractReading())
        progress: list[tuple[int, int]] = []

        chosen = reader.model_of({'language': TextLanguage.PRE_REFORM_RUSSIAN.value})
        reader.install_model(chosen, lambda done, total: progress.append((done, total)))

        expect(chosen == TextLanguage.PRE_REFORM_RUSSIAN.value)
        expect(progress[-1][0] == progress[-1][1] == len(progress))
        with pytest.raises(NotFoundError):
            reader.install_model(UNKNOWN_NAME, lambda _done, _total: None)
        assert_expectations()

    def test_a_limit_of_likely_wrong_words_above_the_limit_of_doubtful_ones_is_refused(self) -> None:
        """Verify the parameters refuse limits of doubt in the wrong order."""
        with pytest.raises(InvalidParametersError):
            TesseractReading().validate_params({'doubtful_below': NO_CONFIDENCE, 'wrong_below': FULL_CONFIDENCE})


class TestCloudReading:
    """Tests for CloudReading."""

    def test_the_words_of_the_model_stand_on_the_lines_of_tesseract(self, tmp_path: Path) -> None:
        """Verify the text is the text of the model, cut into the lines of Tesseract and judged by their agreement.

        :param tmp_path: Temporary directory of the test, the work directory of the step.
        :type tmp_path: Path
        """
        output = run_on(configured(AnsweringCloud(), google=KEY), CLEAN_PAGE, tmp_path)

        text = text_of(output.text)
        expect(text.text.split() == ANSWER.split() * len({line.block for line in text.lines}))
        expect({word.doubt for line in text.lines for word in line.words} != {WordDoubt.SURE})
        expect(output.data[VersionData.MODEL_TOKENS] > 0)
        assert_expectations()

    def test_every_request_asks_the_client_of_the_provider_to_retry_a_throttled_one(self, tmp_path: Path) -> None:
        """Verify the step sets the retries of the client, which the client of Google leaves at none by itself.

        :param tmp_path: Temporary directory of the test, the work directory of the step.
        :type tmp_path: Path
        """
        reader = configured(SettingsCloud(), google=KEY)

        run_on(reader, CLEAN_PAGE, tmp_path)

        assert reader.settings_seen
        assert {(seen or {}).get('max_retries') for seen in reader.settings_seen} == {PROVIDER_RETRIES}

    def test_a_provider_without_a_key_names_the_setting_to_fill_in(self, tmp_path: Path) -> None:
        """Verify a step refuses before it asks anything, with the setting of the key of the provider.

        :param tmp_path: Temporary directory of the test, the work directory of the step.
        :type tmp_path: Path
        """
        with pytest.raises(ConflictError, match='BOOKREVIVER_PROCESSING__PROVIDER_KEYS__GOOGLE'):
            run_on(configured(CloudReading()), CLEAN_PAGE, tmp_path)

    def test_a_model_is_ready_once_its_provider_has_a_key_and_is_never_installed(self) -> None:
        """Verify the models of the provider with a key are ready, the others need one, and none installs."""
        reader = configured(CloudReading(), anthropic=KEY)

        states = {model.name: model.state for model in reader.models()}

        expect(states[CloudModel.CLAUDE_OPUS] is ModelState.READY)
        expect(states[CloudModel.GEMINI_FLASH] is ModelState.NEEDS_KEY)
        with pytest.raises(ConflictError):
            reader.install_model(CloudModel.CLAUDE_OPUS, lambda _done, _total: None)
        with pytest.raises(NotFoundError):
            reader.install_model(UNKNOWN_NAME, lambda _done, _total: None)
        assert_expectations()

    def test_every_model_is_built_for_its_provider_with_its_key(self) -> None:
        """Verify each choice of the parameters is a model of pydantic-ai of its provider, by its name there."""
        reader = configured(CloudReading(), **{provider.value: KEY for provider in ModelProvider})

        built = {choice: reader._model(choice) for choice in CloudModel}

        expect(all(f'{model.system}:{model.model_name}' == choice.value for choice, model in built.items()))
        assert_expectations()

    def test_a_provider_that_refuses_the_request_fails_the_run_with_its_reason(self, tmp_path: Path) -> None:
        """Verify an error of the provider, such as a spent quota, fails the step with what the provider said.

        :param tmp_path: Temporary directory of the test, the work directory of the step.
        :type tmp_path: Path
        """
        with pytest.raises(ConflictError, match=QUOTA_SPENT):
            run_on(configured(RefusingCloud(), google=KEY), CLEAN_PAGE, tmp_path)


class TestLocalReading:
    """Tests for LocalReading."""

    def test_the_page_is_read_by_the_model_the_step_chose(self, tmp_path: Path) -> None:
        """Verify the server is asked for the chosen model and its tokens are counted.

        :param tmp_path: Temporary directory of the test, the work directory of the step.
        :type tmp_path: Path
        """
        server = MemoryOllama({LocalModel.GLM_OCR.value})
        reader = configured(MemoryLocal(server))

        output = run_on(reader, CLEAN_PAGE, tmp_path, {'model': LocalModel.GLM_OCR.value})

        blocks = len({line.block for line in text_of(output.text).lines})
        expect(set(server.asked) == {LocalModel.GLM_OCR.value})
        expect(output.data[VersionData.MODEL_TOKENS] == blocks * (PROMPT_TOKENS + ANSWER_TOKENS))
        assert_expectations()

    def test_a_model_the_server_has_not_got_is_refused_and_can_be_installed(self, tmp_path: Path) -> None:
        """Verify a missing model refuses the run, is listed as missing, and is ready once pulled.

        :param tmp_path: Temporary directory of the test, the work directory of the step.
        :type tmp_path: Path
        """
        server = MemoryOllama(set())
        reader = configured(MemoryLocal(server))
        progress: list[tuple[int, int]] = []

        with pytest.raises(ConflictError, match='not installed'):
            run_on(reader, CLEAN_PAGE, tmp_path)
        missing = {model.name: model.state for model in reader.models()}
        reader.install_model(LocalModel.DEEPSEEK_OCR, lambda done, total: progress.append((done, total)))
        ready = {model.name: model.state for model in reader.models()}

        expect(missing[LocalModel.DEEPSEEK_OCR] is ModelState.MISSING)
        expect(progress == PULL_PROGRESS)
        expect(ready[LocalModel.DEEPSEEK_OCR] is ModelState.READY)
        with pytest.raises(NotFoundError):
            reader.install_model(UNKNOWN_NAME, lambda _done, _total: None)
        assert_expectations()

    def test_a_model_the_server_cannot_run_is_refused_with_the_reason_of_the_server(self, tmp_path: Path) -> None:
        """Verify an error of the server other than a missing model is passed on, not taken for a missing model.

        :param tmp_path: Temporary directory of the test, the work directory of the step.
        :type tmp_path: Path
        """
        failing = ResponseError(OUT_OF_MEMORY, HTTPStatus.INTERNAL_SERVER_ERROR)
        reader = configured(MemoryLocal(MemoryOllama({LocalModel.DEEPSEEK_OCR.value}, failing=failing)))

        with pytest.raises(ConflictError, match=OUT_OF_MEMORY):
            run_on(reader, CLEAN_PAGE, tmp_path)
        with pytest.raises(ConflictError, match=f'could not install.*{OUT_OF_MEMORY}'):
            reader.install_model(LocalModel.GLM_OCR, lambda _done, _total: None)

    def test_a_server_that_takes_too_long_marks_every_model_and_fails_the_run(self, tmp_path: Path) -> None:
        """Verify a server that keeps the request past its time is told apart from a working one.

        :param tmp_path: Temporary directory of the test, the work directory of the step.
        :type tmp_path: Path
        """
        reader = configured(MemoryLocal(MemoryOllama(set(), failing=httpx.ReadTimeout(TIMED_OUT))))

        expect({model.state for model in reader.models()} == {ModelState.NO_SERVER})
        with pytest.raises(ConflictError, match=TIMED_OUT):
            run_on(reader, CLEAN_PAGE, tmp_path)
        assert_expectations()

    @pytest.mark.parametrize(
        'failure',
        [
            pytest.param(httpx.ConnectError, id='no-server'),
            pytest.param(httpx.RemoteProtocolError, id='connection-dropped'),
        ],
    )
    def test_the_real_client_failing_in_the_transport_marks_every_model_and_names_the_server(
        self, failure: type[httpx.TransportError], tmp_path: Path
    ) -> None:
        """Verify an error of the transport, which the client of Ollama passes on as it is, is told as a server away.

        :param failure: The error of the transport every request raises.
        :type failure: type[httpx.TransportError]
        :param tmp_path: Temporary directory of the test, the work directory of the step.
        :type tmp_path: Path
        """
        reader = configured(TransportLocal(failure))

        expect({model.state for model in reader.models()} == {ModelState.NO_SERVER})
        with pytest.raises(ConflictError, match=re.escape(LOCAL_MODELS_URL)):
            reader.install_model(LocalModel.DEEPSEEK_OCR, lambda _done, _total: None)
        with pytest.raises(ConflictError, match=re.escape(LOCAL_MODELS_URL)):
            run_on(reader, CLEAN_PAGE, tmp_path)
        assert_expectations()
