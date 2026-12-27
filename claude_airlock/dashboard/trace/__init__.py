"""The view of the trace of one conversation, as a page reads it a part
at a time (views.py): what the dashboard makes of the events of a trace
(traces.py), and the sections of the view, each worked out of the events
as they are gone through once (sections/). What they share: what ties
the events to one another (ties.py), the calls paired with their results
(calls.py), the values of an event (values.py), lists no longer than so
many (lists.py), where a session connected (destinations.py) and what of
a running session calls for a look at once (alerts.py). And the review of
the files it changed (review.py), each as the one diff its changes are
composed to (composed.py). Nothing here reads the disk: what a trace is
made of is the data's to find, see data/."""
