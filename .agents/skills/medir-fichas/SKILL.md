---
name: medir-fichas
description: Mede a leitura das fichas clínicas e reprova regressão ponto a ponto. Use ao mudar OCR, alinhamento, motores de leitura ou o template da ficha, ao investigar um ponto lido errado, ou ao revisar um PR que mexe na leitura.
---

# Medir e melhorar a leitura das fichas

O ciclo é: mudar **uma** coisa, comparar com a linha de base, investigar só o que piorou. O total engana: o PR #31 subiu de 194 para 249 certas e criou uma errada sem aviso. Por isso a comparação é por ponto.

**Regressão** é um ponto certo que deixou de ser certo, ou qualquer errado sem aviso novo.

## 1. Preparar

Rode tudo da raiz do checkout ou worktree em que vai trabalhar (`uv` fora do PATH: `python -m uv`). Extraia `~/Downloads/fichas_ficticias.zip` em uma pasta temporária, aqui `<fichas>`. No Windows, aponte `TESSDATA_PREFIX` para uma pasta com `por.traineddata`, como `~/.pixbot/tessdata`, e use `PYTHONUTF8=1` para os acentos saírem certos em arquivo.

A base é `docs/medicao/base-fichas.json`: 342 pontos, feita com o Tesseract do Windows. Se o comando recusar a base por causa das ferramentas (no Docker, por exemplo), meça o commit de origem com `--salvar-base` em um arquivo temporário e compare com ele.

## 2. Mudar uma coisa

Escreva a hipótese em uma frase, com os pontos que ela deve melhorar. Duas mudanças juntas não deixam saber qual causou o resultado.

Enquanto experimenta, leia só a ficha afetada, com `--so ficha_07.pdf` no comando abaixo. O resultado sai como `PARCIAL` e não aprova nada.

Para repetir todas em cerca de 1 minuto, há um script provisório que lê em paralelo e compara com uma medição sua: `scripts/medir.py --salvar <arquivo>` antes de mudar e `--base <arquivo>` depois. Ele não lê a base do repositório.

## 3. Comparar com a base

Leva cerca de 2 minutos:

```bash
uv run python -m document_parser.measurement examples/ficha-clinica.json <fichas> <fichas>/gabarito.json --base docs/medicao/base-fichas.json
```

| Saída | O que fazer |
| --- | --- |
| `APROVADO` (0) | Siga para a entrega |
| `REPROVADO` (3) | Siga para a investigação |
| `INCOMPLETO` (1) ou erro (2) | Conserte e meça de novo; não conta como resultado |

Pronto quando: as 7 fichas foram medidas com o código final.

## 4. Investigar o que piorou

Olhe só os pontos listados em `Piorou`:

1. Veja o valor lido e o do gabarito: o mesmo comando com `--so <ficha> --ponto <chave>`.
2. Veja se a página encaixou e se os pontos caem nos quadrados: `uv run python -m document_parser.drawing <template> <ficha.pdf> <pasta-temporaria>`. Abra só a página do ponto.
3. Corrija a causa e volte à comparação. Se não der, desfaça a sua mudança.

Uma dúvida é melhor que um errado sem aviso. Se a troca parecer valer a pena mesmo com regressão, **a decisão é do Eduardo**: mostre os pontos perdidos e ganhos e espere a resposta. Só depois dela use `--aceitar` ou grave a base sem `--base`.

## 5. Entregar

1. Se algo melhorou, atualize a base: o comando da comparação com `--salvar-base docs/medicao/base-fichas.json`. Ela só é gravada se nada piorou, e o diff aparece no PR.
2. Cole o resumo no PR e registre os números no `docs/changelog.md`.
3. Rode também os testes da camada alterada: a medição não os substitui.

## Limites da medição

- **Tempo:** para conferir o limite de 30 s por documento, use o comando, que lê uma ficha por vez, sem outra carga pesada na máquina.
- **Amostra:** os limites da leitura foram ajustados nestas mesmas 7 fichas, geradas por computador. Aprovar aqui não prova que funciona em papel real.
- **Dados:** o resumo e a base não têm valores lidos. `--relatorio`, `--ponto` e os desenhos têm: deixe-os fora do repositório, que é público.
