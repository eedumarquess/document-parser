// What a version of a template reads, and the editor of its JSON.

import { h, notice } from "./dom.js";
import { errorNotice } from "./errors.js";
import { isObject, lineOf, locate, parseJson, TextProblem } from "./json_text.js";
import { plural } from "./messages.js";

/** Written by the system in each version. Everything else is the definition, even what this page does not know. */
const VERSION_KEYS = ["version", "status", "createdAt", "updatedAt", "publishedAt", "deprecatedAt"];
const DEFINITION_KEYS = ["matchingRules", "stages", "defaultRead", "fields", "questions"];
const FORM_FIELDS = { name: "Nome", description: "Descrição", documentType: "Etiqueta" };
const MAX_FILE_BYTES = 5 * 1024 * 1024;

export const STARTER = {
  matchingRules: { requiredAnchors: ["ficha de atendimento"], optionalAnchors: [], minScore: 0 },
  fields: [
    { key: "paciente", label: "Paciente", type: "TEXT", required: true },
    { key: "nascimento", label: "Nascimento", aliases: ["Data de nascimento"], type: "DATE", required: true },
    { key: "peso", label: "Peso", type: "NUMBER", required: false },
  ],
  questions: [],
};

/**
 * What was typed and not saved, by template. Only in the memory of this page, so that following a link
 * and coming back does not lose it.
 */
export const unsaved = new Map();

window.addEventListener("beforeunload", (event) => {
  if (unsaved.size > 0) event.preventDefault();
});

/** The API answers `defaultRead: []` when there is none, but refuses the empty list when saving. */
export function definitionOf(version) {
  const noDefault = ([key, value]) => key === "defaultRead" && Array.isArray(value) && value.length === 0;
  return Object.fromEntries(
    Object.entries(version).filter((entry) => !VERSION_KEYS.includes(entry[0]) && !noDefault(entry)),
  );
}

/** "6 campos e 49 perguntas", or nothing when the version has no points. */
export function describePoints(version) {
  const fields = version?.fields.length ?? 0;
  const questions = version?.questions.length ?? 0;
  const points = [fields && plural(fields, "campo", "campos"), questions && plural(questions, "pergunta", "perguntas")];
  return points.filter(Boolean).join(" e ");
}

/** Accepts the definition alone or the whole body of the creation, like examples/ficha-clinica.json. */
export function readBody(text) {
  if (!text.trim()) throw new TextProblem("Cole o JSON do template ou carregue um arquivo.");
  const value = parseJson(text);
  if (!isObject(value)) throw new TextProblem("O JSON precisa começar com { e terminar com }.");
  const wrapped = isObject(value.draft) && !DEFINITION_KEYS.some((key) => key in value);
  const definition = definitionOf(wrapped ? value.draft : value);
  // The API would take it as an empty definition, and replace the draft with nothing.
  if (!DEFINITION_KEYS.some((key) => key in definition)) {
    throw new TextProblem("Isto não parece um template: não há matchingRules, fields nem questions.");
  }
  return { definition, prefix: wrapped ? "draft." : "", about: wrapped ? value : {} };
}

export function leftOutNotice(paths) {
  if (paths.length === 0) return null;
  const shown = paths.slice(0, 10);
  const more = paths.length - shown.length;
  return notice(
    "warning",
    h("p", {}, "O sistema não conhece estas partes do JSON e não as guardou. Confira se o nome está certo:"),
    h("ul", {}, shown.map((path) => h("li", {}, h("code", {}, path))), more > 0 && h("li", {}, `e mais ${more}`)),
  );
}

export function definitionEditor({ id, text, label, hint, onchange }) {
  const area = h("textarea", {
    id,
    rows: "22",
    wrap: "off",
    spellcheck: "false",
    autocomplete: "off",
    autocapitalize: "none",
    autocorrect: "off",
    "aria-describedby": `${id}-hint`,
    oninput: () => onchange(area.value),
  });
  area.value = text;
  const problem = h("div", {});
  const picker = h("input", { type: "file", accept: ".json,application/json", hidden: true, onchange: load });
  const open = h("button", { type: "button", class: "secondary", onclick: () => picker.click() }, "Carregar arquivo");

  async function load() {
    const [file] = picker.files;
    picker.value = ""; // choosing the same file again has to work
    if (!file) return;
    try {
      if (file.size > MAX_FILE_BYTES) throw new TextProblem(`“${file.name}” é grande demais para ser um template.`);
      set(await readText(file));
    } catch (error) {
      explain(error);
    }
  }

  function set(value) {
    problem.replaceChildren();
    area.removeAttribute("aria-invalid");
    area.value = value;
    area.setSelectionRange(0, 0);
    area.scrollTo(0, 0);
    onchange(area.value);
  }

  /** Selects the place in the text. The browser does not always scroll to a selection. */
  function show({ start, end }) {
    area.focus();
    area.setSelectionRange(start, end);
    const lineHeight = Number.parseFloat(getComputedStyle(area).lineHeight);
    area.scrollTo(0, (lineOf(area.value, start) - 4) * lineHeight);
  }

  function explain(error) {
    const { place, where } = error instanceof TextProblem ? placeInText(error, area.value) : placeOfField(error, area.value);
    const extra = [
      where && h("p", {}, "Onde: ", ...where),
      place && h("button", { type: "button", class: "secondary", onclick: () => show(place) }, "Mostrar no JSON"),
    ];
    if (place) area.setAttribute("aria-invalid", "true");
    problem.replaceChildren(
      error instanceof TextProblem ? notice("error", h("p", {}, error.message), ...extra) : errorNotice(error, ...extra),
    );
    problem.scrollIntoView({ block: "nearest" });
  }

  return {
    element: h(
      "div",
      { class: "field" },
      h("label", { for: id }, label),
      h("small", { id: `${id}-hint` }, hint),
      h("div", {}, open, picker),
      area,
      problem,
    ),
    text: () => area.value,
    set,
    explain,
    say: (...content) => problem.replaceChildren(...content),
    clear: () => {
      problem.replaceChildren();
      area.removeAttribute("aria-invalid");
    },
  };
}

/** Another encoding would be saved with the accents broken, and the labels would never be found. */
async function readText(file) {
  const bytes = await file.arrayBuffer();
  try {
    return new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  } catch {
    throw new TextProblem(`“${file.name}” não está em UTF-8, e os acentos ficariam errados. Salve o arquivo em UTF-8 e carregue de novo.`);
  }
}

function placeInText({ place }, text) {
  return { place, where: place && [`linha ${lineOf(text, place.start)}.`] };
}

/** The API names the field by its path, and a question or a field also by its key. */
function placeOfField(error, text) {
  const { field, key } = error.metadata ?? {};
  if (typeof field !== "string") return {};
  if (Object.hasOwn(FORM_FIELDS, field)) return { where: [`${FORM_FIELDS[field]}.`] };
  const { definition, prefix } = readBody(text);
  const place = locate(text, prefix + field);
  const [, list, index] = /^(fields|questions)\[(\d+)\]/.exec(field) ?? [];
  const name = key ?? (list && definition[list][index]?.key);
  return {
    place,
    where: [
      list && `${list === "fields" ? "campo" : "pergunta"} `,
      list && (typeof name === "string" && name ? h("strong", {}, name) : `número ${Number(index) + 1}`),
      list && ", em ",
      h("code", {}, field),
      `, linha ${lineOf(text, place.start)}.`,
    ].filter(Boolean),
  };
}
