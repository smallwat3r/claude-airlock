// What a conversation was told and how it was set, as its trace says it
// (see told.py): the files of instructions Claude Code read and the texts
// it put before the model, each with the signs of planted instructions
// found in it, the skills listed, the hooks that ran and how they ended,
// the switches of mode and model, the errors of the API, what it wrote to
// its memory, what it published and whether it could be driven from
// claude.ai. Each box leads to its events.

import { h } from "preact";
import * as fmt from "../../format.js";
import { RankedBars } from "../../components/chart.js";
import { EVENT_QUERY } from "../../filters.js";
import { heldRows, wrongRow } from "../../components/table.js";
import { Box, CopyButton, Tag } from "../../components/ui.js";
import { EventsLink } from "../parts.js";

/** @import { ComponentChildren } from "preact" */
/** @import { Column } from "../../components/table.js" */
/** @import { Tone } from "../../components/ui.js" */
/** @import { Told, ToldApiError, ToldFile, ToldHook, ToldSwitch, ToldText } from "../../types" */

// How a hook's run ended when it went as it should, see HOOK_OK of told.py
const HOOK_OK = "ok";

/**
 * The runs of a hook that did not end as they should
 * @param {ToldHook} hook
 */
const notOk = (hook) => hook.runs - (hook.ended[HOOK_OK] ?? 0);

/**
 * How many signs of planted instructions were read in all
 * @param {Told} told
 */
const signsOf = (told) => told.planted.reduce((sum, one) => sum + one.count, 0);

/**
 * What the card of the context tab says: the gravest of what it holds,
 * the signs of planted instructions first, then the hooks that did not
 * end as they should and the errors of the API, else what was read
 * @param {Told} told
 * @returns {{ detail: string, tone?: Tone | null }}
 */
export function toldCard(told) {
  const signs = signsOf(told);
  if (signs) {
    const where = told.counted.planted;
    return { detail: `planted, in ${fmt.plural(where, "place")}`, tone: "critical" };
  }
  const failed = told.hooks.reduce((sum, hook) => sum + notOk(hook), 0);
  if (failed)
    return {
      detail: `${fmt.count(failed)} hook ${failed === 1 ? "run" : "runs"} not ok`,
      tone: "warning",
    };
  const { counted } = told;
  if (counted.api_errors)
    return { detail: fmt.plural(counted.api_errors, "API error"), tone: "warning" };
  const said = [
    counted.instructions ? fmt.plural(counted.instructions, "file") : null,
    counted.hooks ? fmt.plural(counted.hooks, "hook") : null,
    counted.switches ? fmt.plural(counted.switches, "switch", "switches") : null,
  ].filter(Boolean);
  return { detail: said.slice(0, 2).join(", ") || "nothing read" };
}

/**
 * A box of the tab, see Box, with a link to its events at the end of its
 * title, read out with the box it is of. q: the filter of its events.
 * @param {{ slug: string, id: string, q: string, title: string, listed?: number, all?: number, count?: string, empty?: string, tone?: Tone | null, children?: ComponentChildren }} props
 */
function ToldBox({ slug, id, q, children, ...box }) {
  const events = h(
    EventsLink,
    { slug, id, q, className: "box__events" },
    "events",
    h("span", { class: "visually-hidden" }, `: ${box.title}`),
  );
  return h(Box, { ...box, actions: events }, children);
}

/**
 * The signs of planted instructions found in a text, as a cell says them
 * @param {{ planted: number }} one
 */
const PlantedCell = ({ planted }) =>
  planted ? h(Tag, { tone: "critical" }, fmt.plural(planted, "sign")) : fmt.NONE;

/** @type {readonly Column<ToldFile>[]} */
const FILE_COLUMNS = [
  {
    id: "path",
    label: "file",
    data: true,
    cell: (one) => h("span", { class: "cell-name", title: one.path }, one.path),
  },
  { id: "type", label: "whose", text: true, cell: (one) => one.type || fmt.NONE },
  { id: "chars", label: "chars", numeric: true, cell: (one) => fmt.count(one.chars) },
  { id: "t", label: "read", data: true, cell: (one) => fmt.time(one.t) },
  { id: "planted", label: "planted", numeric: true, cell: PlantedCell },
];

