# ADR 0002: Migrar de NestJS para Python

- Status: aceito (aprovado pelo Eduardo em 2026-12-23)
- Data: 2026-12-23

## Contexto

A API e o worker eram dois apps NestJS em um monorepo `pnpm`, com cinco pacotes compartilhados.
O projeto é de portfólio, e os outros projetos do Eduardo na mesma área já usam Python com
FastAPI e `uv`. Manter duas stacks custa mais do que entrega.

## Decisões

1. **Um pacote Python, dois processos.** `document_parser` tem os pontos de entrada
   `python -m document_parser.api` e `python -m document_parser.worker` e uma única imagem
   Docker. Os cinco pacotes compartilhados viraram módulos (`kernel`, `processing`,
   `templates`, `infrastructure`).

2. **Sem framework de injeção de dependências.** As portas são `Protocol`s, os casos de uso
   são dataclasses que recebem as dependências no construtor, e `build_api`/`build_worker`
   fazem a ligação.

3. **Mesmo comportamento.** Rotas, filas, coleções e nomes de campos não mudaram. Antes de
   apagar o TypeScript, as duas versões rodaram o mesmo roteiro em modo `real` (upload,
   reaproveitamento, reprocessamento, retry, dead letter, replay, templates, contexto
   operacional e erros), inclusive com a API de uma e o worker da outra. Respostas,
   documentos no MongoDB e índices foram comparados campo a campo.

4. **Correções ficam para depois.** Os problemas conhecidos da versão antiga que não eram da
   própria stack foram mantidos e estão listados abaixo.

## Diferenças em relação à versão NestJS

- Campos opcionais vazios são omitidos. No modo `real`, a versão antiga gravava e devolvia `null`.
- `x-trace-id` vem em todas as respostas, inclusive em `/health` e nos erros.
- Rota inexistente e JSON malformado usam o mesmo envelope `{errorCode, message, metadata?}`.
- Reprocessar com `reason` ausente ou que não é texto devolve 400 em vez de 500.
- `POST /v1/templates/classify` aceita os 200 mil caracteres documentados. Antes, o limite de
  100 KB do Express barrava textos grandes.
- Nomes de arquivo com acento são guardados corretamente.
- `GET /ops/jobs/{jobId}` funciona no modo `real`. Antes, um `null` do MongoDB causava erro 500.
- Um worker iniciado com mensagens já na fila as consome. Antes, a primeira nunca recebia `ack`
  e o worker parava.
- Uma tentativa cuja publicação falhou volta a ser publicada. Antes, o lease gravado como
  `null` a deixava presa em `PUBLISH_PENDING`.
- A conexão com o RabbitMQ é refeita quando cai, e o dispatcher sobrevive a erros do banco.
- No desligamento, o worker espera a mensagem em andamento.
- O worker também exige `MINIO_BUCKET_ORIGINALS`.
- O campo `context` dos logs usa os nomes novos dos casos de uso (`SubmitDocument`, `ProcessJobMessage`).
- O índice `{jobId}` de `page_artifacts` não é mais criado, porque `{jobId, createdAt}` já o cobre.

## Problemas mantidos

- Um template com um único rótulo corta o valor do campo no primeiro `:` ou `-`.
- Um worker morto à força no meio de um job deixa o job em `PROCESSING`.
- `documents` tem `retentionUntil`, mas não tem índice TTL, e os originais no MinIO nunca são apagados.
- Erros 500 inesperados mostram a mensagem da exceção ao cliente.
- Quando o worker começa antes de a API registrar a publicação, o job pula o status `QUEUED` no histórico.

## Consequências

- O modo `real` e os dados existentes continuam válidos: as versões leem os documentos uma da outra.
- O código TypeScript fica só no histórico do Git.
