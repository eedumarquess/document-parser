import { HttpStatus, type INestApplication } from '@nestjs/common';
import { Test } from '@nestjs/testing';
import request from 'supertest';
import {
  DEFAULT_OUTPUT_VERSION,
  DEFAULT_PIPELINE_VERSION,
  JobStatus,
  Role,
  type TemplateMatchSnapshot
} from '@document-parser/shared-kernel';
import { InMemoryTemplateRepository } from '@document-parser/template-management';
import { FixedClock, IncrementalIdGenerator, buildActor } from '@document-parser/testkit';
import { OrchestratorApiModule } from '../../src/app.module';
import {
  InMemoryAuditRepository,
  InMemoryProcessingJobRepository,
  InMemoryProcessingResultRepository
} from '../../src/adapters/out/repositories/in-memory.repositories';
import { SimplePageCounterAdapter } from '../../src/adapters/out/storage/simple-page-counter.adapter';
import { configureOrchestratorHttpApp } from '../../src/http-app.config';

const draft = {
  matchingRules: { requiredAnchors: ['ficha clinica'], optionalAnchors: ['paciente'], minScore: 0 },
  fields: [
    { key: 'patient_name', label: 'Paciente', type: 'TEXT', required: true },
    { key: 'birth_date', label: 'Nascimento', type: 'DATE', required: false }
  ],
  checkboxes: [{ key: 'fever', label: 'Febre', required: false }]
};

