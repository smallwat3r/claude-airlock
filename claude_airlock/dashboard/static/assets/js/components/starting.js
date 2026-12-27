// A session started from a page, in a project of the machine: --dashboard
// starts it on the host, and the browser goes on to its terminal (see
// terminal/page.js). By the key that types into the sessions: the
// dashboard refuses a browser without it, and says what to do.

import { h } from "preact";
import { useId } from "preact/hooks";
import { signal } from "@preact/signals";
import { api, Locked } from "../api.js";
import { goLocked, link } from "../router.js";
import * as store from "../store.js";
import { toast } from "./toasts.js";
import { said } from "./ui.js";

// How long why a session was not started is shown: it says what to do
const REFUSED_MS = 15_000;

// Whether one is being started: no other is asked for meanwhile
const asking = signal(false);

/**
 * Start a session in a project and go to its terminal, or say why not
 * @param {{ slug: string, name: string }} project
 */
export async function startSession({ slug, name }) {
  if (asking.value) return;
  asking.value = true;
  toast(`starting a session in ${name}`);
  try {
    const { launcher } = await api.start(slug);
    location.assign(link.started(slug, launcher));
  } catch (problem) {
    if (problem instanceof Locked) goLocked();
    else toast(`not started: ${said(problem)}`, "critical", { ms: REFUSED_MS });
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
        onClick: onStart,
      },
      asking.value ? "starting" : "new session",
    ),
  ];
}
