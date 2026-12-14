// What went wrong in a conversation, first in its overview: what --trace
// flagged in it, each with how many and leading to its events, then each
// failed call, refused connection, failed hook, error of the API and what
// else was flagged, those alike once with how many there were, read apart
// from its trace (see troubles.py). Each says what it was and the line
// that says what went wrong, and leads to its latest event among those
// around it, and to what is tied to it.

import { h } from "preact";
import { api } from "../../api.js";
import { cx } from "../../dom.js";
import * as fmt from "../../format.js";
import { EVENT_QUERY, followQuery, nearQuery } from "../../filters.js";
import { linkValue } from "../../components/events.js";
import { wrongRow } from "../../components/table.js";
import { Empty, useFirst } from "../../components/ui.js";
import { EventsLink, PartPending, useTracePart } from "../parts.js";

/** @import { TraceFlagged, TraceRead, Trouble } from "../../types" */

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
 * What --trace flags of one kind: its count among the trace's, what one
 * and many of it are said as, and the events that find it by what the
 * line of each says (see EVENT_QUERY)
 * @typedef {{ key: keyof TraceFlagged, one: string, many: string, query: string }} Flag
 */

/** @type {readonly Flag[]} */
const FLAGS = Object.freeze([
  {
    key: "injection",
    one: "read that looks like planted instructions",
    many: "reads that look like planted instructions",
    query: EVENT_QUERY.planted,
  },
  {
    key: "outside_sandbox",
    one: "call acted outside the sandbox, through Anthropic",
    many: "calls acted outside the sandbox, through Anthropic",
    query: EVENT_QUERY.outsideSandbox,
  },
  {
    key: "secrets",
    one: "call of Claude's file tools on a file of secrets",
    many: "calls of Claude's file tools on files of secrets",
    query: EVENT_QUERY.secrets,
  },
  {
    key: "removed",
    one: "entry taken out of the transcript after the launcher copied it",
    many: "entries taken out of the transcript after the launcher copied it",
    query: EVENT_QUERY.removed,
  },
  {
    key: "put_in",
    one: "entry put in the transcript after the launcher copied it",
    many: "entries put in the transcript after the launcher copied it",
    query: EVENT_QUERY.putIn,
  },
]);

// How gravely what was flagged went wrong: nothing it stopped
const FLAGGED_GRAVITY = "serious";

/**
 * How gravely a trouble went wrong: all but what was flagged and no more
 * stopped something, a read that looks like planted instructions not
 * @param {Trouble} one
 */
const troubleGravity = (one) => (one.flagged ? FLAGGED_GRAVITY : "critical");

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
 * What was flagged of one kind, with how many, leading to its events
 * @param {{ flag: Flag, count: number, slug: string, id: string }} props
 */
function FlaggedRow({ flag, count, slug, id }) {
  return h(
    "li",
    { class: cx("trouble", wrongRow(FLAGGED_GRAVITY)), "data-row": "" },
    h(
      "div",
      { class: "trouble__head" },
      h("span", { class: "trouble__kind" }, KIND_SAID.other),
      h(
        EventsLink,
        { slug, id, q: flag.query, title: "Its events", className: "trouble__what" },
        fmt.plural(count, flag.one, flag.many),
      ),
    ),
  );
}

/**
 * What went wrong in a conversation, read apart and again as its trace
 * is: what was flagged first, then the first so many troubles, all on a
 * click, and the way to every event that went wrong
 * @param {{ slug: string, id: string, trace: TraceRead, first: number }} props
 */
export function TroublesSection({ slug, id, trace, first }) {
  const reading = useTracePart(api.troubles, slug, id, trace);
  const { from, most, more: showAll } = useFirst(reading.answer?.troubles.length ?? 0, first);
  if (!reading.answer) return h(PartPending, { reading, label: "reading what went wrong" });
  const { troubles, more } = reading.answer;
  if (!troubles.length) return h(Empty, { text: "nothing went wrong" });
  return h(
    "div",
    { class: "troubles" },
    h(
      "ol",
      { class: "troubles__list", "aria-label": "What went wrong" },
      FLAGS.filter((flag) => trace.flagged[flag.key] > 0).map((flag) =>
        h(FlaggedRow, { key: flag.key, flag, count: trace.flagged[flag.key], slug, id }),
      ),
      troubles
        .slice(from, from + most)
        .map((one) => h(TroubleRow, { key: `${one.i}`, one, slug, id })),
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
