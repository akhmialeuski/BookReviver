"""Tests for the steps of Recognition on a page of the reference book, read with the trained data of Tesseract.

The cloud and the local reader are run with a model that answers in the process: a ``FunctionModel`` of pydantic-ai
in the place of the provider, and a client of Ollama that answers from memory, so nothing leaves the machine.
"""

import io
import json
import re
from http import HTTPStatus
from typing import TYPE_CHECKING, cast, override
from unittest.mock import Mock, patch

import httpx
import pytest
from delayed_assert import assert_expectations, expect
from ollama import Client as OllamaClient
from ollama import ResponseError
from PIL import Image, ImageFilter
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import ModelResponse, TextPart
from pydantic_ai.models.function import FunctionModel

from bookreviver.domain.errors import ConflictError, InvalidParametersError, NotFoundError
from bookreviver.domain.geometry import LayoutRegion, Point, Rect, Regions, Zone, ZoneMode
from bookreviver.domain.layout import BlockKind
from bookreviver.domain.processors import ModelProvider, ModelState
from bookreviver.domain.provider_keys import ProviderKeys
from bookreviver.domain.recognition import CloudModel, LocalModel, TextLanguage
from bookreviver.domain.stages import ReviewReason
from bookreviver.domain.text import FULL_CONFIDENCE, NO_CONFIDENCE, PageText, WordDoubt
from bookreviver.domain.versions import VersionData
from bookreviver.plugins.kit import cloud
from bookreviver.plugins.kit.cloud import PROVIDER_RETRIES
from bookreviver.plugins.recognition.blocks import ARTWORK_SHARE
from bookreviver.plugins.recognition.cloud import CloudReading
from bookreviver.plugins.recognition.local import LocalReading
from bookreviver.plugins.recognition.tesseract import TesseractReading
from bookreviver.plugins.recognition.trained import files_of
from bookreviver.ports.processing import LOCAL_MODELS_URL, ProcessorSettings
from tests.harness.images.runner import run_on
from tests.harness.images.scans import HEAD_NUMBER, PAGE_HEAD, PRINTED_NUMBER, SCANS_DIR
from tests.harness.models import MODELS_DIR, NUMBER_MISSING, NUMBER_MODEL, PRE_REFORM_MISSING, PRE_REFORM_MODEL
from tests.harness.ollama import ANSWER_TOKENS, PROMPT_TOKENS, PULL_PROGRESS, MemoryOllama

if TYPE_CHECKING:
    from pathlib import Path

    from ollama import Client
    from pydantic_ai.messages import ModelMessage
    from pydantic_ai.models import Model
    from pydantic_ai.models.function import AgentInfo
    from pydantic_ai.settings import ModelSettings

    from bookreviver.plugins.recognition.reading import ReadingParams, TextReader
    from bookreviver.plugins.recognition.vision import Transcript

pytestmark = pytest.mark.skipif(not PRE_REFORM_MODEL.is_file(), reason=PRE_REFORM_MISSING)

