# Manual do Document Parser

O Document Parser lê um PDF e devolve o texto dele. Se você cadastrar um modelo do documento (template), ele também separa os campos, como nome, data e peso.

Tudo roda no seu computador. Este manual usa só o navegador e um terminal.

**Neste manual**

- [O que ele faz hoje](#o-que-ele-faz-hoje)
- [Começar em 5 minutos](#começar-em-5-minutos)
- [Abrir e fechar](#abrir-e-fechar)
- [Enviar um documento](#enviar-um-documento)
- [Entender o resultado](#entender-o-resultado)
- [Quando um documento falha](#quando-um-documento-falha)
- [Separar os campos com um template](#separar-os-campos-com-um-template)
- [Medir a leitura com um gabarito](#medir-a-leitura-com-um-gabarito)
- [Seus dados](#seus-dados)
- [Problemas comuns](#problemas-comuns)

## O que ele faz hoje

| Documento | Funciona? |
| --- | --- |
| PDF com texto impresso, inclusive escaneado | Sim |
| Foto ou imagem (PNG, JPEG) com texto impresso | Sim, se estiver nítida e em pé. Cada imagem conta como uma página |
| Letra de mão | Não. O resultado costuma sair `PARTIAL`, mas um erro ainda pode passar sem aviso |
| Quadradinhos marcados à caneta | Não são reconhecidos |

Limites: até 10 páginas e 50 MB por arquivo, em português.

Confira sempre o texto com o original antes de usar em algo importante.

## Começar em 5 minutos

Você precisa do Docker. No Windows, ele pode estar no Docker Desktop ou dentro do WSL.

1. Abra o PowerShell na pasta do projeto e rode o comando do seu caso:

   ```powershell
   wsl docker compose up --build    # Docker dentro do WSL
   docker compose up --build        # Docker Desktop
   ```

   A primeira vez leva alguns minutos. Deixe essa janela aberta.

2. Abra <http://localhost:3000>. É a tela de uso do sistema, e também funciona [no celular](manual/celular.png).
3. Escolha o arquivo [`docs/manual/ficha-exemplo.pdf`](manual/ficha-exemplo.pdf), que tem dados fictícios.
4. Clique em **Enviar**. Em poucos segundos o texto do documento aparece.

![Tela de envio com o documento de exemplo escolhido](manual/envio.png)

## Abrir e fechar

**Para abrir:** o mesmo comando, sem `--build`. Use `--build` de novo só quando o código mudar.

**Para fechar:** pressione **Ctrl+C** na janela do PowerShell. Seus documentos e resultados continuam guardados para a próxima vez.

Se o Docker está no WSL, não feche a janela enquanto usa: sem ela, o WSL desliga sozinho depois de um tempo e o sistema para junto.

## Enviar um documento

Na [tela de envio](http://localhost:3000), escolha o arquivo ou arraste-o para a página, e clique em **Enviar**. A página da leitura abre e se atualiza sozinha até o fim.

- **Template:** diz quais campos e perguntas ler. Só aparecem os [publicados](#2-publicar). Sem template, o sistema só lê o texto.
- **Ler de novo:** marque para ler um arquivo que já foi lido. Sem marcar, volta o resultado guardado, e a página avisa.

Cada leitura tem um endereço próprio. Guarde-o, ou guarde o **código** da leitura (`jobId`), para abrir o resultado depois: cole o código em **Abrir uma leitura**, na tela de envio.

O **Histórico**, no alto da página, lista todas as leituras, da mais nova para a mais antiga. Use **Situação** para ver só as que falharam ou as que têm algo a conferir.

![Histórico com as leituras e a situação de cada uma](manual/historico.png)

Se você enviar o mesmo arquivo com outro nome, o histórico mostra o nome do primeiro envio. A lista não se atualiza sozinha: clique em **Atualizar**.

O **Papel**, no alto da página, muda o que você pode fazer: **Dono** faz tudo, e **Operador** só lê. Ele evita um envio por engano, mas não protege nada: qualquer pessoa pode trocar.

### Pela API

Para integrar com outro programa, use as rotas em <http://localhost:3000/docs>. Há dois jeitos, e os dois aceitam as mesmas opções:

| Rota | Quando usar |
| --- | --- |
| `POST /v1/dev/parsing/jobs/submit-and-wait` | Para testar: envia, espera e já mostra o resultado |
| `POST /v1/parsing/jobs` | Para integrar com outro programa: devolve um `jobId` na hora, e você busca o resultado depois |

Com o segundo jeito, copie o `jobId` da resposta e use:

1. `GET /v1/parsing/jobs/{jobId}` para ver o andamento;
2. `GET /v1/parsing/jobs/{jobId}/result` para pegar o texto. Antes de terminar, ele responde `Processing result not available yet`.

Para listar as leituras, use `GET /v1/parsing/jobs`. Cada página tem até 20 (`limit`, no máximo 100). Se vier `nextCursor`, envie-o em `cursor` para pegar a página seguinte. Repita `status` para aceitar mais de um, como em `?status=FAILED&status=PARTIAL`.

As opções:

- **forceReprocess:** escreva `true` para ler o documento de novo. Sem isso, um arquivo que já foi processado devolve o resultado guardado (`reusedResult: true`).
- **templateId:** separa os campos com o [template](#separar-os-campos-com-um-template) escolhido. Vazio, o sistema só lê o texto.
- **requestedMode**, **x-role**, **x-trace-id** e **x-actor-id:** pode deixar como estão.

### Pelo terminal

Se você tem o [uv](https://docs.astral.sh/uv/), este comando envia o arquivo e mostra o resultado:

```powershell
python -m uv run python scripts/smoke.py C:\caminho\arquivo.pdf
```

## Entender o resultado

Com um [template](#separar-os-campos-com-um-template), a página começa pelo placar e pelo que você precisa conferir:

![Resultado com o placar, os obrigatórios sem resposta e a primeira dúvida](manual/resultado.png)

| Na página | O que quer dizer |
| --- | --- |
| **Dúvida** | O sistema não garante a leitura. O valor é só uma sugestão: [confira na imagem](#conferir-uma-dúvida) |
| **Não lido** | Não foi possível ler. Não quer dizer que esteja em branco |
| **Certo** | Lido sem nenhum sinal de dúvida |
| **Em branco** | Está vazio no papel. Conta como certo, e a página avisa se o ponto for obrigatório |

O **texto completo** do documento fica no fim da página. Sem template, a página mostra só o texto.

### Na resposta da API

| Campo | O que quer dizer |
| --- | --- |
| `payload` | O texto do documento. As páginas são separadas por uma linha em branco |
| `status` | Sem template, `COMPLETED`: nenhum sinal de problema. `PARTIAL`: há texto, mas pode faltar ou estar errado; veja `warnings` |
| `warnings` | O motivo de um `PARTIAL` |
| `confidence` | O quanto o OCR confia no que leu, de 0 a 1. Não conta o que ele pulou, e um valor alto não garante que esteja certo |
| `templateMatch` | Os campos separados, se você usou um [template](#separar-os-campos-com-um-template) |

Os avisos que podem aparecer:

- **`ILLEGIBLE_CONTENT`**: uma página não tem texto legível. No lugar dela aparece `[ilegivel]`.
- **`OCR_LOW_CONFIDENCE`**: muitas palavras foram lidas com dúvida. Compare o texto com o original ou envie um arquivo mais nítido.
- **`OCR_UNREAD_CONTENT`**: há algo escrito ou desenhado que não virou texto. Procure no original o que ficou de fora. Assinaturas, carimbos e logotipos também podem causar este aviso.
- **`TEMPLATE_REQUIRED_FIELD_MISSING`**: faltou um campo obrigatório do template, ficou em branco ou tem um valor inválido.
- **`TEMPLATE_MOSTLY_UNREAD`**: menos da metade do que o template pede foi lida. Confira se é o template certo.

Com um [template](#separar-os-campos-com-um-template) escolhido, o `status` depende só dos pontos dele: `COMPLETED` é tudo certo, e `PARTIAL` é algo em dúvida ou não lido. Os avisos sobre o texto continuam aparecendo, e `confidence` é a parte dos pontos que saiu certa.

Enquanto o documento não termina, o andamento é `PUBLISH_PENDING` ou `QUEUED` (na fila) e depois `PROCESSING` (lendo). Se terminar em `FAILED`, veja a próxima seção.

## Quando um documento falha

A página da leitura mostra **Falhou**. Clique em **Ver o motivo** para saber o que aconteceu e o que fazer.

![Falha com o motivo e as opções para repetir](manual/falha.png)

Falhas passageiras são repetidas sozinhas, até 3 tentativas. Para repetir você mesmo, escreva por que e escolha:

- **Repetir esta falha:** aparece junto do motivo e só funciona uma vez por falha.
- **Ler de novo:** está em toda leitura terminada, mesmo nas que deram certo, e pode ser usado quantas vezes você quiser.

As duas criam uma leitura nova do mesmo arquivo, com a versão do template publicada agora, e guardam a antiga. Se você tem um arquivo melhor, envie-o como um documento novo.

Depois de 30 dias o arquivo original é apagado, e repetir não é mais possível. Envie o documento de novo.

### Pelo painel técnico e pela API

Na página da leitura, clique em **Abrir o painel técnico**, ou abra `http://localhost:3000/ops/jobs/` seguido do código. Pela API, o `submit-and-wait` responde `Processing job failed before a result became available`, com o `jobId` ao lado.

O painel, em inglês, mostra tudo o que aconteceu com o documento. O motivo da falha fica no quadro **Summary**, em **Error**.

![Painel de um documento em branco que falhou](manual/painel.png)

| Mensagem | O que fazer |
| --- | --- |
| `No usable payload after OCR and allowed fallbacks` | Nenhuma página tem texto legível. Escaneie de novo, com mais nitidez |
| `Image is not a valid PNG or JPEG` | O arquivo está corrompido ou é de outro formato, como HEIC, com o nome trocado. Abra-o e salve como PNG ou JPEG |
| `No page fits the chosen template...` | Os rótulos do template não foram achados no lugar esperado. Confira se escolheu o template certo ou envie uma imagem melhor |
| `No point of the template could be read` | Nada do template foi achado no documento. Confira se escolheu o template certo |
| `Document did not match any published template` | O modo `required` está ligado e nenhum template serviu. Cadastre o template e repita |

Para repetir pela API:

- **Qualquer documento:** use `POST /v1/parsing/jobs/{jobId}/reprocess`.
- **Um que falhou:** use `POST /v1/parsing/dead-letters/{dlqEventId}/replay`. O `dlqEventId` está no painel, na tabela **Dead Letters**, coluna **DLQ Event**. Cada falha só pode ser repetida uma vez por aqui.

As duas pedem um motivo no corpo, como `{"reason": "escaneado de novo"}`, e criam um `jobId` novo com o mesmo arquivo.

## Separar os campos com um template

O template diz quais campos procurar em um tipo de documento. O sistema acha um campo pelo rótulo seguido de dois-pontos, como em `Paciente: Maria`, ou pelo [lugar na página](#campos-por-posição), como em um formulário com o valor embaixo do rótulo.

### 1. Cadastrar

Abra [Templates](http://localhost:3000/#/templates) e clique em **Criar template**. Cole este JSON e clique em **Criar template**:

```json
{
  "name": "Ficha de atendimento",
  "draft": {
    "matchingRules": {
      "requiredAnchors": ["ficha de atendimento"],
      "optionalAnchors": [],
      "minScore": 0
    },
    "fields": [
      { "key": "paciente", "label": "Paciente", "type": "TEXT", "required": true },
      { "key": "nascimento", "label": "Nascimento", "aliases": ["Data de nascimento"], "type": "DATE", "required": true },
      { "key": "peso", "label": "Peso", "type": "NUMBER", "required": false },
      { "key": "queixa", "label": "Queixa", "type": "TEXT", "required": false }
    ]
  }
}
```

- **requiredAnchors:** trechos que identificam o documento, para quando o sistema [reconhece sozinho](#deixar-o-sistema-reconhecer-o-documento). Informe pelo menos um. Maiúsculas e acentos não fazem diferença.
- **label** e **aliases:** o rótulo como está no papel e outras formas de escrevê-lo.
- **type:** `TEXT`, `DATE` ou `NUMBER`. As datas saem como `1984-05-12`.
- **required:** se o campo faltar, o resultado vira `PARTIAL`.

O nome do JSON preenche o campo **Nome**. Ele não muda depois, e não pode repetir o de outro template, nem arquivado.

O template nasce como rascunho. Se algo estiver errado, nada é criado, e a tela diz o que corrigir, em qual campo ou pergunta e em que linha. **Mostrar no JSON** leva até lá:

![Erro em uma posição, com a pergunta, a linha e o trecho marcado no JSON](manual/template-erro.png)

O sistema não guarda partes com nome que ele não conhece, como `requird` no lugar de `required`. A tela avisa quais foram depois de salvar.

#### Campos por posição

Se o valor não vem depois de dois-pontos, diga onde ele está escrito:

```json
"defaultRead": [{ "engine": "tesseract", "params": { "language": "por", "singleLine": true } }],
"fields": [
  { "key": "cargo", "label": "Cargo", "type": "TEXT",
    "position": { "page": 1, "box": [0.050, 0.173, 0.406, 0.183] } },
  { "key": "nascimento", "label": "Nascimento", "type": "DATE",
    "position": { "page": 1, "box": [0.050, 0.194, 0.227, 0.204] },
    "read": [{ "engine": "tesseract", "params": { "singleLine": true, "allowedCharacters": "0123456789/" } }] }
]
```

- **position:** a página e o `box` (esquerda, topo, direita e base, em fração da página). Marque todo o espaço onde o valor pode ser escrito, sem o rótulo e sem as linhas em volta.
- **read:** opcional. Como ler aquele campo:
  - **language:** `por` (o padrão) ou `eng`.
  - **singleLine:** `true` se o campo só tem uma linha de texto.
  - **allowedCharacters:** os únicos caracteres aceitos, sem espaços. Ajuda em datas e números.
- **defaultRead:** opcional. Vale para os campos sem `read`. Um `read` substitui o padrão inteiro, e não só o que você mudou. As perguntas não usam o `tesseract`: se o padrão for ele, elas são lidas do jeito normal.

Um campo por posição só sai como certo com boa confiança. Vazio no papel, sai com `blank: true`; se houver uma dobra ou mancha no lugar, sai como não lido, para você conferir. Letra de mão quase sempre sai em dúvida ou não lida.

#### Perguntas de marcar

Junto de `fields`, o `draft` pode ter `questions`. Cada opção diz onde está o quadrado na página:

```json
"questions": [
  {
    "key": "fuma",
    "label": "Fuma?",
    "required": true,
    "multiple": false,
    "options": [
      { "value": "Sim", "position": { "page": 1, "box": [0.10, 0.30, 0.14, 0.32] } },
      { "value": "Não", "position": { "page": 1, "box": [0.30, 0.30, 0.34, 0.32] } }
    ]
  }
]
```

- **box:** esquerda, topo, direita e base do quadrado, em fração da página. Em uma página de 1000 pixels de largura, o pixel 100 é `0.10`. Marque o quadrado todo, sem pegar o texto ao lado.
- **multiple:** `true` se a pessoa pode marcar mais de uma opção.
- **read:** opcional. Ajusta a leitura da marca, como em `[{ "engine": "ink", "params": { "threshold": 0.12, "around": 0.25 } }]`. Os valores do exemplo são os padrões:
  - **threshold:** quanto do lado de dentro do quadrado precisa ter tinta para contar como marca. `0.12` é 12%.
  - **around:** até onde procurar um círculo em volta do quadrado, em relação à altura dele. Use `0` para não aceitar círculos.

Valem como marca um X, um traço, um rabisco ou um círculo em volta do quadrado.

Se os documentos são escaneados ou fotografados, alinhe a página, como explicado a seguir. Sem isso, uma folha deslocada pode ser lida no lugar errado, sem nenhum aviso.

#### Alinhar a página

O scanner desloca e inclina a folha. Para corrigir, diga onde ficam alguns textos impressos, que aparecem em toda cópia do formulário. Eles vão em `stages`, junto de `questions`:

```json
"stages": [
  {
    "stage": "align",
    "engine": "anchor-alignment",
    "params": {
      "minAnchors": 5,
      "anchors": [
        { "text": "Ficha Clínica", "page": 1, "at": [0.50, 0.05] },
        { "text": "Nascimento", "page": 1, "at": [0.09, 0.19] }
      ]
    }
  }
]
```

O exemplo mostra dois rótulos; um template de verdade precisa de pelo menos `minAnchors` em cada página com perguntas ou campos por posição.

- **text:** o texto impresso, com pelo menos 3 letras. Prefira um que apareça uma vez só na página.
- **at:** o centro do texto, a partir da esquerda e do topo, em fração da página.
- **minAnchors:** opcional. Quantos rótulos precisam concordar para a página ser lida. O padrão é 5 e o menor valor é 4.

Cadastre bem mais que o mínimo, porque em papel ruim o OCR acha só uma parte: de 40 a 60 por página é um bom número, e o limite é 100. Espalhe os rótulos pela folha toda, perto das perguntas. Se só os do topo forem achados, as perguntas do fim não são lidas.

A página que não encaixa não é lida, nem os campos dela, e as outras seguem. Uma foto precisa mostrar só a folha: com a mesa em volta, ela não encaixa.

#### Mudar as etapas da leitura

Quase nunca é preciso. Sem `stages`, ou só com `align`, o sistema segue a ordem padrão. Mude se os seus documentos têm muitos pontinhos de sujeira do scanner ou letras muito pequenas, e meça antes e depois.

As etapas rodam na ordem da lista:

| `stage` | `engine` | O que faz | `params` |
| --- | --- | --- | --- |
| `render` | `poppler` | Transforma cada página do PDF em imagem | `dpi`: resolução, de 150 (padrão) a 300 |
| `clean` | `median-filter` | Opcional. Apaga pontinhos de sujeira | `size`: 3 (padrão) ou 5 pixels. Com 5, apaga mais |
| `align` | `anchor-alignment` | [Alinha a página](#alinhar-a-página) | `minAnchors` e `anchors` |
| `read` | não tem | Lê os pontos | não tem |
| `check` | não tem | Separa o que é certo do que é dúvida | não tem |

Este exemplo limpa a página antes de alinhar:

```json
"stages": [
  { "stage": "render", "engine": "poppler", "params": { "dpi": 200 } },
  { "stage": "clean", "engine": "median-filter", "params": { "size": 3 } },
  { "stage": "align", "engine": "anchor-alignment", "params": { "anchors": [] } },
  { "stage": "read" },
  { "stage": "check" }
]
```

O `anchors` está vazio só para encurtar: use os seus rótulos.

- **Limpar antes de alinhar:** o OCR também lê a página limpa. Pode ajudar a achar os rótulos, ou atrapalhar.
- **Limpar depois de alinhar:** só a leitura das perguntas e dos campos com posição usa a página limpa.
- **Limpar mais de uma vez:** pode, antes e depois. As outras etapas só aparecem uma vez.
- **O que você não listar:** `render`, `read` e `check` entram sozinhas no lugar certo. Sem `align`, a página não é alinhada.
- **dpi:** só vale para PDF. PNG e JPEG são lidos no tamanho em que chegam. Resolução maior deixa a leitura mais lenta.

A limpeza também apaga traços finos, como os de um lápis duro. Por isso o sistema lê cada pergunta e cada campo com posição com e sem limpeza. Se a limpeza mudar uma resposta ou apagar uma marca, o ponto sai em dúvida (`UNCLEAR_MARK` nas perguntas, `LOW_CONFIDENCE` nos campos), e a imagem para conferir mostra a página original.

Uma ordem impossível, como alinhar depois de ler, é recusada ao salvar, e a mensagem diz qual etapa está fora do lugar.

#### Começar por um template pronto

O arquivo `examples/ficha-clinica.json`, na pasta do projeto, tem seis campos impressos e as 49 perguntas de uma ficha clínica de quatro páginas, já com os rótulos para alinhar. Para usá-lo, clique em **Carregar arquivo** ao criar o template. Ele serve só para aquele formulário: para outro, use-o como modelo e troque as posições e os textos.

#### Conferir as posições

Antes de publicar, veja se cada ponto está no lugar. O template não precisa estar cadastrado, e o sistema não precisa estar aberto.

1. Crie uma pasta fora do projeto, como `C:\conferir`, com um documento (PDF, PNG ou JPEG) e o `template.json`, com o mesmo texto que você usa para cadastrar.
2. Na pasta do projeto, rode o comando do seu caso:

   ```powershell
   # Docker dentro do WSL
   wsl docker compose run --build --rm --no-deps -v /mnt/c/conferir:/conferir worker document_parser.drawing /conferir/template.json /conferir/ficha.pdf /conferir/saida

   # Docker Desktop
   docker compose run --build --rm --no-deps -v C:\conferir:/conferir worker document_parser.drawing /conferir/template.json /conferir/ficha.pdf /conferir/saida
   ```

3. Abra as imagens em `C:\conferir\saida`. Há uma por página. Cada pergunta tem uma cor e a sua `key`, e cada opção tem o contorno da posição e o `value`, sem acentos. Um campo com posição tem o contorno e a `key`. Se o contorno não estiver em cima do quadrado ou do espaço do campo, corrija o `box`.

Se você alinha ou limpa a página, a imagem já mostra o resultado, com os contornos no lugar corrigido. O comando também avisa:

| Aviso | O que fazer |
| --- | --- |
| `não encaixou no template` | Os rótulos não foram achados, e o sistema não leria a página. Os contornos ficam sem alinhar. Cadastre mais rótulos ou use uma imagem melhor |
| `está na página 3, mas o documento só vai até a 2` | Corrija o `page` ou use o documento completo |
| `ficou fora da imagem` | A folha foi cortada no scanner |
| `sem posição no template, é lido pelo rótulo` | Nada a corrigir, se você não deu a posição do campo |

As imagens mostram o documento inteiro: cuidado ao compartilhar.

### 2. Publicar

Na página do template, clique em **Publicar versão 1**. Só templates publicados são usados.

![Template com uma versão publicada e o rascunho da seguinte](manual/template.png)

Em **Versões**, abra uma para ver os campos, as perguntas e o JSON dela.

### 3. Enviar

Na [tela de envio](http://localhost:3000), escolha o documento de exemplo e o seu template. Pela API, preencha o campo **templateId**. A resposta traz os campos:

```json
"templateMatch": {
  "status": "SELECTED",
  "summary": { "total": 4, "certain": 4, "doubtful": 0, "unread": 0 },
  "points": [
    { "key": "paciente", "status": "CERTAIN", "value": "Maria Oliveira" },
    { "key": "nascimento", "status": "CERTAIN", "value": "1984-05-12" },
    { "key": "peso", "status": "CERTAIN", "value": 68.4 }
  ]
}
```

O exemplo está resumido; a resposta real tem mais detalhes.

| `status` do template | O que quer dizer |
| --- | --- |
| `SELECTED` | Usou o template que você escolheu no envio |
| `MATCHED` | Reconheceu o documento sozinho |
| `UNKNOWN` | Nenhum template serviu |
| `AMBIGUOUS` | Dois templates serviram igualmente. Deixe as âncoras mais específicas |

| `status` do ponto | O que quer dizer |
| --- | --- |
| `CERTAIN` | Lido sem dúvida. Com `blank: true`, está em branco no papel |
| `DOUBTFUL` | [Confira na imagem](#conferir-uma-dúvida). O motivo está em `reason` |
| `UNREAD` | Não foi possível ler. O motivo também está em `reason` |

| `reason` | O que aconteceu |
| --- | --- |
| `MULTIPLE_MARKS` | Mais de uma opção marcada em uma pergunta de resposta única. As opções estão em `candidates` |
| `UNCLEAR_MARK` | Há uma marca fraca, um círculo que invade o quadrado vizinho, ou a limpeza da imagem mudou a resposta |
| `NO_EMPTY_OPTION` | Todas as opções parecem marcadas, a imagem está escura demais ou a posição está errada |
| `INVALID_VALUE` | Achou, mas não é uma data ou um número. O texto original fica em `rawValue` |
| `LOW_CONFIDENCE` | O OCR leu a página ou o campo com dúvida, o texto passa do espaço do campo, ou o valor pode ser outro, como em um ano com dois dígitos ou quando a limpeza da imagem mudou o texto |
| `VALUE_NOT_FOUND` | O rótulo não apareceu ou estava sem valor |
| `ILLEGIBLE` | Há algo escrito, mas não foi possível ler |
| `PAGE_MISSING` | O documento não tem a página do ponto |
| `PAGE_NOT_ALIGNED` | A página não encaixou no template: poucos rótulos achados ou fora do lugar |
| `OUTSIDE_PAGE` | Parte do ponto ficou fora da imagem |

#### Conferir uma dúvida

Na página da leitura, clique em **Ver imagem**. Ela só é aberta quando você pede, porque cada abertura fica registrada.

![Dúvida com a imagem aberta: duas opções marcadas em uma pergunta de resposta única](manual/duvida.png)

Pela API, um ponto `DOUBTFUL` ou `UNREAD` costuma trazer `cropUrl`, o endereço da imagem para conferir:

```json
{ "key": "fuma", "status": "DOUBTFUL", "reason": "MULTIPLE_MARKS", "cropUrl": "/v1/parsing/jobs/job-123/points/fuma/crop" }
```

Abra no navegador, com o endereço do sistema na frente: `http://localhost:3000/v1/parsing/jobs/job-123/points/fuma/crop`.

| Situação | O que a imagem mostra |
| --- | --- |
| Pergunta em dúvida | O pedaço da página com todas as opções, cada uma contornada em vermelho |
| Campo por posição, em dúvida ou não lido | O pedaço da página com o campo contornado em vermelho |
| Página que não encaixou, ou ponto com parte fora da imagem | A página inteira, sem contorno |
| Campo pelo rótulo, em dúvida | A página inteira onde ele foi achado |

Campo que não foi achado (`VALUE_NOT_FOUND`) e ponto de uma página que o documento não tem (`PAGE_MISSING`) não trazem `cropUrl`: confira no original.

A imagem dura 30 dias a partir da leitura. Depois disso, o endereço responde que ela não existe mais. Para gerar de novo, envie o documento com **Ler de novo** marcado (`forceReprocess`, na API). O sistema registra quem abriu cada imagem.

### Mudar ou arquivar um template

Abra o template em [Templates](http://localhost:3000/#/templates).

- **Mudar:** clique em **Criar rascunho**, que começa com uma cópia da versão publicada. Mude o JSON, clique em **Salvar rascunho** e publique. A versão anterior vale até lá, e depois deixa de ser usada. Envie o documento de novo, com o mesmo template, para ler com a versão nova.
- **Arquivar:** clique em **Arquivar template** e confirme. Não tem volta: ele não pode mais ser escolhido, nem para repetir documentos antigos.

Mudanças não salvas continuam lá se você abrir outra tela do sistema, mas somem se você recarregar ou fechar a página. Se outra pessoa mudou o template nesse meio tempo, a tela avisa antes de salvar por cima.

O papel **Operador** vê os templates e testa a classificação, mas não muda nada.

### Deixar o sistema reconhecer o documento

O sistema também pode escolher o template sozinho, pelos trechos de **requiredAnchors**. Isso vem desligado. Para ligar, crie na pasta do projeto um arquivo chamado `.env` com esta linha:

```text
TEMPLATE_CLASSIFICATION_MODE=optional
```

Pare com **Ctrl+C** e abra o sistema de novo.

- `optional`: separa os campos quando reconhece o documento.
- `required`: também faz falhar os documentos que nenhum template reconhece.
- `disabled`: desliga.

Um arquivo já lido precisa ser enviado com **forceReprocess** igual a `true`. Quando você preenche o **templateId**, vale a sua escolha.

Por esse caminho, o resultado traz os campos em `fields`, com `status` `FOUND`, `MISSING`, `INVALID` ou `ILLEGIBLE`, as perguntas de marcar não são lidas, e os campos são procurados só pelo rótulo, mesmo os que têm posição.

Para experimentar sem enviar documento, clique em **Testar classificação** na tela de templates e cole um texto. A tela mostra o template escolhido, as âncoras e os campos achados. O texto não é guardado.

## Medir a leitura com um gabarito

Antes de confiar em um template, compare o que ele lê com o que os documentos dizem de verdade. O template não precisa estar cadastrado nem publicado, e o sistema não precisa estar aberto.

1. Crie uma pasta fora do projeto, como `C:\medir`, com três coisas:
   - `documentos`: uma pasta com os PDFs ou imagens;
   - `template.json`: o mesmo texto que você usa para [cadastrar](#1-cadastrar) o template;
   - `gabarito.json`: as respostas certas de cada documento.

   ```json
   [
     { "arquivo": "ficha-1.pdf", "paciente": "Maria Oliveira", "nascimento": "12/05/1984", "fuma": "Não" },
     { "arquivo": "ficha-2.pdf", "paciente": "João Lima", "nascimento": "", "fuma": ["Sim"] }
   ]
   ```

2. Na pasta do projeto, rode o comando do seu caso:

   ```powershell
   # Docker dentro do WSL
   wsl docker compose run --build --rm --no-deps -v /mnt/c/medir:/medir worker document_parser.measurement /medir/template.json /medir/documentos /medir/gabarito.json

   # Docker Desktop
   docker compose run --build --rm --no-deps -v C:\medir:/medir worker document_parser.measurement /medir/template.json /medir/documentos /medir/gabarito.json
   ```

O relatório mostra o total e o detalhe por motor, por ponto e por documento:

| Coluna | O que quer dizer |
| --- | --- |
| `certos` | O sistema deu como certo, e bate com o gabarito |
| `em dúvida` | O sistema pediu para conferir |
| `não lidos` | O sistema não conseguiu ler |
| `errados sem aviso` | O sistema deu como certo, em vez de em dúvida, mas está errado. É o número que precisa ser zero |
| `tempo/doc` | Tempo médio por documento. O OCR lê a página inteira de uma vez, então só os campos por posição têm tempo próprio |

**No gabarito:**

- Os nomes são as chaves (`key`) do template. Eles podem estar dentro de seções, como `"impresso": { "paciente": "..." }`.
- Vazio (`""`, `[]` ou `null`) quer dizer que está em branco no papel. Se você não souber a resposta, não escreva o nome: o ponto não é comparado.
- Datas e números podem estar escritos de outro jeito. Textos precisam ser iguais, com acentos e maiúsculas.
- Se um nome for diferente da chave, crie um `nomes.json` como `{ "paciente": "impresso.nome" }` e acrescente `--nomes /medir/nomes.json` no fim do comando.

O fim do relatório lista o que não deu para comparar, como um documento sem gabarito, e respostas do gabarito que não combinam com o template. Confira essas primeiro: um erro no gabarito também aparece como `errados sem aviso`. O relatório mostra valores lidos dos documentos: cuidado ao compartilhar.

## Seus dados

- **Tudo fica no seu computador**, a não ser que você configure uma chave do OpenRouter ou do Hugging Face.
- **O navegador não guarda o que foi lido:** textos, respostas e imagens somem quando você fecha a página. Feche-a em um computador compartilhado.
- **Não há senha.** Quem conseguir abrir a página vê todos os documentos. Não coloque o sistema na internet.
- **Prazo:** os resultados somem depois de 90 dias. As imagens das dúvidas e os arquivos enviados são apagados depois de 30. Enviar o mesmo arquivo de novo recomeça a contagem dele. **Guarde o documento original em outro lugar:** este sistema não pode ser a única cópia.

Para apagar tudo, documentos, resultados e templates, sem volta:

```powershell
wsl docker compose down -v
```

## Problemas comuns

| O que acontece | O que fazer |
| --- | --- |
| `port is already allocated` ou `address already in use` | Outro programa usa a porta. Escolha outra no arquivo `.env`: `API_PORT=3001` para a tela, `RABBITMQ_PORT=5673` ou `MONGODB_PORT=27018` para os outros. Com `API_PORT=3001`, use <http://localhost:3001> |
| A página não abre | Veja se a janela do PowerShell continua aberta e espere o sistema terminar de subir |
| `docker` não é reconhecido | Seu Docker está no WSL: use `wsl docker` no lugar de `docker` |
| O texto veio embaralhado | A página está de lado ou de cabeça para baixo, ou a foto está tremida. Gire o arquivo ou fotografe de novo e envie |
| Uma imagem devolve um resultado antigo sem sentido | Ela foi lida antes de 25/12/2026, quando imagens não funcionavam. Envie com `forceReprocess` igual a `true` |
| A tela mostra um erro com um código (`x-trace-id`) | Guarde o código: é com ele que se acha o erro nos registros do sistema |
| `Unsupported MIME type` | O arquivo não é PDF, PNG nem JPEG |
| `Document exceeds 10 page limit` | Divida o PDF em partes de até 10 páginas |
| `Native PDF/OCR command failed` ao enviar | O PDF está corrompido ou protegido por senha. Abra-o e salve uma cópia sem senha |
| `Processing did not finish before the dev convenience timeout` | O documento passou de 15 segundos, mas continua sendo processado. Copie o `jobId` da resposta e use `GET /v1/parsing/jobs/{jobId}/result` |
| `Template not found` ao enviar | O **templateId** está errado. Copie o código na página do template |
| `Template has no published version` | Falta [publicar](#2-publicar) o template |
| `Template is archived` | O template foi arquivado. Envie com outro, ou sem **templateId** |
| `A template with this name already exists` | Use outro nome. Maiúsculas e acentos não fazem diferença, e os arquivados também contam |
| `templateMatch` não aparece | Preencha o **templateId** no envio |

Para integrar com outros programas ou mudar o código, veja o [README](../README.md).
