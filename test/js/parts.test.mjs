// What several pages say of a run (views/parts.js): the command that
// reaches its trace from a terminal, whose every part a session can name
// is read whole by a shell, how gravely a place it reached went wrong,
// what a link into a conversation's events says, lists ranked, the
// time since: names, by the dashboard's clock, once for a filter's text,
// and how many of what was done went wrong.

import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { afterEach, mock, test } from "node:test";
import { toldAt } from "/assets/js/clock.js";
import { wrongRow } from "/assets/js/components/table.js";
import {
  eventsTitle,
  pathIn,
  placeGravity,
  ranked,
  runAsk,
  runAsker,
  shellQuoted,
  sinceOf,
  traceCommand,
  wrongAmong,
} from "/assets/js/views/parts.js";

// What a session can name a transcript, or a user a directory, that a
// shell would run, split or expand as it is
const HOSTILE = [
  "$(sh x)",
  "`sh x`",
  "a; sh x",
  "a && sh x",
  "a | sh x",
  "$HOME",
  "it's",
  "'; sh x; '",
  '"$(sh x)"',
  "two words",
  "a\nsh x",
  "*",
  "~",
  "-x",
  "a>b",
  "#x",
  "\\",
  "",
];

// Where the web project is, which its commands go to first
const WEB = "/home/me/code/web";

// What a POSIX shell makes of a script, with nothing on its PATH to run
const shell = (script) =>
  execFileSync("/bin/sh", ["-c", script], { encoding: "utf8", env: { PATH: "" } });

test("a shell reads a quoted text as the one word it is", () => {
  for (const text of HOSTILE) {
    const read = shell(`printf '%s\\n' ${shellQuoted(text)}`);
    assert.equal(read, `${text}\n`, JSON.stringify(text));
  }
});

test("a text a shell reads as it is stays as it is", () => {
  for (const text of ["70c0f35a", "/home/me/code/web", "a_b.c-d", "user@host:path", "a=b,c+d%"]) {
    assert.equal(shellQuoted(text), text);
  }
});

test("the command of a trace quotes the id a session gave its transcript", () => {
  assert.equal(
    traceCommand(WEB, "$(sh x)"),
    "cd /home/me/code/web && claude-airlock --trace '$(sh x)'",
  );
  assert.equal(
    traceCommand(WEB, "`id`;x'", " --follow"),
    "cd /home/me/code/web && claude-airlock --trace '`id`;x'\\''' --follow",
  );
});

test("the command of a trace names the first eight characters of an id, quoted after the cut", () => {
  assert.equal(
    traceCommand(WEB, "70c0f35a-59bc-456c-bdec-7c1aaf1450a6"),
    "cd /home/me/code/web && claude-airlock --trace 70c0f35a",
  );
  // Cut first, a quote would be left open by a cut after
  assert.equal(
    traceCommand(WEB, "1234567'$(sh x)"),
    "cd /home/me/code/web && claude-airlock --trace '1234567'\\'''",
  );
});

test("the command of a trace quotes the path of its project", () => {
  assert.equal(
    traceCommand("/home/me/it's $(x)", "70c0f35a"),
    "cd '/home/me/it'\\''s $(x)' && claude-airlock --trace 70c0f35a",
  );
});

test("the command of a conversation's trace as JSON names its project and its id, quoted", () => {
  assert.equal(
    traceCommand("/home/me/code/api", "70c0f35a-59bc-456c-bdec-7c1aaf1450a6", " --json"),
    "cd /home/me/code/api && claude-airlock --trace 70c0f35a --json",
  );
  assert.equal(
    traceCommand("/home/me/it's", "$(sh x)", " --json"),
    "cd '/home/me/it'\\''s' && claude-airlock --trace '$(sh x)' --json",
  );
});

test("a shell runs nothing of the command of a trace but cd and claude-airlock", () => {
  for (const id of HOSTILE) {
    const command = traceCommand(id, id);
    // The two programs stood in for by functions that say what they were
    // given: anything else the shell ran would fail, or write
    const script = `cd() { printf 'cd<%s>\\n' "$@"; }; claude_airlock() { printf 'arg<%s>\\n' "$@"; }; ${command.replace("claude-airlock", "claude_airlock")}`;
    assert.equal(
      shell(script),
      `cd<${id}>\narg<--trace>\narg<${id.slice(0, 8)}>\n`,
      JSON.stringify(id),
    );
  }
});

const place = (said) => ({ denied: 0, refused: 0, unanswered: 0, flagged: 0, ...said });

test("a place denied, refused or never answered went gravely wrong, one flagged less so", () => {
  assert.equal(placeGravity(place({ denied: 1 })), "critical");
  assert.equal(placeGravity(place({ refused: 3 })), "critical");
  assert.equal(placeGravity(place({ unanswered: 1 })), "critical");
  assert.equal(placeGravity(place({ flagged: 2 })), "serious");
  assert.equal(placeGravity(place({ flagged: 1, refused: 1 })), "critical");
  assert.equal(placeGravity(place({})), null);
});

