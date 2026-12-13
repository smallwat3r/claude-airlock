// What a conversation's sandbox reached past the work it was given, as a
// list of what was looked for: the files of secrets its processes opened
// and those Claude's own tools were used on, each door out of the
// sandbox, the sockets it listened on and the calls that acted outside
// it. Each says what it looks for, and what came of it: plainly that
// nothing did, or how much, in the colour of its gravity, with the
// events it is of.

import { h } from "preact";
import { cx } from "../dom.js";
import { EVENT_QUERY, whatQuery } from "../filters.js";
import * as fmt from "../format.js";
import { wrongRow } from "../components/table.js";
import { EventsLink, Unlisted } from "./parts.js";

/** @import { ComponentChildren } from "preact" */
/** @import { Gravity } from "../components/table.js" */
/** @import { NamedCount, TraceRead } from "../types" */

// What the sandbox recorded, as the events say who it is of
const OF_THE_SANDBOX = "who:sandbox";
// The doors out of the sandbox, by the name of their events
const DOORS = /** @type {const} */ (["ssh-agent", "docker"]);

/**
 * A thing looked for: what it is, what it means, what came of it and how
 * gravely, what it is of where it names them, and the events it is of
 * @typedef {object} Check
 * @property {string} what
 * @property {string} means
 * @property {string} came
 * @property {Gravity | null} gravity
 * @property {{ items: readonly NamedCount[], all: number } | null} [listed]
 * @property {string | null} query
 */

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
      listed: opened ? { items: secrets, all: counted.secrets.all } : null,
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
      came: listened
        ? `on ${fmt.plural(listened, "socket")}`
        : yet
          ? "nothing so far"
          : "nothing listened",
      gravity: null,
      listed: listened ? { items: listening, all: counted.listening.all } : null,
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
 * A thing looked for, a row of its own
 * @param {{ check: Check, slug: string, id: string }} props
 */
function CheckRow({ check, slug, id }) {
  const { what, means, came, gravity, listed, query } = check;
  /** @type {ComponentChildren} */
  const items = listed
    ? h(
        "ul",
        { class: "access__items" },
        listed.items.map((one) =>
          h(
            "li",
            { key: one.name },
            h("span", { class: "access__name" }, one.name),
            one.count > 1 ? h("span", { class: "access__times" }, fmt.count(one.count)) : null,
          ),
        ),
        h(Unlisted, { all: listed.all, listed: listed.items }),
      )
    : null;
  return h(
    "li",
    { class: cx("access__row", wrongRow(gravity)), "data-row": query ? "" : undefined },
    h("span", { class: "access__what" }, what),
    h("span", { class: cx("access__came", gravity && `access__came--${gravity}`) }, came),
    query
      ? h(EventsLink, { slug, id, q: query, className: "access__events" }, "show the events")
      : null,
    items,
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
