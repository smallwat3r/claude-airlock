// Where a conversation's sandbox connected, as its tab shows it: what its
// connections and lookups came to, the hosts the egress proxy denied that
// its allowlist would let through, and a row for each destination, which
// opens on all it holds. Of a session that runs, what its trace has so
// far, or when it shows.

import { h } from "preact";
import * as fmt from "../../format.js";
import { heldRows, wrongRow } from "../../components/table.js";
import { Sparkline, TrafficSaid } from "../../components/traffic.js";
import { Command, CopyButton, Empty, Facts, Stats, Tag } from "../../components/ui.js";
import { captureLater, filteredRun, ONCE_OVER } from "./live.js";
import { placeGravity, Unlisted } from "../parts.js";

/** @import { Destination, NetworkTally, TraceRead } from "../../types" */

// Where the connections of a session that runs come from, and what shows
// them as they are made
const IN_SIDECARS =
  "its launcher copies it out of the session's sidecars as it ends, claude-airlock --trace --follow shows it as it happens";

// The file a host is allowed in, of the checkout the launcher runs from,
// and the command that makes the egress proxy read it again
const ALLOWING = Object.freeze({
  list: "docker/allowed-domains.txt",
  reload: "claude-airlock --net-reload",
});

/**
 * A destination by its name, by its address where it has none
 * @param {Destination} one
 */
export const destinationName = (one) => one.name || one.address || "?";

/**
 * What went wrong of a destination or calls for a look, a tag each
 * @param {{ one: Destination }} props
 */
export function DestinationNotes({ one }) {
  return h(
    "span",
    { class: "tags" },
    one.denied ? h(Tag, { tone: "critical" }, `${fmt.count(one.denied)} denied`) : null,
    one.refused ? h(Tag, { tone: "critical" }, `${fmt.count(one.refused)} refused`) : null,
    one.unanswered ? h(Tag, { tone: "critical" }, `${fmt.count(one.unanswered)} no answer`) : null,
    one.flagged ? h(Tag, { tone: "serious" }, "flagged") : null,
    one.new ? h(Tag, { tone: "warning" }, "new") : null,
    one.inbound ? h(Tag, null, "inbound") : null,
  );
}

/**
 * All a destination holds, as its row opens: its name and address whole,
 * and when it was first and last reached
 * @param {{ one: Destination }} props
 */
function DestinationDetail({ one }) {
  const notes =
    one.denied || one.refused || one.unanswered || one.flagged || one.new || one.inbound;
  return h(Facts, {
    rows: [
      ["name", one.name || fmt.NONE],
      ["address", one.address || "none, a request to the egress proxy"],
      ["by", `${one.protocol}${one.port === null ? "" : `, port ${one.port}`}`],
      ["seen", `${fmt.fullTime(one.first)} to ${fmt.fullTime(one.last)}`],
      ["traffic", `${fmt.bytes(one.bytes_out)} sent, ${fmt.bytes(one.bytes_in)} received`],
      one.traffic ? ["over time", h(TrafficSaid, { traffic: one.traffic })] : null,
      notes ? ["notes", h(DestinationNotes, { one })] : null,
    ],
  });
}

/**
 * Of the requests the egress proxy denied, the hosts adding to its
 * allowlist would let through, with a button that copies them a line
 * each, and how many it would not
 * @param {{ network: NetworkTally }} props
 */
export function AllowHint({ network }) {
  const { allowable, unlistable } = network;
  if (!allowable.length && !unlistable) return null;
  const other = unlistable
    ? `${fmt.plural(unlistable, "request")} denied that it would not let through: to another port, or to an address`
    : null;
  return h(
    "div",
    { class: "alert alert--serious allow", role: "note" },
    h(
      "p",
      { class: "alert__title" },
      h("span", { "aria-hidden": "true" }, "! "),
      allowable.length
        ? `denied by the egress proxy, ${fmt.plural(allowable.length, "host")} its allowlist would let through`
        : "denied by the egress proxy",
    ),
    allowable.length
      ? [
          h(
            "div",
            { class: "allow__hosts" },
            h("pre", { class: "allow__list" }, allowable.join("\n")),
            h(CopyButton, {
              text: `${allowable.join("\n")}\n`,
              label: "Copy the hosts, a line each",
            }),
          ),
          h(
            "p",
            { class: "allow__how" },
            "add those you trust to ",
            h("code", null, ALLOWING.list),
            " of the claude-airlock checkout, a leading dot for the names under one too, then",
          ),
          h(Command, { text: ALLOWING.reload }),
        ]
      : null,
    other ? h("p", { class: "allow__how" }, other) : null,
  );
}

