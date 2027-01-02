// First page: send a document or open a reading that already exists.

import { currentRole, getActiveTemplates, submitDocument } from "./api.js";
import { h, notice, spinner } from "./dom.js";
import { errorNotice, retryButton } from "./errors.js";
import { rememberFileName } from "./job.js";
import { plural } from "./messages.js";

const MAX_BYTES = 50 * 1024 * 1024;
const TYPES = { pdf: "application/pdf", jpg: "image/jpeg", jpeg: "image/jpeg", png: "image/png" };

export function submitView({ root, signal }) {
  const templates = templatePicker(signal);
  root.append(
    h("h1", { tabindex: "-1" }, "Enviar documento"),
    submitForm(templates, signal),
    openForm(),
  );
  return templates.load();
}

function submitForm(templates, signal) {
  let file = null;
  const problem = h("div", { id: "file-problem" });
  const chosen = h("strong", {}, "Escolher arquivo");
  const hint = h("span", {}, "ou arraste para cá. PDF, JPEG ou PNG, até 50 MB e 10 páginas.");
  const input = h("input", {
    type: "file",
    accept: ".pdf,.jpg,.jpeg,.png,application/pdf,image/jpeg,image/png",
    "aria-describedby": "file-problem",
    onchange: () => input.files.length && choose(input.files[0]),
  });
  const drop = h("label", { class: "drop" }, input, chosen, hint);
  const again = h("input", { type: "checkbox", autocomplete: "off" });
  const button = h("button", { type: "submit", class: "primary" }, "Enviar");
  const outcome = h("div", {});
  const fields = h(
    "fieldset",
    { class: "plain" },
    drop,
    problem,
    templates.element,
    h(
      "label",
      { class: "check" },
      again,
      h(
        "span",
        {},
        "Ler de novo",
        h("small", {}, "Sem marcar, um arquivo que já foi lido devolve o resultado guardado."),
      ),
    ),
    button,
  );
  const readOnly = notice("info", h("p", {}, "O papel Operador só lê. Para enviar, troque o papel para Dono, no alto da página."));

  function choose(candidate) {
    const reason = whyNot(candidate);
    file = reason ? null : candidate;
    chosen.textContent = file ? file.name : "Escolher arquivo";
    hint.textContent = file
      ? `${formatSize(file.size)}. Clique para trocar.`
      : "ou arraste para cá. PDF, JPEG ou PNG, até 50 MB e 10 páginas.";
    drop.classList.toggle("filled", file !== null);
    problem.replaceChildren(...(reason ? [notice("error", h("p", {}, reason))] : []));
    outcome.replaceChildren();
  }

  for (const type of ["dragenter", "dragover"]) {
    drop.addEventListener(type, (event) => {
      event.preventDefault();
      drop.classList.toggle("over", !fields.disabled);
    });
  }
  drop.addEventListener("dragleave", () => drop.classList.remove("over"));
  drop.addEventListener("drop", (event) => {
    event.preventDefault();
    drop.classList.remove("over");
    const { files } = event.dataTransfer;
    if (fields.disabled || files.length === 0) return;
    input.value = "";
    choose(files[0]);
    if (files.length > 1) {
      problem.append(notice("info", h("p", {}, "Só o primeiro arquivo foi escolhido: envie um de cada vez.")));
    }
  });

  let sending = false;
  function refresh() {
    const canSubmit = currentRole() === "OWNER";
    readOnly.hidden = canSubmit;
    fields.disabled = sending || !canSubmit;
    button.replaceChildren(...(sending ? [spinner(), "Enviando…"] : ["Enviar"]));
  }
  window.addEventListener("rolechange", refresh, { signal });
  refresh();

  async function submit(event) {
    event.preventDefault();
    if (sending) return;
    if (file === null) {
      problem.replaceChildren(notice("error", h("p", {}, "Escolha um arquivo para enviar.")));
      input.focus();
      return;
    }
    sending = true;
    outcome.replaceChildren();
    refresh();
    try {
      const job = await submitDocument(
        { file: withType(file), templateId: templates.chosen(), forceReprocess: again.checked },
        signal,
      );
      rememberFileName(job.jobId, file.name);
      location.hash = `#/jobs/${encodeURIComponent(job.jobId)}`;
    } catch (error) {
      if (signal.aborted) return;
      sending = false;
      refresh();
      outcome.replaceChildren(errorNotice(error));
    }
  }

  return h("form", { class: "panel", onsubmit: submit }, readOnly, fields, outcome);
}

