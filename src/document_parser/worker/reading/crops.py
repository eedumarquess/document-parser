"""Keeps the piece of the page behind each point that somebody has to check (ADR 0004).

The images show health data and cannot be masked: they only go to the storage, never to a log.
"""

import asyncio
import io
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from PIL import Image, ImageDraw

from ...infrastructure.images import open_gray_page
from ...kernel.constants import ArtifactType
from ...kernel.errors import error_message
from ...kernel.observability import LogRecord, Observability
from ...kernel.records import ArtifactReference, PointReading
from ...kernel.redaction import redact
from ...processing.ports import BinaryStorage, Clock
from ...templates.template import PointDefinition, Position, TemplateDefinition
from ..context import ProcessingContext
from ..extraction.model import PageExtraction
from .sheet import Sheet

_OPERATION = "point_crops"

# Around the point, as a share of the page: enough to see the label and the printed answers.
_SIDE_MARGIN = 0.15
_VERTICAL_MARGIN = 0.03
_OUTLINE = "#d32f2f"
_OUTLINE_GAP = 4  # pixels: a mark at the border of the point stays visible
_SEPARATOR = 12
_MAX_SIDE = 2400  # a photo can have several times that


@dataclass(frozen=True, slots=True)
class _Piece:
    page: int
    positions: tuple[Position, ...] = ()
    """Empty for the whole page."""


@dataclass(frozen=True, slots=True)
class _Crop:
    name: str
    """Points that need the same image share it."""
    pieces: tuple[_Piece, ...]


@dataclass(frozen=True, slots=True)
class PointCrops:
    storage: BinaryStorage
    clock: Clock
    observability: Observability

    async def keep(
        self,
        context: ProcessingContext,
        points: Sequence[PointReading],
        definition: TemplateDefinition,
        field_pages: Mapping[str, int],
        pages: Sequence[PageExtraction],
        sheets: Mapping[int, Sheet | None],
    ) -> tuple[list[PointReading], list[ArtifactReference]]:
        """The points, with the image of each doubt, and the images that were stored.

        field_pages has the page of each field found by its label, which has no position to show.
        The reading is worth more than its images. The first failure gives up on the ones left, because
        the storage is probably down.
        """
        images = {page.number: page.page.image for page in pages if page.page.image is not None}
        definitions = {point.key: point for point in definition.points}
        stored: dict[str, ArtifactReference] = {}
        artifact_ids: dict[str, str] = {}
        try:
            for point in points:
                if point.status == "CERTAIN":
                    continue
                if definitions[point.key].positions:
                    crop = _crop_of_point(definitions[point.key], images, sheets)
                else:
                    crop = _whole_pages([field_pages[point.key]] if point.key in field_pages else [], images)
                if crop is None:
                    continue
                if crop.name not in stored:
                    stored[crop.name] = await self._store(context, crop, images, sheets)
                artifact_ids[point.key] = stored[crop.name].artifact_id
        except Exception as error:
            await self._report(context, error)
        return (
            [point.evolve(crop_artifact_id=artifact_ids.get(point.key)) for point in points],
            list(stored.values()),
        )

    async def _store(
        self,
        context: ProcessingContext,
        crop: _Crop,
        images: Mapping[int, bytes],
        sheets: Mapping[int, Sheet | None],
    ) -> ArtifactReference:
        opened: dict[int, Sheet] = {}
        for piece in crop.pieces:
            opened[piece.page] = sheets.get(piece.page) or Sheet(await open_gray_page(images[piece.page]))
        content = await asyncio.to_thread(_draw, crop, opened)
        job_id = context.job.job_id
        reference = await self.storage.store_crop(job_id=job_id, name=crop.name, content=content)
        return ArtifactReference(
            artifact_id=f"artifact-crop-{job_id}-{crop.name}",
            artifact_type=ArtifactType.POINT_CROP,
            storage_bucket=reference.bucket,
            storage_object_key=reference.object_key,
            mime_type="image/png",
            page_number=crop.pieces[0].page,
        )

    async def _report(self, context: ProcessingContext, error: Exception) -> None:
        tags = context.tags(_OPERATION)
        await self.observability.metrics.increment(
            "worker.point_crops.failed", trace_id=context.trace_id, tags=tags
        )
        await self.observability.logging.log(
            LogRecord(
                level="warn",
                message="The images of the points to check were not all stored",
                context="PointCrops",
                trace_id=context.trace_id,
                data=redact({**tags, "errorMessage": error_message(error)}),
                recorded_at=self.clock.now(),
            )
        )


def _crop_of_point(
    point: PointDefinition,
    images: Mapping[int, bytes],
    sheets: Mapping[int, Sheet | None],
) -> _Crop | None:
    """All the options together. The whole page when it is not certain where they are."""
    numbers = sorted({position.page for _, position in point.positions} & images.keys())
    pieces = []
    for number in numbers:
        positions = tuple(position for _, position in point.positions if position.page == number)
        sheet = sheets.get(number)
        if sheet is None or any(sheet.corners(position) is None for position in positions):
            return _whole_pages(numbers, images)
        pieces.append(_Piece(number, positions))
    return _Crop(point.key, tuple(pieces)) if pieces else None


def _whole_pages(numbers: Sequence[int], images: Mapping[int, bytes]) -> _Crop | None:
    pieces = tuple(_Piece(number) for number in numbers if number in images)
    # The key of a point never has a hyphen, so the names do not clash.
    return _Crop("-".join(["page", *(str(piece.page) for piece in pieces)]), pieces) if pieces else None


def _draw(crop: _Crop, sheets: Mapping[int, Sheet]) -> bytes:
    pictures = [_draw_piece(piece, sheets[piece.page]) for piece in crop.pieces]
    result = pictures[0]
    if len(pictures) > 1:
        height = sum(picture.height for picture in pictures) + _SEPARATOR * (len(pictures) - 1)
        result = Image.new("RGB", (max(picture.width for picture in pictures), height), "black")
        top = 0
        for picture in pictures:
            result.paste(picture, (0, top))
            top += picture.height + _SEPARATOR
    output = io.BytesIO()
    result.save(output, "PNG")
    return output.getvalue()


def _draw_piece(piece: _Piece, sheet: Sheet) -> Image.Image:
    if not piece.positions:
        page = sheet.image.copy()
        page.thumbnail((_MAX_SIDE, _MAX_SIDE))
        return page
    boxes = [
        (min(across), min(down), max(across), max(down))
        for position in piece.positions
        if (corners := sheet.corners(position))
        for across, down in [tuple(zip(*corners, strict=True))]
    ]
    width, height = sheet.image.size
    lefts, tops, rights, bottoms = zip(*boxes, strict=True)
    left = max(0, round(min(lefts) - _SIDE_MARGIN * width))
    top = max(0, round(min(tops) - _VERTICAL_MARGIN * height))
    right = min(width, round(max(rights) + _SIDE_MARGIN * width))
    bottom = min(height, round(max(bottoms) + _VERTICAL_MARGIN * height))
    picture = sheet.image.crop((left, top, right, bottom)).convert("RGB")
    draw = ImageDraw.Draw(picture)
    for box in boxes:
        draw.rectangle(
            (
                box[0] - left - _OUTLINE_GAP,
                box[1] - top - _OUTLINE_GAP,
                box[2] - left + _OUTLINE_GAP,
                box[3] - top + _OUTLINE_GAP,
            ),
            outline=_OUTLINE,
        )
    picture.thumbnail((_MAX_SIDE, _MAX_SIDE))
    return picture
