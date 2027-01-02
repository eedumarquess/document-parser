// What a person sees when a call fails.

import { h, notice } from "./dom.js";
import { explainError } from "./messages.js";

export function errorNotice(error, ...extra) {
  const { text, original } = explainError(error);
  return notice(
    "error",
    h("p", {}, text),
    original && h("p", { class: "fine" }, `Mensagem original: ${original}`),
    ...extra,
    error.traceId && h("p", { class: "fine" }, "Código para investigar (x-trace-id): ", h("code", {}, error.traceId)),
  );
}

export function retryButton(onclick) {
  return h("button", { type: "button", class: "secondary", onclick }, "Tentar de novo");
}
