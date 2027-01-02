# Changelog

Todas as mudancas relevantes deste repositorio devem ser registradas aqui.

O formato segue uma adaptacao simples de `Keep a Changelog` e usa as tags de contexto dos commits como apoio para rastreabilidade.

## [2027-01-02] - Menos observabilidade e menos documentacao

### Removed

- Metricas, spans, exportador OTLP, a colecao `telemetry_events`, `GET /v1/ops/jobs/{jobId}/context` e o painel `/ops/jobs/{jobId}`. Saem `OBSERVABILITY_MODE` e `OTEL_*`.
- `latencyMs` e `totalLatencyMs`, que eram calculados por uma formula e nao medidos.
- `POST /v1/dev/parsing/jobs/submit-and-wait` e as variaveis `ENABLE_DEV_CONVENIENCE_ENDPOINTS` e `DEV_CONVENIENCE_*`.
- A leitura de documentos em texto com marcadores (`[[TRANSIENT_FAILURE]]` e afins), que passou para os testes.
- `docs/ddd/`, `docs/superpowers/`, `docs/plano-implementacao.md` e `docs/relatorio-logica-duplicacoes.md`.

### Changed

- `GET /v1/parsing/jobs/{jobId}` traz `errorCode`, `errorMessage`, `attempts` e `deadLetters`. E dali que a interface tira o motivo da falha.
- Os logs continuam em JSON, um por linha. O fim de uma leitura registra `durationMs`, medido.

### Technical Notes

- A colecao `telemetry_events` que ja existe no MongoDB expira sozinha em 30 dias, pelo indice TTL.
- Decisao no ADR 0006.

## [2027-01-02] - Sem fallback de LLM e sem classificacao por ancoras

### Removed

- Fallback de LLM: provedores (Ollama, OpenRouter, Hugging Face e heuristica local), mascaramento, artefatos `MASKED_TEXT`, `LLM_PROMPT` e `LLM_RESPONSE`, os avisos ligados a ele e os campos `fallbackUsed`, `fallbackReason`, `promptVersion` e `modelVersion`.
- Classificacao por ancoras: `matchingRules`, `POST /v1/templates/classify`, a tela "Testar classificacao" e `TEMPLATE_CLASSIFICATION_MODE`.
- Variaveis `LLM_*`, `OPENROUTER_*`, `HUGGINGFACE_*` e `TEMPLATE_CLASSIFICATION_MODE` dos `.env.example` e dos `docker-compose.yml`.

### Changed

- Publicar um template nao exige mais ancoras. `matchingRules` enviado ou ja gravado e ignorado.
- A mensagem de documento sem texto passa a ser "No usable payload after OCR".

### Technical Notes

- Documentos reais sao lidos como antes: o fallback so era acionado por marcadores de teste.
- Resultados antigos com `templateMatch` classificado continuam abrindo.
- Decisao no ADR 0005.

## [2027-01-02] - Originais apagados depois do prazo

### Added

- O worker apaga do MinIO o original que passou de 30 dias (`retentionUntil`), ao iniciar e a cada hora (`ORIGINAL_CLEANUP_INTERVAL_MS`). O registro fica, com `originalDeletedAt` e sem o nome do arquivo, e cada exclusao gera `ORIGINAL_DELETED` na auditoria. O resultado segue o prazo de 90 dias.
- Documento com job esperando, processando ou com retry marcado so e apagado depois que o job termina.

### Changed

- Enviar de novo o mesmo arquivo recomeca os 30 dias. Se o original ja tinha sido apagado, ele e guardado outra vez.
- Reprocessamento e replay sem o original respondem `409` ("Original document is no longer available"), sem criar job.
- A chave do original no MinIO nao tem mais o nome do arquivo: e `original/{documentId}/{uuid}`, uma nova a cada vez que o arquivo e guardado.

### Technical Notes

- **Ao atualizar**, os originais antigos que ja passaram do prazo sao apagados na primeira execucao do worker. Guarde antes o que precisar.
- `documents` ganhou `revision` e `originalDeletedAt`. Todo job novo muda a revisao, e a limpeza so marca o registro que nao mudou desde que foi lido. Registros antigos, sem o campo, valem como revisao 0.
- A limpeza marca o registro, apaga o arquivo e so entao esquece o endereco dele. Uma execucao interrompida e terminada pela proxima, e duas ao mesmo tempo nao se atrapalham.
- Um job preso sem terminar segura o original.

## [2027-01-02] - Interface web: templates

### Added

