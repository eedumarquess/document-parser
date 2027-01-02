// Reading the same file again, always with a reason: the system registers who asked and why.

import { currentRole, replay, reprocess } from "./api.js";
import { h, notice, spinner } from "./dom.js";
import { errorNotice } from "./errors.js";

let forms = 0;

/** `onRepeated` receives the new job. */
export function reprocessForm(jobId, signal, onRepeated) {
  return reasonForm({
    title: "Ler de novo",
    hint: "Cria uma leitura nova do mesmo arquivo, com a versão do template publicada agora. Esta continua guardada.",
    action: (reason) => reprocess(jobId, reason, signal),
    signal,
    onRepeated,
  });
}

export function replayForm(dlqEventId, signal, onRepeated) {
  return reasonForm({
    title: "Repetir esta falha",
    hint: "Cria uma leitura nova e marca a falha como repetida. Só pode ser feito uma vez.",
    action: (reason) => replay(dlqEventId, reason, signal),
    signal,
    onRepeated,
  });
}

function reasonForm({ title, hint, action, signal, onRepeated }) {
  const id = `reason-${++forms}`;
  const input = h("input", { id, type: "text", required: true, autocomplete: "off", "aria-describedby": `${id}-hint` });
  const button = h("button", { type: "submit", class: "secondary" });
  const outcome = h("div", {});
  const fields = h(
    "fieldset",
    { class: "plain" },
    h(
      "div",
      { class: "field" },
      h("label", { for: id }, "Por que repetir"),
      h("div", { class: "inline" }, input, button),
      h("small", { id: `${id}-hint` }, "Fica registrado. Não escreva dados do paciente."),
    ),
  );
  const readOnly = notice("info", h("p", {}, "O papel Operador só lê. Para repetir, troque o papel para Dono, no alto da página."));

  let sending = false;
  function refresh() {
    const allowed = currentRole() === "OWNER";
    readOnly.hidden = allowed;
    fields.disabled = sending || !allowed;
    button.replaceChildren(...(sending ? [spinner(), "Enviando…"] : [title]));
  }
  window.addEventListener("rolechange", refresh, { signal });
  refresh();

  async function submit(event) {
    event.preventDefault();
    const reason = input.value.trim();
    if (sending) return;
    if (!reason) {
      outcome.replaceChildren(notice("error", h("p", {}, "Escreva o motivo.")));
      input.focus();
      return;
    }
    sending = true;
    outcome.replaceChildren();
    refresh();
    try {
      onRepeated(await action(reason));
    } catch (error) {
      if (signal.aborted) return;
      sending = false;
      refresh();
      outcome.replaceChildren(errorNotice(error));
    }
  }

  return h("form", { class: "repeat", onsubmit: submit }, h("h2", {}, title), h("p", { class: "fine" }, hint), readOnly, fields, outcome);
}
