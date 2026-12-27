// The comments of the reader on lines of code (see comments.js): the box
// one is written in, one as it shows under its lines, and the bar that
// counts them and gives them to a session, as the text its terminal has
// ready: nothing goes to a session but by the reader, who sends it from
// there. To the running one that made the changes they go beside what it
// is at, and out of its context: asked aside, or handed to a subagent.
// Else to another of the project, to a new one, or to whatever else as a
// copy.

import { h } from "preact";
import { useEffect, useLayoutEffect, useRef, useState } from "preact/hooks";
import { linesNamed, markSent, MOST_COMMENT, promptOf, removeComments } from "../comments.js";
import { cx } from "../dom.js";
import { leaveDraft } from "../drafts.js";
import * as fmt from "../format.js";
import { link } from "../router.js";
import * as store from "../store.js";
import { startSession } from "./starting.js";
import { copySaying } from "./toasts.js";

// How long the way to a terminal is shown once a prompt for it was copied
const COPIED_MS = 15_000;

/** @import { TargetedKeyboardEvent } from "preact" */
/** @import { Comment } from "../comments.js" */
/** @import { ProjectRef, Run } from "../types" */

/**
 * The box a comment is written in, focused as it opens. on: the lines it
 * is of, in words. onWritten: told of what is in it as it is typed.
 * @param {{ on: string, text?: string, onWritten?: (text: string) => void, onDone: (text: string) => void, onLeave: () => void }} props
 */
export function CommentBox({ on, text = "", onWritten, onDone, onLeave }) {
  const [written, setWritten] = useState(text);
  const box = useRef(/** @type {HTMLTextAreaElement | null} */ (null));
  // As it is drawn, for no key to go to the page before, and again as
  // other lines are picked, by a tap that took it
  useLayoutEffect(() => box.current?.focus({ preventScroll: true }), [on]);
  // Its place moves as more lines are picked: in view wherever it goes
  useEffect(() => box.current?.closest(".cbox")?.scrollIntoView({ block: "nearest" }), [on]);
  const done = () => {
    if (written.trim()) onDone(written.trim());
  };
  return h(
    "div",
    { class: "cbox" },
    h("textarea", {
      ref: box,
      class: "cbox__text",
      rows: 3,
      maxLength: MOST_COMMENT,
      value: written,
      placeholder: "what to say to the session about it",
      "aria-label": on ? `Comment on ${on}` : "Comment",
      onInput: (/** @type {{ currentTarget: HTMLTextAreaElement }} */ { currentTarget }) => {
        setWritten(currentTarget.value);
        onWritten?.(currentTarget.value);
      },
      onKeyDown: (/** @type {TargetedKeyboardEvent<HTMLTextAreaElement>} */ event) => {
        if (event.key === "Escape") {
          event.preventDefault();
          onLeave();
        } else if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
          event.preventDefault();
          done();
        }
      },
    }),
    h(
      "div",
      { class: "cbox__foot" },
      h("span", { class: "cbox__on" }, on),
      h("button", { class: "btn btn--sm", type: "button", onClick: onLeave }, "cancel"),
      h(
        "button",
        {
          class: "btn btn--sm btn--main",
          type: "button",
          disabled: !written.trim(),
          title: "Keep it with the others, to be sent together (ctrl enter)",
          onClick: done,
        },
        text ? "save" : "add",
      ),
    ),
  );
}

/**
 * A comment as it shows with the code, to be written again or removed
 * @param {{ comment: Comment, onRewrite: (text: string) => void }} props
 */
export function CommentShown({ comment, onRewrite }) {
  const [writing, setWriting] = useState(false);
  const on = linesNamed(comment);
  if (writing) {
    return h(CommentBox, {
      on,
      text: comment.text,
      onDone: (text) => {
        onRewrite(text);
        setWriting(false);
      },
      onLeave: () => setWriting(false),
    });
  }
  return h(
    "div",
    { class: cx("comment", comment.sent && "comment--sent") },
    h("p", { class: "comment__text" }, comment.text),
    h(
      "div",
      { class: "comment__foot" },
      h("span", { class: "cbox__on" }, on, comment.sent ? " · sent" : null),
      h(
        "button",
        { class: "btn btn--sm", type: "button", onClick: () => setWriting(true) },
        "edit",
      ),
      h(
        "button",
        { class: "btn btn--sm", type: "button", onClick: () => removeComments([comment.id]) },
        "remove",
      ),
    ),
  );
}

/**
 * Where comments can go: the running session of a conversation first,
 * then the others of its project, each whose terminal shows
 * @param {readonly Run[]} runs
 * @param {string} slug
 * @param {string} conversation
 */
