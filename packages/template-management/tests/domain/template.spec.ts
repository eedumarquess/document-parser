import { ConflictError, ValidationError } from '@document-parser/shared-kernel';
import {
  archiveTemplate,
  createTemplate,
  getPublishedVersion,
  publishTemplateVersion,
  saveDraftVersion,
  type TemplateVersionDefinition
} from '../../src';

const T0 = new Date('2026-12-17T10:00:00.000Z');
const T1 = new Date('2026-12-17T11:00:00.000Z');
const T2 = new Date('2026-12-17T12:00:00.000Z');

const definition = (overrides: Partial<TemplateVersionDefinition> = {}): TemplateVersionDefinition => ({
  matchingRules: { requiredAnchors: ['Ficha Clinica'], optionalAnchors: ['Paciente', 'CRM'], minScore: 0.5 },
  fields: [{ key: 'patient_name', label: 'Paciente', type: 'TEXT', required: true }],
  checkboxes: [{ key: 'fever', label: 'febre', required: false }],
  ...overrides
});

const newTemplate = () =>
  createTemplate({ templateId: 'tpl-1', name: '  Ficha clinica  ', documentType: 'clinical-record', now: T0 });

describe('Template aggregate', () => {
  it('creates an active template without versions and trims the name', () => {
    const template = newTemplate();
    expect(template).toMatchObject({
      templateId: 'tpl-1',
      name: 'Ficha clinica',
      documentType: 'clinical-record',
      status: 'ACTIVE',
      versions: [],
      revision: 0,
      createdAt: T0,
      updatedAt: T0
    });
  });

  it.each(['', '   ', 'x'.repeat(121)])('rejects invalid names (%p)', (name) => {
    expect(() => createTemplate({ templateId: 'tpl', name, now: T0 })).toThrow(ValidationError);
  });

  it('creates the first draft as version 1', () => {
    const template = saveDraftVersion(newTemplate(), definition(), T1);
    expect(template.versions).toHaveLength(1);
    expect(template.versions[0]).toMatchObject({ version: 1, status: 'DRAFT', createdAt: T1, updatedAt: T1 });
    expect(template.updatedAt).toEqual(T1);
  });

  it('updates the existing draft instead of creating another one', () => {
    let template = saveDraftVersion(newTemplate(), definition(), T1);
    template = saveDraftVersion(template, definition({ checkboxes: [] }), T2);
    expect(template.versions).toHaveLength(1);
    expect(template.versions[0]).toMatchObject({ version: 1, status: 'DRAFT', checkboxes: [], createdAt: T1, updatedAt: T2 });
  });

  it('does not mutate the previous state', () => {
    const before = newTemplate();
    saveDraftVersion(before, definition(), T1);
    expect(before.versions).toEqual([]);
  });

  it('publishes a draft and exposes it as the published version', () => {
    let template = saveDraftVersion(newTemplate(), definition(), T1);
    template = publishTemplateVersion(template, 1, T2);
    expect(template.versions[0]).toMatchObject({ status: 'PUBLISHED', publishedAt: T2 });
    expect(getPublishedVersion(template)?.version).toBe(1);
  });

  it('deprecates the previously published version when a new one is published', () => {
    let template = publishTemplateVersion(saveDraftVersion(newTemplate(), definition(), T0), 1, T0);
    template = saveDraftVersion(template, definition({ checkboxes: [] }), T1);
    expect(template.versions.map((v) => [v.version, v.status])).toEqual([
      [1, 'PUBLISHED'],
      [2, 'DRAFT']
    ]);
    template = publishTemplateVersion(template, 2, T2);
    expect(template.versions.map((v) => [v.version, v.status])).toEqual([
      [1, 'DEPRECATED'],
      [2, 'PUBLISHED']
    ]);
    expect(template.versions[0].deprecatedAt).toEqual(T2);
    expect(getPublishedVersion(template)?.version).toBe(2);
  });

  it('refuses to publish a version that is not a draft', () => {
    const template = publishTemplateVersion(saveDraftVersion(newTemplate(), definition(), T0), 1, T0);
    expect(() => publishTemplateVersion(template, 1, T1)).toThrow(ConflictError);
  });

  it('refuses to publish an unknown version', () => {
    expect(() => publishTemplateVersion(newTemplate(), 7, T1)).toThrow(ConflictError);
  });

  it('refuses to publish without required anchors', () => {
    const template = saveDraftVersion(
      newTemplate(),
      definition({ matchingRules: { requiredAnchors: [], optionalAnchors: ['x'], minScore: 0 } }),
      T1
    );
    expect(() => publishTemplateVersion(template, 1, T2)).toThrow(/required anchor/);
  });

  it('refuses to publish without any field or checkbox', () => {
    const template = saveDraftVersion(newTemplate(), definition({ fields: [], checkboxes: [] }), T1);
    expect(() => publishTemplateVersion(template, 1, T2)).toThrow(/field or checkbox/);
  });

  it.each([
    ['duplicate keys', { fields: [{ key: 'a', label: 'A', type: 'TEXT' as const, required: false }], checkboxes: [{ key: 'a', label: 'B', required: false }] }],
    ['invalid key', { fields: [{ key: 'Patient Name', label: 'A', type: 'TEXT' as const, required: false }] }],
    ['empty label', { fields: [{ key: 'a', label: ' ', type: 'TEXT' as const, required: false }] }],
    ['invalid type', { fields: [{ key: 'a', label: 'A', type: 'BOOLEAN' as never, required: false }] }],
    ['minScore above 1', { matchingRules: { requiredAnchors: ['a'], optionalAnchors: [], minScore: 1.5 } }],
    ['empty anchor', { matchingRules: { requiredAnchors: [' '], optionalAnchors: [], minScore: 0 } }]
  ])('rejects drafts with %s', (_label, overrides) => {
    expect(() => saveDraftVersion(newTemplate(), definition(overrides), T1)).toThrow(ValidationError);
  });

  it('archives a template and blocks new drafts', () => {
    const archived = archiveTemplate(newTemplate(), T1);
    expect(archived).toMatchObject({ status: 'ARCHIVED', archivedAt: T1 });
    expect(() => saveDraftVersion(archived, definition(), T2)).toThrow(ConflictError);
  });

  it('archiving twice is a no-op', () => {
    const archived = archiveTemplate(newTemplate(), T1);
    expect(archiveTemplate(archived, T2)).toBe(archived);
  });

  it('archived templates expose no published version', () => {
    const published = publishTemplateVersion(saveDraftVersion(newTemplate(), definition(), T0), 1, T0);
    expect(getPublishedVersion(archiveTemplate(published, T1))).toBeUndefined();
  });
});
