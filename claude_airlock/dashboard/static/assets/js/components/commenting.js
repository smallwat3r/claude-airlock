// What a view of code has to be commented on with: the comments of what it
// shows, by the file each is on, and of one file, where each shows and
// the box a new one is written in, under the lines picked for it.

import { h } from "preact";
import { useCallback, useMemo, useRef, useState } from "preact/hooks";
import {
  addComment,
  commentedOn,
  comments as allComments,
  linesNamed,
  pickedLines,
  placeOf,
  rewriteComment,
} from "../comments.js";
import { CommentBox, CommentShown } from "./comments.js";
import { hunkKey } from "./diff.js";

/** @import { ComponentChildren } from "preact" */
/** @import { Comment } from "../comments.js" */
/** @import { DiffPicked } from "./diff.js" */
/** @import { ReviewPart } from "../types" */

/** @type {readonly Comment[]} */
const NO_COMMENTS = Object.freeze([]);

/**
 * The comments of a scope, and those on each file of it, by its path: the
 * same list until one of them changes, for its file alone to be drawn
 * again
 * @param {string} scope
 */
export function useComments(scope) {
  const every = allComments.value;
  const last = useRef(/** @type {Map<string, Comment[]>} */ (new Map()));
  return useMemo(() => {
    const all = every.filter((one) => one.scope === scope);
    /** @type {Map<string, Comment[]>} */
    const byPath = new Map();
    for (const one of all) byPath.set(one.path, [...(byPath.get(one.path) ?? []), one]);
    for (const [path, some] of byPath) {
      const was = last.current.get(path);
      if (was && JSON.stringify(was) === JSON.stringify(some)) byPath.set(path, was);
    }
    last.current = byPath;
    return { all, of: (/** @type {string} */ path) => byPath.get(path) ?? NO_COMMENTS };
  }, [every, scope]);
}

/**
 * The comments on a diff, and the one being written: the lines picked for
 * it, what picks others, and what shows under each line of each hunk, by
 * the key of the hunk. lost: the comments on lines the diff has no more.
 * @param {{ parts: readonly ReviewPart[], path: string, comments: readonly Comment[], scope: string }} asked
 */
export function useCommenting({ parts, path, comments, scope }) {
  const [chosen, setChosen] = useState(/** @type {DiffPicked | null} */ (null));
  // Whether every line of it is picked, for the box to open under them,
  // and whether something is written in it, for a tap not to move it
  const [writing, setWriting] = useState(false);
  const [empty, setEmpty] = useState(true);
  const onPick = useCallback((/** @type {DiffPicked} */ picked, /** @type {boolean} */ done) => {
    setChosen(picked);
    setWriting(done);
    if (!done) setEmpty(true);
  }, []);
  const { under, lost } = useMemo(() => {
    /** @type {Map<string, Map<number, ComponentChildren[]>>} */
    const said = new Map();
    /** @type {ComponentChildren[]} */
    const without = [];
    /** @param {string} key @param {number} at @param {ComponentChildren} node */
    const put = (key, at, node) => {
      const held = said.get(key) ?? new Map();
      held.set(at, [...(held.get(at) ?? []), node]);
      said.set(key, held);
    };
    for (const comment of comments) {
      const node = h(CommentShown, {
        key: comment.id,
        comment,
        onRewrite: (text) => rewriteComment(comment.id, text),
      });
      const place = placeOf(parts, comment);
      if (place) put(hunkKey(place.part, place.hunk), place.at, node);
      else without.push(node);
    }
    if (chosen && writing) {
      const [part, index] = chosen.hunk.split(".").map(Number);
      const hunk = parts[part ?? 0]?.hunks[index ?? 0];
      const last = hunk && pickedLines(hunk.lines, chosen.picked).at(-1);
      if (hunk && last !== undefined) {
        const on = commentedOn(hunk, chosen.picked);
        const leave = () => {
          setChosen(null);
          setWriting(false);
          setEmpty(true);
        };
        put(
          chosen.hunk,
          last,
          h(CommentBox, {
            key: "new",
            on: linesNamed(on),
            onWritten: (text) => setEmpty(!text.trim()),
            onDone: (text) => {
              addComment({ scope, path, text, ...on });
              leave();
            },
            onLeave: leave,
          }),
        );
      }
    }
    return { under: said, lost: without };
  }, [parts, path, comments, scope, chosen, writing]);
  return { chosen, more: writing && empty, onPick, under, lost };
}
