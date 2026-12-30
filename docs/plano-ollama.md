# Plano: LLM local com Ollama

- Status: etapa 1 feita em 2026-12-29 ([ADR 0003](adr/0003-llm-local-com-ollama.md)); etapas 2 a 4 aguardando aprovação do Eduardo
- Data: 2026-12-25

## Objetivo

Ler melhor letra de mão, checkbox e página ruim em documentos reais, sem que nada saia do computador. Hoje o LLM só é acionado por marcadores de teste no texto.

## O que medi

Rodei o Tesseract em oito imagens geradas de uma ficha fictícia. "Letra de mão" aqui são fontes do Windows que a imitam, mais fáceis que escrita real.

| Imagem | Confiança média | O que aconteceu |
| --- | --- | --- |
| Impressa | 96 | Tudo certo |
| Borrada | 88 | **Sumiram 12 das 23 palavras, sem aviso** |
| Baixa resolução | 66 | `68,4` virou `cosa`, com confiança 0 |
| Com muito ruído | sem texto | Nenhuma palavra |
| Letra de mão, 3 fontes | 94, 85 e 80 | `500` virou `SOO` (66), `Maria` virou `Marta` (**93**) |
| Checkbox | 95 | Os três quadrados sumiram ou viraram `[]`; não dá para saber qual estava marcado |

Conclusões:

1. **A confiança real do Tesseract ajuda, mas não basta.** Ela acusa parte dos erros. `Marta` com 93 e as linhas que somem passam despercebidos. Hoje nem isso usamos: o worker grava 0,9 sempre que há algum texto.
2. **O modelo precisa ver a imagem.** Mandar só o texto do OCR o faria adivinhar o que falta.
3. **Checkbox precisa de um passo próprio**, porque o OCR não deixa rastro do quadrado.

## Regras

**Quando o modelo entra** (`LLM_FALLBACK`):

| Modo | Uso |
| --- | --- |
| `disabled` | Padrão. Só o Tesseract, como hoje |
| `doubtful` | Páginas sem texto ou com palavras de baixa confiança. Os limites saem da etapa 1 |
| `always` | Todas as páginas. É o modo para fichas à mão, porque a confiança não acusa todos os erros |

**O que ele pode fazer:**

- Transcrever a página, com `[ilegivel]` no que não conseguir ler. Nada de resumir, corrigir ou completar.
- **Um texto que veio do modelo nunca sai como `COMPLETED`.** Sai como `PARTIAL`, com um aviso novo, `LLM_TEXT_NEEDS_REVIEW`. Um modelo pode inventar um nome ou uma dose com aparência perfeita, e isso é pior que um `[ilegivel]`.
- A leitura do Tesseract continua guardada nos artefatos, para comparação.
- Se o Ollama estiver desligado ou demorar, o documento sai com o texto do Tesseract e o aviso `LLM_FALLBACK_UNAVAILABLE`, que já existe.

**Privacidade:** a imagem da página não pode ser mascarada, então ela só vai para o Ollama. OpenRouter e Hugging Face nunca recebem imagem. O worker recusa modelos `cloud` do Ollama, que rodam fora do computador.

## Etapas

Cada etapa é um PR. A 1 vale sozinha, mesmo que o resto não siga.

### 1. Confiança verdadeira

- Usar a confiança por palavra do Tesseract no lugar do 0,9 fixo.
- Avisar (`PARTIAL`) quando a página tiver leitura duvidosa.
- Detectar linhas que sumiram: áreas com tinta onde o OCR não achou texto.

**Pronto quando:** as imagens borrada e de baixa resolução saem como `PARTIAL`, e a impressa continua `COMPLETED`.

### 2. Teste dos modelos, antes de integrar

Comparar com cerca de 15 páginas de resposta conhecida: impressas, fotografadas, manuscritas e com checkbox. Os modelos cabem na RTX 3050 de 8 GB pelo tamanho do download; o uso real de memória será medido.

| Modelo | Tamanho | Por que testar |
| --- | --- | --- |
| `qwen3-vl:4b-instruct` | 3,3 GB | Aceita instruções livres e deixa folga na placa |
| `qwen3-vl:8b-instruct` | 6,2 GB | Bem falado para manuscrito; pode ficar apertado |
| `glm-ocr` | 1,8 a 2,7 GB | Feito para OCR, mas só documenta comandos fixos |

Medir: palavras certas, **palavras inventadas**, números e datas errados, checkbox certos e segundos por página.

**Segue para a etapa 3 se** o modelo errar menos números e datas que o Tesseract nas páginas ruins, com inventadas raras e até 60 segundos por página. Senão, paro e mostro os números.

### 3. Ligar o Ollama à pipeline

- Adaptador novo em `worker/llm/ollama.py`, pela API nativa `/api/chat`, com a imagem, `temperature: 0`, `num_ctx` explícito (o padrão corta prompts grandes sem avisar) e uma página por vez.
- O alvo do fallback passa a levar a imagem da página, além do texto.
- Configuração: `LLM_FALLBACK`, `OLLAMA_BASE_URL`, `OLLAMA_MODEL` e tempo limite próprio, porque os 8 segundos atuais não bastam.
- Testes com um Ollama falso no CI e um teste opcional com o real.

**Pronto quando:** uma ficha manuscrita passa do upload ao resultado, e desligar o Ollama no meio não derruba o job.

### 4. Checkbox

- Achar os quadrados na imagem e medir o preenchimento. Isso é geometria simples e não inventa resposta.
- Pedir ajuda ao modelo só nos casos em dúvida.
- Sair no formato que os templates já entendem: `Febre: [marcado]`.

**Pronto quando:** os checkbox das páginas de teste aparecem no template com o estado certo, e os duvidosos saem com `AMBIGUOUS_CHECKBOX`.

Atualizo manual, README e changelog em cada etapa e registro as decisões no ADR 0003.

## Limites conhecidos

- **Docker:** o worker dentro do Docker do WSL não alcança o Ollama do Windows (testado). Com o LLM ligado, o worker roda direto no Windows, pelo `start-dev.ps1`. Expor o Ollama na rede resolveria, mas ele não tem senha.
- **Placa disputada:** outros projetos usam o mesmo Ollama e trocam o modelo carregado. O documento só fica mais lento, ou sai com o aviso.
- **Espera:** `submit-and-wait` desiste em 15 segundos. Com o LLM, o caminho é buscar o resultado pelo `jobId`.
- **Resultado guardado:** ligar o LLM não refaz documentos já lidos; use `forceReprocess=true`. É a mesma regra dos templates (ADR 0001).

## Decisões do Eduardo

1. **Começar pela etapa 1?** Recomendo que sim: ela não depende de modelo e corrige o `COMPLETED` enganoso.
2. **`PARTIAL` para todo texto do modelo?** Recomendo que sim. O custo é conferir mais documentos.
3. **Páginas de teste:** preciso de 5 a 10 fichas à mão, fotografadas, **com dados inventados**. Sem elas, a etapa 2 mede fontes de computador, não letra de gente.

## Fontes

- Modelos: [qwen3-vl](https://ollama.com/library/qwen3-vl/tags), [glm-ocr](https://ollama.com/library/glm-ocr)
- Ollama: [API de chat](https://docs.ollama.com/api/chat.md)
- [Relato de uso do Qwen3-VL 8B em manuscrito](https://www.autodidacts.io/usable-local-ai-handwriting-recognition)
- Risco de invenção: [estudo de alucinação em OCR com modelos de visão](https://arxiv.org/pdf/2607.24077)
- Checkbox: [CheckboxQA](https://arxiv.org/pdf/2504.10419)
