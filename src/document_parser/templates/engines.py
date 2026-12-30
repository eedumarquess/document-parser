"""Engines a template can ask for, with their parameters. The worker runs them."""

from dataclasses import dataclass, field
from typing import Literal

from ..kernel.constants import PointReason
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


class StageCall(Record):
    """Step of the reading, with its engine. The only one a template can configure today is align."""

    stage: Literal["align"] = "align"
    engine: Literal["anchor-alignment"] = "anchor-alignment"
    params: AlignParams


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
