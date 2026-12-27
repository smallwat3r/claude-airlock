// What is written on one page for the terminal of a session to have in
// the box it is written to from: left in the browser by the page that
// wrote it, and taken by the page of that terminal as it opens. Nothing
// is sent by it: the reader reads it there, changes it, and sends it.

import { keep, kept } from "./dom.js";

const KEY = "airlock-draft";
// How long one left waits for its terminal to be opened: the image of a
// session just started can have to be built first, its page is open by
// then
const WAITS_MS = 10 * 60 * 1000;

/**
 * Leave a text for the terminal of a page, by its address (see
 * link.terminal and link.started), the only one that waits
 * @param {string} page
 * @param {string} text
 */
export const leaveDraft = (page, text) => keep(KEY, JSON.stringify({ page, text, at: Date.now() }));

/**
 * Take the text left for the terminal of a page, empty where none was, or too long
 * ago: it is there once
 * @param {string} page
 * @returns {string}
 */
export function takeDraft(page) {
  try {
    const left = JSON.parse(kept(KEY) ?? "null");
    if (left?.page !== page || typeof left.text !== "string") return "";
    keep(KEY, null);
    return Date.now() - left.at < WAITS_MS ? left.text : "";
  } catch {
    return "";
  }
}
