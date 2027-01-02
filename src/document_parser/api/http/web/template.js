// One template: its versions, the draft, and publishing or archiving it.

import { archiveTemplate, currentRole, getTemplate, publishVersion, saveDraft } from "./api.js";
import {
  definitionEditor,
  definitionOf,
  describePoints,
  leftOutNotice,
  readBody,
  STARTER,
  unsaved,
} from "./definition.js";
import { copyButton, h, notice, spinner, tag } from "./dom.js";
import { errorNotice, retryButton } from "./errors.js";
import { formatJson, leftOut } from "./json_text.js";
import { formatDateTime, plural, translate, VERSION_STATUS } from "./messages.js";
import { templateTag } from "./templates.js";

const LOOKS = { DRAFT: ["found", "…"], PUBLISHED: ["certain", "✓"], DEPRECATED: ["unread", "–"] };
const FIELD_TYPES = { TEXT: "texto", DATE: "data", NUMBER: "número" };

/** What the creation left out, to be said in the page of the new template. */
const justCreated = new Map();

export function rememberLeftOut(templateId, paths) {
  justCreated.set(templateId, paths);
}

export function templateView({ root, signal }, templateId) {
  const title = h("h1", { tabindex: "-1" }, "Template");
  const about = h("div", { class: "about" });
  const outcome = h("div", { class: "outcome", tabindex: "-1", role: "status" });
  const body = h("div", { class: "result" });
  let template = null;
  let editing = false;

  root.append(title, h("p", {}, h("a", { href: "#/templates" }, "Voltar para os templates")), about, outcome, body);

  async function load() {
    outcome.replaceChildren(h("p", {}, spinner(), "Carregando…"));
    body.replaceChildren();
    try {
      template = await getTemplate(templateId, signal);
      const paths = justCreated.get(templateId);
      justCreated.delete(templateId);
      render(...(paths ? [notice("info", h("p", {}, "Template criado. Confira o rascunho e publique para usar.")), leftOutNotice(paths)] : []));
    } catch (error) {
      if (signal.aborted) return;
      outcome.replaceChildren(errorNotice(error, retryButton(load)));
    }
  }

  function render(...messages) {
    title.textContent = template.name;
    document.title = `${template.name} · Document Parser`;
    about.replaceChildren(...aboutTemplate(template));
    outcome.replaceChildren(...messages.filter(Boolean));
    const active = template.status === "ACTIVE";
    const canChange = active && currentRole() === "OWNER";
    body.replaceChildren(
      ...[
        active && !canChange && notice("info", h("p", {}, "O papel Operador só lê. Para mudar, troque o papel para Dono, no alto da página.")),
        canChange && draftSection(),
        versionsSection(template),
        canChange && archiveSection(),
      ].filter(Boolean),
    );
  }

  /** The buttons are new after each action, so the focus goes to what happened. */
  function done(saved, ...messages) {
    template = saved;
    render(...messages);
    outcome.focus();
  }

  function discard() {
    unsaved.delete(templateId);
    editing = false;
  }

  function draftSection() {
    const draft = template.versions.find(({ status }) => status === "DRAFT");
    const published = template.versions.find(({ status }) => status === "PUBLISHED");
    if (!draft && !editing && !unsaved.has(templateId)) {
      return h(
        "section",
        { class: "panel" },
        h("h2", {}, "Mudar o template"),
        h("p", {}, published
          ? `Crie um rascunho a partir da versão ${published.version}. Ela continua valendo até você publicar a nova.`
          : "Este template ainda não tem versões."),
        h("button", {
          type: "button",
          class: "secondary",
          onclick: () => {
            editing = true;
            render();
            document.getElementById("definition").focus();
          },
        }, "Criar rascunho"),
      );
    }
    return editorSection(draft, published);
  }

  function editorSection(draft, published) {
    const number = draft?.version ?? Math.max(0, ...template.versions.map(({ version }) => version)) + 1;
    const original = formatJson(definitionOf(draft ?? published ?? STARTER));
    const kept = unsaved.get(templateId);
    // Of when the editing began: someone else may have changed the template since then.
    const revision = kept?.revision ?? template.revision;
    const pending = h("p", { class: "pending" });
    const save = h("button", { type: "submit", class: draft ? "secondary" : "primary" }, "Salvar rascunho");
    const publish = draft && h("button", { type: "button", class: "primary", onclick: () => run(publish, "Publicando…", publishDraft) }, `Publicar versão ${number}`);
    const editor = definitionEditor({
      id: "definition",
      text: kept?.text ?? original,
      label: "JSON do template",
      hint: "Salvar troca o rascunho inteiro pelo que está aqui.",
      onchange: (text) => {
        if (text === original) unsaved.delete(templateId);
        else unsaved.set(templateId, { text, revision });
        refreshPending();
      },
    });
    const fields = h(
      "fieldset",
      { class: "plain" },
      editor.element,
      pending,
      h("div", { class: "toolbar" }, save, publish),
      publish && h("p", { class: "fine" }, published
        ? `Publicar faz a versão ${number} valer para os próximos envios no lugar da ${published.version}.`
        : `Publicar faz a versão ${number} valer para os próximos envios.`),
    );

    function refreshPending() {
      pending.hidden = draft !== undefined && !unsaved.has(templateId);
      pending.replaceChildren(
        unsaved.has(templateId) ? "Há mudanças não salvas. " : "Ainda não foi salvo. ",
        h("button", { type: "button", class: "quiet", onclick: () => { discard(); render(); title.focus(); } }, "Descartar"),
      );
    }
    refreshPending();

    async function run(button, text, action) {
      if (fields.disabled) return;
      const label = button.textContent;
      editor.clear();
      outcome.replaceChildren();
      fields.disabled = true;
      button.replaceChildren(spinner(), text);
      try {
        await action();
      } catch (error) {
        if (!signal.aborted) editor.explain(error);
      } finally {
        fields.disabled = false;
        button.replaceChildren(label);
      }
    }

    /** The API only notices changes at the same instant, so this one compares before writing. */
    async function changedByOthers(...actions) {
      const current = await getTemplate(templateId, signal);
      if (current.revision === revision) return false;
      editor.say(
        notice(
          "warning",
          h("p", {}, "Este template mudou depois que você abriu esta página. Nada foi salvo nem publicado agora."),
          h("div", { class: "toolbar" }, ...actions, h("button", {
            type: "button",
            class: "secondary",
            onclick: () => { discard(); done(current); },
          }, "Descartar o meu e ver o atual")),
        ),
      );
      return true;
    }

    async function saveText(overwrite = false) {
      const { definition } = readBody(editor.text());
      const force = h("button", { type: "button", class: "secondary", onclick: () => run(save, "Salvando…", () => saveText(true)) }, "Salvar por cima");
      if (!overwrite && (await changedByOthers(force))) return;
      const saved = await saveDraft(templateId, definition, signal);
      const version = saved.versions.find(({ status }) => status === "DRAFT");
      discard();
      done(
        saved,
        notice("info", h("p", {}, `Rascunho da versão ${version.version} salvo. Ele só é usado depois de publicado.`)),
        leftOutNotice(leftOut(definition, version)),
      );
    }

    async function publishDraft() {
      if (unsaved.has(templateId)) {
        editor.say(notice("warning", h("p", {}, "Salve ou descarte as mudanças antes de publicar.")));
        return;
      }
      if (await changedByOthers()) return;
      const saved = await publishVersion(templateId, number, signal);
      discard();
      done(saved, notice("info", h("p", {}, `Versão ${number} publicada. Ela já vale para os próximos envios.`)));
    }

    return h(
      "section",
      { class: "panel" },
      h("h2", {}, `${draft ? "Rascunho" : "Novo rascunho"} da versão ${number}`),
      h("form", {
        onsubmit: (event) => {
          event.preventDefault();
          run(save, "Salvando…", saveText);
        },
      }, fields),
    );
  }

  function archiveSection() {
    const problem = h("div", {});
    const confirm = h("button", { type: "button", class: "danger", onclick: archive }, "Arquivar");
    const cancel = h("button", { type: "button", class: "secondary", onclick: () => dialog.close() }, "Cancelar");
    const dialog = h(
      "dialog",
      { "aria-labelledby": "archive-title" },
      h("h2", { id: "archive-title" }, `Arquivar “${template.name}”?`),
      h(
        "ul",
        { class: "bullets" },
        h("li", {}, "Não tem volta."),
        h("li", {}, "O template não poderá mais ser escolhido, mudado nem publicado."),
        h("li", {}, "Documentos lidos com ele não poderão ser lidos de novo com o mesmo template."),
        h("li", {}, "O nome continua ocupado: um template novo precisará de outro."),
      ),
      h("p", {}, "Os resultados já lidos não mudam."),
      problem,
      h("div", { class: "toolbar" }, cancel, confirm),
    );

    async function archive() {
      problem.replaceChildren();
      confirm.disabled = true;
      try {
        const saved = await archiveTemplate(templateId, signal);
        dialog.close();
        discard();
        done(saved, notice("info", h("p", {}, "Template arquivado.")));
      } catch (error) {
        if (signal.aborted) return;
        confirm.disabled = false;
        problem.replaceChildren(errorNotice(error));
      }
    }

    return h(
      "section",
      { class: "panel" },
      h("h2", {}, "Arquivar"),
      h("p", {}, "Para um template que não será mais usado. Não tem volta."),
      h("button", { type: "button", class: "danger", onclick: () => dialog.showModal() }, "Arquivar template"),
      dialog,
    );
  }

  window.addEventListener("rolechange", () => template && render(), { signal });
  return load();
}

