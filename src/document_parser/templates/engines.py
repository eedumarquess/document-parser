"""Engines a template can ask for, with their parameters. The worker runs them."""

from dataclasses import dataclass, field
from typing import Literal

from ..kernel.constants import PointReason
from ..kernel.serialization import Record


class InkParams(Record):
    threshold: float = 0.06
    """An option is marked when it has this much more ink than the emptiest option (share of its area)."""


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
