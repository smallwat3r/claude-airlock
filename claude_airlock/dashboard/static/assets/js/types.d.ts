// What each route of the dashboard's API answers, under /api/v1, as the
// server builds it (see claude_airlock/dashboard/api.py). Times are
// seconds since the epoch, a length of time seconds, a size bytes. A list
// given a page at a time says how many of all the query took (total), how
// many there are in all (all) and where the page starts (offset).

/** A map of counts keyed by names. */
export type Counts = Record<string, number>;

/** An object with nothing in it, what a trace that could not be made holds. */
export type Empty = Record<string, never>;

/** What every failure is answered with, whatever its status. */
export interface ErrorAnswer {
  error: string;
  /**
   * Of a route of a conversation, with a 503 and a Retry-After in
   * seconds: its trace is still being read, and is there, or nearer, to
   * who asks again then.
   */
  reading?: true;
  /** Of .../events/{i}, with a 409: when the trace there is now was made. */
  made?: number;
}

/** What the dashboard is: GET /meta. */
export interface Meta {
  /** The version of claude-airlock. */
  version: string;
  /** When the dashboard started. */
  started: number;
}

/** What became of a run: its container runs, its launcher noted it over, it is over without its launcher noting so, or docker did not say. */
export type RunStatus = "running" | "ended" | "cut-short" | "unknown";

/** Who did something: a subagent of Claude's is agent, the container as a whole sandbox. */
export type Who = "user" | "claude" | "agent" | "sandbox";

/** How much of an event tells of something gone wrong: none, the lines among its alerts, or every line. */
export type Wrong = 0 | 1 | 2;

/** A proxy the sessions share, as docker lists it. */
export interface ProxyContainer {
  /** Docker's state of it: running, exited and the like. */
  state: string;
  /** What docker writes of it for people, Up 2 hours. */
  status: string;
}

/** The host of a runs payload: whether docker answered, the shared proxies and the state directory. */
export interface Host {
  /** Why is empty when docker answered. */
  docker: { answered: boolean; why: string };
  /** The proxies by name, null when docker could not list them. */
  proxies: Record<string, ProxyContainer> | null;
  /** The name of the egress proxy's container. */
  egress_proxy: string;
  state_dir: string;
  version: string;
  /** Whether the dashboard is given the code of the projects */
  code: boolean;
  /**
   * Whether a session can be started from the dashboard: off where the user
   * has not turned that on, down where no --dashboard runs on the host to
   * do it.
   */
  starts: "off" | "down" | "up";
  /** The address sessions are typed into and started from, empty where none are. */
  terminals_at: string;
}

/** What the runs of the last day come to, of those whose figures were made. */
export interface Totals {
  running: number;
  projects: number;
  /** Projects with a run in the last day. */
  active_projects: number;
  runs_day: number;
  cost_day: number;
  calls_day: number;
  failed_day: number;
  prompts_day: number;
  /** Runs of the last day whose figures are not made yet, left out of the sums. */
  partial: number;
  /** Events of the running runs that told of something wrong, as the live feed saw them. */
  alerts_live: number;
}

/** The project of a run. */
export interface ProjectRef {
  slug: string;
  /** The last part of its path. */
  name: string;
  path: string;
}

/** A project, with what its runs come to. */
export interface Project extends ProjectRef {
  runs: number;
  running: number;
  /** When a run of it was last known to be there, now while one runs, null for a project without runs. */
  last: number | null;
  cut_short: number;
}

/** A conversation as a list says it, each text empty for none known. */
export interface ConversationRef {
  /** The id of its transcript. */
  id: string;
  title: string;
  /** Its latest prompt as shown. */
  latest: string;
  /** The git branch it was last on. */
  branch: string;
  /** When it last did something, null when it says nowhere. */
  last: number | null;
  /** How long its transcript is. */
  bytes: number;
  /** Whether its transcript was read whole. */
  whole: boolean;
  /** Whether its transcript was removed, only the launcher's copy of it left. */
  removed: boolean;
  /** Whether a page can open it by its id: one that cannot is shown by --trace alone. */
  opens: boolean;
}

/** What the steps of the model used. */
export interface Tokens {
  out: number;
  in: number;
  /** Of those in, those read from the cache. */
  cached: number;
  /** Over how many steps of the model. */
  steps: number;
}

/** What a conversation's transcripts come to, as a list says it. */
export interface Figures {
  prompts: number;
  calls: number;
  failed: number;
  /** Calls that were not let run. */
  refused: number;
  tokens: Tokens;
  /** In dollars, null when Claude Code does not say. */
  cost: number | null;
  /** How many subagents did something. */
  agents: number;
  /** When its transcript was last written, null when no entry says. */
  last: number | null;
}

/** The figures of a conversation as a list says them. */
export interface ListedFigures extends Figures {
  /** Whether they are of a part of its transcripts alone, the rest past what the dashboard reads of them. */
  cut: boolean;
}

/**
 * A conversation of a project or of a run, with its figures. A row of
 * /projects/{slug}/conversations has live, one of a run's
 * all_conversations has not.
 */
export interface ConversationRow extends ConversationRef {
  /** Null until they are made, a page is told once they are. */
  figures: ListedFigures | null;
  /** Whether a running session of the project may still write to it. */
  live?: boolean;
}

/** How the sandbox of a run was started, as its launcher noted it. */
export interface Started {
  /** The runtime as named to the user, gVisor (runsc). */
  runtime: string;
  image: string;
  /** The limits as they were set, each as docker reads it. */
  memory: string;
  pids: string;
  /** Empty for all of the machine's CPUs. */
  cpus: string;
  net_filter: boolean;
  /** Whether the user is asked about a host the filter does not allow. */
  net_ask: boolean;
  /** What the launcher records of the session from outside it. */
  recorded: string[];
  /** What is open to the session that is closed by default, ssh-agent, docker:ps... */
  open: string[];
  /** What is mounted next to the project, (ro) after a read-only one. */
  dirs: string[];
  plugins: string[];
  /** The language servers of the image. */
  servers: string[];
  /** Where the model's API is besides Anthropic's. */
  model_hosts: string[];
  /** The settings its environment held it to that the config file does not, NAME=value each. */
  tightened: string[];
  network: "open" | "filtered" | "filtered, asks";
  /** The limits said for people, memory 4g, processes 512, all CPUs. */
  limits: string;
}

