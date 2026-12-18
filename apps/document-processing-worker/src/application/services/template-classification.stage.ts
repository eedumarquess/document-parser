import { Inject, Injectable } from '@nestjs/common';
import {
  ExtractionWarning,
  FatalFailureError,
  JobStatus,
  type ProcessingOutcome
} from '@document-parser/shared-kernel';
import type {
  MetricsPort,
  TemplateClassificationPort,
  TemplateClassificationRuntime
} from '../../contracts/ports';
import { TOKENS } from '../../contracts/tokens';
import { ProcessingOutcomePolicy } from '../../domain/policies/processing-outcome.policy';

export interface TemplateClassificationContext {
  jobId: string;
  attemptId: string;
  documentId: string;
  traceId: string;
}

/**
 * Classifica o texto extraido contra os templates publicados (ADR 0001).
 * - disabled: nao classifica e devolve o outcome original.
 * - optional: anexa o snapshot; UNKNOWN/AMBIGUOUS seguem como resultado normal.
 * - required: UNKNOWN/AMBIGUOUS viram FatalFailureError (FAILED + DLQ, replay reprocessa).
 * Campo obrigatorio ausente adiciona TEMPLATE_REQUIRED_FIELD_MISSING e o status e recalculado.
 */
@Injectable()
export class TemplateClassificationStage {
  public constructor(
    @Inject(TOKENS.TEMPLATE_CLASSIFICATION) private readonly classifier: TemplateClassificationPort,
    @Inject(TOKENS.TEMPLATE_CLASSIFICATION_RUNTIME) private readonly runtime: TemplateClassificationRuntime,
    private readonly outcomePolicy: ProcessingOutcomePolicy,
    @Inject(TOKENS.METRICS) private readonly metrics: MetricsPort
  ) {}

  public async apply(outcome: ProcessingOutcome, context: TemplateClassificationContext): Promise<ProcessingOutcome> {
    if (this.runtime.mode === 'disabled') {
      return outcome;
    }

    const templateMatch = await this.classifier.classify({ text: outcome.payload });
    await this.metrics.increment({
      name: 'worker.template_classification.completed',
      traceId: context.traceId,
      tags: { status: templateMatch.status }
    });

    if (this.runtime.mode === 'required' && templateMatch.status !== 'MATCHED') {
      throw new FatalFailureError('Document did not match any published template', {
        templateStatus: templateMatch.status,
        templateReason: templateMatch.reason,
        jobId: context.jobId,
        attemptId: context.attemptId,
        documentId: context.documentId
      });
    }

    const warnings =
      templateMatch.missingRequired.length > 0 &&
      !outcome.warnings.includes(ExtractionWarning.TEMPLATE_REQUIRED_FIELD_MISSING)
        ? [...outcome.warnings, ExtractionWarning.TEMPLATE_REQUIRED_FIELD_MISSING]
        : outcome.warnings;

    return {
      ...outcome,
      warnings,
      status:
        outcome.status === JobStatus.PARTIAL
          ? JobStatus.PARTIAL
          : this.outcomePolicy.decide({ payload: outcome.payload, warnings }),
      templateMatch
    };
  }
}
