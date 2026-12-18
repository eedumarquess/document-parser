import { extractTemplateValues, type TemplateVersionDefinition } from '../../src';

const definition: Pick<TemplateVersionDefinition, 'fields' | 'checkboxes'> = {
  fields: [
    { key: 'patient_name', label: 'Paciente', aliases: ['Nome do paciente'], type: 'TEXT', required: true },
    { key: 'birth_date', label: 'Data de nascimento', type: 'DATE', required: true },
    { key: 'weight', label: 'Peso', type: 'NUMBER', required: false },
    { key: 'doctor', label: 'Médico', type: 'TEXT', required: false },
    { key: 'notes', label: 'Observações', type: 'TEXT', required: false }
  ],
  checkboxes: [
    { key: 'fever', label: 'Febre', required: true },
    { key: 'cough', label: 'Tosse', required: false },
    { key: 'allergy', label: 'Alergia', required: false }
  ]
};

const byKey = <T extends { key: string }>(items: T[], key: string): T => {
  const found = items.find((item) => item.key === key);
  if (found === undefined) {
    throw new Error(`missing ${key}`);
  }
  return found;
};

describe('extractTemplateValues', () => {
  const text = [
    'FICHA CLÍNICA',
    'Nome do paciente: José da Silva   Data de nascimento: 04/01/2000',
    'PESO: 72,5 kg?',
    'medico: [manuscrito] Dra. Ana',
    'Observações: [ilegivel]',
    'febre: [marcado] tosse: [desmarcado]'
  ].join('\n');

  it('reads TEXT fields by label or alias, preserving accents and stopping at the next label', () => {
    const result = extractTemplateValues({ text, definition });
    expect(byKey(result.fields, 'patient_name')).toMatchObject({
      status: 'FOUND',
      value: 'José da Silva',
      handwritten: false,
      required: true
    });
  });

  it('normalizes dates to ISO', () => {
    const result = extractTemplateValues({ text, definition });
    expect(byKey(result.fields, 'birth_date')).toMatchObject({ status: 'FOUND', value: '2000-01-04', rawValue: '04/01/2000' });
  });

  it('flags numbers that do not parse as INVALID and keeps the raw value', () => {
    const result = extractTemplateValues({ text, definition });
    expect(byKey(result.fields, 'weight')).toMatchObject({ status: 'INVALID', rawValue: '72,5 kg?' });
  });

  it('parses pt-BR numbers', () => {
    const result = extractTemplateValues({ text: 'Peso: 1.072,50', definition });
    expect(byKey(result.fields, 'weight')).toMatchObject({ status: 'FOUND', value: 1072.5 });
  });

  it('marks handwritten values and strips the marker', () => {
    const result = extractTemplateValues({ text, definition });
    expect(byKey(result.fields, 'doctor')).toMatchObject({ status: 'FOUND', value: 'Dra. Ana', handwritten: true });
  });

  it('marks illegible values', () => {
    const result = extractTemplateValues({ text, definition });
    expect(byKey(result.fields, 'notes')).toMatchObject({ status: 'ILLEGIBLE' });
    expect(byKey(result.fields, 'notes').value).toBeUndefined();
  });

  it('reads checkbox markers', () => {
    const result = extractTemplateValues({ text, definition });
    expect(byKey(result.checkboxes, 'fever').status).toBe('CHECKED');
    expect(byKey(result.checkboxes, 'cough').status).toBe('UNCHECKED');
    expect(byKey(result.checkboxes, 'allergy').status).toBe('MISSING');
  });

  it('reports required items that are missing, illegible or invalid', () => {
    const result = extractTemplateValues({
      text: 'Paciente: Maria\nData de nascimento: 31/02/2000\nfebre: [ilegivel]',
      definition
    });
    expect(byKey(result.fields, 'birth_date').status).toBe('INVALID');
    expect(result.missingRequired).toEqual(['birth_date', 'fever']);
  });

  it('nothing found means every field is MISSING', () => {
    const result = extractTemplateValues({ text: 'texto sem rotulos', definition });
    expect(result.fields.every((field) => field.status === 'MISSING')).toBe(true);
    expect(result.missingRequired).toEqual(['patient_name', 'birth_date', 'fever']);
  });

  it('does not match a label inside another word', () => {
    const result = extractTemplateValues({ text: 'Superpeso: 10', definition });
    expect(byKey(result.fields, 'weight').status).toBe('MISSING');
  });

  it('accepts ISO dates', () => {
    const result = extractTemplateValues({ text: 'Data de nascimento: 2000-01-04', definition });
    expect(byKey(result.fields, 'birth_date')).toMatchObject({ status: 'FOUND', value: '2000-01-04' });
  });
});