/** A point of the series of a session's health, each figure null where the sample had none. */
export interface HealthPoint {
  t: number;
  /** Bytes used and the limit. */
  memory: number | null;
  memory_limit: number | null;
  /** Processes and their limit. */
  pids: number | null;
  pids_limit: number | null;
  /** CPU in percent of one CPU. */
  cpu: number | null;
  /** The CPUs it may use, null for all. */
  cpus: number | null;
  /** The percent of the time something waited for memory. */
  stalled: number | null;
  /** What came near a limit, empty for nothing. */
  flagged: string;
}

/** An event as a list of them gives it, its first lines alone. */
export interface TraceEvent {
  /** Its place in the trace, -1 for one of the stream or of a run's live.latest. */
  i: number;
  t: number;
  who: Who;
  /** The kind of event (prompt, step, net, health...) or the tool of a call, in small letters. */
  what: string;
  /** Whether it is the call of a tool. */
  call: boolean;
  wrong: Wrong;
  /** What ties it to the events of the same call, connection or subagent (7, a3.7, a3, n2, n2.8), empty for none. */
  link: string;
  /** What a filter follows it by (link:VALUE), the call it is or ran under or its connection, empty for none or where that would show it alone. Of a trace's list alone. */
  follow?: string;
  /** True where its link ties it to no other event, absent otherwise. Of a trace's list alone. */
  alone?: boolean;
  /** Which part of a connection it is (open, close, left open, so far, upload, answer, or refused and no answer as it is followed), empty for none. */
  part: string;
  lines: string[];
  /** How many lines it has past those given, those the dashboard does not keep among them. */
  more_lines: number;
  /** The places in lines of those that tell of something wrong. */
  alerts: number[];
  /** True where what it is of failed, a call or the run of a hook, absent otherwise. */
  failed?: boolean;
}

/** What the live feed saw of a running run. */
export interface Live {
  /** The latest points of its health, the oldest first. */
  health: HealthPoint[];
  /** Its latest event that is no sample of health, null before one came. */
  latest: TraceEvent | null;
  /** How many events the feed saw of it. */
  events: number;
  /** Of those, how many told of something wrong. */
  wrong: number;
}

/** A run: one sandbox of a project, from its start to its end. */
export interface Run {
  /** Its project's slug, its container and its start in milliseconds, joined by ~. */
  id: string;
  project: ProjectRef;
  container: string;
  status: RunStatus;
  start: number;
  /** Null for a run not noted over: running, unknown, or cut short without a note. */
  over: number | null;
  /** Null where the record has no note of its start. */
  started: Started | null;
  /** The process id of the launcher, null unless docker lists its container. */
  launcher: number | null;
  /** Its own conversation, null for a run without any. */
  conversation: ConversationRef | null;
  /** How many conversations are the run's. */
  conversations: number;
  /** How many transcripts its launcher saw written, 0 where it noted none. */
  written: number;
  /** Of its own conversation, null without one or until they are made. */
  figures: ListedFigures | null;
  /** Null unless the live feed saw it running. */
  live: Live | null;
  /** The process id of its launcher, where that shows its terminal. */
  terminal: number | null;
}

/** POST /sessions: the process id of the launcher of the session started. */
export interface StartAnswer {
  launcher: number;
}

/** The keys the page of a terminal has a button for, as tmux names them. */
export type TerminalKey =
  "Escape" | "C-c" | "Tab" | "BTab" | "Enter" | "Up" | "Down" | "Left" | "Right";

/** What the page of a terminal asks of it, see remote/wire.py. */
export type TerminalAsked =
  | { type: "keys"; text: string }
  | { type: "key"; key: TerminalKey }
  | { type: "paste"; text: string }
  | { type: "fit"; size: [number, number] | null };

/** A line of what it is told: its view first, bytes as base64. */
export type TerminalTold =
  | { view: string }
  | { screen: string; size: [number, number] }
  | { out: string }
  | { over: string };

/** What a terminal is of, as its page says it. */
export interface TerminalWork {
  /** The name of its project. */
  project: string;
  title: string;
  /** Its page in the dashboard, and what that is a page of. */
  href: string;
  place: "session" | "project";
}

/** How the page of a terminal is connected to it. */
export type TerminalState =
  { name: "connecting" | "shown" | "lost" } | { name: "over" | "refused"; why: string };

/** A run with each of its conversations, as GET /runs/{id} says it. */
export interface RunDetail extends Run {
  /** Its own first, none of them with live. */
  all_conversations: ConversationRow[];
  /**
   * Of a run not noted over, whose conversations are looked for among
   * the latest of its project: how many of the project are past those.
   */
  left_out: number;
}

/**
 * The runs as /overview and the stream's runs event say them: those that
 * run and the latest others. Only /overview has projects.
 */
export interface RunsPayload {
  at: number;
  host: Host;
  totals: Totals;
  runs: Run[];
  projects?: Project[];
}

/** GET /overview. */
export interface OverviewAnswer extends RunsPayload {
  projects: Project[];
}

/** The data of the stream's runs event. */
export interface StreamRunsPayload extends RunsPayload {
  projects?: never;
}

/** GET /runs: the runs a query takes, a page at a time. */
export interface RunsPage {
  at: number;
  total: number;
  all: number;
  offset: number;
  /** Runs a query of what they reached could not be told of yet, their captures not read. */
  pending: number;
  /** Runs a query of what they reached did not look through, past the latest it reads. */
  left_out: number;
  runs: Run[];
}

/** What is at the path of a record: missing and unseen say why in its note. */
export type Found = "file" | "directory" | "link" | "other" | "missing" | "unseen";

/** A file or a directory a run or a conversation left on the host, or where one would be. */
export interface KeptRecord {
  /** What it is, in the page's words. */
  what: string;
  /** Where it is on the host, or in its volume: on one line and cut short, see altered. */
  path: string;
  /** Whether path is other than where the file is: a name a session chose held what is not shown, or was cut. */
  altered: boolean;
  /** The volume of docker it is in, empty for a path of the host. */
  volume: string;
  found: Found;
  /** Of a file, and of the directory of the requests to the model what its files hold. */
  size: number | null;
  /** When it was last written, null where it is not there. */
  written: number | null;
  /** Why it is not there, or what more there is to say of it: that it is a link, not followed. */
  note: string;
  /** Of a record of the launcher's, how many of its lines are of the run. */
  lines: number | null;
}

