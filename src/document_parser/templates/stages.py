"""Stages of the reading: which ones a template can ask for, and which orders are possible (ADR 0004).

Each stage takes one thing and hands over another, so an order is only possible when every stage finds
what it needs.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ..kernel.errors import ValidationError
from .engines import (
    AlignParams,
    AlignStage,
    CheckStage,
    CleanParams,
    CleanStage,
    ReadStage,
    RenderParams,
    RenderStage,
    StageCall,
)

MAX_STAGES = 10
_DPI = (150, 300)  # below it nothing was measured, above it only the time grows
_CLEAN_SIZES = (3, 5)  # the filter needs a middle, so the side is odd


@dataclass(frozen=True, slots=True)
class _Flow:
    needs: str
    makes: str


_FLOWS: Mapping[str, _Flow] = {
    "render": _Flow("document", "pages"),
    "clean": _Flow("pages", "pages"),
    "align": _Flow("pages", "pages"),
    "read": _Flow("pages", "points"),
    "check": _Flow("points", "result"),
}
_REPEATABLE = ("clean",)
_ENGINES = {"render": "poppler", "clean": "median-filter", "align": "anchor-alignment"}


@dataclass(frozen=True, slots=True)
class PagePreparation:
    """What happens to the pages before the points are read."""

    dpi: int
    clean_before_ocr: tuple[CleanParams, ...]
    alignment: AlignParams | None
    clean_after_ocr: tuple[CleanParams, ...]

    @property
    def cleans(self) -> bool:
        return bool(self.clean_before_ocr or self.clean_after_ocr)


def prepare_pages(stages: Sequence[StageCall]) -> PagePreparation:
    """The OCR of the page runs when align needs the labels, or, without align, right before the reading."""
    dpi = next((stage.params.dpi for stage in stages if isinstance(stage, RenderStage)), RenderParams().dpi)
    alignment: AlignParams | None = None
    before: list[CleanParams] = []
    after: list[CleanParams] = []
    for stage in stages:
        if isinstance(stage, AlignStage):
            alignment = stage.params
        elif isinstance(stage, CleanStage):
            (before if alignment is None else after).append(stage.params)
    return PagePreparation(dpi, tuple(before), alignment, tuple(after))


def check_stage_call(stage: Mapping[str, Any], path: str) -> str:
    """Name of the stage, when it exists and asks for its engine and nothing else."""
    name = stage.get("stage")
    if not isinstance(name, str) or name not in _FLOWS:
        raise ValidationError(f"{path}.stage must be one of {', '.join(_FLOWS)}", {"field": f"{path}.stage"})
    engine = _ENGINES.get(name)
    accepted = ("stage",) if engine is None else ("stage", "engine", "params")
    if unknown := [key for key in stage if key not in accepted]:
        raise ValidationError(
            f"{path}.{unknown[0]} is not accepted by the {name} stage", {"field": f"{path}.{unknown[0]}"}
        )
    if stage.get("engine") != engine:
        raise ValidationError(f"{path}.engine must be {engine}", {"field": f"{path}.engine"})
    return name


def parse_simple_stage(name: str, raw_params: object, path: str) -> StageCall:
    """Every stage but align, which has the labels of the form."""
    if name == "render":
        dpi = _parse_whole_number(raw_params, path, "dpi", "poppler", RenderParams().dpi)
        if not _DPI[0] <= dpi <= _DPI[1]:
            raise ValidationError(
                f"{path}.dpi must be between {_DPI[0]} and {_DPI[1]}", {"field": f"{path}.dpi"}
            )
        return RenderStage(params=RenderParams(dpi=dpi))
    if name == "clean":
        size = _parse_whole_number(raw_params, path, "size", "median-filter", CleanParams().size)
        if size not in _CLEAN_SIZES:
            raise ValidationError(
                f"{path}.size must be {' or '.join(map(str, _CLEAN_SIZES))}", {"field": f"{path}.size"}
            )
        return CleanStage(params=CleanParams(size=size))
    return ReadStage() if name == "read" else CheckStage()


def _parse_whole_number(raw_params: object, path: str, name: str, engine: str, default: int) -> int:
    """The only parameter of the engine."""
    if raw_params is None:
        return default
    if not isinstance(raw_params, Mapping):
        raise ValidationError(f"{path} must be an object", {"field": path})
    if unknown := [key for key in raw_params if key != name]:
        raise ValidationError(
            f"{path}.{unknown[0]} is not a parameter of {engine}", {"field": f"{path}.{unknown[0]}"}
        )
    value: object = raw_params.get(name, default)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{path}.{name} must be a whole number", {"field": f"{path}.{name}"})
    return value


def assert_possible_order(names: Sequence[str]) -> None:
    for index, name in enumerate(names):
        if name in names[:index] and name not in _REPEATABLE:
            raise ValidationError(
                f"Stage '{name}': stages[{index}] repeats it, and it can only appear once",
                {"field": f"stages[{index}].stage"},
            )
    ready = "document"
    for index, name in _with_the_ones_left_out(names):
        flow = _FLOWS[name]
        if flow.needs != ready:
            raise ValidationError(
                f"Stage '{name}': stages[{index}] needs the {flow.needs}, but at that point there is only "
                f"the {ready}. First render, then clean and align in any order, then read, then check",
                {"field": f"stages[{index}].stage"},
            )
        ready = flow.makes


def _with_the_ones_left_out(names: Sequence[str]) -> list[tuple[int, str]]:
    """Nobody has to list render, read and check: they go to the only place where they fit.

    Without align there are no labels, and the positions are used as they are.
    """
    order = list(enumerate(names))
    if "render" not in names:
        order.insert(0, (-1, "render"))
    if "read" not in names:
        last = next((place for place, (_, name) in enumerate(order) if name == "check"), len(order))
        order.insert(last, (-1, "read"))
    return order