describe('Templates e2e', () => {
  let app: INestApplication;
  let audit: InMemoryAuditRepository;
  let jobs: InMemoryProcessingJobRepository;
  let results: InMemoryProcessingResultRepository;
  let clock: FixedClock;

  beforeEach(async () => {
    clock = new FixedClock();
    audit = new InMemoryAuditRepository();
    jobs = new InMemoryProcessingJobRepository();
    results = new InMemoryProcessingResultRepository();
    const moduleRef = await Test.createTestingModule({
      imports: [
        OrchestratorApiModule.register({
          clock,
          idGenerator: new IncrementalIdGenerator(),
          pageCounter: new SimplePageCounterAdapter(),
          audit,
          jobs,
          results,
          templates: new InMemoryTemplateRepository()
        })
      ]
    }).compile();
    app = moduleRef.createNestApplication();
    configureOrchestratorHttpApp(app);
    await app.init();
  });

  afterEach(async () => {
    await app.close();
  });

  const server = () => app.getHttpServer() as Parameters<typeof request>[0];

  const createAndPublish = async () => {
    const created = await request(server()).post('/v1/templates').send({ name: 'Ficha clinica', draft });
    expect(created.status).toBe(HttpStatus.CREATED);
    const published = await request(server()).post(`/v1/templates/${created.body.templateId}/versions/1/publish`);
    expect(published.status).toBe(HttpStatus.OK);
    const body = published.body as { templateId: string };
    return { templateId: body.templateId };
  };

  it('runs the full lifecycle: create, publish, new draft, publish again and archive', async () => {
    const { templateId } = await createAndPublish();

    const draftResponse = await request(server())
      .put(`/v1/templates/${templateId}/draft`)
      .send({ ...draft, matchingRules: { ...draft.matchingRules, minScore: 0.5 } });
    expect(draftResponse.status).toBe(HttpStatus.OK);
    expect(draftResponse.body.versions.map((v: { version: number; status: string }) => [v.version, v.status])).toEqual([
      [1, 'PUBLISHED'],
      [2, 'DRAFT']
    ]);

    const republished = await request(server()).post(`/v1/templates/${templateId}/versions/2/publish`);
    expect(republished.body.versions.map((v: { status: string }) => v.status)).toEqual(['DEPRECATED', 'PUBLISHED']);

    const archived = await request(server()).post(`/v1/templates/${templateId}/archive`);
    expect(archived.status).toBe(HttpStatus.OK);
    expect(archived.body.status).toBe('ARCHIVED');

    const active = await request(server()).get('/v1/templates?status=ACTIVE');
    expect(active.body).toEqual([]);
    const all = await request(server()).get('/v1/templates').set('x-role', Role.OPERATOR);
    expect(all.status).toBe(HttpStatus.OK);
    expect(all.body).toHaveLength(1);

    expect((await audit.list()).map((event) => [event.eventType, event.aggregateType, event.aggregateId])).toEqual([
      ['TEMPLATE_CREATED', 'TEMPLATE', templateId],
      ['TEMPLATE_VERSION_PUBLISHED', 'TEMPLATE', templateId],
      ['TEMPLATE_DRAFT_SAVED', 'TEMPLATE', templateId],
      ['TEMPLATE_VERSION_PUBLISHED', 'TEMPLATE', templateId],
      ['TEMPLATE_ARCHIVED', 'TEMPLATE', templateId]
    ]);
  });

  it('classifies a text in dry-run against published templates', async () => {
    const { templateId } = await createAndPublish();

    const response = await request(server())
      .post('/v1/templates/classify')
      .set('x-role', Role.OPERATOR)
      .send({ text: 'FICHA CLÍNICA\nPaciente: Ana Souza\nNascimento: 04/01/2000\nFebre: [marcado]' });

    expect(response.status).toBe(HttpStatus.OK);
    expect(response.body).toMatchObject({
      status: 'MATCHED',
      templateId,
      templateVersion: 1,
      missingRequired: [],
      checkboxes: [expect.objectContaining({ key: 'fever', status: 'CHECKED' })]
    });
    expect(response.body.fields).toEqual(
      expect.arrayContaining([
        expect.objectContaining({ key: 'patient_name', value: 'Ana Souza' }),
        expect.objectContaining({ key: 'birth_date', value: '2000-01-04' })
      ])
    );
  });

  it('returns UNKNOWN when nothing is published and validates the classify body', async () => {
    const unknown = await request(server()).post('/v1/templates/classify').send({ text: 'qualquer coisa' });
    expect(unknown.body).toMatchObject({ status: 'UNKNOWN', reason: 'NO_PUBLISHED_TEMPLATES' });

    const missing = await request(server()).post('/v1/templates/classify').send({});
    expect(missing.status).toBe(HttpStatus.BAD_REQUEST);
    expect(missing.body.errorCode).toBe('VALIDATION_ERROR');
  });

  it('blocks OPERATOR from managing templates and rejects invalid x-role', async () => {
    const forbidden = await request(server())
      .post('/v1/templates')
      .set('x-role', Role.OPERATOR)
      .send({ name: 'Ficha', draft });
    expect(forbidden.status).toBe(HttpStatus.FORBIDDEN);

    const invalidRole = await request(server()).get('/v1/templates').set('x-role', 'ADMIN');
    expect(invalidRole.status).toBe(HttpStatus.BAD_REQUEST);
    expect(invalidRole.body.errorCode).toBe('VALIDATION_ERROR');
    expect(await audit.list()).toEqual([]);
  });

  it('maps validation, not found and conflict errors to the HTTP envelope', async () => {
    const invalid = await request(server())
      .post('/v1/templates')
      .send({ name: 'Ficha', draft: { ...draft, fields: [{ key: 'Bad Key', label: 'x', type: 'TEXT', required: true }] } });
    expect(invalid.status).toBe(HttpStatus.BAD_REQUEST);

    const notFound = await request(server()).get('/v1/templates/template-404');
    expect(notFound.status).toBe(HttpStatus.NOT_FOUND);
    expect(notFound.body.errorCode).toBe('NOT_FOUND');

    await createAndPublish();
    const duplicate = await request(server()).post('/v1/templates').send({ name: 'FICHA CLÍNICA' });
    expect(duplicate.status).toBe(HttpStatus.CONFLICT);
    expect(duplicate.body.errorCode).toBe('CONFLICT');

    const badVersion = await request(server()).post('/v1/templates/template-1/versions/abc/publish');
    expect(badVersion.status).toBe(HttpStatus.BAD_REQUEST);

    const badStatus = await request(server()).get('/v1/templates?status=DELETED');
    expect(badStatus.status).toBe(HttpStatus.BAD_REQUEST);
  });

  it('exposes templateMatch in the processing result only when the worker classified it', async () => {
    const now = clock.now();
    const matched: TemplateMatchSnapshot = {
      status: 'MATCHED',
      templateId: 'template-1',
      templateVersion: 1,
      fields: [],
      checkboxes: [],
      missingRequired: [],
      classifiedAt: now.toISOString()
    };
    const cases: Array<[string, TemplateMatchSnapshot | undefined]> = [
      ['job-with-template', matched],
      ['job-without-template', undefined]
    ];
    for (const [jobId, templateMatch] of cases) {
      await jobs.save({
        jobId,
        documentId: 'doc-1',
        requestedMode: 'STANDARD',
        priority: 'NORMAL',
        queueName: 'document-processing.requested',
        status: JobStatus.COMPLETED,
        forceReprocess: false,
        reusedResult: false,
        pipelineVersion: DEFAULT_PIPELINE_VERSION,
        outputVersion: DEFAULT_OUTPUT_VERSION,
        acceptedAt: now,
        requestedBy: buildActor({ role: Role.OWNER }),
        warnings: [],
        ingestionTransitions: [],
        createdAt: now,
        updatedAt: now
      });
      await results.save({
        resultId: `result-${jobId}`,
        jobId,
        documentId: 'doc-1',
        compatibilityKey: `key-${jobId}`,
        status: JobStatus.COMPLETED,
        requestedMode: 'STANDARD',
        pipelineVersion: DEFAULT_PIPELINE_VERSION,
        outputVersion: DEFAULT_OUTPUT_VERSION,
        confidence: 0.9,
        warnings: [],
        payload: 'FICHA CLINICA',
        engineUsed: 'OCR',
        totalLatencyMs: 1,
        ...(templateMatch ? { templateMatch } : {}),
        createdAt: now,
        updatedAt: now,
        retentionUntil: now
      });
    }

    const withTemplate = await request(server()).get('/v1/parsing/jobs/job-with-template/result');
    expect(withTemplate.status).toBe(HttpStatus.OK);
    expect(withTemplate.body.templateMatch).toMatchObject({ status: 'MATCHED', templateId: 'template-1' });

    const withoutTemplate = await request(server()).get('/v1/parsing/jobs/job-without-template/result');
    expect(withoutTemplate.body).not.toHaveProperty('templateMatch');
  });

  it('documents the template routes in OpenAPI', async () => {
    const response = await request(server()).get('/docs-json');
    expect(response.body.paths).toEqual(
      expect.objectContaining({
        '/v1/templates': expect.any(Object),
        '/v1/templates/classify': expect.any(Object),
        '/v1/templates/{templateId}': expect.any(Object),
        '/v1/templates/{templateId}/draft': expect.any(Object),
        '/v1/templates/{templateId}/versions/{version}/publish': expect.any(Object),
        '/v1/templates/{templateId}/archive': expect.any(Object)
      })
    );
    expect(response.body.tags).toEqual(expect.arrayContaining([expect.objectContaining({ name: 'Templates' })]));
  });
});
