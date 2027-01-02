# AGENTS

## Projeto

Pacote Python `document_parser` com dois processos:

- API (`python -m document_parser.api`, FastAPI): recebe upload, valida documento, persiste, cria/reaproveita jobs, expoe status, resultado, contexto operacional e replay/reprocessamento.
- Worker (`python -m document_parser.worker`): consome fila, renderiza paginas, executa OCR, aplica heuristicas/fallback LLM e persiste resultado/artefatos.

Infra principal no modo `real`: `MongoDB`, `RabbitMQ` e `MinIO`.
Modo padrao local: `memory`.

## Modulos (`src/document_parser/`)

- `kernel`: erros, constantes, auditoria, observabilidade, redacao, retencao e serializacao.
- `processing`: ciclo de vida de `job/attempt/result`, retry, outbox, chave de compatibilidade e portas (`ports.py`).
- `templates`: contexto Template Management (ADR 0001): templates versionados, classificacao por ancoras, campos por rotulo, perguntas e placar dos pontos.
- `infrastructure`: adapters de `Mongo`, `RabbitMQ`, `MinIO`, `pdfinfo`, `pdftoppm` e `tesseract`, mais as versoes em memoria.
- `api`: casos de uso da API; `api/http` so traduz HTTP. `api/http/web` e a interface web (HTML, CSS e modulos ES, sem build), servida em `/` e `/static` por `web_interface.py`.
- `measurement`: comando que compara a leitura com um gabarito, sem API, fila ou banco. Usa a leitura do worker (`build_template_reading`) e os limites de envio da API, e nenhum outro modulo o importa.
- `drawing`: comando que desenha os pontos de um template sobre as paginas, sem API, fila ou banco. Usa as posicoes do worker (`open_sheets`), e nenhum outro modulo o importa.
- `worker`: casos de uso do worker; `extraction` e a pipeline de OCR/fallback, `reading` a leitura com template escolhido e os motores, `llm` os provedores.

## Limites

- `kernel`, `processing` e `templates` nao importam `infrastructure`, `api` nem `worker` (excecao: `templates/repositories.py`, que usa o MongoDB). `api` e `worker` nao se importam.
- Portas sao `Protocol`. Casos de uso recebem dependencias no construtor; a ligacao fica em `api/bootstrap.py` e `worker/bootstrap.py`.
- Registros herdam de `Record` (imutaveis; `evolve()` para copiar com mudancas; `camelCase` em Mongo, fila e HTTP).
- Testes por camada em `tests/`: `domain`, `application`, `contracts` e `e2e`.

## Invariantes importantes

