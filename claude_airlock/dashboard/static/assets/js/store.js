// What the pages share: the runs as the stream last said them, the latest
// activity of the running sessions, and whether the stream is open. Pages
// subscribe to what they show and are told when it changes.

// The most events of activity kept for the feed
const MOST_ACTIVITY = 300;

class Store {
  constructor() {
    this.runs = null;
    this.activity = [];
    // How many events of activity came, each given its number as its key
    this.seen = 0;
    this.notes = [];
    this.status = "connecting";
    this.listeners = new Map();
    // The name of each project by its slug, as the runs and the list of
    // projects said it
    this.names = new Map();
  }

  nameProjects(projects) {
    for (const project of projects) this.names.set(project.slug, project.name);
  }

  on(topic, listener) {
    if (!this.listeners.has(topic)) this.listeners.set(topic, new Set());
    this.listeners.get(topic).add(listener);
    return () => this.listeners.get(topic).delete(listener);
  }

  emit(topic, value) {
    for (const listener of this.listeners.get(topic) || []) {
      try {
        listener(value);
      } catch (problem) {
        console.error(problem);
      }
    }
  }

  setRuns(payload) {
    this.runs = payload;
    this.nameProjects(payload.runs.map((run) => run.project));
    if (payload.projects) this.nameProjects(payload.projects);
    this.emit("runs", payload);
  }

  addActivity(item) {
    this.seen += 1;
    item.seq = this.seen;
    this.activity.unshift(item);
    if (this.activity.length > MOST_ACTIVITY) this.activity.length = MOST_ACTIVITY;
    this.emit("activity", item);
  }

  addNote(note) {
    this.notes.unshift({ ...note, at: Date.now() / 1000 });
    this.notes.length = Math.min(this.notes.length, 50);
    this.emit("note", note);
  }

  setStatus(status) {
    if (status === this.status) return;
    this.status = status;
    this.emit("status", status);
  }
}

export const store = new Store();
