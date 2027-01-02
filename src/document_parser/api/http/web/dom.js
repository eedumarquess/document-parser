// Builds the page. Text always enters as a text node: nothing read from a document becomes HTML.

export function h(tag, props = {}, ...children) {
  const element = document.createElement(tag);
  for (const [name, value] of Object.entries(props)) {
    if (value === undefined || value === null || value === false) continue;
    if (name.startsWith("on")) element.addEventListener(name.slice(2), value);
    else element.setAttribute(name, value === true ? "" : value);
  }
  element.append(...children.flat(Infinity).filter((child) => child !== null && child !== undefined && child !== false));
  return element;
}

/** kind: info, warning or error. The icon and the text tell them apart, not only the color. */
export function notice(kind, ...children) {
  const icons = { info: "i", warning: "!", error: "×" };
  return h(
    "div",
    { class: `notice ${kind}`, role: kind === "error" ? "alert" : undefined },
    h("span", { class: "notice-icon", "aria-hidden": "true" }, icons[kind]),
    h("div", { class: "notice-body" }, ...children),
  );
}

/** style: a class with the color. The icon and the text say the same thing. */
export function tag(style, icon, text) {
  return h("span", { class: `tag ${style}` }, h("span", { "aria-hidden": "true" }, icon), text);
}

export function spinner() {
  return h("span", { class: "spinner", "aria-hidden": "true" });
}

/** The clipboard only exists in https or localhost. Without it, the text can still be selected. */
export function copyButton(label, text) {
  if (!navigator.clipboard) return null;
  const button = h("button", { type: "button", class: "quiet" }, label);
  button.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(text);
      button.textContent = "Copiado";
    } catch {
      button.textContent = "Não deu para copiar";
    }
    setTimeout(() => (button.textContent = label), 2000);
  });
  return button;
}
