#!/usr/bin/env python3
"""What the launcher keeps of earlier launches, for later ones to go by."""

from __future__ import annotations

import json
import os
from unittest import mock

import pytest
from harness import LauncherTest

from claude_airlock.errors import Fatal
from claude_airlock.sandbox import remembered
from claude_airlock.sandbox.remembered import (
    Remembered,
    WrittenDir,
    hidden_in,
    remember,
)


class RememberedTest(LauncherTest):
    def test_what_is_kept_is_the_latest_of_what_is_still_there(self):
        files = [self.project / f"{n}.secrets" for n in range(4)]
        for file in files:
            file.touch()
        project = str(self.project)
        remember(
            self.host, hidden_through_links=map(str, files[:2]), searched=[project]
        )
        remember(self.host, written=[project, str(self.home / "gone")])
        kept = Remembered.load(self.host)
        assert kept.hidden_through_links == {project: tuple(map(str, files[:2]))}
        # A directory that is not there holds no link
        assert kept.written == (WrittenDir(project, project),)
        # Said again, it is the latest, and what is gone is forgotten
        files[3].unlink()
        remember(
            self.host, hidden_through_links=map(str, files[::-1]), searched=[project]
        )
        assert Remembered.load(self.host).hidden_through_links == {
            project: (str(files[2]), str(files[1]), str(files[0]))
        }
        # Of the directories written, no more than so many, the latest
        others = [self.home / name for name in ("a", "b")]
        for other in others:
            other.mkdir()
        with mock.patch.object(remembered, "MOST_REMEMBERED", 2):
            remember(self.host, written=map(str, others))
        assert [each.path for each in Remembered.load(self.host).written] == list(
            map(str, others)
        )

    def test_the_files_of_one_directory_push_out_none_of_anothers(self):
        # A session can leave links named as files of secrets to as many
        # files as it likes where it writes, the shared directory too:
        # what is kept of the project stays, it would be read otherwise
        secret = self.project / "config" / "dev.secrets"
        secret.parent.mkdir()
        secret.touch()
        project = str(self.project)
        remember(self.host, hidden_through_links=[str(secret)], searched=[project])
        shared = self.home / "claude-shared"
        made = [shared / f"f{n}" for n in range(3)]
        shared.mkdir()
        for file in made:
            file.touch()
        record = self.host.state.remembered.path
        with mock.patch.object(remembered, "MOST_REMEMBERED", 2):
            searched = [str(shared)]
            remember(
                self.host, hidden_through_links=map(str, made[:2]), searched=searched
            )
            kept = Remembered.load(self.host).hidden_through_links
            assert kept[project] == (str(secret),)
            # Nor is one of a directory forgotten while it is there: past
            # so many the launch ends, and says where to make room
            with pytest.raises(
                Fatal,
                match=f"more than 2 files hidden through a link in {shared} to"
                f" remember, {made[2]} among them, a session may have made them:"
                f" remove from hidden_through_links in {record} the paths",
            ):
                remember(
                    self.host, hidden_through_links=map(str, made), searched=searched
                )
        assert Remembered.load(self.host).hidden_through_links == kept

    def test_a_launch_looks_at_what_is_kept_of_the_directories_it_searches(self):
        # As written, or by where it leads: a directory searched once by
        # a link of the user's to it is the one searched now. Not another
        # project's, which would cost every launch a look at each.
        other = self.home / "other"
        (self.project / "config").mkdir()
        kept = {
            str(self.project / "config"): (str(self.project / "config" / "a"),),
            str(self.home): (str(self.home / "b"),),
            str(other): (str(other / "c"),),
        }
        found = (str(self.project / "config" / "a"), str(self.home / "b"))
        assert hidden_in(kept, [str(self.project)]) == found
        (self.home / "ref" / "proj").symlink_to(self.project)
        assert hidden_in(kept, [str(self.home / "ref" / "proj")]) == found

    def test_a_record_past_what_a_launch_reads_back_ends_it(self):
        # Read back, it would be taken as none, and nothing kept hidden
        files = [self.project / f"{n}.secrets" for n in range(2)]
        for file in files:
            file.touch()
        project = str(self.project)
        remember(self.host, hidden_through_links=[str(files[0])], searched=[project])
        before = Remembered.load(self.host)
        # Room for what is kept, not for one more
        size = os.path.getsize(self.host.state.remembered.path)
        with (
            mock.patch.object(remembered, "REMEMBERED_BYTES", size + 8),
            pytest.raises(
                Fatal,
                match=f"cannot keep what this launch hid in {self.host.state.remembered.path}",
            ),
        ):
            remember(
                self.host, hidden_through_links=map(str, files), searched=[project]
            )
        assert Remembered.load(self.host) == before

    def test_an_earlier_versions_list_is_taken_by_the_directory_each_is_in(self):
        # It kept one list for all, which a launch of any project could
        # push an entry out of: each is kept for its own directory, and for
        # the one it is found in once a launch searches that
        deep = self.project / "config"
        deep.mkdir()
        files = [deep / "dev.secrets", self.project / "top.secrets"]
        for file in files:
            file.touch()
        self.state.mkdir(parents=True)
        record = self.state / "remembered.json"
        record.write_text(json.dumps({"hidden_through_links": list(map(str, files))}))
        assert Remembered.load(self.host).hidden_through_links == {
            str(deep): (str(files[0]),),
            str(self.project): (str(files[1]),),
        }
        project = str(self.project)
        remember(self.host, hidden_through_links=map(str, files), searched=[project])
        assert Remembered.load(self.host).hidden_through_links == {
            project: tuple(map(str, files))
        }

    def test_a_directory_written_is_kept_with_where_it_led_then(self):
        # Given through a link of the user's, then made a link to the
        # keys by a session that writes the directory above it: where it
        # led is what was written, where it leads now is the session's
        mono = self.home / "mono"
        front = mono / "front"
        front.mkdir(parents=True)
        named = self.home / "front"
        named.symlink_to(front)
        remember(self.host, written=[str(named)])
        aws = self.home / ".aws"
        aws.mkdir()
        front.rename(mono / "aside")
        front.symlink_to(aws)
        remember(self.host, written=[str(self.project)])
        kept = Remembered.load(self.host).written
        assert kept[0] == WrittenDir(str(named), str(front))
        # Given again where it leads elsewhere, it is another, both kept
        remember(self.host, written=[str(named)])
        assert Remembered.load(self.host).written == (
            WrittenDir(str(named), str(front)),
            WrittenDir(str(self.project), str(self.project)),
            WrittenDir(str(named), str(aws)),
        )
        # Forgotten once nothing is where it led
        front.unlink()
        remember(self.host)
        assert WrittenDir(str(named), str(front)) not in (
            Remembered.load(self.host).written
        )

    def test_a_directory_an_earlier_version_kept_stays_without_where_it_led(self):
        # By its path alone: where it leads now is not what was written
        self.state.mkdir(parents=True)
        record = self.state / "remembered.json"
        entries = [str(self.project), {"path": str(self.home), "led": "rel"}]
        record.write_text(json.dumps({"written": entries}))
        remember(self.host, written=[str(self.home / "ref")])
        assert Remembered.load(self.host).written == (
            WrittenDir(str(self.project)),
            WrittenDir(str(self.home)),
            WrittenDir(str(self.home / "ref"), str(self.home / "ref")),
        )

    @pytest.mark.skipif(os.getuid() == 0, reason="no directory is closed to root")
    def test_a_file_in_a_directory_closed_to_the_launcher_is_not_forgotten(self):
        # A session can close it at a launch, for the file to be readable
        # once it is opened again, with nothing to say it holds secrets
        closed = self.project / "config"
        closed.mkdir()
        (closed / "dev.secrets").touch()
        project = str(self.project)
        secrets = str(closed / "dev.secrets")
        remember(self.host, hidden_through_links=[secrets], searched=[project])
        closed.chmod(0)
        self.cleanup.callback(closed.chmod, 0o700)
        remember(self.host, written=[project], searched=[project])
        kept = Remembered.load(self.host).hidden_through_links
        assert kept == {project: (secrets,)}

    def test_a_record_that_cannot_be_read_is_said(
        self, capsys: pytest.CaptureFixture[str]
    ):
        self.state.mkdir(parents=True)
        record = self.state / "remembered.json"
        record.write_text("{")
        assert Remembered.load(self.host) == Remembered()
        assert f"{record} cannot be read" in capsys.readouterr().err
        # And what is in it that is no absolute path is passed over
        record.write_text(json.dumps({"written": ["rel", 3, "/abs"]}))
        assert Remembered.load(self.host).written == (WrittenDir("/abs"),)
        # Nothing is said of none at all
        record.unlink()
        assert Remembered.load(self.host) == Remembered()
        assert capsys.readouterr().err == ""
