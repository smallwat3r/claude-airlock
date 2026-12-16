// The files a conversation changed, as a map of their directories (see
// treemap.js), then a row each: how many calls changed it, the lines
// they added and removed, how many failed, and when it was last changed.
// A box chosen on the map has the list show its files alone. A row opens
// on its calls, each with when it came, in which turn, why Claude made
// it, and what it changed, read from its event as it is opened: the diff
// of an edit, or what a write put in the file. Read apart from the
// trace, again as it is (see Dashboard.section of api.py).

import { Fragment, h } from "preact";
import { useState } from "preact/hooks";
import { api } from "../../api.js";
import * as fmt from "../../format.js";
import { followQuery, turnQuery } from "../../filters.js";
import { diffKind, eventAt, useWholeEvent } from "../../components/events.js";
import { heldRows, wrongRow } from "../../components/table.js";
import { choiceOf, FilesMap } from "../../components/treemap.js";
import { Empty, ErrorState, Loading, Tag } from "../../components/ui.js";
import { CutShort, EventsLink, FailedCount, PartPending, useTracePart } from "../parts.js";

/** @import { Column } from "../../components/table.js" */
/** @import { Chosen, MapBox } from "../../components/treemap.js" */
/** @import { ChangedFile, FileChange, TraceRead } from "../../types" */

// The lines of a call's event that say what it changed, by what each
// starts with: the diff of an edit, or what a write put in the file
const CHANGED = ["diff: ", "content: ", "source: "];
// The changes of a file whose diffs show as it opens, at most: past it,
// each shows on a click
const OPEN_AT_ONCE = 3;
// The files changed from which the map of them is drawn over their list
const MAPPED_FROM = 2;

/**
 * Of the lines of a call's event, those that say what it changed, each
 * without what it starts with and with what it is: of a diff, a hunk's
 * head, a line added or removed, or a line the same
 * @param {readonly string[]} lines
 * @returns {{ text: string, kind: "hunk" | "added" | "removed" | null }[]}
 */
export function changedLines(lines) {
  return lines.flatMap((line) => {
    const start = CHANGED.find((one) => line.startsWith(one));
    return start === undefined ? [] : [{ text: line.slice(start.length), kind: diffKind(line) }];
  });
}

/**
 * The lines a call or a file added and removed, as a diff's stat says
 * them: none of what removed nothing, as a write whole says
 * @param {{ added: number, removed: number }} counts
 */
export const linesSaid = ({ added, removed }) =>
  removed ? `+${fmt.count(added)} -${fmt.count(removed)}` : `+${fmt.count(added)}`;

/**
 * How a change ended, in a word
 * @param {FileChange} change
 */
export const endedSaid = (change) =>
  change.failed === null ? "running" : change.failed ? "failed" : "ok";

/**
 * What a call changed, as its event says it, read as it is shown. stale:
 * what reads the changes again, for one of a trace made again since.
 * @param {{ change: FileChange, slug: string, id: string, made: number, stale: () => void }} props
 */
function ChangeDiff({ change, slug, id, made, stale }) {
  const read = useWholeEvent((signal) => eventAt(slug, id, change.i, made, signal), {
    key: `${slug} ${id} ${change.i} ${made}`,
    stale,
  });
  if (read.problem) return h(ErrorState, { problem: read.problem });
  if (!read.answer) return h(Loading, { label: "reading what it changed" });
  const { event } = read.answer;
  const lines = changedLines(event.lines);
  if (!lines.length)
    return h("p", { class: "text-quiet" }, "no diff was kept of it, the call is in the events");
  return [
    h(
      "pre",
      { class: "diff" },
      lines.map(({ text, kind }) =>
        h("span", { class: kind ? `diff__line diff__line--${kind}` : "diff__line" }, text, "\n"),
      ),
    ),
    event.more_lines
      ? h(
          "p",
          { class: "ev__more" },
          `+${fmt.plural(event.more_lines, "line")} past what the dashboard keeps of an event: claude-airlock --trace --verbose has them`,
        )
      : null,
  ];
}

/**
 * A call that changed a file: when, in which turn, by which tool, how it
 * ended, the lines it changed and why, then what it changed, shown as it
 * opens
 * @param {{ change: FileChange, slug: string, id: string, made: number, stale: () => void, open: boolean }} props
 */
function ChangeItem({ change, slug, id, made, stale, open }) {
  const [shown, setShown] = useState(open);
  return h(
    "li",
    { class: "change" },
    h(
      "details",
      {
        open,
        onToggle: (/** @type {Event} */ event) =>
          setShown(/** @type {HTMLDetailsElement} */ (event.currentTarget).open),
      },
      h(
        "summary",
        { class: "change__head" },
        h("span", { class: "change__time" }, fmt.time(change.t)),
        change.turn
          ? h(
              EventsLink,
              { slug, id, q: turnQuery(change.turn), title: "The turn" },
              `turn ${change.turn}`,
            )
          : null,
        h(
          EventsLink,
          { slug, id, q: followQuery(change.link), title: "The call" },
          `${change.tool} ${change.link}`,
        ),
        h("span", { class: "change__lines" }, linesSaid(change)),
        change.failed === false
          ? null
          : h("span", { class: change.failed ? "text-critical" : "text-quiet" }, endedSaid(change)),
        change.why
          ? h(
              "span",
              { class: "change__why why" },
              h("span", { class: "why__label" }, "why "),
              change.why,
            )
          : null,
      ),
      shown ? h(ChangeDiff, { change, slug, id, made, stale }) : null,
    ),
  );
}

