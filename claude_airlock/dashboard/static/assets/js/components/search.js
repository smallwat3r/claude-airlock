// Search, one syntax everywhere: words that must all be found, a word
// key:value that a page knows the key of (status:running, who:claude),
// its value a list (what:bash,read), a minus first for its opposite
// (-is:call), and "quoted words" kept together. The palette (Ctrl-K)
// looks through every project, session and conversation of the machine
// at once, from the index the API gives, held in memory: a key pressed
// asks the server nothing.

import { get } from "../api.js";
import { h, replace, uid } from "../dom.js";
import * as fmt from "../format.js";
import { link } from "../router.js";
import { dialog, keys, status } from "./ui.js";

const WORD = /(-?)(?:([a-z]+):)?(?:"([^"]*)"|(\S+))/g;

// A query as words: the values of each key it was given (those of keys
// alone), those it was given against, and the free words, all in small
// letters
export function parseQuery(text, known = []) {
  const terms = {};
  const against = {};
  const free = [];
  for (const [whole, minus, key, quoted, plain] of String(text || "").matchAll(WORD)) {
    const value = (quoted ?? plain ?? "").toLowerCase();
    if (key && known.includes(key)) {
      const into = minus ? against : terms;
      into[key] = [...(into[key] || []), ...value.split(",").filter(Boolean)];
    } else if (quoted !== undefined || plain !== undefined) {
      // A key no page knows is a word of the text, as is a minus before
      // a word: only a key is turned round by it
      const word = (key ? whole.replace(/^-/, "") : minus + value).toLowerCase();
      if (word) free.push(word);
    }
  }
  return { terms, against, free };
}

// The words of a query with a key a page knows, and the others, each as
// typed: a preset writes the first and keeps the second
function queryParts(text, known = []) {
  const keyed = [];
  const free = [];
  for (const [whole, , key] of String(text || "").matchAll(WORD)) (key && known.includes(key) ? keyed : free).push(whole);
  return { keyed: keyed.join(" "), free: free.join(" ") };
}

// The keyed words of a query in one order, to tell two queries that ask
// the same apart from those that do not
function canonical(text, known) {
  return queryParts(text, known).keyed.toLowerCase().split(/\s+/).filter(Boolean).sort().join(" ");
}

// Whether a text, in small letters, holds every word
export const holdsAll = (hay, words) => words.every((word) => hay.includes(word));

// The input of a page's filter, the one / goes to: what is typed is told
// after a pause of delay milliseconds, at once on Enter
export function filterInput({ value = "", placeholder, label, delay = 0, onChange }) {
  const input = h("input", {
    class: "filter__input",
    type: "search",
    value,
    placeholder,
    "aria-label": label,
    autocomplete: "off",
    spellcheck: "false",
    maxlength: "400",
    dataset: { filter: "" },
  });
  let timer = 0;
  const told = () => {
    clearTimeout(timer);
    onChange(input.value);
  };
  input.addEventListener("input", () => {
    clearTimeout(timer);
    if (delay) timer = setTimeout(told, delay);
    else told();
  });
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter") told();
  });
  const element = h("label", { class: "filter" }, h("span", { class: "filter__prompt", "aria-hidden": "true" }, "/"), input);
  return { element, input, stop: () => clearTimeout(timer) };
}

// Buttons that each write the keyed words of a query, those typed kept:
// one shows pressed while the query asks what it does
export function presets({ items, input, known, label, onChange }) {
  const counts = items.map(() => h("span", { class: "seg__count" }));
  const buttons = items.map((item, at) =>
    h(
      "button",
      {
        class: "seg",
        type: "button",
        "aria-pressed": "false",
        title: item.query || "no key",
        on: {
          click: () => {
            const { free } = queryParts(input.value, known);
            input.value = [item.query, free].filter(Boolean).join(" ");
            sync();
            onChange(input.value);
          },
        },
      },
      item.label,
      counts[at],
    ),
  );
  const sync = () => {
    const now = canonical(input.value, known);
    buttons.forEach((button, at) => button.setAttribute("aria-pressed", String(canonical(items[at].query, known) === now)));
  };
  // The count of each, in the order of the items, none for one not known
  const counted = (values) =>
    values.forEach((value, at) => {
      const has = value !== undefined && value !== null;
      counts[at].hidden = !has;
      counts[at].textContent = has ? fmt.count(value) : "";
      buttons[at].classList.toggle("seg--empty", value === 0);
    });
  counted(items.map((item) => item.count));
  sync();
  return { element: h("div", { class: "segs", role: "group", "aria-label": label }, buttons), sync, counted };
}

