// Everything the API says in codes or in English, as sentences that tell what to check.

export const JOB_STATUS = {
  PUBLISH_PENDING: "Na fila",
  QUEUED: "Na fila",
  PROCESSING: "Lendo",
  COMPLETED: "Concluído",
  PARTIAL: "Concluído, com partes a conferir",
  FAILED: "Falhou",
};

export const POINT_STATUS = { CERTAIN: "Certo", DOUBTFUL: "Dúvida", UNREAD: "Não lido" };

/** Fields of a template the system recognized by itself. */
export const FIELD_STATUS = {
  FOUND: "Encontrado",
  MISSING: "Não encontrado",
  ILLEGIBLE: "Ilegível",
  INVALID: "Valor inválido",
};

export const REASONS = {
  MULTIPLE_MARKS: "Há mais de uma opção marcada, e esta pergunta aceita só uma. Veja na imagem qual delas vale.",
  UNCLEAR_MARK:
    "A marca está fraca, encosta no quadrado vizinho ou mudou com a limpeza da imagem. Veja na imagem qual opção foi marcada.",
  NO_EMPTY_OPTION:
    "Todas as opções parecem marcadas: a imagem pode estar escura, ou a posição no template pode estar errada. Veja na imagem o que foi marcado.",
  INVALID_VALUE: "O texto encontrado não é uma data ou um número válido. Confira no papel o que está escrito.",
  LOW_CONFIDENCE: "A leitura ficou incerta. Compare o valor com o papel, letra por letra.",
  VALUE_NOT_FOUND: "O rótulo não apareceu no texto, ou estava sem valor. Procure este campo no documento original.",
  ILLEGIBLE: "Há algo escrito aqui, mas não foi possível ler. Confira no papel o que diz.",
  PAGE_MISSING: "O documento não tem a página deste ponto. Confira se o arquivo está completo.",
  PAGE_NOT_ALIGNED:
    "A página não encaixou no template, e por isso não foi lida. Confira se o template é o certo ou envie uma imagem melhor.",
  OUTSIDE_PAGE: "Parte deste ponto ficou fora da imagem. Confira se a folha foi cortada no scanner.",
};

export const WARNINGS = {
  ILLEGIBLE_CONTENT: "Há um trecho sem texto legível, marcado como [ilegivel]. Veja no original o que está escrito ali.",
  HANDWRITING_LOW_CONFIDENCE: "Há letra de mão lida com pouca certeza. Compare esses trechos com o original.",
  AMBIGUOUS_CHECKBOX: "Não ficou claro se um quadrado está marcado. Confira as marcas no original.",
  LLM_FALLBACK_UNAVAILABLE:
    "A segunda leitura dos trechos difíceis não estava disponível. Compare o texto com o original.",
  PARTIAL_TARGET_RECOVERY: "Só uma parte dos trechos difíceis foi recuperada. Compare o texto com o original.",
  TEMPLATE_REQUIRED_FIELD_MISSING: "Há ponto obrigatório sem resposta. Confira se está vazio no papel ou se não foi lido.",
  TEMPLATE_MOSTLY_UNREAD: "Menos da metade do que o template pede foi lida. Confira se o template é o certo.",
  OCR_LOW_CONFIDENCE: "Muitas palavras foram lidas com dúvida. Compare o texto com o original ou envie um arquivo mais nítido.",
  OCR_UNREAD_CONTENT:
    "Há algo escrito ou desenhado que não virou texto. Procure no original o que ficou de fora; pode ser só uma assinatura ou um carimbo.",
  REQUIRED_BLANK: "Está em branco no papel, mas é obrigatório. Confira se faltou preencher.",
};

/** Why no template was used, when the system tried to recognize the document by itself. */
export const MATCH_REASONS = {
  NO_PUBLISHED_TEMPLATES: "Não há template publicado.",
  NO_TEMPLATE_MATCHED: "Nenhum template combina com este documento. O texto foi lido, mas sem separar os campos.",
  TIED_TEMPLATES: "Mais de um template combina com este documento, e o sistema não escolheu. Envie de novo escolhendo o template.",
};