CLEAN_PAGE: Path = SCANS_DIR / 'book_clean_page.jpg'
# A page photographed on the binding, whose curved lines Tesseract reads with much less confidence
SCAN_ON_BINDING: Path = SCANS_DIR / 'book_scan_on_binding.jpg'
# The radius of a Gaussian blur that puts the reference page a little out of focus, where `orusd` is unsure of 22 percent
# of its words against 18 percent on the sharp scan
OUT_OF_FOCUS_BLUR: float = 0.9
# The size of the reference page, whose type is small enough that Tesseract reads it enlarged
PAGE_WIDTH: int = 634
PAGE_HEIGHT: int = 1000
# Words of the reference page in the spelling before 1918. The first two are read by the shapes of their letters
# alone, and the last two, whose yat is worn, only with the dictionary of the trained data.
PRE_REFORM_WORDS: tuple[str, ...] = ('крупчатникъ', 'дѣлу', 'вопросѣ', 'грѣха')
# What the answering models write for every block
ANSWER: str = 'Поздно явился, голубчикъ'
KEY: str = 'a key of a test'
# Where the cloud models build their providers, which a test watches
PROVIDER_TARGET: str = 'bookreviver.plugins.kit.cloud._provider'
# How many times larger a copy of the reference page is drawn, which puts its x-height above what Tesseract reads well,
# and the resolution of the reference scan
LARGE_TYPE: int = 3
SCAN_DPI: int = 150
WHITE: int = 255
# The blocks Layout gave the reference page: its lower half is text and its upper half a picture, so the step reads
# only the lower half, as one block
HALF_HEIGHT: int = PAGE_HEIGHT // 2
LAID_OUT: dict[str, object] = {
    VersionData.BLOCKS: [
        {
            LayoutRegion.KIND_KEY: BlockKind.PICTURE.value,
            LayoutRegion.RECT_KEY: Rect(left=0, top=0, width=PAGE_WIDTH, height=HALF_HEIGHT).to_data(),
        },
        {
            LayoutRegion.KIND_KEY: BlockKind.TEXT.value,
            LayoutRegion.RECT_KEY: Rect(left=0, top=HALF_HEIGHT, width=PAGE_WIDTH, height=HALF_HEIGHT).to_data(),
        },
    ]
}
# The resolution of the scanned head of a page and the first lines of its text, which the blocks Layout gives it frame
# beside its number. The first line of the text holds no number, so the number reader reads none in a frame round it.
HEAD_DPI: int = 200
HEAD_TEXT: Rect = Rect(left=170, top=125, width=880, height=205)
FIRST_LINE: Rect = Rect(left=170, top=130, width=880, height=36)
# A test that reads a page number needs the trained data the number reader reads with
needs_numbers = pytest.mark.skipif(not NUMBER_MODEL.is_file(), reason=NUMBER_MISSING)
# Where the readers of the tests find their trained data
SETTINGS: ProcessorSettings = ProcessorSettings(models_dir=MODELS_DIR)
# A name no language and no model has
UNKNOWN_NAME: str = 'no-such-model'
# What a server that fails says
OUT_OF_MEMORY: str = 'model requires more system memory than is available'
TIMED_OUT: str = 'timed out'
QUOTA_SPENT: str = 'the quota of the key is spent'


def laid_out_head(number: Rect) -> dict[str, object]:
    """Give the data of the head of the page with the blocks of Layout and the resolution of its scan.

    :param number: The frame of the page number.
    :type number: Rect
    :returns: The data.
    :rtype: dict[str, object]
    """
    blocks = ((BlockKind.PAGE_NUMBER, number), (BlockKind.TEXT, HEAD_TEXT))
    return {
        VersionData.DPI: HEAD_DPI,
        VersionData.BLOCKS: [
            {LayoutRegion.KIND_KEY: kind.value, LayoutRegion.RECT_KEY: rect.to_data()} for kind, rect in blocks
        ],
    }


def keys_of(*providers: ModelProvider) -> ProviderKeys:
    """Give each provider the key of the tests, as an account that saved them would.

    :param providers: The providers with a key.
    :type providers: ModelProvider
    :returns: The keys.
    :rtype: ProviderKeys
    """
    return ProviderKeys(by_provider=dict.fromkeys(providers, KEY))


def configured[T: TextReader](reader: T) -> T:
    """Give a reader the settings of the tests.

    :param reader: The reader.
    :type reader: T
    :returns: The reader, configured.
    :rtype: T
    """
    reader.configure(SETTINGS)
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
    """The cloud reader with a model that answers in the process in the place of the provider.

    :ivar keyed: The keys the step gave for every model it built.
    """

    def __init__(self) -> None:
        """Start with no model built."""
        super().__init__()
        self.keyed: list[ProviderKeys] = []

    @override
    def _model(self, choice: CloudModel, keys: ProviderKeys) -> Model:
        """Keep the keys and give the answering model whatever the parameters choose.

        :param choice: The model the parameters choose.
        :type choice: CloudModel
        :param keys: The keys of the providers the step was given.
        :type keys: ProviderKeys
        :returns: The answering model.
        :rtype: Model
        """
        self.keyed.append(keys)
        return FunctionModel(answer)


