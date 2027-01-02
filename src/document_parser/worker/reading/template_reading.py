"""Reads the points of interest of the chosen template and decides how the job ends."""

import asyncio
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, Protocol

from ...infrastructure.images import open_gray_page
from ...infrastructure.native_tools import RecognizedWord
from ...kernel.constants import DEFAULT_NORMALIZATION_VERSION, ExtractionWarning, JobStatus, PointReason
from ...kernel.errors import FatalFailureError
from ...kernel.observability import Observability
from ...kernel.records import PointReading, PointSummary, ProcessingOutcome, TemplateChoice
from ...templates.engines import AlignParams, AnchorDefinition
from ...templates.points import (
    PageText,
    answer_field,
    answer_question,
    read_labelled_fields,
    unread_point,
)
from ...templates.stages import PagePreparation
from ...templates.template import FieldDefinition, PointDefinition, TemplateDefinition
from ...templates.use_cases import ChosenTemplates
from ..context import ProcessingContext
from ..extraction.fallback import text_without_fallback
from ..extraction.heuristics import assess_quality, has_doubtful_words
from ..extraction.model import PageExtraction
from ..extraction.page_reader import PageReader, estimated_latency_ms, observed_stage, page_artifacts
from ..extraction.text import consolidate
from .alignment import Placement, find_placement
from .cleaning import clean_image, doubt_changed_answer, page_cleaner
from .crops import PointCrops
from .engine import PointImage, ReadingEngine
from .sheet import Sheet

_AROUND = 0.5  # of the height of the point: paper that the engines may look at besides it

type EngineTimer = Callable[[str, str, float], None]
"""Receives the key of the point, the engine that read it and how long it took, in milliseconds."""


def _ignore_time(key: str, engine: str, milliseconds: float) -> None:
    pass


class AlignmentRetryOcr(Protocol):
    """Reads the labels again, a different way, when the first pass did not find enough of them."""

    async def recognize(self, image: bytes) -> tuple[RecognizedWord, ...]: ...


@dataclass(frozen=True, slots=True)
class TemplateReading:
    pages: PageReader
    templates: ChosenTemplates
    engines: Mapping[str, ReadingEngine[Any]]
    observability: Observability
    on_engine_read: EngineTimer = _ignore_time
    crops: PointCrops | None = None
    """Without it, no image is kept."""
    retry_ocr: AlignmentRetryOcr | None = None
    """Without it, a page that does not align on the first OCR pass is not tried again."""

    async def read(
        self, choice: TemplateChoice, context: ProcessingContext, original: bytes
    ) -> ProcessingOutcome:
        chosen = await self.templates.load(choice)
        preparation = chosen.definition.preparation
        pages = await self.pages.read(
            context, original, dpi=preparation.dpi, clean=page_cleaner(preparation.clean_before_ocr)
        )
        texts = [text_without_fallback(page) for page in pages]
        details = {
            "jobId": context.job.job_id,
            "attemptId": context.attempt.attempt_id,
            **choice.to_document(),
        }
        async with observed_stage(self.observability, context, "page_alignment"):
            sheets = await open_sheets(chosen.definition, pages, self.retry_ocr)
        alignment = preparation.alignment
        if alignment is not None and not any(sheets.get(anchor.page) for anchor in alignment.anchors):
            raise FatalFailureError(
                "No page fits the chosen template: the document does not seem to be of this template", details
            )
        async with observed_stage(self.observability, context, "point_reading"):
            labelled = read_labelled_fields(_page_texts(pages, texts, sheets), chosen.definition)
            found = {point.key: point for point, _ in labelled}
            scanned = await _as_scanned(pages, sheets) if preparation.cleans else sheets
            points = []
            for point in chosen.definition.points:
                answer = found.get(point.key) or await self._answer(chosen.definition, point, sheets)
                if preparation.cleans and point.key not in found and answer.status == "CERTAIN":
                    answer = doubt_changed_answer(
                        point, answer, await self._answer(chosen.definition, point, scanned)
                    )
                points.append(answer)
        match = chosen.snapshot(points)
        summary = match.summary
        if summary is None or summary.unread == summary.total:
            raise FatalFailureError("No point of the template could be read", details)

        payload = consolidate(texts)
        # The warnings of the text are kept, but only the points decide the status.
        _, warnings = assess_quality(pages, [], payload)
        if match.missing_required:
            warnings.append(ExtractionWarning.TEMPLATE_REQUIRED_FIELD_MISSING.value)
        if (summary.total - summary.unread) * 2 < summary.total:
            warnings.append(ExtractionWarning.TEMPLATE_MOSTLY_UNREAD.value)
        artifacts = page_artifacts(context.job.job_id, pages)
        if self.crops is not None:
            async with observed_stage(self.observability, context, "point_crops"):
                points, crops = await self.crops.keep(
                    context,
                    points,
                    chosen.definition,
                    {point.key: page.number for point, page in labelled if page is not None},
                    pages,
                    scanned,
                )
            match = match.evolve(points=points)
            artifacts += crops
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

    async def _answer(
        self,
        definition: TemplateDefinition,
        point: PointDefinition,
        sheets: Mapping[int, Sheet | None],
    ) -> PointReading:
        crops: list[PointImage] = []
        for name, position in point.positions:
            if position.page not in sheets:
                return unread_point(point, PointReason.PAGE_MISSING)
            sheet = sheets[position.page]
            if sheet is None:
                return unread_point(point, PointReason.PAGE_NOT_ALIGNED)
            crop = sheet.crop(position, _AROUND)
            if crop is None:
                return unread_point(point, PointReason.OUTSIDE_PAGE)
            crops.append(PointImage(name, *crop, sheet.resolution))
        call = definition.engine_for(point)
        started = time.perf_counter()
        reading = await self.engines[call.engine].read(crops, call.params)
        self.on_engine_read(point.key, call.engine, (time.perf_counter() - started) * 1000)
        if isinstance(point, FieldDefinition):
            return answer_field(point, call.engine, reading)
        return answer_question(point, call.engine, reading)


