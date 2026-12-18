import { ConflictError, ValidationError } from '@document-parser/shared-kernel';

export type TemplateStatus = 'ACTIVE' | 'ARCHIVED';
export type TemplateVersionStatus = 'DRAFT' | 'PUBLISHED' | 'DEPRECATED';
export type TemplateFieldType = 'TEXT' | 'DATE' | 'NUMBER';

export const TEMPLATE_FIELD_TYPES: readonly TemplateFieldType[] = ['TEXT', 'DATE', 'NUMBER'];

export type MatchingRules = {
  /** Every anchor must appear in the document text. */
  requiredAnchors: string[];
  /** Each anchor found adds to the score (found / total). */
  optionalAnchors: string[];
  /** Minimum score (0..1) for the template to be eligible. */
  minScore: number;
};

export type FieldDefinition = {
  key: string;
  label: string;
  aliases?: string[];
  type: TemplateFieldType;
  required: boolean;
};

export type CheckboxDefinition = {
  key: string;
  label: string;
  aliases?: string[];
  required: boolean;
};

export type TemplateVersionDefinition = {
  matchingRules: MatchingRules;
  fields: FieldDefinition[];
  checkboxes: CheckboxDefinition[];
};

export type TemplateVersion = TemplateVersionDefinition & {
  version: number;
  status: TemplateVersionStatus;
  createdAt: Date;
  updatedAt: Date;
  publishedAt?: Date;
  deprecatedAt?: Date;
};

export type TemplateRecord = {
  templateId: string;
  name: string;
  description?: string;
  documentType?: string;
  status: TemplateStatus;
  versions: TemplateVersion[];
  /** Incremented by the repository on every save (optimistic concurrency). */
  revision: number;
  createdAt: Date;
  updatedAt: Date;
  archivedAt?: Date;
};

const MAX_NAME_LENGTH = 120;
const MAX_TEXT_LENGTH = 500;
const MAX_ITEMS = 100;
const KEY_PATTERN = /^[a-z][a-z0-9_]{0,63}$/;

const requireText = (value: unknown, field: string, maxLength = MAX_TEXT_LENGTH): string => {
  const text = typeof value === 'string' ? value.trim() : '';
  if (text.length === 0 || text.length > maxLength) {
    throw new ValidationError(`${field} must be a non-empty string up to ${maxLength} characters`, { field });
  }
  return text;
};

const optionalText = (value: unknown, field: string): string | undefined => {
  if (value === undefined || value === null || (typeof value === 'string' && value.trim() === '')) {
    return undefined;
  }
  return requireText(value, field);
};

const textList = (value: unknown, field: string): string[] => {
  if (value === undefined) {
    return [];
  }
  if (!Array.isArray(value) || value.length > MAX_ITEMS) {
    throw new ValidationError(`${field} must be a list with at most ${MAX_ITEMS} items`, { field });
  }
  return value.map((item, index) => requireText(item, `${field}[${index}]`));
};

export const validateTemplateVersionDefinition = (input: TemplateVersionDefinition): TemplateVersionDefinition => {
  if (input === null || typeof input !== 'object') {
    throw new ValidationError('Template version definition is required');
  }
  const rules = input.matchingRules ?? ({} as MatchingRules);
  const minScore = rules.minScore ?? 0;
  if (typeof minScore !== 'number' || Number.isNaN(minScore) || minScore < 0 || minScore > 1) {
    throw new ValidationError('matchingRules.minScore must be a number between 0 and 1', { field: 'matchingRules.minScore' });
  }
  const matchingRules: MatchingRules = {
    requiredAnchors: textList(rules.requiredAnchors, 'matchingRules.requiredAnchors'),
    optionalAnchors: textList(rules.optionalAnchors, 'matchingRules.optionalAnchors'),
    minScore
  };

  const usedKeys = new Set<string>();
  const checkKey = (key: unknown, field: string): string => {
    if (typeof key !== 'string' || !KEY_PATTERN.test(key)) {
      throw new ValidationError(`${field} must match ${KEY_PATTERN.source}`, { field });
    }
    if (usedKeys.has(key)) {
      throw new ValidationError(`Duplicate key '${key}' in template version`, { field });
    }
    usedKeys.add(key);
    return key;
  };

  const rawFields = input.fields ?? [];
  const rawCheckboxes = input.checkboxes ?? [];
  if (!Array.isArray(rawFields) || !Array.isArray(rawCheckboxes) || rawFields.length + rawCheckboxes.length > MAX_ITEMS) {
    throw new ValidationError(`fields and checkboxes must be lists with at most ${MAX_ITEMS} items in total`);
  }

  const fields = rawFields.map((field, index): FieldDefinition => {
    const path = `fields[${index}]`;
    if (!TEMPLATE_FIELD_TYPES.includes(field?.type)) {
      throw new ValidationError(`${path}.type must be one of ${TEMPLATE_FIELD_TYPES.join(', ')}`, { field: `${path}.type` });
    }
    return {
      key: checkKey(field.key, `${path}.key`),
      label: requireText(field.label, `${path}.label`),
      aliases: textList(field.aliases, `${path}.aliases`),
      type: field.type,
      required: field.required === true
    };
  });
  const checkboxes = rawCheckboxes.map((checkbox, index): CheckboxDefinition => {
    const path = `checkboxes[${index}]`;
    return {
      key: checkKey(checkbox?.key, `${path}.key`),
      label: requireText(checkbox.label, `${path}.label`),
      aliases: textList(checkbox.aliases, `${path}.aliases`),
      required: checkbox.required === true
    };
  });

  return { matchingRules, fields, checkboxes };
};