/** The same, in the test of the classification: there is only a text, without a document. */
export const TEST_REASONS = {
  NO_PUBLISHED_TEMPLATES: "Não há template publicado. Publique um para testar.",
  NO_TEMPLATE_MATCHED: "Nenhum template publicado tem todas as âncoras obrigatórias neste texto, ou a nota ficou abaixo da mínima.",
  TIED_TEMPLATES: "Dois ou mais templates empataram, e o sistema não escolheria nenhum. Deixe as âncoras mais específicas.",
};

export const VERSION_STATUS = {
  DRAFT: "Rascunho",
  PUBLISHED: "Publicada",
  DEPRECATED: "Substituída",
};

export const ERRORS = {
  "Unsupported MIME type": "O arquivo não é PDF, JPEG nem PNG.",
  "File exceeds 50 MB limit": "O arquivo tem mais de 50 MB. Reduza-o ou divida em partes.",
  "Document exceeds 10 page limit": "O documento tem mais de 10 páginas. Divida-o em partes de até 10.",
  "Uploaded file cannot be empty": "O arquivo está vazio.",
  "file is required": "Escolha um arquivo para enviar.",
  "Native PDF/OCR command failed":
    "Não foi possível abrir o PDF: ele pode estar corrompido ou ter senha. Abra-o e salve uma cópia sem senha.",
  "Only OWNER can submit new documents": "O papel Operador só lê. Para enviar, troque o papel para Dono.",
  "Template not found": "Este template não existe. Recarregue a página e escolha outro.",
  "Template is archived": "O template foi arquivado, e não pode mais ser usado nem mudado. Use outro.",
  "Template has no published version": "O template não tem versão publicada. Publique uma, ou envie o documento com outro.",
  "Only OWNER can manage templates": "O papel Operador só lê. Para mudar templates, troque o papel para Dono.",
  "A template with this name already exists":
    "Já existe um template com este nome, talvez arquivado. Maiúsculas e acentos não fazem diferença. Use outro nome.",
  "Template was modified concurrently; reload and retry": "Outra pessoa mudou o template agora mesmo. Recarregue a página e tente de novo.",
  "Only an existing DRAFT version can be published": "Esta versão já foi publicada ou não existe mais. Recarregue a página.",
  "A published version needs at least one required anchor":
    "Para publicar, o template precisa de pelo menos um texto em matchingRules.requiredAnchors.",
  "A published version needs at least one field or question": "Para publicar, o template precisa de pelo menos um campo ou uma pergunta.",
  "checkboxes were replaced by questions": "checkboxes não existe mais. Use questions, com as opções de cada pergunta.",
  "text is required": "Cole um texto para testar.",
  "text is too long": "O texto é longo demais. O limite é de 200 mil caracteres.",
  "Invalid job list cursor": "A lista mudou. Atualize para ver do começo.",
  "Only OWNER can request reprocessing": "O papel Operador só lê. Para repetir a leitura, troque o papel para Dono.",
  "Original document is no longer available": "O arquivo original já foi apagado, porque o prazo de guarda venceu. Envie o documento de novo.",
  "Document changed during the request, try again": "O documento mudou durante o pedido. Tente de novo.",
  "Reprocess reason is required": "Escreva o motivo.",
  "Replay reason is required": "Escreva o motivo.",
  "Dead letter event not found": "Esta falha não está mais guardada. Use “Ler de novo”.",
  "Dead letter event has already been replayed": "Esta falha já foi repetida, e isso só pode ser feito uma vez. Use “Ler de novo”.",
  "Processing job not found": "Não há leitura com este código. Confira se ele foi copiado inteiro.",
  "Processing result not available yet": "O resultado não está disponível. Ele fica guardado por 90 dias.",
  "This point has no image to check": "Este ponto não tem imagem. Confira no documento original.",
  "The image of this point no longer exists: it is kept for 30 days":
    "A imagem não existe mais: ela fica guardada por 30 dias. Para ter outra, envie o documento com “Ler de novo” marcado.",
  "The image of this point could not be opened": "Não foi possível abrir a imagem agora. Tente de novo em instantes.",
};

