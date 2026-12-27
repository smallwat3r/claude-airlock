// Search, one syntax everywhere: words that must all be found, a word
// key:value that a page knows the key of (status:running, who:claude),
// its value a list (what:bash,read), a minus first for its opposite
// (-is:call), and "quoted words" kept together, as is a value in quotes
// with its commas (what:"a,b"). The palette (Ctrl-K) looks through every
// project, session and conversation of the machine at once, from the
// index the API gives, held in memory: a key pressed asks the server
// nothing. It lists the projects alone where one is to be chosen.

import { h } from "preact";
import { useEffect, useId, useMemo, useRef, useState } from "preact/hooks";
import { useSignal, useSignalEffect } from "@preact/signals";
import { api } from "../api.js";
import { cx } from "../dom.js";
import * as fmt from "../format.js";
import { conversationHref, go, keepQuery, link } from "../router.js";
import { Dialog } from "./dialog.js";
import { Keys, said, Scanner, Status, TRACE_ALONE } from "./ui.js";

/** @import { ComponentChildren } from "preact" */
/** @import { Signal } from "@preact/signals" */
/** @import { IndexAnswer, RunStatus } from "../types" */

const WORD = /(-?)(?:([a-z]+):)?(?:"([^"]*)"|(\S+))/g;

/**
 * A query as words: the values of each key it was given (those of keys
 * alone), those it was given against, and the free words, all in small
 * letters
 * @typedef {{ terms: Record<string, string[]>, against: Record<string, string[]>, free: string[] }} Parsed
 */

/**
 * @param {string} text
 * @param {readonly string[]} [known]
 * @returns {Parsed}
 */
export function parseQuery(text, known = []) {
  /** @type {Record<string, string[]>} */
  const terms = {};
  /** @type {Record<string, string[]>} */
  const against = {};
  /** @type {string[]} */
  const free = [];
  for (const [whole, minus, key, quoted, plain] of String(text || "").matchAll(WORD)) {
    const value = (quoted ?? plain ?? "").toLowerCase();
    if (key && known.includes(key)) {
      const into = minus ? against : terms;
      // A list after a comma, but in quotes: one value, its commas with it
      const values = quoted === undefined ? value.split(",") : [value];
      into[key] = [...(into[key] ?? []), ...values.filter(Boolean)];
    } else if (quoted !== undefined || plain !== undefined) {
      // A key no page knows is a word of the text, as is a minus before
      // a word: only a key is turned round by it
      const word = (key ? whole.replace(/^-/, "") : minus + value).toLowerCase();
      if (word) free.push(word);
    }
  }
  return { terms, against, free };
}

/**
 * The words of a query with a key a page knows, and the others, each as
 * typed: a preset writes the first and keeps the second
 * @param {string} text
 * @param {readonly string[]} known
 */
function queryParts(text, known) {
  /** @type {string[]} */
  const keyed = [];
  /** @type {string[]} */
  const free = [];
  for (const [whole, , key] of String(text || "").matchAll(WORD)) {
    (key && known.includes(key) ? keyed : free).push(whole);
  }
  return { keyed: keyed.join(" "), free: free.join(" ") };
}

/**
 * The keyed words of a query in one order, to tell two queries that ask
 * the same apart from those that do not
 * @param {string} text
 * @param {readonly string[]} known
 */
function canonical(text, known) {
  return queryParts(text, known).keyed.toLowerCase().split(/\s+/).filter(Boolean).sort().join(" ");
}

/**
 * Whether a query asks what another does, by their keyed words: as a
 * button of the one shows pressed
 * @param {string} text
 * @param {string} query
 * @param {readonly string[]} known
 */
export const asks = (text, query, known) => canonical(text, known) === canonical(query, known);

/**
 * What a button of a query writes over what was typed: its keyed words
 * in the place of those typed, the others kept, or, where what was typed
 * asks what it does already, those others alone, for a click again to
 * let go of what it asked
 * @param {string} query
 * @param {string} typed
 * @param {readonly string[]} known
 */
