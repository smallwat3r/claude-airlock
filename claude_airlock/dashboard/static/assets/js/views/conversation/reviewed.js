// A file of the review of a conversation (see review.js): what became of
// it, the calls that changed it and why Claude made them, and all that was
// done to it as one diff, read as it comes near the view, on whose lines
// the reader comments.

import { h } from "preact";
import { useCallback, useEffect, useRef, useState } from "preact/hooks";
import { api, isStale } from "../../api.js";
import * as fmt from "../../format.js";
import { followQuery, turnQuery } from "../../filters.js";
import { memo, useAnswer, useNearEnd } from "../../hooks.js";
import { Icon } from "../../icons.js";
import { link } from "../../router.js";
import * as store from "../../store.js";
import { useCommenting } from "../../components/commenting.js";
import { Diff } from "../../components/diff.js";
import {
  CopyButton,
  ErrorState,
  LinesChanged,
  Loading,
  PathSaid,
  Tag,
} from "../../components/ui.js";
import { EventsLink, pathIn } from "../parts.js";

/** @import { ComponentChildren } from "preact" */
/** @import { Comment } from "../../comments.js" */
/** @import { FileChange, ReviewFile, ReviewHunk, ReviewPart, WholeReview } from "../../types" */

// What became of a file, as git says it in a letter, and whether there is
// one after it
const BECAME = Object.freeze({
  added: { letter: "A", said: "added", tone: "text-good", there: true },
  modified: { letter: "M", said: "modified", tone: "text-warning", there: true },
  deleted: { letter: "D", said: "deleted", tone: "text-critical", there: false },
  gone: { letter: "-", said: "made, then removed", tone: "text-quiet", there: false },
});
// The lines changed past which a diff is not shown before it is asked for
const LARGE = 800;
// The most lines a diff not read yet keeps room for, and the lines around
// its changes, about
const ROOM = Object.freeze({ most: 60, around: 8 });
// The signs of the bar of a file's changes, as git draws one
const STAT_SIGNS = 5;

/**
 * How much of what changed was added and removed, as so many signs, one
 * at least of each there is
 * @param {{ added: number, removed: number }} counts
 */
export function statSigns({ added, removed }) {
  const lines = added + removed;
  const signs = Math.min(lines, STAT_SIGNS);
  if (!added || !removed) return { added: added ? signs : 0, removed: removed ? signs : 0 };
  const share = Math.min(signs - 1, Math.max(1, Math.round((added / lines) * signs)));
  return { added: share, removed: signs - share };
}

/**
 * What is said over a part of a diff: why it does not go on from the one
 * before it, or does not say what it replaced
 * @param {readonly ReviewPart[]} parts
 * @param {number} at
 */
export function partNote(parts, at) {
  if (parts[at]?.rewritten) return "written whole over what it held, which was not recorded";
  if (at > 0) return "something else changed the file here, the lines after are of it since then";
  return null;
}

/**
 * Whether two hunks are of the same calls
 * @param {ReviewHunk} hunk
 * @param {ReviewHunk | undefined} before
 */
const sameCalls = (hunk, before) => before !== undefined && hunk.by.join() === before.by.join();

/**
 * The id of a file's box on the page, which its row of the tree goes to
 * @param {ReviewFile} file
 */
export const boxId = (file) => `review-${file.place}`;

/** @param {{ file: ReviewFile }} props */
function StatBar({ file }) {
  const { added, removed } = statSigns(file);
  return h(
    "span",
    { class: "stat-bar", "aria-hidden": "true" },
    h("span", { class: "text-good" }, "+".repeat(added)),
    h("span", { class: "text-critical" }, "-".repeat(removed)),
  );
}

/** @param {{ file: ReviewFile }} props */
export function BecameLetter({ file }) {
  const { letter, said, tone } = BECAME[file.became];
  return h(
    "span",
    { class: `became ${tone}`, title: said },
    h("span", { "aria-hidden": "true" }, letter),
    h("span", { class: "visually-hidden" }, said),
  );
}

/**
 * A call that changed a file: the turn it came in, a link to it in the
 * events, and why Claude made it
 * @param {{ call: FileChange, slug: string, id: string }} props
 */
