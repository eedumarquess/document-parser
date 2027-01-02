// JSON as text: where each thing is, and how to write it back without losing anything.

const TOKENS = {
  string: /"(?:[^"\\\u0000-\u001f]|\\(?:["\\/bfnrt]|u[0-9a-fA-F]{4}))*"/y,
  other: /-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?|true|false|null/y,
};
const LINE_WIDTH = 100;

/** Something wrong in the text, with the place when it is known. */
export class TextProblem extends Error {
  constructor(message, place = null) {
    super(message);
    this.place = place;
  }
}

export function isObject(value) {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function parseJson(text) {
  try {
    return JSON.parse(text);
  } catch {
    // Each browser describes the error in its own way, and not all of them tell the place.
    const start = firstError(text);
    if (start >= text.trimEnd().length) {
      throw new TextProblem("O JSON termina antes da hora. Confira se ele foi copiado inteiro e se todo { e [ foi fechado.");
    }
    throw new TextProblem("O JSON tem um erro de escrita. Confira as vírgulas, as aspas e os colchetes neste ponto e logo antes dele.", {
      start,
      end: start + 1,
    });
  }
}

/** Where `path` is, as in `questions[3].options[1].box`. What is missing gives the place of what should have it. */
export function locate(text, path) {
  return read(text, path.match(/[^.[\]]+/g) ?? []);
}

export function lineOf(text, start) {
  return text.slice(0, start).split("\n").length;
}

function firstError(text) {
  try {
    return read(text, []).end;
  } catch (error) {
    if (error instanceof TextProblem) return error.place.start;
    throw error;
  }
}

function read(text, path) {
  let at = 0;
  let found = null;

  const fail = () => {
    throw new TextProblem("", { start: at, end: at + 1 });
  };
  const space = () => {
    while (at < text.length && " \t\r\n".includes(text[at])) at += 1;
  };
  const take = (character) => {
    space();
    if (text[at] !== character) return false;
    at += 1;
    return true;
  };
  const token = (pattern) => {
    space();
    pattern.lastIndex = at;
    const match = pattern.exec(text) ?? fail();
    at = pattern.lastIndex;
    return match[0];
  };

  function value(depth, onPath) {
    space();
    const start = at;
    if (take("{")) {
      items("}", () => {
        const key = JSON.parse(token(TOKENS.string));
        if (!take(":")) fail();
        value(depth + 1, onPath && path[depth] === key);
      });
    } else if (take("[")) {
      let index = 0;
      items("]", () => value(depth + 1, onPath && path[depth] === String(index++)));
    } else {
      token(text[at] === '"' ? TOKENS.string : TOKENS.other);
    }
    // The last of two equal keys is the one that counts.
    if (onPath && depth >= (found?.depth ?? 0)) found = { depth, start, end: at };
  }

  function items(close, item) {
    if (take(close)) return;
    do item();
    while (take(","));
    if (!take(close)) fail();
  }

  value(0, true);
  space();
  return at < text.length && path.length === 0 ? { ...found, end: at } : found;
}

/** What fits in one line stays in one line: a form has hundreds of positions. */
export function formatJson(value, indent = "") {
  const line = inOneLine(value);
  if (typeof value !== "object" || value === null || indent.length + line.length <= LINE_WIDTH) return line;
  const inner = `${indent}  `;
  const [open, close] = Array.isArray(value) ? "[]" : "{}";
  const items = Array.isArray(value)
    ? value.map((item) => inner + formatJson(item, inner))
    : Object.entries(value).map(([key, item]) => `${inner}${JSON.stringify(key)}: ${formatJson(item, inner)}`);
  return `${open}\n${items.join(",\n")}\n${indent}${close}`;
}

function inOneLine(value) {
  if (Array.isArray(value)) return `[${value.map(inOneLine).join(", ")}]`;
  if (!isObject(value)) return JSON.stringify(value);
  const items = Object.entries(value).map(([key, item]) => `${JSON.stringify(key)}: ${inOneLine(item)}`);
  return items.length ? `{ ${items.join(", ")} }` : "{}";
}

/** Paths that were sent and did not come back: the API drops what it does not know, without an error. */
export function leftOut(sent, saved, path = "") {
  if (sent === null) return [];
  if (saved === undefined) return [path];
  if (Array.isArray(sent)) return sent.flatMap((item, index) => leftOut(item, saved[index], `${path}[${index}]`));
  if (!isObject(sent)) return [];
  return Object.entries(sent).flatMap(([key, item]) => leftOut(item, saved[key], path ? `${path}.${key}` : key));
}