export function toggledQuery(query, typed, known) {
  const { free } = queryParts(typed, known);
  return [asks(typed, query, known) ? "" : query, free].filter(Boolean).join(" ");
}

/**
 * Whether a text, in small letters, holds every word
 * @param {string} hay
 * @param {readonly string[]} words
 */
export const holdsAll = (hay, words) => words.every((word) => hay.includes(word));

/**
 * Whether a word of is: asks for what tells of something wrong
 * @param {string} one
 */
export const isWrong = (one) => one === "wrong" || one === "failed" || one === "flagged";

// The words a status goes by besides its own, wherever status: is a key
/** @type {ReadonlyMap<string, RunStatus>} */
const STATUS_WORDS = new Map([
  ["cut", "cut-short"],
  ["cutshort", "cut-short"],
  ["short", "cut-short"],
  ["live", "running"],
  ["run", "running"],
  ["up", "running"],
  ["done", "ended"],
  ["over", "ended"],
]);

/**
 * The status a word of status: asks for, the word itself when it is no
 * other word for one
 * @param {string} word
 * @returns {string}
 */
export const statusWord = (word) => STATUS_WORDS.get(word) ?? word;

/**
 * A page's query: as typed, and as it settled once typing paused, which
 * is what the page shows. Kept in the page's link as it settles, unless
 * told not to.
 * @typedef {object} Filter
 * @property {Signal<string>} typed What is in the input, settled after
 *   the pause: a signal, for a key pressed to draw the input alone, not
 *   the page and its rows
 * @property {string} text
 * @property {(value: string) => void} set A query settled at once, as on Enter or a preset
 */

/**
 * @param {string} initial
 * @param {{ delay?: number, kept?: boolean }} [options]
 * @returns {Filter}
 */
export function useFilter(initial, { delay = 0, kept = true } = {}) {
  const typed = useSignal(initial);
  const [text, setText] = useState(initial);
  useSignalEffect(() => {
    const value = typed.value;
    if (!delay) {
      setText(value);
      return undefined;
    }
    const timer = setTimeout(() => setText(value), delay);
    return () => clearTimeout(timer);
  });
  useEffect(() => {
    if (kept) keepQuery(text);
  }, [text, kept]);
  return {
    typed,
    text,
    set: (value) => {
      typed.value = value;
      setText(value);
    },
  };
}

/**
 * The input of a page's filter, the one / goes to
 * @param {{ filter: Filter, placeholder: string, label: string }} props
 */
export function FilterInput({ filter, placeholder, label }) {
  return h(
    "label",
    { class: "filter" },
    h("span", { class: "filter__prompt", "aria-hidden": "true" }, "/"),
    h("input", {
      class: "filter__input",
      type: "search",
      value: filter.typed,
      placeholder,
      "aria-label": label,
      autocomplete: "off",
      spellcheck: false,
      maxLength: 400,
      "data-filter": "",
      onInput: (/** @type {InputEvent} */ event) => {
        filter.typed.value = /** @type {HTMLInputElement} */ (event.currentTarget).value;
      },
      onKeyDown: (/** @type {KeyboardEvent} */ event) => {
        if (event.key === "Enter")
          filter.set(/** @type {HTMLInputElement} */ (event.currentTarget).value);
      },
    }),
  );
}

/**
 * A button of a query: its label, the keyed words it writes, how many it
 * finds where that is known, and the kind of what it shows where that has
 * a colour, marked before its label: the buttons are the legend. Or the
 * class of another colour it is marked with (tint), and what its title
 * says where the query alone does not say enough.
 * @typedef {{ label: string, query: string, count?: number | null, kind?: string, tint?: string | null, title?: string }} Preset
 */

/**
 * Buttons that each write the keyed words of a query, those typed kept:
 * one shows pressed while the query asks what it does, and a click on it
 * then lets go of what it asks, the words typed kept
 * @param {{ items: readonly Preset[], filter: Filter, known: readonly string[], label: string }} props
 */
