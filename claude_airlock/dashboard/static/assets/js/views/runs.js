// Every recorded session, the latest first, filtered by a query
// (status:running net:open project:api reached:pypi.org and words) kept
// in the page's link. The filter and the sort are the server's, over all
// of them, and the list comes a page at a time as it is scrolled.

import { h, replace } from "../dom.js";
import * as fmt from "../format.js";
import { keepQuery, link } from "../router.js";
import { store } from "../store.js";
import { pageHeader } from "../components/ui.js";
import { pagedTable, shownOf } from "../components/paged.js";
import { filterInput, presets } from "../components/search.js";
import { RUN_COLUMNS, RUN_KEYS, runAsk, runRowClass, titled } from "./parts.js";

const PAGE = 100;
const TYPING_MS = 220;
// How often the list is asked for again while what the sessions reached
// is still being read, and how many times
const PENDING_EVERY = 2500;
const PENDING_TRIES = 40;

const PRESETS = [
  { label: "all", query: "" },
  { label: "running", query: "status:running" },
  { label: "ended", query: "status:ended" },
  { label: "cut short", query: "status:cut-short" },
  { label: "net open", query: "net:open" },
];

// What is said under the list of a query that asks where the sessions
// reached: those not read yet, and those not looked through
function reachNote(answer) {
  const parts = [];
  if (answer.pending) parts.push(`${fmt.plural(answer.pending, "session")} still being read, the list fills in`);
  if (answer.left_out) parts.push(`the latest ${fmt.count(answer.all - answer.left_out)} looked through for where they reached, ${fmt.count(answer.left_out)} older left out`);
  return parts.join(". ");
}

export function runs(main, params, scope) {
  titled("sessions");
  let text = params.q || "";
  let tries = 0;
  let timer = 0;
  const counts = h("span", { class: "log-status", role: "status" });
  const note = h("p", { class: "list-note", role: "status" });

  const { status, project, title, start, length, network, prompts, calls, failed: fail, cost } = RUN_COLUMNS;
  const list = pagedTable({
    path: "/runs",
    ask: () => runAsk(text),
    rowsOf: (answer) => answer.runs,
    scope,
    page: PAGE,
    endless: true,
    caption: "Sessions",
    sortBy: "start",
    columns: [status, project, title, start, length, network, prompts, calls, fail, cost],
    rowHref: (run) => link.run(run.id),
    rowClass: runRowClass,
    empty: () => (text.trim() ? "no session matches" : "no session recorded yet"),
    onAnswer: (answer, shown) => {
      replace(counts, shownOf(shown, answer.total, answer.all, "session"));
      replace(note, reachNote(answer));
      clearTimeout(timer);
      if (answer.pending && tries < PENDING_TRIES) {
        tries += 1;
        timer = setTimeout(list.reload, PENDING_EVERY);
      }
    },
  });
  scope.add(() => clearTimeout(timer));

  const changed = (value) => {
    text = value;
    tries = 0;
    bar.sync();
    keepQuery(value);
    list.refresh();
  };
  const filter = filterInput({
    value: text,
    placeholder: "status:running net:open project:api reached:pypi.org -status:ended words",
    label: "Filter the sessions: status:, net:, project:, reached:, a minus for the opposite, and words",
    delay: TYPING_MS,
    onChange: changed,
  });
  const bar = presets({ items: PRESETS, input: filter.input, known: RUN_KEYS, label: "Show sessions", onChange: changed });
  scope.add(() => filter.stop());

  replace(
    main,
    pageHeader({ crumbs: [["airlock", link.overview()], ["sessions", null]], title: "sessions", meta: "every session recorded on this machine, the latest first" }),
    h("div", { class: "toolbar" }, bar.element, filter.element, h("div", { class: "toolbar__end" }, counts)),
    note,
    list.element,
  );

  // The running ones change as the stream says, the list is read again
  // when what runs changes
  const runningOf = (payload) => payload.runs.filter((run) => run.status === "running").map((run) => run.id).join(",");
  let running = store.runs ? runningOf(store.runs) : null;
  scope.add(
    store.on("runs", (payload) => {
      const now = runningOf(payload);
      if (running !== null && now !== running) list.reload();
      running = now;
    }),
  );
}
