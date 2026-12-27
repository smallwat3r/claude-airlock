// A session started from a page, in a project of the machine: --dashboard
// starts it on the host, and the browser goes on to its terminal (see
// terminal/page.js). By the key that types into the sessions: the
// dashboard refuses a browser without it, and says what to do. On the
// loopback, where no browser has it, the project is opened at the address
// that gives it, for the session to be started there.

import { h } from "preact";
import { useId } from "preact/hooks";
import { signal } from "@preact/signals";
import { api, Locked } from "../api.js";
import { leaveDraft } from "../drafts.js";
import { goLocked, link } from "../router.js";
import * as store from "../store.js";
import { toast } from "./toasts.js";
import { said } from "./ui.js";

// How long why a session was not started is shown: it says what to do
const REFUSED_MS = 15_000;

// Whether one is being started: no other is asked for meanwhile
const asking = signal(false);

/**
 * Start a session in a project and go to its terminal, or say why not.
 * From the loopback, go to the project where one can be: the address
 * starts none by itself, or any site could lead there to start one.
 * draft: what is to be in the box it is written to from. Whether it was
 * started.
 * @param {{ slug: string, name: string }} project
 * @param {string} [draft]
 */
export async function startSession({ slug, name }, draft = "") {
  if (asking.value) return false;
  const there = store.elsewhere();
  if (there) {
    location.assign(`${there}/${link.project(slug)}`);
    return false;
  }
  asking.value = true;
  toast(`starting a session in ${name}`);
  try {
    const { launcher } = await api.start(slug);
    const page = link.started(slug, launcher);
    if (draft) leaveDraft(page, draft);
    location.assign(page);
    return true;
  } catch (problem) {
    if (problem instanceof Locked) goLocked();
    else toast(`not started: ${said(problem)}`, "critical", { ms: REFUSED_MS });
    return false;
  } finally {
    asking.value = false;
  }
}

/**
 * The button that starts a session, beside what it waits for where the
 * host would not start one, none where the user has not turned that on
 * @param {{ onStart: () => void }} props
 */
export function StartButton({ onStart }) {
  const why = useId();
  const starts = store.runs.value?.host.starts ?? "off";
  if (starts === "off") return null;
  const down = starts === "down";
  const there = store.elsewhere();
  return [
    down
      ? h(
          "span",
          { class: "text-quiet", id: why },
          "needs claude-airlock ",
          h("span", { class: "nowrap" }, "--dashboard"),
          " running",
        )
      : null,
    h(
      "button",
      {
        type: "button",
        class: "btn btn--sm",
        disabled: down || asking.value,
        "aria-describedby": down ? why : undefined,
        title: there ? `Opens the project at ${there}, to start it there` : undefined,
        onClick: onStart,
      },
      asking.value ? "starting" : "new session",
    ),
  ];
}