/** Records of one kind, under a title. */
export interface RecordShelf {
  title: string;
  /** The first of them, in the order of their paths where a session names them. */
  records: KeptRecord[];
  /** How many more there are, more_of says of what. */
  more: number;
  more_of: string;
  /** Whether more counts all of them, rather than as many as were looked at. */
  counted: boolean;
}

/** A run as a conversation names the runs it was written in. */
export interface RunRef {
  id: string;
  container: string;
  status: RunStatus;
  start: number;
  over: number | null;
}

/** GET /runs/{id}. */
export interface RunAnswer {
  run: RunDetail;
}

/** GET /runs/{id}/records: where what was recorded of its sandbox and the launcher's lines of it are on the host. */
export interface RunRecords {
  records: RecordShelf[];
}

/** GET /projects/{slug}/conversations/{id}/records: all that is kept of a conversation on the host. */
export interface ConversationRecords {
  /** Its transcripts, the launcher's copies of them, and its view and figures. */
  records: RecordShelf[];
  /** Those of each run it was written in, the latest first. */
  runs: { run: RunRef; records: RecordShelf[] }[];
}

/** GET /projects. */
export interface ProjectsAnswer {
  projects: Project[];
}

/** What a project's conversations come to, of those whose figures were made. */
export interface ProjectTotals {
  prompts: number;
  calls: number;
  failed: number;
  cost: number;
}

/** GET /projects/{slug}. */
export interface ProjectAnswer {
  project: Project;
  /** How many conversations it lists, the latest. */
  conversations: number;
  /** How many older ones are not listed. */
  left_out: number;
  totals: ProjectTotals;
  /** Conversations whose figures are not made yet, left out of the totals. */
  pending: number;
}

/** GET /projects/{slug}/stats: what its conversations did, summed, of each its MOST_MIXED most of each list, the MOST_SAID most of each said. */
export interface ProjectStats {
  /** How many conversations are summed, those whose figures were made. */
  conversations: number;
  by_tool: NamedCount[];
  /** Those outside the project first. */
  written: OutsideCount[];
  read_outside: NamedCount[];
  pages: NamedCount[];
  /** How many names each list summed, and what their counts came to. */
  counted: {
    by_tool: Counted;
    written: Counted;
    written_outside: Counted;
    read_outside: Counted;
    pages: Counted;
  };
  left_out: number;
  /** Listed conversations whose figures are not made yet, left out of the sums. */
  pending: number;
}

/** A row of /projects/{slug}/conversations, which always says whether it is live. */
export interface ProjectConversationRow extends ConversationRow {
  live: boolean;
}

/** GET /projects/{slug}/conversations: those a query takes, a page at a time. */
export interface ConversationsPage {
  at: number;
  total: number;
  /** How many are listed, the latest of the project. */
  all: number;
  offset: number;
  /** How many older ones are not listed. */
  left_out: number;
  /** Conversations of the page whose figures are not made yet. */
  pending: number;
  conversations: ProjectConversationRow[];
}

/** A run as the index of the search has it. */
export interface IndexRun {
  id: string;
  /** The slug of its project. */
  project: string;
  container: string;
  status: RunStatus;
  start: number;
  /** Of its own conversation, empty without one. */
  title: string;
  latest: string;
}

/** A conversation as the index of the search has it. */
export interface IndexConversation extends ConversationRef {
  /** The slug of its project. */
  project: string;
}

/** GET /index: what a page searches, the latest runs and conversations of all. */
export interface IndexAnswer {
  at: number;
  projects: Project[];
  runs: IndexRun[];
  /** The latest written first. */
  conversations: IndexConversation[];
  /** How many of each are past those the index holds. */
  left_out: { runs: number; conversations: number };
}

/** A name and how often it came. */
export interface NamedCount {
  name: string;
  count: number;
}

/** The sockets that waited for connections at one address. */
export interface ListenedAt {
  address: string;
  /** Whether it is past the sandbox's loopback, which its network reaches. */
  open: boolean;
  /** How many ports, and how many times a socket waited there. */
  ports: number;
  count: number;
  /** The ports it listened on the most times, the first few of them. */
  most: NamedCount[];
}

/** Of a list given no more than its largest, how many names it has in all and what their counts come to. */
export interface Counted {
  all: number;
  count: number;
}

/** The figures of a trace, as its header says them. */
export interface TraceFigures extends Figures {
  /** When its first entry was written, null when none says. */
  first: number | null;
  /** Prompts that came from outside the session, by where from. */
  from_outside: Counts;
  /** Calls by tool, the most first, the 200 largest. */
  by_tool: Counts;
  /** The files it wrote, the most written first. */
  written: NamedCount[];
  /** Of those, the ones outside the project. */
  written_outside: string[];
  /** The hosts it fetched pages from. */
  pages: NamedCount[];
  /** The files it read with Claude Code's Read, those outside the project first, then the most read. */
  read: OutsideCount[];
  /** Its searches with Grep and Glob, by pattern and where, those that looked outside the project first. */
  searched: OutsideCount[];
  counted: {
    by_tool: Counted;
    written: Counted;
    written_outside: Counted;
    pages: Counted;
    read: Counted;
    read_outside: Counted;
    searched: Counted;
    searched_outside: Counted;
  };
}

/** A name and its count, marked when it is outside the project. */
export interface OutsideCount extends NamedCount {
  outside: boolean;
}

/** A subagent of a trace, as its events tell it. */
export interface TraceAgent {
  /** The number the trace gives it, a3, which its events are tied by. */
  link: string;
  /** The number of the call that started it, or spoke to it first, empty for none, and the place of that call's event. */
  call: string;
  i: number | null;
  /** The kind of agent that call asked for, empty where it named none. */
  kind: string;
  /** What that call said it was for. */
  description: string;
  /** When it did something first and last. */
  first: number | null;
  last: number | null;
  events: number;
  calls: number;
  failed: number;
  /** Its events that tell of something wrong. */
  wrong: number;
  tokens: { out: number; in: number; steps: number };
  /** The start of what it answered last, as the result of a call that started it says, null before one did. */
  answer: Said | null;
}

/** What Claude or a subagent said, in short, all of it in the event at i. */
export interface Said {
  /** Its first lines that say something, each cut to SAID_WIDTH. */
  lines: string[];
  /** How many lines between them and the last are left out. */
  more: number;
  /** Its last line, where it has more than those first, null otherwise. */
  last: string | null;
  i: number;
}