/**
 * The calls that changed a file, as its row opens, the first few showing
 * what they changed
 * @param {{ file: ChangedFile, slug: string, id: string, made: number, stale: () => void }} props
 */
function FileChanges({ file, slug, id, made, stale }) {
  const open = file.changes.length <= OPEN_AT_ONCE;
  return [
    h(
      "ol",
      { class: "changes" },
      file.changes.map((change) =>
        h(ChangeItem, {
          key: change.link || String(change.i),
          change,
          slug,
          id,
          made,
          stale,
          open,
        }),
      ),
    ),
    h(CutShort, { listed: file.changes.length, more: file.more, what: "calls" }),
  ];
}

/**
 * The columns of the files changed
 * @type {Column<ChangedFile>[]}
 */
const FILE_COLUMNS = [
  {
    id: "path",
    label: "file",
    text: true,
    data: true,
    className: "cell-path",
    cell: (file) =>
      h(
        "span",
        { class: "cell-line" },
        h("span", { class: "cell-name", title: file.path }, file.path),
        file.outside ? h(Tag, { tone: "warning", title: "Outside the project" }, "outside") : null,
      ),
  },
  {
    id: "calls",
    label: "calls",
    numeric: true,
    sort: (file) => file.changes.length + file.more,
    cell: (file) => fmt.count(file.changes.length + file.more),
  },
  {
    id: "added",
    label: "added",
    numeric: true,
    cell: (file) => h("span", { class: "diff__line--added" }, `+${fmt.count(file.added)}`),
  },
  {
    id: "removed",
    label: "removed",
    numeric: true,
    cell: (file) =>
      file.removed
        ? h("span", { class: "diff__line--removed" }, `-${fmt.count(file.removed)}`)
        : h("span", { class: "text-quiet" }, "0"),
  },
  {
    id: "failed",
    label: "fail",
    numeric: true,
    cell: (file) => h(FailedCount, { value: file.failed }),
  },
  { id: "last", label: "last", data: true, cell: (file) => fmt.time(file.last) },
];

/**
 * What the list says of the box chosen on the map: what it is, how many
 * of the files it shows, and a button that shows them all again
 * @param {{ chosen: Chosen, shown: number, all: number, onAll: () => void }} props
 */
function ChosenLine({ chosen, shown, all, onAll }) {
  return h(
    "div",
    { class: "treemap-chosen" },
    h("span", { class: "treemap-chosen__what" }, chosen.said),
    h("span", { class: "text-quiet" }, `${fmt.count(shown)} of ${fmt.plural(all, "file")}`),
    h(
      "button",
      {
        class: "btn btn--sm",
        type: "button",
        title: "List every file changed, Escape on the map",
        onClick: onAll,
      },
      "all files",
    ),
  );
}

/**
 * The files a conversation changed, read apart and again as its trace is:
 * as a map, then a row each in the order they were first changed, which
 * opens on the calls that changed it and what each changed. A box chosen
 * on the map has the list show its files alone, the one file open.
 * @param {{ slug: string, id: string, trace: TraceRead }} props
 */
export function ChangesTable({ slug, id, trace }) {
  const reading = useTracePart(api.changes, slug, id, trace);
  const [chosen, setChosen] = useState(/** @type {Chosen | null} */ (null));
  const { answer } = reading;
  if (!trace.changes.changes) return h(Empty, { text: "no file was changed" });
  if (!answer) return h(PartPending, { reading, label: "reading the changes" });
  const { made } = answer;
  const files = chosen ? answer.files.filter(chosen.has) : answer.files;
  const only = chosen && files.length === 1 ? files[0] : undefined;
  return [
    answer.files.length >= MAPPED_FROM
      ? h(FilesMap, {
          files: answer.files,
          chosen: chosen?.key ?? null,
          onChoose: (/** @type {MapBox | null} */ box) => setChosen(box && choiceOf(box)),
        })
      : null,
    chosen
      ? h(ChosenLine, {
          chosen,
          shown: files.length,
          all: answer.files.length,
          onAll: () => setChosen(null),
        })
      : null,
    // Drawn anew as another box is chosen, for its one file to be open
    h(
      Fragment,
      { key: chosen?.key ?? "" },
      heldRows({
        caption: "The files changed",
        rows: files,
        rowKey: (file) => file.path,
        sortBy: "last",
        descending: true,
        columns: FILE_COLUMNS,
        rowClass: (file) => wrongRow(file.failed ? "critical" : file.outside ? "warning" : null),
        detail: (file) => h(FileChanges, { file, slug, id, made, stale: reading.reload }),
        empty: "no file was changed",
        compact: true,
        openFirst: only ? [only.path] : undefined,
      }),
    ),
    answer.unlisted
      ? h(
          "p",
          { class: "unlisted" },
          `the first ${fmt.count(answer.files.length)} files are listed, ${fmt.plural(answer.unlisted, "call")} on others are not`,
        )
      : null,
  ];
}
