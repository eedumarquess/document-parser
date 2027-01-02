# Document Parser

Parser documental assíncrono para fichas clínicas: recebe um PDF ou uma imagem, faz OCR, devolve o texto consolidado e, com templates, os campos e as respostas de marcar.

Feito em Python 3.12 com FastAPI, RabbitMQ, MongoDB, MinIO, Poppler e Tesseract.

**Para usar o sistema, leia o [manual do usuário](docs/manual-do-usuario.md).**

> **Limitações atuais:** a detecção de manuscrito e checkbox e o fallback para LLM existem na pipeline, mas só são acionados por marcadores de teste no texto, não por documentos reais.

## Rodar

Só com Docker:

```bash
docker compose up --build
```

Depois abra `http://localhost:3000` e envie um documento, como [docs/manual/ficha-exemplo.pdf](docs/manual/ficha-exemplo.pdf). Pelo terminal (precisa do [uv](https://docs.astral.sh/uv/)):

```bash
uv run python scripts/smoke.py
uv run python scripts/smoke.py caminho/arquivo.pdf
```

| O quê | Onde |
| --- | --- |
| Interface web | `http://localhost:3000` |
| Swagger UI | `http://localhost:3000/docs` |
| OpenAPI | `http://localhost:3000/docs-json` |
| Health | `http://localhost:3000/health` |
| RabbitMQ | `http://localhost:15672` (`guest`/`guest`) |
| MinIO | `http://localhost:9001` (`minio`/`minio123`) |

Porta ocupada? Mude só ela: `RABBITMQ_PORT=5673 docker compose up`. As outras são `API_PORT`, `MONGODB_PORT`, `RABBITMQ_UI_PORT`, `MINIO_HOST_PORT` e `MINIO_UI_PORT`.

Este `docker-compose.yml` é só para desenvolvimento: usa senhas padrão e abre as portas do banco e da fila. Para um servidor, use o de [`deploy/`](deploy/), explicado em [docs/producao.md](docs/producao.md).

### Desenvolver com reload

No Windows, o script sobe a infraestrutura no Docker (direto ou pelo WSL) e abre a API e o worker em dois terminais:

```powershell
Copy-Item .env.example .env
.\start-dev.ps1
```

Em outros sistemas:

```bash
cp .env.example .env
docker compose up -d --wait mongodb rabbitmq minio
uv run --env-file .env watchfiles document_parser.api.__main__.main src
uv run --env-file .env watchfiles document_parser.worker.__main__.main src
```

Fora do Docker, a API usa `pdfinfo` e o worker usa `pdftoppm` (Poppler) e `tesseract` com o idioma `por`. Se não estiverem no `PATH`, aponte `PDFINFO_BINARY`, `PDFTOPPM_BINARY` e `TESSERACT_BINARY`.

## Como funciona

```mermaid
flowchart LR
  cliente([Cliente]) -->|upload| api[API]
  api -->|original| minio[(MinIO)]
  api -->|job + outbox| mongo[(MongoDB)]
  api -->|dispatcher| fila[[RabbitMQ]]
  fila --> worker[Worker]
  worker -->|OCR, heurísticas, LLM| worker
  worker -->|resultado| mongo
  fila -.->|retry 2s, 4s, 8s| fila
  worker -.->|falha final| dlq[Dead letters]
  dlq -.->|replay| api
```

1. A API valida tipo, tamanho (50 MB) e número de páginas (10), calcula o hash e guarda o original por 30 dias. Depois disso o worker apaga o arquivo, e o registro e o resultado ficam.
2. Documento, job, tentativa e mensagem são gravados na mesma transação (*transactional outbox*). Um dispatcher publica a mensagem na fila.
3. O worker renderiza as páginas, faz o OCR e avalia a qualidade: palavras duvidosas ou tinta sem texto deixam o resultado `PARTIAL`. Os trechos que a pipeline marca como duvidosos vão para o LLM, com e-mails, telefones e CPFs mascarados (veja as limitações acima).
4. O resultado termina como `COMPLETED` ou `PARTIAL` (com `warnings`). Falhas transitórias são repetidas. As definitivas viram dead letters, que podem ser reprocessadas.
5. O mesmo documento, com as mesmas versões, modo e template escolhido, reaproveita o resultado anterior. `forceReprocess=true` ignora o reaproveitamento.

### Código

```text
src/document_parser/
  kernel/          erros, auditoria, observabilidade, redação e retenção
  processing/      job, tentativa, resultado, retry, chave de compatibilidade e portas
  templates/       templates versionados, classificação, campos, perguntas e placar
  infrastructure/  MongoDB, RabbitMQ, MinIO, Poppler, Tesseract, imagens e versões em memória
  api/             casos de uso da API; as rotas ficam em api/http, e a interface web em api/http/web
  worker/          consumo da fila, extração (extraction/), leitura com template (reading/) e LLM (llm/)
  measurement/     comando que compara a leitura com um gabarito
  drawing/         comando que desenha os pontos de um template sobre a página
examples/          template pronto da ficha clínica, para cadastrar pela interface ou pela API
tests/             domain, application, contracts e e2e
```

As decisões estão em [docs/adr](docs/adr), e os contextos do domínio em [docs/ddd](docs/ddd/00-context-map.md).

## API

| Rota | O que faz |
| --- | --- |
| `POST /v1/parsing/jobs` | Envia o documento (`multipart/form-data`: `file` e, se quiser, `templateId`) |
| `GET /v1/parsing/jobs` | Lista os jobs, do mais novo para o mais antigo (`status`, `limit` e `cursor`) |
| `GET /v1/parsing/jobs/{jobId}` | Status do job |
| `GET /v1/parsing/jobs/{jobId}/result` | Texto consolidado, confiança e avisos |
| `GET /v1/parsing/jobs/{jobId}/points/{pointKey}/crop` | Imagem de um ponto em dúvida ou não lido, por 30 dias |
| `POST /v1/parsing/jobs/{jobId}/reprocess` | Processa de novo o mesmo documento |
| `POST /v1/parsing/dead-letters/{dlqEventId}/replay` | Reprocessa uma falha definitiva |
| `GET /v1/ops/jobs/{jobId}/context` | Histórico completo do job, com dados sensíveis redigidos |
| `GET /ops/jobs/{jobId}` | O mesmo histórico em um painel HTML |
| `/v1/templates` | Cadastro, publicação e teste de templates |

Headers opcionais: `x-role` (`OWNER`, o padrão, ou `OPERATOR`, que só lê), `x-actor-id` e `x-trace-id`.

### Templates

Um template diz quais campos separar do texto. Há dois jeitos de usar:

- **Escolher no envio:** mande o `templateId`. O documento é lido com a versão publicada naquele momento, sem LLM. Lê os campos pelo rótulo ou pela posição na página, responde perguntas de marcar pela posição de cada opção, corrige folhas tortas ou deslocadas pelos rótulos impressos, e diz o que saiu em dúvida. O template também pode mudar a ordem das etapas, limpar a imagem e escolher a resolução. Publicar outra versão provoca uma leitura nova no próximo envio. Há um exemplo pronto, com seis campos impressos e as 49 perguntas de uma ficha clínica, em [examples/ficha-clinica.json](examples/ficha-clinica.json).
- **Deixar o worker reconhecer** o documento por palavras-âncora. Vem desligado e é controlado por `TEMPLATE_CLASSIFICATION_MODE`:
  - `disabled` (padrão): não classifica;
  - `optional`: o resultado ganha `templateMatch`;
  - `required`: um documento sem template falha e vai para as dead letters. Depois de cadastrar o template, faça o replay.

Detalhes em [docs/ddd/05-template-management.md](docs/ddd/05-template-management.md).

### Interface web

Envia documentos, acompanha a leitura, mostra o que precisa ser conferido, lista o histórico, repete leituras e administra os templates. São arquivos HTML, CSS e JavaScript em `api/http/web`, servidos pela própria API em `/` e `/static`, sem Node, sem build e sem nada de fora. Uso no [manual](docs/manual-do-usuario.md#enviar-um-documento).

![Resultado com o placar, os obrigatórios sem resposta e a primeira dúvida](docs/manual/resultado.png)

## Configuração

O [`.env.example`](.env.example) lista todas as variáveis. As principais:

| Variável | Uso |
| --- | --- |
| `DOCUMENT_PARSER_RUNTIME_MODE` | `memory` (padrão, para testes: API e worker não se enxergam) ou `real` |
| `OPENROUTER_API_KEY` + `OPENROUTER_MODEL` | LLM pelo OpenRouter |
| `HUGGINGFACE_API_KEY` + `HUGGINGFACE_MODEL` | LLM pelo Hugging Face |
| `ORIGINAL_CLEANUP_INTERVAL_MS` | De quanto em quanto tempo o worker apaga os originais vencidos (padrão: 1 hora) |
| `OBSERVABILITY_MODE` | `local` ou `otlp` (com `OTEL_EXPORTER_OTLP_ENDPOINT`) |
| `ENABLE_DEV_CONVENIENCE_ENDPOINTS` | `true` liga `POST /v1/dev/parsing/jobs/submit-and-wait`, que envia e espera o resultado |

Sem chave de LLM, o worker usa uma heurística local.

## Testes

```bash
uv run ruff check
uv run ruff format --check
uv run mypy
uv run pytest
```

Os testes com serviços e binários reais são opcionais:

```bash
docker compose up -d --wait mongodb rabbitmq minio
RUN_REAL_INFRA_TESTS=true RUN_NATIVE_PDF_TESTS=true uv run pytest
```

### Medir a leitura

Compara uma pasta de documentos com um gabarito, sem subir API, fila ou banco:

```bash
uv run python -m document_parser.measurement template.json pasta gabarito.json
```

O formato do gabarito e o uso com Docker estão no [manual](docs/manual-do-usuario.md#medir-a-leitura-com-um-gabarito). O repositório é público: deixe documentos reais fora dele.

### Conferir as posições de um template

Desenha cada ponto sobre as páginas de um documento, sem subir API, fila ou banco:

```bash
uv run python -m document_parser.drawing template.json documento pasta-de-saida
```

O uso com Docker está no [manual](docs/manual-do-usuario.md#conferir-as-posições). As imagens mostram o documento: salve fora do repositório, que é público.

## Histórico

O projeto nasceu em NestJS e foi portado para Python em dezembro de 2026 ([ADR 0002](docs/adr/0002-migrar-para-python.md)). Mudanças em [docs/changelog.md](docs/changelog.md).