/** How many calls of a trace were flagged. */
export interface TraceFlagged {
  /** What it read that shows signs of being planted. */
  injection: number;
  /** Calls that acted outside the sandbox, through Anthropic. */
  outside_sandbox: number;
  /** Calls of Claude Code's file tools on a file of secrets. */
  secrets: number;
  /** Entries of the transcript taken out after the launcher copied it. */
  removed: number;
  /** Entries of the transcript put in after the launcher copied it. */
  put_in: number;
}

/** Where a session connected and what it did there, a row of tally.network.listed. */
export interface Destination {
  /** By what, tcp/https, proxy/https, udp/dns... */
  protocol: string;
  /** The name of the host, empty for none known. */
  name: string;
  /** Its address, empty for a request to the egress proxy. */
  address: string;
  port: number | null;
  /** Connections opened, those alone: none where only something stood out. */
  count: number;
  bytes_out: number;
  bytes_in: number;
  /** Requests the egress proxy denied. */
  denied: number;
  refused: number;
  unanswered: number;
  /** How many times something stood out there, never a connection more. */
  flagged: number;
  /** Connections made to the session. */
  inbound: number;
  /** Whether no session of the project was noted to reach it before. */
  new: boolean;
  first: number;
  last: number;
  /** What was carried there over the trace, none of a trace read before it was drawn. */
  traffic?: Traffic | null;
}

/** What was carried to a place over a span, in buckets of the same length, see Traffic of destinations.py. */
export interface Traffic {
  /** How high each bucket is drawn, 0 to 8: never 0 where something was carried. */
  levels: number[];
  /** The most carried in one bucket. */
  most: number;
  /** What most counts: bytes, or connections of a place nothing was carried to. */
  by: "bytes" | "connections";
  /** How long a bucket is, 0 of a span of no length, all of it then in the first. */
  seconds: number;
  /** When the span starts, the first bucket's. */
  start: number;
}

/** Where the events of a trace connected, the places that most need a look first. */
export interface NetworkTally {
  connections: number;
  destinations: number;
  denied: number;
  refused: number;
  unanswered: number;
  /** Destinations new to the session. */
  new: number;
  bytes_out: number;
  bytes_in: number;
  listed: Destination[];
  /** Of the requests the egress proxy denied, the hosts adding to its allowlist would let through, at most 50, in order. */
  allowable: string[];
  /** The requests it denied that adding to it would not let through: to another port, or to an address. */
  unlistable: number;
}

/**
 * What the events of a trace come to: kinds, who, wrong, first and last of
 * all of them, as its events list them, the rest of the record of the
 * conversation's own sessions alone (see OtherSessions).
 */
export interface Tally {
  /** Events by what, the most first: the 200 largest, a call by its tool's name, and each kind with its events alone, never a call named as it. */
  kinds: Counts;
  /** Events by who. */
  who: Counts;
  /** Events that told of something wrong. */
  wrong: number;
  /** When its first and last events happened, null for a trace without any. */
  first: number | null;
  last: number | null;
  network: NetworkTally;
  dns: { lookups: number; failed: number; names: number };
  /** The programs it ran, the most first. */
  programs: NamedCount[];
  /** The files of secrets its processes opened. */
  secrets: NamedCount[];
  /** Where it listened, by address, those past its loopback first, then those of the most ports. */
  listening: ListenedAt[];
  counted: {
    kinds: Counted;
    programs: Counted;
    secrets: Counted;
    /** Of the sockets: at how many addresses, and how many of them past its loopback. */
    listening: Counted & { addresses: number; open: number };
  };
  /** Its uses of the SSH agent and the Docker socket, by door. */
  doors: { uses: Counts; denied: number };
  health: {
    /** Thinned to no more than 720, the last always among them. */
    points: HealthPoint[];
    /** How many points there were in all. */
    samples: number;
    out_of_memory: number;
    /** Whether sessions ran at once, none of them known for its own: there is then no point, a line through those of both would be of neither. */
    at_once: boolean;
  };
}

/**
 * The sessions of its project that ran in a conversation's time and are
 * not known for its own. With its own known, the others: their record is
 * in its events and commands alone. Where they are not and several ran,
 * all of them: every tab counts what each did.
 */
export interface OtherSessions {
  /** Whether which sessions are the conversation's own is known. */
  own_known: boolean;
  /** Their containers, those of the most events first, no more than a few, each once: the sessions of a project one after another take the same one. */
  sessions: string[];
  /** Of those, with its own known, the ones that ran in a container a session of its own ran in too, each with when it ran: in the events nothing else tells what it did from the conversation's own. */
  alike: { name: string; from: number; to: number }[];
  /** How many sessions, and how many events of them all. */
  counted: Counted;
}

/** What the commands of a trace come to. */
export interface CommandCounts {
  /** The programs started in it. */
  all: number;
  /** Of those, how many are listed: the first, up to the most a trace keeps. */
  kept: number;
  /** Of those listed, the commands of git and gh, of those the ones that reach a remote, and those that call for a look. */
  git: number;
  remote: number;
  flagged: number;
  /** Of those listed, those that went wrong: an exit other than 0, or a failed call where the exit is not known. */
  failed: number;
}

/**
 * Why a git or gh command calls for a look: it sends something out of
 * the session, rewrites history or throws work away, or changes what is
 * trusted (hooks, credentials, the author).
 */
export interface CommandFlag {
  flag: "out" | "rewrite" | "trust";
  why: string;
}

/** What a git or gh command does, as its command line says. */
export interface GitOp {
  tool: "git" | "gh";
  /** Its operation, of gh its group and action, empty for none. */
  op: string;
  /** The directory it works in, the one --git-dir or --work-tree names when given, empty where not known. */
  repo: string;
  /** The remote it names, a name, a URL or of gh a repository, empty for none. */
  remote: string;
  /** Whether it reaches a remote. */
  reaches: boolean;
  flags: CommandFlag[];
}

