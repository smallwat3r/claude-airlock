"""What the dashboard reads of the git and gh commands of a session
(dashboard/trace/sections/git_ops.py), and the commands of a trace it lists
with them (dashboard/trace/sections/commands.py)."""

from __future__ import annotations

from pathlib import Path
from typing import SupportsIndex

from claude_airlock.dashboard.trace.sections import commands
from claude_airlock.dashboard.trace.sections.commands import CommandQuery, made_commands
from claude_airlock.dashboard.trace.sections.git_ops import GitOp, git_op
from claude_airlock.dashboard.trace.views import made_view
from claude_airlock.events import Event, Kind, Who
from claude_airlock.report.session_trace import SessionTrace
from claude_airlock.report.transcripts.summary import Flagged, session_figures

GIT = "/usr/bin/git"
GH = "/usr/bin/gh"


def flags(program: str, *argv: str, cwd: str = "/w") -> list[tuple[str, str]]:
    op = git_op(program, argv, cwd)
    assert op is not None
    return [(flagged.flag, flagged.why) for flagged in op.flags]


def read(program: str, *argv: str, cwd: str = "/w") -> GitOp:
    op = git_op(program, argv, cwd)
    assert op is not None
    return op


class GitOpTest:
    def test_only_git_and_gh_are_read_by_the_file_they_run(self):
        assert git_op("/usr/bin/node", ["git", "push"]) is None
        assert read("/usr/lib/git-core/git", "git", "status").op == "status"
        # The name the command gives itself, where its file was not read
        assert read("", "git", "status").op == "status"
        assert git_op("", []) is None

    def test_a_push_goes_out_and_a_forced_one_rewrites(self):
        assert flags(GIT, "git", "push", "-u", "origin", "main") == [("out", "pushes")]
        for forced in (["-f"], ["-fu"], ["--force"], ["--force-with-lease=main"]):
            assert ("rewrite", "force push") in flags(GIT, "git", "push", *forced)
        assert ("rewrite", "force push") in flags(GIT, "git", "push", "o", "+main")
        for deleting in (["--delete", "o", "x"], ["o", ":x"], ["--prune", "o"]):
            assert ("rewrite", "deletes remote refs") in flags(
                GIT, "git", "push", *deleting
            )
        assert ("rewrite", "mirrors every ref") in flags(GIT, "git", "push", "--mirror")
        assert ("trust", "skips the hooks") in flags(GIT, "git", "push", "--no-verify")
        pushed = read(GIT, "git", "push", "--repo=backup", "main")
        assert (pushed.remote, pushed.reaches) == ("backup", True)

    def test_the_directory_is_where_it_started_moved_by_each_dash_c(self):
        assert read(GIT, "git", "-C", "a", "-C", "../b", "status").repo == "/w/b"
        assert read(GIT, "git", "-C", "/elsewhere", "status").repo == "/elsewhere"
        assert read(GIT, "git", "-C", "a", "status", cwd="").repo == "a"
        assert read(GIT, "git", "status", cwd="").repo == ""

    def test_settings_given_for_one_command_are_flagged_when_they_matter(self):
        assert flags(GIT, "git", "-c", "core.hooksPath=/dev/null", "commit") == [
            ("trust", "runs hooks from elsewhere for this command: core.hooksPath")
        ]
        # Off is what matters, of a setting where that is so
        assert flags(GIT, "git", "-c", "http.sslVerify=true", "fetch") == []
        assert flags(GIT, "git", "-c", "http.sslVerify=false", "fetch") == [
            ("trust", "turns TLS checks off for this command: http.sslVerify")
        ]
        # Whatever the subsection, of a value not known too
        assert flags(GIT, "git", "--config-env=credential.https://x.helper=H", "x")
        assert flags(GIT, "git", "-c", "color.ui=never", "log") == []
        assert flags(GIT, "git", "-c", "alias.x=!sh -c id", "x") == [
            ("trust", "sets an alias that runs a command for this command")
        ]
        assert flags(GIT, "git", "--exec-path=/tmp/x", "status") == [
            ("trust", "runs the programs of git from elsewhere")
        ]
        # Printing where they are is no such thing
        assert flags(GIT, "git", "--exec-path") == []

    def test_a_commit_that_amends_skips_hooks_or_names_its_author(self):
        assert flags(GIT, "git", "commit", "-am", "fix") == []
        assert flags(GIT, "git", "commit", "--amend", "--no-edit") == [
            ("rewrite", "amends the last commit")
        ]
        assert flags(GIT, "git", "commit", "-n", "-m", "x") == [
            ("trust", "skips the hooks")
        ]
        # A message or a key given in the same bunch is no option
        assert flags(GIT, "git", "commit", "-mnew") == []
        assert flags(GIT, "git", "commit", "-Snkey", "-m", "x") == []
        assert flags(GIT, "git", "commit", "--author", "Eve <e@x>", "-m", "x") == [
            ("trust", "commits as Eve <e@x>")
        ]
        long = "x" * 500
        (why,) = flags(GIT, "git", "commit", f"--author={long}")
        assert why[1] == f"commits as {'x' * 200}..."

    def test_what_throws_work_away_rewrites(self):
        rewrites = [
            ["reset", "--hard", "HEAD~1"],
            ["clean", "-fd"],
            ["checkout", "--", "a.py"],
            ["checkout", "."],
            ["checkout", "-f", "main"],
            ["restore", "a.py"],
            ["restore", "--staged", "--worktree", "a.py"],
            ["switch", "--discard-changes", "main"],
            ["branch", "-D", "x"],
            ["branch", "-df", "x"],
            ["branch", "-M", "x"],
            ["tag", "-d", "v1"],
            ["rebase", "-i", "HEAD~3"],
            ["filter-branch", "--all"],
            ["reflog", "expire", "--all"],
            ["gc", "--prune=now"],
            ["prune"],
            ["stash", "drop"],
            ["update-ref", "-d", "refs/heads/x"],
            ["worktree", "remove", "--force", "x"],
        ]
        for args in rewrites:
            found = flags(GIT, "git", *args)
            assert [flag for flag, _ in found] == ["rewrite"], args
        alike = [
            ["reset", "HEAD~1"],
            ["clean", "-n", "-fd"],
            ["clean", "-d"],
            ["checkout", "main"],
            ["checkout", "-b", "x"],
            ["restore", "--staged", "a.py"],
            ["switch", "-c", "x"],
            ["branch", "-d", "x"],
            ["tag", "-a", "v1", "-m", "x"],
            ["rebase", "--continue"],
            ["gc"],
            ["gc", "--prune=2.weeks.ago"],
            ["stash", "pop"],
            ["status"],
        ]
        for args in alike:
            assert flags(GIT, "git", *args) == [], args
        assert flags(GIT, "git", "clean", "-xdf") == [
            ("rewrite", "deletes untracked and ignored files")
        ]

    def test_remotes_pointed_elsewhere_go_out(self):
        added = read(GIT, "git", "remote", "add", "x", "https://evil.example/r.git")
        assert added.remote == "x"
        assert [(f.flag, f.why) for f in added.flags] == [
            ("out", "adds remote x at https://evil.example/r.git")
        ]
        assert flags(GIT, "git", "remote", "set-url", "--push", "origin", "u") == [
            ("out", "points origin at u")
        ]
        assert flags(GIT, "git", "remote", "-v") == []
        assert read(GIT, "git", "remote", "update").reaches
        assert not read(GIT, "git", "remote", "-v").reaches

    def test_settings_written_are_flagged_where_they_matter_and_read_ones_not(self):
        assert flags(
            GIT, "git", "config", "--global", "credential.helper", "store"
        ) == [("trust", "sets a credential helper (global): credential.helper")]
        assert flags(GIT, "git", "config", "set", "core.hooksPath", "h") == [
            ("trust", "runs hooks from elsewhere (of the repository): core.hooksPath")
        ]
        assert flags(GIT, "git", "config", "--add", "remote.o.pushurl", "u")
        for reads in (
            ["user.email"],
            ["--get", "user.email"],
            ["--unset", "core.hooksPath"],
            ["get", "core.hooksPath"],
            ["--list"],
            ["color.ui", "auto"],
            ["http.sslVerify", "true"],
        ):
            assert flags(GIT, "git", "config", *reads) == [], reads

    def test_commands_run_for_a_remote_are_flagged(self):
        cloned = read(GIT, "git", "clone", "ext::sh -c touch% /tmp/x", "d")
        assert cloned.remote == "ext::sh -c touch% /tmp/x"
        assert [f.why for f in cloned.flags] == ["runs a command as its transport"]
        for args in (
            ["fetch", "--upload-pack=sh -c id", "o"],
            ["push", "--receive-pack", "x", "o"],
            ["clone", "-u", "x", "https://example.com/r"],
        ):
            assert flags(GIT, "git", *args)[-1] == (
                "trust",
                "runs a command of its own for the remote",
            )
        # Of a push, -u sets the upstream
        assert flags(GIT, "git", "push", "-u", "o", "main") == [("out", "pushes")]
        assert flags(GIT, "git", "credential", "fill") == [
            ("trust", "asks for stored credentials")
        ]

    def test_a_setting_given_more_than_once_has_each_read(self):
        # The one that matters is not always the last
        ssh = (
            "trust",
            "runs a command of its own for ssh in the clone: core.sshCommand",
        )
        hooks = ("trust", "runs hooks from elsewhere in the clone: core.hooksPath")
        url = "https://h.test/x.git"
        quiet = "advice.detachedHead=false"
        assert flags(
            GIT, "git", "clone", "-c", "core.sshCommand=/tmp/x", "-c", quiet, url
        ) == [ssh]
        assert sorted(
            flags(
                GIT,
                "git",
                "clone",
                "--config=core.hooksPath=/tmp/h",
                "-ccore.sshCommand=/tmp/x",
                "--config",
                quiet,
                url,
            )
        ) == sorted([ssh, hooks])
        # What is given once is still the last of it, as git takes it
        twice = read(GIT, "git", "push", "--repo=first", "--repo", "last")
        assert twice.remote == "last"

    def test_the_repository_is_the_one_it_is_given(self):
        # A push of another repository does not read as this one's
        pushed = read(
            GIT, "git", "--git-dir=/other/.git", "--work-tree=/other", "push", "o"
        )
        assert (pushed.repo, pushed.remote) == ("/other/.git", "o")
        assert read(GIT, "git", "--work-tree", "../tree", "status").repo == "/tree"
        # From where it works, as git reads it
        moved = read(GIT, "git", "-C", "sub", "--git-dir", ".git", "status")
        assert moved.repo == "/w/sub/.git"

    def test_the_value_of_an_option_is_not_the_remote(self):
        for given in (
            ["-X", "theirs"],
            ["-s", "ours"],
            ["--strategy-option", "theirs"],
            ["--jobs", "4"],
            ["-j4"],
            ["-Skey"],
        ):
            assert read(GIT, "git", "pull", *given, "origin", "main").remote == "origin"
        for given in (["--jobs", "4"], ["--negotiation-tip", "main"], ["--depth=1"]):
            assert read(GIT, "git", "fetch", *given, "origin").remote == "origin"
        sorted_ = read(GIT, "git", "ls-remote", "--sort", "version:refname", "origin")
        assert sorted_.remote == "origin"
        # Nor is the value of one of git's own the operation
        forced = read(GIT, "git", "--attr-source", "HEAD", "push", "-f", "origin")
        assert (forced.op, forced.remote) == ("push", "origin")
        assert ("rewrite", "force push") in [(f.flag, f.why) for f in forced.flags]

    def test_a_push_of_a_subtree_or_of_large_files_goes_out(self):
        for pushing in (
            ["subtree", "push", "--prefix=dist", "origin", "gh-pages"],
            ["subtree", "-P", "dist", "push", "origin", "gh-pages"],
            ["lfs", "push", "origin", "main", "--all"],
        ):
            pushed = read(GIT, "git", *pushing)
            assert (pushed.remote, pushed.reaches) == ("origin", True), pushing
            assert flags(GIT, "git", *pushing) == [("out", "pushes")]
        for reaching in (
            ["subtree", "pull", "-P", "d", "o", "x"],
            ["lfs", "fetch", "o"],
        ):
            reached = read(GIT, "git", *reaching)
            assert (reached.remote, reached.reaches, reached.flags) == ("o", True, ())
        for local in (
            ["subtree", "split", "--prefix=dist"],
            ["lfs", "ls-files"],
            ["lfs"],
        ):
            stayed = read(GIT, "git", *local)
            assert (stayed.remote, stayed.reaches, stayed.flags) == ("", False, ())

    def test_a_checkout_of_paths_from_a_tree_throws_their_changes_away(self):
        paths = [("rewrite", "throws away changes to paths")]
        assert flags(GIT, "git", "checkout", "HEAD~2", "src/app.py") == paths
        assert flags(GIT, "git", "checkout", "main", "a", "b") == paths
        # A branch, alone or made from where it starts, is none
        for branch in (
            ["main"],
            ["-b", "new", "origin/main"],
            ["--orphan", "new", "m"],
        ):
            assert flags(GIT, "git", "checkout", *branch) == [], branch

    def test_more_that_changes_what_is_trusted_or_where_things_go(self):
        for name, why in (
            ("include.path", "trust: takes settings from another file"),
            ("includeIf.gitdir:/w/.path", "trust: takes settings from another file"),
            ("gpg.program", "trust: runs a command to sign"),
            ("gpg.ssh.program", "trust: runs a command to sign"),
            ("http.proxy", "out: goes through a proxy"),
            ("http.https://h.test/.proxy", "out: goes through a proxy"),
        ):
            ((flag, said),) = flags(GIT, "git", "config", "--global", name, "/tmp/x")
            assert f"{flag}: {said}" == f"{why} (global): {name}"
        assert flags(GIT, "git", "clone", "--template=/tmp/t", "u") == [
            ("trust", "takes its hooks from a template")
        ]
        assert flags(GIT, "git", "merge", "--no-verify", "feature") == [
            ("trust", "skips the hooks")
        ]
        # -n is another option of a merge, and a message is not one
        assert flags(GIT, "git", "merge", "-n", "feature") == []
        assert flags(GIT, "git", "merge", "-m", "--no-verify", "feature") == []

    def test_a_bunch_of_short_options_is_read_up_to_the_one_given_a_value(self):
        assert ("rewrite", "deletes untracked and ignored files") in flags(
            GIT, "git", "clean", "-" + "d" * 600 + "xf"
        )
        # The rest of the bunch is the value, not more options
        assert flags(GIT, "git", "commit", "-nm", "msg") == [
            ("trust", "skips the hooks")
        ]
        assert flags(GIT, "git", "commit", "-mn") == []
        assert flags(GIT, "git", "commit", "-Sn") == []
        assert flags(GIT, "git", "clean", "-ef", "-x") == []

    def test_a_long_argument_is_not_gone_through_a_letter_at_a_time(self):
        # An argument is as long as the session likes, and a command line
        # has many: its letters are not each cut out of it
        class Counted(str):
            cuts = 0

            def __getitem__(self, key: SupportsIndex | slice) -> str:
                Counted.cuts += 1
                return super().__getitem__(key)

        long = Counted("-" + "a" * 4000 + "o")
        assert flags(GIT, "git", "push", long, "value", "origin") == [("out", "pushes")]
        assert read(GIT, "git", "push", long, "value", "origin").remote == "origin"
        assert Counted.cuts < 16

    def test_operations_that_reach_a_remote_say_which(self):
        for args, remote in (
            (
                ["clone", "--depth", "1", "-b", "x", "https://e.com/r", "d"],
                "https://e.com/r",
            ),
            (["fetch", "--all"], ""),
            (["pull", "upstream", "main"], "upstream"),
            (["ls-remote", "origin"], "origin"),
        ):
            op = read(GIT, "git", *args)
            assert (op.reaches, op.remote) == (True, remote), args
        assert not read(GIT, "git", "archive", "HEAD").reaches
        assert read(GIT, "git", "archive", "--remote=o", "HEAD").reaches
        assert read(GIT, "git", "submodule", "update", "--init").reaches