function CallSaid({ call, slug, id }) {
  return h(
    "span",
    { class: "call-said" },
    call.turn
      ? h(EventsLink, { slug, id, q: turnQuery(call.turn), title: "The turn" }, `turn ${call.turn}`)
      : null,
    call.agent ? h("span", { class: "text-quiet" }, "subagent") : null,
    h(
      EventsLink,
      { slug, id, q: followQuery(call.link), title: "The call" },
      `${call.tool} ${call.link}`,
    ),
    call.failed ? h("span", { class: "text-critical" }, "failed") : null,
    call.failed === null ? h("span", { class: "text-quiet" }, "running") : null,
    call.why ? h("span", { class: "call-said__why", title: call.why }, call.why) : null,
  );
}

/**
 * Every call that changed a file, in the order they came, those that
 * failed among them
 * @param {{ file: WholeReview, slug: string, id: string }} props
 */
function CallsList({ file, slug, id }) {
  return h(
    "ol",
    { class: "review-calls" },
    Object.entries(file.calls).map(([at, call]) =>
      h(
        "li",
        { key: at },
        h("span", { class: "review-calls__time" }, fmt.time(call.t)),
        h(CallSaid, { call, slug, id }),
        call.failed ? null : h(LinesChanged, { file: call }),
      ),
    ),
  );
}

/**
 * What the diff of a file does not hold, in a line each
 * @param {WholeReview} file
 */
export function missingSaid(file) {
  return [
    file.unseen
      ? `${fmt.plural(file.unseen, "call")} changed it without a record of what changed`
      : null,
    file.left_out ? `${fmt.plural(file.left_out, "call")} on it left out, past what is kept` : null,
    !file.parts.length && !file.unseen && !file.left_out
      ? file.failed === file.changes
        ? "every call on it failed, nothing changed"
        : "nothing is left of what was changed"
      : null,
  ].filter((line) => line !== null);
}

/**
 * The box of a diff not read yet, as high as it is about to be
 * @param {{ file: ReviewFile, children?: ComponentChildren }} props
 */
function DiffRoom({ file, children }) {
  const lines = Math.min(ROOM.most, file.added + file.removed + ROOM.around);
  return h("div", { class: "fdiff fdiff--reading", style: { "--lines": String(lines) } }, children);
}

/** @type {readonly ReviewPart[]} */
const NO_PARTS = Object.freeze([]);

/**
 * What every file of a review is shown with: the conversation, where its
 * project is, the turn whose changes are shown, when the trace they are of
 * was made, whether the diffs are in two columns, what new comments are
 * kept by, and stale: what reads the review again, for a diff of a trace
 * made again since.
 * @typedef {{ slug: string, id: string, root: string, turn: number | null, made: number, split: boolean, scope: string, stale: () => void }} Shown
 */

/**
 * The diff of a file of a review, read as it is first shown and again as
 * more changed it. Refused as stale, the review is read again, then the
 * diff, of the trace that is of by then.
 * @param {ReviewFile} file
 * @param {Pick<Shown, "slug" | "id" | "turn" | "made" | "stale">} shown
 */
function useDiffOf(file, { slug, id, turn, made, stale }) {
  const { place, changes, failed, last } = file;
  const { answer, problem, reload } = useAnswer(
    (signal) => api.reviewed(slug, id, place, { turn, made }, signal),
    [slug, id, place, turn, changes, failed, last],
  );
  const old = isStale(problem);
  useEffect(() => {
    if (old) stale();
  }, [problem]);
  // Another each time the review is read, whatever it says of it
  useEffect(() => {
    if (old) reload();
  }, [file]);
  return { whole: answer?.file, problem: old ? null : problem, reload };
}

/**
 * A file's diff once read, with the comments on it. calls: whether every
 * call that changed it is listed over it.
 * @param {Shown & { file: ReviewFile, comments: readonly Comment[], calls: boolean }} props
 */
