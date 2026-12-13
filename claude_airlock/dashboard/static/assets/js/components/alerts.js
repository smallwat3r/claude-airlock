// What of a running session calls for a look at once, said in a corner
// for a while as the stream tells of it (see alerts.py): a request the
// egress proxy denied, a file of secrets a process opened, a session
// running low or out of something. Each leads to its session. A few at a
// time: the same is not said again for a while, and of a burst past the
// few, how many more came, once it is over. The reader can mute them,
// which is kept for the pages after, as the theme is.

import { signal } from "@preact/signals";
import { serverNow } from "../clock.js";
import { keep, kept } from "../dom.js";
import { EVENT_QUERY } from "../filters.js";
import * as fmt from "../format.js";
import { link } from "../router.js";
import { toast } from "./toasts.js";

/** @import { ActivityItem, LiveAlert } from "../types" */
/** @import { Tone } from "./ui.js" */

// Where the reader's choice is kept: only where it is not the default
const ALERTS_KEY = "airlock-alerts";
// How long one is said, in milliseconds
export const ALERT_MS = 8000;
// The most said within a while, how long that while is, and how long
// the same alert, of the same session, is not said again
export const MOST_SAID = 3;
export const BURST_MS = 10_000;
export const SAID_AGAIN_MS = 60_000;
// How long ago an event can have happened to be said, in seconds: the
// stream tells a page that opens of what came a little before
export const RECENT_SECONDS = 60;
// The most alerts whose time is kept, for each to be said again after a
// while: past it, those said longest ago are forgotten
const MOST_REMEMBERED = 500;

/** @type {Record<LiveAlert["kind"], Tone>} */
export const TONE = { denied: "critical", secret: "critical", health: "warning" };

// Whether alerts are said, as the reader last chose
export const alertsOn = signal(kept(ALERTS_KEY) !== "off");

// Say the alerts, or no longer, for this page and those after
export function switchAlerts() {
  const next = !alertsOn.value;
  alertsOn.value = next;
  keep(ALERTS_KEY, next ? null : "off");
  toast(next ? "alerts on" : "alerts muted");
}

/**
 * The page an alert leads to: its conversation, its run, or its project
 * where the stream knows neither
 * @param {ActivityItem} item
 */
export function alertHref(item) {
  if (item.conversation) return link.events(item.project, item.conversation, EVENT_QUERY.wrong);
  if (item.run) return link.run(item.run);
  return link.project(item.project);
}

/**
 * What decides of each alert the stream tells whether it is said: those
 * it holds back past the few of a burst are counted, for the count to be
 * said once the burst is over
 */
export class AlertGate {
  constructor() {
    /** When each alert was last said, by what it is and whose */
    /** @type {Map<string, number>} */
    this.said = new Map();
    /** When those said within the latest while were said */
    /** @type {number[]} */
    this.lately = [];
    this.held = 0;
  }

  /**
   * The alert of an event to say now, null for one to say nothing of
   * @param {ActivityItem} item
   * @param {number} at When it came, in milliseconds of the browser's clock
   * @param {number} now The dashboard's time, in seconds
   * @returns {LiveAlert | null}
   */
  take(item, at, now) {
    const alert = item.alert;
    if (!alert) return null;
    const happened = item.event.t;
    if (!Number.isFinite(happened) || now - happened > RECENT_SECONDS) return null;
    const key = `${item.run ?? item.project}\n${alert.kind}\n${alert.text}`;
    const last = this.said.get(key);
    if (last !== undefined && at - last < SAID_AGAIN_MS) return null;
    this.lately = this.lately.filter((when) => at - when < BURST_MS);
    if (this.lately.length >= MOST_SAID) {
      this.held += 1;
      return null;
    }
    this.lately.push(at);
    this.said.delete(key);
    this.said.set(key, at);
    if (this.said.size > MOST_REMEMBERED) {
      const oldest = this.said.keys().next().value;
      if (oldest !== undefined) this.said.delete(oldest);
    }
    return alert;
  }

  /** How many were held back since this was last asked */
  release() {
    const held = this.held;
    this.held = 0;
    return held;
  }
}

const gate = new AlertGate();
let releasing = false;

/**
 * Say what of an event the stream told calls for a look, if anything
 * @param {ActivityItem} item
 */
export function sayAlert(item) {
  if (!alertsOn.value) return;
  const alert = gate.take(item, Date.now(), serverNow());
  if (alert) {
    toast(alert.text, TONE[alert.kind], {
      ms: ALERT_MS,
      href: alertHref(item),
      title: "Open its session",
      copy: alert.host
        ? { text: alert.host, label: "copy host", done: `copied ${alert.host}, for the allowlist` }
        : null,
    });
  }
  if (!gate.held || releasing) return;
  releasing = true;
  setTimeout(() => {
    releasing = false;
    const held = gate.release();
    if (held && alertsOn.value) {
      toast(`${fmt.plural(held, "more alert")}, in the log`, "warning", {
        ms: ALERT_MS,
        href: link.overview("is:wrong"),
        title: "What went wrong, in the log of the overview",
      });
    }
  }, BURST_MS);
}
