// What went wrong in a conversation, first in its overview: each failed
// call, refused connection, failed hook, error of the API and what else
// was flagged, those alike once with how many there were, read apart from
// its trace (see troubles.py). Each says what it was and the line that
// says what went wrong, and leads to its latest event among those around
// it, and to what is tied to it.

import { h } from "preact";
import { api } from "../api.js";
import { cx } from "../dom.js";
import * as fmt from "../format.js";
import { EVENT_QUERY, followQuery, nearQuery } from "../filters.js";
import { linkValue } from "../components/events.js";
import { wrongRow } from "../components/table.js";
import { Empty, useFirst } from "../components/ui.js";
import { EventsLink, PartPending, useTracePart } from "./parts.js";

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

/**
 * How gravely a trouble went wrong: all but what was flagged and no more
 * stopped something
 * @param {Trouble} one
 */
const troubleGravity = (one) => (one.kind === "other" ? "serious" : "critical");

/**
 * One trouble: how many times, of what kind, what it was, leading to its
 * latest event among those around it, when that was, the line that says
 * what went wrong, and the way to what is tied to it
 * @param {{ one: Trouble, slug: string, id: string }} props
 */
function TroubleRow({ one, slug, id }) {
  const value = linkValue(one.link);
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
        EventsLink,
        {
          slug,
          id,
          q: nearQuery(one.i),
          title: one.count > 1 ? "The latest, among those around it" : "It, among those around it",
          className: "trouble__what",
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
            EventsLink,
            {
              slug,
              id,
              q: followQuery(value),
              title: "What is tied to it",
              className: cx("trouble__follow", fmt.agentTint(value)),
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
export function TroublesSection({ slug, id, trace, first }) {
  const reading = useTracePart(api.troubles, slug, id, trace);
  const { most, more: showAll } = useFirst(reading.answer?.troubles.length ?? 0, first);
  if (!reading.answer) return h(PartPending, { reading, label: "reading what went wrong" });
  const { troubles, more } = reading.answer;
  if (!troubles.length) return h(Empty, { text: "nothing went wrong" });
  return h(
    "div",
    { class: "troubles" },
    h(
      "ol",
      { class: "troubles__list", "aria-label": "What went wrong" },
      troubles.slice(0, most).map((one) => h(TroubleRow, { key: `${one.i}`, one, slug, id })),
    ),
    h(
      "div",
      { class: "troubles__end" },
      showAll,
      h(
        EventsLink,
        { slug, id, q: EVENT_QUERY.wrong, title: "Every event that went wrong" },
        more
          ? `${fmt.plural(more, "event")} more, all in the events`
          : trace.tally.wrong > 1
            ? `all ${fmt.plural(trace.tally.wrong, "event")} in the events`
            : "in the events",
      ),
    ),
  );
}
