# Database Schemas

Modelagem logica inicial para implementacao futura em MongoDB. Os nomes abaixo representam colecoes, mas foram organizados em formato de tabela para facilitar desenho, revisao e futura traducao para ODM ou migrations.

## `documents`

| Campo | Tipo | Obrigatorio | Descricao |
| --- | --- | --- | --- |
| `_id` | `ObjectId` | Sim | Identificador interno do documento |
| `documentId` | `string` | Sim | ID publico do documento |
| `hash` | `string` | Sim | Hash SHA-256 do binario original |
| `originalFileName` | `string` | Nao | Nome original do arquivo enviado. Removido junto com o original |
| `mimeType` | `string` | Sim | MIME validado na ingestao |
| `fileSizeBytes` | `number` | Sim | Tamanho bruto do arquivo |
| `pageCount` | `number` | Sim | Quantidade de paginas identificada |
| `sourceType` | `string` | Sim | Origem do documento, ex.: `MULTIPART` |
| `storageBucket` | `string` | Nao | Bucket privado no storage. Removido depois que o arquivo e apagado |
| `storageObjectKey` | `string` | Nao | Chave do objeto original. Removida junto com o bucket |
| `storageVersionId` | `string` | Nao | Versao do objeto no storage |
| `retentionUntil` | `date` | Sim | Prazo do original. Um novo envio do arquivo recomeca a contagem |
| `originalDeletedAt` | `date` | Nao | Quando o original passou do prazo e foi marcado para exclusao |
| `revision` | `number` | Nao | Muda a cada escrita. Sem o campo, vale 0 |
| `createdAt` | `date` | Sim | Data de criacao |
| `updatedAt` | `date` | Sim | Data de atualizacao |

Indices sugeridos: `documentId` unico, `hash`, `createdAt`, `originalDeletedAt + retentionUntil`. Sem TTL: o registro fica, e so o worker apaga o arquivo.

## `processing_jobs`

| Campo | Tipo | Obrigatorio | Descricao |
| --- | --- | --- | --- |
| `_id` | `ObjectId` | Sim | Identificador interno do job |
| `jobId` | `string` | Sim | ID publico do job |
| `documentId` | `string` | Sim | Referencia ao documento |
| `requestedMode` | `string` | Sim | Modo de processamento solicitado |
| `status` | `string` | Sim | Estado do job |
| `priority` | `string` | Sim | Prioridade logica do job |
| `queueName` | `string` | Sim | Fila de processamento |
| `reusedResult` | `boolean` | Sim | Indica reaproveitamento sem reprocessamento |
| `forceReprocess` | `boolean` | Sim | Indica bypass da idempotencia |
| `pipelineVersion` | `string` | Sim | Versao planejada da pipeline para o job |
| `outputVersion` | `string` | Sim | Versao planejada do contrato de saida |
| `sourceJobId` | `string` | Nao | Job original quando houve reaproveitamento |
| `sourceResultId` | `string` | Nao | Resultado original quando houve reaproveitamento |
| `reprocessOfJobId` | `string` | Nao | Job anterior reprocessado |
| `template` | `object` | Nao | Template escolhido no envio (ADR 0004): `templateId` e `templateVersion`. Nao muda durante o job |
| `requestedBy` | `object` | Sim | Identidade resumida do solicitante |
| `errorCode` | `string` | Nao | Codigo de erro padronizado |
| `errorMessage` | `string` | Nao | Mensagem funcional ou tecnica |
| `warnings` | `array<string>` | Nao | Warnings de execucao |
| `acceptedAt` | `date` | Sim | Momento de aceite da requisicao |
| `queuedAt` | `date` | Nao | Momento de publicacao em fila |
| `startedAt` | `date` | Nao | Momento de inicio de processamento |
| `finishedAt` | `date` | Nao | Momento final do job |
| `createdAt` | `date` | Sim | Data de criacao |
| `updatedAt` | `date` | Sim | Data de atualizacao |

Indices: `jobId` unico, `documentId`, `requestedMode`, `pipelineVersion`, `acceptedAt` + `jobId` e `status` + `acceptedAt` + `jobId`. Os dois ultimos, em ordem decrescente, servem a lista paginada de jobs.

## `job_attempts`

