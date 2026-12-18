import {
  FatalFailureError,
  JobStatus,
  type ProcessingOutcome,
  type TemplateMatchSnapshot
} from '@document-parser/shared-kernel';
import { TemplateClassificationStage } from '../../src/application/services/template-classification.stage';
import type { TemplateClassificationPort, TemplateClassificationMode } from '../../src/contracts/ports';
import { ProcessingOutcomePolicy } from '../../src/domain/policies/processing-outcome.policy';

const outcome = (overrides: Partial<ProcessingOutcome> = {}): ProcessingOutcome => ({
  status: JobStatus.COMPLETED,
  engineUsed: 'OCR',
  confidence: 0.95,
  warnings: [],
  payload: 'FICHA CLINICA Paciente: Ana',
  artifacts: [],
  fallbackUsed: false,
  totalLatencyMs: 10,
  ...overrides
});

const snapshot = (overrides: Partial<TemplateMatchSnapshot> = {}): TemplateMatchSnapshot => ({
  status: 'MATCHED',
  templateId: 'template-1',
  templateName: 'Ficha',
  templateVersion: 2,
  score: 1,
  fields: [],
  checkboxes: [],
  missingRequired: [],
  classifiedAt: '2026-12-17T10:00:00.000Z',
  ...overrides
});

const context = { jobId: 'job-1', attemptId: 'attempt-1', documentId: 'doc-1', traceId: 'trace-1' };

const setup = (mode: TemplateClassificationMode, result: TemplateMatchSnapshot = snapshot()) => {
  const calls: string[] = [];
  const classifier: TemplateClassificationPort = {
    classify: async ({ text }) => {
      calls.push(text);
      return result;
    }
  };
  const metrics: string[] = [];
  const stage = new TemplateClassificationStage(classifier, { mode }, new ProcessingOutcomePolicy(), {
    increment: async ({ name, tags }) => void metrics.push(`${name}:${tags?.status ?? ''}`),
    recordHistogram: async () => undefined
  });
  return { stage, calls, metrics };
};

describe('TemplateClassificationStage', () => {
  it('disabled mode leaves the outcome untouched and does not classify', async () => {
    const { stage, calls } = setup('disabled');
    const input = outcome();
    await expect(stage.apply(input, context)).resolves.toBe(input);
    expect(calls).toEqual([]);
  });

  it('optional mode attaches the snapshot classified from the payload', async () => {
    const { stage, calls, metrics } = setup('optional');
    const result = await stage.apply(outcome(), context);
    expect(calls).toEqual(['FICHA CLINICA Paciente: Ana']);
    expect(result.templateMatch).toMatchObject({ status: 'MATCHED', templateId: 'template-1', templateVersion: 2 });
    expect(result.status).toBe(JobStatus.COMPLETED);
    expect(metrics).toEqual(['worker.template_classification.completed:MATCHED']);
  });

  it('optional mode keeps UNKNOWN as a regular result', async () => {
    const { stage } = setup('optional', snapshot({ status: 'UNKNOWN', reason: 'NO_TEMPLATE_MATCHED', templateId: undefined }));
    const result = await stage.apply(outcome(), context);
    expect(result.templateMatch?.status).toBe('UNKNOWN');
    expect(result.status).toBe(JobStatus.COMPLETED);
  });

  it('required mode fails fatally when no template matches', async () => {
    const { stage } = setup('required', snapshot({ status: 'UNKNOWN', reason: 'NO_TEMPLATE_MATCHED' }));
    const error = await stage.apply(outcome(), context).catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(FatalFailureError);
    expect((error as FatalFailureError).metadata).toMatchObject({
      templateStatus: 'UNKNOWN',
      templateReason: 'NO_TEMPLATE_MATCHED',
      jobId: 'job-1',
      attemptId: 'attempt-1'
    });
  });

  it('required mode also fails on AMBIGUOUS', async () => {
    const { stage } = setup('required', snapshot({ status: 'AMBIGUOUS', reason: 'TIED_TEMPLATES' }));
    await expect(stage.apply(outcome(), context)).rejects.toBeInstanceOf(FatalFailureError);
  });

  it('missing required template fields add a warning and make the job PARTIAL', async () => {
    const { stage } = setup('required', snapshot({ missingRequired: ['patient_name'] }));
    const result = await stage.apply(outcome(), context);
    expect(result.warnings).toEqual(['TEMPLATE_REQUIRED_FIELD_MISSING']);
    expect(result.status).toBe(JobStatus.PARTIAL);
  });

  it('does not duplicate the warning', async () => {
    const { stage } = setup('optional', snapshot({ missingRequired: ['a'] }));
    const result = await stage.apply(outcome({ warnings: ['TEMPLATE_REQUIRED_FIELD_MISSING'] }), context);
    expect(result.warnings).toEqual(['TEMPLATE_REQUIRED_FIELD_MISSING']);
  });
});