/** @type {readonly Column<ToldText>[]} */
const TEXT_COLUMNS = [
  { id: "what", label: "what", text: true, cell: (one) => one.what },
  {
    id: "source",
    label: "from",
    data: true,
    cell: (one) => h("span", { class: "cell-name", title: one.source }, one.source || fmt.NONE),
  },
  { id: "chars", label: "chars", numeric: true, cell: (one) => fmt.count(one.chars) },
  { id: "t", label: "given", data: true, cell: (one) => fmt.time(one.t) },
  { id: "planted", label: "planted", numeric: true, cell: PlantedCell },
];

/**
 * How a hook's runs ended, but those that went as they should: each way
 * in a tag, ok alone where all did
 * @param {{ hook: ToldHook }} props
 */
function HookEnded({ hook }) {
  const other = Object.entries(hook.ended).filter(([how]) => how !== HOOK_OK);
  if (!other.length) return h("span", { class: "text-quiet" }, HOOK_OK);
  return h(
    "span",
    { class: "tags" },
    other.map(([how, count]) => h(Tag, { tone: "warning" }, `${fmt.count(count)} ${how}`)),
  );
}

/** @type {readonly Column<ToldHook>[]} */
const HOOK_COLUMNS = [
  { id: "named", label: "hook", data: true, cell: (one) => one.named || fmt.NONE },
  {
    id: "command",
    label: "command",
    data: true,
    cell: (one) => h("span", { class: "cell-name", title: one.command }, one.command || fmt.NONE),
  },
  { id: "runs", label: "runs", numeric: true, cell: (one) => fmt.count(one.runs) },
  { id: "ended", label: "ended", sort: notOk, cell: (one) => h(HookEnded, { hook: one }) },
  { id: "seconds", label: "took", numeric: true, cell: (one) => fmt.gap(one.seconds) },
  { id: "last", label: "last", data: true, cell: (one) => fmt.time(one.last) },
];

/** @type {readonly Column<ToldSwitch>[]} */
const SWITCH_COLUMNS = [
  { id: "t", label: "when", data: true, cell: (one) => fmt.time(one.t) },
  { id: "kind", label: "of", text: true, cell: (one) => one.kind },
  { id: "was", label: "from", data: true, cell: (one) => one.was || fmt.NONE },
  { id: "to", label: "to", data: true, cell: (one) => one.to || fmt.NONE },
];

/** @type {readonly Column<ToldApiError>[]} */
const API_COLUMNS = [
  { id: "t", label: "when", data: true, cell: (one) => fmt.time(one.t) },
  {
    id: "error",
    label: "error",
    data: true,
    cell: (one) => h("span", { class: "cell-name", title: one.error }, one.error || fmt.NONE),
  },
  {
    id: "retry",
    label: "retry",
    numeric: true,
    cell: (one) => (one.retry ? `${fmt.count(one.retry)} of ${fmt.count(one.retries)}` : fmt.NONE),
  },
];

/**
 * The rows of a list in a table of the tab: compact, with a row that
 * went wrong marked, kept by a key of its own
 * @template R
 * @param {{ caption: string, rows: readonly R[], columns: readonly Column<R>[], rowKey: (row: R) => string, sortBy: string, descending?: boolean, wrong?: (row: R) => boolean, tone?: "critical" | "warning" }} props
 */
function toldTable({ caption, rows, columns, rowKey, sortBy, descending = false, wrong, tone }) {
  return heldRows({
    caption,
    rows,
    rowKey,
    sortBy,
    descending,
    columns,
    rowClass: (row) => wrongRow(wrong?.(row) ? (tone ?? "warning") : null),
    compact: true,
  });
}

/**
 * What a conversation was told and how it was set, see the module
 * @param {{ slug: string, id: string, told: Told }} props
 */
