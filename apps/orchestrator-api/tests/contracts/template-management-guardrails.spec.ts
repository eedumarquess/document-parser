import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, resolve } from 'node:path';

/**
 * Template Management foi ativado pelo ADR 0001 (docs/adr/0001-ativar-template-management.md).
 * Estes guardrails substituem os do MVP ("contexto inativo") e protegem as fronteiras novas:
 * - a regra de template mora em packages/template-management (apps so adaptam);
 * - template nao entra na CompatibilityKey nem no reaproveitamento compativel;
 * - a colecao `templates` pertence ao pacote, nao aos adapters Mongo dos apps;
 * - a classificacao no worker nasce desligada.
 */
const repoRoot = resolve(__dirname, '../../../..');

const collectFiles = (directory: string, matcher: RegExp): string[] => {
  const files: string[] = [];

  for (const entry of readdirSync(directory)) {
    const absolutePath = join(directory, entry);
    const stats = statSync(absolutePath);

    if (stats.isDirectory()) {
      files.push(...collectFiles(absolutePath, matcher));
      continue;
    }

    if (matcher.test(absolutePath)) {
      files.push(absolutePath);
    }
  }

  return files;
};

const read = (...segments: string[]) => readFileSync(join(repoRoot, ...segments), 'utf8');

describe('Template Management guardrails (ADR 0001)', () => {
  it('keeps template rules inside packages/template-management instead of re-implementing them in the apps', () => {
    const appFiles = [
      ...collectFiles(join(repoRoot, 'apps', 'orchestrator-api', 'src'), /\.ts$/),
      ...collectFiles(join(repoRoot, 'apps', 'document-processing-worker', 'src'), /\.ts$/)
    ];
    const forbiddenDeclarations = [
      /interface\s+TemplateRepositoryPort\b/,
      /class\s+\w*TemplateRepository\b/,
      /(function|const)\s+classifyDocumentText\b/,
      /(function|const)\s+extractTemplateValues\b/,
      /(function|const)\s+publishTemplateVersion\b/
    ];

    for (const file of appFiles) {
      const content = readFileSync(file, 'utf8');
      for (const declaration of forbiddenDeclarations) {
        expect({ file, matches: declaration.test(content) }).toEqual({ file, matches: false });
      }
    }
  });

  it('never lets templates influence the CompatibilityKey or compatible result reuse', () => {
    const compatibilityKey = read('packages', 'document-processing-domain', 'src', 'compatibility-key.ts');
    const reusePolicy = read('apps', 'orchestrator-api', 'src', 'domain', 'policies', 'compatible-result-reuse.policy.ts');

    for (const content of [compatibilityKey, reusePolicy]) {
      expect(content).not.toMatch(/template/i);
    }
  });

  it('keeps the templates collection owned by the template-management package', () => {
    const workerMongoAdapter = read(
      'apps',
      'document-processing-worker',
      'src',
      'adapters',
      'out',
      'repositories',
      'mongodb.repositories.ts'
    );
    const apiMongoAdapter = read('apps', 'orchestrator-api', 'src', 'adapters', 'out', 'repositories', 'mongodb.repositories.ts');
    const packageAdapter = read('packages', 'template-management', 'src', 'adapters', 'template-repositories.ts');

    expect(workerMongoAdapter).toContain("collection<PageArtifactRecord>('page_artifacts')");
    expect(workerMongoAdapter).toContain("collection<DeadLetterRecord>('dead_letter_events')");
    for (const content of [workerMongoAdapter, apiMongoAdapter]) {
      expect(content).not.toContain("'templates'");
      expect(content).not.toContain("'template_versions'");
    }
    expect(packageAdapter).toContain("'templates'");
  });

  it('documents the templates collection, the templateMatch snapshot and keeps compatibilityKey documented', () => {
    const databaseSchemas = read('docs', 'database-schemas.md');

    expect(databaseSchemas).toContain('| `compatibilityKey` | `string` | Sim |');
    expect(databaseSchemas).toContain('`compatibilityKey + createdAt`');
    expect(databaseSchemas).toMatch(/^## `templates`$/m);
    expect(databaseSchemas).toContain('| `templateMatch` |');
    expect(databaseSchemas).not.toMatch(/^## `template_versions`$/m);
  });

  it('ships the worker template classification disabled by default', () => {
    const workerRuntime = read('apps', 'document-processing-worker', 'src', 'config', 'runtime.config.ts');
    const workerModule = read('apps', 'document-processing-worker', 'src', 'app.module.ts');

    expect(workerRuntime).toContain("env.TEMPLATE_CLASSIFICATION_MODE?.trim().toLowerCase() || 'disabled'");
    expect(workerModule).toContain("overrides.templateClassificationRuntime ?? ({ mode: 'disabled' }");
  });
});
