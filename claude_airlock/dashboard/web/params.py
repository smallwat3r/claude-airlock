"""What each list of the API takes of a query string, as a model FastAPI
reads it into: lists of names (see lowered) and words (see searched), the
name of what the list is put in order by, which way, from where and how
many. A parameter none of them names is refused, as one past its bounds
or a sort the list has not (400, see problems.py), and each model is made
into the query of queries.py or commands.py, or the choice of traces.py,
it stands for.

A name a list does not know (status:nothing, is:nothing) takes nothing
rather than being refused: a page asks as its filter is typed."""

from __future__ import annotations

from collections.abc import Collection
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from ..api import (
    MOST_PAGE,
    MOST_PAGE_EVENTS,
    NO_PLACE,
    PAGE,
    PAGE_EVENTS,
    PLACE,
    SEGMENT,
    OutOfBounds,
    links_of,
    names,
    numbers_of,
    switch_of,
    turns_of,
)
from ..data.queries import (
    CONVERSATION_ORDERS,
    LISTED,
    MOST_TEXTS,
    PLACE_SORTS,
    RUN_SORTS,
    ConversationQuery,
    PlaceQuery,
    RunQuery,
    lowered,
    searched,
)
from ..trace.sections.commands import CommandQuery, CommandSort
from ..trace.traces import Choice

# The most names a parameter takes, and of link, turn, near, flag and
# not_flag the most values once split on commas, see EventsAsked.counted
MOST_NAMES = 50
# The latest time a parameter takes, the year 5138: past any a run had
MOST_WHEN = 1e11
# The longest path of a file, as Linux bounds one (PATH_MAX)
MOST_PATH = 4096
# The highest number of a turn, as TURN_NUMBER of api.py has it
MOST_TURN = 999_999_999

Names = Annotated[list[str], Field(max_length=MOST_NAMES)]
# Of link, turn, near, flag and not_flag, which are counted once split on
# commas, as a page writes them, see EventsAsked.counted
Terms = list[str]
Words = Annotated[list[str], Field(max_length=MOST_TEXTS)]
Order = Literal["asc", "desc"]
Offset = Annotated[int, Field(ge=0)]
# A project by its slug, or every one
Slug = Annotated[str, Field(pattern=f"^({SEGMENT.pattern})?$")]
# A time, in seconds since the epoch: none before it, nor so far after it
# that it is no time a run had, nor what is no number
When = Annotated[float, Field(ge=0, le=MOST_WHEN)]
Switch = Literal["0", "1"] | None


def _sorted_by(sorts: Collection[str]) -> AfterValidator:
    """What a sort of a list is checked by: the name of one it has."""

    def known(sort: str) -> str:
        if sort not in sorts:
            raise ValueError("not a sort of this list")
        return sort

    return AfterValidator(known)


class Asked(BaseModel):
    """A query string: nothing it does not name."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class PageAsked(Asked):
    """A query string of a list given a page at a time: which way it is
    put in order, from where and how many."""

    order: Order = "desc"
    offset: Offset = 0
    limit: Annotated[int, Field(ge=1, le=MOST_PAGE)] = PAGE

    @property
    def descending(self) -> bool:
        return self.order == "desc"


class RunsAsked(PageAsked):
    """What GET /runs takes, see RunQuery."""

    slug: Slug = ""
    status: Names = []
    not_status: Names = []
    net: Names = []
    not_net: Names = []
    project: Names = []
    not_project: Names = []
    reached: Names = []
    not_reached: Names = []
    since: When | None = None
    not_since: When | None = None
    q: Words = []
    sort: Annotated[str, _sorted_by(RUN_SORTS)] = "start"

    def query(self) -> RunQuery:
        return RunQuery(
            statuses=lowered(self.status),
            not_statuses=lowered(self.not_status),
            nets=lowered(self.net),
            not_nets=lowered(self.not_net),
            projects=lowered(self.project),
            not_projects=lowered(self.not_project),
            reached=lowered(self.reached),
            not_reached=lowered(self.not_reached),
            since=self.since,
            not_since=self.not_since,
            texts=searched(self.q),
            sort=self.sort,
            descending=self.descending,
        )


class ConversationsAsked(PageAsked):
    """What GET /projects/SLUG/conversations takes, see ConversationQuery."""

    q: Words = []
    sort: Annotated[str, _sorted_by(CONVERSATION_ORDERS)] = LISTED

    def query(self) -> ConversationQuery:
        return ConversationQuery(searched(self.q), self.sort, self.descending)


class CodeAsked(Asked):
    """What GET /projects/SLUG/code/file takes: the path of the file below
    its project."""

    path: Annotated[str, Field(min_length=1, max_length=MOST_PATH)]


class PlacesAsked(PageAsked):
    """What GET /network takes, see PlaceQuery."""

    slug: Slug = ""
    project: Names = []
    not_project: Names = []
    port: Names = []
    not_port: Names = []
    protocol: Names = []
    not_protocol: Names = []
    is_: Annotated[Names, Field(alias="is")] = []
    not_is: Names = []
    q: Words = []
    sort: Annotated[str, _sorted_by(PLACE_SORTS)] = "last"

    def query(self) -> PlaceQuery:
        return PlaceQuery(
            projects=lowered(self.project),
            not_projects=lowered(self.not_project),
            ports=lowered(self.port),
            not_ports=lowered(self.not_port),
            protocols=lowered(self.protocol),
            not_protocols=lowered(self.not_protocol),
            is_=lowered(self.is_),
            not_is=lowered(self.not_is),
            texts=searched(self.q),
            sort=self.sort,
            descending=self.descending,
        )


class CommandsAsked(PageAsked):
    """What GET .../commands takes, see CommandQuery: in the order they
    ran unless asked otherwise. A program is named as a tool is, a name
    with a comma in it whole too (see names), and a tree by the place of
    the event of the program it is of, a value that is none taking
    nothing (see numbers_of)."""

    is_: Annotated[Names, Field(alias="is")] = []
    not_is: Names = []
    program: Names = []
    not_program: Names = []
    tree: Terms = []
    not_tree: Terms = []
    q: Words = []
    sort: Annotated[str, _sorted_by(frozenset(CommandSort))] = CommandSort.WHEN
    order: Order = "asc"

    def counted(self) -> None:
        """Refuse more than MOST_NAMES values of tree or not_tree once
        split on commas, see OutOfBounds: each is a term of the query of a
        view's database, as of the events (see EventsAsked.counted)."""
        for name, given in (("tree", self.tree), ("not_tree", self.not_tree)):
            count = sum(bool(part) for value in given for part in value.split(","))
            if count > MOST_NAMES:
                raise OutOfBounds(f"{name} takes {MOST_NAMES} values at the most")

    def query(self) -> CommandQuery:
        """The query of the commands asked for, see counted."""
        self.counted()
        return CommandQuery(
            is_=lowered(self.is_),
            not_is=lowered(self.not_is),
            programs=names(self.program),
            not_programs=names(self.not_program),
            trees=numbers_of(self.tree, PLACE, NO_PLACE),
            not_trees=numbers_of(self.not_tree, PLACE, NO_PLACE),
            texts=searched(self.q),
            sort=self.sort,
            descending=self.descending,
        )