- O fluxo assincrono usa `queue_publication_outbox`. Na API, jobs aceitos passam por `PUBLISH_PENDING` antes de `QUEUED`; nao publique direto do caso de uso.
- `x-role` aceita apenas `OWNER` e `OPERATOR`. Header ausente assume `OWNER`. Qualquer outro valor deve retornar `400 VALIDATION_ERROR`.
- A chave de compatibilidade define o reaproveitamento. Nao duplique essa regra fora de `processing/compatibility_key.py`.
- Template e versao entram na chave de compatibilidade so quando escolhidos no envio (`templateId`, ADR 0004). A classificacao do texto (ADR 0001) nunca entra.
- O template escolhido fica fixo no job (`JobRecord.template`): o retry le com a versao do envio; reprocessamento e replay usam a publicada no momento. Com ele, a leitura e a de `worker/reading` (`TemplateReading`): a classificacao e o fallback de LLM nao rodam, e so os pontos decidem o status.
- Uma duvida nunca sai como certa: qualquer aviso de motor deixa o ponto `DOUBTFUL`, com `reason`. Pergunta sem marca so e "em branco" quando o miolo de todas as opcoes esta limpo e nenhuma parece circulada. Os limites de `worker/reading/ink.py` foram medidos nas fichas: nao afrouxe sem medir de novo.
- Campo com `position` e lido pelo motor `tesseract` so no seu recorte; sem ela, por `Rotulo: valor`. Parametro de motor e lista fechada (`templates/engine_calls.py`): nunca aceite argumento livre de linha de comando.
- Campo so e "em branco" quando `worker/reading/writing.py` nao acha nenhuma tinta. OCR sem texto nao quer dizer vazio: com tinta no campo, o ponto sai `UNREAD` (`ILLEGIBLE`). Os limites desse arquivo e a confianca minima de `worker/reading/tesseract.py` foram medidos nas fichas: nao afrouxe sem medir de novo.
- Com a etapa `align`, pagina que nao encaixa nao e lida (`PAGE_NOT_ALIGNED`), nem os campos por rotulo. Os limites de `worker/reading/alignment.py` foram medidos nas fichas: nao afrouxe sem medir o erro nas posicoes lidas.
- A ordem das etapas vem de `stages`, com a validacao em `templates/stages.py`, onde cada etapa declara do que precisa. A lista fica gravada como foi enviada; as que faltam nao sao escritas no template. Com `clean`, cada pergunta e cada campo com posicao sao lidos tambem na pagina original: a limpeza pode resolver uma duvida, mas resposta que so ela da sai `DOUBTFUL`, e o recorte mostra a pagina original.
- Motores implementam `ReadingEngine` (`worker/reading/engine.py`). Nomes e parametros aceitos ficam em `templates/engines.py` e sao validados ao salvar o template.
- `examples/ficha-clinica.json` e o corpo pronto de `POST /v1/templates` para a ficha clinica. So pode ter o texto impresso do formulario, nunca dados de uma ficha preenchida.
- Imagem de ponto (`POINT_CROP`, `worker/reading/crops.py`) mostra dado de saude e nao pode ser mascarada: so sai pela rota da API, que audita cada abertura. Nunca exponha bucket, chave ou conteudo em erro, log ou contexto operacional. Falha ao guardar nao derruba a leitura.
- A lista de jobs pagina no repositorio (`JobRepository.list_page`) por cursor, na ordem `acceptedAt` + `jobId`. Nao use `list_all` em rota. O nome do arquivo pode identificar o paciente: nunca vai para log nem auditoria.
- A interface web nao carrega nada de fora, nao guarda o que foi lido (localStorage, cache) e so poe texto no DOM como texto (`h()` em `dom.js`, nunca `innerHTML`). Ponto `DOUBTFUL` aparece como sugestao a conferir. Codigo novo em `PointReason` ou `ExtractionWarning` precisa de traducao em `messages.js` (ha teste). O mesmo vale para mensagem nova de validacao de template (`TEMPLATE_RULES`).
- O editor de template mostra e devolve a definicao inteira, menos o que e da versao (`VERSION_KEYS` em `definition.js`). Campo novo na versao entra nessa lista; campo novo na definicao passa sozinho.
- Regra de template fica em `templates`; API e worker so ligam (`/v1/templates` e `templateId` na API, `TemplateReading` e `TemplateClassificationStage` no worker). `TEMPLATE_CLASSIFICATION_MODE` nasce `disabled`.
- O original e apagado 30 dias depois do ultimo envio (`processing/original_retention.py`). Quem cria job para um documento ja guardado muda `revision` com `replace_if_revision`, na mesma transacao: sem isso a limpeza pode apagar o arquivo de um job novo. Nunca use TTL em `documents`.
- `ProcessingResult` persistido e terminal so para `COMPLETED` ou `PARTIAL`.
- `PDF` nao deve ser tratado como texto UTF-8. A API conta paginas com `pdfinfo`; o worker renderiza com `pdftoppm` e faz OCR com `tesseract`.
- Nao reintroduza regex em buffer cru para contar paginas nem fallback textual em bytes de `PDF`.
- O contexto operacional nao deve expor `rawText`, `rawPayload`, `promptText` ou `responseText` crus. `previewText` precisa continuar redigido e seguro contra lixo binario.

## Comandos uteis

```bash
uv sync                      # sem uv no PATH: python -m uv sync
uv run ruff check
uv run ruff format
uv run mypy
uv run pytest
uv run pytest tests/domain
docker compose up --build    # tudo
docker compose up -d --wait mongodb rabbitmq minio
uv run python scripts/smoke.py
uv run python -m document_parser.measurement template.json pasta gabarito.json
uv run python -m document_parser.drawing template.json documento pasta-de-saida
```

`.\start-dev.ps1` sobe a infra e abre API + worker com reload no Windows. A API fica em `http://localhost:3000`.

Testes opcionais:

- `RUN_REAL_INFRA_TESTS=true`: usa a infra do `docker-compose.yml` (portas em `MONGODB_PORT`, `RABBITMQ_PORT` e `MINIO_HOST_PORT`). Cada execucao cria banco, filas e bucket proprios e os apaga no fim.
- `RUN_NATIVE_PDF_TESTS=true`: usa Poppler e Tesseract locais.

## Documentacao para consultar primeiro

- `README.md`: visao geral, configuracao e comandos.
- `docs/adr/`: decisoes. O ADR 0002 lista os problemas conhecidos ainda abertos.
- `docs/changelog.md`: historico tecnico real do que mudou.
- `docs/database-schemas.md`: colecoes e read models.
- `docs/ddd/`: contexto e fronteiras por subdominio.
- `docs/contexto-problema-pdf-real.md`: contexto do bug real de PDF e criterio de sucesso da correcao.

## Ao editar

- Leia `docs/changelog.md` antes de mexer em fluxos centrais.
- Atualize `docs/changelog.md` quando houver mudanca relevante de comportamento, arquitetura ou operacao.
- Prefira testes focados na camada alterada antes da suite completa.
- Nao assuma worktree limpo; confira `git status --short --branch` antes de editar.

## Agent skills

### Issue tracker

Issues e specs ficam nas issues do GitHub deste repositorio, pela CLI `gh`. Ver `docs/agents/issue-tracker.md`.

### Domain docs

Single-context: um `GLOSSARY.md` + `docs/adr/` na raiz. Ver `docs/agents/domain.md`.
