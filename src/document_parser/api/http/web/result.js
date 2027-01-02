// The result of a reading. A doubt is never shown as an answer: it is a suggestion to check.

import { getCrop } from "./api.js";
import { copyButton, h, notice, spinner, tag } from "./dom.js";
import { errorNotice } from "./errors.js";
import {
  FIELD_STATUS,
  formatPercent,
  formatValue,
  MATCH_REASONS,
  plural,
  POINT_STATUS,
  REASONS,
  translate,
  WARNINGS,
} from "./messages.js";

const ICONS = { CERTAIN: "✓", DOUBTFUL: "?", UNREAD: "–", FOUND: "•", MISSING: "–", ILLEGIBLE: "–", INVALID: "?" };

export function resultSection(result, signal) {
  const match = result.templateMatch;
  return h(
    "div",
    { class: "result" },
    match?.status === "SELECTED" && chosenTemplate(match, signal),
    match && match.status !== "SELECTED" && recognizedTemplate(match),
    textSection(result, match),
  );
}

// Template chosen in the submission

function chosenTemplate(match, signal) {
  const { summary, points } = match;
  const byStatus = (status) => points.filter((point) => point.status === status);
  const doubtful = section("DOUBTFUL", "Dúvidas", "O sistema não garante estas leituras. O que aparece é só uma sugestão.",
    byStatus("DOUBTFUL").map((point) => pointToCheck(point, signal)), "cards");
  const unread = section("UNREAD", "Não lidos", "Não foi possível ler. Não quer dizer que estejam em branco.",
    byStatus("UNREAD").map((point) => pointToCheck(point, signal)), "cards");
  const certain = section("CERTAIN", "Certos", "Lidos sem nenhum sinal de dúvida.", byStatus("CERTAIN").map(certainPoint), "rows");
  const blank = points.filter((point) => point.status === "CERTAIN" && point.blank).length;
  const toCheck = summary.doubtful + summary.unread;
  return [
    h(
      "section",
      { class: "panel", "aria-labelledby": "score" },
      h("h2", { id: "score" }, toCheck ? `${plural(toCheck, "ponto", "pontos")} para conferir` : "Nenhuma dúvida"),
      h("p", { class: "fine" }, `Template ${match.templateName}, versão ${match.templateVersion}. ${plural(summary.total, "ponto", "pontos")} no total.`),
      h(
        "div",
        { class: "score" },
        scoreTile("DOUBTFUL", summary.doubtful, plural(summary.doubtful, "dúvida", "dúvidas"), doubtful),
        scoreTile("UNREAD", summary.unread, plural(summary.unread, "não lido", "não lidos"), unread),
        scoreTile("CERTAIN", summary.certain, plural(summary.certain, "certo", "certos"), certain,
          blank > 0 && `${blank} em branco`),
      ),
      missingRequired(match),
    ),
    doubtful,
    unread,
    certain,
  ];
}

/** The tile leads to its section. Not a link: the address already says which view is open. */
function scoreTile(status, count, text, target, detail) {
  const content = [
    h("span", { class: "score-icon", "aria-hidden": "true" }, ICONS[status]),
    h("span", {}, h("strong", {}, text), detail && h("small", {}, detail)),
  ];
  const style = `score-tile ${status.toLowerCase()}`;
  if (count === 0) return h("div", { class: style }, content);
  const go = () => {
    target.scrollIntoView();
    target.querySelector("h2").focus({ preventScroll: true });
  };
  return h("button", { type: "button", class: style, onclick: go }, content);
}

function missingRequired(match) {
  if (match.missingRequired.length === 0) return null;
  const points = new Map([...(match.points ?? []), ...(match.fields ?? [])].map((point) => [point.key, point]));
  return notice(
    "warning",
    h("p", {}, "Obrigatórios sem resposta:"),
    h(
      "ul",
      {},
      match.missingRequired.map((key) => {
        const point = points.get(key);
        if (!point) return h("li", {}, key);
        const state = point.blank ? "em branco" : translate({ ...POINT_STATUS, ...FIELD_STATUS }, point.status).toLowerCase();
        return h("li", {}, `${point.label} (${state})`);
      }),
    ),
  );
}

