# ADR 0001: Ativar o contexto Template Management

- Status: aceito (aprovado pelo Eduardo em 2026-12-18). O [ADR 0004](0004-template-dirige-a-leitura.md) muda os itens 5 e 7, e o [ADR 0005](0005-remover-llm-e-classificacao.md) remove os itens 4 e 6
- Data: 2026-12-17

## Contexto

`docs/ddd/05-template-management.md` deixava o contexto inativo no MVP e listava o mínimo
para ativá-lo: `TemplateDefinition` versionado, regras de matching persistidas, definições
de campos e checkboxes por versão, classificação auditável e fallback para a pipeline
genérica quando a classificação for inconclusiva. Os requisitos fechados
(`parser_documental_requisitos_fechados.md`) pedem ainda que, com templates ativos, um
documento que não bate com nenhum template seja marcado como desconhecido e retorne um
erro padronizado para análise posterior.

## Decisões

1. **Contexto próprio em `packages/template-management`.** Domínio, casos de uso, portas
   e adapters (memória e MongoDB) ficam no pacote, sem NestJS. Os apps só fazem a ligação.
   Nada de template entra em `document-processing-domain`.

2. **Administração na `orchestrator-api` por enquanto.** O context map previa um serviço
   administrativo futuro. Criar um terceiro serviço agora traria deploy, fila e config sem
   ganho real para um projeto single-tenant. Os endpoints ficam em
   `/v1/templates` num controller separado e chamam só os casos de uso do pacote, então
   extrair um serviço depois é mover a ligação, não reescrever o domínio.

3. **Ciclo de vida.** `Template` (ACTIVE | ARCHIVED) com versões numeradas
   (DRAFT → PUBLISHED → DEPRECATED). No máximo um rascunho e uma versão publicada por vez.
   Publicar um rascunho deprecia a publicada anterior. Versões publicadas são imutáveis.
   Escrita só para `OWNER`; leitura para `OWNER` e `OPERATOR`.

4. **Matching por âncoras de texto sobre o payload consolidado.** Cada versão tem
   `requiredAnchors` (todas precisam aparecer), `optionalAnchors` (formam o score) e
   `minScore`. A comparação ignora caixa, acentos e espaços repetidos. Empate no melhor
   score entre templates diferentes é `AMBIGUOUS`. A classificação roda depois do OCR e
   do fallback, porque precisa do texto.

5. **Extração de campos e checkboxes por rótulo.** Campos (`TEXT`, `DATE`, `NUMBER`) são
   lidos no formato `Rótulo: valor` (com aliases). Checkboxes leem os marcadores que a
   pipeline já produz (`Rótulo: [marcado]`, `[desmarcado]`). `[ilegivel]` e
   `[manuscrito]` viram status do campo, não valor.

6. **Ativação por `TEMPLATE_CLASSIFICATION_MODE` no worker**, com padrão `disabled`:
   - `disabled`: pipeline genérica sem mudança nenhuma (contratos e testes atuais intactos);
   - `optional`: anexa `templateMatch` ao resultado, inclusive `UNKNOWN`, sem mudar o status do job;
   - `required`: `UNKNOWN`/`AMBIGUOUS` vira `FatalFailureError` com `templateStatus` nos
     metadados, ou seja, job `FAILED` e evento na DLQ. Depois de cadastrar o template, o
     replay da DLQ reprocessa o documento.

   Campo obrigatório ausente, ilegível ou inválido gera o warning
   `TEMPLATE_REQUIRED_FIELD_MISSING`. Pela política existente, o job vira `PARTIAL`.

7. **`compatibilityKey` não muda.** O resultado guarda um snapshot imutável
   (`templateId`, `templateVersion`, `templateName`, status, score, campos, checkboxes).
   Um resultado reaproveitado mostra a classificação da época em que foi processado. Para
   reclassificar com o catálogo atual, use `forceReprocess`. Isso respeita a regra de não
   sobrecarregar a chave com semântica de template.

8. **Persistência.** Coleção `templates` com as versões embutidas, gravada por troca
   otimista (`revision`) para não perder edições concorrentes. `processing_results` ganha o
   campo opcional `templateMatch`.

## Consequências

- O contrato externo cresce só de forma opcional (`templateMatch` em `GET /result`) e
  ganha os endpoints `/v1/templates`.
- O worker passa a ler a coleção `templates` quando o modo não é `disabled`.
- O `docs/ddd/05-template-management.md` foi reescrito para descrever o contexto ativo.
