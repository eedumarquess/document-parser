"""The baseline: how each point came out the last time the owner approved the reading."""

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from ..kernel.errors import ValidationError
from .comparison import ComparedPoint, Outcome

type PointId = tuple[str, str]
"""Document and key of the point."""

LABELS = {
    Outcome.RIGHT: "certo",
    Outcome.DOUBTFUL: "em dúvida",
    Outcome.UNREAD: "não lido",
    Outcome.WRONG_WITHOUT_WARNING: "errado sem aviso",
}
_OUTCOMES = {label: outcome for outcome, label in LABELS.items()}


@dataclass(frozen=True, slots=True)
class Conditions:
    """What has to be equal for two measurements to be comparable. The code and the template may change."""

    tools: Mapping[str, str]
    answer_key: str
    documents: Mapping[str, str]
    """Hash of each document."""

    def differences(self, current: "Conditions", only: str | None) -> list[str]:
        """`only` is the single document that will be read, when it is not the whole folder."""
        found = [
            f"{name}: {self.tools.get(name, 'ausente')} na base, {current.tools.get(name, 'ausente')} aqui"
            for name in sorted(self.tools.keys() | current.tools.keys())
            if self.tools.get(name) != current.tools.get(name)
        ]
        if self.answer_key != current.answer_key:
            found.append("o gabarito mudou")
        names = [only] if only else sorted(self.documents.keys() | current.documents.keys())
        found += [
            f"{name}: arquivo diferente, novo ou ausente"
            for name in names
            if self.documents.get(name) != current.documents.get(name)
        ]
        return found


@dataclass(frozen=True, slots=True)
class Baseline:
    """Has no value read nor answer, because it is kept in a public repository."""

    conditions: Conditions
    outcomes: Mapping[PointId, Outcome]

    @property
    def accepted(self) -> set[str]:
        """Points that are wrong without warning and that the owner decided to live with."""
        return _wrong(self.outcomes)

    def to_document(self) -> dict[str, Any]:
        documents: dict[str, Any] = {
            name: {"hash": digest, "pontos": {}} for name, digest in sorted(self.conditions.documents.items())
        }
        for (document, key), outcome in self.outcomes.items():
            documents[document]["pontos"][key] = LABELS[outcome]
        return {
            "ferramentas": dict(self.conditions.tools),
            "gabarito": self.conditions.answer_key,
            "aceitos": sorted(self.accepted),
            "documentos": documents,
        }


def create_baseline(
    conditions: Conditions, points: Iterable[ComparedPoint], accepted: Collection[str]
) -> Baseline:
    """Every point wrong without warning has to be in `accepted`, as "document key"."""
    baseline = Baseline(conditions, outcomes_of(points))
    if refused := sorted(baseline.accepted - set(accepted)):
        raise ValidationError(
            f"A base não foi gravada, porque há errado sem aviso que ninguém aceitou: {', '.join(refused)}"
        )
    return baseline


def parse_baseline(raw: object) -> Baseline:
    try:
        baseline, accepted = _parse(raw)
    except (KeyError, TypeError, AttributeError) as error:
        raise ValidationError(f"A base não tem o formato esperado: {error}") from error
    if baseline.accepted != accepted:
        different = ", ".join(sorted(baseline.accepted ^ accepted))
        raise ValidationError(f"Na base, 'aceitos' não combina com os errados sem aviso: {different}")
    return baseline


def _parse(raw: Any) -> tuple[Baseline, set[str]]:
    documents = raw["documentos"]
    return Baseline(
        Conditions(
            tools=dict(raw["ferramentas"]),
            answer_key=raw["gabarito"],
            documents={name: document["hash"] for name, document in documents.items()},
        ),
        {
            (name, key): _OUTCOMES[label]
            for name, document in documents.items()
            for key, label in document["pontos"].items()
        },
    ), set(raw["aceitos"])


def outcomes_of(points: Iterable[ComparedPoint]) -> dict[PointId, Outcome]:
    return {(point.document, point.key): point.outcome for point in points}


def _wrong(outcomes: Mapping[PointId, Outcome]) -> set[str]:
    return {
        " ".join(point) for point, outcome in outcomes.items() if outcome is Outcome.WRONG_WITHOUT_WARNING
    }


@dataclass(slots=True)
class Changes:
    """What is different from the baseline, one line per point."""

    before: Mapping[PointId, Outcome]
    worse: list[str] = field(default_factory=list)
    """Any of these fails the measurement, no matter how many points got better."""
    better: list[str] = field(default_factory=list)
    other: list[str] = field(default_factory=list)


def find_changes(
    baseline: Baseline, points: Iterable[ComparedPoint], document: str | None, key: str | None
) -> Changes:
    """`document` and `key` are the only ones measured, when it was not everything."""
    after = outcomes_of(points)
    before = {
        point: outcome
        for point, outcome in baseline.outcomes.items()
        if document in (None, point[0]) and key in (None, point[1])
    }
    changes = Changes(before)
    for point in dict.fromkeys([*before, *after]):
        old, new = before.get(point), after.get(point)
        if old is new:
            continue
        group = (
            changes.worse
            if _is_worse(old, new)
            else changes.better
            if _is_better(old, new)
            else changes.other
        )
        group.append(f"{' '.join(point)}: {_label(old)} -> {_label(new)}")
    return changes


def _is_worse(old: Outcome | None, new: Outcome | None) -> bool:
    return old is Outcome.RIGHT or new is Outcome.WRONG_WITHOUT_WARNING


def _is_better(old: Outcome | None, new: Outcome | None) -> bool:
    if old is None or new is None:
        return False
    return (
        new is Outcome.RIGHT
        or old is Outcome.WRONG_WITHOUT_WARNING
        or (old is Outcome.UNREAD and new is Outcome.DOUBTFUL)
    )


def _label(outcome: Outcome | None) -> str:
    return "ausente" if outcome is None else LABELS[outcome]
