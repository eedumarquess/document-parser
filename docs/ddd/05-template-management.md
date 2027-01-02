# DDD: Template Management

## Objetivo

Cadastrar e versionar modelos de documento (templates). Com eles, o worker lê os pontos de interesse do documento: campos e perguntas. O template é escolhido no envio ([ADR 0004](../adr/0004-template-dirige-a-leitura.md)). O sistema não descobre o template sozinho ([ADR 0005](../adr/0005-remover-llm-e-classificacao.md)).

O contexto foi ativado pelo [ADR 0001](../adr/0001-ativar-template-management.md). Antes disso, este documento só registrava que o contexto não existia no MVP.

## Onde mora no código

| Parte | Local | Papel |
| --- | --- | --- |
| Domínio | `templates/template.py`, `engines.py`, `engine_calls.py`, `stages.py`, `points.py`, `field_extractor.py`, `text_folding.py` | `TemplateRecord`/`TemplateVersion`, ciclo de vida, validação, motores e parâmetros aceitos, etapas e ordens possíveis, resposta e placar dos pontos e extrator de campos (funções puras) |
| Aplicação | `templates/use_cases.py`, `ports.py` | `TemplateAdministration` (criar, salvar rascunho, publicar, arquivar, consultar), `ChosenTemplates` (template escolhido no envio) |
| Persistência | `templates/repositories.py` | `InMemoryTemplateRepository` e `MongoTemplateRepository` (coleção `templates`) |
| Administração | `api/http/templates_api.py`, `api/template_administration.py` | Rotas HTTP `/v1/templates` e auditoria da API |
| Leitura | `worker/reading` (`TemplateReading`, `alignment`, `cleaning`, `InkEngine`, `TesseractEngine`, `PointCrops`) | Com template escolhido: prepara as páginas como o template pede, lê os pontos, decide o status e guarda a imagem de cada dúvida |
| Medição | `measurement` | Lê uma pasta com um template, publicado ou não, e compara cada ponto com o gabarito |
| Conferência | `drawing` | Desenha os campos com posição, as perguntas e as opções de um template, publicado ou não, sobre as páginas de um documento, onde o worker as leria |
| Snapshot | `TemplateMatchSnapshot` | Contrato do resultado, compartilhado entre API e worker |

Os caminhos são relativos a `src/document_parser/`. A API e o worker não reimplementam regra de template.

## Linguagem

- **Template**: modelo de documento com nome único (a comparação ignora caixa e acento). O status é `ACTIVE` ou `ARCHIVED`. Um template arquivado não pode ser escolhido no envio.
- **Versão**: definição numerada com `stages`, `defaultRead`, `fields` e `questions`. O status é `DRAFT`, `PUBLISHED` ou `DEPRECATED`. Pode existir no máximo um rascunho e uma versão publicada por template. Publicar um rascunho deprecia a versão publicada anterior. Versões publicadas são imutáveis.
- **Campo**: valor lido na sua posição (`page` e `box`) ou, sem ela, no formato `Rótulo: valor` (o rótulo aceita aliases). Os tipos são `TEXT`, `DATE` (normalizada para ISO) e `NUMBER` (formato pt-BR). No formato `Rótulo: valor`, o status é `FOUND`, `MISSING`, `ILLEGIBLE` (`[ilegivel]`) ou `INVALID`.
- **Pergunta**: respondida marcando uma ou mais opções (`multiple`). Cada opção tem um `value` e uma posição: `page` e `box` (esquerda, topo, direita e base, em fração da página).
- **Etapa**: passo da leitura, em `stages`: `render` (resolução do PDF), `clean` (filtro de mediana, opcional), `align` (acha a página pelos rótulos impressos; a que não encaixa não é lida), `read` e `check`. Cada uma declara do que precisa e o que entrega (`templates/stages.py`), e uma ordem impossível é recusada ao salvar. Só `clean` pode se repetir. `render`, `read` e `check` entram sozinhas quando não são listadas.
- **Motor**: recebe as imagens de um ponto e os parâmetros, e devolve valor, confiança e avisos. Qualquer aviso deixa o ponto em dúvida. O `ink` lê perguntas: mede a tinta dentro de cada opção (`threshold`) e procura um círculo em volta dela (`around`). O `tesseract` lê campos com posição (`language`, `singleLine`, `allowedCharacters`). O motor vem do `read` do ponto ou, na falta, do `defaultRead` do template, quando ele serve para aquele tipo de ponto.
- **Ponto**: a leitura de um campo ou pergunta. O status é `CERTAIN`, `DOUBTFUL` ou `UNREAD`, com `reason` nos dois últimos. `blank` é uma leitura certa.
- **Recorte**: imagem para conferir um ponto em dúvida ou não lido. A pergunta aparece com todas as opções, e o campo com posição, com o lugar dele. Quando não se sabe a posição, mostra a página inteira. Dura 30 dias.
- **templateMatch**: snapshot imutável do que o template leu, gravado no `ProcessingResult`. O status é `SELECTED` quando o template foi escolhido no envio.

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

Os erros seguem o envelope padrão: `VALIDATION_ERROR` 400, `AUTHORIZATION_ERROR` 403, `NOT_FOUND` 404 e `CONFLICT` 409 (nome duplicado, transição inválida ou revisão concorrente). Os eventos de auditoria usam `aggregateType = TEMPLATE`.

### Escolha no envio

1. `POST /v1/parsing/jobs` recebe `templateId`. `ChosenTemplates.choose` devolve a versão publicada, ou recusa: `404` se o template não existe, `409` se está arquivado ou sem versão publicada.
2. Template e versão ficam em `ProcessingJob.template` e não mudam durante o job, nem nas novas tentativas.
3. `TemplateReading` lê os pontos com a versão do job, mesmo que ela tenha sido substituída ou arquivada depois do envio. O status vem só dos pontos: todos certos é `COMPLETED`, algo lido é `PARTIAL` e nada lido é `FAILED`, sem nova tentativa. Também é `FAILED` quando nenhuma página encaixa.
4. Reprocessamento e replay escolhem de novo o mesmo template, na versão publicada no momento.

No modo `real`, o worker lê a coleção `templates` com `MongoTemplateRepository`. No modo `memory`, cada processo tem seu próprio repositório em memória, então templates cadastrados pela API não chegam ao worker. Para testar o fluxo de ponta a ponta, use o modo `real`.

## Regras de negócio

- `compatibilityKey` é `hash + requestedMode + pipelineVersion + outputVersion`, mais template e versão quando escolhidos no envio.
- Um resultado reaproveitado (deduplicado) copia o `templateMatch` do job de origem.
- O snapshot guarda `templateId` e `templateVersion`. Publicar uma versão nova não altera resultados antigos.
- Só `ProcessingJob` carrega o template escolhido. `Document`, `JobAttempt` e a mensagem de fila não carregam `templateId`.

## Persistência

Coleção `templates` com as versões embutidas, gravada com concorrência otimista (`revision`), índice único em `templateId` e em `nameKey`. O schema completo está em [database-schemas.md](../database-schemas.md#templates).

## Fora do escopo (por enquanto)

- Serviço administrativo separado: a ligação fica na API até haver motivo para extrair (ver ADR).
- Descobrir o template pelo texto ou pela imagem.
- Tabelas e campos repetidos.
