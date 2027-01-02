// Creating a template from a JSON, pasted or loaded from a file.

import { createTemplate, currentRole } from "./api.js";
import { definitionEditor, readBody, STARTER, unsaved } from "./definition.js";
import { h, notice, spinner } from "./dom.js";
import { formatJson, leftOut } from "./json_text.js";
import { rememberLeftOut } from "./template.js";

const KEY = "novo";
const ABOUT = ["name", "description", "documentType"];

export function newTemplateView({ root, signal }) {
  const kept = unsaved.get(KEY) ?? { text: "", name: "", description: "", documentType: "" };
  const inputs = {
    name: textInput("name", kept.name, { required: true, maxlength: "120" }),
    description: textInput("description", kept.description, { maxlength: "500" }),
    documentType: textInput("documentType", kept.documentType, { maxlength: "500" }),
  };
  const filled = { ...kept }; // what came from the JSON follows it; what the person typed stays
  const editor = definitionEditor({
    id: "definition",
    text: kept.text,
    label: "JSON do template",
    hint: "Cole o JSON ou carregue um arquivo, como o examples/ficha-clinica.json do projeto. Se ele tiver nome, o campo acima é preenchido.",
    onchange: changed,
  });
  const example = h(
    "button",
    { type: "button", class: "quiet", onclick: () => editor.set(formatJson(STARTER)) },
    "Começar com um exemplo pequeno",
  );
  const button = h("button", { type: "submit", class: "primary" });
  const fields = h(
    "fieldset",
    { class: "plain" },
    field("name", "Nome", "Não dá para mudar depois, nem repetir o nome de outro template, mesmo arquivado.", inputs.name),
    field("description", "Descrição (opcional)", null, inputs.description),
    field("documentType", "Etiqueta (opcional)", "Agrupa templates do mesmo assunto, como “ficha clínica”.", inputs.documentType),
    editor.element,
    h("p", { class: "fine" }, "O template nasce como rascunho: ele só é usado depois de publicado."),
    button,
  );
  const readOnly = notice("info", h("p", {}, "O papel Operador só lê. Para criar, troque o papel para Dono, no alto da página."));

  root.append(
    h("h1", { tabindex: "-1" }, "Criar template"),
    h("p", {}, h("a", { href: "#/templates" }, "Voltar para os templates")),
    h("form", { class: "panel", onsubmit: submit }, readOnly, fields),
  );
  editor.element.querySelector("button").after(example);

  function changed(text) {
    let about = {};
    try {
      about = JSON.parse(text) ?? {};
    } catch {
      // still being typed
    }
    for (const name of ABOUT) {
      const input = inputs[name];
      if (typeof about[name] !== "string" || (input.value && input.value !== filled[name])) continue;
      input.value = filled[name] = about[name];
    }
    keep();
  }

  function keep() {
    const now = { text: editor.text(), ...Object.fromEntries(ABOUT.map((name) => [name, inputs[name].value])) };
    if (Object.values(now).some((value) => value.trim())) unsaved.set(KEY, now);
    else unsaved.delete(KEY);
  }
  for (const input of Object.values(inputs)) input.addEventListener("input", keep);

  let sending = false;
  function refresh() {
    const allowed = currentRole() === "OWNER";
    readOnly.hidden = allowed;
    fields.disabled = sending || !allowed;
    button.replaceChildren(...(sending ? [spinner(), "Criando…"] : ["Criar template"]));
  }
  window.addEventListener("rolechange", refresh, { signal });
  refresh();

  async function submit(event) {
    event.preventDefault();
    if (sending) return;
    editor.clear();
    try {
      const { definition } = readBody(editor.text());
      sending = true;
      refresh();
      const about = Object.fromEntries(ABOUT.map((name) => [name, inputs[name].value]));
      const template = await createTemplate({ ...about, draft: definition }, signal);
      unsaved.delete(KEY);
      rememberLeftOut(template.templateId, leftOut(definition, template.versions[0]));
      location.hash = `#/templates/${encodeURIComponent(template.templateId)}`;
    } catch (error) {
      if (signal.aborted) return;
      sending = false;
      refresh();
      editor.explain(error);
    }
  }
}

function textInput(id, value, limits) {
  const input = h("input", { id, type: "text", autocomplete: "off", "aria-describedby": `${id}-hint`, ...limits });
  input.value = value;
  return input;
}

function field(id, label, hint, input) {
  return h("div", { class: "field" }, h("label", { for: id }, label), input, hint && h("small", { id: `${id}-hint` }, hint));
}