| Campo | Tipo | Obrigatorio | Descricao |
| --- | --- | --- | --- |
| `_id` | `ObjectId` | Sim | Identificador interno da tentativa |
| `attemptId` | `string` | Sim | ID publico da tentativa |
| `jobId` | `string` | Sim | Job relacionado |
| `attemptNumber` | `number` | Sim | Sequencia da tentativa |
| `pipelineVersion` | `string` | Sim | Versao da pipeline |
| `fallbackUsed` | `boolean` | Sim | Indica uso de fallback |
| `promptVersion` | `string` | Nao | Versao do prompt usado |
| `modelVersion` | `string` | Nao | Versao do modelo usado |
| `normalizationVersion` | `string` | Nao | Versao das regras de normalizacao |
| `startedAt` | `date` | Nao | Inicio da tentativa |
| `finishedAt` | `date` | Nao | Fim da tentativa |
| `latencyMs` | `number` | Nao | Latencia fim a fim da tentativa |
| `status` | `string` | Sim | Estado da tentativa |
| `errorCode` | `string` | Nao | Codigo de falha da tentativa |
| `errorDetails` | `object` | Nao | Detalhes tecnicos de falha |
| `createdAt` | `date` | Sim | Data de criacao |

Indices sugeridos: `attemptId` unico, `jobId`, `status`, `pipelineVersion`.

## `processing_results`

| Campo | Tipo | Obrigatorio | Descricao |
| --- | --- | --- | --- |
| `_id` | `ObjectId` | Sim | Identificador interno do resultado |
| `resultId` | `string` | Sim | ID publico do resultado |
| `jobId` | `string` | Sim | Job que gerou o resultado |
| `documentId` | `string` | Sim | Documento processado |
| `compatibilityKey` | `string` | Sim | Chave oficial de idempotencia para lookup e reaproveitamento compativel |
| `status` | `string` | Sim | Resultado final persistido: `COMPLETED` ou `PARTIAL` |
| `requestedMode` | `string` | Sim | Modo pedido para o job relacionado |
| `outputVersion` | `string` | Sim | Versao do contrato de saida |
| `pipelineVersion` | `string` | Sim | Versao da pipeline |
| `promptVersion` | `string` | Nao | Versao do prompt |
| `modelVersion` | `string` | Nao | Versao do modelo |
| `normalizationVersion` | `string` | Nao | Versao das regras de normalizacao |
| `engineUsed` | `string` | Sim | Engine principal vencedora |
| `confidence` | `number` | Sim | Score global do documento |
| `totalLatencyMs` | `number` | Sim | Latencia fim a fim |
| `warnings` | `array<string>` | Nao | Warnings funcionais |
| `payload` | `string` | Nao | Texto consolidado com marcacoes semanticas |
| `templateMatch` | `object` | Nao | Snapshot imutavel do que o template leu. Existe quando o envio escolheu um template (`SELECTED`, ADR 0004) ou quando o worker classificou o texto, com `TEMPLATE_CLASSIFICATION_MODE` diferente de `disabled` (ADR 0001). Campos: `status` (`SELECTED`, `MATCHED`, `UNKNOWN`, `AMBIGUOUS`), `reason?`, `templateId?`, `templateName?`, `templateVersion?`, `score?`, `matchedAnchors?`, `fields[]` (na classificacao), `points[]` e `summary` (com template escolhido), `missingRequired[]`, `classifiedAt` (ISO). Resultado reaproveitado copia o snapshot do job de origem |
| `createdAt` | `date` | Sim | Data de criacao |
| `updatedAt` | `date` | Sim | Data de atualizacao |

A `compatibilityKey` e `hash + requestedMode + pipelineVersion + outputVersion`, mais `templateId + templateVersion` quando o template foi escolhido no envio. A classificacao do texto nao participa.

Indices sugeridos: `resultId` unico, `jobId`, `documentId`, `status`, `compatibilityKey + createdAt`, `pipelineVersion`, `createdAt`.

Cada item de `templateMatch.points[]` tem `key`, `label`, `kind` (`FIELD`, `QUESTION`), `required`, `status` (`CERTAIN`, `DOUBTFUL`, `UNREAD`), `blank`, `value?`, `rawValue?`, `candidates?`, `confidence?`, `engine?`, `warnings[]`, `reason?` e `cropArtifactId?` (a imagem do ponto em `page_artifacts`; a API devolve `cropUrl` no lugar). `summary` tem `total`, `certain`, `doubtful` e `unread`.

## `page_artifacts`

