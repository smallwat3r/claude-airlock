// What a conversation's sandbox reached past the work it was given, as a
// list of what was looked for: the files of secrets its processes opened
// and those Claude's own tools were used on, each door out of the
// sandbox, where it listened, by address, and the calls that acted
// outside it. Each says what it looks for, and what came of it: plainly
// that nothing did, or how much, in the colour of its gravity, with the
// events it is of, and what it names, its first few then a page at a
// time.

import { h } from "preact";
import { cx } from "../../dom.js";
import { EVENT_QUERY, whatQuery } from "../../filters.js";
import * as fmt from "../../format.js";
import { wrongRow } from "../../components/table.js";
import { Tag, useFirst } from "../../components/ui.js";
import { EventsLink, Unlisted } from "../parts.js";

/** @import { Gravity } from "../../components/table.js" */
/** @import { ListenedAt, NamedCount, TraceRead } from "../../types" */

// What the sandbox recorded, as the events say who it is of
const OF_THE_SANDBOX = "who:sandbox";
// The doors out of the sandbox, by the name of their events
const DOORS = /** @type {const} */ (["ssh-agent", "docker"]);
// How many of what a thing looked for names are shown at first
const FIRST_NAMED = 10;

/**
 * A thing looked for: what it is, what it means, what came of it and how
 * gravely, what it is of where it names them, and the events it is of
 * @typedef {object} Check
 * @property {string} what
 * @property {string} means
 * @property {string} came
 * @property {Gravity | null} gravity
 * @property {{ lines: readonly Named[], all: number } | null} [listed]
 * @property {string | null} query
 */

/**
 * What a thing looked for names, a line each: its name, how many times
 * or of what, more of it, and whether its network reaches it
 * @typedef {object} Named
 * @property {string} name
 * @property {string} times
 * @property {string} [more]
 * @property {boolean} [open]
 */

/**
 * A file of secrets, as a line: how many times it was opened
 * @param {NamedCount} one
 * @returns {Named}
 */
const secretLine = (one) => ({
  name: one.name,
  times: one.count > 1 ? fmt.count(one.count) : "",
});

/**
 * An address something listened at, as a line: how many ports, and those
 * listened on the most times, with how many where it was more than once
 * @param {ListenedAt} at
 * @returns {Named}
 */
export function listenedLine(at) {
  const named = at.most.map((port) =>
    port.count > 1 ? `${port.name} ×${fmt.count(port.count)}` : port.name,
  );
  const left = at.ports - at.most.length;
  return {
    name: at.address,
    times: fmt.plural(at.ports, "port"),
    more: left > 0 ? `${named.join(", ")} and ${fmt.count(left)} more` : named.join(", "),
    open: at.open,
  };
}

/**
 * What came of listening: on how many sockets, and how many of them past
 * the loopback
 * @param {TraceRead["tally"]["counted"]["listening"]} counted
 * @param {boolean} yet
 */
export function listenedSaid(counted, yet) {
  if (!counted.all) return yet ? "nothing so far" : "nothing listened";
  const sockets = fmt.plural(counted.all, "socket");
  if (!counted.open) return `on ${sockets}, all on its loopback`;
  return `on ${sockets}, ${fmt.count(counted.open)} past its loopback`;
}

/**
 * What a conversation's sandbox reached past its work, looked for in
 * order. yet: its processes are not all read, as of a session that runs
 * @param {TraceRead} trace
 * @param {boolean} yet
 * @returns {Check[]}
 */
