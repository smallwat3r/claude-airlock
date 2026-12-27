// What a conversation changed, to look through: the files as a tree of
// their directories, and beside it what became of each, all that was done
// to it as one diff, whichever calls did it. Of the whole conversation or
// of one turn. Each diff is read as it comes near the view, and says the
// calls each hunk is of and why Claude made them. Over them, or over the
// tree beside them, a map of the files by how much changed in each (see
// treemap.js). Read apart from the trace, again as it is.

import { h } from "preact";
import { useCallback, useEffect, useMemo, useRef, useState } from "preact/hooks";
import { api, isStale } from "../../api.js";
import { scopeOf } from "../../comments.js";
import { cx, keep, kept, scrollerOf, showWithin, viewOf } from "../../dom.js";
import * as fmt from "../../format.js";
import { followQuery, turnQuery } from "../../filters.js";
import { memo, useAnswer, useNearEnd } from "../../hooks.js";
import { currentTurn, keepTurn, link } from "../../router.js";
import * as store from "../../store.js";
import { useCommenting, useComments } from "../../components/commenting.js";
import { CommentBar } from "../../components/comments.js";
import { Diff } from "../../components/diff.js";
import { FilterInput, useFilter } from "../../components/search.js";
import { treeRows } from "../../components/tree.js";
import { choiceOf, FilesMap } from "../../components/treemap.js";
import { CopyButton, Empty, ErrorState, Loading, PathSaid, Tag } from "../../components/ui.js";
import { Icon } from "../../icons.js";
import { EventsLink, PartPending, pathIn } from "../parts.js";

/** @import { RefObject } from "preact" */
/** @import { Comment } from "../../comments.js" */
/** @import { Chosen, MapBox } from "../../components/treemap.js" */
/** @import { FileChange, ProjectRef, ReviewAnswer, ReviewFile, ReviewHunk, ReviewPart, ReviewTurn, TraceRead, WholeReview } from "../../types" */

// What became of a file, as git says it in a letter, and whether there is
// one after it
const BECAME = Object.freeze({
  added: { letter: "A", said: "added", there: true },
  modified: { letter: "M", said: "modified", there: true },
  deleted: { letter: "D", said: "deleted", there: false },
  gone: { letter: "-", said: "made, then removed", there: false },
});
// The lines changed past which a diff is not shown before it is asked for
const LARGE = 800;
// The most lines a diff not read yet keeps room for, and the lines around
// its changes, about
const ROOM = Object.freeze({ most: 60, around: 8 });
// Where the reader's choice of two columns is kept
const SPLIT_KEY = "airlock-diff-split";
// Where that of the map beside the diffs is, and not over them
const BESIDE_KEY = "airlock-map-beside";
// The signs of the bar of a file's changes, as git draws one
const STAT_SIGNS = 5;
// How far under the top of the view a file is the one being read, in
// pixels
const READ_AT = 48;
// The longest prompt of a turn its choice shows
const MOST_PROMPT = 70;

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
 * The files of a review as its tree lists them: those of the project by
 * their directories, from the project itself, then those outside it
 * @param {readonly ReviewFile[]} files
 * @param {string} root Where the project is
 */
export function reviewRows(files, root) {
  /** @param {ReviewFile} file */
  const pathOf = (file) => pathIn(file.path, root);
  const inside = files.filter((file) => !file.outside);
  const outside = files.filter((file) => file.outside);
  return { inside: treeRows(inside, pathOf), outside: treeRows(outside, pathOf) };
}

/**
 * The files of a tree in its order
 * @param {ReturnType<typeof reviewRows>} rows
 */
const filesOf = ({ inside, outside }) =>
  [...inside, ...outside].flatMap(({ item }) => (item ? [item] : []));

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
const boxId = (file) => `review-${file.place}`;

/**
 * Bring a file of the review to the top of the view
 * @param {ReviewFile} file
 */
const goTo = (file) =>
  document.getElementById(boxId(file))?.scrollIntoView({ block: "start", behavior: "instant" });

