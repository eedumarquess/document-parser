"""Reads the points of interest of the chosen template and decides how the job ends."""

import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from PIL import Image

from ...infrastructure.images import open_gray_page
from ...kernel.constants import DEFAULT_NORMALIZATION_VERSION, ExtractionWarning, JobStatus, PointReason
from ...kernel.errors import FatalFailureError
from ...kernel.observability import Observability
from ...kernel.records import PointReading, PointSummary, ProcessingOutcome, TemplateChoice
from ...templates.points import PageText, answer_question, read_labelled_fields, unread_question
from ...templates.template import Position, QuestionDefinition, TemplateDefinition
from ...templates.use_cases import ChosenTemplates
from ..context import ProcessingContext
from ..extraction.fallback import text_without_fallback
from ..extraction.heuristics import assess_quality, has_doubtful_words
from ..extraction.model import PageExtraction
from ..extraction.page_reader import PageReader, estimated_latency_ms, observed_stage, page_artifacts
from ..extraction.text import consolidate
from .engine import PointImage, ReadingEngine

type EngineTimer = Callable[[str, str, float], None]
"""Receives the key of the point, the engine that read it and how long it took, in milliseconds."""


def _ignore_time(key: str, engine: str, milliseconds: float) -> None:
    pass


@dataclass(frozen=True, slots=True)
class TemplateReading:
    pages: PageReader
    templates: ChosenTemplates
    engines: Mapping[str, ReadingEngine]
    observability: Observability
    on_engine_read: EngineTimer = _ignore_time

    async def read(
        self, choice: TemplateChoice, context: ProcessingContext, original: bytes
    ) -> ProcessingOutcome:
        chosen = await self.templates.load(choice)
        pages = await self.pages.read(context, original)
        texts = [text_without_fallback(page) for page in pages]
        async with observed_stage(self.observability, context, "point_reading"):
            points = [
                *read_labelled_fields(_page_texts(pages, texts), chosen.definition),
                *await self._answer_questions(chosen.definition, pages),
            ]
        match = chosen.snapshot(points)
        summary = match.summary
        if summary is None or summary.unread == summary.total:
            raise FatalFailureError(
                "No point of the template could be read",
                {
                    "jobId": context.job.job_id,
                    "attemptId": context.attempt.attempt_id,
                    **choice.to_document(),
                },
            )

        payload = consolidate(texts)
        # The warnings of the text are kept, but only the points decide the status.
        _, warnings = assess_quality(pages, [], payload)
        if match.missing_required:
            warnings.append(ExtractionWarning.TEMPLATE_REQUIRED_FIELD_MISSING.value)
        if (summary.total - summary.unread) * 2 < summary.total:
            warnings.append(ExtractionWarning.TEMPLATE_MOSTLY_UNREAD.value)
        artifacts = page_artifacts(context.job.job_id, pages)
        return ProcessingOutcome(
            status=JobStatus.COMPLETED if summary.certain == summary.total else JobStatus.PARTIAL,
            engine_used=_engines_used(points),
            confidence=_confidence(summary),
            warnings=warnings,
            payload=payload,
            artifacts=artifacts,
            fallback_used=False,
            normalization_version=DEFAULT_NORMALIZATION_VERSION,
            total_latency_ms=estimated_latency_ms(len(pages), 0, len(artifacts)),
            template_match=match,
        )

    async def _answer_questions(
        self, definition: TemplateDefinition, pages: Sequence[PageExtraction]
    ) -> list[PointReading]:
        wanted = {option.position.page for question in definition.questions for option in question.options}
        images = {
            page.number: await open_gray_page(page.page.image)
            for page in pages
            if page.number in wanted and page.page.image is not None
        }
        return [await self._answer(question, images) for question in definition.questions]

    async def _answer(self, question: QuestionDefinition, pages: Mapping[int, Image.Image]) -> PointReading:
        if any(option.position.page not in pages for option in question.options):
            return unread_question(question, PointReason.PAGE_MISSING)
        crops = [
            PointImage(option.value, _crop(pages[option.position.page], option.position))
            for option in question.options
        ]
        call = question.read[0]
        started = time.perf_counter()
        reading = await self.engines[call.engine].read(crops, call.params)
        self.on_engine_read(question.key, call.engine, (time.perf_counter() - started) * 1000)
        return answer_question(question, call.engine, reading)


def _page_texts(pages: Sequence[PageExtraction], texts: Sequence[str]) -> list[PageText]:
    return [
        PageText(text, page.ocr.confidence, has_doubtful_words(page))
        for page, text in zip(pages, texts, strict=True)
    ]


def _crop(page: Image.Image, position: Position) -> Image.Image:
    left, top, right, bottom = position.box
    x, y = round(left * page.width), round(top * page.height)
    return page.crop((x, y, max(x + 1, round(right * page.width)), max(y + 1, round(bottom * page.height))))


def _engines_used(points: Sequence[PointReading]) -> str:
    """The OCR always runs, for the text of the document."""
    others = {point.engine for point in points if point.engine not in (None, "tesseract")}
    return "+".join(["OCR", *sorted(str(engine).upper() for engine in others)])


def _confidence(summary: PointSummary) -> float:
    """Share of the points that came out certain."""
    return round(summary.certain / summary.total, 2)
