"""Chooses the published template whose anchors best match the document text."""

import math
from dataclasses import dataclass, field
from typing import Literal

from .template import MatchingRules
from .text_folding import contains_phrase, fold_for_matching

_SCORE_EPSILON = 1e-9


@dataclass(frozen=True, slots=True)
class Candidate:
    template_id: str
    template_name: str
    template_version: int
    matching_rules: MatchingRules


@dataclass(frozen=True, slots=True)
class Evaluation:
    candidate: Candidate
    eligible: bool
    score: float
    matched_anchors: list[str]
    missing_required_anchors: list[str]


@dataclass(frozen=True, slots=True)
class Classification:
    status: Literal["MATCHED", "UNKNOWN", "AMBIGUOUS"]
    reason: Literal["NO_PUBLISHED_TEMPLATES", "NO_TEMPLATE_MATCHED", "TIED_TEMPLATES"] | None = None
    match: Evaluation | None = None
    evaluations: list[Evaluation] = field(default_factory=list)
    """Every candidate, best first: the audit trail of the decision."""


def _evaluate(folded_text: str, candidate: Candidate) -> Evaluation:
    rules = candidate.matching_rules
    matched_required = [anchor for anchor in rules.required_anchors if contains_phrase(folded_text, anchor)]
    missing = [anchor for anchor in rules.required_anchors if anchor not in matched_required]
    matched_optional = [anchor for anchor in rules.optional_anchors if contains_phrase(folded_text, anchor)]
    score = len(matched_optional) / len(rules.optional_anchors) if rules.optional_anchors else 1.0
    return Evaluation(
        candidate=candidate,
        eligible=not missing and score + _SCORE_EPSILON >= rules.min_score,
        score=math.floor(score * 10000 + 0.5) / 10000,
        matched_anchors=[*matched_required, *matched_optional],
        missing_required_anchors=missing,
    )


def classify_document_text(text: str, candidates: list[Candidate]) -> Classification:
    if not candidates:
        return Classification("UNKNOWN", "NO_PUBLISHED_TEMPLATES")

    folded_text = fold_for_matching(text)
    evaluations = sorted(
        (_evaluate(folded_text, candidate) for candidate in candidates),
        key=lambda item: (not item.eligible, -item.score, item.candidate.template_id),
    )
    eligible = [item for item in evaluations if item.eligible]
    if not eligible:
        return Classification("UNKNOWN", "NO_TEMPLATE_MATCHED", evaluations=evaluations)
    if len(eligible) > 1 and abs(eligible[1].score - eligible[0].score) < _SCORE_EPSILON:
        return Classification("AMBIGUOUS", "TIED_TEMPLATES", evaluations=evaluations)
    return Classification("MATCHED", match=eligible[0], evaluations=evaluations)
