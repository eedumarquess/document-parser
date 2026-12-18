import { Inject, Injectable } from '@nestjs/common';
import { ValidationError, type AuditActor, type TemplateMatchSnapshot } from '@document-parser/shared-kernel';
import {
  ArchiveTemplateUseCase,
  ClassifyDocumentByTemplateUseCase,
  CreateTemplateUseCase,
  GetTemplateUseCase,
  ListTemplatesUseCase,
  PublishTemplateVersionUseCase,
  SaveTemplateDraftUseCase,
  SimpleTemplateAuthorization,
  type TemplateManagementDependencies,
  type TemplateRecord,
  type TemplateRepositoryPort,
  type TemplateStatus,
  type TemplateVersionDefinition
} from '@document-parser/template-management';
import type { ClockPort, IdGeneratorPort } from '../../contracts/ports';
import { TOKENS } from '../../contracts/tokens';
import { AuditEventRecorder } from './audit-event-recorder.service';

export const MAX_CLASSIFICATION_TEXT_LENGTH = 200_000;

/**
 * Porta de entrada da API para o contexto Template Management (ADR 0001).
 * Os use cases vivem em packages/template-management; aqui so ligamos repositorio,
 * relogio, ids e auditoria da API.
 */
@Injectable()
export class TemplateAdministrationService {
  private readonly authorization = new SimpleTemplateAuthorization();
  private readonly createUseCase: CreateTemplateUseCase;
  private readonly saveDraftUseCase: SaveTemplateDraftUseCase;
  private readonly publishUseCase: PublishTemplateVersionUseCase;
  private readonly archiveUseCase: ArchiveTemplateUseCase;
  private readonly getUseCase: GetTemplateUseCase;
  private readonly listUseCase: ListTemplatesUseCase;
  private readonly classifyUseCase: ClassifyDocumentByTemplateUseCase;

  public constructor(
    @Inject(TOKENS.TEMPLATE_REPOSITORY) templates: TemplateRepositoryPort,
    @Inject(TOKENS.CLOCK) clock: ClockPort,
    @Inject(TOKENS.ID_GENERATOR) idGenerator: IdGeneratorPort,
    auditRecorder: AuditEventRecorder
  ) {
    const deps: TemplateManagementDependencies = {
      templates,
      clock,
      idGenerator,
      authorization: this.authorization,
      audit: {
        record: async (event) =>
          auditRecorder.record({
            eventType: event.eventType,
            aggregateType: 'TEMPLATE',
            aggregateId: event.templateId,
            traceId: event.traceId,
            actor: event.actor,
            metadata: event.version === undefined ? { templateId: event.templateId } : { templateId: event.templateId, version: event.version },
            createdAt: event.occurredAt
          })
      }
    };
    this.createUseCase = new CreateTemplateUseCase(deps);
    this.saveDraftUseCase = new SaveTemplateDraftUseCase(deps);
    this.publishUseCase = new PublishTemplateVersionUseCase(deps);
    this.archiveUseCase = new ArchiveTemplateUseCase(deps);
    this.getUseCase = new GetTemplateUseCase(deps);
    this.listUseCase = new ListTemplatesUseCase(deps);
    this.classifyUseCase = new ClassifyDocumentByTemplateUseCase(deps);
  }

  public create(
    input: { name: string; description?: string; documentType?: string; draft?: TemplateVersionDefinition },
    actor: AuditActor,
    traceId: string
  ): Promise<TemplateRecord> {
    return this.createUseCase.execute(input, actor, traceId);
  }

  public saveDraft(
    templateId: string,
    definition: TemplateVersionDefinition,
    actor: AuditActor,
    traceId: string
  ): Promise<TemplateRecord> {
    return this.saveDraftUseCase.execute({ templateId, definition }, actor, traceId);
  }

  public publish(templateId: string, version: number, actor: AuditActor, traceId: string): Promise<TemplateRecord> {
    return this.publishUseCase.execute({ templateId, version }, actor, traceId);
  }

  public archive(templateId: string, actor: AuditActor, traceId: string): Promise<TemplateRecord> {
    return this.archiveUseCase.execute({ templateId }, actor, traceId);
  }

  public get(templateId: string, actor: AuditActor): Promise<TemplateRecord> {
    return this.getUseCase.execute({ templateId }, actor);
  }

  public list(status: TemplateStatus | undefined, actor: AuditActor): Promise<TemplateRecord[]> {
    return this.listUseCase.execute({ status }, actor);
  }

  /** Dry-run: classifica um texto contra os templates publicados sem criar job nem persistir nada. */
  public async classify(text: unknown, actor: AuditActor): Promise<TemplateMatchSnapshot> {
    this.authorization.ensureCanReadTemplates(actor);
    if (typeof text !== 'string' || text.trim().length === 0) {
      throw new ValidationError('text is required', { field: 'text' });
    }
    if (text.length > MAX_CLASSIFICATION_TEXT_LENGTH) {
      throw new ValidationError('text is too long', { field: 'text', maxLength: MAX_CLASSIFICATION_TEXT_LENGTH });
    }
    return this.classifyUseCase.execute({ text });
  }
}