export function Presets({ items, filter, known, label }) {
  const now = canonical(filter.text, known);
  return h(
    "div",
    { class: "segs", role: "group", "aria-label": label },
    items.map((item) => {
      const counted = item.count !== undefined && item.count !== null;
      const pressed = canonical(item.query, known) === now;
      const title = item.title ?? (item.query || "no key");
      return h(
        "button",
        {
          class: cx("seg", item.count === 0 && "seg--empty"),
          type: "button",
          "aria-pressed": String(pressed),
          title: pressed && item.query ? `${title}, a click again lets go of it` : title,
          onClick: () => filter.set(toggledQuery(item.query, filter.typed.value, known)),
        },
        item.kind || item.tint
          ? h("span", {
              class: cx("seg__kind", item.kind ? `kind--${item.kind}` : item.tint),
              "aria-hidden": "true",
            })
          : null,
        item.label,
        h("span", { class: "seg__count", hidden: !counted }, counted ? fmt.count(item.count) : ""),
      );
    }),
  );
}

/**
 * How well a text, in small letters, holds every word, 0 for not at all:
 * each word at its start scores the most, at the start of one of its
 * words next, anywhere in it least
 * @param {string} hay
 * @param {readonly string[]} words
 */
function score(hay, words) {
  let total = 0;
  for (const word of words) {
    const at = hay.indexOf(word);
    if (at < 0) return 0;
    total += at === 0 ? 4 : /[\s/._~:@-]/.test(hay[at - 1] ?? "") ? 2 : 1;
  }
  return total || 1;
}

/**
 * A text in small letters, and for each place in it where the letter
 * there starts and ends in the text. A letter can take more room once
 * small (the dotted capital I of Turkish takes two places for one), so a
 * word found in the one is not at the same places in the other.
 * @param {string} source
 */
function lowered(source) {
  const lower = source.toLowerCase();
  // The same places in both, as for nearly every text
  if (lower.length === source.length) return { lower, starts: null, ends: null };
  /** @type {number[]} */
  const starts = [];
  /** @type {number[]} */
  const ends = [];
  let at = 0;
  for (const letter of source) {
    for (let unit = 0; unit < letter.toLowerCase().length; unit += 1) {
      starts.push(at);
      ends.push(at + letter.length);
    }
    at += letter.length;
  }
  return { lower, starts, ends };
}

/**
 * A text with the words found in it marked
 * @param {unknown} text
 * @param {readonly string[]} words
 * @returns {ComponentChildren}
 */
