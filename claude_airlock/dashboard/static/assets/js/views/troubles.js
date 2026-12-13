// What went wrong in a conversation, first in its overview: each failed
// call, refused connection, failed hook, error of the API and what else
// was flagged, those alike once with how many there were, read apart from
// its trace (see troubles.py). Each says what it was and the line that
// says what went wrong, and leads to its latest event among those around
// it, and to what is tied to it.

import { h } from "preact";
import { useState } from "preact/hooks";
import { api } from "../api.js";
import { cx } from "../dom.js";
import * as fmt from "../format.js";
import { useAnswer } from "../hooks.js";
import { link } from "../router.js";
import { followQuery, linkValue, nearQuery } from "../components/events.js";
import { wrongRow } from "../components/table.js";
import { Empty, Loading, ShowAll } from "../components/ui.js";
import { Failed } from "./parts.js";

/** @import { TraceRead, Trouble } from "../types" */

// What each kind of trouble is called, before what it was
/** @type {Record<Trouble["kind"], string>} */
const KIND_SAID = {
  call: "call",
  network: "network",
  hook: "hook",
  api: "api",
  other: "flagged",
};

// The filter of all that went wrong, in the events
const ALL_WRONG = "is:wrong";

/**
 * How gravely a trouble went wrong: all but what was flagged and no more
 * stopped something
 * @param {Trouble} one
 */
export const troubleGravity = (one) => (one.kind === "other" ? "serious" : "critical");

/**
 * One trouble: how many times, of what kind, what it was, leading to its
 * latest event among those around it, when that was, the line that says
 * what went wrong, and the way to what is tied to it
 * @param {{ one: Trouble, slug: string, id: string }} props
 */
function TroubleRow({ one, slug, id }) {
  const value = linkValue(one.link);
  const near = nearQuery(one.i);
  return h(
    "li",
    { class: cx("trouble", wrongRow(troubleGravity(one))), "data-row": "" },
    h(
      "div",
      { class: "trouble__head" },
      h(
        "span",
        { class: "trouble__kind" },
        KIND_SAID[one.kind],
        one.who === "agent" ? h("span", { class: "text-quiet" }, " of a subagent") : null,
      ),
      h(
        "a",
        {
          class: "link trouble__what",
          href: link.conversation(slug, id, near, "events"),
          title: `${one.count > 1 ? "The latest, a" : "A"}mong the events around it: ${near}`,
        },
        one.head || one.what,
      ),
      one.count > 1
        ? h(
            "span",
            { class: "trouble__count", title: "How many times it went wrong so" },
            `×${fmt.count(one.count)}`,
          )
        : null,
      h(
        "time",
        { class: "trouble__time", dateTime: fmt.isoTime(one.t), title: fmt.fullTime(one.t) },
        fmt.time(one.t),
      ),
      value
        ? h(
            "a",
            {
              class: cx("link", "trouble__follow", fmt.agentTint(value)),
              href: link.conversation(slug, id, followQuery(value), "events"),
              title: `What is tied to it, in the events: ${followQuery(value)}`,
            },
            value,
          )
        : null,
    ),
    one.cause ? h("p", { class: "trouble__cause" }, one.cause) : null,
  );
}

/**
 * What went wrong in a conversation, read apart and again as its trace
 * is: the first so many troubles, then all on a click, and the way to
 * every event that went wrong
 * @param {{ slug: string, id: string, trace: TraceRead, first: number }} props
 */
export function TroublesBox({ slug, id, trace, first }) {
  const reading = useAnswer((signal) => api.troubles(slug, id, signal), [slug, id, trace.made]);
  const [all, setAll] = useState(false);
  const { answer, problem, reload } = reading;
  if (!answer) {
    return problem
      ? h(Failed, { problem, retry: reload })
      : h(Loading, { label: "reading what went wrong" });
  }
  const { troubles, more } = answer;
  if (!troubles.length) return h(Empty, { text: "nothing went wrong" });
  const cut = troubles.length > first;
  const shown = cut && !all ? troubles.slice(0, first) : troubles;
  return h(
    "div",
    { class: "troubles" },
    h(
      "ol",
      { class: "troubles__list", "aria-label": "What went wrong" },
      shown.map((one) => h(TroubleRow, { key: `${one.i}`, one, slug, id })),
    ),
    h(
      "div",
      { class: "troubles__end" },
      cut
        ? h(ShowAll, {
            all,
            first,
            total: troubles.length,
            onToggle: () => setAll(!all),
          })
        : null,
      h(
        "a",
        {
          class: "link",
          href: link.conversation(slug, id, ALL_WRONG, "events"),
          title: `Every event that went wrong: ${ALL_WRONG}`,
        },
        more
          ? `${fmt.plural(more, "event")} more, all in the events`
          : trace.tally.wrong > 1
            ? `all ${fmt.plural(trace.tally.wrong, "event")} in the events`
            : "in the events",
      ),
    ),
  );
}
