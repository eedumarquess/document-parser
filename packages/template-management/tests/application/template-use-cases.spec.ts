import { AuthorizationError, ConflictError, NotFoundError, Role, ValidationError, type AuditActor } from '@document-parser/shared-kernel';
import {
  ArchiveTemplateUseCase,
  ClassifyDocumentByTemplateUseCase,
  CreateTemplateUseCase,
  GetTemplateUseCase,
  InMemoryTemplateRepository,
  ListTemplatesUseCase,
  PublishTemplateVersionUseCase,
  SaveTemplateDraftUseCase,
  SimpleTemplateAuthorization,
  type TemplateAuditEvent,
  type TemplateManagementDependencies,
  type TemplateVersionDefinition
} from '../../src';

const OWNER: AuditActor = { actorId: 'owner-1', role: Role.OWNER };
const OPERATOR: AuditActor = { actorId: 'op-1', role: Role.OPERATOR };

const draft: TemplateVersionDefinition = {
  matchingRules: { requiredAnchors: ['ficha clinica'], optionalAnchors: ['paciente'], minScore: 0 },
  fields: [{ key: 'patient_name', label: 'Paciente', type: 'TEXT', required: true }],
  checkboxes: [{ key: 'fever', label: 'febre', required: false }]
};

const setup = () => {
  let tick = 0;
  let ids = 0;
  const audit: TemplateAuditEvent[] = [];
  const deps: TemplateManagementDependencies = {
    templates: new InMemoryTemplateRepository(),
    clock: { now: () => new Date(Date.UTC(2026, 11, 17, 10, 0, tick++)) },
    idGenerator: { next: (prefix: string) => `${prefix}-${++ids}` },
    authorization: new SimpleTemplateAuthorization(),
    audit: { record: async (event) => void audit.push(event) }
  };
  return {
    deps,
    audit,
    create: new CreateTemplateUseCase(deps),
    saveDraft: new SaveTemplateDraftUseCase(deps),
    publish: new PublishTemplateVersionUseCase(deps),
    archive: new ArchiveTemplateUseCase(deps),
    get: new GetTemplateUseCase(deps),
    list: new ListTemplatesUseCase(deps),
    classify: new ClassifyDocumentByTemplateUseCase(deps)
  };
};