export function sessionsFor(runs, slug, conversation) {
  const open = runs.filter(
    (run) => run.project.slug === slug && run.status === "running" && run.terminal !== null,
  );
  /** @param {Run} run */
  const isOwn = (run) => conversation !== "" && run.conversation?.id === conversation;
  return { own: open.find(isOwn) ?? null, others: open.filter((run) => !isOwn(run)) };
}

/**
 * What a prompt of comments starts with, by who is given it. aside: a
 * session asked beside its conversation, which neither the question nor
 * the answer is added to. agent: the same session, for a subagent of it to
 * do. other: another session, or whoever a copy is given to. changes:
 * whether they are on what a conversation changed, and not on code as it
 * is, whoever made it so.
 * @param {"aside" | "agent" | "other"} given
 * @param {boolean} changes
 */
export function headingOf(given, changes) {
  const what = changes ? "the changes you made" : "this code";
  if (given === "aside") return `/btw About ${what}:`;
  if (given === "agent")
    return `Give this to a subagent and go on with what you are doing. It is about ${what}:`;
  return changes ? "About these changes to the project:" : "About this code:";
}

/** @typedef {Parameters<typeof headingOf>[0]} Given */

/**
 * The bar of the comments on what a page shows, none without any: how
 * many are to be sent, where to, and the way to copy or remove them.
 * changes: whether they are on the changes of a conversation, by its id.
 * @param {{ comments: readonly Comment[], project: ProjectRef, conversation?: string, pathOf: (path: string) => string }} props
 */
export function CommentBar({ comments, project, conversation = "", pathOf }) {
  const payload = store.runs.value;
  if (!comments.length) return null;
  const left = comments.filter((one) => !one.sent);
  const { own, others } = sessionsFor(payload?.runs ?? [], project.slug, conversation);
  const starts = payload?.host.starts ?? "off";
  // A terminal shown at another address takes no draft left at this one
  const there = store.elsewhere();
  const changes = conversation !== "";
  // Of code as it is, the one session there is to ask is asked aside too
  const beside = own ?? (!changes && others.length === 1 ? (others[0] ?? null) : null);
  /** @param {Given} given */
  const prompt = (given) => promptOf(headingOf(given, changes), left, pathOf);
  const ids = left.map((one) => one.id);
  /** @param {Run} run @param {Given} given */
  const give = async (run, given) => {
    const page = link.terminal(run.id);
    if (there) {
      const how = { href: page, title: `Opens it at ${there}`, ms: COPIED_MS };
      if (await copySaying(prompt(given), "copied: open the terminal to paste it", how))
        markSent(ids);
      return;
    }
    leaveDraft(page, prompt(given));
    markSent(ids);
    location.assign(page);
  };
  const start = async () => {
    if (await startSession(project, prompt("other"))) markSent(ids);
  };
  const copy = async () => {
    if (await copySaying(prompt("other"), "copied as a prompt")) markSent(ids);
  };
  /** @param {string} label @param {string} title @param {() => void} act @param {boolean} [main] */
  const button = (label, title, act, main = false) =>
    h(
      "button",
      {
        class: cx("btn btn--sm", main && "btn--main"),
        type: "button",
        title,
        disabled: !left.length,
        onClick: act,
      },
      label,
    );
  const READY = there
    ? "Copies it, for you to paste in its terminal"
    : "Opens its terminal with this written, for you to send";
  return h(
    "div",
    { class: "cbar", role: "group", "aria-label": "Your comments" },
    h(
      "span",
      { class: "cbar__said" },
      fmt.plural(left.length || comments.length, "comment"),
      left.length ? null : " sent",
    ),
    h(
      "span",
      { class: "cbar__acts" },
      beside
        ? [
            button(
              "ask aside",
              `With /btw, beside the conversation and not added to it. ${READY}`,
              () => give(beside, "aside"),
              true,
            ),
            button(
              "to a subagent",
              `For the session to hand over and go on with its work. ${READY}`,
              () => give(beside, "agent"),
            ),
          ]
        : null,
      others.map((run) =>
        h(
          "span",
          { key: run.id },
          button(`to ${run.container}`, READY, () => give(run, "other")),
        ),
      ),
      starts === "up" && !there ? button("to a new session", READY, start, !beside) : null,
      button("copy", "Copy them as a prompt", copy),
      h(
        "button",
        {
          class: "btn btn--sm",
          type: "button",
          onClick: () => removeComments(comments.map((one) => one.id)),
        },
        "remove all",
      ),
    ),
  );
}
