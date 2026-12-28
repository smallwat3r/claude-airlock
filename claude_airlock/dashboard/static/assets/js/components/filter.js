// The input of a page's filter: what the page's query knows (see Syntax)
// completes the word being typed, as a shell does, and a value it does
// not know is said under it, for a slip of the keys not to read as a list
// of everything, or of nothing.

import { h } from "preact";
import { useId, useState } from "preact/hooks";
import { cx } from "../dom.js";
import { parseQuery, Presets } from "./search.js";

/** @import { Filter, Preset } from "./search.js" */

/**
 * A key of a query. values: those offered for it. says: what it takes, in
 * a word or an example, for one whose values are not all offered. takes:
 * whether it knows a value, for one that does not take any.
 * @typedef {{ values?: readonly string[], says?: string, takes?: (value: string) => boolean }} QueryKey
 */

/**
 * What the query of a page knows, by the keys
 * @typedef {Readonly<Record<string, QueryKey>>} Syntax
 */

/**
 * A word a query can go on with: what is written of it, what it is said
 * as, and what its key takes
 * @typedef {{ text: string, label: string, hint: string }} Completion
 */

// The most values offered of a key: past those, more is typed
const MOST_OFFERED = 12;

/**
 * A key that takes some values alone, and other words for them
 * @param {readonly string[]} values
 * @param {readonly string[]} [others]
 * @returns {QueryKey}
 */
export const oneOf = (values, others = []) => ({
  values,
  takes: (value) => values.includes(value) || others.includes(value),
});

/**
 * What a key takes, in words
 * @param {QueryKey} key
 */
const taken = ({ says, values = [] }) => says ?? values.join(", ");

/**
 * What of a query its page does not know, in words: each value a key does
 * not take, with those it does
 * @param {string} text
 * @param {Syntax} syntax
 * @returns {string[]}
 */
export function unknownIn(text, syntax) {
  const { terms, against } = parseQuery(text, Object.keys(syntax));
  return Object.entries(syntax).flatMap(([name, key]) =>
    [...(terms[name] ?? []), ...(against[name] ?? [])]
      .filter((value) => key.takes && !key.takes(value))
      .map((value) => `${name}:${value} is not known, ${name}: takes ${taken(key)}`),
  );
}

/**
 * The word being typed at the end of a query, and what is before it: none
 * within quotes, whose words are no keys
 * @param {string} text
 */
