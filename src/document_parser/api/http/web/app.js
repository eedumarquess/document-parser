// Shell of the interface: the role and which view the address (#/...) shows.

import { changeRole, currentRole } from "./api.js";
import { classifyView } from "./classify.js";
import { h, notice } from "./dom.js";
import { historyView } from "./history.js";
import { jobView } from "./job.js";
import { newTemplateView } from "./new_template.js";
import { submitView } from "./submit.js";
import { templateView } from "./template.js";
import { templatesView } from "./templates.js";

// After the #, so the API does not need a route for each view.
const ROUTES = [
  [/^\/$/, submitView],
  [/^\/historico$/, historyView],
  [/^\/jobs\/([^/]+)$/, jobView],
  [/^\/templates$/, templatesView],
  [/^\/templates\/novo$/, newTemplateView],
  [/^\/templates\/testar$/, classifyView],
  [/^\/templates\/([^/]+)$/, templateView],
];

const links = [...document.querySelectorAll("nav a")];
const main = document.getElementById("view");
const roleSelect = document.getElementById("role");
let leaving = new AbortController();

function findView(path) {
  for (const [pattern, view] of ROUTES) {
    const match = pattern.exec(path);
    if (!match) continue;
    try {
      return [view, match.slice(1).map(decodeURIComponent)];
    } catch {
      break; // a broken % in the address
    }
  }
  return [notFoundView, []];
}

function notFoundView({ root }) {
  root.append(
    h("h1", { tabindex: "-1" }, "Página não encontrada"),
    h("p", {}, "O endereço não existe. ", h("a", { href: "#/" }, "Ir para o início")),
  );
}

/** Each view gets a signal that fires when the person leaves it: requests, timers and images end there. */
async function show(firstTime = false) {
  leaving.abort();
  leaving = new AbortController();
  const { signal } = leaving;
  const [path, query = ""] = (location.hash.slice(1) || "/").split("?");
  const [view, params] = findView(path);
  for (const link of links) {
    if (link.hash === `#${path}`) link.setAttribute("aria-current", "page");
    else if (path.startsWith(`${link.hash.slice(1)}/`)) link.setAttribute("aria-current", "true"); // a page inside it
    else link.removeAttribute("aria-current");
  }
  const root = h("div", { class: "view" });
  main.replaceChildren(root);
  const finished = view({ root, signal, query: new URLSearchParams(query) }, ...params);
  const title = root.querySelector("h1");
  document.title = title ? `${title.textContent} · Document Parser` : "Document Parser";
  if (!firstTime) {
    window.scrollTo(0, 0);
    title?.focus({ preventScroll: true });
  }
  try {
    await finished;
  } catch (error) {
    if (signal.aborted) return;
    root.append(notice("error", h("p", {}, "A página teve um erro inesperado. Recarregue para tentar de novo.")));
    throw error;
  }
}

roleSelect.value = currentRole();
roleSelect.addEventListener("change", () => changeRole(roleSelect.value));
window.addEventListener("hashchange", () => show());
show(true);
