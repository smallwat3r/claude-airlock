// Where the page of a terminal starts (terminal.html). It is opened from
// the page of a session, which is named after the # of the address.

import "../guard.js";
import { h, render } from "preact";
import { followKeyboard } from "./keyboard.js";
import { TerminalPage } from "./page.js";
import { fontLoaded } from "./screen.js";

const root = document.getElementById("terminal");
if (root) {
  followKeyboard(root);
  const show = () =>
    render(h(TerminalPage, { id: decodeURIComponent(location.hash.slice(1)) }), root);
  await fontLoaded();
  window.addEventListener("hashchange", show);
  show();
}