/** What is wrong in the JSON of a template: the message of the API, without the place it names. First match wins. */
export const TEMPLATE_RULES = {
  "^fields and questions must be lists with at most ([0-9]+) items in total$":
    "fields e questions precisam ser listas, com no máximo $1 itens somados.",
  "^must be a non-empty string up to ([0-9]+) characters$": "Precisa ser um texto, com no máximo $1 caracteres.",
  "^must be a list with at most ([0-9]+) items$": "Precisa ser uma lista, com no máximo $1 itens.",
  "^must be a list with at most ([0-9]+) stages$": "Precisa ser uma lista, com no máximo $1 etapas.",
  "^must be a list with up to ([0-9]+) labels a page$": "Precisa ser uma lista com âncoras, no máximo $1 por página.",
  "^must be a list with ([0-9]+) to ([0-9]+) options$": "Precisa ser uma lista com $1 a $2 opções.",
  "^must be a list with one engine$": "Precisa ser uma lista com um motor só.",
  "^must be an object with the anchors$": "Precisa ser um objeto com a lista anchors.",
  "^must be an object$": "Precisa ser um objeto, entre { e }.",
  "^must be a number between (.+) and (.+)$": "Precisa ser um número de $1 a $2.",
  "^must be a whole number$": "Precisa ser um número inteiro.",
  "^must be between (.+) and (.+)$": "Precisa ser um número inteiro de $1 a $2.",
  "^must be true or false$": "Precisa ser true ou false, sem aspas.",
  "^must be a fraction of the page":
    "Os números precisam ser frações da página, de 0 a 1, com a esquerda antes da direita e o topo antes da base.",
  "^must be one of (.+)$": "Use um destes: $1.",
  "^must be (.+)$": "Use $1.",
  "^must have four numbers": "Precisa ter quatro números: esquerda, topo, direita e base.",
  "^must have two numbers": "Precisa ter dois números de 0 a 1: o centro do texto, a partir da esquerda e do topo.",
  "^must have at least ([0-9]+) letters or numbers$": "Precisa ter pelo menos $1 letras ou números.",
  "^must have from ([0-9]+) to ([0-9]+) visible characters": "Precisa ter de $1 a $2 caracteres visíveis, sem espaços.",
  "^must match ": "Use só letras minúsculas sem acento, números e _, começando por uma letra, com até 64 caracteres.",
  "^needs a position": "read só vale junto com position. Sem ela, o valor é achado pelo rótulo.",
  "^is too small to be read$": "O espaço marcado é pequeno demais para ser lido.",
  "^is not a parameter of (.+)$": "O motor $1 não tem este parâmetro. Confira o nome.",
  "^is not accepted by the (.+) stage$": "A etapa $1 não aceita isto. Confira o nome.",
  "^another anchor is in the same place$": "Já há outra âncora no mesmo lugar.",
  "^Page ([0-9]+) has more than ([0-9]+) anchors$": "A página $1 tem mais de $2 âncoras.",
  "^Page ([0-9]+) has ([0-9]+) anchors and needs at least ([0-9]+)$":
    "A página $1 tem $2 âncoras e precisa de pelo menos $3.",
  "^Duplicate key '(.+)' in template version$": "A chave “$1” já é de outro campo ou pergunta.",
  "^Duplicate option '(.+)'$": "A opção “$1” está repetida.",
  "^stages.+ repeats it, and it can only appear once$": "Esta etapa está repetida, e só pode aparecer uma vez.",
  "^stages.+ needs the .+, but would get the ":
    "Esta etapa está fora de ordem. Primeiro render, depois clean e align em qualquer ordem, depois read e por fim check.",
};