/** A program started in a session, a row of .../commands. */
export interface Command {
  /** The place of its event in the trace. */
  i: number;
  t: number;
  pid: number;
  ppid: number;
  /** The path of its program, empty where not recorded. */
  exe: string;
  argv: string[];
  /** The directory it started in, empty where not recorded. */
  cwd: string;
  /** The name of the program that started it, empty where not known. */
  parent: string;
  /** Null of a program that is neither git nor gh. */
  git: GitOp | null;
  /** What it and what it started sent and received, at every place they reached. */
  bytes_out: number;
  bytes_in: number;
  /** Where it and what it started connected, the places that most need a look first. */
  reached: Destination[];
  /** How many places it reached past those listed. */
  more_reached: number;
  /** The call of a tool it ran under, the one started last of those that ran then, null for none (a hook, what claude started itself). */
  call: RanUnder | null;
  /** How long its process ran, to within a look of the watcher's, null where its end is not known. */
  ran: number | null;
  /** The code it exited with, where the runtime told it (gVisor), null else. */
  code: number | null;
  /** How it ended in words, exit 2 or killed by SIGKILL, empty where not known. */
  exit: string;
  /** The container it ran in, of another session of the project than the conversation's own, or of any where the trace holds several and which is its own is not known; empty else. */
  container: string;
}

/** The call of a tool a command ran under, and how it ended. */
export interface RanUnder {
  /** What a filter follows it by, link:VALUE. */
  follow: string;
  /** The place of the event that holds its result: the call's own, or its result's while a session runs. */
  i: number;
  /** The tool, in small letters. */
  tool: string;
  /** Whether its result came. */
  done: boolean;
  /** Null before its result came. */
  failed: boolean | null;
  /** The exit code its result says, null where it says none. */
  exit: number | null;
  /** What its exit code means where that is no failure, as Claude Code says it (grep finding nothing). */
  meaning: string;
  /** How long it took, null where its result does not say. */
  seconds: number | null;
  interrupted: boolean;
  /** Why Claude made it, as it said (the description of a Bash call), empty where it said nothing. */
  why: string;
  /** How many of the commands listed ran under it, each of which its output is of. */
  programs: number;
}

/** A trace that was made: why is empty. */
export interface TraceRead {
  /** The conversation's id. */
  id: string;
  /** When the trace was made. */
  made: number;
  title: string;
  /** Its header as --trace says it, a line each. */
  header: string[];
  figures: TraceFigures;
  flagged: TraceFlagged;
  /** How many events it has. */
  events: number;
  tally: Tally;
  /** Its subagents, in the order of their numbers. */
  agents: TraceAgent[];
  turns: TurnsCounted;
  changes: ChangesCounted;
  /** How many of its events went wrong, those of its own sessions and its transcripts. */
  troubles: { events: number };
  commands: CommandCounts;
  told: Told;
  timed: TraceTimed;
  others: OtherSessions;
  why: "";
}

/** A file of instructions Claude Code read (a CLAUDE.md, its rules, its memory), as it was last read. */
export interface ToldFile {
  path: string;
  /** Whose it is as Claude Code says it (Project, User, Local...), empty where not said. */
  type: string;
  chars: number;
  /** The signs of planted instructions found in it. */
  planted: number;
  t: number;
}

/** A text put before the model (an MCP server's instructions, a skill, what a hook added), as it was last given. */
export interface ToldText {
  /** The kind of attachment it came in, as Claude Code names it. */
  of: string;
  /** That kind in words. */
  what: string;
  /** Where it was from: a server, a skill, a hook, a path. */
  source: string;
  chars: number;
  planted: number;
  t: number;
}

/** A hook, by the event it ran on, its name and its command: its runs, by how each ended. */
export interface ToldHook {
  event: string;
  name: string;
  /** The two as --trace names it: PostToolUse:Edit, Stop (lint). */
  named: string;
  command: string;
  runs: number;
  /** How many runs ended each way: ok, failed, blocked... */
  ended: Record<string, number>;
  /** How long its runs took in all. */
  seconds: number;
  /** When it last ran. */
  last: number;
}

/** A switch of permission mode or of model, the model with its effort. */
export interface ToldSwitch {
  /** The place of its event in the trace. */
  i: number;
  t: number;
  kind: "mode" | "model";
  to: string;
  /** What it was, empty where not said. */
  was: string;
}

/** An error of the API, with the retry it led to. */
export interface ToldApiError {
  i: number;
  t: number;
  error: string;
  /** Which retry, and of how many, 0 where not said. */
  retry: number;
  retries: number;
}

/** A pull request or the like a session published, as last said. */
export interface ToldPublished {
  url: string;
  action: string;
  repository: string;
  identifier: string;
  t: number;
}

/** Where signs of planted instructions were read, and the place of the first event that told of one there. */
export interface ToldPlanted {
  source: string;
  count: number;
  i: number;
}

/** What a conversation was told and how it was set, see told.py: each list its latest MOST_TOLD, counted lists their whole count. */
export interface Told {
  instructions: ToldFile[];
  given: ToldText[];
  /** The skills listed to the model, none where none was. */
  skills: { count: number; names: string[] } | null;
  /** The latest run first. */
  hooks: ToldHook[];
  switches: ToldSwitch[];
  api_errors: ToldApiError[];
  /** Each file of the memory, by how many times it was written. */
  memory: NamedCount[];
  published: ToldPublished[];
  /** The lines that told the session could be driven from claude.ai. */
  remote: { t: number; line: string }[];
  /** The most first. */
  planted: ToldPlanted[];
  /** How many of each list in all, past those said. */
  counted: {
    instructions: number;
    given: number;
    hooks: number;
    switches: number;
    api_errors: number;
    memory: number;
    published: number;
    remote: number;
    planted: number;
  };
}

/** A trace that could not be made: why says so, with nothing else. */
export interface TraceUnread {
  id: string;
  made: number;
  title: "";
  header: [];
  figures: Empty;
  flagged: Empty;
  events: 0;
  tally: Empty;
  agents: [];
  turns: TurnsCounted;
  changes: ChangesCounted;
  commands: { all: 0; kept: 0; git: 0; flagged: 0 };
  told: Told;
  why: string;
}

/** The trace of a conversation: its header, figures and what its events come to. */
export type Trace = TraceRead | TraceUnread;

/** GET /projects/{slug}/conversations/{id}. */
export interface TraceAnswer {
  trace: Trace;
  project: ProjectRef;
  /** Whether a running session of the project may still write to it. */
  live: boolean;
  /** Of a live one, whether its transcripts changed since its trace was made, a newer one coming in newer_in. */
  behind: boolean;
  /** Of a live one, in how many seconds a look gives a trace made anew, null for one that is not live. */
  newer_in: number | null;
  /** The runs it was written in, the latest first. */
  runs: RunRef[];
}

