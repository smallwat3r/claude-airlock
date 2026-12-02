"""The launcher's own copy of a session's transcript, and what --trace
makes of the two.

The transcript is written from inside the sandbox, a session could rewrite
its own and take out what it did. So while a session runs, the launcher
copies what the project's transcripts gain to its state directory, which is
not mounted into any session, a moment after it is written. Those of the
subagents too, what a subagent ran is in a transcript of its own. --trace reads
the transcript, and says what the copy has that the transcript no longer
does, and what the transcript has where it was copied that the copy never
did. The copies of a transcript are kept as long as it is there, and when
the launcher copied it, by its own clock, is what --trace looks through
its records for.

A copy is the transcript's bytes from its first one on, so how long the
copy is says where to go on, whichever launcher does: a transcript is
copied by every session of its project that runs while it is written. One
that got shorter than its copy was rewritten, the copy is then put aside
and a new one started. Past MOST_PUT_ASIDE of those, what a copy held is
added to the last one put aside, as long as that has room, and the new
copy starts all the same: what is written after any number of rewrites is
still copied, and what could not be kept is counted (see Beyond of copies.py).

Which transcripts a session writes to is not taken from when they say
they were written, that is the session's to set: one whose length has
changed is copied too, and one whose copy is not as long as it is. Nor is
a time ahead of the launcher's clock taken for a write at all, see
MOST_AHEAD of copier.py.

A session can make any number of transcripts, each as long as it likes.
So a launcher adds no more to its copies in one session than
MOST_A_SESSION, to all of them together, and what it adds it adds a turn
at a time, to the transcripts in the order they were first written to
(see Copier there). A copy that stopped short for it is noted to have, and
--trace says so of its transcript. Nor does it follow more transcripts
than MOST_FOLLOWED, nor look at more of the others than MOST_CHECKED at a
time, nor list them all at every look when that takes long (see
LISTING_SHARE): a session that makes many does not have the looks come
far apart. One written to once as many are followed as can be is still
looked at in its turn, and said when the session is over.

A session owns its transcripts as the launcher does. It can close one, or
its directory, to the launcher, or move the directory and leave a link,
and go on writing where the launcher does not see: what it does then,
and takes back before it lets the launcher see again, is in no copy. A
transcript followed that a look cannot see (see Unopened of files.py) is
noted next to its copy as not seen from when to when (see Unseen there), which
--trace says, and the launcher says so when the session is over. Where it
can, it gives the read right back first, never through a link. A
transcript moved to a directory of a worktree of the project, as Claude
Code does for a session in one, is followed there against the same copy,
see copy_path. So is that of a session moved to another working
directory (/cd), which Claude Code moves to the directory of projects
named after that one: found there by which file it is, see Copier._seek,
and said when the session is over.

What this does not give: a line a session takes back within the moment
before it is copied, what is written once a launcher has no room left or
follows as many transcripts as it can, and anything of a session run
without the launcher.

Where a copy is kept, what is put aside of it and noted next to it, and
which transcripts are gone from where they were, is in copies.py. What
keeps the copies up with the transcripts while a session runs is in
copier.py, what lets go of the copies of transcripts long gone in
old_copies.py, and a transcript compared with its copies, line by line,
in compared.py."""