export function highlighted(text, words) {
  const source = String(text ?? "");
  if (!words.length || !source) return source;
  const { lower, starts, ends } = lowered(source);
  /** @type {[number, number][]} */
  const ranges = [];
  for (const word of words) {
    if (!word) continue;
    for (let at = lower.indexOf(word); at >= 0; at = lower.indexOf(word, at + word.length)) {
      const end = at + word.length;
      ranges.push([starts?.[at] ?? at, ends?.[end - 1] ?? end]);
    }
  }
  if (!ranges.length) return source;
  ranges.sort((a, b) => a[0] - b[0]);
  /** @type {[number, number][]} */
  const merged = [];
  for (const [start, end] of ranges) {
    const last = merged.at(-1);
    if (last && start <= last[1]) last[1] = Math.max(last[1], end);
    else merged.push([start, end]);
  }
  /** @type {ComponentChildren[]} */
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

/**
 * Something the palette finds: a page to go to, or a command to run
 * @typedef {"project" | "session" | "conversation" | "command"} Kind
 * @typedef {object} Found
 * @property {Kind} kind
 * @property {string} key
 * @property {string} title
 * @property {string} sub
 * @property {string} hay What it is found by, in small letters
 * @property {string} [project]
 * @property {string} [slug] Of a project itself
 * @property {string} [href]
 * @property {() => void} [run]
 * @property {number | null} [last]
 * @property {RunStatus} [status]
 * @property {boolean} [running]
 */

/**
 * A command of the palette, with the keys that run it where some do
 * @typedef {{ title: string, keys?: string, run: () => void }} Command
 */

/** @typedef {{ at: number, items: Found[], leftOut: IndexAnswer["left_out"] }} Indexed */

// The index, as the API last gave it: read again past INDEX_SECONDS, the
// one held shown meanwhile
const INDEX_SECONDS = 30;
/** @type {Indexed | null} */
let held = null;
/** @type {Promise<Indexed> | null} */
let asking = null;

/** @param {Omit<Found, "hay"> & { extra?: string }} item */
const found = ({ extra = "", ...item }) => ({
  ...item,
  hay: `${item.title} ${item.sub} ${extra}`.toLowerCase(),
});

/**
 * @param {IndexAnswer} answer
 * @returns {Indexed}
 */
function indexed(answer) {
  const names = new Map(answer.projects.map((one) => [one.slug, one.name]));
  /** @type {Found[]} */
  const items = [];
  for (const one of answer.projects) {
    items.push(
      found({
        kind: "project",
        key: `p:${one.slug}`,
        title: one.name,
        sub: one.path,
        project: one.name,
        slug: one.slug,
        href: link.project(one.slug),
        last: one.last,
        running: one.running > 0,
      }),
    );
  }
  for (const run of answer.runs) {
    const name = names.get(run.project) ?? run.project;
    items.push(
      found({
        kind: "session",
        key: `s:${run.id}`,
        title: run.title || run.latest || run.container,
        sub: `${name}  ${run.container}`,
        project: name,
        href: link.run(run.id),
        last: run.start,
        status: run.status,
        running: run.status === "running",
      }),
    );
  }
  for (const one of answer.conversations) {
    const name = names.get(one.project) ?? one.project;
    // One no page opens is found all the same, and says where it shows
    const href = conversationHref(one.project, one);
    items.push(
      found({
        kind: "conversation",
        key: `c:${one.project}/${one.id}`,
        title: one.title || one.latest || fmt.shortId(one.id),
        sub: [name, fmt.shortId(one.id), one.branch, href ? null : TRACE_ALONE.word]
          .filter(Boolean)
          .join("  "),
        project: name,
        href: href ?? undefined,
        last: one.last,
        extra: `${one.id} ${one.latest || ""}`,
      }),
    );
  }
  return { at: Date.now() / 1000, items, leftOut: answer.left_out };
}

function searchIndex() {
  const fresh = held && Date.now() / 1000 - held.at < INDEX_SECONDS;
  if (!fresh && !asking) {
    asking = api
      .index()
      .then((answer) => {
        held = indexed(answer);
        return held;
      })
      .finally(() => {
        asking = null;
      });
    // Meanwhile the one held is searched, and stays when this fails
    if (held) asking.catch(() => {});
  }
  return held ? Promise.resolve(held) : /** @type {Promise<Indexed>} */ (asking);
}

/** @type {Record<Kind, string>} */
const KINDS = { project: "proj", session: "sess", conversation: "conv", command: "cmd" };
const PALETTE_KEYS = ["is", "project", "status"];
const MOST_SHOWN = 60;
// How far PageDown and PageUp move
const PAGE_STEP = 10;

/**
 * What a query of the palette finds among the items, best first: with no
 * word, the running sessions and the latest of the rest
 * @param {readonly Found[]} items
 * @param {string} text
 */
export function search(items, text) {
  const { terms, against, free } = parseQuery(text, PALETTE_KEYS);
  // A kind by its name, its short name or its plural
  /** @param {string} one */
  const kindOf = (one) =>
    Object.entries(KINDS).find(
      ([kind, short]) => one === kind || one === short || `${kind}s` === one,
    )?.[0] ?? one;
  const kinds = (terms.is ?? []).map(kindOf);
  const notKinds = (against.is ?? []).map(kindOf);
  const projects = terms.project ?? [];
  const statuses = (terms.status ?? []).map(statusWord);
  /** @type {[number, Found][]} */
  const ranked = [];
  for (const item of items) {
    if (kinds.length && !kinds.includes(item.kind) && !(kinds.includes("running") && item.running))
      continue;
    if (notKinds.includes(item.kind)) continue;
    if (
      projects.length &&
      !projects.some((one) => (item.project ?? "").toLowerCase().includes(one))
    )
      continue;
    if (statuses.length && !(item.status && statuses.includes(item.status))) continue;
    const points = free.length ? score(item.hay, free) : 1;
    if (!points) continue;
    ranked.push([points + (item.running ? 0.5 : 0), item]);
  }
  ranked.sort(([a, one], [b, other]) => b - a || (other.last ?? 0) - (one.last ?? 0));
  return { items: ranked.slice(0, MOST_SHOWN).map(([, item]) => item), free, total: ranked.length };
}

/**
 * The projects among what is found, each chosen for something else than
 * its page
 * @param {readonly Found[]} items
 * @param {(project: { slug: string, name: string }) => void} choose
 * @returns {Found[]}
 */
export const projectsOf = (items, choose) =>
  items.flatMap((item) => {
    const { slug, title: name } = item;
    if (!slug) return [];
    return [{ ...item, href: undefined, run: () => choose({ slug, name }) }];
  });

/**
 * What the palette says it is for, as it searches everything and as a
 * project is chosen in it
 */
const SEARCHES = {
  label: "Search",
  input: "Search projects, sessions and conversations",
  placeholder: "search  is:session status:running project:api  is:cmd",
  enter: " open ",
};
const CHOOSES = {
  label: "New session",
  input: "Search the projects to start a session in one",
  placeholder: "new session in  a word of the project's name or path",
  enter: " start ",
};

/**
 * The palette: a query and what it finds, the arrows or Ctrl-N and Ctrl-P
 * to move, Enter to go. choose: what is done with a project, for one to
 * be chosen among them alone.
 * @param {{ commands?: readonly Command[], choose?: (project: { slug: string, name: string }) => void, onClose: () => void }} props
 */
export function Palette({ commands = [], choose, onClose }) {
  const says = choose ? CHOOSES : SEARCHES;
  const listId = useId();
  const input = useRef(/** @type {HTMLInputElement | null} */ (null));
  const list = useRef(/** @type {HTMLUListElement | null} */ (null));
  const leaves = useRef(false);
  const [text, setText] = useState("");
  const [active, setActive] = useState(0);
  const [index, setIndex] = useState(/** @type {Indexed | null} */ (null));
  const [problem, setProblem] = useState(/** @type {unknown} */ (null));

  useEffect(() => {
    let gone = false;
    searchIndex().then(
      (read) => !gone && setIndex(read),
      (failed) => !gone && setProblem(failed),
    );
    return () => {
      gone = true;
    };
  }, []);

  const commandItems = useMemo(
    () =>
      commands.map((one, at) =>
        found({
          kind: "command",
          key: `cmd:${at}`,
          title: one.title,
          sub: one.keys ?? "",
          run: one.run,
        }),
      ),
    [commands],
  );
  const items = useMemo(() => {
    const read = index?.items ?? [];
    return choose ? projectsOf(read, choose) : [...read, ...commandItems];
  }, [index, commandItems, choose]);
  const result = useMemo(() => search(items, text), [items, text]);
  const shown = result.items;
  const at = Math.max(0, Math.min(shown.length - 1, active));
  const optionId = (/** @type {number} */ place) => `${listId}-${place}`;

  useEffect(() => {
    list.current?.children[at]?.scrollIntoView({ block: "nearest" });
  }, [at, shown]);

  /** @param {Found | undefined} item */
  const open = (item) => {
    // One that leads nowhere, a conversation no page opens, stays found
    if (!item || !(item.run || item.href)) return;
    const was = location.hash;
    onClose();
    if (item.run) item.run();
    else if (item.href) go(item.href);
    // Gone to another page: its title takes the focus, not the button
    // the palette was opened by
    leaves.current = location.hash !== was;
  };

  /** @param {KeyboardEvent} event */
  const onKeyDown = (event) => {
    const down = event.key === "ArrowDown" || (event.ctrlKey && event.key === "n");
    const up = event.key === "ArrowUp" || (event.ctrlKey && event.key === "p");
    if (down || up) {
      event.preventDefault();
      setActive(at + (down ? 1 : -1));
    } else if (event.key === "Enter") {
      event.preventDefault();
      open(shown[at]);
    } else if (event.key === "PageDown" || event.key === "PageUp") {
      event.preventDefault();
      setActive(at + (event.key === "PageDown" ? PAGE_STEP : -PAGE_STEP));
    }
  };

  // Every project is
  const leftOut = choose ? undefined : index?.leftOut;
  const unindexed = leftOut ? leftOut.runs + leftOut.conversations : 0;
  const more = result.total > shown.length ? `, ${fmt.count(shown.length)} shown` : "";
  const out = unindexed ? `, the oldest ${fmt.count(unindexed)} not indexed` : "";
  /** @type {ComponentChildren} */
  const foot = problem
    ? `the index could not be read: ${said(problem)}`
    : !index
      ? ["reading the index", h(Scanner, null)]
      : [
          result.total
            ? `${fmt.plural(result.total, "match", "matches")}${more}${out}`
            : "nothing matches",
          h(
            "span",
            { class: "palette__keys" },
            h(Keys, { keys: ["↑", "↓"] }),
            " move ",
            h(Keys, { keys: ["enter"] }),
            says.enter,
            h(Keys, { keys: ["esc"] }),
            " close",
          ),
        ];

  return h(
    Dialog,
    { label: says.label, className: "palette", initialFocus: input, leaves, onClose },
    h(
      "div",
      { class: "palette__bar" },
      h("span", { class: "palette__prompt", "aria-hidden": "true" }, ">"),
      h("input", {
        ref: input,
        class: "palette__input",
        type: "text",
        role: "combobox",
        value: text,
        "aria-expanded": "true",
        "aria-controls": listId,
        "aria-autocomplete": "list",
        "aria-activedescendant": shown.length ? optionId(at) : undefined,
        "aria-label": says.input,
        placeholder: says.placeholder,
        autocomplete: "off",
        spellcheck: false,
        maxLength: 200,
        onInput: (/** @type {InputEvent} */ event) => {
          setText(/** @type {HTMLInputElement} */ (event.currentTarget).value);
          setActive(0);
        },
        onKeyDown,
      }),
    ),
    h(
      "ul",
      { ref: list, class: "palette__list", id: listId, role: "listbox", "aria-label": "Found" },
      shown.map((item, place) =>
        h(
          "li",
          {
            key: item.key,
            class: cx("palette__item", `palette__item--${item.kind}`),
            id: optionId(place),
            role: "option",
            "aria-selected": place === at ? "true" : "false",
            onMouseDown: (/** @type {MouseEvent} */ event) => event.preventDefault(),
            onClick: () => open(item),
            onMouseMove: () => place !== at && setActive(place),
          },
          h("span", { class: "palette__kind" }, KINDS[item.kind]),
          h(
            "span",
            { class: "palette__title", title: item.title },
            highlighted(item.title, result.free),
          ),
          h(
            "span",
            { class: "palette__sub", title: item.sub || undefined },
            item.status ? h(Status, { name: item.status, live: false }) : null,
            " ",
            highlighted(item.sub, result.free),
          ),
        ),
      ),
    ),
    h("p", { class: "palette__foot", role: "status", "aria-live": "polite" }, foot),
  );
}