describe('Template management use cases', () => {
  it('creates a template with an optional first draft and audits it', async () => {
    const { create, audit } = setup();
    const template = await create.execute({ name: 'Ficha clinica', draft }, OWNER, 'trace-1');
    expect(template).toMatchObject({ templateId: 'template-1', status: 'ACTIVE', revision: 1 });
    expect(template.versions).toHaveLength(1);
    expect(audit.map((e) => [e.eventType, e.templateId, e.actor.actorId, e.traceId])).toEqual([
      ['TEMPLATE_CREATED', 'template-1', 'owner-1', 'trace-1']
    ]);
  });

  it('rejects duplicate names ignoring case and accents', async () => {
    const { create } = setup();
    await create.execute({ name: 'Ficha Clínica' }, OWNER, 't');
    await expect(create.execute({ name: 'ficha clinica' }, OWNER, 't')).rejects.toBeInstanceOf(ConflictError);
  });

  it('only OWNER can write; OPERATOR can read', async () => {
    const { create, get, list } = setup();
    await expect(create.execute({ name: 'X' }, OPERATOR, 't')).rejects.toBeInstanceOf(AuthorizationError);
    const template = await create.execute({ name: 'X' }, OWNER, 't');
    await expect(get.execute({ templateId: template.templateId }, OPERATOR)).resolves.toMatchObject({ name: 'X' });
    await expect(list.execute({}, OPERATOR)).resolves.toHaveLength(1);
  });

  it('saves a draft, publishes it and bumps the revision each time', async () => {
    const { create, saveDraft, publish, audit } = setup();
    const created = await create.execute({ name: 'Ficha' }, OWNER, 't');
    const drafted = await saveDraft.execute({ templateId: created.templateId, definition: draft }, OWNER, 't');
    expect(drafted.revision).toBe(2);
    const published = await publish.execute({ templateId: created.templateId, version: 1 }, OWNER, 't');
    expect(published.revision).toBe(3);
    expect(published.versions[0].status).toBe('PUBLISHED');
    expect(audit.map((e) => e.eventType)).toEqual([
      'TEMPLATE_CREATED',
      'TEMPLATE_DRAFT_SAVED',
      'TEMPLATE_VERSION_PUBLISHED'
    ]);
    expect(audit[2].version).toBe(1);
  });

  it('missing templates are NOT_FOUND', async () => {
    const { get, saveDraft } = setup();
    await expect(get.execute({ templateId: 'nope' }, OWNER)).rejects.toBeInstanceOf(NotFoundError);
    await expect(saveDraft.execute({ templateId: 'nope', definition: draft }, OWNER, 't')).rejects.toBeInstanceOf(
      NotFoundError
    );
  });

  it('propagates domain validation errors', async () => {
    const { create, saveDraft } = setup();
    const created = await create.execute({ name: 'Ficha' }, OWNER, 't');
    await expect(
      saveDraft.execute(
        { templateId: created.templateId, definition: { ...draft, fields: [{ key: 'Bad Key', label: 'x', type: 'TEXT', required: false }] } },
        OWNER,
        't'
      )
    ).rejects.toBeInstanceOf(ValidationError);
  });

  it('lists templates filtered by status', async () => {
    const { create, archive, list } = setup();
    const a = await create.execute({ name: 'A' }, OWNER, 't');
    await create.execute({ name: 'B' }, OWNER, 't');
    await archive.execute({ templateId: a.templateId }, OWNER, 't');
    expect((await list.execute({ status: 'ACTIVE' }, OWNER)).map((t) => t.name)).toEqual(['B']);
    expect((await list.execute({ status: 'ARCHIVED' }, OWNER)).map((t) => t.name)).toEqual(['A']);
    expect(await list.execute({}, OWNER)).toHaveLength(2);
  });

  describe('ClassifyDocumentByTemplateUseCase', () => {
    it('returns UNKNOWN with no published templates', async () => {
      const { classify } = setup();
      const snapshot = await classify.execute({ text: 'Ficha clinica Paciente: Ana' });
      expect(snapshot).toMatchObject({ status: 'UNKNOWN', reason: 'NO_PUBLISHED_TEMPLATES', fields: [], checkboxes: [] });
      expect(snapshot.classifiedAt).toBe('2026-12-17T10:00:00.000Z');
    });

    it('classifies against published versions only and extracts values', async () => {
      const { create, publish, classify, saveDraft } = setup();
      const template = await create.execute({ name: 'Ficha', draft }, OWNER, 't');
      // draft only: not considered
      expect((await classify.execute({ text: 'FICHA CLINICA\nPaciente: Ana' })).status).toBe('UNKNOWN');

      await publish.execute({ templateId: template.templateId, version: 1 }, OWNER, 't');
      // a newer draft must not affect classification
      await saveDraft.execute(
        { templateId: template.templateId, definition: { ...draft, matchingRules: { ...draft.matchingRules, requiredAnchors: ['outro'] } } },
        OWNER,
        't'
      );

      const snapshot = await classify.execute({ text: 'FICHA CLINICA\nPaciente: Ana\nfebre: [marcado]' });
      expect(snapshot).toMatchObject({
        status: 'MATCHED',
        templateId: template.templateId,
        templateName: 'Ficha',
        templateVersion: 1,
        score: 1,
        missingRequired: []
      });
      expect(snapshot.fields[0]).toMatchObject({ key: 'patient_name', status: 'FOUND', value: 'Ana' });
      expect(snapshot.checkboxes[0]).toMatchObject({ key: 'fever', status: 'CHECKED' });
    });

    it('archived templates are not used', async () => {
      const { create, publish, archive, classify } = setup();
      const template = await create.execute({ name: 'Ficha', draft }, OWNER, 't');
      await publish.execute({ templateId: template.templateId, version: 1 }, OWNER, 't');
      await archive.execute({ templateId: template.templateId }, OWNER, 't');
      expect((await classify.execute({ text: 'FICHA CLINICA' })).reason).toBe('NO_PUBLISHED_TEMPLATES');
    });
  });
});