const assertActive = (template: TemplateRecord): void => {
  if (template.status === 'ARCHIVED') {
    throw new ConflictError('Template is archived', { templateId: template.templateId });
  }
};

export const createTemplate = (input: {
  templateId: string;
  name: string;
  description?: string;
  documentType?: string;
  now: Date;
}): TemplateRecord => ({
  templateId: input.templateId,
  name: requireText(input.name, 'name', MAX_NAME_LENGTH),
  description: optionalText(input.description, 'description'),
  documentType: optionalText(input.documentType, 'documentType'),
  status: 'ACTIVE',
  versions: [],
  revision: 0,
  createdAt: input.now,
  updatedAt: input.now
});

/** Creates the next draft version, or replaces the definition of the current draft. */
export const saveDraftVersion = (
  template: TemplateRecord,
  definition: TemplateVersionDefinition,
  now: Date
): TemplateRecord => {
  assertActive(template);
  const validated = validateTemplateVersionDefinition(definition);
  const draft = template.versions.find((version) => version.status === 'DRAFT');
  const versions = draft
    ? template.versions.map((version) => (version === draft ? { ...draft, ...validated, updatedAt: now } : version))
    : [
        ...template.versions,
        {
          ...validated,
          version: Math.max(0, ...template.versions.map((version) => version.version)) + 1,
          status: 'DRAFT' as const,
          createdAt: now,
          updatedAt: now
        }
      ];
  return { ...template, versions, updatedAt: now };
};

export const publishTemplateVersion = (template: TemplateRecord, versionNumber: number, now: Date): TemplateRecord => {
  assertActive(template);
  const target = template.versions.find((version) => version.version === versionNumber);
  if (target === undefined || target.status !== 'DRAFT') {
    throw new ConflictError('Only an existing DRAFT version can be published', {
      templateId: template.templateId,
      version: versionNumber,
      currentStatus: target?.status
    });
  }
  if (target.matchingRules.requiredAnchors.length === 0) {
    throw new ValidationError('A published version needs at least one required anchor', { version: versionNumber });
  }
  if (target.fields.length + target.checkboxes.length === 0) {
    throw new ValidationError('A published version needs at least one field or checkbox', { version: versionNumber });
  }

  const versions = template.versions.map((version): TemplateVersion => {
    if (version === target) {
      return { ...version, status: 'PUBLISHED', publishedAt: now, updatedAt: now };
    }
    if (version.status === 'PUBLISHED') {
      return { ...version, status: 'DEPRECATED', deprecatedAt: now, updatedAt: now };
    }
    return version;
  });
  return { ...template, versions, updatedAt: now };
};

export const archiveTemplate = (template: TemplateRecord, now: Date): TemplateRecord => {
  if (template.status === 'ARCHIVED') {
    return template;
  }
  return { ...template, status: 'ARCHIVED', archivedAt: now, updatedAt: now };
};

export const getPublishedVersion = (template: TemplateRecord): TemplateVersion | undefined =>
  template.status === 'ACTIVE' ? template.versions.find((version) => version.status === 'PUBLISHED') : undefined;