/** @param {{ file: Pick<ReviewFile, "added" | "removed"> }} props */
function LinesChanged({ file }) {
  return h(
    "span",
    { class: "lines-changed" },
    file.added ? h("span", { class: "text-good" }, `+${fmt.count(file.added)}`) : null,
    file.removed ? h("span", { class: "text-critical" }, `-${fmt.count(file.removed)}`) : null,
  );
}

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
function BecameLetter({ file }) {
  const { letter, said } = BECAME[file.became];
  return h(
    "span",
    { class: `became became--${file.became}`, title: said },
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

/** @type {readonly ReviewPart[]} */
const NO_PARTS = Object.freeze([]);

/**
 * A file's diff once read, read as it is shown and again as more changed
 * it. madeRef: when the trace it is of was made, stale: what reads the
 * review again, for one of a trace made again since. comments: those on
 * it, scope: what new ones are kept by.
 * @param {{ file: ReviewFile, comments: readonly Comment[], scope: string, slug: string, id: string, turn: number | null, madeRef: RefObject<number>, split: boolean, calls: boolean, stale: () => void }} props
 */
function FileBody({ file, comments, scope, slug, id, turn, madeRef, split, calls, stale }) {
  const { place, changes, failed, last } = file;
  const { answer, problem, reload } = useAnswer(
    (signal) => api.reviewed(slug, id, place, { turn, made: madeRef.current }, signal),
    [slug, id, place, turn, changes, failed, last],
  );
  const old = isStale(problem);
  useEffect(() => {
    if (old) stale();
  }, [old]);
  const whole = answer?.file;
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
    if (problem && !old) return h(ErrorState, { problem, retry: reload });
    const lines = Math.min(ROOM.most, file.added + file.removed + ROOM.around);
    return h(
      "div",
      { class: "fdiff fdiff--reading", style: { "--lines": String(lines) } },
      h(Loading, { label: "reading the diff" }),
    );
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
 * @param {{ file: ReviewFile, comments: readonly Comment[], scope: string, root: string, slug: string, id: string, turn: number | null, madeRef: RefObject<number>, split: boolean, stale: () => void }} props
 */
function FileReviewed({ file, comments, scope, root, slug, id, turn, madeRef, split, stale }) {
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
              ? h(FileBody, { file, comments, scope, slug, id, turn, madeRef, split, calls, stale })
              : h("div", {
                  class: "fdiff fdiff--reading",
                  style: {
                    "--lines": String(Math.min(ROOM.most, file.added + file.removed + ROOM.around)),
                  },
                }),
        )
      : null,
  );
}

// Drawn again only as its own file changes, not for each word typed in
// the filter
const FileReview = memo(FileReviewed);

/**
 * The file of the review being read: the last whose head is at the top
 * of the view or above it, as the page scrolls, none before it does
 * @param {RefObject<HTMLElement | null>} list
 * @param {unknown} drawn What the list is drawn of, looked through again
 *   as it changes
 */
function useReadNow(list, drawn) {
  const [id, setId] = useState(/** @type {string | null} */ (null));
  useEffect(() => {
    let frame = 0;
    const look = () => {
      frame = 0;
      const held = list.current;
      if (!held || held.offsetParent === null) return;
      const top = viewOf(scrollerOf(held)).top + READ_AT;
      let read = held.firstElementChild;
      for (const one of held.children) {
        if (one.getBoundingClientRect().top > top) break;
        read = one;
      }
      setId(read?.id ?? null);
    };
    const later = () => {
      frame ||= requestAnimationFrame(look);
    };
    later();
    // Whatever box scrolls it: a scroll does not bubble, but is captured
    document.addEventListener("scroll", later, { capture: true, passive: true });
    return () => {
      document.removeEventListener("scroll", later, { capture: true });
      cancelAnimationFrame(frame);
    };
  }, [list, drawn]);
  return id;
}

/**
 * The files of a review as a tree, each going to its diff: what became of
 * it, and the lines changed
 * @param {{ rows: ReturnType<typeof reviewRows>, now: string | null }} props
 */
function ReviewTree({ rows, now }) {
  const current = useRef(/** @type {HTMLElement | null} */ (null));
  const tree = useRef(/** @type {HTMLElement | null} */ (null));
  // The file read kept in view, by the tree's own box alone
  useEffect(() => {
    const [box, row] = [tree.current, current.current];
    if (box && row) showWithin(box, row);
  }, [now]);
  /** @param {ReturnType<typeof reviewRows>["inside"]} some */
  const drawn = (some) =>
    some.map(({ depth, name, path, item }) => {
      const style = { "--depth": String(depth) };
      if (!item)
        return h("li", { key: `${path}/`, class: "tree__dir", style, title: path }, `${name}/`);
      const read = boxId(item) === now;
      return h(
        "li",
        { key: path },
        h(
          "button",
          {
            ref: read ? current : undefined,
            class: cx("tree__file", read && "tree__file--now"),
            style,
            type: "button",
            title: item.path,
            "aria-current": read ? "true" : undefined,
            onClick: () => goTo(item),
          },
          h(BecameLetter, { file: item }),
          h("span", { class: "tree__name" }, name),
          h(LinesChanged, { file: item }),
        ),
      );
    });
  return h(
    "nav",
    { class: "tree", ref: tree, "aria-label": "The files changed" },
    h("ul", { class: "tree__list" }, drawn(rows.inside)),
    rows.outside.length
      ? [
          h("p", { class: "tree__title" }, "outside the project"),
          h("ul", { class: "tree__list" }, drawn(rows.outside)),
        ]
      : null,
  );
}

/**
 * A prompt as the choice of a turn says it, cut to fit
 * @param {string} prompt
 */
const promptSaid = (prompt) =>
  prompt.length > MOST_PROMPT ? `${prompt.slice(0, MOST_PROMPT)}…` : prompt;

/**
 * The choice of what is shown: the whole conversation, or one of the
 * turns that changed a file
 * @param {{ turns: readonly ReviewTurn[], turn: number | null, onTurn: (turn: number | null) => void }} props
 */
function TurnChoice({ turns, turn, onTurn }) {
  const known = turn === null || turns.some((one) => one.n === turn);
  return h(
    "select",
    {
      class: "select",
      "aria-label": "The changes of",
      value: turn === null ? "" : String(turn),
      onChange: (/** @type {Event} */ event) => {
        const chosen = /** @type {HTMLSelectElement} */ (event.currentTarget).value;
        onTurn(chosen ? Number(chosen) : null);
      },
    },
    h("option", { value: "" }, "the whole session"),
    known ? null : h("option", { value: String(turn) }, `turn ${turn}`),
    turns.map(({ n, prompt }) =>
      h("option", { key: n, value: String(n) }, `turn ${n}  ${promptSaid(prompt)}`),
    ),
  );
}

/**
 * Whether the files of a review are drawn as a map: of one it would be one
 * box, which says nothing of its size
 * @param {ReviewAnswer} answer
 */
const hasMap = (answer) => answer.files.length > 1;

/**
 * What is over the files: what is shown and what it comes to, and how
 * it is shown
 * @param {{ answer: ReviewAnswer, files: readonly ReviewFile[], turn: number | null, onTurn: (turn: number | null) => void, split: boolean, onSplit: () => void, beside: boolean, onBeside: () => void }} props
 */
function ReviewBar({ answer, files, turn, onTurn, split, onSplit, beside, onBeside }) {
  return h(
    "div",
    { class: "review__bar" },
    h(TurnChoice, { turns: answer.turns, turn, onTurn }),
    h(
      "span",
      { class: "review__sum" },
      files.length === answer.files.length
        ? fmt.plural(files.length, "file")
        : `${fmt.count(files.length)} of ${fmt.plural(answer.files.length, "file")}`,
      h(LinesChanged, { file: answer }),
    ),
    h(
      "span",
      { class: "review__acts" },
      hasMap(answer)
        ? h(
            "button",
            {
              class: "btn btn--sm",
              type: "button",
              "aria-pressed": String(beside),
              title: "The map of the files beside their diffs, not over them",
              onClick: onBeside,
            },
            "map beside",
          )
        : null,
      h(
        "button",
        {
          class: "btn btn--sm",
          type: "button",
          "aria-pressed": String(split),
          title: "The file as it was beside what it became",
          onClick: onSplit,
        },
        "side by side",
      ),
    ),
  );
}

/**
 * The files a review shows: those of the box chosen on the map, whose
 * path holds every word typed
 * @param {readonly ReviewFile[]} files
 * @param {string} root Where the project is
 * @param {Chosen | null} chosen
 * @param {string} text
 */
export function filesShown(files, root, chosen, text) {
  const words = text.toLowerCase().split(/\s+/).filter(Boolean);
  return files.filter(
    (file) =>
      (!chosen || chosen.has(file)) &&
      words.every((word) => pathIn(file.path, root).toLowerCase().includes(word)),
  );
}

/**
 * What a conversation changed, in the turn its link names or in all of it
 * @param {{ slug: string, id: string, trace: TraceRead, project: ProjectRef }} props
 */
export function Review({ slug, id, trace, project }) {
  const root = project.path;
  const scope = scopeOf(slug, id);
  const { all, of: commentsOn } = useComments(scope);
  const [turn, setTurn] = useState(currentTurn);
  const [split, setSplit] = useState(() => kept(SPLIT_KEY) !== null);
  const [beside, setBeside] = useState(() => kept(BESIDE_KEY) !== null);
  const [chosen, setChosen] = useState(/** @type {Chosen | null} */ (null));
  const filter = useFilter("", { kept: false });
  const list = useRef(/** @type {HTMLDivElement | null} */ (null));
  // With the turn it is of: the files of the one before stay shown until
  // those of another are read, and their diffs are of theirs
  const reading = useAnswer(
    async (signal) => ({ ...(await api.review(slug, id, turn, signal)), turn }),
    [slug, id, turn, trace.made],
  );
  const { answer, reload } = reading;
  const madeRef = useRef(0);
  madeRef.current = answer?.made ?? 0;
  const files = useMemo(
    () => filesShown(answer?.files ?? [], root, chosen, filter.text),
    [answer, root, chosen, filter.text],
  );
  const rows = useMemo(() => reviewRows(files, root), [files, root]);
  const now = useReadNow(list, rows);
  if (!trace.changes.changes) return h(Empty, { text: "no file was changed" });
  if (!answer) return h(PartPending, { reading, label: "reading the changes" });
  /** @param {number | null} to */
  const onTurn = (to) => {
    setTurn(to);
    setChosen(null);
    keepTurn(to);
  };
  const onSplit = () => {
    keep(SPLIT_KEY, split ? null : "1");
    setSplit(!split);
  };
  const onBeside = () => {
    keep(BESIDE_KEY, beside ? null : "1");
    setBeside(!beside);
  };
  const map = hasMap(answer)
    ? h(FilesMap, {
        files: answer.files,
        chosen: chosen?.key ?? null,
        onChoose: (/** @type {MapBox | null} */ box) => setChosen(box && choiceOf(box)),
        column: beside,
      })
    : null;
  return h(
    "div",
    { class: "review" },
    h(ReviewBar, { answer, files, turn, onTurn, split, onSplit, beside, onBeside }),
    beside ? null : map,
    h(
      "div",
      { class: cx("review__main", beside && map && "review__main--map") },
      h(
        "div",
        { class: "review__side" },
        beside ? map : null,
        h(FilterInput, {
          filter,
          placeholder: "filter the files",
          label: "Filter the files changed",
        }),
        h(ReviewTree, { rows, now }),
      ),
      files.length
        ? h(
            "div",
            { class: "review__files", ref: list },
            filesOf(rows).map((file) =>
              h(FileReview, {
                key: `${answer.turn ?? ""} ${file.place}`,
                file,
                comments: commentsOn(file.path),
                scope,
                root,
                slug,
                id,
                turn: answer.turn,
                madeRef,
                split,
                stale: reload,
              }),
            ),
          )
        : h(Empty, { text: answer.files.length ? "no such file" : "no file was changed" }),
    ),
    h(CommentBar, {
      comments: all,
      project,
      conversation: id,
      pathOf: (path) => pathIn(path, root),
    }),
    trace.changes.unlisted
      ? h(
          "p",
          { class: "unlisted" },
          `the first ${fmt.count(trace.changes.files)} files are shown, ${fmt.plural(trace.changes.unlisted, "call")} on others are not`,
        )
      : null,
  );
}
