// The files a conversation changed, a row each: how many calls changed
// it, the lines they added and removed, how many failed, and when it was
// last changed. A row opens on its calls, each with when it came, in
// which turn, why Claude made it, and what it changed, read from its
// event as it is opened: the diff of an edit, or what a write put in the
// file. Read apart from the trace, again as it is (see Dashboard.changes
// of api.py).

import { h } from "preact";
import { useEffect, useState } from "preact/hooks";
import { api, isAbort } from "../api.js";
import * as fmt from "../format.js";
import { useAnswer } from "../hooks.js";
import { link } from "../router.js";
import { diffKind, followQuery, turnQuery } from "../components/events.js";
import { dataTable, wrongRow } from "../components/table.js";
import { Empty, ErrorState, Loading, Tag } from "../components/ui.js";
import { Failed, FailedCount } from "./parts.js";

/** @import { Column } from "../components/table.js" */
/** @import { ChangedFile, EventAnswer, FileChange, TraceRead } from "../types" */

// The lines of a call's event that say what it changed, by what each
// starts with: the diff of an edit, or what a write put in the file
const CHANGED = ["diff: ", "content: ", "source: "];
// The changes of a file whose diffs show as it opens, at most: past it,
// each shows on a click
const OPEN_AT_ONCE = 3;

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
 * What a call changed, as its event says it, read as it is shown
 * @param {{ change: FileChange, slug: string, id: string, made: number }} props
 */
function ChangeDiff({ change, slug, id, made }) {
  const [read, setRead] = useState(
    /** @type {{ answer: EventAnswer | null, problem: unknown }} */ ({
      answer: null,
      problem: null,
    }),
  );
  useEffect(() => {
    const controller = new AbortController();
    api.event(slug, id, change.i, made, controller.signal).then(
      (answer) => setRead({ answer, problem: null }),
      (problem) => {
        if (!isAbort(problem)) setRead({ answer: null, problem });
      },
    );
    return () => controller.abort();
  }, [slug, id, change.i, made]);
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
 * @param {{ change: FileChange, slug: string, id: string, made: number, open: boolean }} props
 */
function ChangeItem({ change, slug, id, made, open }) {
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
              "a",
              {
                class: "link",
                href: link.conversation(slug, id, turnQuery(change.turn), "events"),
                title: `The turn, in the events: ${turnQuery(change.turn)}`,
              },
              `turn ${change.turn}`,
            )
          : null,
        h(
          "a",
          {
            class: "link",
            href: link.conversation(slug, id, followQuery(change.link), "events"),
            title: `The call, in the events: ${followQuery(change.link)}`,
          },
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
      shown ? h(ChangeDiff, { change, slug, id, made }) : null,
    ),
  );
}

/**
 * The calls that changed a file, as its row opens, the first few showing
 * what they changed
 * @param {{ file: ChangedFile, slug: string, id: string, made: number }} props
 */
function FileChanges({ file, slug, id, made }) {
  const open = file.changes.length <= OPEN_AT_ONCE;
  return [
    h(
      "ol",
      { class: "changes" },
      file.changes.map((change) =>
        h(ChangeItem, { key: change.link || String(change.i), change, slug, id, made, open }),
      ),
    ),
    file.more
      ? h(
          "p",
          { class: "unlisted" },
          `the first ${fmt.count(file.changes.length)} calls are listed, ${fmt.count(file.more)} after them are not`,
        )
      : null,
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
 * The files a conversation changed, read apart and again as its trace is,
 * a row each in the order they were first changed, which opens on the
 * calls that changed it and what each changed
 * @param {{ slug: string, id: string, trace: TraceRead }} props
 */
export function ChangesTable({ slug, id, trace }) {
  const reading = useAnswer((signal) => api.changes(slug, id, signal), [slug, id, trace.made]);
  const { answer, problem, reload } = reading;
  if (!trace.changes.changes) return h(Empty, { text: "no file was changed" });
  if (!answer) {
    return problem
      ? h(Failed, { problem, retry: reload })
      : h(Loading, { label: "reading the changes" });
  }
  const { made } = answer;
  return [
    dataTable({
      caption: "The files changed",
      rows: answer.files,
      rowKey: (file) => file.path,
      sortBy: "last",
      descending: true,
      columns: FILE_COLUMNS,
      rowClass: (file) => wrongRow(file.failed ? "critical" : file.outside ? "warning" : null),
      detail: (file) => h(FileChanges, { file, slug, id, made }),
      empty: "no file was changed",
      compact: true,
    }),
    answer.unlisted
      ? h(
          "p",
          { class: "unlisted" },
          `the first ${fmt.count(answer.files.length)} files are listed, ${fmt.plural(answer.unlisted, "call")} on others are not`,
        )
      : null,
  ];
}
