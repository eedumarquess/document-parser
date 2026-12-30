"""The measurement as text, for the terminal."""

from collections.abc import Callable, Mapping, Sequence

from .comparison import ComparedPoint, Outcome
from .measure import Measurement

_HEADER = ("certos", "em dúvida", "não lidos", "errados sem aviso", "tempo/doc")
_COLUMNS = (Outcome.RIGHT, Outcome.DOUBTFUL, Outcome.UNREAD, Outcome.WRONG_WITHOUT_WARNING)


def render(result: Measurement) -> str:
    documents = max(1, len(result.timings))
    engines, points = _average(result, documents)
    average = sum(timing.total for timing in result.timings.values()) / documents
    rendering = sum(timing.rendering for timing in result.timings.values()) / documents
    names = [*engines, *(point.key for point in result.points), *result.timings]
    width = max(len(name) for name in [*names, "Por documento"]) + 2

    def table(title: str, group: Callable[[ComparedPoint], str], times: Mapping[str, float]) -> list[str]:
        groups: dict[str, list[ComparedPoint]] = {}
        for point in result.points:
            groups.setdefault(group(point), []).append(point)
        for name in times:
            groups.setdefault(name, [])
        rows = [_row(name, _counts(items), times.get(name), width) for name, items in groups.items()]
        return ["", title, *rows]

    total = len(result.points)
    lines = [
        f"{len(result.timings)} documentos lidos, {total} pontos comparados",
        f"Em média, {_duration(average)} por documento, sendo {_duration(rendering)} para abrir as páginas",
        "",
        " " * width + "".join(f"{title:>{len(title) + 3}}" for title in _HEADER),
        _row("Total", _counts(result.points), average, width),
        *table("Por motor", lambda point: point.engine, engines),
        *table("Por ponto", lambda point: point.key, points),
        *table(
            "Por documento", lambda point: point.document, {k: t.total for k, t in result.timings.items()}
        ),
    ]
    wrong = [point for point in result.points if point.outcome is Outcome.WRONG_WITHOUT_WARNING]
    if wrong:
        lines += ["", "Errados sem aviso"]
        lines += [f"  {_describe(point)}" for point in wrong]
    if result.problems:
        lines += ["", "Atenção", *(f"  {problem}" for problem in result.problems)]
    return "\n".join(lines)


def _describe(point: ComparedPoint) -> str:
    warnings = f" ({', '.join(point.warnings)})" if point.warnings else ""
    return f"{point.document}, {point.key}: gabarito {point.answer}, lido {point.read}{warnings}"


def _average(result: Measurement, documents: int) -> tuple[dict[str, float], dict[str, float]]:
    """Time per document of each engine and of each point."""
    engines: dict[str, float] = {}
    points: dict[str, float] = {}
    for timing in result.timings.values():
        for total, spent in ((engines, timing.engines), (points, timing.points)):
            for name, milliseconds in spent.items():
                total[name] = total.get(name, 0) + milliseconds / documents
    return engines, points


def _counts(points: Sequence[ComparedPoint]) -> list[int]:
    outcomes = [point.outcome for point in points]
    return [outcomes.count(outcome) for outcome in _COLUMNS]


def _row(name: str, counts: Sequence[int], milliseconds: float | None, width: int) -> str:
    cells = [*(str(count) for count in counts), _duration(milliseconds)]
    label = name if name == "Total" else f"  {name}"
    return f"{label:<{width}}" + "".join(
        f"{cell:>{len(title) + 3}}" for cell, title in zip(cells, _HEADER, strict=True)
    )


def _duration(milliseconds: float | None) -> str:
    if milliseconds is None:
        return "-"
    if milliseconds < 1:
        return "<1 ms"
    return f"{milliseconds / 1000:.1f} s" if milliseconds >= 1000 else f"{milliseconds:.0f} ms"
