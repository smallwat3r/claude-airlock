"""What one look of a follow gives (see Follower of follow.py), for each of
the two that look to add to: the transcripts (follow_transcripts.py) and
the network (follow_network.py). And how often they look for what else
there is to follow."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from ..events import Event

# At every so many looks, one for what else there is to follow: new
# transcripts, and of every so many reads of the network (see Pace of
# follow_network.py), the sessions that started or ended
LOOK_EVERY = 3
# What a line starts with that says some of what there is to follow is not
NOT_ALL_FOLLOWED = "NOT ALL FOLLOWED"


@dataclass
class Round:
    """What one look at everything gave: lines to say, and events with the
    transcript each is from, none for one of the network."""

    notes: list[str] = field(default_factory=list)
    events: list[tuple[Path | None, Event]] = field(default_factory=list)
