"""Sessions started with --unlisted: a run of the editor that commits,
say, which nobody goes on with. Claude Code is given the id of the
session, which is noted in the project's record of them, and what offers
a session to go on with passes those over: line mode's /resume, and
--continue, which the launcher turns into a --resume of the latest other
session (see continued_args). Their transcripts, the launcher's copies
and records are kept as any session's are, and --trace shows them as it
shows the others.

Claude Code's own picker, of its native UI, lists every transcript there
is, those too."""

from __future__ import annotations

import uuid
from pathlib import Path

from ..errors import Fatal
from ..events import flat
from ..notice import warn
from ..sandbox.claude_args import CONTINUE_OPTIONS
from ..settings import Host
from .transcripts.entries import session_files

# What a line of the record names the session by
SESSION = "session"


def new_session_id() -> str:
    """An id for a session, as Claude Code makes them."""
    return str(uuid.uuid4())


def note_unlisted(host: Host, session: str) -> None:
    """Note a session as one /resume does not offer, before it runs. Said
    where it cannot be: the session runs all the same."""
    try:
        host.state.unlisted_sessions.add({SESSION: session})
    except OSError as problem:
        warn(
            f"the session {session} could not be noted as unlisted"
            f" ({flat(str(problem))}), /resume and --continue will offer it"
        )


def unlisted_sessions(host: Host) -> frozenset[str]:
    """The ids of the project's sessions started with --unlisted, as far
    as its record keeps them."""
    return frozenset(
        said[SESSION]
        for said in host.state.unlisted_sessions.read()
        if isinstance(said.get(SESSION), str)
    )


def without_unlisted(host: Host, files: list[Path]) -> list[Path]:
    """The transcripts of sessions, but for those of unlisted ones, in
    their order."""
    unlisted = unlisted_sessions(host)
    return [path for path in files if path.stem not in unlisted]


def continued_args(host: Host, args: list[str]) -> list[str]:
    """The arguments of claude, with --continue (or -c) turned into a
    --resume of the latest session of the project that is not unlisted,
    the latest as --trace has it (see session_files): Claude Code would
    go on with the one written to last, which can be one. As they are
    without --continue, for a project with no unlisted session, and where
    no other session is there to go on with."""
    if not any(arg in CONTINUE_OPTIONS for arg in args):
        return args
    unlisted = unlisted_sessions(host)
    if not unlisted:
        return args
    try:
        files = session_files(host)
    except Fatal:
        return args
    others = [path for path in files if path.stem not in unlisted]
    if not others:
        return args
    resumed = f"--resume={others[0].stem}"
    return [resumed if arg in CONTINUE_OPTIONS else arg for arg in args]
