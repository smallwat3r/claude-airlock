// The code of a project as it is on disk, to be read beside what its
// sessions did: its files as a tree of directories that open, found by
// their names, and the one chosen, whose lines can be commented on for a
// session to be told (see components/comments.js). Where the user has the
// dashboard given it, see CodeAnswer. Read again as the reader comes back
// to the page: sessions write it meanwhile.

import { h } from "preact";
import { useEffect, useMemo, useRef, useState } from "preact/hooks";
import { api, isMissing } from "../api.js";
import { scopeOf } from "../comments.js";
import { cx } from "../dom.js";
import * as fmt from "../format.js";
import { useAnswer, useShownRow, useTitle } from "../hooks.js";
import { Icon } from "../icons.js";
import { currentFile, link, pushFile } from "../router.js";
import { useCommenting, useComments } from "../components/commenting.js";
import { CommentBar } from "../components/comments.js";
import { FilterInput, holdsAll, parseQuery, useFilter } from "../components/search.js";
import { linesOf, Source, unchanged } from "../components/source.js";
import { treeRows } from "../components/tree.js";
import { CopyButton, Empty, PathSaid, useOpenRows } from "../components/ui.js";
import { NotFound } from "./locked.js";
import { Ago, PartPending } from "./parts.js";
import { ProjectHeader } from "./projects.js";

/** @import { Comment } from "../comments.js" */
/** @import { TreeRow } from "../components/tree.js" */
/** @import { CodeAnswer, CodeDir, CodeFile, Project } from "../types" */

/** @typedef {Extract<CodeAnswer, { state: "on" }>} CodeListed */

// The most files a search shows, the best of them
const MOST_FOUND = 200;
// What is shown of a project before a file is chosen, the first there is
const FIRST_SHOWN = ["README.md", "README.rst", "README.txt", "README"];

// Why a file is not shown, in words
/** @type {Readonly<Record<NonNullable<CodeFile["why"]>, string>>} */
const WHY = Object.freeze({
  gone: "there is no such file now",
  secret: "not shown, its name is one of files of secrets",
  git: "not shown, git's own files can hold a token",
  "not-plain": "not shown, it is a link, no plain file, or one hidden as holding secrets",
  closed: "the dashboard may not read it",
  binary: "not text",
});

/**
 * What was last read of the files of each project, and the directories
 * open in its tree, by its slug: a page is drawn anew as the reader goes
 * back to a file before
 * @type {Map<string, { answer: CodeListed | null, open: ReadonlySet<string> }>}
 */
const kept = new Map();

/** @param {string} slug */
function keptOf(slug) {
  const held = kept.get(slug) ?? { answer: null, open: new Set() };
  kept.set(slug, held);
  return held;
}

/**
 * The paths of the files listed
 * @param {readonly CodeDir[]} dirs
 */
export const pathsOf = (dirs) =>
  dirs.flatMap(({ path, files }) => (path ? files.map((name) => `${path}/${name}`) : files));

/**
 * The rows of a tree that show: those in no closed directory
 * @param {readonly TreeRow<string>[]} rows
 * @param {ReadonlySet<string>} open The directories open, by their paths
 */
export function openRows(rows, open) {
  /** @type {TreeRow<string>[]} */
  const shown = [];
  let within = Infinity;
  for (const row of rows) {
    if (row.depth > within) continue;
    within = row.item === null && !open.has(row.path) ? row.depth : Infinity;
    shown.push(row);
  }
  return shown;
}

/**
 * The directories a file is in, by the paths a tree has them under
 * @param {readonly TreeRow<string>[]} rows
 * @param {string} file
 */
export const dirsOver = (rows, file) =>
  rows.filter((row) => row.item === null && file.startsWith(`${row.path}/`)).map((row) => row.path);

/**
 * How well a path is what was typed, the less the better, null where it
 * does not hold every word: one whose name is a word or starts with one
 * first, then one whose name holds one, the shorter first
 * @param {string} path In lower case
 * @param {readonly string[]} words
 */
function distance(path, words) {
  if (!holdsAll(path, words)) return null;
  const name = path.slice(path.lastIndexOf("/") + 1);
  const last = words.at(-1) ?? "";
  const rank = name === last ? 0 : name.startsWith(last) ? 1 : name.includes(last) ? 2 : 3;
  return rank * 10_000 + path.length;
}

/**
 * The files found by what was typed, the nearest to it first
 * @param {readonly string[]} paths
 * @param {string} text
 */
export function filesFound(paths, text) {
  const { free } = parseQuery(text);
  return paths
    .flatMap((path) => {
      const far = distance(path.toLowerCase(), free);
      return far === null ? [] : [{ path, far }];
    })
    .sort((one, other) => one.far - other.far)
    .map(({ path }) => path);
}