class EventAsked(Asked):
    """What GET .../events/N takes: when the trace its place was read
    from was made, as the list of the events said it."""

    made: float | None = None


class ReviewAsked(Asked):
    """What GET .../review takes: the number of the one turn whose changes
    are asked for, those of every turn without."""

    turn: Annotated[int, Field(ge=1, le=MOST_TURN)] | None = None


class ReviewedAsked(ReviewAsked):
    """What GET .../review/N takes: the turn too, and when the trace the
    place of the file was read from was made, as the review said it."""

    made: float | None = None


class EventsAsked(Asked):
    """What GET .../events takes, see Choice: who and what as lists of
    names (see names), and not_who and not_what for those of none of
    them, call 1 for the events of a call and 0 for the others, wrong 1
    for those that tell of something wrong and 0 for the others (see
    switch_of), the words they hold every one of (see searched), the
    values of what ties them (see links_of), the numbers of turns and
    ranges of them (see turns_of), the places of events those around
    which are asked for (see numbers_of), and what they are flagged for,
    flag for any of those named and not_flag for none of them, each by
    the name of a Flag of summary.py (see lowered). In the order they
    happened unless asked for the latest first."""

    who: Names = []
    what: Names = []
    not_who: Names = []
    not_what: Names = []
    link: Terms = []
    turn: Terms = []
    near: Terms = []
    flag: Terms = []
    not_flag: Terms = []
    call: Switch = None
    wrong: Switch = None
    q: Words = []
    order: Order = "asc"
    offset: Offset = 0
    limit: Annotated[int, Field(ge=1, le=MOST_PAGE_EVENTS)] = PAGE_EVENTS

    @property
    def latest_first(self) -> bool:
        return self.order == "desc"

    def counted(self) -> None:
        """Refuse more than MOST_NAMES values of link, turn, near, flag
        or not_flag once split on commas, see OutOfBounds: each is an OR
        term of the query of a view's database, which SQLite holds to a
        depth of 1000, and the 16 KB of a request's head hold thousands.
        A range of turns is one value, however many it holds."""
        for name, given, besides in (
            ("link", self.link, ""),
            ("turn", self.turn, ", a range of them such as 1-999 is one"),
            ("near", self.near, ""),
            ("flag", self.flag, ""),
            ("not_flag", self.not_flag, ""),
        ):
            count = sum(bool(part) for value in given for part in value.split(","))
            if count > MOST_NAMES:
                said = f"{name} takes {MOST_NAMES} values at the most{besides}"
                raise OutOfBounds(said)

    def choice(self) -> Choice:
        """The choice of the events asked for, see counted."""
        self.counted()
        turns, turn_ranges = turns_of(self.turn)
        return Choice(
            who=names(self.who),
            what=names(self.what),
            call=switch_of(self.call),
            wrong=switch_of(self.wrong),
            texts=searched(self.q),
            not_who=names(self.not_who),
            not_what=names(self.not_what),
            links=links_of(self.link),
            turns=turns,
            turn_ranges=turn_ranges,
            near=numbers_of(self.near, PLACE, NO_PLACE),
            flags=lowered(self.flag),
            not_flags=lowered(self.not_flag),
        )
