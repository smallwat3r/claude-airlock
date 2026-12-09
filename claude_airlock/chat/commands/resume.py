"""/resume: leaves this session for an earlier one of the project, by
its id or picked from those it lists. A session is a container, another
one is another launch, which the launcher makes once this session is
over (see Handover)."""

from __future__ import annotations

from collections.abc import Callable

from ...errors import Fatal
from ...events import flat, labelled
from ...report.layout import DIM, PLAIN, Piece, Shown
from ...report.session_list import ROW_STYLES, SessionRow, session_rows
from ...report.transcripts.entries import name_clash, session_files, sessions_named
from ...report.unlisted import without_unlisted
from ...settings import Host
from ..said import Session, is_number, is_session_id
from ..terminal.page import Page
from ..terminal.screen import Prompt, as_prompt, columns_of
from ..turn import Turns
from .local import Handover, Taken

# How many of the project's sessions /resume lists at most, fewer at a
# terminal without the rows for them all (see Resume._listing), and what
# it asks
RESUME_LISTED = 15
WHICH_SESSION = as_prompt("resume which, by its number (none: Enter): ")
# What /resume says ahead of the sessions it lists: all of those, or as
# many as the terminal has rows for
LISTED_ALL = "the latest sessions of this project:"
LISTED_FITTED = "the latest sessions of this project, as many as fit:"
# What /resume puts ahead of the latest prompt of a session it lists
LATEST = "... "


class Resume:
    """/resume: leaves this session for an earlier one of the project."""

    def __init__(
        self,
        page: Page,
        host: Host,
        session: Session,
        turns: Turns,
        read: Callable[[Prompt], str | Taken | None],
        handover: Handover | None,
    ):
        self._page = page
        self._host = host
        self._session = session
        self._turns = turns
        # Reads a line from the user, see Chat._read_line
        self._read = read
        self._handover = handover

    def resume(self, names: list[str]) -> bool:
        """Leave this session for the one whose id starts as said, or one
        picked from the latest. Whether one is to be resumed."""
        if self._handover is None:
            self._page.note("chat", "nothing here to resume a session with")
            return False
        if self._turns.running:
            self._page.note("chat", "not while a turn runs")
            return False
        try:
            files = session_files(self._host)
        except Fatal:
            self._page.note("chat", "no session of this project to resume")
            return False
        if names:
            found = sessions_named(files, names[0])
            # One session's in two of the project's directories at once is
            # one session, a name that clashes is said as --trace says it
            if len({path.stem for path in found}) != 1:
                clash = name_clash(found, names[0])
                said = clash or f"{flat(names[0])} is not one session"
                self._page.say([labelled("chat", f"{said}, none resumed")])
                return False
            session = found[0].stem
        else:
            session = self._picked(files)
        if not is_session_id(session):
            return False
        self._handover.session = session
        self._page.note("chat", f"resuming {session}, once this session is over")
        return True

    def _picked(self, files: list) -> str:
        """Ask which of the project's latest sessions, by a number: not
        this one, once claude said which it is, nor an unlisted one (see
        unlisted.py), which can still be resumed by its id. Its id, empty
        for none. A question claude puts meanwhile, a subagent of its can
        when no turn runs, takes the place of this one until it is
        answered: a line for it is no number, nor one for this."""
        offered = without_unlisted(self._host, files)
        others = [path for path in offered if path.stem != self._session.id]
        if not others:
            self._page.note("chat", "no other session of this project to resume")
            return ""
        listing, rows = self._listing(session_rows(others[:RESUME_LISTED]))
        self._page.put(listing)
        try:
            typed = self._read(WHICH_SESSION)
            while typed is Taken.ANSWER:
                typed = self._read(WHICH_SESSION)
        except KeyboardInterrupt:
            return ""
        number = (typed or "").strip()
        if not is_number(number) or not 1 <= int(number) <= len(rows):
            return ""
        return rows[int(number) - 1].path.stem

    def _listing(self, rows: list[SessionRow]) -> tuple[list[Shown], list[SessionRow]]:
        """What /resume writes of the sessions to list, the latest first,
        and those it lists: at a terminal as many as it has rows for under
        their heading and above the question, one at least, a list taller
        than the terminal would have its top scrolled away before it is
        read. All of them anywhere else."""
        listing = self._listed(LISTED_ALL, rows)
        width = self._page.width
        if width is None:
            return listing, rows
        # The question takes a row, more where it is wider than one, the
        # cursor after it
        room = self._page.height - (1 + columns_of(WHICH_SESSION) // width)
        if len(listing) <= room:
            return listing, rows
        fitted = 1
        while (
            fitted < len(rows)
            and len(self._listed(LISTED_FITTED, rows[: fitted + 1])) <= room
        ):
            fitted += 1
        return self._listed(LISTED_FITTED, rows[:fitted]), rows[:fitted]

    def _listed(self, heading: str, rows: list[SessionRow]) -> list[Shown]:
        """The heading and the sessions under it, each by its number, as
        the rows they are written as, see Page.header_pieces."""
        width = len(str(len(rows)))
        return self._page.header_pieces(
            [[Piece(DIM, labelled("chat", heading))]]
            + [
                line
                for number, row in enumerate(rows, 1)
                for line in listed(f"{number:>{width}}.", row)
            ]
        )


def listed(number: str, row: SessionRow) -> list[list[Piece]]:
    """A session as /resume lists it after its number: the head of its
    row and the git branch it was last on, then under them its title, and
    its latest prompt where that is not its first. Each in its style in
    colour, see ROW_STYLES."""
    styles = ROW_STYLES
    mark = f"  {number} "
    under = Piece(PLAIN, " " * len(mark))
    branch = [Piece(PLAIN, "  "), Piece(styles.branch, row.branch)]
    lines = [
        [Piece(PLAIN, "  "), Piece(styles.number, number), Piece(PLAIN, " ")]
        + row.head_pieces
        + (branch if row.branch else []),
        [under, Piece(styles.title, row.title)],
    ]
    latest = [under, Piece(styles.latest, f"{LATEST}{row.latest}")]
    return lines + ([latest] if row.latest else [])
