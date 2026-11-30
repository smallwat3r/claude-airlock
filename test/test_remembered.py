#!/usr/bin/env python3
"""What the launcher keeps of earlier launches, for later ones to go by."""

from __future__ import annotations

import json
import os
from unittest import mock

import pytest
from harness import LauncherTest

from claude_airlock.sandbox import remembered
from claude_airlock.sandbox.remembered import Remembered, WrittenDir, remember


class RememberedTest(LauncherTest):
    def test_what_is_kept_is_the_latest_of_what_is_still_there(self):
        files = [self.project / f"{n}.secrets" for n in range(4)]
        for file in files:
            file.touch()
        remember(self.host, hidden_through_links=map(str, files[:2]))
        remember(self.host, written=[str(self.project), str(self.home / "gone")])
        kept = Remembered.load(self.host)
        assert kept.hidden_through_links == tuple(map(str, files[:2]))
        # A directory that is not there holds no link
        assert kept.written == (WrittenDir(str(self.project), str(self.project)),)
        # Said again, it is the latest, and no more are kept than so many
        files[3].unlink()
        with mock.patch.object(remembered, "MOST_REMEMBERED", 2):
            remember(self.host, hidden_through_links=map(str, files[::-1]))
        assert Remembered.load(self.host).hidden_through_links == (
            str(files[1]),
            str(files[0]),
        )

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
        remember(self.host, hidden_through_links=[str(closed / "dev.secrets")])
        closed.chmod(0)
        self.cleanup.callback(closed.chmod, 0o700)
        remember(self.host, written=[str(self.project)])
        kept = Remembered.load(self.host).hidden_through_links
        assert kept == (str(closed / "dev.secrets"),)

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
