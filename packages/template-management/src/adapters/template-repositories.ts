import { ConflictError } from '@document-parser/shared-kernel';
import type { MongoDatabaseProvider } from '@document-parser/shared-infrastructure';
import type { Collection } from 'mongodb';
import type { TemplateRepositoryPort } from '../application/ports';
import type { TemplateRecord, TemplateStatus } from '../domain/template';
import { foldForMatching } from '../domain/text-folding';

const clone = (template: TemplateRecord): TemplateRecord => structuredClone(template);

const hasPublishedVersion = (template: TemplateRecord): boolean =>
  template.status === 'ACTIVE' && template.versions.some((version) => version.status === 'PUBLISHED');

const byName = (a: TemplateRecord, b: TemplateRecord): number => a.name.localeCompare(b.name);

export class InMemoryTemplateRepository implements TemplateRepositoryPort {
  private readonly items = new Map<string, TemplateRecord>();

  public async findById(templateId: string): Promise<TemplateRecord | undefined> {
    const found = this.items.get(templateId);
    return found === undefined ? undefined : clone(found);
  }

  public async list(filter: { status?: TemplateStatus }): Promise<TemplateRecord[]> {
    return [...this.items.values()]
      .filter((template) => filter.status === undefined || template.status === filter.status)
      .sort(byName)
      .map(clone);
  }

  public async listPublished(): Promise<TemplateRecord[]> {
    return [...this.items.values()].filter(hasPublishedVersion).sort(byName).map(clone);
  }

  public async insert(template: TemplateRecord): Promise<TemplateRecord> {
    const nameKey = foldForMatching(template.name);
    const duplicate = [...this.items.values()].some(
      (item) => item.templateId === template.templateId || foldForMatching(item.name) === nameKey
    );
    if (duplicate) {
      throw new ConflictError('A template with this name already exists', { name: template.name });
    }
    const stored = { ...clone(template), revision: 1 };
    this.items.set(template.templateId, stored);
    return clone(stored);
  }

  public async update(template: TemplateRecord): Promise<TemplateRecord> {
    const current = this.items.get(template.templateId);
    if (current === undefined || current.revision !== template.revision) {
      throw new ConflictError('Template was modified concurrently; reload and retry', {
        templateId: template.templateId
      });
    }
    const stored = { ...clone(template), revision: template.revision + 1 };
    this.items.set(template.templateId, stored);
    return clone(stored);
  }
}

type TemplateDocument = TemplateRecord & { nameKey: string };

const DUPLICATE_KEY = 11000;

const toRecord = (document: TemplateDocument | null): TemplateRecord | undefined => {
  if (document === null) {
    return undefined;
  }
  const record: Partial<TemplateDocument & { _id: unknown }> = { ...document };
  delete record.nameKey;
  delete record._id;
  return record as TemplateRecord;
};

export class MongoTemplateRepository implements TemplateRepositoryPort {
  private indexesEnsured = false;

  public constructor(private readonly provider: MongoDatabaseProvider) {}

  public async findById(templateId: string): Promise<TemplateRecord | undefined> {
    const collection = await this.getCollection();
    return toRecord(await collection.findOne({ templateId }));
  }

  public async list(filter: { status?: TemplateStatus }): Promise<TemplateRecord[]> {
    const collection = await this.getCollection();
    const query = filter.status === undefined ? {} : { status: filter.status };
    const documents = await collection.find(query).sort({ name: 1 }).toArray();
    return documents.map((document) => toRecord(document)!);
  }

  public async listPublished(): Promise<TemplateRecord[]> {
    const collection = await this.getCollection();
    const documents = await collection
      .find({ status: 'ACTIVE', 'versions.status': 'PUBLISHED' })
      .sort({ name: 1 })
      .toArray();
    return documents.map((document) => toRecord(document)!);
  }

  public async insert(template: TemplateRecord): Promise<TemplateRecord> {
    const collection = await this.getCollection();
    const stored: TemplateRecord = { ...template, revision: 1 };
    try {
      await collection.insertOne({ ...stored, nameKey: foldForMatching(template.name) });
    } catch (error) {
      if ((error as { code?: number }).code === DUPLICATE_KEY) {
        throw new ConflictError('A template with this name already exists', { name: template.name });
      }
      throw error;
    }
    return stored;
  }

  public async update(template: TemplateRecord): Promise<TemplateRecord> {
    const collection = await this.getCollection();
    const stored: TemplateRecord = { ...template, revision: template.revision + 1 };
    const result = await collection.replaceOne(
      { templateId: template.templateId, revision: template.revision },
      { ...stored, nameKey: foldForMatching(template.name) }
    );
    if (result.matchedCount === 0) {
      throw new ConflictError('Template was modified concurrently; reload and retry', {
        templateId: template.templateId
      });
    }
    return stored;
  }

  private async getCollection(): Promise<Collection<TemplateDocument>> {
    const database = await this.provider.getDatabase();
    const collection = database.collection<TemplateDocument>('templates');
    if (!this.indexesEnsured) {
      await collection.createIndexes([
        { key: { templateId: 1 }, unique: true },
        { key: { nameKey: 1 }, unique: true },
        { key: { status: 1, 'versions.status': 1 } }
      ]);
      this.indexesEnsured = true;
    }
    return collection;
  }
}