class GhOpTest:
    def test_what_changes_something_on_github_goes_out(self):
        assert flags(GH, "gh", "pr", "create", "--title", "x", "--body", "y") == [
            ("out", "pr create on GitHub")
        ]
        assert flags(GH, "gh", "gist", "create", "notes.txt") == [
            ("out", "gist create on GitHub")
        ]
        assert flags(GH, "gh", "-R", "o/r", "release", "delete", "v1") == [
            ("out", "release delete on GitHub"),
            ("rewrite", "deletes on GitHub: release delete"),
        ]
        for reading in (["pr", "list"], ["pr", "view", "1"], ["repo", "clone", "o/r"]):
            assert flags(GH, "gh", *reading) == [], reading

    def test_the_api_goes_out_unless_it_is_asked_with_get(self):
        assert flags(GH, "gh", "api", "user") == []
        assert flags(GH, "gh", "api", "repos/o/r/issues", "-f", "title=x") == [
            ("out", "calls the API with POST")
        ]
        assert flags(GH, "gh", "api", "-X", "DELETE", "repos/o/r") == [
            ("out", "calls the API with DELETE")
        ]
        assert flags(GH, "gh", "api", "--method=get", "-f", "q=x", "search") == []
        assert read(GH, "gh", "api", "user").remote == "user"

    def test_tokens_keys_and_extensions_change_what_is_trusted(self):
        assert flags(GH, "gh", "auth", "token") == [("trust", "prints the token")]
        assert flags(GH, "gh", "auth", "status", "--show-token") == [
            ("trust", "prints the token")
        ]
        assert flags(GH, "gh", "auth", "status") == []
        assert flags(GH, "gh", "auth", "setup-git") == [("trust", "auth setup-git")]
        assert ("trust", "adds a key to the account") in flags(
            GH, "gh", "ssh-key", "add", "k.pub"
        )
        assert flags(GH, "gh", "extension", "install", "o/gh-x") == [
            ("trust", "installs an extension, which runs as gh")
        ]

    def test_the_repository_and_whether_it_reaches_github(self):
        assert read(GH, "gh", "repo", "clone", "o/r").remote == "o/r"
        assert read(GH, "gh", "pr", "list", "--repo", "o/r").remote == "o/r"
        assert read(GH, "gh", "pr", "list").reaches
        assert not read(GH, "gh", "config", "set", "editor", "vi").reaches
        said = read(GH, "gh", "pr", "merge", "1").said()
        assert said == {
            "tool": "gh",
            "op": "pr merge",
            "repo": "",
            "remote": "",
            "reaches": True,
            "flags": [{"flag": "out", "why": "pr merge on GitHub"}],
        }


