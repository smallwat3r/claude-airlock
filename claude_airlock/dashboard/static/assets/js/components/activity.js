// The log of what the running sessions do, as the stream tells it, the
// latest first and filtered by a query: of every running session, as the
// overview shows it, or of one, on its own page. A line opens on all the
// lines of its event the stream gave, on a click anywhere on it but its
// link.

import { h } from "preact";
import { useState } from "preact/hooks";
import { cx } from "../dom.js";
import * as fmt from "../format.js";
import { link } from "../router.js";
import * as store from "../store.js";
import { kindOf, Lines } from "./events.js";
import { onRow } from "./table.js";
import { FilterInput, oneOf } from "./filter.js";
import { highlighted, isWrong, parseQuery, useFilter } from "./search.js";
import { Empty, Panel, RowToggle, useOpenRows } from "./ui.js";

/** @import { Activity } from "../store.js" */
/** @import { Syntax } from "./filter.js" */

// The most lines the log shows
const LOG_SHOWN = 120;
/** @type {Syntax} */
const OWN_SYNTAX = {
  who: oneOf(["user", "claude", "agent", "sandbox"]),
  what: { says: "a tool or a record, as bash" },
  is: oneOf(["wrong"], ["failed", "flagged"]),
};
// That of the log of several sessions
/** @type {Syntax} */
const LOG_SYNTAX = { project: { says: "a name" }, ...OWN_SYNTAX };
const LOG_KEYS = Object.keys(LOG_SYNTAX);
// How long typing pauses before the log is filtered
const TYPING_MS = 120;

/**
 * A line of the log: when, where (named: of a log of several sessions,
 * leading to the session), who, what, and its first line, all of its
 * lines under it once open
 * @param {{ item: Activity, names: ReadonlyMap<string, string>, words: readonly string[], named: boolean, open: boolean, onToggle: () => void }} props
 */
function LogLine({ item, names, words, named, open, onToggle }) {
  const event = item.event;
  const where = names.get(item.project) ?? item.project;
  const first = event.lines[0] ?? "";
  const kind = kindOf(event);
  return h(
    "li",
    {
      class: cx(
        "logline",
        `logline--${kind}`,
        event.wrong > 0 && "logline--wrong",
        open && "logline--open",
      ),
      "data-row": "",
      onClick: onRow(onToggle),
    },
    h(RowToggle, { open, onToggle }),
    h(
      "time",
      { class: "logline__time", dateTime: fmt.isoTime(event.t), title: fmt.fullTime(event.t) },
      fmt.time(event.t),
    ),
    named
      ? h(
          "a",
          {
            class: "logline__project",
            href: item.run ? link.run(item.run) : link.project(item.project),
            "aria-label": `${where}, ${item.run ? "its session" : "the project"}, ${event.who} ${event.what} at ${fmt.time(event.t)}`,
          },
          highlighted(where, words),
        )
      : null,
    h("span", { class: cx("logline__who", `ev__who--${event.who}`) }, event.who),
    h("span", { class: cx("logline__what", `kind--${kind}`) }, event.what),
    h(
      "span",
      { class: "logline__text", title: first || undefined },
      event.wrong > 0 ? h("span", { class: "logline__flag" }, "! ") : null,
      highlighted(first, words),
    ),
    open
      ? h(
          "div",
          { class: "logline__detail", "data-detail": "" },
          h(Lines, {
            lines: event.lines,
            alerts: event.alerts,
            wrong: event.wrong,
            words,
            who: event.who,
          }),
          event.more_lines
            ? h(
                "p",
                { class: "ev__more" },
                `+${fmt.plural(event.more_lines, "line")}, in the trace of its conversation`,
              )
            : null,
        )
      : null,
  );
}

// What each line is searched by, in small letters, made once a line: its
// project's name aside, which may be learnt after
/** @type {WeakMap<Activity, string>} */
const hays = new WeakMap();

/** @param {Activity} item */
function hayOf(item) {
  let hay = hays.get(item);
  if (hay === undefined) {
    const event = item.event;
    hay = `${event.who} ${event.what} ${event.lines.join(" ")}`.toLowerCase();
    hays.set(item, hay);
  }
  return hay;
}

/**
 * What a query of the log takes: project:, who:, what:, is:wrong, a minus
 * for the opposite of each, and words each line holds
 * @param {string} text
 * @param {ReadonlyMap<string, string>} names
 */
