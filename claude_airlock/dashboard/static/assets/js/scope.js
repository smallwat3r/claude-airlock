// The lifetime of a page: what it started (requests, observers, listeners
// of the store, timers) is ended with it when the reader goes elsewhere,
// so nothing of a page left behind keeps running or holds its elements.

export class Scope {
  constructor() {
    this.controller = new AbortController();
    this.endings = [];
    this.ended = false;
  }

  get signal() {
    return this.controller.signal;
  }

  // Have something ended with the page; ended at once if it already is
  add(ending) {
    if (this.ended) ending();
    else this.endings.push(ending);
    return ending;
  }

  observe(observer, ...targets) {
    for (const target of targets) observer.observe(target);
    this.add(() => observer.disconnect());
    return observer;
  }

  end() {
    if (this.ended) return;
    this.ended = true;
    this.controller.abort();
    for (const ending of this.endings.splice(0).reverse()) {
      try {
        ending();
      } catch (problem) {
        console.error(problem);
      }
    }
  }
}