async def open_sheets(
    definition: TemplateDefinition,
    pages: Sequence[PageExtraction],
    retry_ocr: AlignmentRetryOcr | None = None,
) -> dict[int, Sheet | None]:
    """Pages with something to look at. The ones that do not fit the template are None.

    Also used to draw the points, which have to be where they are read.
    """
    preparation = definition.preparation
    alignment = preparation.alignment
    positions: dict[int, list[tuple[float, float]]] = {}
    for question in definition.questions:
        for option in question.options:
            left, top, right, bottom = option.position.box
            center = ((left + right) / 2, (top + bottom) / 2)
            positions.setdefault(option.position.page, []).append(center)
    for field in definition.fields:
        for _, position in field.positions:
            left, top, right, bottom = position.box  # a field may be wide, and both ends have to fit
            ends = ((left, (top + bottom) / 2), (right, (top + bottom) / 2))
            positions.setdefault(position.page, []).extend(ends)
    anchored = set() if alignment is None else {anchor.page for anchor in alignment.anchors}
    return {
        page.number: await _open_sheet(page, preparation, positions.get(page.number, []), retry_ocr)
        for page in pages
        if page.number in anchored or (page.number in positions and page.page.image is not None)
    }


async def _open_sheet(
    page: PageExtraction,
    preparation: PagePreparation,
    positions: Sequence[tuple[float, float]],
    retry_ocr: AlignmentRetryOcr | None,
) -> Sheet | None:
    if page.image_read is None:
        return None
    image = await open_gray_page(page.image_read)
    alignment = preparation.alignment
    if alignment is None:
        return Sheet(image)
    anchors = [anchor for anchor in alignment.anchors if anchor.page == page.number]
    placement = await _find_placement(anchors, page.ocr.words or (), image.size, alignment, positions)
    if placement is None and retry_ocr is not None:
        retried_words = await retry_ocr.recognize(page.image_read)
        placement = await _find_placement(anchors, retried_words, image.size, alignment, positions)
    if placement is None:
        return None
    return Sheet(await clean_image(image, preparation.clean_after_ocr), placement)


async def _as_scanned(
    pages: Sequence[PageExtraction], sheets: Mapping[int, Sheet | None]
) -> dict[int, Sheet | None]:
    """The same places on the pages as they came. Who checks a doubt also has to see what was cleaned."""
    scanned = dict(sheets)
    for page in pages:
        sheet = sheets.get(page.number)
        if sheet is not None and page.page.image is not None:
            scanned[page.number] = replace(sheet, image=await open_gray_page(page.page.image))
    return scanned


async def _find_placement(
    anchors: Sequence[AnchorDefinition],
    words: Sequence[RecognizedWord],
    size: tuple[int, int],
    alignment: AlignParams,
    positions: Sequence[tuple[float, float]],
) -> Placement | None:
    return await asyncio.to_thread(find_placement, anchors, words, size, alignment.min_anchors, positions)


def _page_texts(
    pages: Sequence[PageExtraction], texts: Sequence[str], sheets: Mapping[int, Sheet | None]
) -> list[PageText]:
    return [
        PageText(
            page.number,
            text,
            page.ocr.confidence,
            has_doubtful_words(page),
            fits=page.number not in sheets or sheets[page.number] is not None,
        )
        for page, text in zip(pages, texts, strict=True)
    ]


def _engines_used(points: Sequence[PointReading]) -> str:
    """The OCR always runs, for the text of the document."""
    others = {point.engine for point in points if point.engine not in (None, "tesseract")}
    return "+".join(["OCR", *sorted(str(engine).upper() for engine in others)])


def _confidence(summary: PointSummary) -> float:
    """Share of the points that came out certain."""
    return round(summary.certain / summary.total, 2)