/**
 * A file, by a link that shows it in the page
 * @param {{ slug: string, path: string, now: boolean, depth?: number, whole?: boolean, onOpen: (path: string) => void }} props
 */
function FileLink({ slug, path, now, depth = 0, whole = false, onOpen }) {
  return h(
    "a",
    {
      ref: useShownRow(now),
      class: cx("tree__file", !whole && "tree__file--within", now && "tree__file--now"),
      style: { "--depth": String(depth) },
      href: link.projectCode(slug, path),
      title: path,
      "aria-current": now ? "true" : undefined,
      onClick: (/** @type {MouseEvent} */ event) => {
        // In a tab of its own where the reader asks for one
        if (event.ctrlKey || event.metaKey || event.shiftKey) return;
        event.preventDefault();
        onOpen(path);
      },
    },
    h(
      "span",
      { class: "tree__name" },
      whole ? h(PathSaid, { path }) : path.slice(path.lastIndexOf("/") + 1),
    ),
  );
}

/**
 * The files of a project: its tree, or those found while something is
 * typed
 * @param {{ slug: string, listed: CodeListed, file: string, onOpen: (path: string) => void }} props
 */
function Files({ slug, listed, file, onOpen }) {
  const filter = useFilter("", { kept: false });
  const paths = useMemo(() => pathsOf(listed.dirs), [listed]);
  const rows = useMemo(() => treeRows(paths, (path) => path), [paths]);
  const { open, toggle, openAll } = useOpenRows([...keptOf(slug).open]);
  keptOf(slug).open = open;
  // The directories of the file shown are open as it is
  useEffect(() => {
    if (file) openAll(dirsOver(rows, file));
  }, [file, rows]);
  const typed = filter.text.trim();
  const found = useMemo(() => (typed ? filesFound(paths, typed) : []), [paths, typed]);
  const onKeyDown = (/** @type {KeyboardEvent} */ event) => {
    if (event.key !== "Enter" || !filter.typed.value.trim()) return;
    const [first] = filesFound(paths, filter.typed.value);
    if (first !== undefined) onOpen(first);
  };
  return h(
    "div",
    { class: "review__side" },
    h(
      "div",
      { class: "code-find", onKeyDown },
      h(FilterInput, { filter, placeholder: "find a file", label: "Find a file by its name" }),
    ),
    h(
      "nav",
      { class: "tree", "aria-label": "The files of the project" },
      typed
        ? [
            h(
              "ul",
              { class: "tree__list" },
              found
                .slice(0, MOST_FOUND)
                .map((path) =>
                  h(
                    "li",
                    { key: path, "data-row": "" },
                    h(FileLink, { slug, path, now: path === file, whole: true, onOpen }),
                  ),
                ),
            ),
            found.length > MOST_FOUND || !found.length
              ? h(
                  "p",
                  { class: "tree__note" },
                  found.length ? `${fmt.count(found.length - MOST_FOUND)} more` : "no such file",
                )
              : null,
          ]
        : h(
            "ul",
            { class: "tree__list" },
            openRows(rows, open).map(({ depth, name, path, item }) =>
              h(
                "li",
                { key: item === null ? `${path}/` : path, "data-row": "" },
                item === null
                  ? h(
                      "button",
                      {
                        class: "tree__file tree__file--dir",
                        style: { "--depth": String(depth) },
                        type: "button",
                        "aria-expanded": String(open.has(path)),
                        onClick: () => toggle(path),
                      },
                      h(Icon, { name: "chevron", className: "chevron" }),
                      h("span", { class: "tree__name" }, name),
                    )
                  : h(FileLink, { slug, path, now: path === file, depth, onOpen }),
              ),
            ),
          ),
      h(LeftOut, { listed }),
    ),
  );
}

/**
 * What the tree does not hold, none where it holds all there is
 * @param {{ listed: CodeListed }} props
 */
function LeftOut({ listed: { passed_over: passedOver, hidden, cut } }) {
  const said = [
    cut ? "too many files, those deepest are left out" : null,
    passedOver.length ? `without ${fmt.listed(passedOver)}` : null,
    hidden ? `${fmt.plural(hidden, "file")} of secrets not shown` : null,
  ].filter((line) => line !== null);
  return said.map((line) => h("p", { key: line, class: "tree__note" }, line));
}

/**
 * The text of a file, with the comments on it
 * @param {{ path: string, text: string, comments: readonly Comment[], scope: string }} props
 */
function FileText({ path, text, comments, scope }) {
  const parts = useMemo(() => unchanged(text), [text]);
  const { chosen, more, onPick, under, lost } = useCommenting({ parts, path, comments, scope });
  if (!text) return h("p", { class: "fdiff__note" }, "an empty file");
  return [
    lost.length ? h("div", { class: "dunder" }, lost) : null,
    h(Source, { parts, path, chosen, more, onPick, under }),
  ];
}

