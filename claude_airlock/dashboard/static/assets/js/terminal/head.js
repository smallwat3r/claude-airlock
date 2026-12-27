// The bar at the top of the page of a terminal: whose it is, how the page
// is connected to it, and how large it is.

import { h } from "preact";
import { cx } from "../dom.js";
import { Brand } from "../components/ui.js";
import { runName } from "../views/parts.js";

/** @import { Run, TerminalState } from "../types" */
/** @import { Tone } from "../components/ui.js" */

// What is said of each state, with the tone and the glyph of its mark
/** @type {Record<TerminalState["name"], { tone: Tone, glyph: string, word: string }>} */
export const STATES = {
  connecting: { tone: "neutral", glyph: "○", word: "connecting" },
  shown: { tone: "good", glyph: "●", word: "live" },
  lost: { tone: "warning", glyph: "○", word: "reconnecting" },
  over: { tone: "neutral", glyph: "■", word: "over" },
  refused: { tone: "critical", glyph: "×", word: "not shown" },
};

/** @param {{ state: TerminalState }} props */
function StateMark({ state }) {
  const { tone, glyph, word } = STATES[state.name];
  const live = state.name === "shown";
  return h(
    "span",
    { class: cx("st", `st--${tone}`, live && "st--live"), role: "status" },
    h("span", { class: "st__glyph", "aria-hidden": "true" }, glyph),
    h("span", { class: cx("st__word", live && "tty__live") }, word),
  );
}

/**
 * @param {{ run: Run | null, state: TerminalState, size?: [number, number] | null, fitted?: boolean, onFit?: () => void }} props
 */
export function Head({ run, state, size = null, fitted = false, onFit }) {
  return h(
    "header",
    { class: "topbar" },
    h(Brand, { href: "/#/" }),
    h(
      "div",
      { class: "tty__name" },
      run
        ? h(
            "nav",
            { class: "crumbs", "aria-label": "Breadcrumb" },
            h("a", { href: `/#/runs/${encodeURIComponent(run.id)}` }, run.project.name),
          )
        : null,
      h("h1", { class: "tty__title" }, run ? runName(run) : "terminal"),
    ),
    h(
      "div",
      { class: "tty__told" },
      h(StateMark, { state }),
      size
        ? h("span", { class: "tty__size", title: "its columns and rows" }, size.join("×"))
        : null,
      h(
        "button",
        {
          type: "button",
          class: "btn",
          "aria-pressed": String(fitted),
          disabled: state.name !== "shown",
          title: "make the session's window the size of this screen, at your other terminals too",
          onClick: onFit,
        },
        "fit",
      ),
    ),
  );
}
