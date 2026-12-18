import type { AuditActor } from '@document-parser/shared-kernel';
import type { TemplateRecord, TemplateStatus } from '../domain/template';

export interface TemplateRepositoryPort {
  findById(templateId: string): Promise<TemplateRecord | undefined>;
  list(filter: { status?: TemplateStatus }): Promise<TemplateRecord[]>;
  /** ACTIVE templates that have a PUBLISHED version (classification candidates). */
  listPublished(): Promise<TemplateRecord[]>;
  /** Stores a new template with revision 1. ConflictError on duplicate id or name. */
  insert(template: TemplateRecord): Promise<TemplateRecord>;
  /** Replaces the template if the stored revision equals template.revision; returns revision + 1. */
  update(template: TemplateRecord): Promise<TemplateRecord>;
}

export interface TemplateClockPort {
  now(): Date;
}

export interface TemplateIdGeneratorPort {
  next(prefix: string): string;
}

export interface TemplateAuthorizationPort {
  ensureCanManageTemplates(actor: AuditActor): void;
  ensureCanReadTemplates(actor: AuditActor): void;
}

export type TemplateAuditEventType =
  | 'TEMPLATE_CREATED'
  | 'TEMPLATE_DRAFT_SAVED'
  | 'TEMPLATE_VERSION_PUBLISHED'
  | 'TEMPLATE_ARCHIVED';

export type TemplateAuditEvent = {
  eventType: TemplateAuditEventType;
  templateId: string;
  version?: number;
  actor: AuditActor;
  traceId: string;
  occurredAt: Date;
};

export interface TemplateAuditPort {
  record(event: TemplateAuditEvent): Promise<void>;
}

export type TemplateManagementDependencies = {
  templates: TemplateRepositoryPort;
  clock: TemplateClockPort;
  idGenerator: TemplateIdGeneratorPort;
  authorization: TemplateAuthorizationPort;
  audit: TemplateAuditPort;
};