function section(status, title, hint, items, style) {
  if (items.length === 0) return null;
  return h(
    "section",
    { class: `points ${status.toLowerCase()}` },
    h("h2", { tabindex: "-1" }, `${title} (${items.length})`),
    h("p", { class: "fine" }, hint),
    h("ul", { class: style }, items),
  );
}

function pointTag(status, text) {
  return tag(status.toLowerCase(), ICONS[status], text);
}

function kindOf(point) {
  return `${point.kind === "QUESTION" ? "Pergunta" : "Campo"}${point.required ? ", obrigatório" : ""}`.replace(
    "Pergunta, obrigatório",
    "Pergunta, obrigatória",
  );
}

function certainPoint(point) {
  return h(
    "li",
    { class: "row" },
    h("div", {}, h("span", { class: "point-label" }, point.label), h("small", {}, kindOf(point))),
    h(
      "div",
      { class: "point-value" },
      point.blank ? h("span", { class: "blank" }, "Em branco") : valueOf(point.value),
      otherWarnings(point),
    ),
    pointTag("CERTAIN", POINT_STATUS.CERTAIN),
  );
}

function pointToCheck(point, signal) {
  return h(
    "li",
    { class: `card ${point.status.toLowerCase()}` },
    h(
      "div",
      { class: "card-head" },
      h("div", {}, h("h3", {}, point.label), h("small", {}, kindOf(point))),
      pointTag(point.status, translate(POINT_STATUS, point.status)),
    ),
    point.status === "DOUBTFUL" && suggestion(point),
    point.rawValue && ![String(point.value), formatValue(point.value)].includes(point.rawValue) &&
      h("p", { class: "fine" }, "Texto encontrado: ", h("q", {}, point.rawValue)),
    h("p", {}, point.reason ? translate(REASONS, point.reason) : "O sistema não informou o motivo. Confira no documento original."),
    otherWarnings(point),
    point.cropUrl
      ? cropViewer(point, signal)
      : h("p", { class: "fine" }, "Este ponto não tem imagem. Confira no documento original."),
  );
}

/** Without the confidence: two marks in one question have 100%, and a doubt would look certain. */
function suggestion({ value, candidates }) {
  const nothing = (value === undefined || value === null) && !candidates?.length;
  return h(
    "div",
    { class: "suggestion" },
    h("small", {}, candidates?.length > 1 ? "Opções que parecem marcadas, a conferir" : "Sugestão a conferir"),
    nothing ? h("span", { class: "blank" }, "Sem sugestão") : valueOf(candidates?.length ? candidates : value),
  );
}

function valueOf(value) {
  if (Array.isArray(value)) return h("ul", { class: "values" }, value.map((item) => h("li", {}, formatValue(item))));
  return h("span", { class: "value" }, formatValue(value));
}

/** The reason is usually repeated in the warnings of the point. */
function otherWarnings(point) {
  return point.warnings
    .filter((warning) => warning !== point.reason)
    .map((warning) => h("p", { class: "point-warning" }, translate({ ...REASONS, ...WARNINGS }, warning)));
}