function FileBody({ file, comments, calls, ...shown }) {
  const { slug, id, split, scope } = shown;
  const { whole, problem, reload } = useDiffOf(file, shown);
  const parts = whole?.parts;
  const noteOf = useCallback(
    (/** @type {number} */ at) => {
      const note = parts && partNote(parts, at);
      return note ? h("p", { class: "fdiff__note" }, note) : null;
    },
    [parts],
  );
  const saidOf = useCallback(
    (/** @type {ReviewHunk} */ hunk, /** @type {ReviewHunk | undefined} */ before) =>
      sameCalls(hunk, before)
        ? null
        : hunk.by.map((at) => {
            const call = whole?.calls[at];
            return call ? h(CallSaid, { key: at, call, slug, id }) : null;
          }),
    [whole, slug, id],
  );
  const { chosen, more, onPick, under, lost } = useCommenting({
    parts: parts ?? NO_PARTS,
    path: file.path,
    comments,
    scope,
  });
  if (!whole) {
    if (problem) return h(ErrorState, { problem, retry: reload });
    return h(DiffRoom, { file }, h(Loading, { label: "reading the diff" }));
  }
  return [
    calls ? h(CallsList, { file: whole, slug, id }) : null,
    lost.length ? h("div", { class: "dunder" }, lost) : null,
    whole.parts.length
      ? h(Diff, {
          parts: whole.parts,
          path: file.path,
          split,
          noteOf,
          saidOf,
          chosen,
          more,
          onPick,
          under,
        })
      : null,
    missingSaid(whole).map((line) => h("p", { key: line, class: "fdiff__note" }, line)),
  ];
}

/**
 * A file of the review: its head, which stays in view over its diff and
 * folds it, then the diff, read once it is near the view
 * @param {Shown & { file: ReviewFile, comments: readonly Comment[] }} props
 */
function FileReviewed({ file, comments, ...shown }) {
  const { slug, root } = shown;
  const box = useRef(/** @type {HTMLElement | null} */ (null));
  const [near, setNear] = useState(false);
  const [open, setOpen] = useState(true);
  const [calls, setCalls] = useState(false);
  const [whole, setWhole] = useState(file.added + file.removed <= LARGE);
  useNearEnd(box, () => setNear(true));
  return h(
    "section",
    {
      ref: box,
      id: boxId(file),
      class: "freview",
      "aria-label": file.path,
      "data-row": "",
      "data-row-block": "start",
    },
    h(
      "header",
      { class: "freview__head" },
      h(
        "button",
        {
          class: "freview__name",
          type: "button",
          "aria-expanded": String(open),
          onClick: () => setOpen(!open),
        },
        h(Icon, { name: "chevron", className: "chevron" }),
        h(BecameLetter, { file }),
        h(PathSaid, { path: pathIn(file.path, root) }),
      ),
      h(CopyButton, { text: file.path, label: "Copy the path" }),
      file.outside ? h(Tag, { tone: "warning", title: "Outside the project" }, "outside") : null,
      h(
        "span",
        { class: "freview__end" },
        h(LinesChanged, { file }),
        h(StatBar, { file }),
        store.runs.value?.host.code && !file.outside && BECAME[file.became].there
          ? h(
              "a",
              {
                class: "btn btn--sm",
                href: link.projectCode(slug, pathIn(file.path, root)),
                title: "The whole file, as it is now",
              },
              "file",
            )
          : null,
        h(
          "button",
          {
            class: "btn btn--sm",
            type: "button",
            "aria-pressed": String(calls && open),
            title: "The calls that changed it",
            onClick: () => {
              setCalls(!(calls && open));
              setOpen(true);
              setWhole(true);
            },
          },
          fmt.plural(file.changes, "call"),
          file.failed ? h("span", { class: "text-critical" }, `${file.failed} failed`) : null,
        ),
      ),
    ),
    open
      ? h(
          "div",
          { class: "freview__body" },
          !whole
            ? h(
                "p",
                { class: "fdiff__note" },
                `${fmt.count(file.added + file.removed)} lines changed `,
                h(
                  "button",
                  { class: "btn btn--sm", type: "button", onClick: () => setWhole(true) },
                  "show the diff",
                ),
              )
            : near
              ? h(FileBody, { file, comments, calls, ...shown })
              : h(DiffRoom, { file }),
        )
      : null,
  );
}

// Drawn again only as its own file changes, not for each word typed in
// the filter
export const FileReview = memo(FileReviewed);
