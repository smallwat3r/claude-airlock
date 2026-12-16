// Where the sessions reached, of the machine or of one project: every
// place their captures saw, with what was done there in all, filtered by
// a query (project:api port:443 proto:https is:failed and words of the
// host) and read a page at a time. Each place leads to the sessions that
// reached it. Above them, what each project carried to each host, as a
// flow from the one to the other (see components/flow.js), of the places
// the filter takes: a click on a project or a host filters by it. What
// each session reached is read once it is over, in the background: the
// list asks again while some are not read yet.

import { h } from "preact";
import { useEffect, useState } from "preact/hooks";
import { api, MOST_NAMES, MOST_TEXTS } from "../api.js";
import * as fmt from "../format.js";
import { useAnswer, useTitle } from "../hooks.js";
import { link } from "../router.js";
import * as store from "../store.js";
import { FlowChart } from "../components/flow.js";
import { listCount, pagedTable } from "../components/paged.js";
import { wrongRow } from "../components/table.js";
import { FilterInput, parseQuery, Presets, useFilter } from "../components/search.js";
import { Sparkline, TrafficSaid } from "../components/traffic.js";
import { Facts, Loading, PageHeader, Scanner, Stats, Tag } from "../components/ui.js";
import { NotFound } from "./locked.js";
import { Ago, Failed, FailedCount, placeGravity } from "./parts.js";
import { ProjectHeader } from "./projects.js";

/** @import { Query } from "../api.js" */
/** @import { FlowNode, FlowPicking } from "../components/flow.js" */
/** @import { Filter } from "../components/search.js" */
/** @import { Column } from "../components/table.js" */
/** @import { Place, PlacesPage, PlacesSessions } from "../types" */

const TYPING_MS = 220;
// How many times a query is read again while some captures are still
// being read
const PENDING_TRIES = 60;
const KEYS = ["project", "port", "proto", "is"];

const PRESETS = [
  { label: "all", query: "" },
  { label: "failed", query: "is:failed" },
  { label: "denied", query: "is:denied" },
  { label: "flagged", query: "is:flagged" },
  { label: "inbound", query: "is:inbound" },
];

// The most projects a place's cell names, the others counted after them,
// and the most its title names
const MOST_PROJECTS_NAMED = 3;
const MOST_PROJECTS_TITLED = 40;

/**
 * What the API is asked for a query, see PlaceQuery of queries.py
 * @param {string} text
 * @returns {Query}
 */
function askOf(text) {
  const { terms, against, free } = parseQuery(text, KEYS);
  /** @param {readonly string[] | undefined} list */
  const names = (list) => (list ?? []).slice(0, MOST_NAMES);
  return {
    project: names(terms.project),
    not_project: names(against.project),
    port: names(terms.port),
    not_port: names(against.port),
    protocol: names(terms.proto),
    not_protocol: names(against.proto),
    is: names(terms.is),
    not_is: names(against.is),
    q: free.slice(0, MOST_TEXTS),
  };
}

/**
 * The projects of a place: the first few by name, how many others after
 * them, and all of them, or the first MOST_PROJECTS_TITLED, in its title
 * @param {{ projects: Place["projects"] }} props
 */
function ProjectsCell({ projects }) {
  const names = projects.map((each) => each.name);
  const others = names.length - MOST_PROJECTS_NAMED;
  const untitled = names.length - MOST_PROJECTS_TITLED;
  const title =
    names.slice(0, MOST_PROJECTS_TITLED).join(", ") +
    (untitled > 0 ? `, and ${fmt.count(untitled)} more` : "");
  return h(
    "span",
    { class: "cell-line", title },
    h("span", { class: "cell-name" }, names.slice(0, MOST_PROJECTS_NAMED).join(", ")),
    others > 0
      ? h(
          "span",
          { class: "cell-more" },
          `+${fmt.count(others)}`,
          h("span", { class: "visually-hidden" }, " more"),
        )
      : null,
  );
}

/** @param {{ place: Place }} props */
function PlaceNotes({ place }) {
  return h(
    "span",
    { class: "tags" },
    place.refused ? h(Tag, { tone: "critical" }, `${fmt.count(place.refused)} refused`) : null,
    place.unanswered
      ? h(Tag, { tone: "critical" }, `${fmt.count(place.unanswered)} no answer`)
      : null,
    place.denied ? h(Tag, { tone: "critical" }, `${fmt.count(place.denied)} denied`) : null,
    place.flagged ? h(Tag, { tone: "serious" }, "flagged") : null,
    place.inbound ? h(Tag, null, "inbound") : null,
  );
}

