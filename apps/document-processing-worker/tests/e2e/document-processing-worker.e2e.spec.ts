import { Test } from '@nestjs/testing';
import { AttemptStatus, DEFAULT_OUTPUT_VERSION, DEFAULT_PIPELINE_VERSION, JobStatus, Role } from '@document-parser/shared-kernel';
import { FixedClock, IncrementalIdGenerator, InMemoryPublishedMessageBus, buildActor } from '@document-parser/testkit';
import {
  InMemoryTemplateRepository,
  createTemplate,
  publishTemplateVersion,
  saveDraftVersion
} from '@document-parser/template-management';
import { DocumentProcessingWorkerModule, type WorkerProviderOverrides } from '../../src/app.module';
import { ProcessingJobConsumer } from '../../src/adapters/in/queue/processing-job.consumer';
import {
  InMemoryAuditRepository,
  InMemoryDeadLetterRepository,
  InMemoryDocumentRepository,
  InMemoryJobAttemptRepository,
  InMemoryPageArtifactRepository,
  InMemoryProcessingJobRepository,
  InMemoryProcessingResultRepository
} from '../../src/adapters/out/repositories/in-memory.repositories';

class LocalBinaryStorage {
  private readonly objects = new Map<string, Buffer>();

  public async storeOriginal(input: {
    documentId: string;
    originalName: string;
    buffer: Buffer;
  }): Promise<{ bucket: string; objectKey: string }> {
    const objectKey = `original/${input.documentId}/${input.originalName}`;
    this.objects.set(objectKey, Buffer.from(input.buffer));
    return { bucket: 'documents', objectKey };
  }

  public async read(reference: { objectKey: string }): Promise<Buffer> {
    const stored = this.objects.get(reference.objectKey);
    if (stored === undefined) {
      throw new Error('missing binary');
    }
    return Buffer.from(stored);
  }
}

const runWorker = async (buffer: Buffer, extraOverrides: WorkerProviderOverrides = {}) => {
  const clock = new FixedClock();
  const idGenerator = new IncrementalIdGenerator();
  const storage = new LocalBinaryStorage();
  const documents = new InMemoryDocumentRepository();
  const jobs = new InMemoryProcessingJobRepository();
  const attempts = new InMemoryJobAttemptRepository();
  const results = new InMemoryProcessingResultRepository();
  const artifacts = new InMemoryPageArtifactRepository();
  const deadLetters = new InMemoryDeadLetterRepository();
  const audit = new InMemoryAuditRepository();
  const publisher = new InMemoryPublishedMessageBus();

  const storageReference = await storage.storeOriginal({
    documentId: 'doc-1',
    originalName: 'sample.txt',
    buffer
  });
  await documents.save({
    documentId: 'doc-1',
    hash: 'sha256:doc',
    originalFileName: 'sample.txt',
    mimeType: 'text/plain',
    fileSizeBytes: buffer.byteLength,
    pageCount: 1,
    sourceType: 'MULTIPART',
    storageReference,
    retentionUntil: new Date('2026-04-25T12:00:00.000Z'),
    createdAt: clock.now(),
    updatedAt: clock.now()
  });
  await jobs.save({
    jobId: 'job-1',
    documentId: 'doc-1',
    requestedMode: 'STANDARD',
    priority: 'NORMAL',
    queueName: 'document-processing.requested',
    status: JobStatus.QUEUED,
    forceReprocess: false,
    reusedResult: false,
    pipelineVersion: DEFAULT_PIPELINE_VERSION,
    outputVersion: DEFAULT_OUTPUT_VERSION,
    acceptedAt: clock.now(),
    queuedAt: clock.now(),
    requestedBy: buildActor({ role: Role.OWNER }),
    warnings: [],
    ingestionTransitions: [{ status: JobStatus.QUEUED, at: clock.now() }],
    createdAt: clock.now(),
    updatedAt: clock.now()
  });
  await attempts.save({
    attemptId: 'attempt-1',
    jobId: 'job-1',
    attemptNumber: 1,
    pipelineVersion: DEFAULT_PIPELINE_VERSION,
    status: AttemptStatus.QUEUED,
    fallbackUsed: false,
    createdAt: clock.now()
  });

  const moduleRef = await Test.createTestingModule({
    imports: [
      DocumentProcessingWorkerModule.register({
        clock,
        idGenerator,
        storage,
        documents,
        jobs,
        attempts,
        results,
        artifacts,
        deadLetters,
        audit,
        publisher,
        ...extraOverrides
      })
    ]
  }).compile();

  const consumer = moduleRef.get(ProcessingJobConsumer);
  const error = await consumer.handle({
    documentId: 'doc-1',
    jobId: 'job-1',
    attemptId: 'attempt-1',
    traceId: 'trace-worker-e2e-1',
    requestedMode: 'STANDARD',
    pipelineVersion: DEFAULT_PIPELINE_VERSION,
    publishedAt: clock.now().toISOString()
  }).then(
    () => undefined,
    (caught: unknown) => caught
  );

  return { results, artifacts, deadLetters, jobs, error };
};

describe('DocumentProcessingWorkerModule e2e', () => {
  it('processes a queued message inside the Nest application context', async () => {
    const { results, artifacts, error } = await runWorker(Buffer.from('worker flow'));

    expect(error).toBeUndefined();
    expect(await results.findByJobId('job-1')).toMatchObject({
      status: JobStatus.COMPLETED
    });
    expect((await results.findByJobId('job-1'))?.templateMatch).toBeUndefined();
    expect(await artifacts.listByJobId('job-1')).toHaveLength(2);
  });

  it('classifies the document against published templates when enabled', async () => {
    const now = new Date('2026-04-18T12:00:00.000Z');
    const templates = new InMemoryTemplateRepository();
    await templates.insert(
      publishTemplateVersion(
        saveDraftVersion(
          createTemplate({ templateId: 'template-recibo', name: 'Recibo', now }),
          {
            matchingRules: { requiredAnchors: ['recibo'], optionalAnchors: ['valor'], minScore: 0 },
            fields: [{ key: 'amount', label: 'Valor', type: 'NUMBER', required: true }],
            checkboxes: []
          },
          now
        ),
        1,
        now
      )
    );

    const { results } = await runWorker(Buffer.from('RECIBO\nValor: 1.234,56'), {
      templates,
      templateClassificationRuntime: { mode: 'required' }
    });

    expect(await results.findByJobId('job-1')).toMatchObject({
      status: JobStatus.COMPLETED,
      templateMatch: {
        status: 'MATCHED',
        templateId: 'template-recibo',
        templateVersion: 1,
        missingRequired: []
      }
    });
  });

  it('sends the job to DLQ when template classification is required and nothing matches', async () => {
    const { results, deadLetters, jobs, error } = await runWorker(Buffer.from('worker flow'), {
      templateClassificationRuntime: { mode: 'required' }
    });

    expect(error).toMatchObject({ name: 'FatalFailureError' });
    expect(await results.findByJobId('job-1')).toBeUndefined();
    expect(await jobs.findById('job-1')).toMatchObject({ status: JobStatus.FAILED });
    expect(await deadLetters.list()).toHaveLength(1);
  });
});
