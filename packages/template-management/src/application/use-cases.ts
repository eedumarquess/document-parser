import {
  AuthorizationError,
  NotFoundError,
  Role,
  type AuditActor,
  type TemplateMatchSnapshot
} from '@document-parser/shared-kernel';
import { classifyDocumentText } from '../domain/template-classifier';
import { extractTemplateValues } from '../domain/template-field-extractor';
import {
  archiveTemplate,
  createTemplate,
  getPublishedVersion,
  publishTemplateVersion,
  saveDraftVersion,
  type TemplateRecord,
  type TemplateStatus,
  type TemplateVersionDefinition
} from '../domain/template';
import type {
  TemplateAuditEventType,
  TemplateAuthorizationPort,
  TemplateManagementDependencies
} from './ports';

/** Writes (create, draft, publish, archive) are OWNER-only; reads accept OWNER and OPERATOR. */
export class SimpleTemplateAuthorization implements TemplateAuthorizationPort {
  public ensureCanManageTemplates(actor: AuditActor): void {
    if (actor.role !== Role.OWNER) {
      throw new AuthorizationError('Only OWNER can manage templates');
    }
  }

  public ensureCanReadTemplates(actor: AuditActor): void {
    if (actor.role !== Role.OWNER && actor.role !== Role.OPERATOR) {
      throw new AuthorizationError('Only OWNER or OPERATOR can read templates');
    }
  }
}

abstract class TemplateUseCaseBase {
  public constructor(protected readonly deps: TemplateManagementDependencies) {}

  protected async load(templateId: string): Promise<TemplateRecord> {
    const template = await this.deps.templates.findById(templateId);
    if (template === undefined) {
      throw new NotFoundError('Template not found', { templateId });
    }
    return template;
  }

  protected async audit(
    eventType: TemplateAuditEventType,
    template: TemplateRecord,
    actor: AuditActor,
    traceId: string,
    version?: number
  ): Promise<void> {
    await this.deps.audit.record({
      eventType,
      templateId: template.templateId,
      version,
      actor,
      traceId,
      occurredAt: template.updatedAt
    });
  }
}

export class CreateTemplateUseCase extends TemplateUseCaseBase {
  public async execute(
    command: { name: string; description?: string; documentType?: string; draft?: TemplateVersionDefinition },
    actor: AuditActor,
    traceId: string
  ): Promise<TemplateRecord> {
    this.deps.authorization.ensureCanManageTemplates(actor);
    const now = this.deps.clock.now();
    let template = createTemplate({
      templateId: this.deps.idGenerator.next('template'),
      name: command.name,
      description: command.description,
      documentType: command.documentType,
      now
    });
    if (command.draft !== undefined) {
      template = saveDraftVersion(template, command.draft, now);
    }
    const saved = await this.deps.templates.insert(template);
    await this.audit('TEMPLATE_CREATED', saved, actor, traceId);
    return saved;
  }
}

export class SaveTemplateDraftUseCase extends TemplateUseCaseBase {
  public async execute(
    command: { templateId: string; definition: TemplateVersionDefinition },
    actor: AuditActor,
    traceId: string
  ): Promise<TemplateRecord> {
    this.deps.authorization.ensureCanManageTemplates(actor);
    const template = await this.load(command.templateId);
    const saved = await this.deps.templates.update(saveDraftVersion(template, command.definition, this.deps.clock.now()));
    const draft = saved.versions.find((version) => version.status === 'DRAFT');
    await this.audit('TEMPLATE_DRAFT_SAVED', saved, actor, traceId, draft?.version);
    return saved;
  }
}

export class PublishTemplateVersionUseCase extends TemplateUseCaseBase {
  public async execute(
    command: { templateId: string; version: number },
    actor: AuditActor,
    traceId: string
  ): Promise<TemplateRecord> {
    this.deps.authorization.ensureCanManageTemplates(actor);
    const template = await this.load(command.templateId);
    const saved = await this.deps.templates.update(
      publishTemplateVersion(template, command.version, this.deps.clock.now())
    );
    await this.audit('TEMPLATE_VERSION_PUBLISHED', saved, actor, traceId, command.version);
    return saved;
  }
}

export class ArchiveTemplateUseCase extends TemplateUseCaseBase {
  public async execute(command: { templateId: string }, actor: AuditActor, traceId: string): Promise<TemplateRecord> {
    this.deps.authorization.ensureCanManageTemplates(actor);
    const template = await this.load(command.templateId);
    if (template.status === 'ARCHIVED') {
      return template;
    }
    const saved = await this.deps.templates.update(archiveTemplate(template, this.deps.clock.now()));
    await this.audit('TEMPLATE_ARCHIVED', saved, actor, traceId);
    return saved;
  }
}

export class GetTemplateUseCase extends TemplateUseCaseBase {
  public async execute(query: { templateId: string }, actor: AuditActor): Promise<TemplateRecord> {
    this.deps.authorization.ensureCanReadTemplates(actor);
    return this.load(query.templateId);
  }
}

export class ListTemplatesUseCase extends TemplateUseCaseBase {
  public async execute(
    query: { status?: TemplateStatus },
    actor: AuditActor
  ): Promise<TemplateRecord[]> {
    this.deps.authorization.ensureCanReadTemplates(actor);
    return this.deps.templates.list(query);
  }
}

/**
 * Classifies a consolidated document text against the published catalog and extracts the
 * matched template's fields. Pure read: no authorization (the worker calls it) and no audit
 * (the snapshot itself is persisted with the processing result).
 */
export class ClassifyDocumentByTemplateUseCase {
  public constructor(private readonly deps: Pick<TemplateManagementDependencies, 'templates' | 'clock'>) {}

  public async execute(command: { text: string }): Promise<TemplateMatchSnapshot> {
    const published = await this.deps.templates.listPublished();
    const versions = new Map(
      published.flatMap((template) => {
        const version = getPublishedVersion(template);
        return version === undefined ? [] : [[template.templateId, { template, version }] as const];
      })
    );
    const classifiedAt = this.deps.clock.now().toISOString();
    const result = classifyDocumentText({
      text: command.text,
      candidates: [...versions.values()].map(({ template, version }) => ({
        templateId: template.templateId,
        templateName: template.name,
        templateVersion: version.version,
        matchingRules: version.matchingRules
      }))
    });

    if (result.status !== 'MATCHED' || result.match === undefined) {
      return { status: result.status, reason: result.reason, fields: [], checkboxes: [], missingRequired: [], classifiedAt };
    }

    const matched = versions.get(result.match.templateId);
    const values = extractTemplateValues({ text: command.text, definition: matched!.version });
    return {
      status: 'MATCHED',
      templateId: result.match.templateId,
      templateName: result.match.templateName,
      templateVersion: result.match.templateVersion,
      score: result.match.score,
      matchedAnchors: result.match.matchedAnchors,
      ...values,
      classifiedAt
    };
  }
}
