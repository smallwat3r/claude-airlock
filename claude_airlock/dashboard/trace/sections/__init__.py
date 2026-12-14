"""The sections of the view of a conversation, each a Collector of
views.py given the events of its trace once, in order (see Section): its
turns (turns.py) with the context over its time (context.py), its
timeline (timeline.py), the files it changed (changes.py), its subagents
(agents.py), what it was told and how it was set (told.py) and what went
wrong in it (troubles.py). Of the same events, the commands its sandbox
ran, kept in a table of their own (commands.py), and of git and gh what
each does (git_ops.py)."""
