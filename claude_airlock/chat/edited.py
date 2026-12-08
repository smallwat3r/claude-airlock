"""The files the session changed in a turn, said once it is over, for
what a turn touched to be seen without going back through its calls.

They are what its calls say: the file an edit, a write or a notebook edit
of Claude Code's was made on, once it did not fail, and the files Claude
Code noticed that a command changed, which may not be all it wrote. What
the session changed between two turns, claude on its own, is in the next
one's."""

from __future__ import annotations

from collections import OrderedDict

from ..events import Event, flat
from ..report.brief import shortened
from ..report.transcripts.calls import file_path
from ..report.transcripts.outcomes import FILE_TOOLS
from ..report.transcripts.transcript import bounded_id

# How many files are named, the others counted
NAMED = 10
# How many files are kept between two turns, and calls that wait for
# their result: a session can make many, as many as it likes
MOST_FILES = 1000
MOST_WAITING = 1000


class FilesChanged:
    """The files the calls of a session changed since they were last
    said, from their events as they come: root is the project as the
    session knows it, what their paths are named from."""

    def __init__(self, root: str):
        self._root = root.rstrip("/") + "/"
        # In the order they were first changed
        self._files: dict[str, None] = {}
        # Whether more were changed than are kept
        self._more = False
        # The file each call of a file tool is on, by the id of the call
        # as it is kept (see bounded_id), until its result says whether
        # it was changed
        self._waiting: OrderedDict[str, str] = OrderedDict()

    def take(self, event: Event) -> None:
        """Note what a call, or its result, says was changed."""
        fields = event.fields
        tool, called = fields.get("tool"), fields.get("id")
        if not event.call or not isinstance(called, str):
            return
        called = bounded_id(called)
        given = fields.get("input")
        if tool in FILE_TOOLS and isinstance(given, dict):
            path = file_path(given)
            if path:
                self._wait(called, _kept(path))
        if "failed" not in fields:
            # Its result is yet to come
            return
        path = self._waiting.pop(called, None)
        if fields["failed"]:
            return
        if path:
            self._add(path)
        changed = fields.get("changed")
        for file in changed if isinstance(changed, list) else []:
            if isinstance(file, dict) and isinstance(file.get("path"), str):
                self._add(_kept(file["path"]))

    def said(self) -> str:
        """The files changed since this was last asked, as a turn that
        is over says them: empty for none."""
        files, more = list(self._files), self._more
        self._files, self._more = {}, False
        if not files:
            return ""
        noun = "file" if len(files) == 1 else "files"
        count = f"{len(files)} or more {noun}" if more else f"{len(files)} {noun}"
        named = ", ".join(path.removeprefix(self._root) for path in files[:NAMED])
        rest = ""
        if len(files) > NAMED:
            rest = ", and the others" if more else f", and {len(files) - NAMED} more"
        return f"{count}: {named}{rest}"

    def _wait(self, called: str, path: str) -> None:
        """Keep the file of a call until its result comes, the oldest
        given up past MOST_WAITING: a call that never ends is not kept for
        good."""
        self._waiting[called] = path
        if len(self._waiting) > MOST_WAITING:
            self._waiting.popitem(last=False)

    def _add(self, path: str) -> None:
        """Note a file as changed, once."""
        if path in self._files:
            return
        if len(self._files) >= MOST_FILES:
            self._more = True
            return
        self._files[path] = None


def _kept(path: str) -> str:
    """A path as it is kept and said: on one line, and cut as a line of
    the chat's own cuts what it quotes (see shortened), a path is the
    session's to make as long as it likes."""
    return shortened(flat(path))
