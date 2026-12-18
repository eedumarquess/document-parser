import { classifyDocumentText, foldForMatching, type ClassificationCandidate } from '../../src';

const candidate = (
  templateId: string,
  requiredAnchors: string[],
  optionalAnchors: string[] = [],
  minScore = 0
): ClassificationCandidate => ({
  templateId,
  templateName: templateId.toUpperCase(),
  templateVersion: 3,
  matchingRules: { requiredAnchors, optionalAnchors, minScore }
});

describe('foldForMatching', () => {
  it('lowercases, strips accents and collapses whitespace', () => {
    expect(foldForMatching('  FICHA   Clínica\n\tAção ')).toBe('ficha clinica acao');
  });
});

describe('classifyDocumentText', () => {
  const text = 'FICHA CLÍNICA\nPaciente: João\nCRM: 1234\nfebre: [marcado]';

  it('returns UNKNOWN when there are no published templates', () => {
    expect(classifyDocumentText({ text, candidates: [] })).toMatchObject({
      status: 'UNKNOWN',
      reason: 'NO_PUBLISHED_TEMPLATES'
    });
  });

  it('matches when all required anchors appear, ignoring case and accents', () => {
    const result = classifyDocumentText({ text, candidates: [candidate('clinic', ['ficha clinica'])] });
    expect(result.status).toBe('MATCHED');
    expect(result.match).toMatchObject({ templateId: 'clinic', templateName: 'CLINIC', templateVersion: 3, score: 1 });
    expect(result.match?.matchedAnchors).toEqual(['ficha clinica']);
  });

  it('a missing required anchor disqualifies the candidate', () => {
    const result = classifyDocumentText({ text, candidates: [candidate('rx', ['laudo radiologico'])] });
    expect(result).toMatchObject({ status: 'UNKNOWN', reason: 'NO_TEMPLATE_MATCHED' });
    expect(result.candidates[0]).toMatchObject({
      templateId: 'rx',
      eligible: false,
      missingRequiredAnchors: ['laudo radiologico']
    });
  });

  it('scores optional anchors and enforces minScore', () => {
    const passing = candidate('clinic', ['ficha clinica'], ['paciente', 'crm', 'convenio', 'leito'], 0.5);
    expect(classifyDocumentText({ text, candidates: [passing] }).match?.score).toBe(0.5);

    const failing = candidate('clinic', ['ficha clinica'], ['paciente', 'convenio', 'leito'], 0.5);
    expect(classifyDocumentText({ text, candidates: [failing] }).status).toBe('UNKNOWN');
  });

  it('picks the candidate with the highest score', () => {
    const result = classifyDocumentText({
      text,
      candidates: [
        candidate('generic', ['paciente'], ['convenio', 'crm']),
        candidate('clinic', ['ficha clinica'], ['paciente', 'crm'])
      ]
    });
    expect(result.match?.templateId).toBe('clinic');
    expect(result.candidates.map((c) => c.templateId)).toEqual(['clinic', 'generic']);
  });

  it('a tie between eligible templates is AMBIGUOUS', () => {
    const result = classifyDocumentText({
      text,
      candidates: [candidate('a', ['paciente']), candidate('b', ['crm'])]
    });
    expect(result).toMatchObject({ status: 'AMBIGUOUS', reason: 'TIED_TEMPLATES' });
    expect(result.match).toBeUndefined();
  });

  it('anchors must match whole words', () => {
    const result = classifyDocumentText({ text: 'Rx de torax', candidates: [candidate('a', ['rx de tora'])] });
    expect(result.status).toBe('UNKNOWN');
  });
});
