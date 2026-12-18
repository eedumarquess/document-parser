# DDD: Template Management

## Objetivo

Cadastrar e versionar modelos de documento (templates). Com eles, o worker classifica o texto consolidado de cada job e extrai campos e checkboxes conhecidos. Tudo isso fica fora da `compatibilityKey` e da pipeline genérica de OCR/LLM.

O contexto foi ativado pelo [ADR 0001](../adr/0001-ativar-template-management.md). Antes disso, este documento só registrava que o contexto não existia no MVP.

## Onde mora no código

| Parte | Local | Papel |
| --- | --- | --- |
| Domínio | `packages/template-management/src/domain` | `TemplateRecord`/`TemplateVersion`, ciclo de vida, validação, classificador e extrator de campos (funções puras, sem NestJS) |
| Aplicação | `packages/template-management/src/application` | Casos de uso `Create`, `SaveDraft`, `Publish`, `Archive`, `Get`, `List` e `ClassifyDocumentByTemplate`, com as portas (`TemplateRepositoryPort`, relógio, ids, autorização, auditoria) |
| Persistência | `packages/template-management/src/adapters` | `InMemoryTemplateRepository` e `MongoTemplateRepository` (coleção `templates`) |
| Administração | `apps/orchestrator-api` (`TemplatesController`, `TemplateAdministrationService`) | Rotas HTTP `/v1/templates` e ligação dos casos de uso com o relógio, os ids e a auditoria da API |
| Classificação | `apps/document-processing-worker` (`TemplateClassificationStage`, `TemplateManagementClassificationAdapter`) | Roda depois da extração, anexa `templateMatch` ao `ProcessingOutcome` e aplica o modo configurado |
| Snapshot | `packages/shared-kernel` (`TemplateMatchSnapshot`) e `ProcessingResultRecord.templateMatch` | Contrato do resultado, compartilhado entre API e worker |

Os apps não reimplementam regra de template. O teste `apps/orchestrator-api/tests/contracts/template-management-guardrails.spec.ts` protege essa fronteira.

## Linguagem

- **Template**: modelo de documento com nome único (a comparação ignora caixa e acento). O status é `ACTIVE` ou `ARCHIVED`. Um template arquivado não participa da classificação.
- **Versão**: definição numerada com `matchingRules`, `fields` e `checkboxes`. O status é `DRAFT`, `PUBLISHED` ou `DEPRECATED`. Pode existir no máximo um rascunho e uma versão publicada por template. Publicar um rascunho deprecia a versão publicada anterior. Versões publicadas são imutáveis.
- **Âncora**: trecho de texto procurado no payload como palavra inteira, sem diferenciar caixa, acento ou espaços repetidos. As `requiredAnchors` precisam aparecer todas. As `optionalAnchors` formam o score (encontradas ÷ total), que precisa atingir o `minScore`.
- **Classificação**: o resultado é `MATCHED` (um vencedor), `UNKNOWN` (`NO_PUBLISHED_TEMPLATES` ou `NO_TEMPLATE_MATCHED`) ou `AMBIGUOUS` (`TIED_TEMPLATES`, quando há empate no melhor score).
- **Campo**: valor lido no formato `Rótulo: valor` (o rótulo aceita aliases), dos tipos `TEXT`, `DATE` (normalizada para ISO) e `NUMBER` (formato pt-BR). O status é `FOUND`, `MISSING`, `ILLEGIBLE` (`[ilegivel]`) ou `INVALID`. `[manuscrito]` marca `handwritten`.
- **Checkbox**: rótulo seguido de `[marcado]`, `[desmarcado]` ou `[ilegivel]`, que vira o status `CHECKED`, `UNCHECKED`, `ILLEGIBLE` ou `MISSING`.
- **templateMatch**: snapshot imutável da classificação, gravado no `ProcessingResult`.

## Fluxos

### Administração (`orchestrator-api`)