function lastWord(text) {
  if ((text.match(/"/g) ?? []).length % 2) return null;
  const word = /\S*$/.exec(text)?.[0] ?? "";
  return { word, before: text.slice(0, text.length - word.length) };
}

/**
 * What the word being typed can become: a key, or a value of the key it
 * has, after the values it lists already. Every key of an empty query,
 * and nothing between two words, for the rows found to be seen.
 * @param {string} text
 * @param {Syntax} syntax
 * @returns {Completion[]}
 */
export function completions(text, syntax) {
  const typed = lastWord(text);
  if (!typed || (typed.before && !typed.word)) return [];
  const [, minus = "", name, rest = ""] = /^(-?)(?:([a-z]+):)?(.*)$/i.exec(typed.word) ?? [];
  const start = `${typed.before}${minus}`;
  if (name === undefined) {
    return Object.entries(syntax)
      .filter(([key]) => key.startsWith(rest.toLowerCase()))
      .map(([key, one]) => ({ text: `${start}${key}:`, label: `${key}:`, hint: taken(one) }));
  }
  const key = Object.hasOwn(syntax, name.toLowerCase()) ? syntax[name.toLowerCase()] : null;
  const listed = rest.slice(0, rest.lastIndexOf(",") + 1);
  const partial = rest.slice(listed.length).toLowerCase();
  const values = key?.values ?? [];
  if (values.some((value) => value.toLowerCase() === partial)) return [];
  return values
    .filter((value) => value.toLowerCase().startsWith(partial))
    .slice(0, MOST_OFFERED)
    .map((value) => ({
      text: `${start}${name}:${listed}${/[\s,]/.test(value) ? `"${value}"` : value} `,
      label: `${name}:${value}`,
      hint: "",
    }));
}

/**
 * The input of a page's filter, the one / goes to, over what completes
 * its last word while it has the focus: the arrows choose, Enter or Tab
 * takes. What the page does not know of the query is
 * said under it, but for the word still being typed.
 * @param {{ filter: Filter, placeholder: string, label: string, syntax?: Syntax }} props
 */
export function FilterInput({ filter, placeholder, label, syntax = {} }) {
  const listId = useId();
  const saidId = useId();
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const typed = filter.typed.value;
  const offered = open ? completions(typed, syntax) : [];
  const chosen = offered[active] ?? null;
  const settled = open ? (lastWord(typed)?.before ?? "") : typed;
  const unknown = unknownIn(settled, syntax);
  const optionId = (/** @type {number} */ at) => `${listId}-${at}`;

  /** @param {Completion} one */
  const take = (one) => {
    filter.typed.value = one.text;
    setActive(-1);
  };

  /** @param {KeyboardEvent} event */
  const onKeyDown = (event) => {
    const { key } = event;
    if ((key === "ArrowDown" || key === "ArrowUp") && offered.length) {
      event.preventDefault();
      // Round from the last to none chosen, the query as it was typed
      const places = offered.length + 1;
      const step = key === "ArrowDown" ? 1 : -1;
      setActive(((active + 1 + step + places) % places) - 1);
    } else if (key === "Tab" && !event.shiftKey && (chosen || lastWord(typed)?.word)) {
      // The first there is, as a shell does, for a word begun alone: with
      // none, Tab goes on to what is next on the page
      const one = chosen ?? offered[0];
      if (!one || one.text.trimEnd() === typed) return;
      event.preventDefault();
      take(one);
    } else if (key === "Enter") {
      if (chosen) take(chosen);
      else {
        setOpen(false);
        filter.set(/** @type {HTMLInputElement} */ (event.currentTarget).value);
      }
    }
  };

  return [
    h(
      "div",
      { class: cx("filter-box", offered.length > 0 && "filter-box--open") },
      h(
        "label",
        { class: "filter" },
        h("span", { class: "filter__prompt", "aria-hidden": "true" }, "/"),
        h("input", {
          class: "filter__input",
          type: "search",
          role: "combobox",
          value: filter.typed,
          placeholder,
          "aria-label": label,
          "aria-autocomplete": "list",
          "aria-expanded": String(offered.length > 0),
          "aria-controls": listId,
          "aria-activedescendant": chosen ? optionId(active) : undefined,
          "aria-invalid": unknown.length ? "true" : undefined,
          "aria-describedby": unknown.length ? saidId : undefined,
          autocomplete: "off",
          autocapitalize: "off",
          spellcheck: false,
          maxLength: 400,
          "data-filter": "",
          onFocus: () => setOpen(true),
          onBlur: () => {
            setOpen(false);
            setActive(-1);
          },
          onInput: (/** @type {InputEvent} */ event) => {
            filter.typed.value = /** @type {HTMLInputElement} */ (event.currentTarget).value;
            setOpen(true);
            setActive(-1);
          },
          onKeyDown,
        }),
      ),
      h(
        "ul",
        {
          class: "filter__list",
          id: listId,
          role: "listbox",
          "aria-label": "Goes on with",
          hidden: !offered.length,
        },
        offered.map((one, at) =>
          h(
            "li",
            {
              key: one.label,
              class: "filter__item",
              id: optionId(at),
              role: "option",
              "aria-selected": String(at === active),
              // Taken with the input still in focus
              onMouseDown: (/** @type {MouseEvent} */ event) => event.preventDefault(),
              onClick: () => take(one),
            },
            h("span", null, one.label),
            one.hint ? h("span", { class: "filter__hint" }, one.hint) : null,
          ),
        ),
      ),
    ),
    h("p", { class: "filter__unknown", id: saidId, role: "status" }, unknown.join(". ")),
  ];
}

/**
 * What is over a list a query filters: the buttons of what is often asked
 * of it (see Presets), where it has some, the input of its filter, and at
 * the end what is said of how many it lists
 * @param {Parameters<typeof FilterInput>[0] & { presets?: { items: readonly Preset[], known: readonly string[], label: string }, listed: string | null }} props
 */
export const FilterBar = ({ presets, listed, ...input }) =>
  h(
    "div",
    { class: "toolbar" },
    presets ? h(Presets, { ...presets, filter: input.filter }) : null,
    h(FilterInput, input),
    h("div", { class: "toolbar__end" }, h("span", { class: "log-status", role: "status" }, listed)),
  );