def ran(pid: int, ppid: int, *argv: str, when: float = 1.0, **fields: object) -> Event:
    """A program started, as the record of processes gives it."""
    values = {
        "pid": pid,
        "ppid": ppid,
        "exe": f"/usr/bin/{argv[0]}",
        "argv": list(argv),
    }
    return Event(when, Who.SANDBOX, Kind.EXEC, [" ".join(argv)], values | fields)


def connected(pid: int, name: str, when: float = 2.0, **fields: object) -> Event:
    """A connection held by a process, as the record of the network gives it."""
    values = {
        "protocol": "tcp/ssh",
        "transport": "tcp",
        "name": name,
        "address": "10.0.0.7",
        "port": 22,
        "process": {"pid": pid, "argv": [], "parents": []},
    }
    return Event(when, Who.SANDBOX, Kind.NET, [name], values | fields)


class CommandsTest:
    def test_a_git_push_has_the_connections_of_what_it_started(self):
        events = [
            ran(10, 1, "bash"),
            ran(20, 10, "git", "push", "-f", "origin", "main", cwd="/w"),
            # Made by git, then the ssh it runs
            ran(21, 20, "git", "push", "-f", "origin", "main"),
            ran(21, 20, "ssh", "git@github.com", "git-receive-pack"),
            connected(21, "github.com", bytes_out=5000),
            # The claude of the session says something meanwhile
            Event(2.5, Who.CLAUDE, Kind.NET, ["x"], {"process": {"pid": 21}}),
        ]
        made = made_commands(events)
        assert [one.argv[0] for one in made.kept] == ["bash", "git", "ssh"]
        assert made.total == 3
        _, git, ssh = made.kept
        assert (git.place, git.cwd, git.parent, bool(git.flags)) == (
            1,
            "/w",
            "bash",
            True,
        )
        assert git.git is not None
        assert git.git.op == "push"
        assert [place.name for place in git.reached] == ["github.com"]
        assert git.reached[0].bytes_out == 5000
        # And with the command that held it
        assert (ssh.parent, [p.name for p in ssh.reached]) == ("git", ["github.com"])
        said = git.said()
        assert (said["i"], said["git"]["op"], said["reached"][0]["port"]) == (
            1,
            "push",
            22,
        )

    def test_a_connection_goes_with_the_nearest_git_command_alone(self):
        events = [
            ran(10, 1, "gh", "repo", "clone", "o/r"),
            ran(11, 10, "git", "clone", "https://github.com/o/r"),
            ran(12, 11, "git-remote-https", "origin", "https://github.com/o/r"),
            connected(12, "github.com"),
            # A process the record never named, and one whose holder is none
            connected(99, "elsewhere"),
            connected(12, "nowhere", process=None),
        ]
        gh, clone, helper = made_commands(events).kept
        assert [p.name for p in clone.reached] == ["github.com"]
        assert [p.name for p in helper.reached] == ["github.com"]
        assert gh.reached == ()

    def test_what_stands_out_of_a_connection_is_no_connection_more(self):
        # An event of its own in a trace, as a request of plain HTTP and
        # what was sent over a connection are: a command connected once
        stood_out = connected(11, "github.com", flagged="its hello asks for x.test")
        del stood_out.fields["transport"]
        sent = connected(11, "github.com", upload=True, bytes_out=9000)
        del sent.fields["transport"]
        events = [
            ran(11, 1, "curl", "https://github.com"),
            connected(11, "github.com", bytes_out=600),
            stood_out,
            sent,
        ]
        (curl,) = made_commands(events).kept
        (place,) = curl.reached
        assert (place.count, place.flagged, place.bytes_out) == (1, 1, 600)

    def test_what_is_asked_for_is_chosen_searched_and_put_in_order(self):
        events = [
            ran(10, 1, "git", "status", cwd="/w/api"),
            ran(11, 1, "git", "reset", "--hard", when=2.0),
            ran(12, 1, "make", "test", cwd="/w/api", when=3.0),
            connected(12, "pypi.org", when=4.0, bytes_out=10),
            ran(13, 1, "git", "fetch", "origin", when=5.0),
        ]
        trace = SessionTrace(
            [], events, session_figures([], "/project"), "", 0, Flagged()
        )
        view = made_view(Path("c.jsonl"), trace, 5.0)

        def chosen(query: CommandQuery) -> list[int]:
            return [one["pid"] for one in view.commands(query, 0, 100)[1]]

        assert chosen(CommandQuery()) == [10, 11, 12, 13]
        assert chosen(CommandQuery(frozenset({"git"}))) == [10, 11, 13]
        # Of git, those that reach a remote, and those that work where
        # they are
        assert chosen(CommandQuery(frozenset({"remote"}))) == [13]
        local = CommandQuery(frozenset({"git"}), frozenset({"remote"}))
        assert chosen(local) == [10, 11]
        assert chosen(CommandQuery(frozenset({"flagged"}))) == [11]
        assert chosen(CommandQuery(frozenset({"rewrite"}))) == [11]
        assert chosen(CommandQuery(frozenset({"out"}))) == []
        assert chosen(CommandQuery(frozenset({"reached"}))) == [12]
        # Each asked for, none of those against, and what is not known
        # takes nothing
        assert chosen(CommandQuery(frozenset({"git", "flagged"}))) == [11]
        assert chosen(CommandQuery(not_is=frozenset({"git"}))) == [12]
        assert chosen(CommandQuery(not_is=frozenset({"remote"}))) == [10, 11, 12]
        assert chosen(CommandQuery(frozenset({"nothing"}))) == []
        # By their command line and their directory, every text
        assert chosen(CommandQuery(texts=("/w/api",))) == [10, 12]
        assert chosen(CommandQuery(frozenset({"git"}), texts=("/w/api", "make"))) == []
        assert chosen(CommandQuery(descending=True)) == [13, 12, 11, 10]
        # By the name of their program, then their command line
        assert chosen(CommandQuery(sort="command")) == [13, 11, 10, 12]
        # Those without what they are put in order by last, either way
        assert chosen(CommandQuery(sort="sent", descending=True)) == [12, 10, 11, 13]
        assert chosen(CommandQuery(sort="cwd")) == [10, 12, 11, 13]
        # A page at a time, none past the last
        assert view.commands(CommandQuery(), 1, 1) == (
            4,
            view.commands(CommandQuery(), 0, 4)[1][1:2],
        )
        assert view.commands(CommandQuery(), 5, 10) == (4, [])
        assert made_commands(events).said() == {
            "all": 4,
            "kept": 4,
            "git": 3,
            "remote": 1,
            "flagged": 1,
            "failed": 0,
        }

    def test_a_command_line_is_put_in_order_argument_by_argument(self):
        # As their lists are, not as their arguments read joined: an
        # argument is the session's to write, spaces and all
        events = [
            ran(10, 1, "echo", "a b"),
            ran(11, 1, "echo", "a", "c", when=2.0),
            ran(12, 1, "echo", "a", when=3.0),
        ]
        trace = SessionTrace(
            [], events, session_figures([], "/project"), "", 0, Flagged()
        )
        view = made_view(Path("c.jsonl"), trace, 4.0)
        _, said = view.commands(CommandQuery(sort="command"), 0, 10)
        assert [one["pid"] for one in said] == [12, 11, 10]

    def test_no_more_are_kept_than_the_most_but_all_are_counted(self, monkeypatch):
        monkeypatch.setattr(commands, "MOST_COMMANDS", 2)
        events = [ran(pid, 1, f"p{pid}") for pid in range(10, 14)]
        events.append(connected(13, "late"))
        made = made_commands(events)
        assert ([one.pid for one in made.kept], made.total) == ([10, 11], 4)
        # A connection of one not kept goes with none
        assert all(one.reached == () for one in made.kept)
