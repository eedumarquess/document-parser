import {
  ClassifyDocumentByTemplateUseCase,
  type TemplateClockPort,
  type TemplateRepositoryPort
} from '@document-parser/template-management';
import type { TemplateMatchSnapshot } from '@document-parser/shared-kernel';
import type { TemplateClassificationPort } from '../../../contracts/ports';

/** Adapta o contexto Template Management (packages/template-management) a porta do worker. */
export class TemplateManagementClassificationAdapter implements TemplateClassificationPort {
  private readonly useCase: ClassifyDocumentByTemplateUseCase;

  public constructor(templates: TemplateRepositoryPort, clock: TemplateClockPort) {
    this.useCase = new ClassifyDocumentByTemplateUseCase({ templates, clock });
  }

  public classify(input: { text: string }): Promise<TemplateMatchSnapshot> {
    return this.useCase.execute({ text: input.text });
  }
}