| Campo | Tipo | Obrigatorio | Descricao |
| --- | --- | --- | --- |
| `_id` | `ObjectId` | Sim | Identificador interno do artefato |
| `artifactId` | `string` | Sim | ID publico do artefato |
| `documentId` | `string` | Sim | Documento relacionado |
| `jobId` | `string` | Sim | Job relacionado |
| `pageNumber` | `number` | Nao | Pagina de origem |
| `artifactType` | `string` | Sim | Ex.: `RENDERED_IMAGE`, `OCR_JSON`, `MASKED_TEXT`, `POINT_CROP` |
| `storageBucket` | `string` | Sim | Bucket do artefato |
| `storageObjectKey` | `string` | Sim | Chave do objeto no storage |
| `storageVersionId` | `string` | Nao | Versao do objeto |
| `mimeType` | `string` | Sim | MIME do artefato |
| `checksum` | `string` | Nao | Hash do artefato |
| `metadata` | `object` | Nao | Metadados livres por tipo |
| `retentionUntil` | `date` | Sim | Data limite de retencao do artefato |
| `createdAt` | `date` | Sim | Data de criacao |

Indices sugeridos: `artifactId` unico, `documentId`, `jobId + createdAt`, `pageNumber`, `artifactType`, TTL em `retentionUntil`.

`POINT_CROP` e a imagem de um ponto em duvida ou nao lido. O arquivo fica no bucket `<MINIO_BUCKET_ORIGINALS>-crops`, que apaga cada objeto depois de 30 dias, o mesmo prazo do registro.

## `audit_events`

| Campo | Tipo | Obrigatorio | Descricao |
| --- | --- | --- | --- |
| `_id` | `ObjectId` | Sim | Identificador interno do evento |
| `eventId` | `string` | Sim | ID publico do evento |
| `eventType` | `string` | Sim | Tipo do evento auditavel |
| `aggregateType` | `string` | Nao | Tipo do agregado afetado |
| `aggregateId` | `string` | Nao | ID do agregado afetado |
| `actor` | `object` | Nao | Quem executou a acao |
| `traceId` | `string` | Nao | Identificador de rastreio |
| `metadata` | `object` | Nao | Metadados operacionais |
| `redactedPayload` | `object` | Nao | Payload auditavel sem PII em claro |
| `createdAt` | `date` | Sim | Momento do evento |
| `retentionUntil` | `date` | Sim | Data limite de retencao do evento |

Indices sugeridos: `eventId` unico, `eventType`, `aggregateType + aggregateId`, `traceId`, TTL em `retentionUntil`.

## `dead_letter_events`

| Campo | Tipo | Obrigatorio | Descricao |
| --- | --- | --- | --- |
| `_id` | `ObjectId` | Sim | Identificador interno do evento DLQ |
| `dlqEventId` | `string` | Sim | ID publico do evento |
| `jobId` | `string` | Nao | Job relacionado |
| `attemptId` | `string` | Nao | Tentativa relacionada |
| `queueName` | `string` | Nao | Fila de origem |
| `routingKey` | `string` | Nao | Routing key da mensagem |
| `messageId` | `string` | Nao | ID da mensagem original |
| `reasonCode` | `string` | Sim | Codigo padronizado do motivo |
| `reasonMessage` | `string` | Sim | Resumo do erro |
| `retryCount` | `number` | Sim | Quantidade de tentativas anteriores |
| `payloadSnapshot` | `object` | Nao | Payload sanitizado da mensagem |
| `firstSeenAt` | `date` | Sim | Primeira ocorrencia |
| `lastSeenAt` | `date` | Sim | Ultima ocorrencia |
| `replayedAt` | `date` | Nao | Momento de replay manual |
| `resolvedAt` | `date` | Nao | Momento de encerramento |
| `retentionUntil` | `date` | Sim | Data limite de retencao do evento |

Indices sugeridos: `dlqEventId` unico, `jobId`, `traceId`, `reasonCode`, `lastSeenAt`, TTL em `retentionUntil`.

## `telemetry_events`

Colecao de leitura operacional para logs, metricas e spans correlacionados por job.