class RecordingCloud(AnsweringCloud):
    """The answering reader, which keeps the size of each block it was asked for.

    :ivar sizes: The width and the height of each block, in the order they were asked for.
    """

    def __init__(self) -> None:
        """Start with no block asked for."""
        super().__init__()
        self.sizes: list[tuple[int, int]] = []

    @override
    def transcribe(self, block: bytes, params: ReadingParams, keys: ProviderKeys) -> Transcript:
        """Keep the size of the block and answer as the model does.

        :param block: The block as a PNG image.
        :type block: bytes
        :param params: Parameters of the step.
        :type params: ReadingParams
        :param keys: The keys of the providers of the account that asked for the step.
        :type keys: ProviderKeys
        :returns: The answer of the model.
        :rtype: Transcript
        """
        with Image.open(io.BytesIO(block)) as image:
            self.sizes.append(image.size)
        return super().transcribe(block, params, keys)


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
    def _model(self, choice: CloudModel, keys: ProviderKeys) -> Model:
        """Give the refusing model whatever the parameters choose.

        :param choice: The model the parameters choose.
        :type choice: CloudModel
        :param keys: The keys of the providers, which the refusing model needs none of.
        :type keys: ProviderKeys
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
    def _model(self, choice: CloudModel, keys: ProviderKeys) -> Model:
        """Give a model that keeps the settings of a request and answers it.

        :param choice: The model the parameters choose.
        :type choice: CloudModel
        :param keys: The keys of the providers, which the model needs none of.
        :type keys: ProviderKeys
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

    def test_the_page_is_read_in_the_order_of_the_blocks_of_layout_without_the_text_of_its_pictures(
        self, tmp_path: Path
    ) -> None:
        """Verify the blocks of Layout set the order of the lines, drop the lines in a picture and go on with the page.

        The blocks go on with the page so a second step of the recipe reads by them too.

        :param tmp_path: Temporary directory of the test, the work directory of the step.
        :type tmp_path: Path
        """
        plain, laid_out = tmp_path / 'plain', tmp_path / 'laid out'
        plain.mkdir()
        laid_out.mkdir()
        read = text_of(run_on(configured(TesseractReading()), CLEAN_PAGE, plain).text)
        # The picture takes only the lines it holds nearly whole, so the line across its lower edge keeps its words
        lower = [line for line in read.lines if HALF_HEIGHT - line.box.top < ARTWORK_SHARE * line.box.height]

        output = run_on(configured(TesseractReading()), CLEAN_PAGE, laid_out, facts=LAID_OUT)

        text = text_of(output.text)
        expect(0 < len(lower) < len(read.lines))
        expect([line.text for line in text.lines] == [line.text for line in lower])
        expect({line.block for line in text.lines} == {0})
        expect(output.data[VersionData.BLOCKS] == LAID_OUT[VersionData.BLOCKS])
        assert_expectations()

    @needs_numbers
    def test_a_page_number_is_read_as_the_number_without_the_dashes_round_it(self, tmp_path: Path) -> None:
        """Verify a page number of Layout is one line of the number, framed by its block, with nothing else read there.

        :param tmp_path: Temporary directory of the test, the work directory of the step.
        :type tmp_path: Path
        """
        output = run_on(configured(TesseractReading()), PAGE_HEAD, tmp_path, facts=laid_out_head(HEAD_NUMBER))

        lines = text_of(output.text).lines
        expect([[word.text for word in line.words] for line in lines[:1]] == [[PRINTED_NUMBER]])
        expect(lines[0].box == HEAD_NUMBER)
        expect(0 < lines[0].words[0].confidence <= FULL_CONFIDENCE)
        expect([line for line in lines[1:] if line.box.top < HEAD_TEXT.top] == [])
        assert_expectations()

    @needs_numbers
    def test_a_page_number_read_as_no_number_is_left_out(self, tmp_path: Path) -> None:
        """Verify the lines of a page number the number reader reads nothing in give no text, the text below kept.

        :param tmp_path: Temporary directory of the test, the work directory of the step.
        :type tmp_path: Path
        """
        output = run_on(configured(TesseractReading()), PAGE_HEAD, tmp_path, facts=laid_out_head(FIRST_LINE))

        lines = text_of(output.text).lines
        expect(bool(lines))
        expect([line for line in lines if FIRST_LINE.shared_area(line.box) >= line.box.area / 2] == [])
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

    def test_a_scan_out_of_focus_is_sent_to_review(self, tmp_path: Path) -> None:
        """Verify the reference page a little out of focus is marked for a second look, though the sharp one is not.

        :param tmp_path: Temporary directory of the test, the work directory of the step.
        :type tmp_path: Path
        """
        blurred = tmp_path / CLEAN_PAGE.name
        with Image.open(CLEAN_PAGE) as page:
            page.filter(ImageFilter.GaussianBlur(OUT_OF_FOCUS_BLUR)).save(blurred)

        output = run_on(configured(TesseractReading()), blurred, tmp_path)

        assert output.review is ReviewReason.LOW_CONFIDENCE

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

        states = {model.name: model.state for model in reader.models(frozenset())}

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
        reader = configured(AnsweringCloud())

        output = run_on(reader, CLEAN_PAGE, tmp_path, keys=keys_of(ModelProvider.GOOGLE))

        text = text_of(output.text)
        expect(text.text.split() == ANSWER.split() * len({line.block for line in text.lines}))
        expect({word.doubt for line in text.lines for word in line.words} != {WordDoubt.SURE})
        expect(output.data[VersionData.MODEL_TOKENS] > 0)
        expect(bool(reader.keyed) and all(keys.key_of(ModelProvider.GOOGLE) == KEY for keys in reader.keyed))
        assert_expectations()

    def test_the_model_reads_each_block_of_layout_once(self, tmp_path: Path) -> None:
        """Verify the model is asked once, shown the frame Layout gave the block of text, and asked for nothing else.

        The block is the lower half of the page as wide as the page, which the hull of its lines is not.

        :param tmp_path: Temporary directory of the test, the work directory of the step.
        :type tmp_path: Path
        """
        reader = configured(RecordingCloud())

        output = run_on(reader, CLEAN_PAGE, tmp_path, facts=LAID_OUT, keys=keys_of(ModelProvider.GOOGLE))

        [(width, height)] = reader.sizes
        expect(text_of(output.text).text.split() == ANSWER.split())
        expect(width == PAGE_WIDTH)
        expect(height >= HALF_HEIGHT)
        assert_expectations()

    def test_every_request_asks_the_client_of_the_provider_to_retry_a_throttled_one(self, tmp_path: Path) -> None:
        """Verify the step sets the retries of the client, which the client of Google leaves at none by itself.

        :param tmp_path: Temporary directory of the test, the work directory of the step.
        :type tmp_path: Path
        """
        reader = configured(SettingsCloud())

        run_on(reader, CLEAN_PAGE, tmp_path, keys=keys_of(ModelProvider.GOOGLE))

        assert reader.settings_seen
        assert {(seen or {}).get('max_retries') for seen in reader.settings_seen} == {PROVIDER_RETRIES}

    def test_a_provider_without_a_key_points_to_the_settings_of_the_account(self, tmp_path: Path) -> None:
        """Verify a step refuses before it asks anything when the account saved no key of the provider.

        :param tmp_path: Temporary directory of the test, the work directory of the step.
        :type tmp_path: Path
        """
        with pytest.raises(
            ConflictError, match='key of Google Gemini under Provider keys in the settings of your account'
        ):
            run_on(configured(CloudReading()), CLEAN_PAGE, tmp_path, keys=keys_of(ModelProvider.ANTHROPIC))

    def test_a_model_is_ready_once_its_provider_has_a_key_and_is_never_installed(self) -> None:
        """Verify the models of the provider with a key are ready, the others need one, and none installs."""
        reader = configured(CloudReading())

        states = {model.name: model.state for model in reader.models(frozenset({ModelProvider.ANTHROPIC}))}

        expect(states[CloudModel.CLAUDE_OPUS] is ModelState.READY)
        expect(states[CloudModel.GEMINI_FLASH] is ModelState.NEEDS_KEY)
        with pytest.raises(ConflictError):
            reader.install_model(CloudModel.CLAUDE_OPUS, lambda _done, _total: None)
        with pytest.raises(NotFoundError):
            reader.install_model(UNKNOWN_NAME, lambda _done, _total: None)
        assert_expectations()

    @patch(PROVIDER_TARGET, wraps=cloud._provider)
    def test_every_model_is_built_for_its_provider_with_its_key(self, provider: Mock) -> None:
        """Verify each choice of the parameters is a model of its provider by its name there, built with its own key.

        :param provider: The builder of the providers, which builds them as it always does.
        :type provider: Mock
        """
        keys = ProviderKeys(by_provider={one: f'{KEY}-{one.value}' for one in ModelProvider})
        reader = configured(CloudReading())

        built = {choice: reader._model(choice, keys) for choice in CloudModel}

        expect(all(f'{model.system}:{model.model_name}' == choice.value for choice, model in built.items()))
        expect(
            [call.args[0] for call in provider.call_args_list] == [f'{KEY}-{one.provider.value}' for one in CloudModel]
        )
        assert_expectations()

    def test_a_provider_that_refuses_the_request_fails_the_run_with_its_reason(self, tmp_path: Path) -> None:
        """Verify an error of the provider, such as a spent quota, fails the step with what the provider said.

        :param tmp_path: Temporary directory of the test, the work directory of the step.
        :type tmp_path: Path
        """
        with pytest.raises(ConflictError, match=QUOTA_SPENT):
            run_on(configured(RefusingCloud()), CLEAN_PAGE, tmp_path, keys=keys_of(ModelProvider.GOOGLE))