/**
 * Where a conversation's sandbox connected, see the module
 * @param {{ trace: TraceRead, live: boolean }} props
 */
export function NetworkTab({ trace, live }) {
  const { network, dns } = trace.tally;
  const filtered = filteredRun(trace.id, live);
  if (!network.connections && !dns.lookups) {
    if (filtered) {
      return h(Empty, {
        text: "no request through the egress proxy yet",
        hint: `they show as its trace is read again${captureLater(filtered)}`,
      });
    }
    return live
      ? h(Empty, { text: `the connections show ${ONCE_OVER}`, hint: IN_SIDECARS })
      : h(Empty, {
          text: "no connection recorded",
          hint: "connections are recorded with CLAUDE_AIRLOCK_NET_LOG=1",
        });
  }
  // Of what it opened, those not made: refused, or never answered
  const failed = network.refused + network.unanswered;
  const failedSaid =
    [
      network.refused ? `${fmt.count(network.refused)} refused` : null,
      network.unanswered ? `${fmt.count(network.unanswered)} no answer` : null,
    ]
      .filter(Boolean)
      .join(", ") || "refused or no answer";
  return [
    filtered
      ? h(
          "p",
          { class: "text-quiet" },
          `its requests through the egress proxy so far${captureLater(filtered)}`,
        )
      : null,
    h(Stats, {
      items: [
        {
          label: "connections",
          value: fmt.count(network.connections),
          detail: `to ${fmt.count(network.destinations)}`,
        },
        {
          label: "denied",
          value: fmt.count(network.denied),
          tone: network.denied ? "critical" : null,
        },
        {
          label: "failed",
          value: fmt.count(failed),
          detail: failedSaid,
          tone: failed ? "critical" : null,
        },
        {
          label: "new hosts",
          value: fmt.count(network.new),
          detail: "not seen before",
          tone: network.new ? "warning" : null,
        },
        {
          label: "sent",
          value: fmt.bytes(network.bytes_out),
          detail: `${fmt.bytes(network.bytes_in)} recv`,
        },
        {
          label: "dns",
          value: fmt.count(dns.lookups),
          detail: dns.failed
            ? `${fmt.count(dns.failed)} failed of ${fmt.count(dns.names)} names`
            : `${fmt.count(dns.names)} names`,
          tone: dns.failed ? "warning" : null,
        },
      ],
    }),
    h(AllowHint, { network }),
    heldRows({
      caption: "Where the session connected",
      rows: network.listed,
      sortBy: "traffic",
      rowKey: (one) => `${one.protocol} ${one.name} ${one.address} ${one.port}`,
      columns: [
        {
          id: "name",
          label: "destination",
          text: true,
          data: true,
          className: "cell-title",
          sort: (one) => destinationName(one).toLowerCase(),
          cell: (one) =>
            h(
              "span",
              { class: "cell-name", title: [one.name, one.address].filter(Boolean).join(" ") },
              destinationName(one),
              one.name && one.address
                ? h("span", { class: "text-quiet" }, ` ${one.address}`)
                : null,
            ),
        },
        { id: "port", label: "port", numeric: true, cell: (one) => one.port ?? fmt.NONE },
        { id: "protocol", label: "proto", text: true, data: true, cell: (one) => one.protocol },
        { id: "count", label: "conns", numeric: true, cell: (one) => fmt.count(one.count) },
        {
          id: "traffic",
          label: "sent",
          numeric: true,
          sort: (one) => one.bytes_out,
          cell: (one) => fmt.bytes(one.bytes_out),
        },
        {
          id: "in",
          label: "recv",
          numeric: true,
          sort: (one) => one.bytes_in,
          cell: (one) => fmt.bytes(one.bytes_in),
        },
        // Of a trace read before its traffic was drawn, none
        ...(network.listed.some((one) => one.traffic)
          ? [
              {
                id: "over",
                label: "over time",
                sortable: false,
                className: "col-spark",
                cell: (/** @type {Destination} */ one) => h(Sparkline, { traffic: one.traffic }),
              },
            ]
          : []),
        {
          id: "state",
          label: "notes",
          sortable: false,
          cell: (one) => h(DestinationNotes, { one }),
        },
        {
          id: "last",
          label: "last",
          data: true,
          sort: (one) => one.last,
          cell: (one) => fmt.time(one.last),
        },
      ],
      rowClass: (one) => wrongRow(placeGravity(one)),
      detail: (one) => h(DestinationDetail, { one }),
      empty: "no connection",
      compact: true,
    }),
    h(Unlisted, { all: network.destinations, listed: network.listed, one: "destination" }),
  ];
}
