// The overview of a conversation and the cards of its tabs: its sections
// one above another, each a box that folds as the reader last left it,
// and what the card of each tab and the title of each section says of
// what it holds, from what the dashboard knew of the conversation before
// its trace was read, then from its trace.

import { h } from "preact";
import { useState } from "preact/hooks";
import { cx, keep, kept } from "../../dom.js";
import * as fmt from "../../format.js";
import { useHeldAtTop } from "../../hooks.js";
import { showInPanel } from "../../components/tabs.js";
import { Panel } from "../../components/ui.js";
import { linesSaid } from "./changes.js";
import { filteredRun, loneRunOf, programsLive } from "./live.js";
import { ranked } from "../parts.js";
import { toldCard } from "./told.js";
import { turnsCard } from "./turns.js";

/** @import { ComponentChildren } from "preact" */
/** @import { Tone } from "../../components/ui.js" */
/** @import { PartId, SectionId } from "./outline.js" */
/** @import { ConversationBrief, HealthPoint, TraceRead } from "../../types" */

/**
 * What the card of a tab says of its panel, and in what tone
 * @typedef {{ count?: number | null, detail: string, tone?: Tone | null }} Card
 */

/**
 * A section as it is shown: its title, what its card says and its body
 * @typedef {{ id: SectionId, label: string, render: () => ComponentChildren } & Card} SectionItem
 */

// Where the sections the reader folded are kept, by their ids, as the
// theme is: on every conversation's page after
const FOLDED_KEY = "airlock-folded-sections";

/** The sections the reader folded */
const foldedSections = () => new Set((kept(FOLDED_KEY) ?? "").split(",").filter(Boolean));

/**
 * Keep a section folded, or open, on the pages after
 * @param {string} id
 * @param {boolean} folded
 */
function keepFolded(id, folded) {
  const now = foldedSections();
  if (folded) now.add(id);
  else now.delete(id);
  keep(FOLDED_KEY, now.size ? [...now].join(",") : null);
}

/**
 * The id of a section's box on the page, which a link goes to
 * @param {string} id
 */
const sectionId = (id) => `conversation-${id}`;

/**
 * What the title of a section says after its name, as the card of a tab
 * does: how many it holds and a line of what, in its tone
 * @param {{ card: Card }} props
 */
function CardSaid({ card }) {
  return [
    fmt.isNumber(card.count) ? fmt.count(card.count) : null,
    card.detail
      ? h("span", { class: cx("panel__detail", card.tone && `text-${card.tone}`) }, card.detail)
      : null,
  ];
}

/**
 * The sections of a conversation's overview, one above another, each a
 * box under a title that says what it holds and folds it, as the reader
 * last left it. A link that names one (tab=turns) goes to it, open, held
 * at the top while what is above it is read.
 * @param {{ items: readonly SectionItem[], tab: string }} props
 */
export function Sections({ items, tab }) {
  const [folded] = useState(foldedSections);
  useHeldAtTop(items.some((one) => one.id === tab) ? sectionId(tab) : null, showInPanel);
  return h(
    "div",
    { class: "sections" },
    items.map((one) =>
      h(
        Panel,
        {
          key: one.id,
          id: sectionId(one.id),
          title: one.label,
          count: h(CardSaid, { card: one }),
          folded: folded.has(one.id) && one.id !== tab,
          onFold: (open) => keepFolded(one.id, !open),
          level: 3,
          className: cx("section", `section--${one.id}`),
        },
        one.render(),
      ),
    ),
  );
}

/**
 * The card of the access tab: the gravest of what it looks for, files of
 * secrets opened and door uses denied first, then the calls flagged, on
 * files of secrets and outside the sandbox, then the doors used, then the
 * sockets listened on (see checksOf)
 * @param {TraceRead} trace
 * @returns {Card}
 */
function accessCard({ tally, flagged }) {
  const secrets = tally.counted.secrets.all;
  const { uses, denied } = tally.doors;
  const doors = ranked(uses);
  const listening = tally.counted.listening.all;
  if (secrets) return { detail: `${fmt.plural(secrets, "secrets file")} opened`, tone: "critical" };
  if (denied)
    return {
      detail: `${fmt.count(denied)} door ${denied === 1 ? "use" : "uses"} denied`,
      tone: "critical",
    };
  if (flagged.secrets)
    return { detail: `${fmt.plural(flagged.secrets, "call")} on secrets`, tone: "serious" };
  if (flagged.outside_sandbox)
    return {
      detail: `${fmt.plural(flagged.outside_sandbox, "call")} outside`,
      tone: "serious",
    };
  if (doors.some((one) => one.count > 0))
    return { detail: fmt.topSaid(doors, doors.length), tone: "warning" };
  if (listening) return { detail: `listened on ${fmt.count(listening)}` };
  return { detail: "nothing past its work" };
}

/**
 * What the card of the overview says: how many turns and subagents
 * @param {number} turns
 * @param {number} agents
 * @returns {Card}
 */
const overviewCard = (turns, agents) => ({
  detail: [fmt.plural(turns, "turn"), agents ? fmt.plural(agents, "subagent") : null]
    .filter(Boolean)
    .join(", "),
});

// What a tab says while the trace is read, of what is not known before
const READING_CARD = { detail: "reading" };

/**
 * The cards of the tabs while the trace is read, by the id of each: what
 * the figures the dashboard already made say, of those it has, that each
 * is being read of the others. As tabCards says it once the trace is read.
 * @param {ConversationBrief} brief
 * @returns {Record<PartId, Card>}
 */