/** Why a document could not be read, and what to do about it. */
export const FAILURES = {
  "No usable payload after OCR and allowed fallbacks":
    "Nenhuma página tem texto legível. Escaneie de novo, com mais nitidez, e envie como um documento novo.",
  "Image is not a valid PNG or JPEG":
    "A imagem está corrompida ou é de outro formato, como HEIC, com o nome trocado. Abra-a, salve como PNG ou JPEG e envie de novo.",
  "Native PDF/OCR command failed":
    "O arquivo não pôde ser aberto ou lido. Ele pode estar corrompido: abra-o, salve uma cópia e envie de novo.",
  "No page fits the chosen template: the document does not seem to be of this template":
    "Nenhuma página encaixou no template. Confira se ele é o certo para este documento, ou envie uma imagem melhor.",
  "No point of the template could be read":
    "Nada do que o template pede foi achado no documento. Confira se ele é o certo.",
  "Document did not match any published template":
    "Nenhum template publicado reconheceu o documento. Publique o template certo e repita a leitura.",
  "Chosen template version no longer exists":
    "A versão do template usada no envio não existe mais. Envie o documento de novo, escolhendo o template.",
  "Stored binary not found": "O arquivo original não foi encontrado. Envie o documento de novo.",
  "The worker stopped before finishing the attempt": "O sistema foi interrompido durante a leitura. Repita a leitura.",
};

const FAILURE_CODES = {
  TRANSIENT_FAILURE: "Um serviço do sistema falhou, e as tentativas acabaram. Repita a leitura mais tarde.",
  TIMEOUT: "A leitura demorou demais. Repita a leitura mais tarde.",
};

const ERROR_CODES = {
  VALIDATION_ERROR: "O sistema não aceitou o pedido.",
  AUTHORIZATION_ERROR: "O papel escolhido não pode fazer isso.",
  NOT_FOUND: "O que você procura não existe ou não está mais guardado.",
  CONFLICT: "A situação mudou desde que a página foi aberta. Recarregue e tente de novo.",
  TRANSIENT_FAILURE: "Um serviço do sistema está fora do ar no momento. Tente de novo em instantes.",
  TIMEOUT: "O sistema demorou demais para responder. Tente de novo em instantes.",
  FATAL_FAILURE: "O sistema teve um erro interno.",
};

/** The sentence for the person, and the original message when there is no translation for it. */
export function explainError(error) {
  if (error.status === 0) {
    return { text: "O sistema não respondeu. Confira sua conexão e se ele está aberto, e tente de novo." };
  }
  if (Object.hasOwn(ERRORS, error.message)) return { text: ERRORS[error.message] };
  const rule = explainDefinition(error.message, error.metadata.field);
  if (rule) return { text: rule };
  const text = ERROR_CODES[error.code] ?? `O sistema respondeu com um erro (${error.status}).`;
  return { text, original: error.message || undefined };
}

function explainDefinition(message, field) {
  let problem = message.replace(/^(?:Question|Field|Anchor|Stage) '.*?': /, "");
  if (typeof field === "string" && problem.startsWith(field)) problem = problem.slice(field.length).trimStart();
  for (const [pattern, text] of Object.entries(TEMPLATE_RULES)) {
    const match = new RegExp(pattern).exec(problem);
    if (match) return text.replace(/\$(\d)/g, (_, group) => match[group].replaceAll(" or ", " ou "));
  }
  return null;
}

export function explainFailure({ errorCode, errorMessage }) {
  if (Object.hasOwn(FAILURES, errorMessage ?? "")) return { text: FAILURES[errorMessage] };
  return { text: FAILURE_CODES[errorCode] ?? "O sistema teve um erro ao ler o documento.", original: errorMessage };
}

/** A code created after this page still shows up, instead of disappearing. */
export function translate(table, code) {
  return Object.hasOwn(table, code) ? table[code] : `Aviso do sistema: ${code}`;
}

export function formatDateTime(iso) {
  return new Date(iso).toLocaleString("pt-BR", { dateStyle: "short", timeStyle: "short" });
}

export function formatPercent(fraction) {
  return `${Math.round(fraction * 100)}%`;
}

export function plural(count, one, many) {
  return `${count} ${count === 1 ? one : many}`;
}

/** Numbers with a decimal comma and dates as dd/mm/aaaa. The rest is shown as it was read. */
export function formatValue(value) {
  if (typeof value === "number") return String(value).replace(".", ",");
  const date = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  return date ? `${date[3]}/${date[2]}/${date[1]}` : value;
}