- Telas de templates (`/#/templates`): listar por situacao, ver versoes, criar colando ou carregando um JSON, editar o rascunho, publicar, arquivar com confirmacao e testar a classificacao. Uso: [manual](manual-do-usuario.md#1-cadastrar).
- Erro do JSON em portugues, com a pergunta ou o campo, o caminho (`metadata.field`, `metadata.key`) e a linha, e um botao que seleciona o trecho.
- Aviso com as partes do JSON que a API descartou por nao conhecer, como uma chave com erro de digitacao.

### Technical Notes

- So a interface mudou: nenhuma rota nova nem diferente.
- O editor mostra a definicao como veio da API e tira so o que e da versao (numero, status e datas). Um campo novo na definicao passa sem mudar a tela.
- A API devolve `defaultRead: []` quando nao ha padrao, mas recusa a lista vazia ao salvar. A tela tira a lista vazia antes de mostrar e de enviar.
- A API nao recebe a `revision` que a pessoa viu. Por isso a tela compara antes de salvar ou publicar e avisa se o template mudou. Entre a consulta e a gravacao ainda ha um instante sem protecao.
- JSON que nao parece um template e recusado na tela: a API aceita `[]` como uma definicao vazia, e o rascunho seria trocado por nada.
- O JSON nao salvo fica na memoria da pagina, nunca no navegador. O texto do teste de classificacao some ao sair da tela.
- Um teste tira do codigo todas as mensagens de validacao de template e exige uma traducao para cada uma.

## [2027-01-02] - Comparacao de modelos de visao locais

### Added

- `scripts/compare_models.py`: compara modelos de visao do Ollama com o Tesseract nos campos a mao das fichas (issue #22). E uma medicao, nao muda o produto, e nenhuma imagem sai do computador.

### Technical Notes

- Nenhum modelo cumpriu o criterio (`qwen3-vl:4b`, `qwen3-vl:8b` e `glm-ocr` inventaram de 10% a 12% dos recortes, acima dos 5%). A letra de mao continua como nao lida, e o motor do Ollama (issue #23) nao sera feito.

## [2027-01-02] - Interface web: historico e falhas

### Added

- `GET /v1/parsing/jobs`: lista os jobs do mais novo para o mais antigo, com o nome do arquivo, filtro por `status` (pode repetir) e paginas de ate 100 (`limit`, padrao 20). `OWNER` e `OPERATOR` podem ler. Cada pagina gera `JOBS_LISTED` na auditoria, com quem leu e os jobs mostrados.
- Tela de historico (`/#/historico`), com filtro por situacao. Uso: [manual](manual-do-usuario.md#enviar-um-documento).
- Na leitura que falhou, o motivo em portugues e "Repetir esta falha" (uma vez por falha). Em toda leitura terminada, "Ler de novo" e o endereco do painel tecnico.

### Technical Notes

- O cursor e o `jobId` do ultimo item, e a ordem e `acceptedAt` + `jobId`. Jobs novos nao repetem nem pulam itens na pagina seguinte. A ordem nunca muda, mesmo que o status mude entre duas paginas.
- Indices novos em `processing_jobs`: `acceptedAt` + `jobId` e `status` + `acceptedAt` + `jobId`, criados no primeiro uso. Os antigos, `acceptedAt` e `status`, continuam em bancos que ja existem: nao atrapalham e podem ser apagados a mao.
- O mesmo conteudo e guardado uma vez so, entao `fileName` e o nome do primeiro envio.
- O nome do arquivo pode ter o nome do paciente: nao vai para log nem auditoria. `jobIds` entrou na lista de chaves que a auditoria guarda sem redigir.
- O motivo da falha vem do contexto operacional, que e auditado: a tela so pede quando a pessoa clica.

## [2027-01-02] - Interface web: enviar e conferir

### Added

- Interface web em `/`, servida pela API: envia o documento (com template e "Ler de novo"), acompanha a leitura em um endereco por job (`/#/jobs/{jobId}`) e mostra o resultado. Uso: [manual](manual-do-usuario.md#enviar-um-documento).
- Com template, o resultado comeca pelo placar, pelas duvidas e pelos nao lidos, com o motivo em portugues e a imagem sob demanda. Valor em duvida aparece como sugestao a conferir, e "Em branco" e "Nao lido" ficam separados.
- Seletor de papel (`OWNER` ou `OPERATOR`), enviado em `x-role`. Nao e seguranca: qualquer pessoa pode trocar.

### Technical Notes

- HTML, CSS e modulos ES em `api/http/web`, sem Node e sem build. Os arquivos entram no wheel e na imagem Docker junto com o pacote.
- So `/` e `/static` sao novos. Uma montagem na raiz responderia pelas rotas da API, como o `405` de um metodo errado. O endereco de cada tela fica depois do `#`, sem rota no servidor.
- A `Content-Security-Policy` so aceita a propria origem. Chamadas usam `cache: no-store`, e nada do que foi lido vai para o armazenamento do navegador. O nome do arquivo so fica na memoria da pagina, porque pode ter o nome do paciente.
- Cada consulta de status e auditada: o intervalo comeca em 2 s, cresce ate 15 s e para no status final ou com a aba escondida. Contexto e imagens nunca sao pedidos sozinhos.
- A confianca nao aparece nas duvidas: uma pergunta com duas marcas tem 100%, e a duvida pareceria certa.
- Testes garantem que todo `PointReason`, `ExtractionWarning` e status tem traducao, e que as mensagens de erro traduzidas ainda existem no codigo.

## [2027-01-02] - Producao com Tailscale e backup

### Added

- `deploy/docker-compose.yml`: producao em um servidor so. Nenhuma porta publicada, acesso so pelo Tailscale, servicos de dados em rede interna e com senha. Uso: [producao.md](producao.md).
- Backup diario com restic, criptografado e fora do servidor, e o comando `restore`. Entram o banco e os originais. Ficam de fora a fila e os recortes das duvidas, que precisam sumir em 30 dias.

### Technical Notes

- A aplicacao entra no MongoDB com um usuario que so alcanca o proprio banco.
- O dump nao usa `--oplog`: com ele, o `mongorestore` nao aceita restaurar so um banco, e traria de volta os usuarios e senhas do servidor antigo.
- Testado no Docker do WSL, com restauracao em uma pilha vazia e com outras senhas. A entrada na rede Tailscale e o HTTPS nao foram testados, porque precisam de uma chave real.

## [2027-01-02] - Campos impressos por posicao

### Added

- Um campo do template pode ter `position` (`page` e `box`). O valor e lido naquele lugar da pagina, ja alinhada, no formato do tipo (`TEXT`, `DATE` ou `NUMBER`). Campo sem posicao continua lido por `Rotulo: valor`.
- O Tesseract virou um motor como o `ink`, com parametros em lista fechada: `language` (`por` ou `eng`), `singleLine` e `allowedCharacters`. Cada campo com posicao pode ter o seu em `read`.
- `defaultRead`: motor padrao do template, para os pontos sem `read`. So vale para os pontos que o motor sabe ler: com `tesseract`, as perguntas continuam no `ink`, e com `ink`, os campos continuam no `tesseract`.
- `examples/ficha-clinica.json` ganhou os seis campos impressos que o gabarito cobre: funcionario, cargo, sexo, idade, nascimento e admissao.
- O comando `drawing` tambem desenha os campos com posicao.

### Changed

- Campo em duvida com posicao mostra no recorte o pedaco da pagina com o campo contornado, e nao mais a pagina inteira.

### Technical Notes

- Campo por posicao sai em duvida com confianca abaixo de `0.9` em alguma palavra, com texto que passa da borda ou com parte apagada demais (`LOW_CONFIDENCE`), e com valor impossivel para o tipo (`INVALID_VALUE`). Ano com dois digitos e numero com espaco no meio tambem saem em duvida, porque podem ser outro valor.
- "Em branco" so sai com o papel limpo. As linhas impressas na borda do campo e a sujeira do scanner nao contam. Tinta que o OCR nao le, ou fraca demais para tentar, sai `UNREAD` com `ILLEGIBLE`. Uma dobra no papel parece lapis fraco: campo vazio com dobra costuma sair assim, e nao em branco.
- O Tesseract recebe so a parte escrita, ampliada e com o fundo branco: com o papel em volta, ele inventava caracteres no ruido, ate nas fichas boas. Os caracteres aceitos vao em um arquivo, porque a linha de comando do Windows perde os acentos.
- `read` de motor errado para o tipo do ponto, parametro desconhecido, idioma fora da lista, caractere invisivel e `read` em campo sem posicao sao recusados ao salvar. Ainda so cabe um motor por ponto: os reservas sao a issue #19.
- Medido com `document_parser.measurement` nas sete fichas ficticias, 42 campos: 14 certos, 16 em duvida, 12 nao lidos (fichas 06 e 07, cuja pagina 1 nao encaixa) e nenhum errado sem aviso. Nas duas fichas boas, 10 de 12 (83%): a meta de 80% foi atingida. As perguntas ficaram iguais: 249 certas, 11 em duvida, 1 errada sem aviso e 81 nao lidas.
- Com a etapa `clean`, o campo tambem e lido na pagina original. Se o valor for outro, ou se a limpeza apagar a escrita, ele sai em duvida.
- Os limites foram escolhidos nas mesmas fichas da medicao, que sao geradas por computador.
- Cada campo escrito custa uma chamada ao Tesseract, uma por vez: cerca de 0,13 s, ou 0,8 s por ficha com os seis campos. Um template com muitos campos pode precisar de chamadas em paralelo.
- `outputVersion` nao mudou: um template ja publicado nao tem campo com posicao e le igual. Para ler os campos novos, publique uma versao nova do template; a chave de compatibilidade muda com ela.

## [2027-01-02] - Ordem das etapas no template

### Added

- `stages` aceita `render`, `clean`, `align`, `read` e `check`, na ordem da leitura e com parametros. Sem a lista, ou so com `align`, a leitura e a mesma de antes. Uso: [manual](manual-do-usuario.md#mudar-as-etapas-da-leitura).
- Etapa opcional `clean`, com filtro de mediana (`size` 3 ou 5), antes ou depois de alinhar.
- `dpi` da etapa `render`, de 150 a 300, para PDF. O padrao continua 150.
- Uma ordem impossivel e recusada ao salvar, com a etapa e o motivo.

### Technical Notes

- Com `clean`, cada pergunta e lida com e sem limpeza. A limpeza pode resolver uma duvida, mas a resposta que so ela da sai em duvida, e a imagem para conferir vem da pagina original. Campos por rotulo sao lidos so no texto da pagina limpa, quando a limpeza vem antes do OCR.
- `outputVersion` nao mudou: templates existentes leem igual, e um template com etapas novas e outra versao na chave de compatibilidade.
- Medido nas sete fichas, 342 perguntas, ponto a ponto contra a `main`: a ordem padrao deu resultado identico (249 certas, 11 em duvida, 81 nao lidas, 1 errada sem aviso). Limpar depois de alinhar tambem nao mudou nada.
- Limpar antes de alinhar deu 239 certas, 5 em duvida, 98 nao lidas e nenhuma errada. Com 200 dpi, foram 241, 3, 98 e nenhuma. Nos dois casos, a ficha 07 deixa de encaixar, e a errada sem aviso some so por isso. O template pronto continua na ordem padrao.

## [2027-01-01] - Segunda tentativa de OCR no alinhamento

### Added

- Quando a pagina nao encaixa na primeira leitura de OCR, o alinhamento tenta de novo com o Tesseract em modo de texto esparso (`--psm 11`), antes de desistir da pagina. So roda quando a primeira tentativa falha, sem custo nas paginas que ja encaixam.

### Technical Notes

- A causa das paginas que nao encaixavam (issue #14) nao era falta de rotulos impressos: era o modo automatico de segmentacao do Tesseract, que falha em paginas com ruido de scan. `--psm 11` recupera a maioria sem piorar nenhuma ficha boa.
- As linhas e bordas do formulario, a ideia original da issue, nao foram necessarias: o ajuste de OCR resolveu a maior parte sozinho.
- Medido com `document_parser.measurement` nas sete fichas: 249 certas (antes 194), 11 em duvida (antes 2), 81 nao lidas (antes 146) e **1 errada sem aviso** (antes nenhuma), em `srq20` da ficha 07, pergunta de 20 opcoes numa ficha com ruido visual forte. A meta de 80% certas nao foi atingida (73%). Ficha 06 continua sem encaixar em nenhuma pagina.
- Decisao do dono: aceitar o resultado como esta e registrar na issue #14, sem investigar mais a fundo o erro novo.
- Tempo medio por documento: 16,5 s, dentro do limite de 30 s mesmo com a segunda tentativa.

## [2026-12-30] - As 49 perguntas da ficha clinica

### Added

- `examples/ficha-clinica.json`: template pronto da ficha clinica, com 49 perguntas, 186 opcoes e 250 rotulos para alinhar. E o corpo de `POST /v1/templates`. A pagina 4 do formulario nao tem perguntas.
- Um circulo em volta do quadrado conta como marca. O parametro `around` do motor `ink` diz ate onde procurar, em relacao a altura do quadrado. O padrao e `0.25`, e `0` desliga.

### Changed

- O motor `ink` mede a tinta dentro de cada opcao, em vez de comparar com a opcao mais vazia. O papel de referencia vem do proprio recorte, entao sombra em parte da folha nao atrapalha.
- `threshold` mudou de sentido: agora e a parte do interior do quadrado com tinta, e o padrao passou de `0.06` para `0.12`. **Versao publicada antes desta mudanca guarda o `0.06` antigo e pode errar: publique uma versao nova.**
- `outputVersion` passa a `2.1.0`. Um documento ja lido e processado de novo no proximo envio.

### Technical Notes

- Circulo grande invade o quadrado vizinho, que entao parece marcado por dentro. Quando a mesma pergunta tem uma opcao circulada e outra marcada por dentro, ela sai em duvida (`UNCLEAR_MARK`).
- O circulo so conta com tinta nos quatro lados do quadrado, para nao confundir com as linhas impressas do formulario.
- Medido com `document_parser.measurement` nas sete fichas ficticias, 342 perguntas: 194 certas, 2 em duvida, nenhuma errada sem aviso e 146 nao lidas. O motor anterior, com o mesmo template, dava 144 certas, 36 em duvida e 16 erradas. Pela API no Docker, com outra versao do Tesseract, foram 193 certas e 3 em duvida.
- A meta de 80% certas nao foi atingida (57%). Todas as nao lidas sao de paginas que nao encaixam por falta de rotulos no OCR: fichas 06 e 07 inteiras e pagina 3 das fichas 03 e 04 (issue #14). Nas paginas que encaixam, 194 de 196 sairam certas.
- Os limites foram escolhidos nas mesmas fichas da medicao, que sao geradas por computador. Papel e letra de verdade ainda nao foram medidos.

## [2026-12-30] - Imagem de cada duvida

### Added

- Com template escolhido, cada ponto em duvida ou nao lido traz `cropUrl`, o endereco de uma imagem PNG para conferir. A pergunta aparece com todas as opcoes contornadas. Pagina que nao encaixa aparece inteira. Uso: [manual](manual-do-usuario.md#conferir-uma-dúvida).
- `GET /v1/parsing/jobs/{jobId}/points/{pointKey}/crop` devolve a imagem para `OWNER` e `OPERATOR`. Cada abertura gera `POINT_CROP_VIEWED` na auditoria, com quem abriu e qual ponto.
- A imagem dura 30 dias. Depois disso, a rota responde `404`, tambem em um resultado reaproveitado. Para ter imagens novas, envie com `forceReprocess`.

### Technical Notes

- As imagens ficam no bucket `<MINIO_BUCKET_ORIGINALS>-crops`, criado no primeiro uso com uma regra que apaga cada objeto depois de 30 dias. A credencial do MinIO precisa poder criar esse bucket e a regra. Sem a regra, nenhuma imagem e gravada.
- Falha ao gerar ou guardar uma imagem nao muda a leitura: o ponto fica sem `cropUrl`, as imagens seguintes do documento nao sao tentadas, e saem um aviso no log e a metrica `worker.point_crops.failed`.
- Resultado reaproveitado aponta para a imagem do job que fez a leitura. O prazo conta dessa leitura.
- Campos ainda nao tem posicao no template (issue #18): em duvida, mostram a pagina inteira. Campo nao encontrado (`VALUE_NOT_FOUND`) nao tem imagem, porque nada diz em que pagina ele estaria. Pergunta de pagina que o documento nao tem tambem nao.
- `outputVersion` nao mudou: `cropUrl` so acrescenta. Resultado gravado antes desta versao continua sem imagem.

## [2026-12-30] - Medicao da leitura com um gabarito

### Added

- `python -m document_parser.measurement template.json pasta gabarito.json` le os documentos da pasta e compara com o gabarito. Mostra, no total, por motor, por ponto e por documento, quantos sairam certos, em duvida, nao lidos e errados sem aviso, com o tempo. Uso: [manual](manual-do-usuario.md#medir-a-leitura-com-um-gabarito).
- O template nao precisa estar publicado. `--nomes` liga as chaves dele a nomes diferentes no gabarito.

### Technical Notes

- A leitura e a do worker: os dois a montam com `build_template_reading`.
- Um documento que o sistema terminaria em `FAILED` conta como nao lido. Um que a API recusaria, ou que nem abriu, fica fora dos numeros, e o comando termina com codigo `1`.
- Linha de base nas sete fichas ficticias, 16 pontos da primeira pagina de cada, sem a etapa `align`:

| Template | Certos | Em duvida | Nao lidos | Errados sem aviso |
| --- | --- | --- | --- | --- |
| So campos por rotulo, como no ADR 0004 | 0 | 0 | 112 | 0 |
| Com as 6 perguntas por posicao | 14 | 26 | 70 | 2 |

- Com `align` e 26 rotulos, as mesmas 42 perguntas dao 25 certas, 2 em duvida, 12 nao lidas e 3 erradas sem aviso.
- Sem `align`, os dois errados sao da ficha 05, perguntas obrigatorias lidas como em branco. O sistema so avisou `REQUIRED_BLANK`, sem marcar duvida.
- As fichas nao estao no repositorio. Os dois templates estao em `docs/medicao/`.
- Abrir as paginas com o `pdftoppm` leva mais tempo que o OCR: cerca de 70% do tempo de cada ficha no Windows.

## [2026-12-30] - Pontos do template desenhados sobre a pagina

### Added

- `python -m document_parser.drawing template.json documento pasta-de-saida` salva uma imagem por pagina, com cada pergunta e cada opcao desenhada e identificada, para conferir as posicoes. Aceita PDF, PNG e JPEG. O template nao precisa estar publicado. Uso: [manual](manual-do-usuario.md#conferir-as-posições).
- Com a etapa `align`, os pontos aparecem na posicao ja alinhada. A pagina que nao encaixa sai com as posicoes originais e um aviso.
- O comando aponta pergunta em pagina que o documento nao tem e opcao que ficou fora da imagem, e termina com codigo `1`.

### Technical Notes

- As posicoes sao as do worker: os dois usam `open_sheets` e `Sheet.corners`.
- Campos ainda nao tem posicao no template (issue #18). O comando so avisa que sao lidos pelo rotulo.
- Os nomes saem sem acento na imagem: a fonte que vem com o Pillow nao tem acentos, e a imagem Docker nao tem outra.

## [2026-12-30] - Pagina alinhada pelos rotulos impressos

### Added

- O template pode ter a etapa `align` em `stages`, com rotulos impressos (`anchors`) e o lugar de cada um. O worker acha esses rotulos no OCR, descobre quanto a folha saiu do lugar, inclinou ou mudou de tamanho, e corrige cada posicao antes de ler.
- Motivos novos de ponto nao lido: `PAGE_NOT_ALIGNED`, quando a pagina nao encaixa, e `OUTSIDE_PAGE`, quando parte de uma opcao ficou fora da imagem.
- Etapa, motor, parametro ou rotulo invalidos sao recusados ao salvar. Pagina com perguntas e menos rotulos que o minimo tambem.

### Changed

- Com `align`, nada e lido de uma pagina que nao encaixa, nem os campos por rotulo. As outras paginas seguem. Se nenhuma encaixar, o job termina em `FAILED`, sem nova tentativa.
- Template sem `stages` continua lido como antes.

### Technical Notes

- O encaixe aceita so deslocamento, inclinacao (ate 10 graus) e tamanho. Um ajuste que tambem deforma a folha passou por certo com erro de ate 67 pixels quando havia poucos rotulos.
- Encaixar nao basta: o erro esperado em cada opcao precisa ser pequeno, e nenhuma opcao pode ficar longe da area dos rotulos achados. Sem isso, uma ficha com rotulos so no topo era lida 10 pixels fora do lugar.
- O minimo padrao e 5 rotulos, e o menor aceito e 4.
- Medido a 150 dpi em 42 perguntas da primeira pagina das sete fichas ficticias, com 26 rotulos e o Tesseract do Windows: de 14 certas, 26 em duvida e 2 erradas sem alinhar para 24 certas, 3 em duvida, 3 erradas e 12 nao lidas. As 3 erradas sao da ficha em que os quadrados foram circulados por fora (issue #16). As 12 nao lidas sao de duas fichas em que o OCR achou poucos rotulos (issue #14).
- A quantidade de rotulos pesa nas fichas ruins. Com o OCR do Docker e rotulos sorteados, as tres fichas medianas encaixaram em 20% a 60% das vezes com 20 rotulos, e em 97% ou mais com 60. O limite e de 100 por pagina.
- A imagem precisa ter a mesma proporcao da pagina usada para medir. Foto com a mesa em volta nao encaixa.

## [2026-12-30] - Perguntas lidas pela tinta

### Added

- O template pode ter `questions`, com opcoes e a posicao de cada uma na pagina. O motor `ink` compara a tinta das opcoes e devolve a resposta da pergunta, unica ou multipla.
- Com template escolhido, `templateMatch` traz `points` (valor, confianca, motor, avisos e motivo da duvida) e `summary` (certos, em duvida e nao lidos).
- Aviso `TEMPLATE_MOSTLY_UNREAD`, quando menos da metade dos pontos foi lida.

### Changed

- Com template escolhido, so os pontos decidem o status: `COMPLETED` com todos certos, `PARTIAL` com algo lido, `FAILED` com nada lido. Os avisos do texto continuam em `warnings`, e `confidence` e a parte dos pontos que saiu certa.
- Campo por rotulo tambem e um ponto. Valor invalido, ou vindo de pagina que o OCR leu com duvida, sai em duvida.
- `outputVersion` passa a `2.0.0`. Um documento ja lido e processado de novo no proximo envio, e um reprocessamento usa sempre a versao atual.

### Removed

- `checkboxes` saiu do template e do resultado. Enviar `checkboxes` preenchido e recusado. Um template publicado so com eles nao pode ser escolhido: cadastre as perguntas em uma versao nova.
- Com template escolhido, `templateMatch.fields` deu lugar a `points`. Na classificacao pelo texto, `fields` continua.

### Technical Notes

- Uma opcao so conta como marcada com tinta a mais que a opcao mais vazia **e** no miolo, porque a borda impressa fica nas beiradas. Se os dois sinais discordam, ou se nenhuma opcao parece vazia, a pergunta sai em duvida.
- Medido em 42 perguntas da primeira pagina das sete fichas ficticias, ja alinhadas: 17 certas, 24 em duvida e 1 errada sem aviso, em que o quadrado foi circulado por fora. O ajuste e da issue #16.
- A pagina ainda nao e alinhada (issue #13): documento torto ou deslocado pode ser lido fora do lugar.

## [2026-12-30] - Template escolhido no envio

### Added

- O envio aceita `templateId` (opcional). O job guarda o template e a versao publicada naquele momento, e o worker separa os campos com eles, sem classificar o texto nem chamar o LLM. Decisoes: [ADR 0004](adr/0004-template-dirige-a-leitura.md).
- Job e contexto operacional mostram `template` (`templateId` e `templateVersion`). O resultado traz `templateMatch` com o status novo `SELECTED`, sem `score` nem `matchedAnchors`.
- Template inexistente responde `404`; arquivado ou sem versao publicada, `409`. Nada e gravado.

### Changed

- Template e versao entram na chave de compatibilidade quando escolhidos no envio: publicar uma versao nova provoca outra leitura, sem `forceReprocess`. Sem `templateId`, a chave e a leitura nao mudaram.
- O retry usa a versao do envio. Reprocessamento e replay usam a publicada no momento, e respondem `409` se o template foi arquivado.

### Fixed

- `templateId` aparecia como `[REDACTED]` nos metadados da auditoria.

### Technical Notes

- Atualize API e worker juntos: um worker antigo ignora o template do job.
- `TemplateClassificationStage` virou `TemplateStage`.

## [2026-12-29] - Confianca real do OCR

### Changed

- A confianca de `PDF` e imagem passa a ser a media das palavras do Tesseract, no lugar do valor fixo.
- Dois avisos novos deixam o resultado `PARTIAL`: `OCR_LOW_CONFIDENCE` (muitas palavras duvidosas) e `OCR_UNREAD_CONTENT` (tinta na pagina onde o OCR nao achou texto). Documentos que antes saiam `COMPLETED` podem sair `PARTIAL`. Criterios e limites: [ADR 0003](adr/0003-llm-local-com-ollama.md).

### Technical Notes

- O Tesseract agora grava texto e TSV em arquivos, numa unica execucao.
- A chave de compatibilidade nao mudou. Um documento processado antes desta versao devolve o resultado antigo ate ele expirar; use `forceReprocess=true`.

## [2026-12-25] - OCR de imagens

### Fixed

- `PNG` e `JPEG` eram aceitos no envio, mas o worker lia os bytes como texto e o job terminava `COMPLETED` com caracteres sem sentido. Agora a imagem passa pelo Tesseract, como uma pagina.

### Changed

- O worker decodifica a imagem com Pillow antes do OCR (`infrastructure/images.py`). Isso aplica a rotacao que o celular anota no arquivo (EXIF), ignorada pelo Tesseract, e recusa o que nao for `PNG` ou `JPEG` de verdade com `Image is not a valid PNG or JPEG` (`FATAL_FAILURE`, sem retry).

### Technical Notes

- Nunca entregue um envio direto ao Tesseract: um arquivo que nao e imagem e lido por ele como lista de caminhos a abrir.
- A chave de compatibilidade nao mudou. Uma imagem processada antes desta versao devolve o resultado antigo ate ele expirar; use `forceReprocess=true`.
- Pagina girada sem a anotacao EXIF continua saindo embaralhada, em `PDF` ou imagem.

## [2026-12-24] - Job de worker interrompido, campo de template cortado e erros 500

### Fixed

- Um worker morto no meio de um job deixava o job em `PROCESSING` para sempre. Agora, quando o RabbitMQ reentrega a mensagem, a tentativa interrompida conta como `TRANSIENT_FAILURE` e segue o retry normal. Um documento que sempre derruba o worker termina nas dead letters apos 3 tentativas.
- Um worker que perdeu a tentativa para outro nao grava mais resultado, retry nem dead letter por cima.
- Em templates com um unico rotulo, o valor do campo era cortado no primeiro `:` ou `-`.
- Erros 500 inesperados mostravam a mensagem da excecao ao cliente. Agora a resposta diz `Internal server error`, e o log do servidor guarda tipo, mensagem mascarada e stack com o mesmo `x-trace-id`. O contexto operacional nao recebe a stack.

### Technical Notes

- Jobs que ja estavam presos antes desta versao nao tem mais mensagem na fila. Use `POST /v1/parsing/jobs/{jobId}/reprocess`.

## [2026-12-23] - Migracao de NestJS para Python

### Changed

- A API e o worker foram portados para Python 3.12 (FastAPI, aio-pika, PyMongo e `uv`) no pacote `document_parser`, com as mesmas rotas, filas e colecoes. O TypeScript foi removido. Motivos, diferencas e problemas conhecidos: [ADR 0002](adr/0002-migrar-para-python.md).
- Um `docker-compose.yml` unico substitui `docker-compose.local.yml` e `docker-compose.dev.yml`. Ele sobe tudo ou so a infraestrutura, com portas configuraveis e o MongoDB ja em replica set.
- A imagem Docker e unica: `document_parser.api` (padrao) ou `document_parser.worker` como comando.
- `scripts/smoke.py` substitui `corepack pnpm smoke:local`.
- O CI roda `ruff`, `mypy`, `pytest` e o build da imagem. O workflow `Real Infra Contracts` usa o `docker-compose.yml` e tambem testa Poppler e Tesseract.

### Fixed

- `GET /ops/jobs/{jobId}` devolvia 500 no modo `real`.
- O worker parava de consumir quando iniciava com mensagens ja na fila.
- Uma tentativa cuja publicacao falhava ficava presa em `PUBLISH_PENDING`.
- Uma queda do RabbitMQ ou do MongoDB podia derrubar os processos.

### Technical Notes

- As duas versoes rodaram o mesmo roteiro em modo `real`, inclusive misturadas (API de uma, worker da outra), e respostas, documentos e indices foram comparados.

## [2026-12-23] - Contratos no CI e workflow de infra real corrigido

### Changed

- O CI de PR passou a rodar `corepack pnpm test:contracts`, incluindo os guardrails de fronteira do Template Management. Os contratos com infra real seguem no workflow separado.

### Fixed

- Workflow `Real Infra Contracts`: `corepack enable` agora roda antes do `setup-node` (o cache do `pnpm` falhava e nenhuma execucao chegava aos testes), e um servico `mongo:7.0` atende os contratos de `packages/template-management`.
- Contratos reais da API e do worker: o replica set do Mongo e iniciado com o endereco interno do container e acessado com `directConnection=true`; as filas sao verificadas com `checkQueue`, sem redeclarar a topologia com argumentos diferentes.
- O contrato de retry do worker inicializa o modulo Nest e usa o outbox no Mongo real, esperando o dispatcher levar a nova tentativa de `PENDING` para `QUEUED`.

### Technical Notes

- A imagem `minio/minio` foi removida do Docker Hub. Os testes usam o fork comunitario `pgsty/minio`, com versao fixa. O `docker-compose.local.yml` ainda aponta para a imagem removida.
- Nenhum codigo de producao mudou.

### Commit Contexts

- `test(contracts)`
- `ci`

## [2026-12-17] - Template Management ativado (ADR 0001)

### Added

- Pacote `packages/template-management`: dominio de templates versionados (`DRAFT -> PUBLISHED -> DEPRECATED`, `ACTIVE`/`ARCHIVED`), classificador por ancoras de texto (`MATCHED`/`UNKNOWN`/`AMBIGUOUS`), extrator de campos `Rotulo: valor` e checkboxes `[marcado]`/`[desmarcado]`/`[ilegivel]`, casos de uso com autorizacao e auditoria, e repositorios em memoria e MongoDB (colecao `templates`, concorrencia otimista por `revision`).
- `orchestrator-api`: rotas `/v1/templates` (criar, listar, detalhar, salvar rascunho, publicar versao, arquivar e `POST /v1/templates/classify` como dry-run), tag Swagger `Templates` e eventos de auditoria `TEMPLATE_*` com `aggregateType = TEMPLATE`.
- `document-processing-worker`: `TemplateClassificationStage` apos a extracao, controlado por `TEMPLATE_CLASSIFICATION_MODE` (`disabled` padrao, `optional`, `required`) e metrica `worker.template_classification.completed`.
- `shared-kernel`: `ErrorCode.CONFLICT`/`ConflictError` (409), warning `TEMPLATE_REQUIRED_FIELD_MISSING` e tipo `TemplateMatchSnapshot`.
- ADR `docs/adr/0001-ativar-template-management.md`.

### Changed

- `ProcessingResult` ganhou o campo opcional `templateMatch` (snapshot imutavel). `GET /v1/parsing/jobs/{jobId}/result` so o expoe quando o worker classificou o documento; resultado reaproveitado copia o snapshot do job de origem.
- Em `required`, documento `UNKNOWN`/`AMBIGUOUS` vira `FatalFailureError` -> job `FAILED` + DLQ; o replay reprocessa depois de cadastrar o template. Campo obrigatorio ausente vira warning e job `PARTIAL`.
- O guardrail `template-management-guardrails.spec.ts` deixou de proibir templates e passou a proteger as fronteiras novas: regra so no pacote, template fora da `CompatibilityKey` e do reuso, colecao `templates` fora dos adapters Mongo dos apps, classificacao desligada por padrao.
- `docs/ddd/05-template-management.md`, `docs/ddd/00-context-map.md` e `docs/database-schemas.md` descrevem o contexto ativo.

### Technical Notes

- Com `TEMPLATE_CLASSIFICATION_MODE=disabled` o comportamento e os contratos ficam identicos aos anteriores.
- No modo `memory` API e worker nao compartilham templates (cada processo tem seu repositorio em memoria); o fluxo completo exige o modo `real`.
- `compatibilityKey` nao mudou.
- O `Dockerfile` passou a copiar `packages/template-management` e tambem `packages/shared-infrastructure` (que ja faltava nos estagios de install e de producao) para a imagem final.

### Commit Contexts

- `feat(templates)`
- `feat(worker)`
- `feat(api)`

## [2026-04-04] - DX de onboarding da API, Swagger e conveniencias locais

### Added

- `GET /health` na `orchestrator-api`, com resposta minima de liveness para onboarding local.
- Swagger UI em `/docs` e OpenAPI JSON em `/docs-json`, cobrindo os endpoints HTTP da API com tags de descoberta e headers avancados opcionais.
- Script `tooling/scripts/manual-smoke.ps1` para smoke local de `upload -> polling -> result`, com fallback para o fixture PDF do repositorio.
- Wrapper `tooling/scripts/run-manual-smoke.cjs` e atalho `corepack pnpm smoke:local` para executar o smoke com forwarding previsivel de argumentos no Windows.
- Endpoint dev-only `POST /v1/dev/parsing/jobs/submit-and-wait`, gated por `ENABLE_DEV_CONVENIENCE_ENDPOINTS=true`.
- Flags documentadas de conveniencia local em `.env.example` e `.env.docker.dev.example`.

### Changed

- `README.md` foi reorganizado para abrir com `Quick Start de 5 minutos`, `.\start-dev.ps1`, `smoke:local`, `/docs` e `/health`, deixando runtime `memory`, headers avancados, replay de DLQ e painel operacional na secao avancada.
- O onboarding passou a posicionar o runtime `real` como caminho humano recomendado e `memory` como mecanismo interno de teste e suites automatizadas.
- Os controllers HTTP da `orchestrator-api` passaram a expor metadata Swagger para `Jobs`, `Results`, `Operations`, `Dead Letters` e `System`, sem alterar o wire contract existente.
- O endpoint HTML `GET /ops/jobs/{jobId}` permaneceu fora da spec OpenAPI e segue documentado apenas como rota avancada.

### Fixed

- O atalho `pnpm smoke:local -- -FilePath ...` deixou de quebrar por forwarding ambiguo de argumentos do runner.
- Os cenarios E2E da API passaram a cobrir `/health`, `/docs-json`, a ausencia do endpoint dev-only quando desabilitado e os fluxos feliz, timeout e falha do `submit-and-wait`.

### Technical Notes

- O endpoint `submit-and-wait` nao bypassa outbox, fila, worker nem persistencia; ele apenas encapsula o fluxo normal de submit e faz polling interno ate estado terminal ou timeout.
- `/health` e um liveness simples e nao executa deep checks de `MongoDB`, `RabbitMQ` ou `MinIO`.
- A validacao desta entrega cobriu `corepack pnpm lint`, `corepack pnpm typecheck`, `corepack pnpm build`, `corepack pnpm test:e2e` e o smoke local via `corepack pnpm smoke:local -- -BaseUrl http://127.0.0.1:1` para validar o caminho de erro amigavel quando a API nao responde.

### Commit Contexts

- `feat(orchestrator-health-swagger)`
- `feat(orchestrator-dev-submit-and-wait)`
- `feat(dx-local-smoke-script)`
- `docs(readme-onboarding)`
- `docs(changelog)`

## [2026-04-04] - Reavaliacao tecnica, gate de qualidade e lifecycle de runtime

### Added

- `RuntimeResourceRegistry` e helpers compartilhados em `packages/shared-infrastructure/src/runtime.ts` para parsing de env, fallback de observabilidade e ownership de recursos fechaveis.
- `RuntimeResourceShutdownService` na API e no worker para fechar recursos reais de forma deterministica durante o shutdown do Nest.
- `ProcessingJobListenerLifecycleService` no worker para subir e encerrar o listener RabbitMQ pelo lifecycle da aplicacao, sem bootstrap manual no `main.ts`.
- Workflows de `GitHub Actions` para o caminho obrigatorio de PR e para os contratos reais de infraestrutura em job separado.
- Relatorio tecnico `docs/relatorio-logica-duplicacoes.md` consolidando a reavaliacao das duplicacoes e prioridades atuais.

### Changed

- `eslint.config.mjs` passou a separar `TypeScript` tipado de `apps/packages` e scripts `Node` em `tooling/**/*.cjs`.
- `jest.workspace.config.cjs` passou a resolver paths absolutos e regex de teste de forma segura para worktrees, inclusive quando o caminho contem segmentos ocultos.
- `apps/orchestrator-api/src/config/runtime.config.ts` e `apps/document-processing-worker/src/config/runtime.config.ts` passaram a usar bootstrap compartilhado, incluindo registry de recursos reais.
- A API agora sobe com `enableShutdownHooks()` e ownership explicito de publisher e Mongo provider reais.
- O worker deixou de instanciar `RabbitMqProcessingJobListener` no `main.ts`; o listener passou a ser resolvido por DI e ativado apenas em runtime `real`.
- `README.md` passou a documentar o gate obrigatorio de qualidade e o workflow separado para `test:contracts`.

### Fixed

- O backlog reproduzivel de `lint` no workspace limpo foi zerado, incluindo regras de imports, comparacoes de enum, regex com controle binario, asserts redundantes e scripts `.cjs`.
- O root workspace voltou a executar `test:domain` corretamente a partir de um worktree dedicado, sem depender de globs quebrados por diretorios ocultos.
- A responsabilidade por `close()` de conexoes reais deixou de ficar espalhada entre `main.ts` e bootstrap manual.

### Technical Notes

- A reavaliacao confirmou que os itens de coerencia de contexto do worker, `x-role`, outbox transacional e centralizacao de `CompatibilityKey` e `AuditEventRecorder` ja eram historicos resolvidos.
- O workflow obrigatorio roda `corepack pnpm lint`, `corepack pnpm typecheck`, `corepack pnpm test:domain`, `corepack pnpm test:application` e `corepack pnpm test:e2e` em `Node 22`.
- Os testes reais de infraestrutura continuam fora do caminho obrigatorio e seguem opt-in por `RUN_REAL_INFRA_TESTS=true`.
- A validacao executada nesta entrega cobriu testes focados de runtime/lifecycle, `corepack pnpm typecheck` e a suite completa do gate obrigatorio antes do fechamento da branch.

### Commit Contexts

- `docs(reavaliacao-tecnica)`
- `chore(lint-gate-reset)`
- `feat(ci-github-actions)`
- `feat(shared-runtime-lifecycle)`
- `feat(worker-listener-lifecycle)`
- `docs(changelog)`

## [2026-04-04] - OCR interno para PDF

### Added

- Wrappers nativos em `packages/shared-infrastructure` para `pdfinfo`, `pdftoppm` e `tesseract`, com workspace temporario para inspecao/renderizacao/OCR de `PDF`.
- `PdfInfoPageCounterAdapter` na `orchestrator-api` e pipeline nativo de `PDF` no worker com renderer por pagina, OCR local e adapters compostos para manter `JPEG` e `PNG` fora deste escopo.
- Guards no worker e na leitura operacional para bloquear fallback textual e `previewText` quando o payload parecer lixo estrutural de `PDF`.
- Fixture real `packages/testkit/fixtures/pdf/clinical-one-page.pdf` e smoke test gated por `RUN_NATIVE_PDF_TESTS=true`.

### Changed

- A API deixou de contar paginas de `PDF` por regex em `utf8` e passou a usar `pdfinfo`.
- O worker deixou de converter `PDF` bruto para `string` no fluxo nativo e passou a usar `pdftoppm` + `tesseract`, preservando falha explicita quando os binarios nativos nao estiverem disponiveis.
- `Dockerfile`, `README.md`, `.env.example` e `.env.docker.dev.example` passaram a documentar e empacotar `PDFINFO_BINARY`, `PDFTOPPM_BINARY`, `TESSERACT_BINARY` e `TESSERACT_LANGUAGE`.

### Fixed

- Falhas fatais do caminho nativo nao expõem mais metadados internos no payload HTTP da API.
- O fallback `LLM` nao tenta mais recuperar paginas inteiras a partir de bytes/estrutura de `PDF`, e a visao operacional nao replica lixo binario em `previewText`.
- O fixture real de smoke passou a ser um `PDF` valido de uma pagina, confirmavel por `pdfinfo`.

### Technical Notes

- A validacao da branch mergeada em `master` cobriu `corepack pnpm test` e `corepack pnpm exec tsc -b packages/shared-kernel/tsconfig.json packages/shared-infrastructure/tsconfig.json apps/orchestrator-api/tsconfig.json apps/document-processing-worker/tsconfig.json --pretty false`.
- O smoke nativo real continua opt-in via `RUN_NATIVE_PDF_TESTS=true`; neste host ele nao foi executado porque `tesseract` nao esta instalado.
- O `docker build --target prod` nao foi concluido neste host porque o daemon local do Docker nao estava disponivel, mas o `Dockerfile` final passou a herdar do stage `base` para preservar os binarios nativos na imagem de producao.

### Commit Contexts

- `feat(orchestrator): count pdf pages with pdfinfo`
- `fix(orchestrator): preserve mime validation before pdfinfo`
- `fix(orchestrator): hide fatal error metadata in http responses`
- `feat(worker): add internal pdf rendering and tesseract ocr`
- `fix(worker): keep native pdf path binary-safe`
- `fix(pdf): block binary fallback and unsafe artifact preview`
- `chore(pdf-ocr): package native runtime and smoke tests`

## [2026-04-01] - Consolidacao de duplicacoes transversais

### Added

- Helper HTTP compartilhado para envelope de erro e conversao de falhas da `orchestrator-api`.
- Base compartilhada de `AuditEventRecorder` no `shared-kernel`, com politica de actor default configuravel por app.
- `CompatibilityKey` centralizado no pacote `document-processing-domain`.
- Novo pacote `shared-infrastructure` para adapters comuns de clock, RabbitMQ e sessao/transacao Mongo.
- Mapper unico de `JobResponse` para os casos de uso da `orchestrator-api`.

### Changed

- `DocumentJobsController`, `OperationalJobsController` e `DeadLettersController` passaram a consumir a mesma regra de erro HTTP e de validacao de header.
- API e worker deixaram de manter implementacoes proprias do recorder de auditoria, preservando apenas a politica local de actor default.
- API e worker passaram a importar `CompatibilityKey` do dominio compartilhado, eliminando drift entre value objects locais.
- Os adapters de infraestrutura duplicados nas apps viraram shims finos sobre o pacote compartilhado, com registro do novo workspace em manifests, `tsconfig` e `jest`.
- `SubmitDocumentUseCase`, `ReprocessDocumentUseCase`, `ReplayDeadLetterUseCase` e `GetJobStatusUseCase` passaram a montar `JobResponse` pelo mesmo mapper.

### Technical Notes

- A validacao executada nesta entrega cobriu `corepack pnpm typecheck`, a suite E2E `document-jobs`, testes focados de contratos do recorder HTTP/auditoria e a resolucao dos specs reais de infraestrutura.
- Mudancas locais nao relacionadas em `README.md`, `tooling/` e scripts de bootstrap permaneceram fora do escopo desta consolidacao.

### Commit Contexts

- `bug(orchestrator-http-errors): centralizar util http base`
- `bug(orchestrator-http-errors): reapontar controllers restantes`
- `feat(shared-audit-recorder): adicionar base compartilhada`
- `feat(orchestrator-audit-recorder): reaproveitar recorder na api`
- `feat(worker-audit-recorder): reaproveitar recorder no worker`
- `feat(domain-compatibility-key): adicionar chave compartilhada`
- `feat(shared-compatibility-key): migrar persistencia para pacote de dominio`
- `bug(orchestrator-compatibility-key): alinhar imports dos testes da api`
- `feat(orchestrator-job-response): centralizar mapper de JobResponse`
- `feat(orchestrator-job-response): reapontar reprocess e replay`
- `feat(compatibility-key-cleanup): remover value objects locais duplicados`
- `feat(shared-infrastructure-core): adicionar adapters compartilhados`
- `feat(shared-infrastructure-package): publicar pacote compartilhado`
- `feat(shared-infrastructure-tooling): registrar pacote no workspace`
- `feat(orchestrator-shared-infrastructure): registrar dependencia da api`
- `feat(orchestrator-shared-infrastructure): reapontar clock e fila na api`
- `feat(orchestrator-shared-infrastructure): reapontar mongo provider na api`
- `feat(worker-shared-infrastructure): registrar dependencia do worker`
- `feat(worker-shared-infrastructure): reapontar clock e fila no worker`
- `feat(worker-shared-infrastructure): reapontar mongo provider no worker`
- `bug(lockfile): alinhar workspace shared-infrastructure`
- `docs(changelog): registrar consolidacao de duplicacoes`

## [2026-03-29] - Bootstrap Docker para desenvolvimento e producao

### Added

- `Dockerfile` multi-stage com alvo `dev` para workspace montado e alvo `prod` para imagem final unica reutilizavel por `api` ou `worker`.
- `docker-compose.dev.yml` para subir `api-dev` e `worker-dev` em runtime `real`, apontando para `MongoDB`, `RabbitMQ` e `MinIO` externos ao compose.
- Scripts de bootstrap para instalar o monorepo no container, validar `PNPM_LINK_MAP`, instalar libs irmas e aplicar `pnpm link` por workspace consumidor.
- Exemplos de ambiente `.env.example` e `.env.docker.dev.example` com as variaveis obrigatorias de runtime real e opcoes de LLM remoto.

### Changed

- O repositorio passou a expor scripts `docker:dev:bootstrap`, `docker:dev:api` e `docker:dev:worker` no `package.json`.
- O README agora documenta bootstrap sem Docker, fluxo Docker de desenvolvimento com infra externa e build/runtime da imagem de producao.
- O versionamento ignorado passou a preservar `.env.docker.dev.example` junto de `.env.example`.

### Technical Notes

- O compose de desenvolvimento monta `..:/workspace`, mantendo visibilidade de repositorios irmaos para `pnpm link`.
- A imagem final usa `node tooling/scripts/docker-entrypoint.cjs` e aceita `api` como `CMD` default ou `worker` como argumento explicito.
- A validacao executada nesta entrega cobriu `corepack pnpm build`, carga dos scripts Node e `docker compose -f docker-compose.dev.yml config`.
- O `docker build --target prod` nao foi executado no ambiente desta entrega porque o engine local do Docker estava indisponivel.

### Commit Contexts

- `feat(docker-image): adicionar build multi-stage e entrypoint`
- `feat(docker-dev): adicionar compose e bootstrap com pnpm link`
- `feat(docker-env): adicionar scripts e exemplos de ambiente`
- `docs(docker): documentar bootstrap e runtime`
- `docs(changelog): registrar bootstrap Docker`

## [2026-03-28] - Falha terminal de publicacao no outbox do orchestrator

### Added

- Novo estado terminal `FAILED` para `QueuePublicationOutboxStatus`, permitindo fechar o registro do outbox sem mantê-lo elegivel para novo claim.
- Cobertura dedicada para falha terminal de publicacao no dominio, no dispatcher do orchestrator, nas leituras publicas/operacionais e no E2E de `document-jobs`.

### Changed

- `QueuePublicationOutboxDispatcherService` da `orchestrator-api` deixou de reagendar publish com falha e passou a finalizar o erro na primeira tentativa.
- `QueuePublicationFailureHandler` passou a ser o caminho oficial da falha de publicacao do outbox, persistindo `job`, `attempt` e `outbox` de forma terminal.
- `recordJobError` agora adiciona a transicao `FAILED` em `ingestionTransitions` quando a falha e terminal.

### Fixed

- Jobs aceitos pela API nao ficam mais presos em `PUBLISH_PENDING` quando a confirmacao de publish no broker falha.
- `GET /v1/parsing/jobs/:jobId` agora converge para `FAILED` nesse cenario, sem depender de `errorCode` ou `errorMessage` no contrato publico.
- O contexto operacional passou a refletir falha terminal de enfileiramento com `queuePublication.status=FAILED` e `lastError` preenchido.

### Technical Notes

- O `JobAttempt` inicial tambem passa a `FAILED` quando a publicacao falha antes de chegar ao worker.
- O outbox do `document-processing-worker` nao mudou; a terminalizacao imediata ficou restrita ao `orchestrator-api`.
- A validacao executada nesta entrega cobriu `corepack pnpm typecheck` e as suites focadas de dominio, aplicacao e E2E da `orchestrator-api` para queue publication failure.

### Commit Contexts

- `bug(domain): registrar falha terminal de publicacao em fila`
- `bug(orchestrator): terminalizar falhas do outbox na publicacao`
- `test(orchestrator): cobrir falhas terminais de queue publication`
- `docs(changelog): documentar falha terminal de queue publication`

## [2026-03-28] - Hardening do parsing de x-role na orchestrator-api

## [2026-03-28] - Outbox transacional para publicacao de jobs

### Added

- Modelo compartilhado de `queue_publication_outbox` no `shared-kernel`, com lease, retry exponencial, retencao e metadados de finalizacao por fluxo.
- Dispatcher dedicado na `orchestrator-api` e no `document-processing-worker` para publicar `ProcessingJobRequestedMessage` a partir do outbox e finalizar `job`, `attempt` e auditoria apos confirmacao.
- Contexto operacional do job com bloco `queuePublication`, incluindo status do outbox, owner service, flow, dispatch kind, tentativas de publish e ultimo erro.
- Cobertura de dominio, aplicacao, contrato e E2E para `PUBLISH_PENDING`, envio assíncrono, replay assíncrono e retry do worker via outbox.

### Changed

- O lifecycle de `ProcessingJob` passou a seguir `STORED -> PUBLISH_PENDING -> QUEUED`, mantendo `AttemptStatus.PENDING` como estado persistido pre-publicacao.
- `SubmitDocumentUseCase`, `ReprocessDocumentUseCase` e `ReplayDeadLetterUseCase` passaram a aceitar o request de forma assíncrona, persistindo `job`, `attempt` e outbox na mesma transacao.
- O `ProcessingFailureRecoveryService` deixou de publicar retry diretamente no broker e passou a gravar a nova tentativa no outbox transacional do worker.
- `AttemptExecutionCoordinator` passou a tratar mensagens duplicadas ou tardias com compare-and-set por status, ignorando consumo que chegue apos o avancar do `job` ou `attempt`.
- `POST /v1/parsing/jobs`, `POST /v1/parsing/jobs/:jobId/reprocess` e `POST /v1/parsing/dead-letters/:dlqEventId/replay` passaram a retornar `202` quando o job fica em `PUBLISH_PENDING`.

### Fixed

- O sistema deixou de depender de publish síncrono seguido de persistencia, eliminando a janela em que a fila podia receber uma mensagem valida sem o estado correspondente no banco.
- Retries do worker deixaram de cair em DLQ espurio por falha intermediaria entre broker e persistencia do novo estado.
- O ambiente in-memory da `orchestrator-api` passou a publicar de forma deterministica nos testes, evitando corridas artificiais entre dispatcher e simulacao do worker.

### Technical Notes

- A colecao `queue_publication_outbox` ganhou indices para `outboxId`, `(ownerService,status,availableAt)`, `jobId`, `attemptId`, `leaseExpiresAt` e TTL de `retentionUntil`.
- O dispatcher usa `publishedAt` no instante real do publish; os use cases deixaram de preencher esse campo antes da confirmacao.
- O `GET /v1/parsing/jobs/:jobId` agora pode expor `PUBLISH_PENDING`, e o `GET /v1/ops/jobs/:jobId/context` passou a mostrar o estado do outbox mais recente por job.
- A validacao executada nesta entrega cobriu `npm run typecheck`, suites de dominio de lifecycle, suites de aplicacao do orchestrator e worker, contratos do publisher in-memory e o E2E de `document-jobs`.

### Commit Contexts

- `feat(shared-outbox-kernel)`
- `bug(shared-outbox-redaction)`
- `feat(domain-publish-pending)`
- `feat(orchestrator-outbox-contracts)`
- `feat(orchestrator-outbox-storage)`
- `feat(orchestrator-outbox-dispatcher)`
- `feat(orchestrator-async-publication)`
- `feat(orchestrator-replay-publication)`
- `feat(orchestrator-ops-outbox-visibility)`
- `bug(orchestrator-inmemory-dispatch)`
- `feat(worker-outbox-contracts)`
- `feat(worker-outbox-storage)`
- `feat(worker-outbox-dispatcher)`
- `feat(worker-retry-outbox)`
- `feat(outbox-regression-coverage)`
- `feat(worker-outbox-regression-coverage)`
- `bug(domain-publish-pending-coverage)`
- `docs(changelog)`

### Added

- Helper HTTP compartilhado para resolver `traceId` e `AuditActor` de forma consistente nos controllers da `orchestrator-api`.
- Cobertura E2E para `x-role` invalido nos endpoints de submit, replay de DLQ e leitura de contexto operacional.

### Changed

- `x-role` ausente continua assumindo `OWNER`, mas qualquer valor presente fora de `OWNER` e `OPERATOR` agora retorna `400 VALIDATION_ERROR`.
- Os controllers `DocumentJobsController`, `DeadLettersController` e `OperationalJobsController` passaram a usar a mesma regra centralizada de parsing de headers.
- `docs/ddd/04-result-delivery.md` foi realinhado ao contrato atual de `x-role`.

### Fixed

- Headers `x-role` com typo, casing diferente ou valor arbitrario deixaram de receber privilegio efetivo de `OWNER`.
- Respostas de erro por header invalido passaram a preservar `x-trace-id` para correlacao operacional.

### Technical Notes

- O RBAC do `SimpleRbacAuthorizationAdapter` nao mudou; o endurecimento ficou restrito a borda HTTP.
- O payload do erro de header invalido segue o envelope padrao com `errorCode`, `message` e `metadata`.
- A validacao desta entrega cobriu `corepack pnpm typecheck` e o filtro E2E `rejects invalid x-role`; a suite E2E completa segue bloqueada por falhas preexistentes fora deste escopo.

### Commit Contexts

- `bug(orchestrator-role-header)`
- `feat(orchestrator-http-context)`
- `test(orchestrator-e2e-role-header)`
- `docs(result-delivery)`

## [2026-03-28] - Hardening de integridade do contexto do worker

### Added

- Gate explicito de integridade no carregamento de contexto do worker para validar coerencia entre `message`, `job`, `document` e `attempt` antes de qualquer leitura de binario ou mutacao de estado.
- Novo erro fatal `InconsistentProcessingContextError` para distinguir mismatch relacional de ausencia de recurso no fluxo de DLQ de aplicacao.
- Cobertura adicional de aplicacao para mismatch entre `attempt.jobId` e `job.jobId`, divergencia entre `job.documentId` e `document.documentId` e retornos corrompidos de repositorio no `ProcessingContextLoader`.

### Changed

- `ProcessingFailureRecoveryService` passou a tratar falhas de integridade de contexto com quarentena conservadora, persistindo DLQ e auditoria a partir da mensagem quando o contexto carregado nao for confiavel para mutacao.
- Logs e metadados de falha do worker passaram a registrar `contextIssue`, `missingResources` e `mismatches` para facilitar auditoria operacional e investigacao de corrupcao cruzada.
- `RedactionPolicyService` passou a preservar `contextIssue` e detalhes de `mismatches` como metadados operacionais em auditoria, logs e snapshots de DLQ.

### Fixed

- O worker deixou de aceitar `attemptId`, `jobId` e `documentId` inconsistentes entre mensagem e repositorios no caminho feliz.
- Falhas de contexto divergente nao mutam mais `job` e `attempt` potencialmente estrangeiros durante o recovery fatal.
- O fluxo de observabilidade deixou de mascarar indevidamente a evidencia estrutural de mismatch relacional em DLQ e auditoria.

### Technical Notes

- `AttemptExecutionCoordinator` permaneceu sem guards extras; a protecao ficou centralizada no `ProcessingContextLoader`.
- A validacao executada nesta entrega foi `corepack pnpm test:application -- --runInBand --runTestsByPath apps/document-processing-worker/tests/application/process-job-message.use-case.spec.ts` seguida de `corepack pnpm typecheck`.

### Commit Contexts

- `bug(worker-context-integrity)`
- `feat(worker-context-observability)`
- `docs(changelog)`

## [2026-03-27] - Refinos do painel operacional e bootstrap local

### Added

- Cards de totais operacionais no painel HTML para `traceIds`, itens de timeline, tentativas, eventos de telemetria, artefatos e registros de DLQ.
- Resumo por servico na secao de telemetria do painel, separando contagens de `logs`, `metrics` e `spans` antes da lista detalhada.
- Scripts raiz `build:api`, `build:worker`, `dev:api` e `dev:worker` para compilar e subir os servicos diretamente do workspace.

### Changed

- A tabela de artefatos do painel passou a exibir `pageNumber` e `retentionUntil`, junto de um texto explicativo sobre a origem segura do preview.
- As suites de aplicacao e E2E da `orchestrator-api` passaram a cobrir previews redigidos de artefatos `LLM_PROMPT` e `LLM_RESPONSE`, incluindo mascaramento de `cpf`, `email` e tokens.
- Os atalhos de bootstrap local passaram a usar `corepack pnpm` para nao depender de uma instalacao global do `pnpm` no `PATH`.

### Fixed

- O painel deixou de tratar ausencia de `traceIds` e de telemetria como listas silenciosamente vazias; agora os estados sem dados ficam explicitos na interface.
- A cobertura operacional passou a proteger o painel HTML contra regressao que volte a expor `promptText`, `responseText` ou segredos em previews derivados.

### Technical Notes

- `dev:api` continua subindo a API em `memory` por default na porta `3000`; para fluxo distribuido completo ainda e necessario definir runtime `real` e iniciar o worker com a infraestrutura externa.
- O lockfile foi realinhado ao grafo atual de workspaces para manter os links locais coerentes com os manifests ja declarados no repositorio.

### Commit Contexts

- `feat(orchestrator-ops-panel)`
- `feat(dev-scripts)`
- `bug(lockfile)`
- `docs(changelog)`

## [2026-03-26] - Painel operacional e telemetria consultavel por job

### Added

- Read model `telemetry_events` para logs, metricas e spans correlacionados por `jobId`, `attemptId` e `traceId`, com implementacoes `in-memory` e `Mongo`.
- Fan-out de observabilidade no runtime da `orchestrator-api` e do `document-processing-worker`, preservando o sink atual e persistindo uma copia consultavel em Mongo no modo `real`.
- Endpoint interno `GET /v1/ops/jobs/{jobId}/context` e pagina HTML `GET /ops/jobs/{jobId}` para inspecao operacional manual por job.
- Query operacional na `orchestrator-api` para agregar `job`, `attempts`, `result`, `audit_events`, `dead_letter_events`, `page_artifacts`, `traceIds`, `timeline` e `telemetry_events`.
- Servico de preview redigido de artefatos, com `previewText` truncado para `OCR_JSON`, `MASKED_TEXT`, `LLM_PROMPT` e `LLM_RESPONSE`.
- Cobertura adicional de aplicacao, E2E e contratos reais para o painel operacional, fan-out de telemetria e indices TTL/correlacao de `telemetry_events`.
- Runner raiz `tooling/scripts/run-all-tests.cjs` para consolidar a execucao dos grupos de Jest e imprimir um resumo final unico.

### Changed

- `RetentionPolicyService` passou a definir retencao de `30 dias` para telemetria consultavel, e `RedactionPolicyService` ganhou mascaramento dedicado para previews de leitura.
- Casos de uso da `orchestrator-api` passaram a emitir correladores operacionais consistentes (`jobId`, `documentId`, `attemptId`, `operation`) em logs, metricas e spans.
- `ProcessJobMessageUseCase` e a pipeline OCR/LLM do worker passaram a abrir spans de stage para `context_load`, `attempt_start`, `extraction`, `success_persist`, `failure_recovery`, `page_extraction`, `fallback_resolution` e `outcome_assembly`.
- A leitura operacional da API passou a consultar `page_artifacts` e `telemetry_events` por filtros especificos, evitando `list()` global no caminho do painel.
- `README.md`, `docs/database-schemas.md` e `docs/ddd/06-audit-observability.md` foram realinhados ao estado real do painel operacional e da telemetria persistida.

### Fixed

- O MVP deixou de depender apenas de console ou exporter OTLP para inspecao operacional; agora a trilha por job fica consultavel no proprio produto.
- Artefatos operacionais deixaram de expor `rawText`, `rawPayload`, `promptText` e `responseText` no endpoint JSON e na pagina HTML.
- As suites reais de infraestrutura passaram a proteger a existencia das colecoes `page_artifacts` e `telemetry_events`, incluindo seus indices de TTL e correlacao.
- O script raiz de testes voltou a produzir um resumo consolidado dos grupos de Jest sem depender de encadeamento shell no `package.json`.

### Technical Notes

- O painel continua interno e reutiliza os mesmos limites de leitura do MVP; nao houve novo papel RBAC nesta fase.
- O fluxo distribuido continua centrado em `traceId` proprio, sem arvore completa de spans OpenTelemetry entre todos os hops.
- Os endpoints externos de parsing nao tiveram breaking change; a superficie nova ficou restrita aos caminhos `GET /v1/ops/jobs/{jobId}/context` e `GET /ops/jobs/{jobId}`.

### Commit Contexts

- `feat(shared-telemetry-fanout)`
- `feat(orchestrator-ops-contracts)`
- `feat(orchestrator-ops-http-contracts)`
- `feat(orchestrator-ops-query)`
- `feat(orchestrator-ops-runtime)`
- `feat(orchestrator-ops-mongo)`
- `bug(orchestrator-ops-instrumentation-a)`
- `bug(orchestrator-ops-instrumentation-b)`
- `feat(orchestrator-ops-tests)`
- `feat(worker-telemetry-contracts)`
- `feat(worker-telemetry-runtime)`
- `feat(worker-stage-instrumentation)`
- `feat(worker-pipeline-observability)`
- `feat(worker-telemetry-tests)`
- `feat(test-runner)`
- `docs(operational-panel)`
- `docs(changelog)`

## [2026-03-25] - Hardening operacional da fase 3

### Added

- Executor remoto comum para fallback LLM no worker, com timeout por request, concorrencia limitada, retry com backoff e degradacao por target quando o provider externo falha.
- Backend opcional de observabilidade via `OTLP/HTTP` no `shared-kernel`, preservando os adapters locais como fallback de runtime.
- Suite real de contratos do `document-processing-worker` com `testcontainers`, cobrindo sucesso ponta a ponta, retry, DLQ terminal e verificacao de indices TTL/operacionais.
- Novos testes de dominio para export `OTLP`, politicas de redacao e fallback de configuracao de observabilidade.

### Changed

- `OpenRouterLlmExtractionAdapter` e `HuggingFaceLlmExtractionAdapter` passaram a usar a mesma politica de execucao remota, respeitando `LLM_REQUEST_TIMEOUT_MS`, `LLM_MAX_CONCURRENCY`, `LLM_MAX_RETRIES` e `LLM_RETRY_BASE_DELAY_MS`.
- `RedactionPolicyService` foi endurecido para operar por contexto (`audit`, `log`, `dead_letter`, `artifact`) e para bloquear tanto chaves sensiveis quanto conteudo livre com email, telefone, `cpf`, `cnpj`, `cep` e tokens.
- Casos de uso e gravadores de auditoria da API e do worker passaram a persistir `metadata` saneado e `redactedPayload` coerente em auditoria, logs operacionais e snapshots de DLQ.
- O bootstrap de runtime dos dois servicos passou a aceitar `OBSERVABILITY_MODE=local|otlp`, com fallback automatico para o modo local quando a configuracao OTLP estiver ausente ou invalida.
- `README.md` e `docs/ddd/06-audit-observability.md` foram realinhados ao estado real do codigo apos a fase 3.

### Fixed

- O fallback LLM remoto deixou de depender de requests sem timeout e sem limite de paralelismo, reduzindo risco de travamento ou explosao de chamadas simultaneas.
- Logs, eventos de auditoria e payloads de falha passaram a bloquear persistencia acidental de texto bruto, prompt, resposta de LLM e identificadores sensiveis.
- O runtime de observabilidade passou a cair de volta com seguranca para os adapters locais quando o modo `otlp` estiver mal configurado.
- A cobertura de testes passou a proteger explicitamente retry transitorio, timeout, erro nao retryavel e export observavel para collector HTTP.

### Technical Notes

- A suite real do worker continua opt-in e so roda com `RUN_REAL_INFRA_TESTS=true`.
- O contrato HTTP dos endpoints e o payload principal de fila nao foram alterados nesta fase.
- Os gates executados ao final ficaram verdes com `lint`, `typecheck` e `test`.

### Commit Contexts

- `feat(worker-remote-llm-runtime)`
- `feat(worker-remote-llm-providers)`
- `feat(shared-operational-observability)`
- `bug(worker-operational-redaction)`
- `feat(runtime-observability-bootstrap)`
- `bug(orchestrator-audit-redaction)`
- `feat(orchestrator-operational-hardening)`
- `feat(orchestrator-observability-tests)`
- `feat(worker-real-infra-tests)`
- `docs(operational-hardening)`

## [2026-03-25] - Simplificacao estrutural do orchestrator e worker

### Added

- Novos servicos comuns na `orchestrator-api` para auditoria, tratamento de falha de publicacao e orquestracao de jobs derivados.
- Novos servicos de aplicacao no worker para carregar contexto, iniciar tentativas, persistir sucesso e concentrar recovery de retry e DLQ.
- Novos estagios internos da pipeline OCR/LLM para extracao por pagina, resolucao de fallback, montagem de artifacts e assembly do `ProcessingOutcome`.
- Cobertura dedicada para `ProcessingSuccessPersister`, `ProcessingFailureRecoveryService` e para os novos estagios internos da pipeline.

### Changed

- `SubmitDocumentUseCase`, `ReprocessDocumentUseCase` e `ReplayDeadLetterUseCase` foram reduzidos para coordenacao de fluxo, validacao, logs e metricas, reaproveitando servicos comuns sem alterar contratos externos.
- `ProcessJobMessageUseCase` passou a atuar como coordenador fino de tracing, metricas e logs, delegando lifecycle, retry, DLQ e persistencia para servicos especializados.
- `OcrLlmExtractionPipelineAdapter` passou a apenas orquestrar estagios internos, mantendo `ExtractionPipelinePort.extract(...)` e o comportamento externo do worker.
- `RetentionPolicyService` e testes auxiliares foram ajustados para reforcar tipos canonicos e eliminar problemas residuais de lint.

### Fixed

- Falhas de lint restantes em imports de tipo, enum comparison, `any` em teste e serializacao de mock `fetch`.
- Duplicacao operacional entre orchestrator e worker na gravacao de auditoria, persistencia de sucesso e tratamento de falha de publicacao.
- Divergencia de lifecycle causada por entidades locais redundantes, agora removidas em favor do pacote `@document-parser/document-processing-domain`.

### Technical Notes

- Endpoints HTTP, DTOs externos, contratos de fila e o shape de `ProcessingJobRequestedMessage` permaneceram inalterados.
- Os fluxos de `submit`, `reprocess`, `replay`, retry e DLQ foram preservados semanticamente; a mudanca desta fase foi estrutural.
- Os quatro gates de raiz fecharam verdes ao final da fase: `lint`, `typecheck`, `build` e `test`.

### Commit Contexts

- `feat(orchestrator-common-services)`
- `feat(orchestrator-structural-refactor)`
- `bug(orchestrator-cleanup-tests)`
- `feat(worker-processing-services-a)`
- `feat(worker-processing-services-b)`
- `bug(worker-usecase-cleanup)`
- `feat(worker-processing-tests)`
- `feat(worker-pipeline-stages-a)`
- `feat(worker-pipeline-stages-b)`
- `bug(worker-pipeline-contracts)`
- `bug(worker-pipeline-golden)`
- `bug(shared-lint-retention)`
- `docs(changelog)`

## [2026-03-25] - Corretude de resultados, reuso deduplicado e DLQ de contexto

### Added

- Cobertura nova para a invariante de um unico `ProcessingResult` por `jobId` em adapters `in-memory`, contratos Mongo e fluxo de aplicacao da API.
- Novos cenarios de aplicacao do worker para contexto incompleto, cobrindo `dead_letter_events`, auditoria `PROCESSING_FAILED` e fechamento terminal quando `job` e `attempt` existem.
- Testes de dominio e contrato para o novo mascaramento reversivel do fallback LLM com placeholders por categoria.

### Changed

- Repositorios de `ProcessingResult` na API e no worker passaram a tratar `jobId` como chave logica de escrita, mantendo `resultId` como identificador estavel e adicionando unicidade Mongo por `processing_results.jobId`.
- O reuso deduplicado da `orchestrator-api` passou a copiar `promptVersion`, `modelVersion` e `normalizationVersion`, e a aplicar a mesma regra de lineage em `ProcessingJob` e `ProcessingResult`.
- O `SensitiveDataMaskingService` passou a gerar `maskedText + placeholderMap`, preservando semantica numerica e restaurando placeholders no texto consolidado antes da persistencia do resultado final.
- O worker passou a tratar contexto ausente antes do `startPendingAttempt`, roteando falhas observaveis para o fluxo de DLQ de aplicacao sem alterar o comportamento do listener frente a `nack(false, false)`.

### Fixed

- `ProcessingResult` duplicado para o mesmo job deixou de ser possivel pelos adapters padrao do projeto.
- Reuso em cadeia de resultado compativel nao perde mais `sourceJobId` original nem os version stamps tecnicos do resultado reutilizado.
- O fallback LLM deixou de destruir datas, doses, idades e outros numeros nao sensiveis ao mascarar texto para providers externos.
- Falhas de contexto do worker agora deixam trilha em `dead_letter_events` e auditoria de aplicacao, em vez de escaparem apenas para a DLQ do broker.

### Technical Notes

- O contrato HTTP e o payload RabbitMQ permaneceram inalterados nesta fase.
- A restauracao de placeholders acontece apenas no payload consolidado e no `ProcessingResult`; artefatos tecnicos de `MASKED_TEXT`, prompt e resposta continuam mascarados.
- O indice unico em `processing_results.jobId` pressupoe ausencia de duplicatas legadas no banco antes do rollout.

### Commit Contexts

- `bug(orchestrator-result-contracts)`
- `bug(orchestrator-result-repository)`
- `bug(orchestrator-result-infra-tests)`
- `bug(worker-result-repository)`
- `bug(worker-llm-masking)`
- `bug(worker-context-dlq)`
- `bug(worker-llm-contracts)`
- `bug(worker-llm-domain)`
- `docs(changelog)`

## [2026-03-25] - Audit/Observability com traceId, TTL e replay manual de DLQ

### Added

- Base vendor-agnostic de observabilidade no `shared-kernel`, com `LoggingPort`, `MetricsPort`, `TracingPort`, adapters JSON para runtime e adapters em memoria para testes.
- Politicas canonicas de `redaction` e `retention` para proteger logs, `redactedPayload` e colecoes observaveis sem vazar `rawText`, `rawPayload`, `promptText`, `responseText` ou binarios.
- Correlacao ponta a ponta por `traceId`, da entrada HTTP (`x-trace-id`) ate o payload da fila e o processamento do worker.
- Novo endpoint owner-only `POST /v1/parsing/dead-letters/:dlqEventId/replay` para replay manual de DLQ com criacao de novo job de reprocessamento.

### Changed

- `AuditEventRecord`, `DeadLetterRecord`, `ProcessingResultRecord` e `PageArtifactRecord` passaram a carregar metadados de agregacao, `traceId`, `retentionUntil` e, quando aplicavel, `replayedAt`.
- `SubmitDocumentUseCase`, `GetJobStatusUseCase`, `GetProcessingResultUseCase`, `ReprocessDocumentUseCase` e `ProcessJobMessageUseCase` passaram a emitir spans, logs estruturados, metricas e auditoria com payload redigido.
- `GET /v1/parsing/jobs/:jobId` agora registra `JOB_STATUS_QUERIED`, e os adapters Mongo criam TTL indexes para `audit_events`, `dead_letter_events`, `processing_results` e `page_artifacts`.
- `ReplayDeadLetterUseCase` marca `dead_letter_events.replayedAt` apenas apos publish bem-sucedido e registra `DEAD_LETTER_REPLAY_FAILED` quando o replay falha.

### Fixed

- O worker e a API deixaram de perder a correlacao operacional entre HTTP, fila, auditoria e DLQ durante retries, falhas terminais e reprocessamentos.
- Logs e eventos observaveis agora bloqueiam persistencia acidental de texto bruto de OCR, prompts, respostas de LLM e outros payloads sensiveis.
- A estrategia de retencao passou a ser canonica entre API e worker, evitando expiracao inconsistente entre resultados, artefatos e auditoria.

### Technical Notes

- O shape JSON dos endpoints de jobs e resultados foi preservado; a unica mudanca externa no fluxo existente foi o header `x-trace-id`.
- O replay manual nao reabre o job falhado: ele cria um novo job com novo `jobId`, novo `attemptId`, `attemptNumber = 1` e `reprocessOfJobId` apontando para o job original.
- Registros legados sem `retentionUntil` continuam legiveis; a expiracao automatica passa a valer apenas para os dados persistidos com o novo contrato.

### Commit Contexts

- `feat(shared-observability-core)`
- `feat(shared-observability-contracts)`
- `feat(document-domain-observability)`
- `feat(orchestrator-observability-contracts)`
- `feat(orchestrator-observability-infra)`
- `feat(orchestrator-observability-http)`
- `feat(orchestrator-observability-jobs)`
- `feat(orchestrator-observability-results)`
- `feat(worker-observability-contracts)`
- `bug(worker-observability-runtime)`
- `feat(worker-observability-repositories)`
- `feat(orchestrator-observability-tests-a)`
- `feat(orchestrator-observability-tests-b)`
- `bug(observability-lifecycle-tests)`
- `feat(worker-observability-tests)`
- `docs(changelog)`

## [2026-03-25] - Guardrails de template e alinhamento documental do MVP

### Added

- Novos guardrails de teste na `orchestrator-api` para garantir que contratos HTTP, mensagens de fila e adapters continuem sem `templateId`, `templateVersion`, `templateStatus` e `matchingRules` enquanto `Template Management` permanecer inativo.
- Novo teste de guardrail arquitetural para verificar que contratos, schemas e codigo runtime do MVP continuam livres de colecoes e comandos de template, preservando `compatibilityKey` como unica chave de reaproveitamento.

### Changed

- `CompatibilityKey` e os testes de submissao e reutilizacao foram reforcados para deixar explicito que o reaproveitamento compativel depende apenas de `hash`, `requestedMode`, `pipelineVersion` e `outputVersion`.
- Os testes de heuristica do worker passaram a afirmar que `checkboxFindings` e `criticalFieldFindings` continuam sendo pistas internas de fallback, e nao metadados administrativos de template.
- `docs/database-schemas.md`, `docs/ddd/04-result-delivery.md`, `docs/ddd/05-template-management.md` e `docs/ddd/06-audit-observability.md` foram realinhados ao estado atual do codigo e aos limites reais do MVP.

### Fixed

- A documentacao deixou de insinuar `ProcessingResult` com `FAILED`, colecoes de template no schema do MVP e uma stack de observabilidade completa ja implementada no repositorio.
- A suite de testes agora protege explicitamente o contrato minimo de status, resultado e fila contra vazamento acidental de campos de template.

### Technical Notes

- `processing_results` continua indexado por `compatibilityKey` para deduplicacao e nao por qualquer identificador de template.
- `Template Management` segue documentado como contexto futuro, sem impacto no runtime atual de `orchestrator-api` e `document-processing-worker`.

### Commit Contexts

- `bug(worker-heuristics)`
- `bug(orchestrator-compatibility)`
- `feat(orchestrator-template-guardrails)`
- `feat(orchestrator-contract-guardrails)`
- `docs(result-delivery)`
- `docs(template-observability)`

## [2026-03-25] - Result Delivery MVP endurecido na orchestrator-api

### Added

- Suite dedicada de aplicacao para `GetJobStatusUseCase` e `GetProcessingResultUseCase`, cobrindo RBAC de leitura, `NOT_FOUND`, `PARTIAL`, `reusedResult` e auditoria `RESULT_QUERIED`.
- Cobertura adicional de aplicacao para `ReprocessDocumentUseCase`, incluindo validacao de `reason`, job inexistente, restricao para `OPERATOR` e verificacao do novo `JobAttempt`.
- Novos cenarios E2E para o envelope HTTP de erro, defaults de `x-actor-id` e `x-role` e reprocessamento bem-sucedido sem sobrescrever o historico anterior.

### Changed

- O contrato interno HTTP da API passou a declarar explicitamente `HttpErrorResponse` com `errorCode`, `message` e `metadata?`, preservando o wire format ja exposto.

### Fixed

- `DocumentJobsController` passou a montar respostas de erro por um unico caminho tipado para `VALIDATION_ERROR`, `NOT_FOUND`, `AUTHORIZATION_ERROR` e falhas inesperadas.

### Technical Notes

- Nenhum endpoint novo foi introduzido e os contratos `JobResponse` e `ResultResponse` permaneceram minimos.
- `GET /result` continua retornando `404 NOT_FOUND` quando o job existe mas ainda nao ha `ProcessingResult` persistido, inclusive para jobs `FAILED`.

### Commit Contexts

- `bug(orchestrator-http)`
- `feat(orchestrator-tests-application)`
- `feat(orchestrator-tests-e2e)`
- `docs(changelog)`

## [2026-03-25] - OCR/LLM Extraction MVP no worker

### Added

- Taxonomias canonicas de `ExtractionWarning` e `FallbackReason`, alem dos novos artefatos tecnicos `LLM_PROMPT` e `LLM_RESPONSE`.
- Tipos internos do contexto de extracao para `PageExtraction`, `FallbackTarget`, `TargetLocator`, classificacao de manuscrito e estado de checkbox.
- Pipeline real no `document-processing-worker` com etapas nomeadas de renderizacao, OCR, normalizacao, heuristicas, mascaramento, fallback por alvo, consolidacao e `ProcessingOutcome`.
- Adapters internos deterministas para renderizacao por pagina, OCR e fallback LLM local, com suporte configuravel a providers externos via `OpenRouter` e `HuggingFace`.
- Cobertura nova de dominio, aplicacao, contrato e golden dataset para o fluxo OCR/LLM do worker.

### Changed

- `DocumentProcessingWorkerModule` passou a usar a pipeline real por padrao, mantendo o adapter simulado apenas para cenarios controlados.
- `ProcessingOutcomePolicy`, `ProcessingResult` e fechamento de `JobAttempt` passaram a refletir a taxonomia oficial de warnings, `fallbackReason` e os marcadores textuais canonicos do MVP.
- Os testes do worker e o E2E da API foram alinhados ao marcador textual `[ilegivel]` e aos novos contratos canonicos da extracao.

### Fixed

- Fallbacks de pagina ou documento inteiro nao ocultam warnings de alvos locais quando a recuperacao global realmente substitui o texto base.
- A consolidacao de checkbox ambiguo nao corrompe mais o marcador original antes da etapa de heuristica.
- Conteudo ilegivel puro deixa de disparar fallback global indevido quando ainda existe payload OCR utilizavel para classificar o resultado como `PARTIAL`.

### Commit Contexts

- `feat(shared-kernel)`
- `feat(document-domain)`
- `feat(worker-extraction-domain)`
- `feat(worker-extraction-services)`
- `feat(worker-extraction-adapters)`
- `feat(worker-llm-providers)`
- `feat(worker-pipeline)`
- `bug(worker-policy)`
- `feat(worker-tests-domain)`
- `feat(worker-tests-contracts-a)`
- `feat(worker-tests-contracts-b)`
- `feat(worker-tests-flow)`
- `bug(orchestrator-e2e)`
- `docs(ocr-llm-extraction)`

## [2026-03-25] - Refinamento do DDD de OCR/LLM Extraction

### Changed

- `docs/ddd/03-ocr-llm-extraction.md` foi reestruturado para explicitar fronteiras com `Ingestion` e `Document Processing`, alinhar a extracao ao modelo canonico de `JobAttempt` e `ProcessingOutcome`, formalizar a linguagem ubiqua operacional e documentar o estado atual do worker contra o desenho alvo.

### Commit Contexts

- `docs(ddd)`

## [2026-03-25] - Document Processing com lifecycle compartilhado, retry por TTL e DLQ

### Added

- Novo pacote `document-processing-domain` com modelos canonicos de `ProcessingJob`, `JobAttempt`, `ProcessingResult` e `DeadLetterRecord`.
- Maquinas de estado puras e servicos compartilhados para lifecycle, classificacao de falha, versionamento tecnico e politica de retry.
- Novos estados oficiais de tentativa: `PENDING`, `PARTIAL`, `TIMED_OUT` e `MOVED_TO_DLQ`.
- Topologia RabbitMQ com fila principal, filas de retry por TTL e fila de DLQ derivadas da fila base.
- `UnitOfWorkPort` e implementacoes `in-memory` e `Mongo` no worker.
- Nova cobertura de dominio para lifecycle de job e attempt, alem de contract tests de retry e DLQ no publisher.

### Changed

- `SubmitDocumentUseCase` e `ReprocessDocumentUseCase` agora persistem o primeiro `JobAttempt` como `PENDING` antes do publish e so promovem para `QUEUED` apos confirmacao.
- `ProcessJobMessageUseCase` passou a usar o lifecycle compartilhado para `PROCESSING`, `COMPLETED`, `PARTIAL`, retry e `MOVED_TO_DLQ`.
- API e worker deixaram de manter `ProcessingJobRecord` e `JobAttemptRecord` em duplicidade local; ambos consomem o mesmo shape do pacote compartilhado.
- Os adapters de fila passaram a expor `publishRequested` e `publishRetry`, escondendo nomes de filas dos casos de uso.

### Fixed

- Falha de publicacao inicial em fila agora preserva `JobAttempt` em `PENDING` em vez de perder o `attemptId`.
- Reuso de resultado compativel foi alinhado ao novo modelo, no qual `ProcessingResult` terminal so existe para `COMPLETED` e `PARTIAL`.
- Falha ao agendar retry no worker agora fecha o job em `FAILED`, registra `DeadLetterRecord` e encaminha a mensagem para a DLQ operacional.

### Technical Notes

- O payload minimo da fila permaneceu inalterado: `documentId`, `jobId`, `attemptId`, `requestedMode`, `pipelineVersion` e `publishedAt`.
- As filas derivadas seguem o padrao `${main}.retry.1`, `${main}.retry.2`, `${main}.retry.3` e `${main}.dlq`.
- Os testes de infraestrutura real continuam protegidos por `RUN_REAL_INFRA_TESTS=true`.

### Commit Contexts

- `feat(shared-kernel)`
- `feat(document-domain-base)`
- `feat(document-domain-lifecycle)`
- `feat(document-domain-versioning)`
- `feat(workspace-domain)`
- `feat(testkit)`
- `feat(orchestrator-setup)`
- `feat(orchestrator-contracts)`
- `feat(orchestrator-usecases)`
- `bug(orchestrator-compatibility)`
- `feat(orchestrator-contract-tests)`
- `feat(worker-setup)`
- `feat(worker-contracts)`
- `feat(worker-infra)`
- `feat(worker-runtime)`
- `feat(worker-lifecycle)`
- `docs(changelog)`

## [2026-03-25] - Ingestion MVP com infraestrutura real e compatibilidade por chave

### Added

- `ingestionTransitions` nos `ProcessingJobRecord` da API e do worker para registrar `RECEIVED`, `VALIDATED`, `STORED`, `DEDUPLICATED`, `REPROCESSED` e `QUEUED`.
- `compatibilityKey` nos `ProcessingResultRecord` para lookup do resultado compativel mais recente.
- `CompatibleResultLookupPort`, `UnitOfWorkPort` e `BinaryStoragePort.delete` no `orchestrator-api`.
- `PageCountPolicy` e `DocumentStoragePolicy` para fechar as regras de contagem de paginas e persistencia canonica.
- Adapters reais de `MongoDB`, `MinIO` e `RabbitMQ` no `orchestrator-api`.
- Adapters reais de `MongoDB`, `MinIO` e `RabbitMQ` no `document-processing-worker`.
- Bootstrap por `process.env` para os dois servicos, com `memory` como modo padrao e `real` como modo de infraestrutura externa.
- Contract tests reais com `testcontainers` para a infraestrutura do `orchestrator-api`, protegidos por `RUN_REAL_INFRA_TESTS=true`.
- Nova cobertura de dominio para as politicas de ingestao e ampliacao da cobertura de aplicacao para falha de publish, deduplicacao e compensacao de upload.

### Changed

- `SubmitDocumentUseCase` foi refatorado para um fluxo nomeado e em duas etapas: persistencia transacional, publish e so depois criacao do primeiro `JobAttempt`.
- `ReprocessDocumentUseCase` foi alinhado ao mesmo padrao de persistir antes, publicar depois e criar `JobAttempt` apenas apos publish bem-sucedido.
- O worker passou a persistir `compatibilityKey` ao gravar `ProcessingResult`.
- O publisher em memoria da API passou a simular melhor a semantica assincrona da fila, e os E2E foram ajustados para polling de status.
- `OrchestratorApiModule` e `DocumentProcessingWorkerModule` foram preparados para os novos contratos e adapters.

### Fixed

- Reuso de resultado agora ignora `FAILED`.
- Falha de publicacao em fila deixa o job persistido com erro transitorio e sem `JobAttempt`.
- Falha na primeira transacao apos upload remove o binario recem-gravado do storage.
- O worker e os testes foram atualizados para o novo shape compartilhado de `ProcessingJobRecord` e `ProcessingResultRecord`.

### Technical Notes

- O runtime real exige `MONGODB_URI`, `MINIO_ENDPOINT`, `MINIO_PORT`, `MINIO_USE_SSL`, `MINIO_ACCESS_KEY`, `MINIO_SECRET_KEY`, `MINIO_BUCKET_ORIGINALS`, `RABBITMQ_URL` e `RABBITMQ_QUEUE_PROCESSING_REQUESTED`.
- O `ProcessingJob.status` de jobs deduplicados continua terminal em `COMPLETED` ou `PARTIAL`; `DEDUPLICATED` fica registrado em `ingestionTransitions`.
- Os contract tests reais ficaram `skip` por padrao para nao exigir Docker em toda execucao local.

### Commit Contexts

- `feat(deps)`
- `bug(lockfile)`
- `feat(orchestrator-contracts)`
- `feat(worker-contracts)`
- `feat(orchestrator-domain)`
- `feat(orchestrator-jobs)`
- `feat(orchestrator-usecase)`
- `bug(orchestrator-queue)`
- `feat(orchestrator-runtime)`
- `feat(orchestrator-bootstrap)`
- `feat(orchestrator-tests)`
- `feat(worker-runtime)`
- `feat(worker-queue)`
- `feat(worker-bootstrap)`
- `feat(worker-tests)`
- `docs(ingestion)`

## [2026-03-25] - Base inicial do MVP

### Added

- Monorepo `pnpm` com workspace raiz, configuracoes compartilhadas de TypeScript, ESLint e Jest.
- Pacote `shared-kernel` com enums, constantes, erros e contratos tecnicos compartilhados.
- Pacote `testkit` com builders, fakes, helpers e harness para sustentar a estrategia TDD.
- App `orchestrator-api` em `NestJS` com estrutura hexagonal, contratos, dominio, casos de uso, adapters e bootstrap HTTP.
- App `document-processing-worker` em `NestJS` com estrutura hexagonal, consumo de fila, pipeline simulada, retries e DLQ em memoria.
- Suites de teste separadas em `domain`, `application`, `contracts` e `e2e` para os dois servicos.

### Changed

- `README.md` foi alinhado ao context map do MVP e ao contrato externo minimo.
- `docs/ddd/04-result-delivery.md` foi ajustado para refletir `payload` textual e RBAC simples `OWNER` e `OPERATOR`.
- `docs/database-schemas.md` foi reduzido ao escopo real do MVP, removendo `Template Management` do schema publico.
- `docs/plano-implementacao.md` foi atualizado para refletir a base tecnica efetivamente implementada.

### Fixed

- Configuracao raiz de lint, typecheck e testes foi estabilizada para o workspace atual.
- `.gitignore` passou a ignorar artefatos de build e `*.tsbuildinfo`.

### Technical Notes

- O contrato externo atual do MVP expoe apenas `jobId`, `documentId`, `status`, `requestedMode`, `pipelineVersion`, `outputVersion`, `confidence`, `warnings` e `payload`.
- O runtime padrao desta base usa adapters em memoria para storage, repositorios e fila, preservando o ciclo TDD antes da troca por infraestrutura real.
- O banco compartilhado entre API e worker continua sendo uma decisao do MVP, mas cada servico mantem seu proprio hexagono.

### Commit Contexts

- `feat(workspace)`
- `bug(tooling)`
- `feat(testing)`
- `feat(shared-kernel)`
- `feat(testkit)`
- `feat(orchestrator)`
- `feat(orchestrator-domain)`
- `feat(orchestrator-app)`
- `feat(orchestrator-adapters)`
- `feat(orchestrator-http)`
- `feat(orchestrator-tests)`
- `feat(worker)`
- `feat(worker-domain)`
- `feat(worker-app)`
- `feat(worker-adapters)`
- `feat(worker-bootstrap)`
- `feat(worker-tests)`
- `docs(readme)`
- `docs(ddd)`
- `docs(data)`
- `docs(plan)`
