// One reading: follows it until it ends and then shows the result.

import { getJob, getResult } from "./api.js";
import { copyButton, h, notice, spinner } from "./dom.js";
import { errorNotice, retryButton } from "./errors.js";
import { failureSection } from "./failure.js";
import { formatDateTime, JOB_STATUS, translate } from "./messages.js";
import { reprocessForm } from "./repeat.js";
import { resultSection } from "./result.js";

// Every status check is audited: they start at 2 s and get farther apart.
const FIRST_DELAY_MS = 2000;
const DELAY_GROWTH = 1.3;
const LONGEST_DELAY_MS = 15000;
const SLOW_AFTER_MS = 2 * 60 * 1000;
const FINAL = new Set(["COMPLETED", "PARTIAL", "FAILED"]);

// Only in the memory of this page: the name of a file may have the name of a patient.
const fileNames = new Map();

export function rememberFileName(jobId, name) {
  fileNames.set(jobId, name);
}

export function jobView({ root, signal }, jobId) {
  const summary = h("p", { class: "fine" });
  const reading = h("div", { role: "status" });
  const trouble = h("div", {});
  const body = h("div", { class: "result" });
  root.append(
    h("h1", { tabindex: "-1" }, fileNames.get(jobId) ?? "Leitura"),
    h("p", { class: "job-id" }, "Código: ", h("code", {}, jobId), copyButton("Copiar código", jobId)),
    summary,
    reading,
    trouble,
    body,
  );

  let shown = null;
  function showStatus(job, slow) {
    trouble.replaceChildren();
    const news = `${job.status} ${slow}`;
    if (news === shown) return; // a screen reader would repeat it at every check
    shown = news;
    summary.textContent = describe(job);
    reading.replaceChildren(progress(job.status, slow));
  }

  function showTrouble(error) {
    trouble.replaceChildren(
      notice(
        "warning",
        h("p", {}, "O sistema não respondeu à última consulta. Tentando de novo…"),
        error.traceId && h("p", { class: "fine" }, `x-trace-id: ${error.traceId}`),
      ),
    );
  }

  function openRepeated(job) {
    if (fileNames.has(jobId)) rememberFileName(job.jobId, fileNames.get(jobId));
    location.hash = `#/jobs/${encodeURIComponent(job.jobId)}`;
  }

  function repeatSection() {
    return h(
      "section",
      { class: "panel", "aria-label": "Repetir e investigar" },
      reprocessForm(jobId, signal, openRepeated),
      h(
        "p",
        {},
        h("a", { href: `/ops/jobs/${encodeURIComponent(jobId)}`, target: "_blank", rel: "noopener" }, "Abrir o painel técnico"),
        " (em inglês, com tudo o que aconteceu com este documento).",
      ),
    );
  }

  async function load() {
    trouble.replaceChildren();
    body.replaceChildren();
    try {
      const job = await follow(jobId, signal, showStatus, showTrouble);
      if (job.status === "FAILED") {
        body.append(failureSection(jobId, signal, openRepeated), repeatSection());
        return;
      }
      if (job.reusedResult) body.append(reused());
      try {
        body.append(resultSection(await getResult(jobId, signal), signal));
      } finally {
        if (!signal.aborted) body.append(repeatSection());
      }
    } catch (error) {
      if (signal.aborted) return;
      if (error.status === undefined) throw error; // a defect of this page, not an answer of the API
      trouble.replaceChildren(errorNotice(error, error.message !== "Processing job not found" && retryButton(load)));
    }
  }
  return load();
}

/** Asks for the status until the last one. A failure that may pass does not stop it. */
async function follow(jobId, signal, onStatus, onTrouble) {
  const started = Date.now();
  for (let delay = FIRST_DELAY_MS; ; delay = Math.min(delay * DELAY_GROWTH, LONGEST_DELAY_MS)) {
    try {
      const job = await getJob(jobId, signal);
      onStatus(job, Date.now() - started > SLOW_AFTER_MS);
      if (FINAL.has(job.status)) return job;
    } catch (error) {
      if (signal.aborted || !(error.status === 0 || error.status >= 500)) throw error;
      onTrouble(error);
    }
    await pause(delay, signal);
    await visible(signal);
  }
}

function pause(milliseconds, signal) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(resolve, milliseconds);
    signal.addEventListener("abort", () => {
      clearTimeout(timer);
      reject(signal.reason);
    }, { once: true });
  });
}

/** A tab nobody is looking at does not ask for anything. */
function visible(signal) {
  if (!document.hidden) return Promise.resolve();
  return new Promise((resolve, reject) => {
    const check = () => {
      if (document.hidden) return;
      document.removeEventListener("visibilitychange", check);
      resolve();
    };
    document.addEventListener("visibilitychange", check, { signal });
    signal.addEventListener("abort", () => reject(signal.reason), { once: true });
  });
}

function describe(job) {
  const template = job.template ? `com template, versão ${job.template.templateVersion}` : "sem template";
  return `Enviado em ${formatDateTime(job.createdAt)}, ${template}`;
}

function progress(status, slow) {
  const ended = FINAL.has(status);
  const steps = ["Na fila", "Lendo", ended ? translate(JOB_STATUS, status) : "Pronto"];
  const current = ended ? 2 : status === "PROCESSING" ? 1 : 0;
  return h(
    "div",
    { class: `progress ${status.toLowerCase()}` },
    h(
      "ol",
      {},
      steps.map((step, index) =>
        h(
          "li",
          {
            class: index < current || (ended && status !== "FAILED") ? "done" : index === current ? "current" : "",
            "aria-current": index === current ? "step" : undefined,
          },
          step,
        ),
      ),
    ),
    !ended && h("p", {}, spinner(), "A página se atualiza sozinha. Uma ficha de quatro páginas leva cerca de 20 segundos."),
    slow && !ended && h("p", {}, "Está demorando mais que o normal. Você pode fechar e voltar depois por este mesmo endereço."),
  );
}

function reused() {
  return notice(
    "info",
    h("p", {}, "Este arquivo já tinha sido lido, e o resultado guardado foi reaproveitado. Para uma leitura nova, envie com “Ler de novo” marcado."),
  );
}