| Método | Rota | Papel | Efeito |
| --- | --- | --- | --- |
| `POST` | `/v1/templates` | `OWNER` | Cria o template, opcionalmente já com o primeiro rascunho. Audita `TEMPLATE_CREATED` |
| `GET` | `/v1/templates?status=` | `OWNER`/`OPERATOR` | Lista os templates, com filtro opcional `ACTIVE`/`ARCHIVED` |
| `GET` | `/v1/templates/{templateId}` | `OWNER`/`OPERATOR` | Devolve o template com todas as versões |
| `PUT` | `/v1/templates/{templateId}/draft` | `OWNER` | Cria ou substitui o rascunho. Audita `TEMPLATE_DRAFT_SAVED` |
| `POST` | `/v1/templates/{templateId}/versions/{version}/publish` | `OWNER` | Publica o rascunho. Audita `TEMPLATE_VERSION_PUBLISHED` |
| `POST` | `/v1/templates/{templateId}/archive` | `OWNER` | Arquiva o template (idempotente). Audita `TEMPLATE_ARCHIVED` |
| `POST` | `/v1/templates/classify` | `OWNER`/`OPERATOR` | Dry-run: classifica um `text` sem criar job nem gravar nada |

Os erros seguem o envelope padrão: `VALIDATION_ERROR` 400, `AUTHORIZATION_ERROR` 403, `NOT_FOUND` 404 e `CONFLICT` 409 (nome duplicado, transição inválida ou revisão concorrente). Os eventos de auditoria usam `aggregateType = TEMPLATE`.

### Classificação no worker

1. A pipeline genérica produz o `ProcessingOutcome` (OCR, heurísticas, fallback LLM e consolidação).
2. `TemplateClassificationStage` lê `TEMPLATE_CLASSIFICATION_MODE`:
   - `disabled` (padrão): não faz nada, e o resultado sai idêntico ao do MVP;
   - `optional`: classifica e anexa `templateMatch`, inclusive quando o status é `UNKNOWN` ou `AMBIGUOUS`;
   - `required`: com `UNKNOWN` ou `AMBIGUOUS`, lança `FatalFailureError` (metadados `templateStatus` e `templateReason`). O job vai para `FAILED` e o evento para a DLQ. Depois de cadastrar ou publicar o template, o replay da DLQ reprocessa o documento.
3. Se faltar algum campo obrigatório, entra o warning `TEMPLATE_REQUIRED_FIELD_MISSING` e o job vira `PARTIAL` pela `ProcessingOutcomePolicy`.
4. `ProcessingResultEntity` copia o `templateMatch`, e `GET /v1/parsing/jobs/{jobId}/result` o expõe quando ele existe.
5. A métrica `worker.template_classification.completed` é registrada com a tag `status`.

No modo `real`, o worker lê a coleção `templates` com `MongoTemplateRepository`. No modo `memory`, cada processo tem seu próprio repositório em memória, então templates cadastrados pela API não chegam ao worker. Para testar o fluxo de ponta a ponta, use o modo `real`.

## Regras de negócio

- `compatibilityKey` continua sendo `hash + requestedMode + pipelineVersion + outputVersion`. A classificação nunca entra na chave.
- Um resultado reaproveitado (deduplicado) copia o `templateMatch` do job de origem, ou seja, a classificação da época. Para reclassificar com o catálogo atual, use `forceReprocess`.
- O snapshot guarda `templateId` e `templateVersion`. Publicar uma versão nova não altera resultados antigos.
- Os agregados `Document`, `ProcessingJob` e `JobAttempt` e a mensagem de fila não carregam `templateId`. A classificação é uma propriedade do resultado.
- `criticalFieldFindings` e `checkboxFindings` continuam sendo heurísticas internas da pipeline e não substituem as definições de template.

## Persistência

Coleção `templates` com as versões embutidas, gravada com concorrência otimista (`revision`), índice único em `templateId` e em `nameKey`. O schema completo está em [database-schemas.md](../database-schemas.md#templates).

## Fora do escopo (por enquanto)

- Serviço administrativo separado: a ligação fica na API até haver motivo para extrair (ver ADR).
- Matching por layout/imagem ou por LLM: só âncoras de texto.
- Templates por página ou por região, tabelas e campos repetidos.
- Escolha manual de template no upload.