function templatePicker(signal) {
  const select = h("select", { id: "template", "aria-describedby": "template-hint", autocomplete: "off" });
  const hint = h("small", { id: "template-hint" });
  const problem = h("div", {});
  const none = () => h("option", { value: "" }, "Sem template: só o texto");
  select.append(none());

  async function load() {
    hint.textContent = "Carregando os templates…";
    problem.replaceChildren();
    try {
      const usable = (await getActiveTemplates(signal)).map(describeTemplate).filter(Boolean);
      const previous = select.value;
      select.replaceChildren(none(), ...usable.map(({ id, text }) => h("option", { value: id }, text)));
      if (usable.some(({ id }) => id === previous)) select.value = previous;
      hint.textContent = usable.length
        ? "O template diz quais campos e perguntas ler. Escolha o que corresponde ao formulário."
        : "Ainda não há template publicado. O documento será lido só como texto.";
    } catch (error) {
      if (signal.aborted) return;
      hint.textContent = "Os templates não foram carregados. Ainda dá para enviar sem template.";
      problem.replaceChildren(errorNotice(error, retryButton(load)));
    }
  }

  return {
    element: h("div", { class: "field" }, h("label", { for: "template" }, "Template"), select, hint, problem),
    chosen: () => select.value,
    load,
  };
}

/** Nothing when the template cannot read: no published version, or a version without points. */
function describeTemplate(template) {
  const version = template.versions.find(({ status }) => status === "PUBLISHED");
  const fields = version?.fields.length ?? 0;
  const questions = version?.questions.length ?? 0;
  if (fields + questions === 0) return null;
  const points = [fields && plural(fields, "campo", "campos"), questions && plural(questions, "pergunta", "perguntas")];
  return { id: template.templateId, text: `${template.name} (${points.filter(Boolean).join(" e ")}, versão ${version.version})` };
}

function openForm() {
  const input = h("input", {
    id: "job-id",
    type: "text",
    required: true,
    autocomplete: "off",
    autocapitalize: "none",
    spellcheck: "false",
  });
  return h(
    "form",
    {
      class: "panel",
      onsubmit: (event) => {
        event.preventDefault();
        const jobId = input.value.trim();
        if (jobId) location.hash = `#/jobs/${encodeURIComponent(jobId)}`;
      },
    },
    h("h2", {}, "Abrir uma leitura"),
    h(
      "div",
      { class: "field" },
      h("label", { for: "job-id" }, "Código da leitura (jobId)"),
      h("div", { class: "inline" }, input, h("button", { type: "submit", class: "secondary" }, "Abrir")),
    ),
  );
}

function typeOf(file) {
  // Some computers do not know the type of a file: the extension tells it.
  return file.type || TYPES[file.name.split(".").pop().toLowerCase()] || "";
}

function withType(file) {
  return file.type ? file : new File([file], file.name, { type: typeOf(file) });
}

/** What the API would refuse, said before the upload. Only the API can count the pages. */
function whyNot(file) {
  if (!Object.values(TYPES).includes(typeOf(file))) return `“${file.name}” não é PDF, JPEG nem PNG.`;
  if (file.size === 0) return `“${file.name}” está vazio.`;
  if (file.size > MAX_BYTES) return `“${file.name}” tem ${formatSize(file.size)}, e o limite é 50 MB.`;
  return null;
}

function formatSize(bytes) {
  const [value, unit] = bytes < 1024 * 1024 ? [Math.max(bytes / 1024, 0.1), "KB"] : [bytes / (1024 * 1024), "MB"];
  return `${value.toLocaleString("pt-BR", { maximumFractionDigits: 1 })} ${unit}`;
}
