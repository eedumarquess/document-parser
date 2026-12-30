# ADR 0003: LLM local com Ollama

- Status: em andamento. Só a etapa 1 foi feita; o modelo local entra como motor, conforme o [ADR 0004](0004-template-dirige-a-leitura.md).
- Data: 2026-12-29

## Etapa 1: confiança verdadeira

O worker gravava confiança 0,9 para qualquer página com texto. Um documento lido pela metade
saía como `COMPLETED`.

### Decisões

1. **A confiança da página é a média das palavras do Tesseract.** O resultado nunca tem
   confiança maior que a média das páginas medidas.
2. **`OCR_LOW_CONFIDENCE`:** mais de 10% das palavras de uma página com confiança abaixo de 0,6.
   A média sozinha deixaria passar páginas com um trecho ruim no meio de texto bom.
3. **`OCR_UNREAD_CONTENT`:** há pelo menos uma linha de tinta sem nenhuma palavra do OCR
   (`infrastructure/unread_ink.py`). Cobre o caso em que linhas somem e o resto é lido com
   confiança alta.
4. **Só Pillow.** A detecção agrupa manchas com tamanho de letra que estão lado a lado. Não foi
   preciso NumPy nem OpenCV.
5. **Os avisos deixam o resultado `PARTIAL` e não acionam o LLM.** Isso depende do motor de visão.

### O que foi medido

Páginas geradas (impressas em quatro fontes, borradas, pequenas, com ruído, com trechos apagados
e simulando foto) e sete fichas clínicas fictícias preenchidas.

| Caso | Palavras abaixo de 0,6 | Linhas sem texto |
| --- | --- | --- |
| Impressas e fotos simuladas | até 4% | 0 |
| Borradas e pequenas que o OCR leu mal | 37% a 96% | 0 a 4 |
| Trechos claros, borrados ou com ruído | 0% | 4 a 10 |
| Fichas preenchidas | 22% a 71% | 3 a 146 |

### Limites

- **Erro lido com confiança alta passa.** Um nome trocado por outro parecido continua `COMPLETED`.
- **Falso alarme é possível:** logotipo, foto, assinatura ou carimbo com traços parecidos com
  letras viram "linha sem texto". Nas medições, o que foi marcado nas fichas era texto não lido.
- **Formulário em branco sai `PARTIAL`:** o Tesseract pula títulos e lê os quadrados como letras.
- **Não vê** texto claro em fundo escuro nem letras muito grandes (acima de 60 px numa A4 a
  150 dpi).
- **Fotos de verdade e letra de gente não foram medidas.** Os limites podem precisar de ajuste.