| Campo | Tipo | Obrigatorio | Descricao |
| --- | --- | --- | --- |
| `_id` | `ObjectId` | Sim | Identificador interno do evento |
| `telemetryEventId` | `string` | Sim | ID publico do evento |
| `kind` | `string` | Sim | `log`, `metric` ou `span` |
| `serviceName` | `string` | Sim | Servico emissor |
| `traceId` | `string` | Nao | Correlacao distribuida |
| `jobId` | `string` | Nao | Job relacionado |
| `documentId` | `string` | Nao | Documento relacionado |
| `attemptId` | `string` | Nao | Tentativa relacionada |
| `operation` | `string` | Nao | Operacao de negocio ou nome do stage |
| `occurredAt` | `date` | Sim | Momento do evento |
| `retentionUntil` | `date` | Sim | Data limite de retencao |
| `level` | `string` | Nao | Nivel do log, quando `kind=log` |
| `message` | `string` | Nao | Mensagem estruturada, quando `kind=log` |
| `data` | `object` | Nao | Dados redigidos do log, quando `kind=log` |
| `metricName` | `string` | Nao | Nome da metrica, quando `kind=metric` |
| `metricType` | `string` | Nao | `counter`, `gauge` ou `histogram`, quando `kind=metric` |
| `value` | `number` | Nao | Valor da metrica, quando `kind=metric` |
| `unit` | `string` | Nao | Unidade opcional da metrica |
| `tags` | `object` | Nao | Tags da metrica, quando `kind=metric` |
| `spanName` | `string` | Nao | Nome do span, quando `kind=span` |
| `attributes` | `object` | Nao | Atributos do span, quando `kind=span` |
| `startedAt` | `date` | Nao | Inicio do span, quando `kind=span` |
| `endedAt` | `date` | Nao | Fim do span, quando `kind=span` |
| `status` | `string` | Nao | `ok` ou `error`, quando `kind=span` |
| `errorMessage` | `string` | Nao | Resumo do erro do span |

Indices sugeridos: `telemetryEventId` unico, `jobId + occurredAt`, `traceId + occurredAt`, `attemptId + occurredAt`, `serviceName + occurredAt`, TTL em `retentionUntil`.

## Leitura operacional por job

Os endpoints internos da `orchestrator-api` leem estas colecoes para montar o contexto operacional:

- `GET /v1/ops/jobs/{jobId}/context`
- `GET /ops/jobs/{jobId}`

O read path agrega `processing_jobs`, `job_attempts`, `processing_results`, `audit_events`, `dead_letter_events`, `page_artifacts` e `telemetry_events`.

As previas de artefatos sao calculadas em leitura e devem excluir `rawText`, `rawPayload`, `promptText` e `responseText` do payload retornado.

## `templates`

Colecao do contexto `Template Management` (ADR 0001), mantida por `document_parser.templates` (`MongoTemplateRepository`). A API escreve (`/v1/templates`); o worker so le os templates publicados para classificar.

| Campo | Tipo | Obrigatorio | Descricao |
| --- | --- | --- | --- |
| `_id` | `ObjectId` | Sim | Identificador interno |
| `templateId` | `string` | Sim | ID publico do template |
| `name` | `string` | Sim | Nome exibido (ate 120 caracteres) |
| `nameKey` | `string` | Sim | Nome normalizado sem caixa/acento, usado para unicidade |
| `description` | `string` | Nao | Descricao livre |
| `documentType` | `string` | Nao | Tipo de documento informado pelo cadastro |
| `status` | `string` | Sim | `ACTIVE` ou `ARCHIVED` |
| `versions` | `array<object>` | Sim | Versoes embutidas: `version`, `status` (`DRAFT`, `PUBLISHED`, `DEPRECATED`), `matchingRules` (`requiredAnchors`, `optionalAnchors`, `minScore`), `stages[]` na ordem da leitura (`stage` `render`/`clean`/`align`/`read`/`check`; as tres primeiras tem `engine` e `params`: `dpi` em `render`, `size` em `clean`, `minAnchors` e `anchors[]` com `text`, `page` e `at` em `align`), `defaultRead[]` (motor padrao, com `engine` e `params`), `fields[]` (`key`, `label`, `aliases?`, `type` `TEXT`/`DATE`/`NUMBER`, `required`, `position?` e `read?`, este com `engine` `tesseract` e `params`: `language`, `singleLine` e `allowedCharacters?`), `questions[]` (`key`, `label`, `required`, `multiple`, `read?` com `engine` `ink` e `params`, `options[]` com `value` e `position` em fracao da pagina), `createdAt`, `updatedAt`, `publishedAt?`, `deprecatedAt?` |
| `revision` | `number` | Sim | Revisao para concorrencia otimista (update filtra pela revisao anterior) |
| `createdAt` | `date` | Sim | Data de criacao |
| `updatedAt` | `date` | Sim | Data de atualizacao |
| `archivedAt` | `date` | Nao | Data de arquivamento |

Invariantes: no maximo uma versao `DRAFT` e uma `PUBLISHED` por template; versoes publicadas nao mudam (nova regra = novo draft + publicacao). Nao ha colecao separada para versoes.

Indices: `templateId` unico, `nameKey` unico.
