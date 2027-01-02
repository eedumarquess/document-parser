# ADR 0005: Remover o fallback de LLM e a classificação por âncoras

- Status: decidido com o Eduardo em 2027-01-02 e implementado
- Substitui os itens 4, 5 e 6 do [ADR 0001](0001-ativar-template-management.md). O [ADR 0003](0003-llm-local-com-ollama.md) deixa de valer

## Contexto

- O fallback de LLM só era acionado por marcadores de teste no texto. Páginas de imagem não tinham trecho para mandar, então documento de verdade nunca chegava ao modelo.
- A classificação por âncoras vinha desligada. Desde o [ADR 0004](0004-template-dirige-a-leitura.md), o template é escolhido no envio, e só assim as perguntas são respondidas e os campos são lidos por posição.
- Os dois caminhos custavam código, configuração, testes e documentação sem mudar a leitura de nenhum documento real.

## Decisões

1. **Não há fallback de LLM.** Saem os provedores, o mascaramento, os artefatos `MASKED_TEXT`, `LLM_PROMPT` e `LLM_RESPONSE`, as variáveis `LLM_*`, `OPENROUTER_*` e `HUGGINGFACE_*`, e os campos `fallbackUsed`, `fallbackReason`, `promptVersion` e `modelVersion`.
2. **O sistema não descobre o template sozinho.** Saem `matchingRules`, `POST /v1/templates/classify`, a tela "Testar classificação" e `TEMPLATE_CLASSIFICATION_MODE`.
3. **Sem template escolhido, a leitura é OCR, avaliação de qualidade e consolidação.**
4. **O que já foi gravado continua abrindo.** `matchingRules` em versões salvas ou em corpos de requisição é ignorado, e resultados antigos com `templateMatch` classificado (`MATCHED`, `UNKNOWN`, `AMBIGUOUS`) ainda são lidos.

## Consequências

- O contrato da API encolhe: uma rota e alguns campos deixam de existir, e publicar um template não exige mais âncoras.
- Os passos de alinhamento continuam usando `anchors`: são os rótulos impressos que acham a página, e não têm relação com a classificação removida.
- Motores com modelo, como a leitura de letra de mão (itens 5 e 6 do ADR 0004), continuam possíveis como `ReadingEngine`.