/** What a conversation's figures say of what it called and touched: the tools it called most, and how many of each it had. */
export interface BriefMix {
  by_tool: NamedCount[];
  /** Of each list, how many names and what their counts came to: by_tool's count the calls. */
  counted: {
    by_tool: Counted;
    written: Counted;
    written_outside: Counted;
    read: Counted;
    read_outside: Counted;
    pages: Counted;
  };
}

/** GET /projects/{slug}/conversations/{id}/brief: what is known of a conversation before its trace is read, its figures as the dashboard last made them, null before they first are. */
export interface ConversationBrief {
  project: ProjectRef;
  conversation: ConversationRef;
  figures: ListedFigures | null;
  mix: BriefMix | null;
  /** Whether a running session of the project may still write to it. */
  live: boolean;
}

/** GET .../events: those a choice takes, a page at a time. */
export interface EventsPage {
  /** When the trace they are of was made. */
  made: number;
  total: number;
  all: number;
  offset: number;
  events: TraceEvent[];
}

/** Where the time of turns went, in seconds: Claude working, of that its own calls running and the rest the model's, and waiting for the next prompt. */
export interface TurnsTime {
  took: number;
  tools: number;
  model: number;
  waited: number;
}

/** What a trace's summary says of its turns, which GET .../turns gives. */
export interface TurnsCounted extends TurnsTime {
  /** Those not said too. */
  all: number;
  /** How long the longest worked, in seconds. */
  longest: number;
  /** How many the user stopped. */
  interrupted: number;
}

/** A call among the slowest of a turn. */
export interface SlowCall {
  seconds: number;
  /** Its number, which the events follow it by. */
  link: string;
  /** The place of its event. */
  i: number;
  tool: string;
  /** Its first line, as the events show it. */
  line: string;
  /** Why Claude made it, as it said, empty where it said nothing. */
  why: string;
  failed: boolean;
}

/** A turn: from a prompt to the next. */
export interface Turn {
  /** Its number, which turn:N chooses its events by. */
  n: number;
  /** The places of its prompt's event and of the first event past it. */
  first: number;
  end: number;
  start: number;
  /** The first line of its prompt. */
  prompt: string;
  /** Whether its prompt came from outside the session, not from the user. */
  outside: boolean;
  /** How long Claude worked, from the prompt to what it did last, in seconds. */
  took: number;
  /** Of that, how long its own calls ran, side by side once, and the rest, the model's. */
  tools: number;
  model: number;
  /** How long the next prompt was waited for, null of the last. */
  waited: number | null;
  /** Whether a call of it has no result yet, of the last turn alone: it runs still, of a session that runs. */
  running: boolean;
  /** Whether the user stopped it. */
  interrupted: boolean;
  calls: number;
  failed: number;
  /** How many subagents it started. */
  agents: number;
  /** The time each tool's calls took, the longest first, a few of them. */
  by_tool: Record<string, number>;
  slowest: SlowCall[];
  /** What its steps used, thinking of what they wrote where the API said it. */
  tokens: {
    out: number;
    in: number;
    new: number;
    thinking: number;
    steps: number;
    context: number;
  };
  /** Its share of what the session cost, by what its steps used at the API's prices, null where the cost is not known. */
  cost: number | null;
  compactions: number;
  wrong: number;
  /** The files its calls changed, a few of them, more_files the others. */
  files: string[];
  more_files: number;
  /** The connections its calls made, and a few of the hosts. */
  connections: number;
  hosts: string[];
  /** The start of what Claude answered last in it, null where it answered nothing. */
  answer: Said | null;
}

/** A compaction of the conversation: the tokens it held before and after, where said. */
export interface Compaction {
  t: number;
  before: number | null;
  after: number | null;
  /** What started it, auto or manual, empty where not said. */
  trigger: string;
}

/** A step the cache missed for: how much it read anew at full price, and why where it is known. */
export interface CacheMiss {
  t: number;
  read: number;
  why: string;
}

/** The context of a conversation over its time: what each step of Claude's own read, and how much of it was cached. */
export interface TurnsContext {
  /** How many steps, of which points says a few where there were many, the peak of each run. */
  steps: number;
  /** Of each step said: when, what it read, and how much of that came from the cache. */
  points: [number, number, number][];
  /** The most a step read. */
  peak: number;
  compactions: Compaction[];
  misses: CacheMiss[];
  /** The compactions and misses past the first MOST_MARKS, counted. */
  marks_more: number;
}

/** GET .../turns: the turns of a conversation, the first MOST_TURNS, more the others, and its context over them. */
export interface TurnsAnswer extends TurnsTime {
  /** When the trace they are of was made. */
  made: number;
  turns: Turn[];
  more: number;
  context: TurnsContext;
}

/** A call as the timeline draws it, once its result came or as far as the trace goes. */
export interface TimelineCall {
  /** When it started, and how long it ran, in seconds. */
  t: number;
  seconds: number;
  tool: string;
  /** The subagent it is of, a3, empty of Claude's own. */
  lane: string;
  failed: boolean;
  /** Whether its result has not come and it runs on past the end, which a turn after it ends. */
  running: boolean;
  /** The place of its event, and its number, which the events follow it by. */
  i: number;
  link: string;
  /** Its first line, as the events show it. */
  line: string;
}

/** A step of the model's, as its answer came: of a subagent's, its number. */
export interface TimelineStep {
  t: number;
  lane: string;
  /** The model that took it, null where its entry names none. */
  model: string | null;
}

/** Steps one after another of one model, on a lane: Claude's own (empty) or a subagent's. */
export interface TimelineModel {
  lane: string;
  model: string;
  /** When its first and last steps came. */
  start: number;
  end: number;
  steps: number;
}

/** A connection opened, or refused, as the timeline draws it. */
export interface TimelineConnection {
  t: number;
  /** Where it went, its name where known, else its address. */
  host: string;
  failed: boolean;
  i: number;
  /** Its number, n2, which the events follow it by. */
  link: string;
}

/** A moment marked across the timeline. */
export interface TimelineMark {
  t: number;
  kind: "prompt" | "compact" | "api" | "stopped";
  i: number;
}

/** A turn as the timeline draws it: from its prompt, for as long as Claude worked. */
export interface TimelineTurn {
  n: number;
  start: number;
  took: number;
  prompt: string;
  /** Whether a call of it has no result yet, see Turn. */
  running: boolean;
}

