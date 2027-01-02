// Dry run of the classification: which published template a text would get. Nothing is stored.

import { classifyText } from "./api.js";
import { h, notice, spinner } from "./dom.js";
import { errorNotice } from "./errors.js";
import { formatPercent, TEST_REASONS, translate } from "./messages.js";
import { recognizedFields } from "./result.js";

export function classifyView({ root, signal }) {
  const area = h("textarea", { id: "text", rows: "12", required: true, maxlength: "200000", autocomplete: "off", spellcheck: "false", "aria-describedby": "text-hint" });
  const button = h("button", { type: "submit", class: "primary" }, "Testar");
  const fields = h(
    "fieldset",
    { class: "plain" },
    h(
      "div",
      { class: "field" },
      h("label", { for: "text" }, "Texto do documento"),
      h("small", { id: "text-hint" }, "O texto não é guardado, e some quando você sai desta página. Use “Copiar texto” em uma leitura, ou escreva um exemplo."),
      area,
    ),
    button,
  );
  const outcome = h("div", { role: "status" });

  async function submit(event) {
    event.preventDefault();
    if (fields.disabled) return;
    fields.disabled = true;
    button.replaceChildren(spinner(), "Testando…");
    outcome.replaceChildren();
    try {
      outcome.replaceChildren(matchSection(await classifyText(area.value, signal)));
    } catch (error) {
      if (signal.aborted) return;
      outcome.replaceChildren(errorNotice(error));
    } finally {
      fields.disabled = false;
      button.replaceChildren("Testar");
    }
  }

  root.append(
    h("h1", { tabindex: "-1" }, "Testar classificação"),
    h("p", {}, h("a", { href: "#/templates" }, "Voltar para os templates")),
    h("p", {}, "Mostra qual template publicado o sistema escolheria sozinho para um texto. Serve para conferir as âncoras; no envio com um template escolhido, elas não contam."),
    h("form", { class: "panel", onsubmit: submit }, fields),
    outcome,
  );
}

function matchSection(match) {
  if (match.status !== "MATCHED") {
    return notice(
      "warning",
      h("h2", {}, match.status === "AMBIGUOUS" ? "Mais de um template combina" : "Nenhum template combina"),
      match.reason && h("p", {}, translate(TEST_REASONS, match.reason)),
    );
  }
  return h(
    "section",
    { class: "panel" },
    h("h2", {}, "Combina com ", h("a", { href: `#/templates/${encodeURIComponent(match.templateId)}` }, match.templateName)),
    h("p", { class: "fine" }, `Versão ${match.templateVersion}. Nota das âncoras: ${formatPercent(match.score)}.`),
    h("p", {}, `Âncoras encontradas: ${match.matchedAnchors.join("; ")}`),
    h("h3", {}, "Campos achados pelo rótulo"),
    h("p", { class: "fine" }, "Perguntas e posições precisam da imagem, e não entram neste teste."),
    match.fields.length ? recognizedFields(match) : h("p", {}, "Este template não tem campos."),
  );
}