class TestLocalReading:
    """Tests for LocalReading."""

    def test_the_page_is_read_by_the_model_the_step_chose(self, tmp_path: Path) -> None:
        """Verify the server is asked for the chosen model and its tokens are counted.

        :param tmp_path: Temporary directory of the test, the work directory of the step.
        :type tmp_path: Path
        """
        server = MemoryOllama({LocalModel.GLM_OCR.value}, answer=ANSWER)
        reader = configured(MemoryLocal(server))

        output = run_on(reader, CLEAN_PAGE, tmp_path, {'model': LocalModel.GLM_OCR.value})

        blocks = len({line.block for line in text_of(output.text).lines})
        expect(set(server.asked) == {LocalModel.GLM_OCR.value})
        expect(output.data[VersionData.MODEL_TOKENS] == blocks * (PROMPT_TOKENS + ANSWER_TOKENS))
        assert_expectations()

    @needs_numbers
    def test_a_page_number_is_not_sent_to_the_model(self, tmp_path: Path) -> None:
        """Verify the model reads only the text below a page number, whose line keeps the number as it was read.

        No model read the number, so its word is sure and the page waits for no one to check it.

        :param tmp_path: Temporary directory of the test, the work directory of the step.
        :type tmp_path: Path
        """
        server = MemoryOllama({LocalModel.DEEPSEEK_OCR.value}, answer=ANSWER)

        output = run_on(configured(MemoryLocal(server)), PAGE_HEAD, tmp_path, facts=laid_out_head(HEAD_NUMBER))

        lines = text_of(output.text).lines
        expect(len(server.asked) == 1)
        expect([(word.text, word.confidence) for word in lines[0].words] == [(PRINTED_NUMBER, FULL_CONFIDENCE)])
        expect([word.doubt for word in lines[0].words] == [WordDoubt.SURE])
        expect(text_of(output.text).text.split()[1:] == ANSWER.split())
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
        missing = {model.name: model.state for model in reader.models(frozenset())}
        reader.install_model(LocalModel.DEEPSEEK_OCR, lambda done, total: progress.append((done, total)))
        ready = {model.name: model.state for model in reader.models(frozenset())}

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

        expect({model.state for model in reader.models(frozenset())} == {ModelState.NO_SERVER})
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

        expect({model.state for model in reader.models(frozenset())} == {ModelState.NO_SERVER})
        with pytest.raises(ConflictError, match=re.escape(LOCAL_MODELS_URL)):
            reader.install_model(LocalModel.DEEPSEEK_OCR, lambda _done, _total: None)
        with pytest.raises(ConflictError, match=re.escape(LOCAL_MODELS_URL)):
            run_on(reader, CLEAN_PAGE, tmp_path)
        assert_expectations()
