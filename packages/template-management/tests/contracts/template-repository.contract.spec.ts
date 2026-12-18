import { ConflictError } from '@document-parser/shared-kernel';
import { MongoDatabaseProvider } from '@document-parser/shared-infrastructure';
import {
  createTemplate,
  InMemoryTemplateRepository,
  MongoTemplateRepository,
  publishTemplateVersion,
  saveDraftVersion,
  type TemplateRepositoryPort
} from '../../src';

const NOW = new Date('2026-12-17T10:00:00.000Z');

const sample = (templateId: string, name: string) => createTemplate({ templateId, name, now: NOW });

const definition = {
  matchingRules: { requiredAnchors: ['ficha'], optionalAnchors: [], minScore: 0 },
  fields: [{ key: 'name', label: 'Nome', type: 'TEXT' as const, required: true }],
  checkboxes: []
};

const runContract = (name: string, makeRepository: () => Promise<TemplateRepositoryPort>, cleanup?: () => Promise<void>) => {
  describe(name, () => {
    let repository: TemplateRepositoryPort;

    beforeEach(async () => {
      repository = await makeRepository();
    });

    afterAll(async () => {
      await cleanup?.();
    });

    it('inserts with revision 1 and finds by id', async () => {
      const inserted = await repository.insert(sample('t1', 'Ficha'));
      expect(inserted.revision).toBe(1);
      expect(await repository.findById('t1')).toMatchObject({ templateId: 't1', name: 'Ficha', revision: 1 });
      expect(await repository.findById('missing')).toBeUndefined();
    });

    it('rejects a duplicate name ignoring case and accents', async () => {
      await repository.insert(sample('t1', 'Ficha Clínica'));
      await expect(repository.insert(sample('t2', 'FICHA clinica'))).rejects.toBeInstanceOf(ConflictError);
    });

    it('updates with optimistic concurrency', async () => {
      const inserted = await repository.insert(sample('t1', 'Ficha'));
      const updated = await repository.update(saveDraftVersion(inserted, definition, NOW));
      expect(updated.revision).toBe(2);
      // stale copy (revision 1) must be rejected
      await expect(repository.update(saveDraftVersion(inserted, definition, NOW))).rejects.toBeInstanceOf(ConflictError);
    });

    it('lists by status and returns templates with a published version', async () => {
      const a = await repository.insert(saveDraftVersion(sample('a', 'A'), definition, NOW));
      await repository.insert(saveDraftVersion(sample('b', 'B'), definition, NOW));
      await repository.update(publishTemplateVersion(a, 1, NOW));
      expect((await repository.list({})).map((t) => t.templateId).sort()).toEqual(['a', 'b']);
      expect((await repository.listPublished()).map((t) => t.templateId)).toEqual(['a']);
      expect(await repository.list({ status: 'ARCHIVED' })).toEqual([]);
    });

    it('returns copies that callers cannot mutate', async () => {
      await repository.insert(sample('t1', 'Ficha'));
      const found = await repository.findById('t1');
      found!.versions.push({} as never);
      expect((await repository.findById('t1'))!.versions).toEqual([]);
    });
  });
};

runContract('InMemoryTemplateRepository', async () => new InMemoryTemplateRepository());

const describeReal = process.env.RUN_REAL_INFRA_TESTS === 'true' ? describe : describe.skip;

describeReal('MongoTemplateRepository (real MongoDB)', () => {
  const uri = process.env.MONGODB_URI ?? 'mongodb://localhost:27017/document_parser_template_contracts';
  const provider = new MongoDatabaseProvider(uri);

  runContract(
    'contract',
    async () => {
      const database = await provider.getDatabase();
      await database.collection('templates').deleteMany({});
      return new MongoTemplateRepository(provider);
    },
    async () => provider.close()
  );
});
