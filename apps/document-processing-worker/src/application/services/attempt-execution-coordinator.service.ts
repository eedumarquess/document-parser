import { Inject, Injectable, Optional } from '@nestjs/common';
import { startPendingAttempt } from '@document-parser/document-processing-domain';
import {
  AttemptStatus,
  JobStatus,
  type ProcessingOutcome
} from '@document-parser/shared-kernel';
import type {
  BinaryStoragePort,
  ExtractionPipelinePort,
  JobAttemptRepositoryPort,
  ProcessingJobRepositoryPort,
  UnitOfWorkPort
} from '../../contracts/ports';
import { TOKENS } from '../../contracts/tokens';
import type {
  ProcessingExecutionContext,
  ProcessingMessageContext
} from './processing-execution-context';
import { TemplateClassificationStage } from './template-classification.stage';

export class DuplicateProcessingMessageIgnoredError extends Error {
  public constructor(
    public readonly metadata: {
      jobId: string;
      attemptId: string;
      documentId: string;
      jobStatus: JobStatus;
      attemptStatus: AttemptStatus;
    }
  ) {
    super('Processing message was ignored because the target job/attempt already advanced');
    this.name = 'DuplicateProcessingMessageIgnoredError';
  }
}

@Injectable()
export class AttemptExecutionCoordinator {
  public constructor(
    @Inject(TOKENS.STORAGE) private readonly storage: BinaryStoragePort,
    @Inject(TOKENS.JOB_REPOSITORY) private readonly jobs: ProcessingJobRepositoryPort,
    @Inject(TOKENS.ATTEMPT_REPOSITORY) private readonly attempts: JobAttemptRepositoryPort,
    @Inject(TOKENS.UNIT_OF_WORK) private readonly unitOfWork: UnitOfWorkPort,
    @Inject(TOKENS.EXTRACTION_PIPELINE) private readonly extraction: ExtractionPipelinePort,
    @Optional() private readonly templateClassification?: TemplateClassificationStage
  ) {}

  public async start(input: ProcessingMessageContext, now: Date): Promise<ProcessingMessageContext> {
    if (
      ![JobStatus.PUBLISH_PENDING, JobStatus.QUEUED].includes(input.job.status) ||
      ![AttemptStatus.PENDING, AttemptStatus.QUEUED].includes(input.attempt.status)
    ) {
      throw new DuplicateProcessingMessageIgnoredError({
        jobId: input.job.jobId,
        attemptId: input.attempt.attemptId,
        documentId: input.document.documentId,
        jobStatus: input.job.status,
        attemptStatus: input.attempt.status
      });
    }

    const started = startPendingAttempt({
      job: input.job,
      attempt: input.attempt,
      now
    });

    await this.unitOfWork.runInTransaction(async () => {
      const jobUpdated = await this.jobs.updateIfCurrentStatus({
        jobId: input.job.jobId,
        currentStatuses: [JobStatus.PUBLISH_PENDING, JobStatus.QUEUED],
        job: started.job
      });
      if (!jobUpdated) {
        throw new DuplicateProcessingMessageIgnoredError({
          jobId: input.job.jobId,
          attemptId: input.attempt.attemptId,
          documentId: input.document.documentId,
          jobStatus: input.job.status,
          attemptStatus: input.attempt.status
        });
      }

      const attemptUpdated = await this.attempts.updateIfCurrentStatus({
        attemptId: input.attempt.attemptId,
        currentStatuses: [AttemptStatus.PENDING, AttemptStatus.QUEUED],
        attempt: started.attempt
      });
      if (!attemptUpdated) {
        await this.jobs.save(input.job);
        throw new DuplicateProcessingMessageIgnoredError({
          jobId: input.job.jobId,
          attemptId: input.attempt.attemptId,
          documentId: input.document.documentId,
          jobStatus: input.job.status,
          attemptStatus: input.attempt.status
        });
      }
    });

    return {
      ...input,
      job: started.job,
      attempt: started.attempt
    };
  }

  public async execute(
    input: ProcessingMessageContext
  ): Promise<{ context: ProcessingExecutionContext; outcome: ProcessingOutcome }> {
    const original = await this.storage.read(input.document.storageReference);
    const context: ProcessingExecutionContext = {
      ...input,
      original
    };

    const extracted = await this.extraction.extract({
      actor: input.job.requestedBy,
      traceId: input.message.traceId,
      document: input.document,
      job: input.job,
      attempt: input.attempt,
      original
    });
    const outcome = this.templateClassification
      ? await this.templateClassification.apply(extracted, {
          jobId: input.job.jobId,
          attemptId: input.attempt.attemptId,
          documentId: input.document.documentId,
          traceId: input.message.traceId
        })
      : extracted;

    return { context, outcome };
  }
}