/**
 * A file of a project, read as it is shown and again with reads
 * @param {{ slug: string, path: string, comments: readonly Comment[], scope: string, reads: number }} props
 */
function FileShown({ slug, path, comments, scope, reads }) {
  const reading = useAnswer((signal) => api.codeFile(slug, path, signal), [slug, path, reads]);
  const { answer } = reading;
  const text = answer?.text ?? null;
  const lines = useMemo(() => (text === null ? 0 : linesOf(text).length), [text]);
  return h(
    "section",
    { class: "freview", "aria-label": path },
    h(
      "header",
      { class: "freview__head" },
      h("span", { class: "freview__name" }, h(PathSaid, { path })),
      h(CopyButton, { text: path, label: "Copy the path" }),
      answer && answer.why !== "gone" && answer.size
        ? h(
            "span",
            { class: "freview__end text-quiet" },
            text === null ? null : h("span", null, fmt.plural(lines, "line")),
            h("span", null, fmt.bytes(answer.size)),
            h(Ago, { epoch: answer.written }),
          )
        : null,
    ),
    h(
      "div",
      { class: "freview__body" },
      !answer
        ? h(PartPending, { reading, label: "reading the file" })
        : text === null
          ? h("p", { class: "fdiff__note" }, answer.why ? WHY[answer.why] : "not shown")
          : h(FileText, { path, text, comments, scope }),
      answer?.cut
        ? h("p", { class: "fdiff__note" }, "the start of a file too long to be shown whole")
        : null,
    ),
  );
}

/**
 * How many times the page was come back to, from another tab or window
 */
function useReturns() {
  const [returns, setReturns] = useState(0);
  useEffect(() => {
    const back = () => {
      if (!document.hidden) setReturns((count) => count + 1);
    };
    document.addEventListener("visibilitychange", back);
    return () => document.removeEventListener("visibilitychange", back);
  }, []);
  return returns;
}

/**
 * The files of a project and the one chosen
 * @param {{ project: Project, listed: CodeListed, reads: number }} props
 */
function Browser({ project, listed, reads }) {
  const { slug } = project;
  const scope = scopeOf(slug);
  const { all, of: commentsOn } = useComments(scope);
  const [chosen, setChosen] = useState(currentFile);
  const top = useRef(/** @type {HTMLDivElement | null} */ (null));
  const first = FIRST_SHOWN.find((name) =>
    listed.dirs.some(({ path, files }) => path === "" && files.includes(name)),
  );
  const file = chosen || first;
  /** @param {string} path */
  const onOpen = (path) => {
    pushFile(path);
    setChosen(path);
    top.current?.scrollIntoView({ block: "start" });
  };
  return h(
    "div",
    { class: "review review--code", ref: top },
    h(
      "div",
      { class: "review__main" },
      h(Files, { slug, listed, file: file ?? "", onOpen }),
      file
        ? h(FileShown, {
            key: file,
            slug,
            path: file,
            comments: commentsOn(file),
            scope,
            reads,
          })
        : h(Empty, { text: "choose a file" }),
    ),
    h(CommentBar, { comments: all, project, pathOf: (path) => path }),
  );
}

/** @type {Readonly<Record<"off" | "missing", { text: string, hint: string }>>} */
const NOT_SHOWN = Object.freeze({
  off: {
    text: "the dashboard is not given the code of your projects",
    hint: "CLAUDE_AIRLOCK_DASHBOARD_CODE=1 in ~/.config/claude-airlock/config shows it, read-only, once the dashboard is started again",
  },
  missing: {
    text: "the dashboard was not given the code of this project",
    hint: "it is as the next session starts, or claude-airlock --dashboard, which says why where it cannot be",
  },
});

/** @param {{ project: string }} props */
export function ProjectCode({ project: slug }) {
  const reads = useReturns();
  const reading = useAnswer((signal) => api.code(slug, signal), [slug, reads]);
  const { answer } = reading;
  const held = keptOf(slug);
  if (answer) held.answer = answer.state === "on" ? answer : null;
  const shown = answer ?? held.answer;
  useTitle(shown ? `${shown.project.name} code` : "code");
  if (!shown) {
    if (isMissing(reading.problem)) {
      return h(NotFound, {
        what: "project",
        hint: "it may be of another state directory",
        back: ["all projects", link.projects()],
      });
    }
    return h(PartPending, { reading, label: "reading the files" });
  }
  return [
    h(ProjectHeader, { project: shown.project, current: "code" }),
    shown.state === "on"
      ? h(Browser, { project: shown.project, listed: shown, reads })
      : h(Empty, NOT_SHOWN[shown.state]),
  ];
}
