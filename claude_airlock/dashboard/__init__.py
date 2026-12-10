"""The dashboard: every airlock session of the machine, of every project,
in a browser, as they run and once they are over.

It runs in a container of its own, started with the first session of
the machine and removed with the last, or held up by --dashboard (see
sidecar.py). It reads the launcher's records read-only, as --trace does,
through the same modules: no record is read another way here, and what
a page says of a session is what --trace says of it. Of docker it lists
the containers alone, through a proxy that lets nothing else through.

  sidecar.py        its containers as the launchers keep them, and the
                    --dashboard command: on the host, the standard
                    library alone, as the launcher
  access.py         who may reach it: a token, the names it answers to,
                    and the headers every answer carries
  containers.py     the session containers docker runs, one listing for
                    all of them
  catalogue.py      every project and each of its runs, from the record
                    of starts and that listing
  conversations.py  the transcripts of a project, the trace of each, and
                    what a page asks of a trace
  live.py           what the running sessions do, as they do it: one
                    follower per project, while a page is open
  api.py            what each route of the JSON API answers, with no
                    HTTP in it
  web/              the HTTP server, FastAPI on uvicorn, its routes and
                    its stream of events, in the container alone
  static/           the page, its scripts, styles and icons
  __main__.py       what the container runs

Every value of a session is the session's own to write, as --trace says
of the transcript: a page puts it in the document as text, never as
markup, and the content security policy allows no script but the
dashboard's own files.

It is published on the host's loopback alone, and answers nothing to a
request without its token: a session on Docker Desktop reaches the
host's loopback (host.docker.internal), and a page of another site the
browser has open can send requests to it. It acts on nothing: it reads
what the launchers recorded and asks docker which containers run."""
