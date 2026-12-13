// Every recorded session, the latest first, filtered by a query
// (status:running net:open project:api reached:pypi.org and words) kept
// in the page's link. The filter and the sort are the server's, over all
// of them, and the list comes a page at a time as it is scrolled.

import { h } from "preact";
import { useState } from "preact/hooks";
import { api } from "../api.js";
import * as fmt from "../format.js";
import { useTitle } from "../hooks.js";
import { link } from "../router.js";
import { pagedTable, shownOf } from "../components/paged.js";
import { FilterInput, Presets, useFilter } from "../components/search.js";
import { PageHeader, Scanner } from "../components/ui.js";
import {
  RUN_COLUMNS,
  RUN_KEYS,
  runAsk,
  RunRowDetail,
  runRowClass,
  useRunReloads,
} from "./parts.js";

/** @import { RunsPage } from "../types" */

const PAGE = 100;
const TYPING_MS = 220;
// How many times a query is read again while what the sessions reached
// is still being read
const PENDING_TRIES = 40;

const PRESETS = [
  { label: "all", query: "" },
  { label: "running", query: "status:running" },
  { label: "ended", query: "status:ended" },
  { label: "cut short", query: "status:cut-short" },
  { label: "net open", query: "net:open" },
  { label: "last day", query: "since:1d" },
];

/**
 * What is said under the list of a query that asks where the sessions
 * reached: those not read yet, and those not looked through
 * @param {RunsPage} answer
 */
function reachNote(answer) {
  const parts = [];
  if (answer.pending)
    parts.push(`${fmt.plural(answer.pending, "session")} still being read, the list fills in`);
  if (answer.left_out) {
    parts.push(
      `the latest ${fmt.count(answer.all - answer.left_out)} looked through for where they reached, ${fmt.count(answer.left_out)} older left out`,
    );
  }
  return parts.join(". ");
}

/** @param {{ q: string }} props */
export function Runs({ q }) {
  useTitle("sessions");
  const filter = useFilter(q, { delay: TYPING_MS });
  const [said, setSaid] = useState(
    /** @type {{ answer: RunsPage, shown: number, reading: boolean } | null} */ (null),
  );
  // The running ones change as the stream says, the list is read again
  // when what runs changes
  const reloads = useRunReloads();
  const filtered = filter.text.trim() !== "";
  const { status, project, title, start, length, network, prompts, calls, failed, agents, cost } =
    RUN_COLUMNS;

  return [
    h(PageHeader, {
      crumbs: [
        ["airlock", link.overview()],
        ["sessions", null],
      ],
      title: "sessions",
      meta: "every session recorded on this machine, the latest first",
    }),
    h(
      "div",
      { class: "toolbar" },
      h(Presets, { items: PRESETS, filter, known: RUN_KEYS, label: "Show sessions" }),
      h(FilterInput, {
        filter,
        placeholder:
          "status:running net:open project:api reached:pypi.org since:1d -status:ended words",
        label:
          "Filter the sessions: status:, net:, project:, reached:, since: for those that ran since a time, a minus for the opposite, and words",
      }),
      h(
        "div",
        { class: "toolbar__end" },
        h(
          "span",
          { class: "log-status", role: "status" },
          said && !(said.reading && !said.answer.total)
            ? shownOf(said.shown, said.answer.total, said.answer.all, "session")
            : null,
        ),
      ),
    ),
    h(
      "p",
      { class: "list-note", role: "status" },
      said ? reachNote(said.answer) : null,
      said?.reading ? h(Scanner, null) : null,
    ),
    pagedTable({
      read: api.runs,
      ask: runAsk(filter.text),
      rowsOf: (answer) => answer.runs,
      rowKey: (run) => run.id,
      page: PAGE,
      endless: true,
      reloads,
      caption: "Sessions",
      sortBy: "start",
      columns: [
        status,
        project,
        title,
        start,
        length,
        network,
        prompts,
        calls,
        failed,
        agents,
        cost,
      ],
      rowHref: (run) => link.run(run.id),
      rowClass: runRowClass,
      detail: (run) => h(RunRowDetail, { run }),
      empty: filtered ? "no session matches" : "no session recorded yet",
      pending: {
        count: (answer) => answer.pending,
        tries: PENDING_TRIES,
        label: "reading where the sessions reached",
      },
      onAnswer: (answer, shown, reading) => setSaid({ answer, shown, reading }),
    }),
  ];
}