function logMatcher(text, names) {
  const { terms, against, free } = parseQuery(text, LOG_KEYS);
  /**
   * @param {readonly string[] | undefined} list
   * @param {string} value
   */
  const has = (list, value) => (list ?? []).some((one) => value.includes(one));
  /** @param {Activity} item */
  return (item) => {
    const event = item.event;
    const project = `${names.get(item.project) ?? ""} ${item.project}`.toLowerCase();
    if (terms.project && !has(terms.project, project)) return false;
    if (has(against.project, project)) return false;
    if (terms.who && !terms.who.includes(event.who)) return false;
    if (against.who?.includes(event.who)) return false;
    if (terms.what && !terms.what.includes(event.what)) return false;
    if (against.what?.includes(event.what)) return false;
    if (terms.is?.some(isWrong) && !event.wrong) return false;
    if (against.is?.some(isWrong) && event.wrong) return false;
    if (!free.length) return true;
    const hay = hayOf(item);
    return free.every((word) => project.includes(word) || hay.includes(word));
  };
}

/**
 * of(item): whether a line of the stream is of this log, all of them by
 * default. named: whether each line names its project, as a log of
 * several sessions does. q: the query it opens with, kept in the page's
 * link where kept. label: what the list is read out as. idle(): what the
 * log says, and the hint under it, with nothing to show and no query.
 * @param {{ q?: string, of?: (item: Activity) => boolean, named?: boolean, kept?: boolean, label: string, idle: () => readonly [string, string] }} props
 */
export function ActivityLog({ q = "", of = () => true, named = true, kept = true, label, idle }) {
  const filter = useFilter(q, { delay: TYPING_MS, kept });
  const opened = useOpenRows();
  // The lines as they were when the log was paused, and the number of the
  // last the stream had told of then, none while it runs
  const [paused, setPaused] = useState(
    /** @type {{ lines: readonly Activity[], told: number } | null} */ (null),
  );
  const latest = store.activity.value;
  const names = store.names.value;
  const lines = paused?.lines ?? latest;

  const test = logMatcher(filter.text, names);
  const words = parseQuery(filter.text, LOG_KEYS).free;
  /** @type {Activity[]} */
  const items = [];
  let own = 0;
  let matched = 0;
  for (const item of lines) {
    if (!of(item)) continue;
    own += 1;
    if (!test(item)) continue;
    matched += 1;
    if (items.length < LOG_SHOWN) items.push(item);
  }
  const told = paused?.told ?? 0;
  const waiting = paused ? latest.filter((item) => item.seq > told && of(item)).length : 0;
  const filtered = filter.text.trim() !== "";
  const [idleSaid, idleHint] = filtered ? ["no line matches", null] : idle();

  return h(
    Panel,
    {
      title: "log",
      className: "panel--log",
      actions: [
        h(
          "span",
          { class: "log-status" },
          filtered ? `${fmt.count(matched)}/${fmt.count(own)}` : fmt.count(own),
        ),
        h(
          "button",
          {
            class: "btn btn--sm",
            type: "button",
            "aria-pressed": String(paused !== null),
            onClick: () =>
              setPaused(
                paused
                  ? null
                  : { lines: latest, told: Math.max(0, ...latest.map((item) => item.seq)) },
              ),
          },
          !paused ? "pause" : waiting ? `resume +${fmt.count(waiting)}` : "resume",
        ),
      ],
    },
    h(
      "div",
      { class: "toolbar toolbar--tight" },
      h(FilterInput, {
        filter,
        syntax: named ? LOG_SYNTAX : OWN_SYNTAX,
        placeholder: `${named ? "project:api " : ""}who:claude what:bash is:wrong words`,
        label: "Filter the log",
      }),
    ),
    h(
      "ol",
      {
        class: cx("loglines", !named && "loglines--one"),
        "aria-label": label,
      },
      items.length
        ? items.map((item) => {
            const key = String(item.seq);
            return h(LogLine, {
              key: item.seq,
              item,
              names,
              words,
              named,
              open: opened.open.has(key),
              onToggle: () => opened.toggle(key),
            });
          })
        : h("li", { class: "loglines__empty" }, h(Empty, { text: idleSaid, hint: idleHint })),
    ),
  );
}
