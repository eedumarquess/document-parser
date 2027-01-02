"""Reads every document that has an answer key and compares point by point."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from ..kernel.errors import ValidationError
from ..worker.bootstrap import WorkerOptions
from .answer_key import Answers
from .comparison import ComparedPoint, Point, compare, unexpected_answer
from .reader import DocumentReader, Timing

_MIME_TYPES = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
}


@dataclass(slots=True)
class Measurement:
    points: list[ComparedPoint] = field(default_factory=list)
    timings: dict[str, Timing] = field(default_factory=dict)
    """Time of each document that was read."""
    problems: list[str] = field(default_factory=list)
    """What could not be compared, or looks like a mistake in the key or in the template."""
    unopened: int = 0


async def measure_folder(
    raw_definition: object,
    folder: Path,
    answer_key: Mapping[str, Answers],
    names: Mapping[str, str],
    options: WorkerOptions,
    on_document: Callable[[str], None],
    only_document: str | None = None,
    only_point: str | None = None,
) -> Measurement:
    """`names` links a key of the template to its name in the answer key, when they differ."""
    reader = await DocumentReader.create(raw_definition, options)
    points: list[Point] = [*reader.definition.fields, *reader.definition.questions]
    if unknown := set(names) - {point.key for point in points}:
        raise ValidationError(f"Não há no template: {', '.join(sorted(unknown))}")

    if only_point is not None:
        points = [point for point in points if point.key == only_point]
        if not points:
            raise ValidationError(f"Não há no template: {only_point}")

    result = Measurement()
    documents = find_documents(folder)
    if only_document is not None:
        if only_document not in documents or only_document not in answer_key:
            raise ValidationError(f"{only_document} precisa estar na pasta e no gabarito")
        documents = {only_document: documents[only_document]}
        answer_key = {only_document: answer_key[only_document]}
    result.problems += [f"{name}: sem gabarito, não foi lido" for name in documents if name not in answer_key]
    result.problems += [
        f"{name}: formato não aceito"
        if (folder / name).exists()
        else f"{name}: está no gabarito, mas não na pasta"
        for name in answer_key
        if name not in documents
    ]
    # Before reading anything: a mistake in the key stops the command, and reading takes minutes.
    answers = {
        name: {
            point.key: found[0]
            for point in points
            if (found := answer_key[name].find(names.get(point.key, point.key)))
        }
        for name in documents
        if name in answer_key
    }

    without_answer = {point.key: 0 for point in points}
    for name, known in answers.items():
        on_document(name)
        path = documents[name]
        document = await reader.read(name, _MIME_TYPES[path.suffix.lower()], path.read_bytes())
        if document.failure is not None:
            result.problems.append(f"{name}: {document.failure}")
        if not document.opened:
            result.unopened += 1
            continue
        result.timings[name] = document.timing
        for point in points:
            if point.key not in known:
                without_answer[point.key] += 1
                continue
            answer = known[point.key]
            result.points.append(compare(name, point, answer, document.points.get(point.key)))
            if mistake := unexpected_answer(point, answer):
                result.problems.append(f"{name}, {point.key}: {mistake}")
    result.problems += [
        f"{key}: sem gabarito em {count} de {len(result.timings)} documentos"
        for key, count in without_answer.items()
        if count
    ]
    return result


def find_documents(folder: Path) -> dict[str, Path]:
    return {
        path.name: path
        for path in sorted(folder.iterdir())
        if path.is_file() and path.suffix.lower() in _MIME_TYPES
    }