// How well a text, in small letters, holds every word, 0 for not at all:
// each word at its start scores the most, at the start of one of its
// words next, anywhere in it least
function score(hay, words) {
  let total = 0;
  for (const word of words) {
    const at = hay.indexOf(word);
    if (at < 0) return 0;
    total += at === 0 ? 4 : /[\s/._~:@-]/.test(hay[at - 1]) ? 2 : 1;
  }
  return total || 1;
}

// A text with the words found in it marked, as text and <mark> elements
export function highlighted(text, words) {
  const source = String(text ?? "");
  if (!words?.length || !source) return [source];
  const lower = source.toLowerCase();
  const ranges = [];
  for (const word of words) {
    if (!word) continue;
    for (let at = lower.indexOf(word); at >= 0; at = lower.indexOf(word, at + word.length)) ranges.push([at, at + word.length]);
  }
  if (!ranges.length) return [source];
  ranges.sort((a, b) => a[0] - b[0]);
  const merged = [ranges[0]];
  for (const [start, end] of ranges.slice(1)) {
    const last = merged[merged.length - 1];
    if (start <= last[1]) last[1] = Math.max(last[1], end);
    else merged.push([start, end]);
  }
  const parts = [];
  let from = 0;
  for (const [start, end] of merged) {
    if (start > from) parts.push(source.slice(from, start));
    parts.push(h("mark", { class: "hit" }, source.slice(start, end)));
    from = end;
  }
  if (from < source.length) parts.push(source.slice(from));
  return parts;
}

// The index, as the API last gave it: read again past INDEX_SECONDS, the
// one held shown meanwhile
const INDEX_SECONDS = 30;
let held = null;
let asking = null;

function indexed(answer) {
  const names = new Map(answer.projects.map((one) => [one.slug, one.name]));
  const items = [];
  for (const one of answer.projects) {
    items.push({ kind: "project", key: `p:${one.slug}`, title: one.name, sub: one.path, project: one.name, href: link.project(one.slug), last: one.last, running: one.running > 0 });
  }
  for (const run of answer.runs) {
    const name = names.get(run.project) || run.project;
    const title = run.title || run.latest || run.container;
    items.push({ kind: "session", key: `s:${run.id}`, title, sub: `${name}  ${run.container}`, project: name, href: link.run(run.id), last: run.start, status: run.status, running: run.status === "running" });
  }
  for (const one of answer.conversations) {
    const name = names.get(one.project) || one.project;
    const title = one.title || one.latest || fmt.shortId(one.id);
    items.push({ kind: "conversation", key: `c:${one.project}/${one.id}`, title, sub: [name, fmt.shortId(one.id), one.branch].filter(Boolean).join("  "), project: name, href: link.conversation(one.project, one.id), last: one.last, extra: `${one.id} ${one.latest || ""}` });
  }
  for (const item of items) item.hay = `${item.title} ${item.sub} ${item.extra || ""}`.toLowerCase();
  return { at: Date.now() / 1000, items, leftOut: answer.left_out };
}

function searchIndex() {
  const fresh = held && Date.now() / 1000 - held.at < INDEX_SECONDS;
  if (!fresh && !asking) {
    asking = get("/index")
      .then((answer) => {
        held = indexed(answer);
        return held;
      })
      .finally(() => {
        asking = null;
      });
  }
  return held ? Promise.resolve(held) : asking;
}

const KINDS = { project: "proj", session: "sess", conversation: "conv", command: "cmd" };
const PALETTE_KEYS = ["is", "project", "status"];
const MOST_SHOWN = 60;

// What a query of the palette finds among the items, best first: with no
// word, the running sessions and the latest of the rest
function found(items, text) {
  const { terms, against, free } = parseQuery(text, PALETTE_KEYS);
  // A kind by its name, its short name or its plural
  const kindOf = (one) => Object.entries(KINDS).find(([kind, short]) => one === kind || one === short || `${kind}s` === one)?.[0] || one;
  const kinds = (terms.is || []).map(kindOf);
  const notKinds = (against.is || []).map(kindOf);
  const projects = terms.project || [];
  const statuses = terms.status || [];
  const ranked = [];
  for (const item of items) {
    if (kinds.length && !kinds.includes(item.kind) && !(kinds.includes("running") && item.running)) continue;
    if (notKinds.some((one) => one === item.kind || one === KINDS[item.kind])) continue;
    if (projects.length && !projects.some((one) => (item.project || "").toLowerCase().includes(one))) continue;
    if (statuses.length && !statuses.includes(item.status)) continue;
    const points = free.length ? score(item.hay, free) : 1;
    if (!points) continue;
    ranked.push([points + (item.running ? 0.5 : 0), item]);
  }
  ranked.sort(([a, one], [b, other]) => b - a || (other.last || 0) - (one.last || 0));
  return { items: ranked.slice(0, MOST_SHOWN).map(([, item]) => item), free, total: ranked.length };
}

