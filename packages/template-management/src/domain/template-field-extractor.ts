import type { TemplateCheckboxValueSnapshot, TemplateFieldValueSnapshot } from '@document-parser/shared-kernel';
import type { CheckboxDefinition, FieldDefinition, TemplateVersionDefinition } from './template';
import { foldWithIndex, phrasePattern, sliceOriginal, type FoldedText } from './text-folding';

export type ExtractedTemplateValues = {
  fields: TemplateFieldValueSnapshot[];
  checkboxes: TemplateCheckboxValueSnapshot[];
  /** Keys of required fields/checkboxes that are missing, illegible or invalid. */
  missingRequired: string[];
};

const ILLEGIBLE_MARKER = '[ilegivel]';
const HANDWRITTEN_MARKER = '[manuscrito]';

const labelsOf = (item: { label: string; aliases?: string[] }): string[] => [item.label, ...(item.aliases ?? [])];

/** "Label:" (or "Label -") followed by optional spaces, whole-word bounded, in folded text. */
const labelRegex = (labels: string[]): RegExp =>
  new RegExp(`(?:${labels.map(phrasePattern).join('|')})[ \\t]*[:\\-][ \\t]*`, 'gu');

const findLabel = (text: FoldedText, labels: string[]): { start: number; valueStart: number } | undefined => {
  const match = labelRegex(labels).exec(text.folded);
  return match === null ? undefined : { start: match.index, valueStart: match.index + match[0].length };
};

const parseDate = (raw: string): string | undefined => {
  const iso = /^(\d{4})-(\d{2})-(\d{2})$/.exec(raw);
  const br = /^(\d{1,2})[/.-](\d{1,2})[/.-](\d{2}|\d{4})$/.exec(raw);
  let year: number;
  let month: number;
  let day: number;
  if (iso) {
    [year, month, day] = [Number(iso[1]), Number(iso[2]), Number(iso[3])];
  } else if (br) {
    [day, month, year] = [Number(br[1]), Number(br[2]), Number(br[3])];
    if (br[3].length === 2) {
      year += 2000;
    }
  } else {
    return undefined;
  }
  const date = new Date(Date.UTC(year, month - 1, day));
  if (date.getUTCFullYear() !== year || date.getUTCMonth() !== month - 1 || date.getUTCDate() !== day) {
    return undefined;
  }
  return date.toISOString().slice(0, 10);
};

const parseNumber = (raw: string): number | undefined => {
  const compact = raw.replace(/\s+/g, '');
  let normalized: string | undefined;
  if (/^-?\d{1,3}(\.\d{3})+(,\d+)?$/.test(compact)) {
    normalized = compact.replaceAll('.', '').replace(',', '.');
  } else if (/^-?\d+([.,]\d+)?$/.test(compact)) {
    normalized = compact.replace(',', '.');
  }
  if (normalized === undefined) {
    return undefined;
  }
  const value = Number(normalized);
  return Number.isFinite(value) ? value : undefined;
};

const extractField = (
  text: FoldedText,
  field: FieldDefinition,
  allLabels: string[]
): TemplateFieldValueSnapshot => {
  const base = { key: field.key, label: field.label, type: field.type, required: field.required, handwritten: false };
  const found = findLabel(text, labelsOf(field));
  if (found === undefined) {
    return { ...base, status: 'MISSING' };
  }

  const lineEnd = text.folded.indexOf('\n', found.valueStart);
  let valueEnd = lineEnd === -1 ? text.folded.length : lineEnd;
  const others = labelRegex(allLabels.filter((label) => !labelsOf(field).includes(label)));
  others.lastIndex = found.valueStart;
  const next = others.exec(text.folded);
  if (next !== null && next.index < valueEnd) {
    valueEnd = next.index;
  }

  let raw = sliceOriginal(text, found.valueStart, valueEnd).trim().replace(/[;,]+$/, '').trim();
  if (raw.length === 0) {
    return { ...base, status: 'MISSING' };
  }
  if (raw.toLowerCase().includes(ILLEGIBLE_MARKER)) {
    return { ...base, status: 'ILLEGIBLE', rawValue: raw };
  }
  const handwritten = raw.toLowerCase().startsWith(HANDWRITTEN_MARKER);
  if (handwritten) {
    raw = raw.slice(HANDWRITTEN_MARKER.length).trim();
  }

  const withRaw = { ...base, handwritten, rawValue: raw };
  if (field.type === 'DATE') {
    const value = parseDate(raw);
    return value === undefined ? { ...withRaw, status: 'INVALID' } : { ...withRaw, status: 'FOUND', value };
  }
  if (field.type === 'NUMBER') {
    const value = parseNumber(raw);
    return value === undefined ? { ...withRaw, status: 'INVALID' } : { ...withRaw, status: 'FOUND', value };
  }
  return { ...withRaw, status: 'FOUND', value: raw };
};

const extractCheckbox = (text: FoldedText, checkbox: CheckboxDefinition): TemplateCheckboxValueSnapshot => {
  const base = { key: checkbox.key, label: checkbox.label, required: checkbox.required };
  const regex = new RegExp(
    `(?:${labelsOf(checkbox).map(phrasePattern).join('|')})[ \\t]*:[ \\t]*\\[(marcado|desmarcado|ilegivel)\\]`,
    'u'
  );
  const match = regex.exec(text.folded);
  if (match === null) {
    return { ...base, status: 'MISSING' };
  }
  const state = match[1] === 'marcado' ? 'CHECKED' : match[1] === 'desmarcado' ? 'UNCHECKED' : 'ILLEGIBLE';
  return { ...base, status: state };
};

export const extractTemplateValues = (input: {
  text: string;
  definition: Pick<TemplateVersionDefinition, 'fields' | 'checkboxes'>;
}): ExtractedTemplateValues => {
  const text = foldWithIndex(input.text);
  const allLabels = [...input.definition.fields, ...input.definition.checkboxes].flatMap(labelsOf);
  const fields = input.definition.fields.map((field) => extractField(text, field, allLabels));
  const checkboxes = input.definition.checkboxes.map((checkbox) => extractCheckbox(text, checkbox));
  const missingRequired = [
    ...fields.filter((field) => field.required && field.status !== 'FOUND').map((field) => field.key),
    ...checkboxes
      .filter((checkbox) => checkbox.required && (checkbox.status === 'MISSING' || checkbox.status === 'ILLEGIBLE'))
      .map((checkbox) => checkbox.key)
  ];
  return { fields, checkboxes, missingRequired };
};