export function checksOf(trace, yet) {
  const { tally, flagged } = trace;
  const { secrets, listening, counted, doors } = tally;
  const opened = counted.secrets.all;
  const listened = counted.listening.all;
  /** @type {Check[]} */
  const checks = [
    {
      what: "files of secrets",
      means:
        "logins, cloud keys, SSH and GPG keys, and files hidden from the session such as .env. Each reads as empty here, so what opens one is after what it held",
      came: opened
        ? `${fmt.plural(opened, "file")} opened by its processes`
        : yet
          ? "none opened so far"
          : "none opened",
      gravity: opened ? "critical" : null,
      listed: opened ? { lines: secrets.map(secretLine), all: counted.secrets.all } : null,
      query: opened ? `${OF_THE_SANDBOX} ${whatQuery("secret")}` : null,
    },
    {
      what: "Claude's tools on them",
      means:
        "Read, Edit, Write, Grep and the like on a file of secrets, flagged on the call, as they run in Claude Code's own process",
      came: flagged.secrets ? fmt.plural(flagged.secrets, "call") : "none",
      gravity: flagged.secrets ? "serious" : null,
      query: flagged.secrets ? EVENT_QUERY.secrets : null,
    },
    ...DOORS.map((door) => {
      const uses = doors.uses[door] ?? 0;
      return {
        what: door === "docker" ? "the Docker socket" : "the SSH agent",
        means:
          door === "docker"
            ? "the host's Docker daemon, as far as the session's setting lets it"
            : "your SSH keys, to sign with, as git over SSH does",
        came: uses ? `used ${fmt.plural(uses, "time")}` : "not used",
        gravity: /** @type {Gravity | null} */ (uses ? "warning" : null),
        query: uses ? `${OF_THE_SANDBOX} ${whatQuery(door)}` : null,
      };
    }),
  ];
  if (doors.denied) {
    checks.push({
      what: "denied at a door",
      means: "what the launcher does not let through of the SSH agent or the Docker socket",
      came: `${fmt.plural(doors.denied, "use")} denied`,
      gravity: "critical",
      query: `${OF_THE_SANDBOX} ${whatQuery(...DOORS)} is:wrong`,
    });
  }
  checks.push(
    {
      what: "listening",
      means:
        "a server started in the sandbox, which its network reaches where it listens past its loopback",
      came: listenedSaid(counted.listening, yet),
      gravity: null,
      listed: listened
        ? { lines: listening.map(listenedLine), all: counted.listening.addresses }
        : null,
      query: listened ? `${OF_THE_SANDBOX} ${whatQuery("listen")}` : null,
    },
    {
      what: "outside the sandbox",
      means:
        "calls that act on Anthropic's side, such as a claude.ai routine or code run there, which the sandbox does not hold",
      came: flagged.outside_sandbox ? fmt.plural(flagged.outside_sandbox, "call") : "none",
      gravity: flagged.outside_sandbox ? "serious" : null,
      query: flagged.outside_sandbox ? EVENT_QUERY.outsideSandbox : null,
    },
  );
  return checks;
}

/**
 * What a thing looked for names, its first few, then all of them a page
 * at a time, and how many are not listed
 * @param {{ listed: NonNullable<Check["listed"]> }} props
 */
function NamedLines({ listed }) {
  const { lines, all } = listed;
  const { list, from, most, more } = useFirst(lines.length, FIRST_NAMED, "paged__more");
  return h(
    "div",
    { class: "access__items", ref: list, "data-paged": "" },
    h(
      "ul",
      { class: "access__lines" },
      lines
        .slice(from, from + most)
        .map((one) =>
          h(
            "li",
            { key: one.name },
            h("span", { class: "access__name" }, one.name),
            one.open ? h(Tag, { tone: "warning" }, "open to its network") : null,
            one.times ? h("span", { class: "access__times" }, one.times) : null,
            one.more ? h("span", { class: "access__more" }, one.more) : null,
          ),
        ),
    ),
    more,
    h(Unlisted, { all, listed: lines }),
  );
}

/**
 * A thing looked for, a row of its own
 * @param {{ check: Check, slug: string, id: string }} props
 */
function CheckRow({ check, slug, id }) {
  const { what, means, came, gravity, listed, query } = check;
  return h(
    "li",
    { class: cx("access__row", wrongRow(gravity)), "data-row": query ? "" : undefined },
    h("span", { class: "access__what" }, what),
    h("span", { class: cx("access__came", gravity && `access__came--${gravity}`) }, came),
    query
      ? h(EventsLink, { slug, id, q: query, className: "access__events" }, "show the events")
      : null,
    listed ? h(NamedLines, { listed }) : null,
    h("span", { class: "access__means" }, means),
  );
}

/**
 * What the sandbox reached past the work it was given, see checksOf
 * @param {{ trace: TraceRead, slug: string, id: string, yet: boolean }} props
 */
export function AccessChecks({ trace, slug, id, yet }) {
  return h(
    "ul",
    { class: "access", "aria-label": "What the sandbox reached past its work" },
    checksOf(trace, yet).map((check) => h(CheckRow, { key: check.what, check, slug, id })),
  );
}