function aboutTemplate(template) {
  return [
    h("p", {}, templateTag(template)),
    template.description && h("p", {}, template.description),
    template.documentType && h("p", { class: "fine" }, `Etiqueta: ${template.documentType}`),
    template.archivedAt && h("p", { class: "fine" }, `Arquivado em ${formatDateTime(template.archivedAt)}. Não pode mais ser usado nem mudado.`),
    h("p", { class: "job-id" }, "Código (templateId): ", h("code", {}, template.templateId), copyButton("Copiar código", template.templateId)),
  ].filter(Boolean);
}

function versionsSection(template) {
  const newestFirst = [...template.versions].sort((one, other) => other.version - one.version);
  return h(
    "section",
    { class: "panel" },
    h("h2", {}, "Versões"),
    newestFirst.length ? newestFirst.map(versionDetails) : h("p", {}, "Nenhuma versão ainda."),
  );
}

/** Opened on demand: a form has hundreds of positions. */
function versionDetails(version) {
  const [style, icon] = LOOKS[version.status] ?? ["found", "…"];
  const content = h("div", { class: "version" });
  const details = h(
    "details",
    {
      ontoggle: () => {
        if (details.open && !content.hasChildNodes()) content.append(...versionContent(version));
      },
    },
    h("summary", {}, `Versão ${version.version} `, tag(style, icon, translate(VERSION_STATUS, version.status)), h("small", {}, ` ${describePoints(version) || "nada para ler"}`)),
    content,
  );
  return details;
}

