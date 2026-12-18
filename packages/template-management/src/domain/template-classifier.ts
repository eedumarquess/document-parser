import type { MatchingRules } from './template';
import { containsPhrase, foldForMatching } from './text-folding';

export type ClassificationCandidate = {
  templateId: string;
  templateName: string;
  templateVersion: number;
  matchingRules: MatchingRules;
};

export type CandidateEvaluation = {
  templateId: string;
  templateVersion: number;
  eligible: boolean;
  score: number;
  matchedAnchors: string[];
  missingRequiredAnchors: string[];
};

export type ClassificationResult = {
  status: 'MATCHED' | 'UNKNOWN' | 'AMBIGUOUS';
  reason?: 'NO_PUBLISHED_TEMPLATES' | 'NO_TEMPLATE_MATCHED' | 'TIED_TEMPLATES';
  match?: {
    templateId: string;
    templateName: string;
    templateVersion: number;
    score: number;
    matchedAnchors: string[];
  };
  /** Every candidate, best first: the audit trail of the decision. */
  candidates: CandidateEvaluation[];
};

const SCORE_EPSILON = 1e-9;

const evaluate = (foldedText: string, candidate: ClassificationCandidate): CandidateEvaluation => {
  const { requiredAnchors, optionalAnchors, minScore } = candidate.matchingRules;
  const missingRequiredAnchors = requiredAnchors.filter((anchor) => !containsPhrase(foldedText, anchor));
  const matchedOptional = optionalAnchors.filter((anchor) => containsPhrase(foldedText, anchor));
  const score = optionalAnchors.length === 0 ? 1 : matchedOptional.length / optionalAnchors.length;
  return {
    templateId: candidate.templateId,
    templateVersion: candidate.templateVersion,
    eligible: missingRequiredAnchors.length === 0 && score + SCORE_EPSILON >= minScore,
    score: Math.round(score * 10000) / 10000,
    matchedAnchors: [...requiredAnchors.filter((a) => !missingRequiredAnchors.includes(a)), ...matchedOptional],
    missingRequiredAnchors
  };
};

export const classifyDocumentText = (input: {
  text: string;
  candidates: ClassificationCandidate[];
}): ClassificationResult => {
  if (input.candidates.length === 0) {
    return { status: 'UNKNOWN', reason: 'NO_PUBLISHED_TEMPLATES', candidates: [] };
  }

  const foldedText = foldForMatching(input.text);
  const evaluations = input.candidates
    .map((candidate) => ({ candidate, evaluation: evaluate(foldedText, candidate) }))
    .sort(
      (a, b) =>
        Number(b.evaluation.eligible) - Number(a.evaluation.eligible) ||
        b.evaluation.score - a.evaluation.score ||
        a.candidate.templateId.localeCompare(b.candidate.templateId)
    );
  const candidates = evaluations.map((item) => item.evaluation);
  const eligible = evaluations.filter((item) => item.evaluation.eligible);

  if (eligible.length === 0) {
    return { status: 'UNKNOWN', reason: 'NO_TEMPLATE_MATCHED', candidates };
  }
  const [best, second] = eligible;
  if (second !== undefined && Math.abs(second.evaluation.score - best.evaluation.score) < SCORE_EPSILON) {
    return { status: 'AMBIGUOUS', reason: 'TIED_TEMPLATES', candidates };
  }
  return {
    status: 'MATCHED',
    match: {
      templateId: best.candidate.templateId,
      templateName: best.candidate.templateName,
      templateVersion: best.candidate.templateVersion,
      score: best.evaluation.score,
      matchedAnchors: best.evaluation.matchedAnchors
    },
    candidates
  };
};
