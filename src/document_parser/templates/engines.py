"""Engines a template can ask for, with their parameters. The worker runs them."""

from dataclasses import dataclass, field
from typing import Annotated, Literal

from pydantic import Field

from ..kernel.constants import DEFAULT_PAGE_DPI, PointReason
from ..kernel.serialization import Record


class InkParams(Record):
    threshold: float = 0.12
    """An option is marked when this share of its inside has ink."""
    around: float = 0.25
    """How far outside the option a circle is looked for, as a share of its height. 0 does not look."""


class AnchorDefinition(Record):
    """Label printed on every copy of the form."""

    text: str
    page: int
    at: tuple[float, float]
    """Center of the text, from the left and from the top, as a fraction of the page."""


class AlignParams(Record):
    min_anchors: int = 5
    """How many labels have to agree for the page to fit."""
    anchors: list[AnchorDefinition]


class RenderParams(Record):
    dpi: int = DEFAULT_PAGE_DPI
    """Resolution of the pages of a PDF. An image already has its own."""


class CleanParams(Record):
    size: int = 3
    """Side of the median filter, in pixels: what is thinner than half of it disappears."""


class RenderStage(Record):
    stage: Literal["render"] = "render"
    engine: Literal["poppler"] = "poppler"
    params: RenderParams = RenderParams()


class CleanStage(Record):
    stage: Literal["clean"] = "clean"
    engine: Literal["median-filter"] = "median-filter"
    params: CleanParams = CleanParams()


class AlignStage(Record):
    stage: Literal["align"] = "align"
    engine: Literal["anchor-alignment"] = "anchor-alignment"
    params: AlignParams


class ReadStage(Record):
    """Each point says which engine reads it."""

    stage: Literal["read"] = "read"


class CheckStage(Record):
    """Decides the doubts, the status and the images to check. Nothing to configure."""

    stage: Literal["check"] = "check"


StageCall = Annotated[
    RenderStage | CleanStage | AlignStage | ReadStage | CheckStage, Field(discriminator="stage")
]
"""Step of the reading. What each one needs is in stages.py."""


class EngineCall(Record):
    """Which engine reads a point of interest, and how."""

    engine: Literal["ink"] = "ink"
    params: InkParams = InkParams()


@dataclass(frozen=True, slots=True)
class EngineReading:
    value: list[str]
    confidence: float
    warnings: list[PointReason] = field(default_factory=list)
    """Any warning means that the engine does not vouch for the value."""
