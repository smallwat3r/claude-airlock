// What a conversation changed, to look through: the files as a tree of
// their directories, and beside it each with all that was done to it as
// one diff, whichever calls did it (see reviewed.js). Of the whole
// conversation or of one turn. Over them, or over the tree beside them, a
// map of the files by how much changed in each (see treemap.js). Read
// apart from the trace, again as it is.

import { h } from "preact";
import { useEffect, useMemo, useRef, useState } from "preact/hooks";
import { api } from "../../api.js";
import { scopeOf } from "../../comments.js";
import { cx, scrollerOf, viewOf } from "../../dom.js";
import * as fmt from "../../format.js";
import { useAnswer, useKeptSwitch, useShownRow } from "../../hooks.js";
import { currentTurn, keepTurn } from "../../router.js";
import { useComments } from "../../components/commenting.js";
import { CommentBar } from "../../components/comments.js";
import { FilterInput } from "../../components/filter.js";
import { holdsAll, parseQuery, useFilter } from "../../components/search.js";
import { treeRows } from "../../components/tree.js";
import { choiceOf, FilesMap } from "../../components/treemap.js";
import { Empty, LinesChanged, Switch } from "../../components/ui.js";
import { PartPending, pathIn } from "../parts.js";
import { BecameLetter, boxId, FileReview } from "./reviewed.js";

/** @import { RefObject } from "preact" */
/** @import { Chosen, MapBox } from "../../components/treemap.js" */
/** @import { ProjectRef, ReviewAnswer, ReviewFile, ReviewTurn, TraceRead } from "../../types" */

// Where the reader's choice of two columns is kept
const SPLIT_KEY = "airlock-diff-split";
// Where that of the map beside the diffs is, and not over them
const BESIDE_KEY = "airlock-map-beside";
// The longest prompt of a turn its choice shows
const MOST_PROMPT = 70;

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
 * Bring a file of the review to the top of the view
 * @param {ReviewFile} file
 */
const goTo = (file) =>
  document.getElementById(boxId(file))?.scrollIntoView({ block: "start", behavior: "instant" });

/**
 * The file of the review being read: the last whose head is where the
 * heads are held as the page scrolls, or above it, the first before any is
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
      let read = held.firstElementChild;
      const head = read?.firstElementChild;
      if (!(head instanceof HTMLElement)) return;
      const heldAt = Number.parseFloat(getComputedStyle(head).top);
      const top = viewOf(scrollerOf(held)).top + heldAt + head.offsetHeight;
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
 * A file in the tree, which goes to its diff: what became of it, and the
 * lines changed. now: whether it is the one being read.
 * @param {{ file: ReviewFile, name: string, depth: number, now: boolean }} props
 */
function FileRow({ file, name, depth, now }) {
  return h(
    "button",
    {
      ref: useShownRow(now),
      class: cx("tree__file", now && "tree__file--now"),
      style: { "--depth": String(depth) },
      type: "button",
      title: file.path,
      "aria-current": now ? "true" : undefined,
      onClick: () => goTo(file),
    },
    h(BecameLetter, { file }),
    h("span", { class: "tree__name" }, name),
    h(LinesChanged, { file }),
  );
}

/**
 * The files of a review as a tree. now: the id of the box of the one being
 * read.
 * @param {{ rows: ReturnType<typeof reviewRows>, now: string | null }} props
 */
function ReviewTree({ rows, now }) {
  /** @param {ReturnType<typeof reviewRows>["inside"]} some */
  const drawn = (some) =>
    h(
      "ul",
      { class: "tree__list" },
      some.map(({ depth, name, path, item }) =>
        item
          ? h(
              "li",
              { key: path },
              h(FileRow, { file: item, name, depth, now: boxId(item) === now }),
            )
          : h(
              "li",
              {
                key: `${path}/`,
                class: "tree__dir",
                style: { "--depth": String(depth) },
                title: path,
              },
              `${name}/`,
            ),
      ),
    );
  return h(
    "nav",
    { class: "tree", "aria-label": "The files changed" },
    drawn(rows.inside),
    rows.outside.length
      ? [h("p", { class: "tree__title" }, "outside the project"), drawn(rows.outside)]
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
 * The lines added and removed in some files
 * @param {readonly ReviewFile[]} files
 */
const linesOf = (files) => ({
  added: files.reduce((sum, file) => sum + file.added, 0),
  removed: files.reduce((sum, file) => sum + file.removed, 0),
});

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
      h(LinesChanged, { file: linesOf(files) }),
    ),
    h(
      "span",
      { class: "review__acts" },
      hasMap(answer)
        ? h(Switch, {
            on: beside,
            label: "map beside",
            title: "The map of the files beside their diffs, not over them",
            onSwitch: onBeside,
          })
        : null,
      h(Switch, {
        on: split,
        label: "side by side",
        title: "The file as it was beside what it became",
        onSwitch: onSplit,
      }),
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
  const { free } = parseQuery(text);
  return files.filter(
    (file) =>
      (!chosen || chosen.has(file)) && holdsAll(pathIn(file.path, root).toLowerCase(), free),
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
  const [split, onSplit] = useKeptSwitch(SPLIT_KEY);
  const [beside, onBeside] = useKeptSwitch(BESIDE_KEY);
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
                slug,
                id,
                root,
                turn: answer.turn,
                made: answer.made,
                split,
                scope,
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
          `the first ${fmt.count(trace.changes.files)} files, ${fmt.plural(trace.changes.unlisted, "call")} on others left out`,
        )
      : null,
  );
}