/**
 * A host as a query word: its own, quoted where it has to be
 * @param {string} host
 */
const asWord = (host) => (/^[^\s",]+$/.test(host) ? host : `"${host.replace(/"/g, "")}"`);

/**
 * The sessions that reached a place, of one project or of all
 * @param {string} slug
 * @param {Place} one
 */
const sessionsOf = (slug, one) =>
  link.runs(
    [slug ? `project:${slug}` : "", `reached:${asWord(one.host)}`].filter(Boolean).join(" "),
  );

/**
 * All a place holds, as its row opens: its host whole, when it was first
 * and last reached, the sessions that reached it, the latest of them,
 * and every project of theirs, of all projects, each a link
 * @param {{ one: Place, slug: string }} props
 */
function PlaceDetail({ one, slug }) {
  const notes = one.refused || one.unanswered || one.denied || one.flagged || one.inbound;
  return h(Facts, {
    rows: [
      ["host", one.named ? one.host : `${one.host}, an address no name was seen for`],
      ["by", `${one.protocol}${one.port === null ? "" : `, port ${one.port}`}`],
      ["seen", `${fmt.fullTime(one.first)} to ${fmt.fullTime(one.last)}`],
      [
        "sessions",
        [
          h("a", { href: sessionsOf(slug, one) }, fmt.plural(one.sessions, "session")),
          one.latest_session
            ? [", ", h("a", { href: link.run(one.latest_session) }, "the latest")]
            : null,
        ],
      ],
      slug
        ? null
        : [
            "projects",
            one.projects.map((each, at) => [
              at ? ", " : null,
              h("a", { href: link.project(each.slug) }, each.name),
            ]),
          ],
      [
        "traffic",
        `${fmt.plural(one.connections, "connection")}, ${fmt.bytes(one.bytes_out)} sent, ${fmt.bytes(one.bytes_in)} received`,
      ],
      one.traffic ? ["over time", h(TrafficSaid, { traffic: one.traffic })] : null,
      notes ? ["notes", h(PlaceNotes, { place: one })] : null,
    ],
  });
}

/**
 * The columns of the places, those of one project without theirs
 * @param {string} slug
 * @returns {Column<Place>[]}
 */
function placeColumns(slug) {
  /** @type {(Column<Place> | null)[]} */
  const columns = [
    {
      id: "host",
      label: "host",
      text: true,
      data: true,
      className: "cell-title",
      cell: (one) =>
        h(
          "span",
          { class: "cell-line" },
          h("span", { class: "cell-name", title: one.host }, one.host),
          one.named ? null : h(Tag, { title: "No name was seen for it" }, "address"),
        ),
    },
    { id: "port", label: "port", numeric: true, cell: (one) => one.port ?? fmt.NONE },
    { id: "protocol", label: "proto", text: true, data: true, cell: (one) => one.protocol },
    {
      id: "sessions",
      label: "sessions",
      numeric: true,
      cell: (one) =>
        h(
          "a",
          {
            href: sessionsOf(slug, one),
            title: "The sessions that reached it",
            "aria-label": `${fmt.plural(one.sessions, "session")} that reached ${one.host}`,
          },
          fmt.count(one.sessions),
        ),
    },
    slug
      ? null
      : {
          id: "projects",
          label: "projects",
          text: true,
          className: "cell-projects",
          cell: (one) => h(ProjectsCell, { projects: one.projects }),
        },
    { id: "connections", label: "conns", numeric: true, cell: (one) => fmt.count(one.connections) },
    {
      id: "failed",
      label: "fail",
      numeric: true,
      cell: (one) => h(FailedCount, { value: one.refused + one.unanswered }),
    },
    {
      id: "denied",
      label: "denied",
      numeric: true,
      cell: (one) => h(FailedCount, { value: one.denied }),
    },
    { id: "bytes_out", label: "sent", numeric: true, cell: (one) => fmt.bytes(one.bytes_out) },
    { id: "bytes_in", label: "recv", numeric: true, cell: (one) => fmt.bytes(one.bytes_in) },
    {
      id: "over",
      label: "over time",
      sortable: false,
      className: "col-spark",
      cell: (one) => h(Sparkline, { traffic: one.traffic }),
    },
    { id: "notes", label: "notes", sortable: false, cell: (one) => h(PlaceNotes, { place: one }) },
    { id: "last", label: "last", cell: (one) => h(Ago, { epoch: one.last }) },
  ];
  return columns.filter((column) => column !== null);
}

/**
 * What is said of the sessions the places are of: those read, and those
 * that tell nothing yet or at all
 * @param {PlacesSessions} sessions
 */
function sessionsSaid(sessions) {
  const parts = [`of ${fmt.plural(sessions.read, "session")} whose capture was read`];
  if (sessions.pending)
    parts.push(`${fmt.count(sessions.pending)} still being read, the list fills in`);
  if (sessions.running)
    parts.push(`${fmt.count(sessions.running)} running, whose capture is read once over`);
  if (sessions.not_recorded) parts.push(`${fmt.count(sessions.not_recorded)} not recorded`);
  if (sessions.not_kept)
    parts.push(`${fmt.count(sessions.not_kept)} whose capture is no longer kept`);
  if (sessions.not_read)
    parts.push(`${fmt.count(sessions.not_read)} whose capture was too large to read`);
  if (sessions.left_out) parts.push(`${fmt.count(sessions.left_out)} older left out`);
  if (sessions.places_left_out) {
    parts.push(`${fmt.count(sessions.places_left_out)} places past what is kept of a session`);
  }
  return parts.join(", ");
}

const FIGURES = ["places", "connections", "failed", "denied", "sent"];
const FIGURES_LABEL = "Where the sessions reached";

/**
 * What the places come to. Before the first answer, and while what is
 * read so far holds no place, each is being read rather than 0.
 * @param {{ answer: PlacesPage | null, reading: boolean }} props
 */
function PlaceFigures({ answer, reading }) {
  if (!answer || (reading && !answer.total)) {
    return h(Stats, {
      items: FIGURES.map((label) => ({ label, reading: true })),
      label: FIGURES_LABEL,
    });
  }
  const totals = answer.totals;
  const failed = totals.refused + totals.unanswered;
  return h(Stats, {
    label: FIGURES_LABEL,
    items: [
      {
        label: "places",
        value: fmt.count(answer.total),
        detail: answer.total !== answer.all ? `of ${fmt.count(answer.all)}` : null,
      },
      { label: "connections", value: fmt.count(totals.connections) },
      {
        label: "failed",
        value: fmt.count(failed),
        detail: failed
          ? `${fmt.count(totals.refused)} refused, ${fmt.count(totals.unanswered)} no answer`
          : null,
        tone: failed ? "critical" : null,
      },
      { label: "denied", value: fmt.count(totals.denied), tone: totals.denied ? "critical" : null },
      {
        label: "sent",
        value: fmt.bytes(totals.bytes_out),
        detail: `${fmt.bytes(totals.bytes_in)} recv`,
      },
    ],
  });
}

/** @param {Place} one */
const placeKey = (one) =>
  `${one.protocol} ${one.named ? "name" : "address"} ${one.host} ${one.port}`;

/**
 * A query with a word in it, or without it where it holds it already,
 * the others as typed
 * @param {string} text
 * @param {string} word
 */
export function toggledWord(text, word) {
  const words = text.split(/\s+/).filter(Boolean);
  const lower = word.toLowerCase();
  const held = words.some((one) => one.toLowerCase() === lower);
  return (held ? words.filter((one) => one.toLowerCase() !== lower) : [...words, word]).join(" ");
}

/**
 * The word of the filter a node of the flows picks: its project by its
 * slug, its host as a word of the hosts
 * @param {FlowNode} node
 */
const wordOf = (node) =>
  node.of && "slug" in node.of ? `project:${node.of.slug}` : asWord(node.of?.host ?? "");

/**
 * What a click on a node of the flows does: lists the places of its
 * project or of its host alone, or lets go of that again. Of the page of
 * a project, its hosts alone.
 * @param {Filter} filter
 * @param {string} slug
 * @returns {FlowPicking}
 */
function flowPicking(filter, slug) {
  /** @param {FlowNode} node */
  const picked = (node) => {
    const { terms, free } = parseQuery(filter.text, KEYS);
    if (node.of && "slug" in node.of) return (terms.project ?? []).includes(node.of.slug);
    return free.includes((node.of?.host ?? "").toLowerCase());
  };
  return {
    can: (node) => node.side === "host" || !slug,
    picked,
    title: (node) =>
      picked(node) ? "a click again lets go of it" : "a click lists its places alone",
    onPick: (node) => filter.set(toggledWord(filter.typed.value, wordOf(node))),
  };
}

/** @param {Place} one */
const placeClass = (one) => wrongRow(placeGravity(one));

/**
 * The places, of the machine, or of a project by its slug
 * @param {{ slug: string, q: string }} props
 */
function Places({ slug, q }) {
  const filter = useFilter(q, { delay: TYPING_MS });
  const [said, setSaid] = useState(
    /** @type {{ answer: PlacesPage, reading: boolean } | null} */ (null),
  );
  const answer = said?.answer ?? null;
  const reading = said?.reading ?? false;

  return [
    h("div", { class: "stats-slot" }, h(PlaceFigures, { answer, reading })),
    h(
      "div",
      { class: "toolbar" },
      h(Presets, { items: PRESETS, filter, known: KEYS, label: "Show places" }),
      h(FilterInput, {
        filter,
        placeholder: `${slug ? "" : "project:api "}port:443 proto:https is:failed -is:inbound words of the host`,
        label:
          "Filter the places: project:, port:, proto:, is:failed, denied, flagged or inbound, a minus for the opposite, and words of the host",
      }),
      h(
        "div",
        { class: "toolbar__end" },
        h(
          "span",
          { class: "log-status", role: "status" },
          said && !(reading && !said.answer.total)
            ? listCount(said.answer.total, said.answer.all, "place")
            : null,
        ),
      ),
    ),
    h(
      "p",
      { class: "list-note", role: "status" },
      answer ? sessionsSaid(answer.sessions) : null,
      reading && answer
        ? h(Scanner, {
            done: answer.sessions.read,
            of: answer.sessions.read + answer.sessions.pending,
          })
        : null,
    ),
    answer?.flows.links.length
      ? h(FlowChart, {
          flows: answer.flows,
          title: slug ? "hosts reached" : "projects to hosts",
          picking: flowPicking(filter, slug),
        })
      : null,
    pagedTable({
      read: api.network,
      ask: { ...askOf(filter.text), slug },
      rowsOf: (page) => page.places,
      rowKey: placeKey,
      caption: "Where the sessions reached",
      sortBy: "last",
      rowClass: placeClass,
      columns: placeColumns(slug),
      detail: (one) => h(PlaceDetail, { one, slug }),
      empty: filter.text.trim() ? "no place matches" : "no place reached yet",
      pending: {
        count: (page) => page.sessions.pending,
        tries: PENDING_TRIES,
        label: "reading the captures",
      },
      onAnswer: (page, still) => setSaid({ answer: page, reading: still }),
    }),
  ];
}

/** @param {{ q: string }} props */
export function Network({ q }) {
  useTitle("network");
  return [
    h(PageHeader, {
      crumbs: [
        ["airlock", link.overview()],
        ["network", null],
      ],
      title: "network",
      meta: "every place the sessions of this machine reached, as their captures saw",
    }),
    h(Places, { slug: "", q }),
  ];
}

/**
 * The network of a project, under its header: the project as the list of
 * them says it, which is all the header shows. The route of the project
 * adds up what its conversations come to, reading each of them once.
 * @param {{ project: string, q: string }} props
 */
export function ProjectNetwork({ project: slug, q }) {
  const { answer, problem, reload } = useAnswer((signal) => api.projects(signal), []);
  const projects = answer?.projects ?? null;
  const project = projects?.find((one) => one.slug === slug) ?? null;
  useTitle(project ? `${project.name} network` : "network");
  useEffect(() => {
    if (projects) store.nameProjects(projects);
  }, [projects]);

  if (!projects) {
    return problem
      ? h(Failed, { problem, retry: reload })
      : h(Loading, { label: "reading the project" });
  }
  if (!project) {
    return h(NotFound, {
      what: "project",
      hint: "it may be of another state directory",
      back: ["all projects", link.projects()],
    });
  }
  return [h(ProjectHeader, { project, current: "network" }), h(Places, { slug, q })];
}