// The palette: a query and what it finds, the arrows or Ctrl-N and Ctrl-P
// to move, Enter to go
export function openPalette({ commands = [], onClose } = {}) {
  const listId = uid("palette-list");
  const input = h("input", {
    class: "palette__input",
    type: "text",
    role: "combobox",
    "aria-expanded": "true",
    "aria-controls": listId,
    "aria-autocomplete": "list",
    "aria-label": "Search projects, sessions and conversations",
    placeholder: "search  is:session status:running project:api  is:cmd",
    autocomplete: "off",
    spellcheck: "false",
    maxlength: "200",
  });
  const list = h("ul", { class: "palette__list", id: listId, role: "listbox", "aria-label": "Found" });
  const foot = h("p", { class: "palette__foot", role: "status", "aria-live": "polite" });
  const commandItems = commands.map((one, at) => ({ kind: "command", key: `cmd:${at}`, title: one.title, sub: one.keys || "", hay: `${one.title} ${one.keys || ""}`.toLowerCase(), run: one.run }));
  let items = [...commandItems];
  let shown = [];
  let active = 0;
  let pending = 0;
  let leftOut = null;

  const go = (item) => {
    if (!item) return;
    box.close();
    if (item.run) item.run();
    else location.hash = item.href.slice(1);
  };
  const mark = (at) => {
    active = Math.max(0, Math.min(shown.length - 1, at));
    Array.from(list.children).forEach((option, index) => {
      const on = index === active;
      option.setAttribute("aria-selected", on ? "true" : "false");
      if (on) {
        input.setAttribute("aria-activedescendant", option.id);
        option.scrollIntoView({ block: "nearest" });
      }
    });
    if (!shown.length) input.removeAttribute("aria-activedescendant");
  };
  const draw = () => {
    pending = 0;
    const result = found(items, input.value);
    shown = result.items;
    replace(
      list,
      shown.map((item, at) =>
        h(
          "li",
          { class: ["palette__item", `palette__item--${item.kind}`], id: `${listId}-${at}`, role: "option", "aria-selected": "false", on: { mousedown: (event) => event.preventDefault(), click: () => go(item), mousemove: () => active !== at && mark(at) } },
          h("span", { class: "palette__kind" }, KINDS[item.kind]),
          h("span", { class: "palette__title", title: item.title }, highlighted(item.title, result.free)),
          h("span", { class: "palette__sub", title: item.sub || null }, item.status ? status(item.status, { live: false }) : null, " ", highlighted(item.sub, result.free)),
        ),
      ),
    );
    const more = result.total > shown.length ? `, ${fmt.count(shown.length)} shown` : "";
    const out = leftOut && (leftOut.runs || leftOut.conversations) ? `, the oldest ${fmt.count(leftOut.runs + leftOut.conversations)} not indexed` : "";
    replace(foot, result.total ? `${fmt.plural(result.total, "match", "matches")}${more}${out}` : "nothing matches", h("span", { class: "palette__keys" }, keys("↑", "↓"), " move ", keys("enter"), " open ", keys("esc"), " close"));
    mark(0);
  };
  input.addEventListener("input", () => {
    if (!pending) pending = requestAnimationFrame(draw);
  });
  input.addEventListener("keydown", (event) => {
    const down = event.key === "ArrowDown" || (event.ctrlKey && event.key === "n");
    const up = event.key === "ArrowUp" || (event.ctrlKey && event.key === "p");
    if (down || up) {
      event.preventDefault();
      mark(active + (down ? 1 : -1));
    } else if (event.key === "Enter") {
      event.preventDefault();
      go(shown[active]);
    } else if (event.key === "PageDown" || event.key === "PageUp") {
      event.preventDefault();
      mark(active + (event.key === "PageDown" ? 10 : -10));
    }
  });

  const box = dialog({
    label: "Search",
    className: "palette",
    content: [h("div", { class: "palette__bar" }, h("span", { class: "palette__prompt", "aria-hidden": "true" }, ">"), input), list, foot],
    initialFocus: input,
    onClose,
  });
  draw();
  replace(foot, "reading the index", h("span", { class: "loading__cursor", "aria-hidden": "true" }));
  searchIndex()
    .then((index) => {
      items = [...index.items, ...commandItems];
      leftOut = index.leftOut;
      draw();
    })
    .catch((problem) => replace(foot, `the index could not be read: ${problem.message || problem}`));
  return box;
}