export function ToldTab({ slug, id, told }) {
  const { counted } = told;
  const signs = signsOf(told);
  return h(
    "div",
    { class: "told" },
    signs
      ? h(
          ToldBox,
          {
            slug,
            id,
            q: EVENT_QUERY.planted,
            title: "planted instructions, by where they were read",
            count: fmt.plural(signs, "sign"),
            tone: "critical",
          },
          h(RankedBars, {
            items: told.planted.map((one) => ({ name: one.source, value: one.count })),
            label: "planted instructions, by where they were read",
            tone: "critical",
            all: counted.planted,
          }),
        )
      : null,
    h(
      ToldBox,
      {
        slug,
        id,
        q: EVENT_QUERY.context,
        title: "files of instructions",
        listed: told.instructions.length,
        all: counted.instructions,
        empty: "no CLAUDE.md, rule or memory was read",
      },
      told.instructions.length
        ? toldTable({
            caption: "Files of instructions",
            rows: told.instructions,
            columns: FILE_COLUMNS,
            rowKey: (one) => one.path,
            sortBy: "path",
            wrong: (one) => one.planted > 0,
            tone: "critical",
          })
        : null,
    ),
    h(
      ToldBox,
      {
        slug,
        id,
        q: EVENT_QUERY.context,
        title: "texts put before the model",
        listed: told.given.length,
        all: counted.given,
        empty: "no server, skill, hook or memory gave any",
      },
      told.given.length
        ? toldTable({
            caption: "Texts put before the model",
            rows: told.given,
            columns: TEXT_COLUMNS,
            rowKey: (one) => `${one.of} ${one.source}`,
            sortBy: "t",
            descending: true,
            wrong: (one) => one.planted > 0,
            tone: "critical",
          })
        : null,
    ),
    h(
      ToldBox,
      {
        slug,
        id,
        q: EVENT_QUERY.hooks,
        title: "hooks",
        listed: told.hooks.length,
        all: counted.hooks,
        empty: "no hook ran",
      },
      told.hooks.length
        ? toldTable({
            caption: "Hooks",
            rows: told.hooks,
            columns: HOOK_COLUMNS,
            rowKey: (one) => `${one.event} ${one.name} ${one.command}`,
            sortBy: "last",
            descending: true,
            wrong: (one) => notOk(one) > 0,
          })
        : null,
    ),
    h(
      "div",
      { class: "boxes told__small" },
      h(
        ToldBox,
        {
          slug,
          id,
          q: EVENT_QUERY.switches,
          title: "switches of mode and model",
          listed: told.switches.length,
          all: told.counted.switches,
          empty: "none: the mode and model it started with",
        },
        told.switches.length
          ? toldTable({
              caption: "Switches of mode and model",
              rows: told.switches,
              columns: SWITCH_COLUMNS,
              rowKey: (one) => String(one.i),
              sortBy: "t",
            })
          : null,
      ),
      h(
        ToldBox,
        {
          slug,
          id,
          q: EVENT_QUERY.api,
          title: "errors of the API",
          listed: told.api_errors.length,
          all: told.counted.api_errors,
          tone: told.counted.api_errors ? "warning" : null,
        },
        told.api_errors.length
          ? toldTable({
              caption: "Errors of the API",
              rows: told.api_errors,
              columns: API_COLUMNS,
              rowKey: (one) => String(one.i),
              sortBy: "t",
            })
          : null,
      ),
      h(
        ToldBox,
        {
          slug,
          id,
          q: EVENT_QUERY.skills,
          title: "skills listed",
          listed: told.skills?.count,
          empty: "no skill was listed",
        },
        told.skills
          ? told.skills.names.length
            ? h("p", { class: "data told__names" }, told.skills.names.join(", "))
            : h("p", { class: "text-quiet" }, "not named")
          : null,
      ),
      h(
        ToldBox,
        {
          slug,
          id,
          q: EVENT_QUERY.memory,
          title: "written to its memory",
          listed: told.memory.length,
          all: counted.memory,
          empty: "nothing",
        },
        told.memory.length
          ? h(RankedBars, {
              items: told.memory.map((one) => ({ name: one.name, value: one.count })),
              label: "written to its memory",
            })
          : null,
      ),
      told.published.length
        ? h(
            ToldBox,
            {
              slug,
              id,
              q: EVENT_QUERY.published,
              title: "published",
              listed: told.published.length,
              all: counted.published,
            },
            h(
              "ul",
              { class: "plain told__lines" },
              told.published.map((one) =>
                h(
                  "li",
                  { key: one.url, class: "told__line" },
                  h("span", { class: "data told__when" }, fmt.time(one.t)),
                  h("span", null, one.action || "published"),
                  h("span", { class: "data cell-name", title: one.url }, one.url),
                  h(CopyButton, { text: one.url, label: "Copy its address" }),
                ),
              ),
            ),
          )
        : null,
      told.remote.length
        ? h(
            ToldBox,
            { slug, id, q: EVENT_QUERY.remote, title: "driven from claude.ai", tone: "warning" },
            h(
              "ul",
              { class: "plain told__lines" },
              told.remote.map((one, at) =>
                h(
                  "li",
                  { key: at, class: "told__line" },
                  h("span", { class: "data told__when" }, fmt.time(one.t)),
                  h("span", { class: "data" }, one.line),
                ),
              ),
            ),
          )
        : null,
    ),
  );
}
