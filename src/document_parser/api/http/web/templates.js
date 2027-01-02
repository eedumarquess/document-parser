// Every template, by name.

import { currentRole, getTemplates } from "./api.js";
import { describePoints } from "./definition.js";
import { h, spinner, tag } from "./dom.js";
import { errorNotice, retryButton } from "./errors.js";
import { plural } from "./messages.js";

/** In the address, so going back from a template keeps the filter. */
const FILTERS = {
  ativos: { label: "Ativos", status: "ACTIVE", none: "Nenhum template ativo." },
  arquivados: { label: "Arquivados", status: "ARCHIVED", none: "Nenhum template arquivado." },
  todos: { label: "Todos", status: null, none: "Nenhum template cadastrado." },
};

export function templatesView({ root, signal, query }) {
  const asked = query.get("situacao");
  const filter = h(
    "select",
    { id: "filter", autocomplete: "off" },
    Object.entries(FILTERS).map(([value, { label }]) => h("option", { value }, label)),
  );
  filter.value = Object.hasOwn(FILTERS, asked ?? "") ? asked : "ativos";
  const create = h("a", { class: "button", href: "#/templates/novo" }, "Criar template");
  const list = h("ul", { class: "rows", "aria-label": "Templates" });
  const count = h("p", { class: "fine", role: "status" });
  const trouble = h("div", {});
  let loading = new AbortController();

  root.append(
    h("h1", { tabindex: "-1" }, "Templates"),
    h("p", {}, "O template diz quais campos e perguntas ler em um formulário."),
    h(
      "div",
      { class: "toolbar" },
      h("div", { class: "field" }, h("label", { for: "filter" }, "Situação"), filter),
      create,
      h("a", { class: "button", href: "#/templates/testar" }, "Testar classificação"),
    ),
    list,
    count,
    trouble,
  );

  const refresh = () => (create.hidden = currentRole() !== "OWNER");
  window.addEventListener("rolechange", refresh, { signal });
  refresh();

  async function load() {
    loading.abort();
    loading = new AbortController();
    const current = AbortSignal.any([signal, loading.signal]);
    const { status, none } = FILTERS[filter.value];
    list.hidden = true;
    count.textContent = "";
    trouble.replaceChildren(h("p", {}, spinner(), "Carregando…"));
    try {
      const templates = await getTemplates(status, current);
      list.replaceChildren(...templates.map(row));
      list.hidden = templates.length === 0;
      count.textContent = templates.length ? plural(templates.length, "template", "templates") : none;
      trouble.replaceChildren();
    } catch (error) {
      if (current.aborted) return;
      trouble.replaceChildren(errorNotice(error, retryButton(load)));
    }
  }

  filter.addEventListener("change", () => {
    const address = filter.value === "ativos" ? "#/templates" : `#/templates?situacao=${filter.value}`;
    history.replaceState(null, "", address);
    load();
  });
  return load();
}

export function templateTag(template) {
  if (template.status === "ARCHIVED") return tag("unread", "–", "Arquivado");
  if (template.versions.some(({ status }) => status === "PUBLISHED")) return tag("certain", "✓", "Publicado");
  return tag("doubtful", "!", "Não publicado");
}

function row(template) {
  const published = template.versions.find(({ status }) => status === "PUBLISHED");
  const draft = template.versions.find(({ status }) => status === "DRAFT");
  const details = [
    template.documentType,
    published && `versão ${published.version}: ${describePoints(published) || "nada para ler"}`,
    draft && `rascunho da versão ${draft.version}`,
    template.versions.length === 0 && "sem versões",
  ];
  return h(
    "li",
    { class: "row job" },
    h(
      "div",
      {},
      h("a", { href: `#/templates/${encodeURIComponent(template.templateId)}` }, template.name),
      h("small", {}, details.filter(Boolean).join(", ")),
    ),
    templateTag(template),
  );
}
