"""Where a chat reads a line and writes what it shows, at a terminal, in
a shell buffer of Emacs or to a file: the console (console.py), which
writes the line being typed again under what comes meanwhile, whichever
library reads it (libraries.py), and marks the lines entered as a shell
marks its commands (marks.py). All that is written goes through one
place (page.py), no more of it than can be read, the lines the session
writes that are no message of claude's among it (plain.py). What a
terminal makes of a text, the columns it takes and the escapes that
erase it, is counted in screen.py."""
