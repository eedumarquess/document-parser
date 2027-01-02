---
name: medir-fichas
description: Mede a leitura das fichas clínicas e reprova regressão ponto a ponto. Use ao mudar OCR, alinhamento, motores de leitura ou o template da ficha, ao investigar um ponto lido errado, ou ao revisar um PR que mexe na leitura.
---

# Medir e melhorar a leitura das fichas

O ciclo é: medir antes, mudar **uma** coisa, medir depois, investigar só o que piorou. O total engana: o PR #31 subiu de 194 para 249 certas e criou uma errada sem aviso. Por isso a comparação é por ponto.

**Regressão** é um ponto certo que deixou de ser certo, ou qualquer errada sem aviso nova.

## 1. Medir antes

Da raiz do checkout ou worktree em que vai trabalhar, antes de editar (`uv` fora do PATH: `python -m uv`):

```bash
uv run python .agents/skills/medir-fichas/scripts/medir.py --salvar <pasta-temporaria>/antes.json
```

Lê as 7 fichas em paralelo, em cerca de 1 minuto. Se outra pessoa já mudou o código, meça o commit de origem em uma worktree separada.

Pronto quando: a linha `Código medido` aponta para o seu checkout e a medição cobriu 7 fichas e 342 pontos. Referência na `main` em 2027-01-01 (`0900007`): 249 certas, 11 em dúvida, 81 não lidas, 1 errada sem aviso.

## 2. Mudar uma coisa

Escreva a hipótese em uma frase, com os pontos que ela deve melhorar. Duas mudanças juntas não deixam saber qual causou o resultado.

Para repetir rápido, use `--so ficha_07.pdf --base <antes.json>`. O resultado sai como `PARCIAL` e não aprova nada.

## 3. Medir depois

```bash
uv run python .agents/skills/medir-fichas/scripts/medir.py --base <pasta-temporaria>/antes.json
```

| Saída | O que fazer |
| --- | --- |
| `APROVADO` (0) | Siga para a entrega |
| `REPROVADO` (1) | Siga para a investigação |
| `INCOMPLETO` ou erro (2) | Conserte o ambiente e meça de novo; não conta como resultado |

Pronto quando: as 7 fichas foram medidas com o código final.

## 4. Investigar o que piorou

Olhe só os pontos listados em `Piorou`:

1. Veja se a página encaixou e se os pontos caem nos quadrados: `uv run python -m document_parser.drawing <template> <ficha.pdf> <pasta-temporaria>`. Abra só a página do ponto.
2. Para ver o valor lido e o do gabarito, rode `document_parser.measurement` em uma pasta só com aquela ficha, grave a saída em arquivo e busque a chave do ponto.
3. Corrija a causa e volte ao passo 3. Se não der, desfaça a sua mudança.

Uma dúvida é melhor que uma errada sem aviso. Se a troca parecer valer a pena mesmo com regressão, **a decisão é do Eduardo**: mostre os pontos perdidos e ganhos e espere a resposta. Não troque a base nem edite o gabarito para aprovar.

## 5. Entregar

Cole no PR a saída das duas medições e registre os números no `docs/changelog.md`. Rode também os testes da camada alterada: a medição não os substitui.

## Limites da medição

- **Tempo:** em paralelo, o tempo não serve para conferir o limite de 30 s por documento. Para isso, use `document_parser.measurement`, que lê uma ficha por vez, sem outra carga pesada na máquina.
- **Ambiente:** Windows e Docker dão resultados um pouco diferentes. Compare medições do mesmo ambiente; o script recusa versões diferentes.
- **Amostra:** os limites foram ajustados nestas mesmas 7 fichas, geradas por computador. Aprovar aqui não prova que funciona em papel real.
- **Dados:** o arquivo salvo só tem o estado de cada ponto. Relatórios completos e desenhos mostram valores: deixe-os fora do repositório, que é público.