test("a row that went wrong has its bar and its tint, of its gravity, one that did not neither", () => {
  assert.equal(wrongRow("critical"), "row--wrong row--critical");
  assert.equal(wrongRow("serious"), "row--wrong row--serious");
  assert.equal(wrongRow("warning"), "row--wrong row--warning");
  assert.equal(wrongRow(null), null);
  assert.equal(wrongRow(placeGravity(place({}))), null);
});

test("since: names a span back from now, today or a day, to the minute before it", () => {
  const now = new Date(2026, 11, 13, 15, 30, 42).getTime();
  const minute = (at) => Math.floor(at / 60000) * 60;
  assert.equal(sinceOf("2h", now), minute(now - 2 * 3600 * 1000));
  assert.equal(sinceOf("30m", now), minute(now - 30 * 60 * 1000));
  assert.equal(sinceOf("1w", now), minute(now - 7 * 86400 * 1000));
  assert.equal(sinceOf("today", now), new Date(2026, 11, 13).getTime() / 1000);
  assert.equal(sinceOf("2026-12-01", now), new Date(2026, 11, 1).getTime() / 1000);
});

test("since: of no time is none, and asks for nothing", () => {
  for (const word of ["", "2", "2y", "-2h", "2026-02-31", "2026-13-01", "yesterday", "1h2"]) {
    assert.equal(sinceOf(word), null, word);
  }
  const asked = runAsk("since:soon -since:2026-12-01 build");
  assert.equal(asked.since, null);
  assert.equal(asked.not_since, new Date(2026, 11, 1).getTime() / 1000);
  assert.deepEqual(asked.q, ["build"]);
});

test("a link into the events says what they are and the filter that finds them", () => {
  assert.equal(eventsTitle("The call", "link:7"), "The call, in the events: link:7");
  assert.equal(eventsTitle(undefined, "what:hook"), "In the events: what:hook");
  assert.equal(eventsTitle("Its events"), "Its events, in the events");
  assert.equal(eventsTitle(undefined), "In the events");
});

test("names and their counts are ranked the most first", () => {
  assert.deepEqual(ranked({ docker: 2, "ssh-agent": 5 }), [
    { name: "ssh-agent", count: 5 },
    { name: "docker", count: 2 },
  ]);
  assert.deepEqual(ranked({}), []);
});

// The browser's clock, stood still at a time of a day, and the
// dashboard's as its answers tell it, so many seconds ahead (see clock.js)
const BROWSER = new Date(2026, 11, 13, 15, 30, 30).getTime();
/** @param {number} ahead */
function dashboardAhead(ahead) {
  for (let answers = 0; answers < 10; answers += 1) toldAt(Date.now() / 1000 + ahead);
}

afterEach(() => {
  mock.timers.reset();
  dashboardAhead(0);
});

test("since: counts back from the dashboard's time, not the browser's", () => {
  mock.timers.enable({ apis: ["Date"], now: BROWSER });
  dashboardAhead(7200);
  const hourAgo = new Date(2026, 11, 13, 16, 30).getTime() / 1000;
  assert.equal(sinceOf("1h"), hourAgo);
  assert.equal(runAsk("since:1h").since, hourAgo);
  // Today is the day it is by the dashboard's time, in the browser's zone
  mock.timers.tick(8 * 3600 * 1000);
  assert.equal(sinceOf("today"), new Date(2026, 11, 14).getTime() / 1000);
});

test("a list of runs asks the same for a text however long it is shown, anew for a new text", () => {
  mock.timers.enable({ apis: ["Date"], now: BROWSER });
  const ask = runAsker();
  const first = ask("since:1d");
  assert.equal(first.since, new Date(2026, 11, 12, 15, 30).getTime() / 1000);
  // Ten minutes on, the list is read again as a session ends
  mock.timers.tick(600 * 1000);
  assert.equal(ask("since:1d"), first);
  const other = ask("since:1d build");
  assert.equal(other.since, new Date(2026, 11, 12, 15, 40).getTime() / 1000);
  assert.deepEqual(other.q, ["build"]);
  // Given again, it is a new text, its time taken then
  assert.notEqual(ask("since:1d"), first);
  assert.equal(ask("since:1d").since, other.since);
});

test("of what was done, how many went wrong is said with its number alone in red", () => {
  const said = wrongAmong(1234, "failed");
  assert.ok(Array.isArray(said));
  const [comma, number, how] = said;
  assert.equal(comma, ", ");
  assert.equal(number.props.class, "text-critical");
  assert.equal(number.props.children, "1,234");
  assert.equal(how, " failed");
  assert.equal(wrongAmong(0, "wrong"), null);
});

test("a path in the project is said from it", () => {
  assert.equal(pathIn("/home/me/api/app/main.py", "/home/me/api"), "app/main.py");
  assert.equal(pathIn("/home/me/api/app/main.py", "/home/me/api/"), "app/main.py");
});

test("a path outside it, or next to it under a longer name, is said whole", () => {
  assert.equal(pathIn("/etc/hosts", "/home/me/api"), "/etc/hosts");
  assert.equal(pathIn("/home/me/api-old/x.py", "/home/me/api"), "/home/me/api-old/x.py");
  assert.equal(pathIn("/x.py", ""), "/x.py");
});