function versionContent(version) {
  const { matchingRules: rules, stages } = version;
  const json = formatJson(definitionOf(version));
  const dates = [
    `Criada em ${formatDateTime(version.createdAt)}`,
    version.publishedAt && `publicada em ${formatDateTime(version.publishedAt)}`,
    version.deprecatedAt && `substituída em ${formatDateTime(version.deprecatedAt)}`,
  ];
  const text = h("details", {}, h("summary", {}, "JSON desta versão"), copyButton("Copiar JSON", json), h("pre", { class: "json", tabindex: "0" }, json));
  return [
    h("p", { class: "fine" }, `${dates.filter(Boolean).join(", ")}.`),
    h("p", {}, "Âncoras obrigatórias: ", rules.requiredAnchors.join("; ") || "nenhuma"),
    rules.optionalAnchors.length > 0 && h("p", {}, `Âncoras opcionais: ${rules.optionalAnchors.join("; ")} (nota mínima ${String(rules.minScore).replace(".", ",")})`),
    h("p", {}, "Etapas: ", stages.length ? stages.map(describeStage).join(", ") : "ordem padrão, sem alinhar a página"),
    version.fields.length > 0 && h("h3", {}, "Campos"),
    version.fields.length > 0 && h("ul", { class: "rows" }, version.fields.map(fieldRow)),
    version.questions.length > 0 && h("h3", {}, "Perguntas"),
    version.questions.length > 0 && h("ul", { class: "rows" }, version.questions.map(questionRow)),
    text,
  ].filter(Boolean);
}

function describeStage({ stage, params }) {
  const anchors = params?.anchors?.length;
  return anchors ? `${stage} (${plural(anchors, "âncora", "âncoras")})` : stage;
}

function fieldRow(field) {
  const details = [
    FIELD_TYPES[field.type] ?? field.type,
    field.required && "obrigatório",
    field.position ? `por posição, página ${field.position.page}` : "pelo rótulo",
  ];
  return pointRow(field, details);
}

function questionRow(question) {
  const pages = [...new Set(question.options.map(({ position }) => position.page))];
  const details = [
    question.options.map(({ value }) => value).join(" / "),
    question.multiple && "aceita mais de uma",
    question.required && "obrigatória",
    `página ${pages.join(", ")}`,
  ];
  return pointRow(question, details);
}

function pointRow({ key, label }, details) {
  return h(
    "li",
    { class: "row point" },
    h("div", {}, label, h("small", {}, details.filter(Boolean).join(", "))),
    h("code", {}, key),
  );
}
