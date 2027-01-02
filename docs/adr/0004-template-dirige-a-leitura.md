# ADR 0004: O template dirige a leitura

- Status: decidido com o Eduardo em 2026-12-30. Itens 1 a 3 (issue #11), 4 (issue #20), 7 (issue #13) e 8 (issues #12 e #16) implementados. Do item 5, o motor por ponto e o padrão do template (issue #18); os motores reserva, ainda não. O item 6, também não
- Muda o [ADR 0001](0001-ativar-template-management.md) nos itens 5 (checkboxes por rótulo) e 7 (chave de compatibilidade)

No ADR 0001, o template só separava valores de um texto já lido, e por isso ficava fora da chave de compatibilidade. Isso não funciona em formulários: nas fichas de teste, nenhum campo foi achado. O template passa a mandar na leitura: define as etapas e a ordem delas, os pontos de interesse e os motores de cada um. Os termos estão no [glossário](../../GLOSSARY.md).

## Decisões

1. **O template é escolhido no envio.** Sem escolha, a leitura é a de hoje. Em três das sete fichas, o texto lido não bastava para descobrir o template.
2. **Template e versão entram na chave de compatibilidade**, só quando escolhidos no envio. Sem isso, corrigir um template devolveria o resultado antigo.
3. **A nova tentativa automática mantém a versão do envio. O reprocessamento usa a publicada no momento.**
4. **A ordem das etapas vem do template.** Cada etapa declara do que precisa, e uma ordem impossível é recusada ao salvar.
5. **O motor é escolhido por ponto de interesse, com motores reserva**, acionados só em caso de dúvida.
6. **Leitura de modelo de visão é sempre dúvida.** Um modelo pode inventar um valor convincente. A consequência é que ficha com letra de mão termina em `PARTIAL`.
7. **Página que não encaixa no template não é lida.** É melhor devolver "não lido" que um valor do lugar errado.
8. **`checkboxes` sai do template e dá lugar a perguntas.** Eles só funcionavam com marcadores de teste no texto.

## O que foi medido

Protótipo de 2026-12-29, na primeira página de sete fichas fictícias com gabarito. As fichas são geradas por computador: letra de gente e foto de verdade não foram medidas.

| O que foi lido | Template atual | Por posição, com motor por ponto |
| --- | --- | --- |
| Perguntas, pela tinta em cada opção | 0 de 42 | 40 de 42 |
| Campos impressos, 2 fichas boas | 0 de 12 | 7 a 9 de 12 |
| Campos impressos, 5 fichas com ruído | 0 de 30 | 0 de 30 |
| Campos à mão | 0 de 28 | 0 de 28 |

- Tratar como dúvida a pergunta com mais de uma opção marcada, ou nenhuma, deu 29 certas, 13 em dúvida e nenhuma errada sem aviso. O limite de tinta foi escolhido nas mesmas fichas.
- Alinhar a página pelos rótulos impressos levou as perguntas de 38 para 40. Em três fichas, porém, o OCR achou no máximo quatro rótulos.
- Limpar o ruído antes do OCR ajudou em três fichas e piorou outras duas. Nenhum modelo de visão foi testado ainda.

Medição de 2026-12-30 (issue #16), com `document_parser.measurement`, as 49 perguntas nas sete fichas e as páginas alinhadas. São 342 leituras: a pergunta de condutas da ficha 01 não tem gabarito.

| Perguntas | Certas | Em dúvida | Erradas sem aviso | Não lidas |
| --- | --- | --- | --- | --- |
| Tinta comparada com a opção mais vazia | 144 | 36 | 16 | 146 |
| Tinta dentro da opção e círculo em volta | 194 | 2 | 0 | 146 |

- As não lidas são de páginas que não encaixam, porque o OCR acha poucos rótulos: as fichas 06 e 07 inteiras e a página 3 das fichas 03 e 04. Por isso a meta de 80% de certas ainda não foi atingida (57%). O caminho é a issue #14.
- Os limites de tinta foram escolhidos nas mesmas fichas em que foram medidos.

Medição de 2027-01-01 (issue #14): a causa das páginas que não encaixavam não era falta de rótulos impressos, e sim o modo automático de segmentação de página do Tesseract, que falha em scans ruidosos. Uma segunda tentativa de OCR com `--psm 11` (texto esparso), só quando a primeira falha, resolveu a maior parte sem tocar no alinhamento por rótulos nem precisar das linhas do formulário.

| Perguntas | Certas | Em dúvida | Erradas sem aviso | Não lidas |
| --- | --- | --- | --- | --- |
| Antes (issue #16) | 194 | 2 | 0 | 146 |
| Com a segunda tentativa de OCR | 249 | 11 | 1 | 81 |

- A meta de 80% certas segue sem ser atingida (73%). A ficha 06 continua sem encaixar em nenhuma página; nela, nenhum modo de `--psm` testado (3, 4, 6, 11, 12) encontra rótulos suficientes.
- A errada sem aviso nova é `srq20` (pergunta de 20 opções) na ficha 07, cuja página 2 só alinha pela segunda tentativa, numa ficha com ruído visual forte. Decisão do dono: aceitar o resultado e não investigar mais a fundo por agora.
- Tempo médio por documento: 16,5 s, dentro do limite de 30 s mesmo com a segunda tentativa de OCR.

Medição de 2027-01-02 (issue #20), com as etapas no template, nas mesmas 342 perguntas:

| Etapas | Certas | Em dúvida | Erradas sem aviso | Não lidas |
| --- | --- | --- | --- | --- |
| Ordem padrão | 249 | 11 | 1 | 81 |
| Limpar depois de alinhar | 249 | 11 | 1 | 81 |
| Limpar antes de alinhar | 239 | 5 | 0 | 98 |
| Ordem padrão, a 200 dpi | 241 | 3 | 0 | 98 |

- Limpar antes de alinhar ou aumentar a resolução faz a ficha 07 deixar de encaixar. Por isso nenhuma das duas é padrão.
- O filtro apaga traços finos. Com limpeza, a resposta que só a página limpa dá sai em dúvida.

Medição de 2027-01-02 (issue #18): os seis campos impressos da página 1, lidos por posição pelo Tesseract, nas sete fichas. São 42 leituras.

| Campos impressos | Certos | Em dúvida | Errados sem aviso | Não lidos |
| --- | --- | --- | --- | --- |
| 2 fichas boas (01 e 02) | 10 de 12 | 2 | 0 | 0 |
| 3 fichas médias (03 a 05) | 4 de 18 | 14 | 0 | 0 |
| 2 fichas ruins (06 e 07) | 0 de 12 | 0 | 0 | 12 |

- A meta de 80% nas fichas boas foi atingida (83%). As perguntas não mudaram: 249 certas, 11 em dúvida, 1 errada sem aviso e 81 não lidas.
- As duas dúvidas das fichas boas são do campo `funcionario`, com a letra encostada na linha de baixo. Em uma delas o texto estava certo.
- Nas fichas médias, 7 das 14 dúvidas têm o texto certo, com confiança baixa. Aceitar confiança menor traria essas, mas nos testes de configuração uma letra trocada ("Exemolo" por "Exemplo") chegou a 0,9.
- Nas fichas 06 e 07, a página 1 não encaixa, e nada nela é lido.
- Dar ao Tesseract só a parte escrita, e não o campo inteiro, foi o que mais pesou: com o papel em volta, ele inventava caracteres no ruído.
- O limite de confiança e os de tinta foram escolhidos nas mesmas fichas.

## Alternativas descartadas

- **Ordem fixa das etapas, no código:** mais simples, mas o projeto foi pensado para trocar etapas por documento.
- **Descobrir o template antes de ler:** falha justamente nos documentos ruins.
- **Uma versão nova do template para um formulário redesenhado:** publicar aposenta a versão anterior, e os formulários antigos deixariam de ser lidos. Layout novo é template novo.
