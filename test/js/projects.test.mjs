// How a project's page says a path (pathIn of views/projects.js): from
// the project where it is in it, whole in its title.

import assert from "node:assert/strict";
import { test } from "node:test";
import { pathIn } from "/assets/js/views/projects.js";

test("a path in the project is said from it, whole in its title", () => {
  assert.deepEqual(pathIn("/home/me/api/app/main.py", "/home/me/api"), {
    name: "app/main.py",
    title: "/home/me/api/app/main.py",
  });
  assert.deepEqual(pathIn("/home/me/api/app/main.py", "/home/me/api/"), {
    name: "app/main.py",
    title: "/home/me/api/app/main.py",
  });
});

test("a path outside it, or next to it under a longer name, is said whole", () => {
  assert.deepEqual(pathIn("/etc/hosts", "/home/me/api"), { name: "/etc/hosts" });
  assert.deepEqual(pathIn("/home/me/api-old/x.py", "/home/me/api"), {
    name: "/home/me/api-old/x.py",
  });
  assert.deepEqual(pathIn("/x.py", ""), { name: "/x.py" });
});
