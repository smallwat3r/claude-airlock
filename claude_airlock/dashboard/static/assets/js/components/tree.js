// Paths as a tree of their directories, a row each in the order it is
// read: directories first, by name, a run of directories holding one
// directory alone as one row (src/app).

/**
 * A row of a tree: a directory with its name and the path to it, or an
 * item with the last part of its path. depth: how many directories it is
 * in.
 * @template T
 * @typedef {{ depth: number, name: string, path: string, item: T | null }} TreeRow
 */

/**
 * @template T
 * @typedef {{ dirs: Map<string, Dir<T>>, items: [string, T][] }} Dir
 */

/**
 * @template T
 * @returns {Dir<T>}
 */
const emptyDir = () => ({ dirs: new Map(), items: [] });

const names = new Intl.Collator("en", { numeric: true });

/**
 * The rows of a directory, those of its directories before its items
 * @template T
 * @param {Dir<T>} dir
 * @param {number} depth
 * @param {string} path With the slash after it, empty at the top
 * @returns {TreeRow<T>[]}
 */
function rowsOf(dir, depth, path) {
  const dirs = [...dir.dirs].sort(([one], [other]) => names.compare(one, other));
  const items = [...dir.items].sort(([one], [other]) => names.compare(one, other));
  return [
    ...dirs.flatMap(([first, held]) => {
      let name = first;
      let within = held;
      while (within.dirs.size === 1 && within.items.length === 0) {
        const [[next, deeper] = ["", within]] = within.dirs;
        name = `${name}/${next}`;
        within = deeper;
      }
      const to = `${path}${name}`;
      return [{ depth, name, path: to, item: null }, ...rowsOf(within, depth + 1, `${to}/`)];
    }),
    ...items.map(([name, item]) => ({ depth, name, path: `${path}${name}`, item })),
  ];
}

/**
 * Items as a tree by their paths: a path that starts with a slash is
 * under a directory of its own, the root
 * @template T
 * @param {readonly T[]} items
 * @param {(item: T) => string} pathOf
 * @returns {TreeRow<T>[]}
 */
export function treeRows(items, pathOf) {
  /** @type {Dir<T>} */
  const top = emptyDir();
  for (const item of items) {
    const parts = pathOf(item).split("/");
    const name = parts.pop() ?? "";
    let dir = top;
    for (const part of parts) {
      let next = dir.dirs.get(part);
      if (!next) {
        next = emptyDir();
        dir.dirs.set(part, next);
      }
      dir = next;
    }
    dir.items.push([name, item]);
  }
  return rowsOf(top, 0, "");
}
