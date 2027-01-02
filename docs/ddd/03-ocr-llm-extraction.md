# DDD: Extraction

## Objetivo

Transformar o documento original em texto, ou em pontos lidos, dizendo o quanto a leitura pode ser confiada. Não há fallback de LLM ([ADR 0005](../adr/0005-remover-llm-e-classificacao.md)).

## Fronteira

- `Ingestion` é dono do aceite do arquivo, do `Document` e do original.
- `Document Processing` é dono de `ProcessingJob` e `JobAttempt`, incluindo retry e DLQ.
- `Extraction` é dono da renderização das páginas, do OCR, da avaliação de qualidade, da consolidação do texto e das evidências (`RENDERED_IMAGE`, `OCR_JSON`, `POINT_CROP`).

Cada execução pertence a um `JobAttempt` e devolve um `ProcessingOutcome` (`status`, `engineUsed`, `confidence`, `warnings`, `payload`, artefatos, `normalizationVersion` e, com template, `templateMatch`).

## Sem template escolhido

`OcrPipeline` (`worker/extraction`), atrás da porta `ExtractionPipeline`:

1. Renderiza as páginas (`pdftoppm` para PDF) e faz o OCR (`tesseract`).
2. Junta o texto das páginas. Página sem texto vira `[ilegivel]`. Sem nada utilizável, a tentativa falha.
3. Avalia a qualidade (`heuristics.assess_quality`): `ILLEGIBLE_CONTENT`, `OCR_LOW_CONFIDENCE` (muitas palavras duvidosas em uma página) e `OCR_UNREAD_CONTENT` (tinta sem texto).
4. Qualquer aviso ou `[ilegivel]` deixa o resultado `PARTIAL`. Sem isso, `COMPLETED`.

## Com template escolhido

`TemplateReading` (`worker/reading`) lê os pontos como o template pede. Veja [Template Management](05-template-management.md).
