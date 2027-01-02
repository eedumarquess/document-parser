// A reading that failed: why, and how to repeat it.

import { getJob } from "./api.js";
import { h, notice, spinner } from "./dom.js";
import { errorNotice } from "./errors.js";
import { explainFailure, formatDateTime, plural } from "./messages.js";
import { replayForm } from "./repeat.js";

/** Asking for the job again is audited: only when the person wants the reason. */
export function failureSection(jobId, signal, onRepeated) {
  const button = h("button", { type: "button", class: "secondary" }, "Ver o motivo");
  const place = h("div", { role: "status" });

  button.addEventListener("click", async () => {
    button.disabled = true;
    button.replaceChildren(spinner(), "Abrindo…");
    try {
      const job = await getJob(jobId, signal);
      place.replaceChildren(reason(job));
      button.replaceWith(...deadLetters(job, signal, onRepeated));
    } catch (error) {
      if (signal.aborted) return;
      place.replaceChildren(errorNotice(error));
      button.disabled = false;
      button.replaceChildren("Ver o motivo");
    }
  });

  return h(
    "section",
    { class: "panel" },
    notice("error", h("p", {}, "O documento não pôde ser lido, e não há resultado.")),
    place,
    button,
  );
}

function reason(job) {
  const { text, original } = explainFailure(job);
  const { attempts } = job;
  return h(
    "div",
    { class: "reason" },
    h("h2", {}, "Por que falhou"),
    h("p", {}, text),
    original && h("p", { class: "fine" }, `Mensagem original: ${original}`),
    h("p", { class: "fine" }, `${plural(attempts.length, "tentativa", "tentativas")} de leitura.`),
  );
}

function deadLetters({ deadLetters }, signal, onRepeated) {
  return deadLetters.map(({ dlqEventId, replayedAt }) =>
    replayedAt
      ? notice("info", h("p", {}, `Esta falha já foi repetida em ${formatDateTime(replayedAt)}. Para tentar outra vez, use “Ler de novo”.`))
      : replayForm(dlqEventId, signal, onRepeated),
  );
}