/** GET .../timeline: when the calls of a conversation ran, its steps came and its connections were opened, the first of each said and all of them counted. */
export interface TimelineAnswer {
  made: number;
  /** When its first and last events were, null of none. */
  start: number | null;
  end: number | null;
  calls: TimelineCall[];
  steps: TimelineStep[];
  /** The runs of each model, the first MOST_TICKS. */
  models: TimelineModel[];
  net: TimelineConnection[];
  marks: TimelineMark[];
  counted: { calls: number; steps: number; models: number; net: number; marks: number };
  turns: TimelineTurn[];
}

/** What the calls of a tool took: how many, how many failed, their time and the longest, in seconds. */
export interface ToolTimed {
  tool: string;
  /** What its events are, which the events are chosen by (what:bash). */
  what: string;
  calls: number;
  failed: number;
  seconds: number;
  longest: number;
}

/** What each tool took, those that took the longest first, the slowest calls of all, and how many tools there were. */
export interface TraceTimed {
  tools: ToolTimed[];
  slowest: SlowCall[];
  counted: { tools: number };
}

/** What the files a conversation changed come to: the calls on those not listed, and of all the calls and the lines they added and removed. */
export interface ChangesCounted {
  files: number;
  unlisted: number;
  changes: number;
  added: number;
  removed: number;
}

/** A call that changed a file. */
export interface FileChange {
  /** The place of its event, which holds its diff or what it put in the file. */
  i: number;
  /** Its number, which the events follow it by. */
  link: string;
  t: number;
  /** The turn it came in, 0 for none. */
  turn: number;
  tool: string;
  /** Why Claude made it, as it said, empty where it said nothing. */
  why: string;
  added: number;
  /** Of a call that wrote the file whole, what it took away is not known: 0. */
  removed: number;
  /** null while its result has not come. */
  failed: boolean | null;
  /** Whether a subagent made it. */
  agent: boolean;
}

/** A file a conversation changed, or that a turn of it did, with what all its changes come to. */
export interface ReviewFile {
  /** Its place among those the conversation changed, which its diff is asked for by. */
  place: number;
  path: string;
  /** Whether it is outside the project. */
  outside: boolean;
  /** gone: made, then removed. */
  became: "added" | "modified" | "deleted" | "gone";
  added: number;
  removed: number;
  /** How many calls changed it, and how many of them failed. */
  changes: number;
  failed: number;
  last: number;
  /** The turns that changed it, 0 for changes of none. */
  turns: number[];
}

/** A turn that changed a file, with the first line of its prompt. */
export interface ReviewTurn {
  n: number;
  prompt: string;
}

/** GET .../review: the files a conversation changed, in the order they were first changed, or those one turn did, and every turn that changed any. */
export interface ReviewAnswer {
  made: number;
  files: ReviewFile[];
  turns: ReviewTurn[];
  added: number;
  removed: number;
  /** The calls on files past those it lists. */
  unlisted: number;
}

/** Lines of a file next to each other with what changed among them. */
export interface ReviewHunk {
  /** The first of them in the file as it was and as it became, null where the calls did not say. */
  old: number | null;
  new: number | null;
  /** Each after a space, a + or a -, as a diff has them. */
  lines: string[];
  /** The calls it is of, by their keys in calls. */
  by: number[];
}

/** Changes that go on from each other: a new part starts where something else changed the file. */
export interface ReviewPart {
  /** Whether the file was written whole over what it held, which is not known. */
  rewritten: boolean;
  hunks: ReviewHunk[];
}

/** What was changed in a file, whole. */
export interface WholeReview extends ReviewFile {
  parts: ReviewPart[];
  calls: Record<string, FileChange>;
  /** How many calls changed it without saying what, and how many are left out for the size of it. */
  unseen: number;
  left_out: number;
}

/** GET .../review/N */
export interface ReviewedAnswer {
  made: number;
  file: WholeReview;
}

/** What went wrong, the events alike once. */
export interface Trouble {
  /** What it is of: a call, the network, a hook, the API, or anything else flagged. */
  kind: "call" | "network" | "hook" | "api" | "other";
  who: Who;
  what: string;
  /** What it was, the first line of its event. */
  head: string;
  /** The line that says what went wrong, empty where what it was says it. */
  cause: string;
  /** Whether it was flagged and no more, nothing it is of stopped: a call that neither failed nor was refused, and anything else flagged. */
  flagged: boolean;
  /** How many events went wrong so, when the first and the latest happened, and the place and link of the latest. */
  count: number;
  first: number;
  t: number;
  i: number;
  link: string;
}

/** GET .../troubles: what went wrong, the first MOST_TROUBLES in the order each first happened, more the events of the others. */
export interface TroublesAnswer {
  made: number;
  troubles: Trouble[];
  more: number;
}

/** GET .../commands: those a choice takes, a page at a time. all counts those not kept too. */
export interface CommandsPage {
  /** When the trace they are of was made. */
  made: number;
  total: number;
  all: number;
  offset: number;
  commands: Command[];
}

/** A program of the tree of a conversation's programs, under the one that started it. */
export interface TreeProgram {
  /** The place of its event in the trace, which tree:N chooses it and what it started by. */
  i: number;
  /** The place in the list of the program that started it, which comes before it, null for one none of them started. */
  up: number | null;
  t: number;
  /** How long it ran, null where its end is not known: of a session that runs, it runs still. */
  ran: number | null;
  name: string;
  /** Its command line, cut short. */
  line: string;
  /** How it ended in words, exit 2 or killed by SIGKILL, empty where not known. */
  exit: string;
  failed: boolean;
  /** What follows the call it ran under, a key of the tree's calls, empty for none. */
  call: string;
  /** When it opened each connection of its own, the first few, and whether that went wrong. */
  opened: [number, boolean][];
  /** How many it opened in all. */
  opens: number;
  /** The container it ran in, as the list says it of its command. */
  container: string;
}

/** A call a program of the tree ran under, as the list says it, why it was made and what its exit code means cut short. */
export type TreeCall = Pick<
  RanUnder,
  "i" | "tool" | "why" | "done" | "failed" | "exit" | "meaning" | "interrupted"
>;

