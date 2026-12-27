"""What the checks of the directories mounted next to the project share: a
launch planned in the check, and its settings."""

from __future__ import annotations

import os
import unittest.mock

from harness import FOLDS_CASE

from claude_airlock import cli, settings
from claude_airlock.action import Action
from claude_airlock.sandbox.mounts import home
from claude_airlock.sandbox.mounts.extra_dirs import ExtraDir


def planned_settings(env: dict[str, str] | None = None) -> settings.Settings:
    """The settings of a launch a check plans itself through
    cli.session_run_args, from env: let go ahead where the temporary
    directories fold case, as the launches of the harness are (see
    FOLDS_CASE of harness.py), for the project's .env not to refuse it,
    and without the dashboard, as they are too: a session run in-process
    would start it in the background, its docker run racing the check."""
    defaults = {**FOLDS_CASE, "CLAUDE_AIRLOCK_DASHBOARD": "0"}
    return settings.load_settings({**defaults, **(env or {})}, os.devnull)


def planned_launch(
    host: settings.Host,
    env: dict[str, str] | None = None,
    dirs: list[ExtraDir] | None = None,
    protected: list[str] | None = None,
) -> cli.Plan:
    """The plan of a launch with the settings of planned_settings, the base
    of its home there for what it mounts."""
    image = unittest.mock.Mock(tag="img", language_servers=())
    home.prepare_home(host)
    launch = planned_settings(env)
    return cli.Plan(launch, host, image, Action.RUN, dirs or [], protected or [], [])