export function briefCards({ figures, mix }) {
  const counted = mix?.counted;
  const topTools = fmt.topSaid(mix?.by_tool ?? []);
  /** @type {Card} */
  let files = READING_CARD;
  if (counted?.written_outside.all) {
    files = {
      count: counted.written.all,
      detail: `${fmt.count(counted.written_outside.all)} outside the project`,
      tone: "warning",
    };
  } else if (counted) {
    files = {
      count: counted.written.all,
      detail: counted.read.all
        ? `${fmt.plural(counted.read.all, "file")} read`
        : counted.pages.count
          ? `${fmt.plural(counted.pages.count, "page")} fetched`
          : "none written",
    };
  }
  return {
    overview: figures ? overviewCard(figures.prompts, figures.agents) : READING_CARD,
    events: READING_CARD,
    wrong: figures?.failed
      ? { detail: `${fmt.plural(figures.failed, "call")} failed`, tone: "critical" }
      : READING_CARD,
    timeline: READING_CARD,
    turns: figures ? { detail: fmt.plural(figures.prompts, "prompt") } : READING_CARD,
    agents: figures?.agents ? { count: figures.agents, ...READING_CARD } : READING_CARD,
    context: READING_CARD,
    commands: READING_CARD,
    files,
    network: READING_CARD,
    tools: counted ? { count: counted.by_tool.count, detail: topTools || "no call" } : READING_CARD,
    access: READING_CARD,
    health: READING_CARD,
    record: READING_CARD,
  };
}

/**
 * The card of the timeline: its slowest call, which a long turn's time
 * is most often in
 * @param {TraceRead} trace
 * @returns {Card}
 */
export function timelineCard(trace) {
  const slowest = trace.timed.slowest[0];
  if (!slowest) return { detail: trace.figures.calls ? "no call timed" : "no call" };
  return {
    detail: `slowest ${slowest.tool} ${fmt.gap(slowest.seconds)}`,
    tone: slowest.failed ? "serious" : null,
  };
}

/**
 * The cards of the tabs and sections, by the id of each. health: the
 * session's as the page shows it, see useHealth
 * @param {TraceRead} trace
 * @param {boolean} live
 * @param {readonly HealthPoint[]} [health]
 * @returns {Record<PartId, Card>}
 */
export function tabCards(trace, live, health = trace.tally.health.points) {
  const { tally, figures, commands, agents } = trace;
  const agentsFailed = agents.reduce((sum, one) => sum + one.failed, 0);
  // A kind is the session's to name: in a Map, "constructor" or
  // "__proto__" is counted as any other is
  /** @type {Map<string, number>} */
  const kinds = new Map();
  for (const { kind } of agents) kinds.set(kind || "agent", (kinds.get(kind || "agent") ?? 0) + 1);
  const topKinds = fmt.topSaid(ranked(kinds));
  const { network } = tally;
  const failedNet = network.refused + network.unanswered;
  const topTools = fmt.topSaid(ranked(figures.by_tool));
  const written = figures.counted.written.all;
  const outside = figures.counted.written_outside.all;
  const pages = figures.counted.pages.count;
  const fetched = pages ? `${fmt.plural(pages, "page")} fetched` : null;
  const reads = figures.counted.read.all;
  const read = reads ? `${fmt.plural(reads, "file")} read` : null;
  const peak = Math.max(0, ...health.map((point) => point.memory).filter(fmt.isNumber));
  const once = live ? "once over" : "none recorded";
  // Of a live session, no count until it is over: not one of nothing
  const unknown = live ? { count: null } : {};
  return {
    overview: overviewCard(trace.turns.all, agents.length),
    events: tally.wrong
      ? { detail: `${fmt.count(tally.wrong)} wrong`, tone: "serious" }
      : { detail: fmt.plural(figures.prompts, "prompt") },
    timeline: timelineCard(trace),
    turns: turnsCard(trace.turns),
    network: network.connections
      ? {
          detail: [
            fmt.plural(network.destinations, "destination"),
            failedNet ? `${fmt.count(failedNet)} failed` : null,
            network.denied ? `${fmt.count(network.denied)} denied` : null,
          ]
            .filter(Boolean)
            .join(", "),
          tone: failedNet || network.denied ? "critical" : null,
        }
      : { ...unknown, detail: filteredRun(trace.id, live) ? "live" : once },
    tools: { detail: topTools || "no call" },
    wrong: { detail: fmt.plural(trace.troubles.events, "event"), tone: "critical" },
    access: accessCard(trace),
    context: toldCard(trace.told),
    agents: agentsFailed
      ? { detail: `${fmt.plural(agentsFailed, "call")} failed`, tone: "serious" }
      : { detail: topKinds || "none" },
    commands: commands.flagged
      ? { count: commands.all, detail: `${fmt.count(commands.flagged)} flagged`, tone: "serious" }
      : commands.all
        ? { count: commands.all, detail: `${fmt.count(commands.git)} of git or gh` }
        : programsLive(trace.id, live)
          ? { count: 0, detail: "live" }
          : { detail: "none recorded" },
    files: outside
      ? { count: written, detail: `${fmt.count(outside)} outside the project`, tone: "warning" }
      : {
          count: written,
          detail: trace.changes.changes
            ? `${linesSaid(trace.changes)} lines`
            : (read ?? fetched ?? "none written"),
        },
    // What ended for want of memory first, whether or not its readings
    // are drawn. Live where the stream's are, of the one session of its
    // project that runs, before what its trace has of sessions at once
    health: tally.health.out_of_memory
      ? { detail: "out of memory", tone: "critical" }
      : tally.health.samples
        ? { detail: `peak ${fmt.memory(peak)}` }
        : {
            ...unknown,
            detail:
              live && loneRunOf(trace.id) ? "live" : tally.health.at_once ? "not drawn" : once,
          },
    record: { detail: "where it is kept" },
  };
}