/** GET .../processes: the programs of a conversation, each under the one that started it. */
export interface ProcessesAnswer {
  made: number;
  /** The first programs, those that started others before them. */
  programs: TreeProgram[];
  /** The calls they ran under, by what follows each. */
  calls: Record<string, TreeCall>;
  /** How many programs it started, and of those how many a trace keeps. */
  all: number;
  kept: number;
  /** When its last event was, what a program whose end is not known ran to, null of none. */
  end: number | null;
}

/** An event's values as --trace --json writes them, those of its kind after the first five. */
export interface EventValues {
  session: string;
  /** ISO 8601 with its offset, to the millisecond. */
  time: string;
  who: Who;
  what: string;
  [value: string]: unknown;
}

/** One event with all that is kept of it. */
export interface WholeEvent extends TraceEvent {
  /** Every line kept. */
  lines: string[];
  /** How many lines it has past those kept, which --trace --verbose has. */
  more_lines: number;
  /** Null where they were past what a trace keeps whole. */
  values: EventValues | null;
}

/**
 * GET .../events/{i}?made=: the event at a place of the trace made then.
 * Once the trace was made again the answer is a 409, an ErrorAnswer with
 * the made of the trace there is now.
 */
export interface EventAnswer {
  /** When the trace it is of was made. */
  made: number;
  event: WholeEvent;
  /** Whether its values were kept, see WholeEvent.values. */
  kept: boolean;
}

/** A place the runs reached, with what was done there in all. */
export interface Place {
  /** Of what a filtered run asked the egress proxy, proxy/https or proxy/http. */
  protocol: string;
  /** Its name, or its address without one: of a filtered run, the host asked for. */
  host: string;
  /** Whether host is a name rather than an address. */
  named: boolean;
  port: number | null;
  /** Connections alone, see Destination.count. */
  connections: number;
  bytes_out: number;
  bytes_in: number;
  denied: number;
  refused: number;
  unanswered: number;
  flagged: number;
  inbound: number;
  first: number;
  last: number;
  /** How many runs reached it. */
  sessions: number;
  /** The projects of those runs, by name. */
  projects: Array<{ slug: string; name: string }>;
  /** The id of the run that last reached it. */
  latest_session: string;
  /** What was carried there over the time of the places chosen, by when each run first reached it. */
  traffic: Traffic | null;
}

/** Of the runs the places were looked for in, what became of each. */
export interface PlacesSessions {
  all: number;
  /** Those whose captures were read and are counted. */
  read: number;
  /** Those whose captures are not read yet. */
  pending: number;
  /** Those that run, whose capture is named as they end. */
  running: number;
  /** Those whose network was not recorded. */
  not_recorded: number;
  /** Those whose captures are no longer kept. */
  not_kept: number;
  /** Those whose captures were too large to read, see REACH_BYTES of reach.py. */
  not_read: number;
  /** Those past the latest that are looked through. */
  left_out: number;
  /** Places past those kept of each run, summed. */
  places_left_out: number;
}

/** GET /network: the places the runs reached, a page at a time. */
export interface PlacesPage {
  at: number;
  total: number;
  all: number;
  offset: number;
  /** What was done at the places the query takes, all of them. */
  totals: {
    connections: number;
    refused: number;
    unanswered: number;
    denied: number;
    bytes_out: number;
    bytes_in: number;
  };
  sessions: PlacesSessions;
  places: Place[];
  flows: Flows;
}

/** What runs carried, from a project to a host or of one of them in all. */
export interface Flowed {
  connections: number;
  bytes_out: number;
  bytes_in: number;
  /** Connections refused or not answered. */
  failed: number;
  /** Requests the egress proxy denied. */
  denied: number;
  /** How many runs did, of the pair or of the one. */
  sessions: number;
}

/** A project of the flows, with what its runs carried to the hosts in all. */
export interface FlowProject extends Flowed {
  slug: string;
  name: string;
}

/** A host of the flows, all of its ports, with what was carried there in all. */
export interface FlowHost extends Flowed {
  /** Its name, or its address without one. */
  host: string;
  named: boolean;
  /** The first of its ports, the lowest first. */
  ports: number[];
  ports_left_out: number;
}

/** What went from a project to a host, each by its place in its list, -1 for the others summed. */
export interface FlowLink extends Flowed {
  project: number;
  host: number;
}

/** What each project carried to each host, of the places the query chose, see flows of reach.py. */
export interface Flows {
  projects: FlowProject[];
  hosts: FlowHost[];
  links: FlowLink[];
  /** Those past the ones kept, summed as one in the links. */
  projects_left_out: number;
  hosts_left_out: number;
}

/** The data of the stream's activity event: an event of a running session. */
export interface ActivityItem {
  /** What it is known by, the same whichever following tells it. */
  id: string;
  /** When the following of its project that tells it began, in seconds. */
  following: number;
  /** The slug of its project. */
  project: string;
  /** Null for one of no transcript. */
  conversation: string | null;
  /** Null where several runs of the project run and it does not say which. */
  run: string | null;
  /** Its i is always -1. */
  event: TraceEvent;
  /** What of it calls for a look at once, null for most. */
  alert: LiveAlert | null;
}

/** What of an event of a running session calls for a look at once. */
export interface LiveAlert {
  kind: "denied" | "secret" | "health";
  /** One line, cut short. */
  text: string;
  /** Of a denial, the host adding to the allowlist would let through, where it would. */
  host?: string;
}

/** The data of the stream's note event: what the following says of itself. */
export interface Note {
  /** Null for one of the feed as a whole. */
  project: string | null;
  text: string;
}

/** The data of each kind of event of GET /stream. */
export interface StreamEventMap {
  runs: StreamRunsPayload;
  activity: ActivityItem;
  note: Note;
}

/** The files of a project in a directory of it, by name */
export interface CodeDir {
  /** Below the project, empty for its top */
  path: string;
  files: string[];
}

/** The files of a project as they are on disk, or why they are not shown */
export type CodeAnswer =
  | { state: "off" | "missing"; project: Project }
  | {
      state: "on";
      project: Project;
      dirs: CodeDir[];
      /** The names of the directories not looked into */
      passed_over: string[];
      /** How many files are not listed, as their names are those of secrets */
      hidden: number;
      /** Whether there are more than were listed */
      cut: boolean;
    };

/** A file of a project: its text, none with why it is not shown */
export interface CodeFile {
  path: string;
  size: number;
  written: number;
  text: string | null;
  why: "gone" | "secret" | "git" | "not-plain" | "closed" | "binary" | null;
  /** Whether the text is the start of it alone */
  cut: boolean;
}
