"""The dashboard: every airlock session of the machine, of every project,
in a browser, as they run and once they are over.

It runs in a container of its own, started with the first session of
the machine and removed with the last, or held up by --dashboard (see
sidecar.py). It reads the launcher's records read-only, as --trace does,
through the same modules: no record is read another way here, and what
a page says of a session is what --trace says of it. Of docker it lists
the containers alone, through a proxy that lets nothing else through.

  host/             what runs on the host, in the launcher: its
                    containers and the --dashboard command (sidecar.py),
                    the code of the projects it is given (code.py), the
                    sessions it starts (starter.py), and the maker of the
                    views of a project's conversations, the standard
                    library alone
  access.py         who may reach it: a token, the names it answers to,
                    and the headers every answer carries
  data/             what it reads and keeps: every project and each of
                    its runs, the containers docker runs, the
                    transcripts of a project and the trace of each, what
                    the running sessions do as they do it, the code of the
                    projects where the user has it shown, and the lists
                    the pages ask for
  trace/            the view of the trace of one conversation, made of
                    its events gone through once, its sections, and the
                    review of what it changed
  api.py            what each route of the JSON API answers, with no
                    HTTP in it
  web/              the HTTP server, FastAPI on uvicorn, its routes and
                    its stream of events, in the container alone
  static/           the page, its scripts, styles and icons
  __main__.py       what the container runs

What each part imports of the others: trace/ none of them, data/
trace/, api.py data/ and trace/, host/ data/, trace/ and access.py, web/
all but host/, and __main__.py what it needs of all of them (see
test_dashboard_layers.py).

Every value of a session is the session's own to write, as --trace says
of the transcript: a page puts it in the document as text, never as
markup, and the content security policy allows no script but the
dashboard's own files.

It is published on the host's loopback alone, and answers nothing to a
request without its token: a session on Docker Desktop reaches the
host's loopback (host.docker.internal), and a page of another site the
browser has open can send requests to it. It acts on nothing: it reads
what the launchers recorded and asks docker which containers run. But for
the terminals of the sessions, where the user turned them on: what is
typed there goes to the launcher of the session (see remote/), which
types it. And the sessions it asks --dashboard to start, where the user
turned that on (see host/starter.py): in a project a session ran in
before, by its name, and with nothing else said of it."""
