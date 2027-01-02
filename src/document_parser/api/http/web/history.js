// Every reading, from the newest to the oldest. Asked only on demand: each page is audited.

import { getJobs } from "./api.js";
import { h, spinner, tag } from "./dom.js";
import { errorNotice, retryButton } from "./errors.js";
import { rememberFileName } from "./job.js";
import { formatDateTime, JOB_STATUS, plural, translate } from "./messages.js";

/** In the address, so going back from a reading keeps the filter. */
const FILTERS = {
  todas: { label: "Todas", statuses: [] },
  fila: { label: "Na fila", statuses: ["PUBLISH_PENDING", "QUEUED"] },
  lendo: { label: "Lendo", statuses: ["PROCESSING"] },
  concluidas: { label: "Concluídas", statuses: ["COMPLETED"] },
  conferir: { label: "Concluídas, com partes a conferir", statuses: ["PARTIAL"] },
  falhas: { label: "Falharam", statuses: ["FAILED"] },
};

const LOOKS = { COMPLETED: ["certain", "✓"], PARTIAL: ["doubtful", "!"], FAILED: ["failed", "×"] };

export function historyView({ root, signal, query }) {
  const asked = query.get("situacao");
  const filter = h(
    "select",
    { id: "filter", autocomplete: "off" },
    Object.entries(FILTERS).map(([value, { label }]) => h("option", { value }, label)),
  );
  filter.value = Object.hasOwn(FILTERS, asked ?? "") ? asked : "todas";
  const list = h("ul", { class: "rows", "aria-label": "Leituras" });
  const count = h("p", { class: "fine", role: "status" });
  const more = h("div", {});
  let loading = new AbortController();

  root.append(
    h("h1", { tabindex: "-1" }, "Histórico"),
    h(
      "div",
      { class: "toolbar" },
      h("div", { class: "field" }, h("label", { for: "filter" }, "Situação"), filter),
      h("button", { type: "button", class: "secondary", onclick: () => restart() }, "Atualizar"),
    ),
    list,
    count,
    more,
  );

  function restart() {
    list.replaceChildren();
    list.hidden = true;
    return load(null);
  }

  /** A new filter gives up on the page that was still coming. */
  async function load(cursor) {
    loading.abort();
    loading = new AbortController();
    const current = AbortSignal.any([signal, loading.signal]);
    const { statuses } = FILTERS[filter.value];
    count.textContent = "";
    more.replaceChildren(h("p", {}, spinner(), "Carregando…"));
    try {
      const { jobs, nextCursor } = await getJobs({ statuses, cursor }, current);
      const rows = jobs.map(row);
      list.append(...rows);
      const total = list.children.length;
      list.hidden = total === 0;
      count.textContent = total ? shown(total, nextCursor) : nothing(statuses);
      more.replaceChildren(
        ...(nextCursor
          ? [h("button", { type: "button", class: "secondary", onclick: () => load(nextCursor) }, "Mostrar mais antigas")]
          : []),
      );
      if (cursor) rows[0]?.querySelector("a").focus(); // the button that had the focus is gone
    } catch (error) {
      if (current.aborted) return;
      more.replaceChildren(errorNotice(error, retryButton(() => load(cursor))));
    }
  }

  filter.addEventListener("change", () => {
    const address = filter.value === "todas" ? "#/historico" : `#/historico?situacao=${filter.value}`;
    history.replaceState(null, "", address);
    restart();
  });
  return restart();
}

function shown(total, nextCursor) {
  const text = plural(total, "leitura", "leituras");
  return `${text}${nextCursor ? ", e há mais antigas" : ""}. O nome é o do primeiro envio de cada arquivo.`;
}

function nothing(statuses) {
  return statuses.length ? "Nenhuma leitura nesta situação." : "Nenhum documento foi enviado ainda.";
}

function row(job) {
  const name = job.fileName || "Arquivo sem nome";
  rememberFileName(job.jobId, name);
  const [style, icon] = LOOKS[job.status] ?? ["found", "…"];
  const details = [
    formatDateTime(job.createdAt),
    job.template ? `com template, versão ${job.template.templateVersion}` : "sem template",
    job.reusedResult && "resultado reaproveitado",
  ];
  return h(
    "li",
    { class: "row job" },
    h(
      "div",
      {},
      h("a", { href: `#/jobs/${encodeURIComponent(job.jobId)}` }, name),
      h("small", {}, details.filter(Boolean).join(", ")),
    ),
    tag(style, icon, translate(JOB_STATUS, job.status)),
  );
}