/** Opens only when asked, because each opening is audited, and leaves the memory when closed. */
function cropViewer(point, signal) {
  const place = h("div", {});
  const button = h("button", { type: "button", class: "secondary", "aria-expanded": "false" }, "Ver imagem");
  let address = null;

  function close() {
    if (address) URL.revokeObjectURL(address);
    address = null;
    place.replaceChildren();
    button.textContent = "Ver imagem";
    button.setAttribute("aria-expanded", "false");
  }

  async function open() {
    button.disabled = true;
    button.replaceChildren(spinner(), "Abrindo…");
    try {
      const image = await getCrop(point.cropUrl, signal);
      if (signal.aborted) return;
      address = URL.createObjectURL(image);
      const picture = h("img", { src: address, alt: `Parte do documento com “${point.label}”` });
      const zoom = h("button", { type: "button", class: "quiet", "aria-pressed": "false" }, "Tamanho real");
      zoom.addEventListener("click", () => {
        const large = picture.classList.toggle("large");
        zoom.setAttribute("aria-pressed", String(large));
      });
      place.replaceChildren(h("div", { class: "crop", tabindex: "0", role: "group", "aria-label": "Imagem para conferir" }, picture), zoom);
      button.textContent = "Fechar imagem";
      button.setAttribute("aria-expanded", "true");
    } catch (error) {
      if (signal.aborted) return;
      close();
      place.replaceChildren(errorNotice(error));
    } finally {
      button.disabled = false;
    }
  }

  button.addEventListener("click", () => (address ? close() : open()));
  signal.addEventListener("abort", close, { once: true });
  return h("div", { class: "crop-viewer" }, button, place);
}

// Template the system recognized by itself (TEMPLATE_CLASSIFICATION_MODE)

function recognizedTemplate(match) {
  if (match.status !== "MATCHED") {
    return h(
      "section",
      { class: "panel" },
      h("h2", {}, match.status === "AMBIGUOUS" ? "Mais de um template combina" : "Nenhum template reconhecido"),
      h("p", {}, match.reason ? translate(MATCH_REASONS, match.reason) : "Os campos não foram separados."),
    );
  }
  return h(
    "section",
    { class: "panel" },
    h("h2", {}, "Campos encontrados no texto"),
    h("p", { class: "fine" }, `O sistema reconheceu o template ${match.templateName}, versão ${match.templateVersion}. Confira se é o certo.`),
    recognizedFields(match),
  );
}

/** What needs checking comes first. */
export function recognizedFields(match) {
  const fields = match.fields ?? [];
  const found = fields.filter((field) => field.status === "FOUND" && !field.handwritten);
  const check = fields.filter((field) => !found.includes(field));
  return [missingRequired(match), h("ul", { class: "rows" }, [...check, ...found].map(recognizedField))];
}

function recognizedField(field) {
  const hints = {
    MISSING: "O rótulo não apareceu no texto, ou estava sem valor. Procure no documento original.",
    ILLEGIBLE: REASONS.ILLEGIBLE,
    INVALID: REASONS.INVALID_VALUE,
  };
  const text = field.status === "FOUND" ? field.value : field.rawValue;
  return h(
    "li",
    { class: "row" },
    h("div", {}, h("span", { class: "point-label" }, field.label), field.required && h("small", {}, "Obrigatório")),
    h(
      "div",
      { class: "point-value" },
      text !== undefined && field.status !== "FOUND" && h("small", {}, "Texto encontrado, a conferir"),
      text !== undefined && valueOf(text),
      hints[field.status] && h("p", { class: "point-warning" }, hints[field.status]),
      field.handwritten && h("p", { class: "point-warning" }, "Escrito à mão. Compare com o original."),
    ),
    pointTag(field.status, translate(FIELD_STATUS, field.status)),
  );
}

// Text of the document

function textSection(result, match) {
  const partial = result.status === "PARTIAL";
  const chosen = match?.status === "SELECTED";
  return h(
    "section",
    { class: "panel" },
    h("h2", {}, "Texto do documento"),
    // With a chosen template, status and confidence are about the points, not about the text.
    !chosen && h(
      "p",
      {},
      partial ? "Pode faltar texto ou haver erro. " : "Nenhum sinal de problema na leitura. ",
      `Confiança do OCR: ${formatPercent(result.confidence)}. Compare com o original antes de usar em algo importante.`,
    ),
    result.warnings.length > 0 && notice("warning", h("ul", {}, result.warnings.map((code) => h("li", {}, translate(WARNINGS, code))))),
    h(
      "details",
      { open: !match },
      h("summary", {}, "Texto completo"),
      result.payload ? h("pre", {}, result.payload) : h("p", {}, "Nenhum texto foi encontrado."),
      result.payload && copyButton("Copiar texto", result.payload),
    ),
  );
}
