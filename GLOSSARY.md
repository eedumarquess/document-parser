# Document Parsing

Lê documentos digitalizados e devolve o que eles dizem, com o grau de confiança de cada leitura. A ficha clínica é o primeiro caso, mas nada aqui é exclusivo dela.

## Modelo do documento

**Template**:
A descrição de **um layout** de documento: como reconhecê-lo e quais **Pontos de Interesse** ler. Layouts diferentes são templates diferentes, mesmo que o assunto seja o mesmo.
_Avoid_: tipo de documento, modelo, formulário

**Versão do Template**:
Uma correção de como ler o mesmo layout. Não serve para acompanhar um formulário que mudou de desenho; isso é outro **Template**.
_Avoid_: revisão

**Etiqueta**:
Nome que agrupa **Templates** do mesmo assunto, como "ficha clínica".
_Avoid_: tipo, categoria

**Ponto de Interesse**:
Cada coisa que o **Template** manda ler no documento. É um **Campo** ou uma **Pergunta**. Assinatura e rubrica não são pontos de interesse.
_Avoid_: região, área, alvo

**Campo**:
**Ponto de Interesse** com um valor escrito, impresso ou à mão, como nascimento ou peso.

**Pergunta**:
**Ponto de Interesse** respondido marcando uma ou mais **Opções**, como "Fuma?". A resposta pertence à pergunta, não a cada quadrado.
_Avoid_: checkbox, grupo

**Opção**:
Cada alternativa marcável de uma **Pergunta**.
_Avoid_: caixinha, quadrado

## Leitura

**Motor**:
Quem lê um **Ponto de Interesse**: recebe a imagem daquele pedaço e os parâmetros, e devolve o valor, a confiança e os avisos. O OCR é um motor entre outros.
_Avoid_: engine, OCR (como sinônimo de leitura)

**Etapa**:
Cada passo da leitura de um documento, como alinhar a página ou ler os pontos. O **Template** define a ordem das etapas.
_Avoid_: processo, fase

**Dúvida**:
Leitura que o sistema não garante. É entregue com o motivo e o recorte da imagem, nunca como se fosse certa.
_Avoid_: erro, falha

**Em branco**:
Resposta de um **Ponto de Interesse** que está vazio no papel. É uma leitura válida, diferente de **Não lido**.
_Avoid_: ausente, nulo

**Não lido**:
**Ponto de Interesse** para o qual nenhum **Motor** conseguiu uma leitura.
_Avoid_: em branco, faltando

## Medição

**Linha de base**:
Como cada ponto saiu na última medição aprovada pelo dono. Serve para reprovar uma leitura que piorou, mesmo quando o total de certos sobe.
_Avoid_: gabarito, referência

**Gabarito**:
O que cada documento de teste realmente diz, usado para conferir a leitura.
_Avoid_: resultado esperado

**Errado sem aviso**:
Leitura entregue como certa que não bate com o **Gabarito**. É o erro mais grave, porque o sistema não a apresenta como **Dúvida**.
_Avoid_: dúvida, falha
